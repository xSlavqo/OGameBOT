"""
Cykliczne getAjaxEventbox() — świeże liczniki flot bez F5.

Harmonogram: 10–15 min normalnie, 1–3 min przy ataku.
"""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.core.session.activity import mark_activity
from backend.bot.core.state.settings import settings
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_page
from backend.bot.game.fleet_watch.store import (
    get_eventbox_state,
    has_any_fleets,
    save_eventbox_counters,
    save_fleets,
    sync_live_fleets,
)
from backend.bot.log import logger

_next_poll_at = 0.0
_was_alert_mode = False


def poll_eventbox(page) -> dict[str, Any] | None:
    """
    Wywołaj getAjaxEventbox() i złap odpowiedź fetchEventBox.
    Zwraca {hostile, neutral, friendly} albo None.
    """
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
    Poll eventbox → krótka pauza → parse eventlisty → zapis do store.
    Zwraca status + own_expo_count.
    """
    counters = poll_eventbox(page)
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
    if fleets and has_any_fleets():
        sync_live_fleets(fleets)
    else:
        save_fleets(fleets, source="live")

    own_expo = _count_own_expos(fleets)
    return {
        "ok": True,
        "reason": "ok",
        "counters": counters,
        "count": len(fleets),
        "own_expo_count": own_expo,
    }


def tick_eventbox(context) -> dict[str, Any]:
    """Jeden tick harmonogramu — wywołuje eventbox gdy minął termin."""
    global _next_poll_at, _was_alert_mode

    from backend.bot.game.fleet_watch.alerts import attack_active

    alert = attack_active()
    if alert and not _was_alert_mode:
        _next_poll_at = 0.0
        logger.notify("Eventbox: tryb ataku — częstsze odświeżanie")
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

    result = apply_eventbox_and_parse(page)
    _roll_next(alert=attack_active())
    if result.get("ok"):
        c = result.get("counters") or {}
        logger.debug(
            "eventbox: h=%s n=%s f=%s fleets=%s",
            c.get("hostile"),
            c.get("neutral"),
            c.get("friendly"),
            result.get("count"),
        )
    return result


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
    # czasem dłuższa przerwa (nie w trybie ataku)
    if not alert and random.random() < 0.1:
        gap_m += random.uniform(5.0, 15.0)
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
            # event_id bywa osobny dla dolot/hold/return — bez fleet_id licz wiersze ostrożnie
            seen.add(f"e:{eid}")
    return len(seen)
