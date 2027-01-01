"""
Żywy skan flot: fleetdispatch na każdej planecie i księżycu.

Nie wysyła flot. Czeka na ciszę FS oraz koniec wysyłki wypraw / dosyłu.
Przycisk tylko wymusza odczyt. Skład ląduje w obiekcie planety/księżyca.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.fleet.fs_gather import list_places
from backend.bot.log import logger

_want_scan = False
_busy = False
_queue: list[str] = []
_done = 0
_total = 0
_wait_reason = ""
_last_error = ""
_current_id = ""
_last_scan_at = 0.0


def request_fleet_scan() -> dict[str, Any]:
    """Przycisk WWW: skan w najbliższej wolnej chwili."""
    global _want_scan, _wait_reason, _last_error
    _want_scan = True
    _wait_reason = "w kolejce"
    _last_error = ""
    logger.info("Skan flot: w kolejce (przycisk WWW)")
    return {"ok": True, "queued": True, "status": scan_status_payload()}


def scan_busy() -> bool:
    return bool(_busy)


def _block_reason() -> str:
    try:
        from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

        if fs_landing_quiet():
            return "cisza przed lądowaniem FS"
    except Exception:
        pass
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy, get_expedition_timer

        if expeditions_busy() or str((get_expedition_timer() or {}).get("phase") or "") == "sending":
            return "wysyłka wypraw"
    except Exception:
        pass
    try:
        from backend.bot.game.fleet.tick import dispatch_busy

        if dispatch_busy():
            return "wysyłka dosyłu"
    except Exception:
        pass
    return ""


def _places_from_account() -> tuple[float, dict[str, Any]]:
    try:
        from backend.bot.game.account.store import load_account

        account = load_account()
    except Exception:
        return 0.0, {}
    places: dict[str, Any] = {}
    latest = 0.0
    for row in list_places(account):
        at = float(row.get("ships_at") or 0)
        places[str(row["id"])] = {
            "id": str(row["id"]),
            "ships": dict(row.get("ships") or {}),
            "deuterium": int(row.get("deuterium") or 0),
            "at": at,
        }
        if at > latest:
            latest = at
    return latest, places


def scan_status_payload() -> dict[str, Any]:
    latest, places = _places_from_account()
    reason = _block_reason() if _want_scan or _busy else ""
    waiting = bool((_want_scan or _busy) and (reason or _wait_reason))
    text = ""
    if _busy:
        text = f"skanuję {_done}/{_total}"
        if _current_id:
            text += f" · {_current_id}"
    elif _want_scan and reason:
        text = f"czekam: {reason}"
    elif _want_scan:
        text = "czekam na wolną chwilę"
    elif _last_error:
        text = _last_error
    elif latest > 0 or _last_scan_at > 0:
        text = "ostatni skan zapisany"
    return {
        "queued": bool(_want_scan),
        "busy": bool(_busy),
        "waiting": waiting,
        "wait_reason": reason or _wait_reason,
        "text": text,
        "done": int(_done),
        "total": int(_total),
        "current_id": _current_id,
        "at": float(latest or _last_scan_at or 0),
        "ver": 0,
        "places": places,
        "error": _last_error,
    }


def _read_one(page, place_id: str) -> dict[str, Any]:
    from backend.bot.game.expeditions.ui import open_fleet_page, switch_home_planet
    from backend.bot.game.fleet.send import scan_fleetdispatch

    switch_home_planet(page, place_id)
    open_fleet_page(page)
    # scan_fleetdispatch sam zapisuje skład i deuter na obiekcie.
    scan = scan_fleetdispatch(page)
    try:
        from backend.bot.game.fleet_watch.store import save_fleet_slots

        save_fleet_slots(
            fleet_max=int(scan.get("maxFleetCount") or 0),
            expedition_max=int(scan.get("maxExpeditionCount") or 0),
        )
    except Exception:
        pass
    return scan


def tick_fleet_scan(context) -> dict[str, Any]:
    """Jedno miejsce na tick — reszta w kolejnych pętlach, gdy jest wolna chwila."""
    global _want_scan, _busy, _queue, _done, _total, _wait_reason, _last_error, _current_id
    global _last_scan_at

    if not _want_scan and not _busy:
        return {"ok": True, "reason": "idle"}

    reason = _block_reason()
    if reason:
        _wait_reason = reason
        return {"ok": True, "reason": reason, "waiting": True}

    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.core.control import StopRequested, control
    from backend.bot.game.account.store import load_account

    page = find_game_page(context)
    if page is None:
        _wait_reason = "brak karty gry"
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        _wait_reason = "nie jesteśmy w grze"
        return {"ok": False, "reason": "not_on_game"}

    if not _queue:
        try:
            account = load_account()
        except Exception:
            account = None
        places = list_places(account) if account is not None else []
        _queue = [str(p["id"]) for p in places]
        _total = len(_queue)
        _done = 0
        if not _queue:
            _want_scan = False
            _busy = False
            _wait_reason = ""
            return {"ok": False, "reason": "brak miejsc"}

    _busy = True
    _want_scan = True
    _wait_reason = ""
    place_id = _queue[0]
    _current_id = place_id
    try:
        control.raise_if_any_stop()
        _read_one(page, place_id)
        _queue.pop(0)
        _done += 1
        _last_scan_at = time.time()
        logger.info("Skan flot: %s (%s/%s)", place_id, _done, _total)
    except StopRequested:
        _busy = False
        raise
    except Exception as exc:
        _last_error = f"błąd skanu {place_id}: {exc}"
        logger.debug("skan flot %s: %s", place_id, exc)
        _queue.pop(0)
        _done += 1
    if not _queue:
        _busy = False
        _want_scan = False
        _current_id = ""
        _wait_reason = ""
        logger.info("Skan flot: koniec, miejsc %s", _total)
    return scan_status_payload()


def reset_fleet_scan_memory() -> None:
    global _want_scan, _busy, _queue, _done, _total, _wait_reason, _last_error, _current_id
    global _last_scan_at
    _want_scan = False
    _busy = False
    _queue = []
    _done = 0
    _total = 0
    _wait_reason = ""
    _last_error = ""
    _current_id = ""
    _last_scan_at = 0.0
