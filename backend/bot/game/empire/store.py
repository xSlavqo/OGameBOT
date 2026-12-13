"""Zlecenie skanu z panelu + ostatni wynik w runtime/empire.json."""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR

EMPIRE_PATH = PROJECT_DIR / "runtime" / "empire.json"
EMPIRE_RAW_PATH = PROJECT_DIR / "runtime" / "empire_raw.json"

_lock = threading.RLock()
_request = threading.Event()
_status: dict[str, Any] = {"state": "idle", "message": "", "changed_at": 0.0}


def request_empire_scan() -> tuple[bool, str]:
    """Panel → bot: otwórz Imperium przy najbliższym obrocie pętli."""
    with _lock:
        if _status["state"] == "scanning":
            return False, "skan już trwa"
        _request.set()
        _set_status("queued", "czekam na wolną chwilę bota")
        return True, "zlecono skan imperium"


def consume_request() -> bool:
    """True = było zlecenie (czyści je)."""
    with _lock:
        if not _request.is_set():
            return False
        _request.clear()
        return True


def set_status(state: str, message: str = "") -> None:
    with _lock:
        _set_status(state, message)


def save_empire(data: dict[str, Any], raw: dict[str, Any]) -> None:
    save_file_atomic(EMPIRE_PATH, data)
    save_file_atomic(EMPIRE_RAW_PATH, raw)


def get_empire_snapshot() -> dict[str, Any]:
    data = load_file(EMPIRE_PATH)
    updated_at = float(data.get("updated_at") or 0)
    with _lock:
        status = dict(_status)
    return {
        "status": status,
        "updated_at": updated_at,
        "age_s": max(0.0, time.time() - updated_at) if updated_at else None,
        "universe": dict(data.get("universe") or {}),
        "groups": list(data.get("groups") or []),
        "planets": list(data.get("planets") or []),
        "moon_groups": list(data.get("moon_groups") or []),
        "moons": list(data.get("moons") or []),
    }


def _set_status(state: str, message: str) -> None:
    _status["state"] = state
    _status["message"] = message
    _status["changed_at"] = time.time()
