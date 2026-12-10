"""Ping Discord przy nowym wrogim ataku."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.log import logger

# event_id już zgłoszone (bez powtórek przy sync)
_announced: set[str] = set()

_ATTACK_MISSIONS = {1, 2, 9}


def notify_new_hostiles(
    prev: list[dict[str, Any]],
    current: list[dict[str, Any]],
    *,
    now: int | None = None,
) -> None:
    """
    Nowe wrogie loty (atak / ACS / niszcz, nie powrót) → Discord @everyone.
    """
    ts = int(now if now is not None else time.time())
    prev_ids = {_hostile_id(f) for f in prev if _is_inbound_hostile(f)}
    prev_ids.discard("")

    live_ids: set[str] = set()
    for f in current:
        if not _is_inbound_hostile(f):
            continue
        hid = _hostile_id(f)
        if not hid:
            continue
        live_ids.add(hid)
        if hid in prev_ids or hid in _announced:
            continue
        _announced.add(hid)
        _ping_attack(f, ts)

    # zniknęły z listy → wolno znów pingnąć przy kolejnym takim samym id
    for old in list(_announced):
        if old not in live_ids:
            _announced.discard(old)


def _is_inbound_hostile(fleet: dict[str, Any]) -> bool:
    if str(fleet.get("relation") or "") != "hostile":
        return False
    if fleet.get("return_flight"):
        return False
    mission = int(fleet.get("mission_type") or 0)
    return mission in _ATTACK_MISSIONS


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


def _ping_attack(fleet: dict[str, Any], now: int) -> None:
    origin = str(fleet.get("origin_name") or "?").strip() or "?"
    o_coords = str(fleet.get("origin_coords") or "?")
    dest = str(fleet.get("dest_name") or "?").strip() or "?"
    d_coords = str(fleet.get("dest_coords") or "?")
    mission = int(fleet.get("mission_type") or 0)
    kind = {1: "ATAK", 2: "ACS ATAK", 9: "NISZCZ"}.get(mission, "ATAK")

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

    msg = (
        f"{kind}! {origin} [{o_coords}] -> {dest} [{d_coords}] "
        f"| ETA {eta} | {ships_txt}"
    )
    try:
        logger.notify(msg, ping=True)
    except Exception as exc:
        logger.debug("fleet alert discord: %s", exc)
