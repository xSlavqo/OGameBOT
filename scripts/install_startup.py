from __future__ import annotations

import os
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
STARTUP_FILE = STARTUP_DIR / "OGameBOT Tray.cmd"


def _pythonw_path() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "python.exe":
        alt = exe.with_name("pythonw.exe")
        if alt.is_file():
            return str(alt)
    return str(exe)


def build_startup_script() -> str:
    pythonw = _pythonw_path()
    launcher = ROOT_DIR / "tray_launcher.py"
    return (
        "@echo off\n"
        f'cd /d "{ROOT_DIR}"\n'
        f'start "" "{pythonw}" "{launcher}"\n'
    )


def install() -> Path:
    STARTUP_DIR.mkdir(parents=True, exist_ok=True)
    STARTUP_FILE.write_text(build_startup_script(), encoding="utf-8")
    return STARTUP_FILE


def main() -> None:
    path = install()
    print(f"Autostart zapisany: {path}")


if __name__ == "__main__":
    main()
