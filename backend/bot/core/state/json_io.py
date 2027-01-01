"""
Niski poziom: bezpieczny odczyt i zapis całego pliku JSON.

Każde load_file czyta z dysku na świeżo (bez cache w pamięci).
Zapis: .tmp → flush + fsync → kopia .bak → os.replace.
"""

from __future__ import annotations

import json
import os
import shutil
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

_locks_guard = threading.Lock()
_path_locks: dict[str, threading.Lock] = {}

_REPLACE_ATTEMPTS = 20
_REPLACE_DELAY_SEC = 0.05


def ensure_parent_dir(path: Path) -> None:
    """Utwórz katalog nadrzędny pliku, jeśli nie istnieje."""
    path.parent.mkdir(parents=True, exist_ok=True)


def _lock_for(path: Path) -> threading.Lock:
    """Jeden lock na ścieżkę w procesie (bot + panel nie kolidują na Windows)."""
    key = str(path.resolve())
    with _locks_guard:
        lock = _path_locks.get(key)
        if lock is None:
            lock = threading.Lock()
            _path_locks[key] = lock
        return lock


def bak_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def _try_load(path: Path) -> tuple[dict | None, str]:
    """(dane, ok|missing|bad)."""
    if not path.is_file():
        return None, "missing"
    try:
        with path.open(encoding="utf-8") as f:
            data = json.load(f)
    except (json.JSONDecodeError, OSError, UnicodeError):
        return None, "bad"
    if not isinstance(data, dict):
        return None, "bad"
    return data, "ok"


def file_status(path: Path) -> str:
    """ok / missing / bad — bez locka wołającego."""
    _data, status = _try_load(path)
    return status


def _read_dict(path: Path) -> dict:
    """Wczytaj JSON → dict. Uszkodzony plik → .bak, inaczej {}."""
    data, status = _try_load(path)
    if status == "ok" and data is not None:
        return data
    if status == "bad":
        bak_data, bak_status = _try_load(bak_path(path))
        if bak_status == "ok" and bak_data is not None:
            return bak_data
    return {}


def _copy_last_good(path: Path) -> None:
    """Przed podmianą: ostatnia dobra wersja → plik.bak."""
    data, status = _try_load(path)
    if status != "ok" or data is None:
        return
    dest = bak_path(path)
    shutil.copy2(path, dest)
    # Windows: fsync wymaga uchwytu do zapisu (r+b), nie samego odczytu.
    with dest.open("r+b") as f:
        os.fsync(f.fileno())


def _write_dict(path: Path, data: dict) -> None:
    """Zapisz dict: tmp + fsync, kopia .bak, os.replace."""
    ensure_parent_dir(path)
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    tmp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        _copy_last_good(path)
        _replace_with_retry(tmp, path)
    finally:
        if tmp.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass


def _replace_with_retry(tmp: Path, path: Path) -> None:
    """Podmień tmp → path; na Windowsie powtórz przy zajętym pliku."""
    last_error: BaseException | None = None
    for attempt in range(_REPLACE_ATTEMPTS):
        try:
            os.replace(tmp, path)
            return
        except PermissionError as exc:
            last_error = exc
        except OSError as exc:
            winerror = getattr(exc, "winerror", None)
            if winerror not in (5, 32):
                raise
            last_error = exc
        time.sleep(_REPLACE_DELAY_SEC * (1 + attempt * 0.25))

    assert last_error is not None
    raise last_error


def cleanup_orphan_tmps(folder: Path) -> list[str]:
    """Usuń osierocone *.tmp w katalogu. Zwraca nazwy skasowanych plików."""
    removed: list[str] = []
    if not folder.is_dir():
        return removed
    for path in folder.glob("*.tmp"):
        try:
            path.unlink()
            removed.append(path.name)
        except OSError:
            pass
    return removed


def load_file(path: Path) -> dict:
    """Wczytaj cały plik JSON z dysku (świeży odczyt). Brak / błąd → {} albo .bak."""
    with _lock_for(path):
        return _read_dict(path)


def save_file_atomic(path: Path, data: dict) -> None:
    """Zapisz cały słownik do JSON (atomowo, pod lockiem)."""
    with _lock_for(path):
        _write_dict(path, data)


def mutate_file(path: Path, mutator: Callable[[dict], bool]) -> None:
    """
    Odczyt → zmiana → zapis pod jednym lockiem.

    mutator(data) → True = zapisz; False = bez zapisu.
    """
    with _lock_for(path):
        data = _read_dict(path)
        if mutator(data):
            _write_dict(path, data)
