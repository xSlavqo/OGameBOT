"""Czasy obiektów konta: odczyt, kolejki, magazyn. Bez zgadywania startu."""

from __future__ import annotations

import time
from typing import Any

_RES = ("metal", "crystal", "deuterium")


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def queue_times(row: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """start_at / end_at. Start z gry, albo z znanego czasu trwania. Inaczej null."""
    item = row if isinstance(row, dict) else {}
    start = _float(item.get("start_at") or item.get("start"))
    end = _float(item.get("end_at") or item.get("end"))
    seconds = _float(item.get("seconds"))
    start_at = start if start > 0 else None
    end_at = end if end > 0 else None
    if start_at is None and end_at is not None and seconds > 0:
        start_at = end_at - seconds
    return start_at, end_at


def stamp_queue(rows: Any) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        item = dict(row)
        start_at, end_at = queue_times(item)
        item["start_at"] = start_at
        item["end_at"] = end_at
        out.append(item)
    return out


def store_full_at(
    stock: dict[str, Any] | None,
    cap: dict[str, Any] | None,
    hourly: dict[str, Any] | None,
    *,
    now: float | None = None,
) -> dict[str, float | None]:
    """0 = już pełny, null = brak danych albo brak produkcji, inaczej unix."""
    moment = time.time() if now is None else float(now)
    have = stock if isinstance(stock, dict) else {}
    limit = cap if isinstance(cap, dict) else {}
    rate = hourly if isinstance(hourly, dict) else {}
    out: dict[str, float | None] = {}
    for key in _RES:
        amount = int(have.get(key) or 0)
        storage = int(limit.get(key) or 0)
        prod = float(rate.get(key) or 0)
        if storage <= 0:
            out[key] = None
        elif amount >= storage:
            out[key] = 0.0
        elif prod <= 0:
            out[key] = None
        else:
            hours = (storage - amount) / prod
            out[key] = moment + hours * 3600.0
    return out


def planet_time_fields(planet: Any, *, now: float | None = None) -> dict[str, Any]:
    hourly = {}
    try:
        hourly = planet.effective_hourly() or {}
    except Exception:
        hourly = getattr(planet, "hourly", None) or {}
    stock = {
        "metal": int(getattr(planet, "metal", 0) or 0),
        "crystal": int(getattr(planet, "crystal", 0) or 0),
        "deuterium": int(getattr(planet, "deuterium", 0) or 0),
    }
    cap = dict(getattr(planet, "storage", None) or {})
    res_at = float(getattr(planet, "resources_at", 0) or 0)
    fleet_at = float(getattr(planet, "ships_at", 0) or 0)
    return {
        "res_read_at": res_at or None,
        "fleet_read_at": fleet_at or None,
        "store_full_at": store_full_at(stock, cap, hourly, now=now),
    }


def moon_time_fields(moon: Any, *, now: float | None = None) -> dict[str, Any]:
    stock = {
        "metal": int(getattr(moon, "metal", 0) or 0),
        "crystal": int(getattr(moon, "crystal", 0) or 0),
        "deuterium": int(getattr(moon, "deuterium", 0) or 0),
    }
    cap = {
        "metal": int(getattr(moon, "storage_metal", 0) or 0),
        "crystal": int(getattr(moon, "storage_crystal", 0) or 0),
        "deuterium": int(getattr(moon, "storage_deuterium", 0) or 0),
    }
    res_at = float(
        getattr(moon, "resources_at", 0)
        or getattr(moon, "scanned_at", 0)
        or 0
    )
    fleet_at = float(getattr(moon, "ships_at", 0) or 0)
    return {
        "res_read_at": res_at or None,
        "fleet_read_at": fleet_at or None,
        "scanned_at": fleet_at or res_at or None,
        "store_full_at": store_full_at(stock, cap, {}, now=now),
    }


def copy_fs_legs(raw: Any) -> list[dict[str, Any]]:
    rows = raw if isinstance(raw, list) else []
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        metal = max(0, int(item.get("cargo_metal") or item.get("metal") or 0))
        crystal = max(0, int(item.get("cargo_crystal") or item.get("crystal") or 0))
        deuterium = max(0, int(item.get("cargo_deuterium") or item.get("deuterium") or 0))
        value = float(item.get("metal_eq") or 0)
        if value <= 0:
            value = float(metal) + 1.5 * float(crystal) + 3.0 * float(deuterium)
        out.append(
            {
                "fleet_id": str(item.get("fleet_id") or ""),
                "origin_id": str(item.get("origin_id") or ""),
                "dest_id": str(item.get("dest_id") or ""),
                "origin_name": str(item.get("origin_name") or ""),
                "dest_name": str(item.get("dest_name") or ""),
                "dep_at": _float(item.get("dep_at") or item.get("depart_at") or item.get("sent_at")) or None,
                "arr_at": _float(item.get("arr_at") or item.get("landed_at") or item.get("eta")) or None,
                "cargo_metal": metal,
                "cargo_crystal": crystal,
                "cargo_deuterium": deuterium,
                "metal_eq": value,
            }
        )
    return out[-50:]


def append_fs_leg(state: dict[str, Any], prev: dict[str, Any] | None = None) -> None:
    """Dopisz odcinek FS przy lądowaniu. Ten sam fleet_id + arr_at zostaje raz."""
    body = state if isinstance(state, dict) else {}
    old = prev if isinstance(prev, dict) else {}
    legs = copy_fs_legs(body.get("legs") or old.get("legs"))
    arr_at = _float(body.get("landed_at"))
    if arr_at <= 0:
        body["legs"] = legs
        return
    fleet_id = str(body.get("fleet_id") or body.get("cargo_fleet_id") or "")
    try:
        from backend.bot.game.fleet.fs_value_history import record_landing

        record_landing(body, old)
    except Exception:
        pass
    if legs:
        last = legs[-1]
        if str(last.get("fleet_id") or "") == fleet_id and abs(float(last.get("arr_at") or 0) - arr_at) < 1.0:
            body["legs"] = legs
            return
    origin_id = str(old.get("standing_id") or body.get("origin_id") or "")
    dest_id = str(body.get("standing_id") or body.get("dest_id") or "")
    dep_at = _float(old.get("depart_at") or old.get("sent_at") or body.get("depart_at") or body.get("sent_at"))
    metal = max(0, int(body.get("cargo_metal") or old.get("cargo_metal") or 0))
    crystal = max(0, int(body.get("cargo_crystal") or old.get("cargo_crystal") or 0))
    deuterium = max(0, int(body.get("cargo_deuterium") or old.get("cargo_deuterium") or 0))
    legs.append(
        {
            "fleet_id": fleet_id,
            "origin_id": origin_id,
            "dest_id": dest_id,
            "origin_name": "",
            "dest_name": "",
            "dep_at": dep_at or None,
            "arr_at": arr_at,
            "cargo_metal": metal,
            "cargo_crystal": crystal,
            "cargo_deuterium": deuterium,
            "metal_eq": float(metal) + 1.5 * float(crystal) + 3.0 * float(deuterium),
        }
    )
    body["legs"] = legs[-50:]


def flight_role(trip: dict[str, Any], *, fs_fleet_id: str = "", gather_ids: set[str] | None = None) -> str:
    fid = str(trip.get("fleet_id") or trip.get("event_id") or "")
    if fs_fleet_id and fid and fid == str(fs_fleet_id):
        return "fs"
    if gather_ids and fid and fid in gather_ids:
        return "zbiórka"
    mission = int(trip.get("mission_type") or 0)
    if mission == 15:
        return "ekspedycja"
    if mission == 18:
        return "odkrycia"
    if mission == 3:
        return "dosył"
    return "ręczny"


def build_dispatch_packs(account: Any, painted: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """Paczki planowane i lecące z pending + demand. Bez nowego planu."""
    packs: list[dict[str, Any]] = []
    pending = ((getattr(account, "pending_transports", None) or {}).get("transports") or {})
    for key, row in pending.items():
        if not isinstance(row, dict):
            continue
        pid = str(row.get("planet_id") or key)
        planet = account.planet(pid) if hasattr(account, "planet") else None
        place = ""
        if planet is not None:
            from backend.bot.game.account.place_names import planet_label

            place = planet_label(planet) or str(pid)
        elif row.get("coords"):
            place = str(row.get("coords") or pid)
        origin = str(row.get("origin_name") or row.get("from_name") or row.get("hub_name") or "")
        packs.append(
            {
                "planet_id": pid,
                "place": place or str(pid),
                "origin": origin,
                "metal": int(row.get("metal") or 0),
                "crystal": int(row.get("crystal") or 0),
                "deuterium": int(row.get("deuterium") or 0),
                "dep_at": _float(row.get("depart_at") or row.get("sent_at") or row.get("dep_at")) or None,
                "arr_at": _float(row.get("arrive_at") or row.get("eta") or row.get("arr_at")) or None,
                "step": str(row.get("label") or row.get("step") or ""),
                "step_start_at": _float(row.get("step_start_at")) or None,
                "flying": True,
            }
        )
    dispatch = {}
    if isinstance(painted, dict):
        dispatch = painted.get("dispatch") or {}
    if dispatch:
        values = dispatch.values() if isinstance(dispatch, dict) else dispatch
        for row in values:
            if not isinstance(row, dict) or row.get("is_hub"):
                continue
            send_at = _float(row.get("send_at"))
            eta_s = _float(row.get("eta_s"))
            if send_at <= 0:
                continue
            pid = str(row.get("planet_id") or row.get("id") or "")
            planned = painted.get("planned_arrivals") if isinstance(painted, dict) else None
            if isinstance(planned, dict):
                covered = planned.get(pid) or []
                if not covered:
                    continue
            packs.append(
                {
                    "planet_id": pid,
                    "place": str(row.get("name") or pid),
                    "origin": str(row.get("hub_name") or row.get("from_name") or "hub"),
                    "metal": int(row.get("metal") or 0),
                    "crystal": int(row.get("crystal") or 0),
                    "deuterium": int(row.get("deuterium") or 0),
                    "dep_at": send_at,
                    "arr_at": send_at + eta_s if eta_s > 0 else None,
                    "step": str(row.get("next_label") or ""),
                    "step_start_at": None,
                    "flying": False,
                }
            )
        return packs
    try:
        from backend.bot.game.account.demand import load_planet_demand

        demand = load_planet_demand()
    except Exception:
        demand = {}
    planets = demand.get("planets") if isinstance(demand, dict) else {}
    if not isinstance(planets, dict):
        return packs
    flying_ids = {str(p.get("planet_id") or "") for p in packs}
    for pid, row in planets.items():
        if not isinstance(row, dict) or str(pid) in flying_ids:
            continue
        steps = row.get("steps") or []
        first = steps[0] if steps and isinstance(steps[0], dict) else {}
        need_at = _float(row.get("need_at"))
        if need_at <= 0:
            continue
        planet = account.planet(str(pid)) if hasattr(account, "planet") else None
        place = str(row.get("name") or pid)
        if planet is not None:
            from backend.bot.game.account.place_names import planet_label

            place = planet_label(planet) or str(pid)
        packs.append(
            {
                "planet_id": str(pid),
                "place": place,
                "origin": "hub",
                "metal": int((row.get("cost") or {}).get("metal") or 0),
                "crystal": int((row.get("cost") or {}).get("crystal") or 0),
                "deuterium": int((row.get("cost") or {}).get("deuterium") or 0),
                "dep_at": None,
                "arr_at": need_at,
                "step": str(first.get("name") or ""),
                "step_start_at": first.get("start_at"),
                "flying": False,
            }
        )
    return packs


def stamp_trip_times(trip: dict[str, Any], *, role: str) -> dict[str, Any]:
    row = dict(trip)
    outbound = row.get("outbound") if isinstance(row.get("outbound"), dict) else {}
    ret = row.get("return") if isinstance(row.get("return"), dict) else {}
    dep_at = _float(outbound.get("start_at") or row.get("depart_at"))
    arr_at = _float(outbound.get("end_at") or outbound.get("arrival_time") or row.get("arrival_time"))
    ret_at = _float(ret.get("end_at") or ret.get("arrival_time"))
    row["fleet_id"] = str(row.get("fleet_id") or row.get("trip_id") or "")
    row["mission"] = str(row.get("mission_label") or row.get("mission_type") or "")
    from backend.bot.game.account.place_names import rewrite_game_place

    row["origin"] = rewrite_game_place(str(row.get("origin_name") or row.get("origin_coords") or ""))
    row["dest"] = rewrite_game_place(str(row.get("dest_name") or row.get("dest_coords") or ""))
    row["dep_at"] = dep_at or None
    row["arr_at"] = arr_at or None
    row["ret_at"] = ret_at or None
    row["role"] = role
    return row
