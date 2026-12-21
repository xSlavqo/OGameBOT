"""Pobranie ZIP z GitHuba (main) i podmiana kodu. Lokalne dane zostają."""

from __future__ import annotations

import shutil
import sys
import tempfile
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.log import logger

ZIP_URL = "https://github.com/xSlavqo/OGameBOT/archive/refs/heads/main.zip"
_TIMEOUT_S = 60

# Te ścieżki nigdy nie nadpisujemy — ustawienia, sekrety, runtime, Chrome.
_KEEP_FILES = {
    "config/settings.json",
    "backend/integrations/discord/config.json",
}
_KEEP_DIRS = {
    "runtime",
    "logs",
    "chrome-ogame-profil",
    ".git",
    ".venv",
    "venv",
}


def apply_github_update() -> tuple[bool, str]:
    """
    Pobierz ZIP → wypakuj do temp → podmień pliki projektu → usuń temp.
    Zwraca (ok, komunikat).
    """
    if getattr(sys, "frozen", False):
        return False, "Wersja EXE — przycisk Aktualizuj nie podmienia programu. Zbuduj nowy EXE."
    tmp = Path(tempfile.mkdtemp(prefix="ogamebot-update-"))
    zip_path = tmp / "main.zip"
    extract_dir = tmp / "src"
    try:
        _download_zip(zip_path)
        root = _extract_zip(zip_path, extract_dir)
        copied = _copy_tree(root, PROJECT_DIR)
        logger.info("aktualizacja: podmieniono %s plików z GitHuba", copied)
        return True, f"Zaktualizowano {copied} plików. Restartuję panel…"
    except Exception as exc:
        logger.error("aktualizacja nieudana: %s", exc)
        return False, f"Aktualizacja nieudana: {exc}"
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _download_zip(dest: Path) -> None:
    req = urllib.request.Request(
        ZIP_URL,
        headers={"User-Agent": "OGameBOT-updater"},
    )
    try:
        with urllib.request.urlopen(req, timeout=_TIMEOUT_S) as resp:
            dest.write_bytes(resp.read())
    except urllib.error.HTTPError as exc:
        raise RuntimeError(f"GitHub HTTP {exc.code}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"brak połączenia z GitHubem ({exc.reason})") from exc
    if not dest.is_file() or dest.stat().st_size < 100:
        raise RuntimeError("pobrany ZIP jest pusty")


def _extract_zip(zip_path: Path, extract_dir: Path) -> Path:
    extract_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        _safe_extract(zf, extract_dir)
    kids = [p for p in extract_dir.iterdir() if p.name not in (".", "..")]
    if len(kids) == 1 and kids[0].is_dir():
        return kids[0]
    return extract_dir


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    """Rozpakuj bez wyjścia poza folder temp (ochrona zip-slip)."""
    dest = dest.resolve()
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        if name.startswith("/") or ".." in Path(name).parts:
            raise RuntimeError(f"niebezpieczna ścieżka w ZIP: {info.filename}")
        target = (dest / name).resolve()
        if dest not in target.parents and target != dest:
            raise RuntimeError(f"niebezpieczna ścieżka w ZIP: {info.filename}")
    zf.extractall(dest)


def _copy_tree(src_root: Path, dest_root: Path) -> int:
    copied = 0
    for src in src_root.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(src_root).as_posix()
        if _keep_local(rel):
            continue
        dest = dest_root / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src, dest)
        copied += 1
    if copied <= 0:
        raise RuntimeError("w ZIP nie było plików do podmiany")
    return copied


def _keep_local(rel: str) -> bool:
    path = rel.replace("\\", "/").lstrip("./")
    if path in _KEEP_FILES:
        return True
    top = path.split("/", 1)[0]
    if top in _KEEP_DIRS:
        return True
    if path.endswith(".pyc") or "/__pycache__/" in f"/{path}/":
        return True
    return False
