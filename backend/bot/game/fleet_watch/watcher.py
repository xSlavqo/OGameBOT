"""
Cykl odczytu eventlisty.

Gdy karta gry / eventbox dostępne → live.
Gdy inna karta / pauza / przeładowanie / błąd → memory (countdown z arrival_time).
Pusta eventlista przy aktywnych lotach w pamięci = chwilowy brak, nie kasujemy.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_page
from backend.bot.game.fleet_watch.store import (
    has_active_fleets,
    has_any_fleets,
    mark_memory,
    save_fleets,
    sync_live_fleets,
)
from backend.bot.log import logger

# nie spamuj DOM co 0.3 s
_MIN_LIVE_GAP_S = 4.0
_last_live_at = 0.0


def tick_fleet_watch(context) -> dict[str, Any]:
    """
    Jedna próba odczytu. Zwraca krótki status dla logów/silnika.
    """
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
        parsed = parse_event_fleets_from_page(page)
    except Exception as exc:
        logger.debug("fleet_watch: parse — %s", exc)
        mark_memory()
        return {"ok": False, "reason": f"parse:{exc}", "source": "memory"}

    ready = bool(parsed.get("ready"))
    fleets = list(parsed.get("fleets") or [])

    # DOM jeszcze nie gotowy (reload) → pamięć
    if not ready:
        mark_memory()
        return {"ok": False, "reason": "eventlist_not_ready", "source": "memory"}

    # Pusta lista, a w pamięci lecą floty → chwilowy brak, nie kasuj
    if not fleets and has_active_fleets():
        mark_memory()
        return {
            "ok": False,
            "reason": "empty_keep_memory",
            "source": "memory",
        }

    _last_live_at = now
    if fleets and has_any_fleets():
        sync_live_fleets(fleets)
    else:
        save_fleets(fleets, source="live")

    return {
        "ok": True,
        "reason": "live",
        "source": "live",
        "count": len(fleets),
    }


def refresh_eventlist_now(page) -> dict[str, Any]:
    """
    Po wysyłce floty: poproś OGame o AJAX eventlisty i wczytaj do store.
    Omija throttle tick_fleet_watch.
    """
    global _last_live_at
    try:
        page.evaluate(
            """() => {
                try {
                    if (typeof getAjaxEventbox === 'function') getAjaxEventbox();
                } catch (e) {}
                try {
                    if (typeof refreshFleetEvents === 'function') refreshFleetEvents(true);
                } catch (e) {}
                try {
                    if (typeof updateEventBox === 'function') updateEventBox();
                } catch (e) {}
            }"""
        )
    except Exception as exc:
        logger.debug("fleet_watch refresh ajax: %s", exc)

    time.sleep(1.2)

    try:
        parsed = parse_event_fleets_from_page(page)
    except Exception as exc:
        logger.debug("fleet_watch refresh parse: %s", exc)
        return {"ok": False, "reason": f"parse:{exc}", "count": 0}

    fleets = list(parsed.get("fleets") or [])
    if not parsed.get("ready") and not fleets:
        return {"ok": False, "reason": "not_ready", "count": 0}

    _last_live_at = time.time()
    if fleets and has_any_fleets():
        sync_live_fleets(fleets)
    else:
        save_fleets(fleets, source="live")

    return {"ok": True, "reason": "refresh", "count": len(fleets)}
