from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parents[1]
STARTUP_DIR = (
    Path(os.environ["APPDATA"])
    / "Microsoft"
    / "Windows"
    / "Start Menu"
    / "Programs"
    / "Startup"
)
STARTUP_TRAY = STARTUP_DIR / "OGameBOT Tray.cmd"
STARTUP_WORKERS = STARTUP_DIR / "Bot Cursor Workers.cmd"

WORKER_SRC = ROOT_DIR / "scripts" / "start_cursor_worker.ps1"
CURSOR_DIR = Path(os.environ["USERPROFILE"]) / ".cursor"
WORKER_DST = CURSOR_DIR / "start-ogamebot-worker.ps1"
ENSURE_DST = CURSOR_DIR / "ensure-bot-workers.ps1"


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        alt = exe.with_name("pythonw.exe")
        if alt.is_file():
            return str(alt)
    return str(exe)


def build_tray_startup() -> str:
    pythonw = _pythonw_path()
    launcher = ROOT_DIR / "tray_launcher.py"
    return (
        "@echo off\n"
        f'cd /d "{ROOT_DIR}"\n'
        f'start "" "{pythonw}" "{launcher}"\n'
    )


def build_workers_startup() -> str:
    return (
        "@echo off\n"
        f'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden '
        f'-File "{ENSURE_DST}"\n'
    )


def install_worker_script() -> Path:
    CURSOR_DIR.mkdir(parents=True, exist_ok=True)
    shutil.copy2(WORKER_SRC, WORKER_DST)
    return WORKER_DST


def install() -> list[Path]:
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    worker = install_worker_script()
    STARTUP_TRAY.write_text(build_tray_startup(), encoding="utf-8")
    STARTUP_WORKERS.write_text(build_workers_startup(), encoding="utf-8")
    # Stary osobny plik OGame — jeden wspólny ensure wystarczy
    old = STARTUP_DIR / "OGameBOT Cursor Worker.cmd"
    if old.is_file():
        old.unlink()
    return [STARTUP_TRAY, STARTUP_WORKERS, worker]


def main() -> None:
    paths = install()
    for path in paths:
        print(f"Autostart zapisany: {path}")


if __name__ == "__main__":
    main()
