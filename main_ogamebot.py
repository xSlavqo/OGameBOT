"""
Main — start panelu WWW + bota OGame.

  python main_ogamebot.py
  python main_ogamebot.py --no-bot     tylko panel (bez autostartu bota)

Panel: http://127.0.0.1:8766/
Tray:  pythonw tray_launcher.py
"""

from __future__ import annotations

import argparse
import multiprocessing


def main() -> None:
    parser = argparse.ArgumentParser(description="OGameBOT")
    parser.add_argument(
        "--no-bot",
        action="store_true",
        help="tylko panel — bot startuje dopiero po przycisku Start",
    )
    parser.add_argument(
        "--tray",
        action="store_true",
        help="ikona w zasobniku (osobny proces)",
    )
    args = parser.parse_args()

    if args.tray:
        from tray_launcher import main as tray_main

        tray_main()
        return

    from backend.web.server import run_web

    # Domyślnie: panel + autostart bota z ustawień (jak Plemiona)
    run_web(autostart=not args.no_bot)


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
