"""Zbuduj jeden dist/OGameBOT.exe (PyInstaller --onefile)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = ROOT / "ogamebot.spec"


def main() -> None:
    subprocess.check_call(
        [sys.executable, "-m", "pip", "install", "pyinstaller"],
        cwd=str(ROOT),
    )
    subprocess.check_call(
        [sys.executable, "-m", "PyInstaller", "--noconfirm", str(SPEC)],
        cwd=str(ROOT),
    )
    exe = ROOT / "dist" / "OGameBOT.exe"
    print(f"Gotowe: {exe}")
    print("Postaw EXE w folderze projektu (obok config/ i chrome-ogame-profil/).")


if __name__ == "__main__":
    main()
