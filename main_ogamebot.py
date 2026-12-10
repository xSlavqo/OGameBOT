"""
Main — start panelu WWW + bota OGame.

  python main_ogamebot.py
  python main_ogamebot.py --no-bot     tylko panel (bez autostartu)

Panel: http://127.0.0.1:8766/
"""

from __future__ import annotations

import argparse


def main() -> None:
    parser = argparse.ArgumentParser(description="OGameBOT")
    parser.add_argument(
        "--no-bot",
        action="store_true",
        help="tylko panel — bot startuje dopiero po przycisku Start",
    )
    parser.add_argument(
        "--autostart",
        action="store_true",
        help="od razu Start po otwarciu panelu",
    )
    args = parser.parse_args()

    from backend.web.server import run_web

    # Domyślnie: panel + Start ręcznie (--no-bot to samo; --autostart = sam start)
    run_web(autostart=bool(args.autostart) and not args.no_bot)


if __name__ == "__main__":
    main()
