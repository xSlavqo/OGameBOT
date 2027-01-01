"""
Cykliczne liczniki flot (hostile/neutral/friendly).

Routine tick: cichy fetch JSON — bez getAjaxEventbox (nie odświeża UI listy lotów).
Po ekspo / gdy trzeba świeżą listę: apply_eventbox_and_parse → getAjaxEventbox + DOM.
"""

from __future__ import annotations

import random
import time
from typing import Any
from urllib.parse import urlparse

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.core.session.activity import mark_activity
from backend.bot.core.state.settings import settings
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_page
from backend.bot.game.fleet_watch.store import (
    get_eventbox_state,
    has_any_fleets,
    remember_eventlist_time_delta,
    save_eventbox_counters,
    save_fleets,
    sync_live_fleets,
)
from backend.bot.log import logger

_next_poll_at = 0.0
_was_alert_mode = False


def _eventbox_fetch_url(page) -> str:
    """URL fetchEventBox względem bieżącej karty gry."""
    try:
        href = str(page.url or "")
    except Exception:
        href = ""
    base = ""
    try:
        parsed = urlparse(href)
        if parsed.scheme and parsed.netloc:
            base = f"{parsed.scheme}://{parsed.netloc}"
    except Exception:
        base = ""
    path = "/game/index.php?page=componentOnly&component=eventList&action=fetchEventBox&ajax=1"
    return f"{base}{path}" if base else path


def poll_eventbox(page, *, refresh_ui: bool = False) -> dict[str, Any] | None:
    """
    Liczniki flot. Domyślnie cichy fetch (bez odświeżania eventlisty w DOM).
    refresh_ui=True → getAjaxEventbox() jak w grze (po ekspo / gdy trzeba listę).
    """
    if refresh_ui:
        return _poll_eventbox_via_game_js(page)
    return _poll_eventbox_silent(page)


def _poll_eventbox_silent(page) -> dict[str, Any] | None:
    """HTTP fetch JSON — nie woła reloadEventbox, nie rusza UI lotów."""
    url = _eventbox_fetch_url(page)
    try:
        resp = page.request.get(
            url,
            headers={"X-Requested-With": "XMLHttpRequest"},
            timeout=8000,
        )
        data = resp.json()
    except Exception as exc:
        logger.debug("eventbox silent: %s — fallback JS", exc)
        return _poll_eventbox_via_game_js(page)

    if not isinstance(data, dict):
        return None
    return _counters_from_payload(page, data)


def _poll_eventbox_via_game_js(page) -> dict[str, Any] | None:
    """getAjaxEventbox — odświeża liczniki i DOM listy (używane po ekspo)."""
    try:
        with page.expect_response(
            lambda r: "fetchEventBox" in (r.url or ""),
            timeout=8000,
        ) as info:
            page.evaluate(
                """() => {
                    if (typeof getAjaxEventbox === 'function') getAjaxEventbox();
                }"""
            )
        resp = info.value
        data = resp.json()
    except Exception as exc:
        logger.debug("eventbox poll: %s", exc)
        return None

    if not isinstance(data, dict):
        return None
    return _counters_from_payload(page, data)


def _counters_from_payload(page, data: dict[str, Any]) -> dict[str, Any]:
    token = data.get("newAjaxToken")
    if token:
        try:
            page.evaluate(
                "(t) => { if (typeof window.token !== 'undefined') window.token = t; }",
                str(token),
            )
        except Exception:
            pass

    out = {
        "hostile": int(data.get("hostile") or 0),
        "neutral": int(data.get("neutral") or 0),
        "friendly": int(data.get("friendly") or 0),
    }
    mark_activity()
    return out


def apply_eventbox_and_parse(page) -> dict[str, Any]:
    """
    Poll z odświeżeniem UI → parse eventlisty → zapis.
    Tylko gdy naprawdę potrzeba świeżej listy (np. powrót ekspo).
    """
    counters = poll_eventbox(page, refresh_ui=True)
    if counters is None:
        return {"ok": False, "reason": "poll_failed", "own_expo_count": -1}

    save_eventbox_counters(counters)
    time.sleep(random.uniform(1.0, 2.0))

    try:
        parsed = parse_event_fleets_from_page(page)
    except Exception as exc:
        logger.debug("eventbox parse: %s", exc)
        return {
            "ok": False,
            "reason": f"parse:{exc}",
            "counters": counters,
            "own_expo_count": -1,
        }

    fleets = list(parsed.get("fleets") or [])
    remember_eventlist_time_delta(parsed.get("time_delta_ms"))
    if fleets and has_any_fleets():
        sync_live_fleets(fleets, page=page)
    else:
        save_fleets(fleets, source="live", page=page)

    own_expo = _count_own_expos(fleets)
    return {
        "ok": True,
        "reason": "ok",
        "counters": counters,
        "count": len(fleets),
        "own_expo_count": own_expo,
    }


