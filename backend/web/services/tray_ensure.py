"""
Dopilnuj, że ikona tray żyje.

Po restarcie panelu / gdy ktoś zamknął ikonkę i przeładował kod —
serwer odpala tray_launcher.py, jeśli mutex jeszcze wolny.
"""

from __future__ import annotations

import ctypes
import logging
import subprocess
import sys
import time
from pathlib import Path

_LOG = logging.getLogger("ogame.tray_ensure")

MUTEX_NAME = "Local\\OGameTrayLauncher"
ROOT_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parents[3]
)
LAUNCHER = ROOT_DIR / "tray_launcher.py"
STATUS_URL = "http://127.0.0.1:8766/api/status"


def is_tray_running() -> bool:
    """True, gdy żyje proces tray (trzyma mutex)."""
    if sys.platform != "win32":
        return False
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.OpenMutexW(0x00100000, False, MUTEX_NAME)
    if not handle:
        return False
    kernel32.CloseHandle(handle)
    return True


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        alt = exe.with_name("pythonw.exe")
        if alt.is_file():
            return str(alt)
    return str(exe)


def spawn_tray() -> bool:
    """Odpal nowy proces tray (bez czekania)."""
    if getattr(sys, "frozen", False):
        command = [str(sys.executable), "--tray"]
    else:
        if not LAUNCHER.is_file():
            _LOG.warning("tray_ensure: brak pliku %s", LAUNCHER)
            return False
        command = [_pythonw_path(), str(LAUNCHER)]
    try:
        subprocess.Popen(
            command,
            cwd=str(ROOT_DIR),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            close_fds=False,
        )
        _LOG.info("tray_ensure: uruchomiono %s", command[-1])
        return True
    except Exception as exc:
        _LOG.warning("tray_ensure: start nieudany — %s", exc)
        return False


def ensure_tray_running() -> bool:
    """Jeśli ikony nie ma — odpal. True = tray jest / wystartował."""
    if is_tray_running():
        return True
    return spawn_tray()


def schedule_ensure_tray(*, delay_s: float = 1.0) -> None:
    """W tle: poczekaj na panel, potem dopilnuj tray."""
    import threading

    def _run() -> None:
        if delay_s > 0:
            time.sleep(delay_s)
        deadline = time.time() + 20.0
        while time.time() < deadline:
            if _status_ok():
                break
            time.sleep(0.4)
        ensure_tray_running()

    threading.Thread(target=_run, name="ensure-tray", daemon=True).start()


def _status_ok() -> bool:
    try:
        import urllib.request

        request = urllib.request.Request(
            STATUS_URL,
            headers={"Accept": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=1.0) as response:
            return 200 <= response.status < 300
    except Exception:
        return False
