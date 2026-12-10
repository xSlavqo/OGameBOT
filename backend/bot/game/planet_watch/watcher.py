"""Odczyt paska planet — live albo pamięć."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.game.planet_watch.parser import parse_planets_from_page
from backend.bot.game.planet_watch.store import mark_memory, save_planets
from backend.bot.log import logger

_MIN_LIVE_GAP_S = 6.0
_last_live_at = 0.0


def tick_planet_watch(context) -> dict[str, Any]:
    global _last_live_at
    page = find_game_page(context)
    if page is None:
        mark_memory()
        return {"ok": False, "reason": "no_game_page", "source": "memory"}

    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        mark_memory()
        return {"ok": False, "reason": "not_on_game", "source": "memory"}

    now = time.time()
    if now - _last_live_at < _MIN_LIVE_GAP_S:
        return {"ok": True, "reason": "throttle", "source": "cache"}

    try:
        data = parse_planets_from_page(page)
    except Exception as exc:
        logger.debug("planet_watch: parse — %s", exc)
        mark_memory()
        return {"ok": False, "reason": f"parse:{exc}", "source": "memory"}

    if not data.get("planets"):
        mark_memory()
        return {"ok": False, "reason": "empty", "source": "memory"}

    _last_live_at = now
    save_planets(data, source="live")
    return {
        "ok": True,
        "reason": "live",
        "source": "live",
        "count": len(data["planets"]),
    }