def tick_eventbox(context) -> dict[str, Any]:
    """Jeden tick harmonogramu — ciche liczniki, bez odświeżania listy lotów."""
    global _next_poll_at, _was_alert_mode

    from backend.bot.game.fleet_watch.alerts import attack_active

    alert = attack_active()
    if alert and not _was_alert_mode:
        _next_poll_at = 0.0
        logger.info("Eventbox: tryb ataku — częstsze odświeżanie")
    elif not alert and _was_alert_mode:
        logger.info("Eventbox: koniec trybu ataku")
        _roll_next(alert=False)
    _was_alert_mode = alert

    now = time.time()
    if _next_poll_at <= 0:
        _roll_next(alert=alert)
        return {"ok": True, "reason": "scheduled"}

    if now < _next_poll_at:
        return {"ok": True, "reason": "wait", "next_at": _next_poll_at}

    page = find_game_page(context)
    if page is None:
        _roll_next(alert=alert)
        return {"ok": False, "reason": "no_game_page"}

    try:
        url = str(page.url or "")
    except Exception:
        _roll_next(alert=alert)
        return {"ok": False, "reason": "url_error"}

    if not is_game_url(url):
        _roll_next(alert=alert)
        return {"ok": False, "reason": "not_on_game"}

    counters = poll_eventbox(page, refresh_ui=False)
    if counters is None:
        _roll_next(alert=alert)
        return {"ok": False, "reason": "poll_failed"}

    save_eventbox_counters(counters)
    # Przy obcym ataku (licznik) — pełne odświeżenie listy, żeby alerts dostały wiersze.
    if int(counters.get("hostile") or 0) > 0:
        result = apply_eventbox_and_parse(page)
        _roll_next(alert=attack_active())
        if result.get("ok"):
            c = result.get("counters") or counters
            logger.debug(
                "eventbox: h=%s n=%s f=%s fleets=%s",
                c.get("hostile"),
                c.get("neutral"),
                c.get("friendly"),
                result.get("count"),
            )
        return result

    _roll_next(alert=attack_active())
    logger.debug(
        "eventbox: h=%s n=%s f=%s (cichy)",
        counters.get("hostile"),
        counters.get("neutral"),
        counters.get("friendly"),
    )
    return {"ok": True, "reason": "silent", "counters": counters}


def get_eventbox_timer() -> dict[str, Any]:
    """Dla panelu: liczniki + następny termin + tryb ataku."""
    from backend.bot.game.fleet_watch.alerts import attack_active

    state = get_eventbox_state()
    return {
        "hostile": int(state.get("hostile") or 0),
        "neutral": int(state.get("neutral") or 0),
        "friendly": int(state.get("friendly") or 0),
        "updated_at": float(state.get("updated_at") or 0),
        "next_at": float(_next_poll_at or 0),
        "alert_mode": bool(attack_active()),
    }


def _roll_next(*, alert: bool) -> None:
    global _next_poll_at
    if alert:
        lo = float(settings.eventbox_alert_min_m or 1.0)
        hi = float(settings.eventbox_alert_max_m or 3.0)
    else:
        lo = float(settings.eventbox_interval_min_m or 10.0)
        hi = float(settings.eventbox_interval_max_m or 15.0)
    if hi < lo:
        lo, hi = hi, lo
    gap_m = random.uniform(lo, hi)
    _next_poll_at = time.time() + gap_m * 60.0
    logger.debug(
        "eventbox: następny za ~%.0f min (alert=%s)",
        gap_m,
        alert,
    )


def _count_own_expos(fleets: list[dict[str, Any]]) -> int:
    """Unikalne własne ekspo (po fleet_id, inaczej event_id)."""
    seen: set[str] = set()
    for f in fleets:
        if int(f.get("mission_type") or 0) != 15:
            continue
        if not f.get("is_own", True):
            continue
        fid = str(f.get("fleet_id") or "").strip()
        if fid:
            seen.add(f"f:{fid}")
            continue
        eid = str(f.get("event_id") or "").strip()
        if eid:
            seen.add(f"e:{eid}")
    return len(seen)
