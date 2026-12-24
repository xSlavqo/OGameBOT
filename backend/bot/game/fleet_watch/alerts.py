"""Ping Discord + budzenie gry przy obcym ataku / szpiegu. Własne floty — cisza."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.log import logger

# event_id → ostatni ping (unix)
_announced: dict[str, float] = {}

# atak / ACS / szpieg / niszcz
_ALERT_MISSIONS = {1, 2, 6, 9}


def notify_new_hostiles(
    prev: list[dict[str, Any]],
    current: list[dict[str, Any]],
    *,
    now: int | None = None,
    page=None,
) -> None:
    """
    Tylko obce floty (atak / ACS / szpieg / niszcz, nie powrót).
    Własne / przyjazne / ekspo — bez pingów, bez zmiany karty.
    Nowy lot → Discord @everyone + karta Ruch floty + okno gry na wierzch.
    Nadal na liście → sam ping co attack_ping_repeat_m (bez skakania po UI).
    """
    _ = prev  # porównanie id idzie przez _announced
    ts = int(now if now is not None else time.time())
    repeat_s = max(30.0, float(settings.attack_ping_repeat_m or 3.0) * 60.0)

    live_ids: set[str] = set()
    woke = False
    for f in current:
        if not _is_inbound_hostile(f):
            continue
        hid = _hostile_id(f)
        if not hid:
            continue
        live_ids.add(hid)
        last = _announced.get(hid)
        if last is None:
            _announced[hid] = float(ts)
            _ping_attack(f, ts, repeat=False)
            if page is not None and not woke:
                _wake_game_for_attack(page)
                woke = True
            continue
        if (ts - last) >= repeat_s:
            _announced[hid] = float(ts)
            _ping_attack(f, ts, repeat=True)

    for old in list(_announced):
        if old not in live_ids:
            _announced.pop(old, None)


def attack_active() -> bool:
    """True gdy mamy aktywny (nieodwołany) atak na liście pingów."""
    return bool(_announced)


def _is_inbound_hostile(fleet: dict[str, Any]) -> bool:
    # Własne / przyjazne / bez relation → nie.
    if str(fleet.get("relation") or "") != "hostile":
        return False
    if fleet.get("is_own"):
        return False
    if fleet.get("return_flight"):
        return False
    mission = int(fleet.get("mission_type") or 0)
    return mission in _ALERT_MISSIONS


def _hostile_id(fleet: dict[str, Any]) -> str:
    eid = str(fleet.get("event_id") or "").strip()
    if eid:
        return eid
    return "|".join(
        [
            str(int(fleet.get("mission_type") or 0)),
            str(fleet.get("origin_coords") or ""),
            str(fleet.get("dest_coords") or ""),
            str(int(fleet.get("arrival_time") or 0)),
        ]
    )


def _ping_attack(fleet: dict[str, Any], now: int, *, repeat: bool) -> None:
    origin = str(fleet.get("origin_name") or "?").strip() or "?"
    o_coords = str(fleet.get("origin_coords") or "?")
    dest = str(fleet.get("dest_name") or "?").strip() or "?"
    d_coords = str(fleet.get("dest_coords") or "?")
    mission = int(fleet.get("mission_type") or 0)
    kind = {1: "ATAK", 2: "ACS ATAK", 6: "SZPIEG", 9: "NISZCZ"}.get(
        mission, "ATAK"
    )

    arrival = int(fleet.get("arrival_time") or 0)
    eta_s = max(0, arrival - now) if arrival else int(fleet.get("eta_s") or 0)
    from backend.bot.game.fleet_watch.store import format_eta

    eta = format_eta(eta_s)

    ships = fleet.get("ships") if isinstance(fleet.get("ships"), dict) else {}
    if ships:
        ships_txt = " · ".join(f"{k}: {v}" for k, v in ships.items())
    else:
        total = int(fleet.get("ships_total") or 0)
        ships_txt = f"statki: {total}" if total else "skład nieznany"

    prefix = f"{kind} (nadal)!" if repeat else f"{kind}!"
    msg = (
        f"{prefix} {origin} [{o_coords}] -> {dest} [{d_coords}] "
        f"| ETA {eta} | {ships_txt}"
    )
    try:
        logger.notify(msg, ping=True, kind="alert")
    except Exception as exc:
        logger.debug("fleet alert discord: %s", exc)


def _wake_game_for_attack(page) -> None:
    """
    Tylko przy nowym obcym ataku: Ruch floty + okno na wierzch.
    Własne loty nigdy tu nie wchodzą (_is_inbound_hostile).
    """
    try:
        from backend.bot.game.nav.left import go_to_fleet_movement

        if go_to_fleet_movement(page):
            logger.info("Atak: otwarto Ruch floty")
        else:
            logger.info("Atak: nie otwarto Ruchu floty")
    except Exception as exc:
        logger.debug("atak: ruch floty — %s", exc)

    try:
        page.bring_to_front()
    except Exception as exc:
        logger.debug("atak: bring_to_front — %s", exc)

    try:
        cdp = page.context.new_cdp_session(page)
        info = cdp.send("Browser.getWindowForTarget")
        window_id = info.get("windowId")
        if window_id is None:
            return
        # Sam maximize — bez normal→maximized (mniej „pingu” okna).
        cdp.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "maximized"}},
        )
    except Exception as exc:
        logger.debug("atak: okno Chrome — %s", exc)
