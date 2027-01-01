"""
Cykl odczytu eventlisty.

Gdy karta gry / eventbox dostępne → live.
Gdy inna karta / pauza / przeładowanie / błąd → memory (countdown z arrival_time).
Pusta eventlista przy aktywnych lotach w pamięci = chwilowy brak, nie kasujemy.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url, reload_page
from backend.bot.core.control import control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_page
from backend.bot.game.fleet_watch.store import (
    get_live_snapshot,
    has_active_fleets,
    has_any_fleets,
    mark_memory,
    remember_eventlist_time_delta,
    save_fleets,
    sync_live_fleets,
)
from backend.bot.log import logger

# nie spamuj DOM co 0.3 s
_MIN_LIVE_GAP_S = 4.0
_last_live_at = 0.0
# kolonizacja (misja 7) dobiła do celu → F5 po 5 s (nowa planeta na pasku)
_colonize_flying: set[str] = set()
_colonize_f5_at: float | None = None
_colonize_f5_seen: set[str] = set()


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
        _maybe_f5_colonize_arrive(page, trips=None)
        return {"ok": True, "reason": "throttle", "source": "cache"}

    try:
        parsed = parse_event_fleets_from_page(page)
    except Exception as exc:
        logger.debug("fleet_watch: parse — %s", exc)
        mark_memory()
        return {"ok": False, "reason": f"parse:{exc}", "source": "memory"}

    ready = bool(parsed.get("ready"))
    fleets = list(parsed.get("fleets") or [])
    remember_eventlist_time_delta(parsed.get("time_delta_ms"))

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
        sync_live_fleets(fleets, page=page)
    else:
        save_fleets(fleets, source="live", page=page)

    snap = get_live_snapshot()
    _maybe_f5_colonize_arrive(page, list(snap.get("trips") or []))

    return {
        "ok": True,
        "reason": "live",
        "source": "live",
        "count": len(fleets),
    }


def _colonize_trip_key(trip: dict[str, Any]) -> str:
    return str(trip.get("trip_id") or trip.get("event_id") or "")


def _own_colonize_outbound(trips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Własna kolonizacja w drodze na cel (nie powrót)."""
    out: list[dict[str, Any]] = []
    for t in trips or []:
        if not t.get("is_own", True):
            continue
        if int(t.get("mission_type") or 0) != 7:
            continue
        if str(t.get("phase") or "") == "return":
            continue
        out.append(t)
    return out


def _maybe_f5_colonize_arrive(page, trips: list[dict[str, Any]] | None) -> None:
    """Kolonizacja osiągnęła cel w Ruchu floty (0sek. albo zniknęła) → F5 po 5 s."""
    global _colonize_flying, _colonize_f5_at, _colonize_f5_seen

    now = time.time()
    if trips is not None:
        rows = _own_colonize_outbound(trips)
        live_keys = {_colonize_trip_key(t) for t in rows if _colonize_trip_key(t)}
        flying = set()
        arrived = set()
        for t in rows:
            key = _colonize_trip_key(t)
            if not key:
                continue
            if int(t.get("active_eta_s") or 0) > 0:
                flying.add(key)
            else:
                arrived.add(key)
        vanished = _colonize_flying - live_keys
        new_hit = (arrived | vanished) - _colonize_f5_seen
        if new_hit:
            _colonize_f5_seen |= new_hit
            if _colonize_f5_at is None:
                _colonize_f5_at = now + 5.0
                logger.info("Kolonizacja: cel w Ruchu floty — F5 za 5 s")
        _colonize_flying = flying
        _colonize_f5_seen &= live_keys | vanished | (
            set() if _colonize_f5_at is None else _colonize_f5_seen
        )

    if _colonize_f5_at is None or now < _colonize_f5_at:
        return
    if page is None:
        _colonize_f5_at = now + 5.0
        return
    logger.info("Kolonizacja: F5 po dojściu do celu")
    try:
        control.set_state(STATE_RUNNING, "kolonizacja — F5")
    except Exception:
        pass
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("kolonizacja F5: %s", exc)
    _colonize_f5_at = None
    try:
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except Exception:
        pass


def refresh_eventlist_now(page) -> dict[str, Any]:
    """
    Po wysyłce / powrocie ekspo: getAjaxEventbox + parse.
    Omija throttle tick_fleet_watch.
    """
    global _last_live_at
    from backend.bot.game.fleet_watch.eventbox import apply_eventbox_and_parse

    info = apply_eventbox_and_parse(page)
    if info.get("ok"):
        _last_live_at = time.time()
    return info
