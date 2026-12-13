"""Tick pętli: skan Imperium tylko na zlecenie z panelu."""

from __future__ import annotations

import time

from backend.bot.browser.chrome import find_game_page
from backend.bot.core.control import StopRequested
from backend.bot.core.session.errors import SessionLost
from backend.bot.game.empire.scan import scan_empire
from backend.bot.game.empire.store import consume_request, save_empire, set_status
from backend.bot.log import logger


def tick_empire(context) -> None:
    if not consume_request():
        return

    page = find_game_page(context)
    if page is None:
        set_status("error", "brak karty gry")
        return

    set_status("scanning", "otwieram Imperium")
    try:
        result = scan_empire(page)
    except (StopRequested, SessionLost):
        set_status("error", "przerwano")
        raise
    except Exception as exc:
        logger.warning("Imperium: skan nieudany — %s", exc)
        set_status("error", f"skan nieudany: {exc}")
        return

    raw = result.pop("raw")
    result["updated_at"] = time.time()
    save_empire(result, raw)
    set_status("idle", f"planety: {len(result['planets'])}, księżyce: {len(result['moons'])}")
    logger.info("Imperium: odczytano %d planet, %d księżyców", len(result["planets"]), len(result["moons"]))
