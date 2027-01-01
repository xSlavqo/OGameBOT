"""
Zbiórka FS na sucho: rezerwy, pozycje flot, plan lotów.

Bot na tym etapie niczego nie wysyła. Plan ląduje w runtime/fs_gather_plan.json.
"""

from __future__ import annotations

import math
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import settings
from backend.bot.game.account.freshness import stamp_at_ver
from backend.bot.game.calc.data import SHIP_DRIVES, UNITS
from backend.bot.game.fleet.fs_registry import copy_ships
from backend.bot.log import logger

# Nigdy nie zabieramy — zostają na miejscu.
NEVER_TAKE = {208, 212, 217}  # kolonizator, satelita, pełzacz
DEFAULT_PROBE_RESERVE = 200
PROBE_ID = 210
LAND_WINDOW_S = 300
FUEL_PAD = 1.05
FS_FLIGHT_MISSION = "peaceful"  # misja 4 Stacjonuj = prędkość flot przyjaznych

_PLAN_RAM: dict[str, Any] = {}
_POS_RAM: dict[str, Any] = {}


def _runtime_dir() -> Path:
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent


def positions_path() -> Path:
    return _runtime_dir() / "fleet_positions.json"


def plan_path() -> Path:
    return _runtime_dir() / "fs_gather_plan.json"


def flyable_ship_ids() -> list[int]:
    ids = []
    for sid in sorted(UNITS):
        if sid < 200 or sid >= 300:
            continue
        if sid in NEVER_TAKE:
            continue
        if sid not in SHIP_DRIVES:
            continue
        ids.append(sid)
    return ids


def ship_label(sid: int) -> str:
    unit = UNITS.get(int(sid))
    if unit:
        return str(unit[1])
    return str(sid)


def blank_positions() -> dict[str, Any]:
    return {"at": 0.0, "ver": 0, "places": {}}


def blank_plan() -> dict[str, Any]:
    return {
        "at": 0.0,
        "ver": 0,
        "dry_run": True,
        "rows": [],
        "places": [],
        "slots": {},
        "warnings": [],
    }


def load_positions() -> dict[str, Any]:
    global _POS_RAM
    disk = load_file(positions_path())
    if isinstance(disk, dict) and (disk.get("ver") or disk.get("places") or disk.get("at")):
        _POS_RAM = disk
        return dict(disk)
    if _POS_RAM:
        return dict(_POS_RAM)
    return blank_positions()


def save_positions(data: dict[str, Any]) -> dict[str, Any]:
    global _POS_RAM
    body = blank_positions()
    body["places"] = dict(data.get("places") or {})
    stamp_at_ver(body, prev_ver=data.get("ver") or 0)
    save_file_atomic(positions_path(), body)
    _POS_RAM = dict(body)
    return dict(body)


def save_place_scan(place_id: str, row: dict[str, Any]) -> dict[str, Any]:
    data = load_positions()
    places = dict(data.get("places") or {})
    places[str(place_id)] = dict(row)
    data["places"] = places
    return save_positions(data)


def reset_gather_memory() -> None:
    global _PLAN_RAM, _POS_RAM
    _PLAN_RAM = {}
    _POS_RAM = {}


def load_plan() -> dict[str, Any]:
    global _PLAN_RAM
    disk = load_file(plan_path())
    if isinstance(disk, dict) and (disk.get("ver") or disk.get("rows") is not None):
        _PLAN_RAM = disk
        return dict(disk)
    if _PLAN_RAM:
        return dict(_PLAN_RAM)
    return blank_plan()


def save_plan(data: dict[str, Any]) -> dict[str, Any]:
    global _PLAN_RAM
    body = dict(data)
    body["dry_run"] = True
    stamp_at_ver(body, prev_ver=data.get("ver") or 0)
    save_file_atomic(plan_path(), body)
    _PLAN_RAM = dict(body)
    return dict(body)


def default_reserve_for_place() -> dict[str, int]:
    return {str(PROBE_ID): DEFAULT_PROBE_RESERVE}


def load_reserves() -> dict[str, dict[str, int]]:
    raw = getattr(settings, "fs_gather_reserves", None)
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, int]] = {}
    for place_id, ships in raw.items():
        if not isinstance(ships, dict):
            continue
        row: dict[str, int] = {}
        for key, value in ships.items():
            try:
                sid = int(key)
                n = max(0, int(value or 0))
            except (TypeError, ValueError):
                continue
            if sid > 0:
                row[str(sid)] = n
        out[str(place_id)] = row
    return out


def reserve_for(place_id: str, reserves: dict[str, dict[str, int]] | None = None) -> dict[str, int]:
    data = reserves if reserves is not None else load_reserves()
    row = data.get(str(place_id))
    if not row:
        return default_reserve_for_place()
    merged = default_reserve_for_place()
    merged.update(row)
    return merged


def save_reserves(raw: Any) -> dict[str, dict[str, int]]:
    cleaned: dict[str, dict[str, int]] = {}
    if isinstance(raw, dict):
        for place_id, ships in raw.items():
            pid = str(place_id or "").strip()
            if not pid or not isinstance(ships, dict):
                continue
            row: dict[str, int] = {}
            for key, value in ships.items():
                try:
                    sid = int(key)
                    n = max(0, int(value or 0))
                except (TypeError, ValueError):
                    continue
                if sid in NEVER_TAKE:
                    continue
                if sid > 0:
                    row[str(sid)] = n
            cleaned[pid] = row
    settings.fs_gather_reserves = cleaned
    return cleaned


def split_take(
    standing: dict[str, int],
    reserve: dict[str, int],
) -> tuple[dict[str, int], dict[str, int], dict[str, int]]:
    """Zwraca (stoi, rezerwa użyta, leci)."""
    stand = copy_ships(standing)
    keep: dict[str, int] = {}
    fly: dict[str, int] = {}
    ids = set(stand) | set(reserve) | {str(s) for s in NEVER_TAKE}
    for sid_s in ids:
        try:
            sid = int(sid_s)
        except (TypeError, ValueError):
            continue
        have = int(stand.get(str(sid), 0) or 0)
        if sid in NEVER_TAKE:
            if have > 0:
                keep[str(sid)] = have
            continue
        want_keep = max(0, int(reserve.get(str(sid), 0) or 0))
        kept = min(have, want_keep)
        go = max(0, have - kept)
        if kept > 0:
            keep[str(sid)] = kept
        if go > 0:
            fly[str(sid)] = go
    return stand, keep, fly


def _coords_of_planet(planet: Any) -> tuple[int, int, int]:
    return int(planet.galaxy), int(planet.system), int(planet.position)


def _coords_of_moon(moon: Any, account: Any) -> tuple[int, int, int]:
    raw = str(getattr(moon, "coords", "") or "")
    parts = raw.replace("[", "").replace("]", "").split(":")
    if len(parts) == 3:
        try:
            return int(parts[0]), int(parts[1]), int(parts[2])
        except (TypeError, ValueError):
            pass
    parent = None
    pid = str(getattr(moon, "parent_planet_id", "") or "")
    if pid and hasattr(account, "planet"):
        parent = account.planet(pid)
    if parent is not None:
        return _coords_of_planet(parent)
    return 0, 0, 0


def _place_label(account: Any, place_id: str, kind: str) -> tuple[str, str]:
    if kind == "moon":
        moon = account.moon(place_id) if hasattr(account, "moon") else None
        if moon is None:
            return place_id, ""
        name = str(moon.name or place_id)
        if "(k)" not in name:
            name = f"{name} (k)"
        coords = str(moon.coords or "")
        if not coords:
            g, s, p = _coords_of_moon(moon, account)
            coords = f"{g}:{s}:{p}"
        return name, coords
    planet = account.planet(place_id) if hasattr(account, "planet") else None
    if planet is None:
        return place_id, ""
    return str(planet.name or place_id), f"{int(planet.galaxy)}:{int(planet.system)}:{int(planet.position)}"


def list_places(account: Any) -> list[dict[str, Any]]:
    rows = []
    if account is None:
        return rows
    for pid, planet in (account.planets or {}).items():
        name, coords = _place_label(account, str(pid), "planet")
        rows.append(
            {
                "id": str(pid),
                "kind": "planet",
                "name": name,
                "coords": coords,
                "ships": copy_ships(planet.ships),
                "deuterium": int(planet.deuterium or 0),
            }
        )
    for mid, moon in (account.moons or {}).items():
        name, coords = _place_label(account, str(mid), "moon")
        rows.append(
            {
                "id": str(mid),
                "kind": "moon",
                "name": name,
                "coords": coords,
                "ships": copy_ships(moon.ships),
                "deuterium": int(moon.deuterium or 0),
            }
        )
    return rows


def _scan_row(place_id: str, positions: dict[str, Any]) -> dict[str, Any] | None:
    places = positions.get("places") if isinstance(positions, dict) else {}
    row = (places or {}).get(str(place_id))
    return row if isinstance(row, dict) else None


def place_stock(place: dict[str, Any], positions: dict[str, Any]) -> dict[str, Any]:
    scan = _scan_row(place["id"], positions)
    if scan and float(scan.get("at") or 0) > 0:
        return {
            "ships": copy_ships(scan.get("ships")),
            "deuterium": max(0, int(scan.get("deuterium") or 0)),
            "scanned_at": float(scan.get("at") or 0),
            "from_scan": True,
        }
    return {
        "ships": copy_ships(place.get("ships")),
        "deuterium": max(0, int(place.get("deuterium") or 0)),
        "scanned_at": 0.0,
        "from_scan": False,
    }


def _int_ships(ships: dict[str, int]) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in (ships or {}).items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid in SHIP_DRIVES and n > 0:
            out[sid] = n
    return out


def _flight_info(
    origin: tuple[int, int, int],
    dest: tuple[int, int, int],
    ships: dict[str, int],
    percent: int,
) -> dict[str, int]:
    from backend.bot.game.calc.account import flight_params
    from backend.bot.game.calc.flight import flight

    have = _int_ships(ships)
    if not have:
        return {"seconds": 0, "deuterium": 0, "distance": 0}
    params = flight_params()
    try:
        info = flight(
            origin,
            dest,
            have,
            uni=params.get("uni"),
            drives=params.get("drives"),
            percent=int(percent),
            mission=FS_FLIGHT_MISSION,
            player_class=str(params.get("player_class") or "none"),
            hyperspace_tech=int(params.get("hyperspace_tech") or 0),
        )
    except Exception:
        return {"seconds": 0, "deuterium": 0, "distance": 0}
    return {
        "seconds": int(info.get("seconds") or 0),
        "deuterium": int(info.get("deuterium") or 0),
        "distance": int(info.get("distance") or 0),
    }


def nearest_own_moon(
    account: Any,
    planet: Any,
    ships: dict[str, int],
    *,
    lead_dest_id: str,
    lead_dest_coords: tuple[int, int, int] | None,
) -> dict[str, Any] | None:
    """Najbliższy własny księżyc. Remis: cel wiodącego, inaczej bliżej celu wiodącego."""
    from backend.bot.game.calc.flight import distance

    if account is None or planet is None:
        return None
    origin = _coords_of_planet(planet)
    best = None
    for mid, moon in (account.moons or {}).items():
        dest = _coords_of_moon(moon, account)
        info = _flight_info(origin, dest, ships, 100)
        dist = int(info.get("distance") or 0)
        if dist <= 0:
            try:
                from backend.bot.game.calc.account import flight_params

                uni = flight_params().get("uni")
                dist = int(distance(origin, dest, uni))
            except Exception:
                dist = 0
        to_lead = 0
        if lead_dest_coords is not None:
            try:
                from backend.bot.game.calc.account import flight_params

                uni = flight_params().get("uni")
                to_lead = int(distance(dest, lead_dest_coords, uni))
            except Exception:
                to_lead = 0
        cand = {
            "id": str(mid),
            "moon": moon,
            "coords": dest,
            "seconds": int(info.get("seconds") or 0),
            "deuterium": int(info.get("deuterium") or 0),
            "distance": dist,
            "to_lead": to_lead,
        }
        if best is None:
            best = cand
            continue
        if cand["distance"] < best["distance"]:
            best = cand
            continue
        if cand["distance"] > best["distance"]:
            continue
        if str(mid) == str(lead_dest_id) and str(best["id"]) != str(lead_dest_id):
            best = cand
            continue
        if str(best["id"]) == str(lead_dest_id):
            continue
        if cand["to_lead"] < best["to_lead"]:
            best = cand
    return best


def pick_speed_to_land_before(
    origin: tuple[int, int, int],
    dest: tuple[int, int, int],
    ships: dict[str, int],
    *,
    now: float,
    lead_eta: float,
) -> dict[str, Any] | None:
    """
    Prędkość 10–100 co 10: lądowanie przed wiodącym, jak najpóźniej,
    najwyżej 5 min przed nim. None = nie zdąży nawet na 100%.
    """
    if lead_eta <= now:
        return None
    best = None
    for pct in range(10, 101, 10):
        info = _flight_info(origin, dest, ships, pct)
        dur = int(info.get("seconds") or 0)
        if dur <= 0:
            continue
        earliest_land = now + dur
        if earliest_land >= lead_eta:
            continue
        latest_land = lead_eta - 1.0
        window_start = lead_eta - LAND_WINDOW_S
        land = min(latest_land, max(earliest_land, window_start))
        if land >= lead_eta:
            continue
        depart = land - dur
        if depart < now:
            depart = now
            land = now + dur
        if land >= lead_eta:
            continue
        row = {
            "speed_percent": pct,
            "seconds": dur,
            "deuterium": int(info.get("deuterium") or 0),
            "depart_at": depart,
            "land_at": land,
            "before_s": lead_eta - land,
        }
        if best is None or row["land_at"] > best["land_at"]:
            best = row
        elif best is not None and abs(row["land_at"] - best["land_at"]) < 0.5:
            if row["speed_percent"] > best["speed_percent"]:
                best = row
    return best


def _lead_targets(account: Any, lead: dict[str, Any] | None, state: dict[str, Any]) -> dict[str, Any]:
    from backend.bot.game.fleet.continuous_fs import expo_moon_id, next_fs_dest_id

    empty = {
        "flying": False,
        "dest_id": "",
        "dest_eta": 0.0,
        "next_id": "",
        "next_eta": 0.0,
        "stand_id": "",
    }
    if account is None or lead is None:
        return empty
    expo = expo_moon_id(settings, account)
    partner = str(state.get("partner_id") or "")
    flying = str(lead.get("status") or "") == "flying"
    ships = lead.get("ships") or {}
    if flying:
        dest_id = str(lead.get("dest_id") or "")
        dest_eta = float(lead.get("eta") or 0)
        stand_after = dest_id
    else:
        stand_after = str(state.get("standing_id") or lead.get("dest_id") or "")
        dest_id = next_fs_dest_id(stand_after, expo, partner)
        dest_eta = 0.0
        stand_moon = account.moon(stand_after) if stand_after else None
        dest_moon_soon = account.moon(dest_id) if dest_id else None
        if stand_moon is not None and dest_moon_soon is not None and ships:
            hop = _flight_info(
                _coords_of_moon(stand_moon, account),
                _coords_of_moon(dest_moon_soon, account),
                ships,
                10,
            )
            dest_eta = time.time() + int(hop.get("seconds") or 0)
    next_id = next_fs_dest_id(dest_id or stand_after, expo, partner)
    dest_moon = account.moon(dest_id) if dest_id else None
    next_moon = account.moon(next_id) if next_id else None
    # ETA następnego celu: lądowanie wiodącego + lot 10% do partnera.
    next_eta = 0.0
    if dest_moon is not None and next_moon is not None and ships:
        hop = _flight_info(
            _coords_of_moon(dest_moon, account),
            _coords_of_moon(next_moon, account),
            ships,
            10,
        )
        base = dest_eta if dest_eta > 0 else time.time()
        next_eta = base + int(hop.get("seconds") or 0)
    return {
        "flying": flying,
        "dest_id": dest_id,
        "dest_eta": dest_eta,
        "next_id": next_id,
        "next_eta": next_eta,
        "stand_id": stand_after,
        "dest_coords": _coords_of_moon(dest_moon, account) if dest_moon is not None else None,
        "next_coords": _coords_of_moon(next_moon, account) if next_moon is not None else None,
    }


def _slot_budget(account: Any) -> dict[str, int]:
    try:
        from backend.bot.game.fleet_watch.store import discovery_slot_limits

        limits = discovery_slot_limits(account, settings)
    except Exception:
        limits = {
            "fleet_max": 0,
            "fleet_used": 0,
            "unsent_expo_slots": 0,
            "dispatch_reserve": 0,
        }
    fleet_max = int(limits.get("fleet_max") or 0)
    fleet_used = int(limits.get("fleet_used") or 0)
    unsent_expo = int(limits.get("unsent_expo_slots") or 0)
    dispatch_reserve = int(limits.get("dispatch_reserve") or 0)
    free_now = max(0, fleet_max - fleet_used)
    # Wyprawy > dosył > zbiórka. Gdy ekspo rozesłane, zbiórka bierze resztę.
    reserved = unsent_expo + dispatch_reserve
    free_for_gather = max(0, free_now - reserved)
    if unsent_expo <= 0:
        free_for_gather = max(0, free_now - dispatch_reserve)
    return {
        "fleet_max": fleet_max,
        "fleet_used": fleet_used,
        "free_now": free_now,
        "unsent_expo": unsent_expo,
        "dispatch_reserve": dispatch_reserve,
        "free_for_gather": free_for_gather,
    }


def _same_body(left_id: str, right_id: str) -> bool:
    return bool(str(left_id or "").strip()) and str(left_id) == str(right_id)


def _leg(
    *,
    from_id: str,
    from_name: str,
    to_id: str,
    to_name: str,
    to_coords: str,
    speed: int,
    seconds: int,
    depart_at: float,
    fuel: int,
    before_s: float = 0.0,
) -> dict[str, Any]:
    arrive = float(depart_at) + max(0, int(seconds))
    return {
        "from": str(from_id),
        "to": str(to_id),
        "from_id": str(from_id),
        "from_name": from_name,
        "to_id": str(to_id),
        "to_name": to_name,
        "to_coords": to_coords,
        "speed": int(speed),
        "speed_percent": int(speed),
        "seconds": int(seconds),
        "depart_at": float(depart_at),
        "arrive_at": arrive,
        "land_at": arrive,
        "fuel": int(fuel),
        "deuterium": int(fuel),
        "before_lead_s": float(before_s),
        "before_lead_min": round(float(before_s) / 60.0, 1) if before_s else 0,
    }


def _fuel_split(
    legs: list[dict[str, Any]],
    planet_deut: int,
    moon_deut: int,
    *,
    start_on_moon: bool = False,
) -> dict[str, Any]:
    """Paliwo na każdy odcinek + 5%. Odcinek 1 z planety, reszta z księżyca po dolocie."""
    raw = [max(0, int(leg.get("fuel") or 0)) for leg in legs]
    base = sum(raw)
    need = int(math.ceil(base * FUEL_PAD)) if base else 0
    extra = max(0, need - base)
    padded = list(raw)
    if padded and extra:
        padded[-1] += extra
    have_planet = max(0, int(planet_deut or 0))
    have_moon = max(0, int(moon_deut or 0))
    from_planet = 0
    from_moon = 0
    missing = 0
    # Pierwszy odcinek z planety musi wylecieć z jej deuteru.
    # Lot z księżyca płaci deuterem tego księżyca.
    for index, amount in enumerate(padded):
        if index == 0 and not start_on_moon:
            take = min(have_planet, amount)
            have_planet -= take
            from_planet += take
            gap = amount - take
            missing += gap
            legs[index]["fuel_from_planet"] = take
            legs[index]["fuel_from_moon"] = 0
            legs[index]["fuel_missing"] = gap
        else:
            take_p = min(have_planet, amount) if not start_on_moon else 0
            have_planet -= take_p
            rest = amount - take_p
            take_m = min(have_moon, rest)
            have_moon -= take_m
            gap = rest - take_m
            from_planet += take_p
            from_moon += take_m
            missing += gap
            legs[index]["fuel_from_planet"] = take_p
            legs[index]["fuel_from_moon"] = take_m
            legs[index]["fuel_missing"] = gap
    return {
        "need": need,
        "from_planet": from_planet,
        "from_moon": from_moon,
        "leg1": raw[0] if raw else 0,
        "leg2": raw[1] if len(raw) > 1 else 0,
        "pad_pct": 5,
        "missing": missing,
        "legs": [
            {
                "fuel": int(leg.get("fuel") or 0),
                "from_planet": int(leg.get("fuel_from_planet") or 0),
                "from_moon": int(leg.get("fuel_from_moon") or 0),
                "missing": int(leg.get("fuel_missing") or 0),
            }
            for leg in legs
        ],
    }


def slot_peak(rows: list[dict[str, Any]], *, now: float) -> dict[str, Any]:
    """
    Ile slotów jest zajętych w danej chwili.
    Odcinki 1 startują teraz, odcinki 2 później. Szczyt = maksimum na osi czasu.
    """
    events: list[tuple[float, int]] = []
    now_count = 0
    later_count = 0
    for row in rows:
        for index, leg in enumerate(row.get("legs") or []):
            depart = float(leg.get("depart_at") or 0)
            arrive = float(leg.get("arrive_at") or leg.get("land_at") or 0)
            if arrive <= depart:
                continue
            events.append((depart, 1))
            events.append((arrive, -1))
            if depart <= float(now) + 1.0:
                now_count += 1
            else:
                later_count += 1
    events.sort(key=lambda item: (item[0], item[1]))
    current = 0
    peak = 0
    peak_at = float(now)
    for moment, delta in events:
        current += delta
        if current > peak:
            peak = current
            peak_at = moment
    return {
        "now": now_count,
        "later": later_count,
        "peak": peak,
        "peak_at": peak_at,
    }


def _fmt_ships(ships: dict[str, int]) -> str:
    parts = []
    for sid in sorted(ships, key=lambda x: int(x)):
        n = int(ships[sid] or 0)
        if n > 0:
            parts.append(f"{ship_label(int(sid))} {n}")
    return " · ".join(parts) if parts else "—"


def build_gather_plan(
    account: Any,
    lead: dict[str, Any] | None,
    state: dict[str, Any] | None = None,
    *,
    now: float | None = None,
    positions: dict[str, Any] | None = None,
    reserves: dict[str, dict[str, int]] | None = None,
) -> dict[str, Any]:
    """Plan zbiórki na sucho. Nic nie wysyła."""
    moment = time.time() if now is None else float(now)
    pos = positions if isinstance(positions, dict) else load_positions()
    res = reserves if reserves is not None else load_reserves()
    state = state if isinstance(state, dict) else {}
    places_out = []
    rows = []
    warnings: list[str] = []
    if account is None:
        plan = blank_plan()
        plan["warnings"] = ["brak konta"]
        return plan

    from backend.bot.game.fleet.continuous_fs import expo_moon_id

    expo_id = expo_moon_id(settings, account)
    targets = _lead_targets(account, lead, state)
    slots = _slot_budget(account)
    lead_dest_id = str(targets.get("dest_id") or "")
    lead_dest_coords = targets.get("dest_coords")

    candidates = []
    for place in list_places(account):
        stock = place_stock(place, pos)
        scan_age = (moment - stock["scanned_at"]) if stock["scanned_at"] > 0 else None
        status = "OK"
        note = ""
        if place["kind"] == "moon" and str(place["id"]) == str(expo_id):
            status = "wyprawy"
            note = "wyprawy – nie bierze udziału"
        elif not stock["from_scan"]:
            status = "brak danych"
            note = "brak żywego skanu floty"
        else:
            reserve = reserve_for(place["id"], res)
            _stand, _keep, fly = split_take(stock["ships"], reserve)
            if not fly:
                status = "nic do zabrania"
                note = "flota w rezerwie albo pusto"
        places_out.append(
            {
                "id": place["id"],
                "kind": place["kind"],
                "name": place["name"],
                "coords": place["coords"],
                "status": status,
                "note": note,
                "scanned_at": stock["scanned_at"],
                "scan_age_s": scan_age,
                "deuterium": stock["deuterium"],
            }
        )
        if status != "OK":
            continue
        reserve = reserve_for(place["id"], res)
        stand, keep, fly = split_take(stock["ships"], reserve)
        candidates.append((place, stock, stand, keep, fly))

    slots_needed = 0
    for place, stock, stand, keep, fly in candidates:
        warnings_row: list[str] = []
        legs = []
        fuel_rows = []
        speed = 10
        depart_at = moment
        land_at = moment
        before_s = 0.0
        dest_id = lead_dest_id
        dest_eta = float(targets.get("dest_eta") or 0)
        used_next = False

        if place["kind"] == "planet":
            planet = account.planet(place["id"])
            hop = nearest_own_moon(
                account,
                planet,
                fly,
                lead_dest_id=lead_dest_id,
                lead_dest_coords=lead_dest_coords,
            )
            if hop is None:
                places_out_status = "nic do zabrania"
                warnings_row.append("brak własnego księżyca")
                rows.append(
                    _row_stub(place, stand, keep, fly, warnings_row, stock)
                )
                continue
            origin = _coords_of_planet(planet)
            info1 = _flight_info(origin, hop["coords"], fly, 100)
            moon_name, moon_coords = _place_label(account, hop["id"], "moon")
            depart1 = moment
            seconds1 = int(info1.get("seconds") or 0)
            fuel1 = int(info1.get("deuterium") or 0)
            legs.append(
                _leg(
                    from_id=place["id"],
                    from_name=place["name"],
                    to_id=hop["id"],
                    to_name=moon_name,
                    to_coords=moon_coords,
                    speed=100,
                    seconds=seconds1,
                    depart_at=depart1,
                    fuel=fuel1,
                )
            )
            land1 = float(legs[0]["arrive_at"])
            # Najbliższy księżyc jest już celem wiodącego — jeden odcinek, bez X → X.
            same_as_lead = _same_body(hop["id"], dest_id)
            moon_origin = hop["coords"]
            pick = None
            if not same_as_lead:
                if dest_eta > land1 and targets.get("dest_coords") is not None:
                    if not _same_body(hop["id"], dest_id):
                        pick = pick_speed_to_land_before(
                            moon_origin,
                            targets["dest_coords"],
                            fly,
                            now=land1,
                            lead_eta=dest_eta,
                        )
                if pick is None:
                    used_next = True
                    dest_id = str(targets.get("next_id") or "")
                    dest_eta = float(targets.get("next_eta") or 0)
                    warnings_row.append("nie zdąży → następny cel")
                    if (
                        dest_eta > land1
                        and targets.get("next_coords") is not None
                        and not _same_body(hop["id"], dest_id)
                    ):
                        pick = pick_speed_to_land_before(
                            moon_origin,
                            targets["next_coords"],
                            fly,
                            now=land1,
                            lead_eta=dest_eta,
                        )
                if pick is not None and not _same_body(hop["id"], dest_id):
                    speed = int(pick["speed_percent"])
                    before_s = float(pick["before_s"])
                    dest_name, dest_coords_s = _place_label(account, dest_id, "moon")
                    legs.append(
                        _leg(
                            from_id=hop["id"],
                            from_name=moon_name,
                            to_id=dest_id,
                            to_name=dest_name,
                            to_coords=dest_coords_s,
                            speed=speed,
                            seconds=int(pick.get("seconds") or 0),
                            depart_at=float(pick["depart_at"]),
                            fuel=int(pick["deuterium"]),
                            before_s=before_s,
                        )
                    )
                elif pick is None and used_next:
                    warnings_row.append("nie zdąży na żaden cel wiodącego")
            moon_have = 0
            if len(legs) > 1:
                moon_stock = place_stock(
                    {
                        "id": hop["id"],
                        "ships": {},
                        "deuterium": int(
                            getattr(account.moon(hop["id"]), "deuterium", 0) or 0
                        ),
                    },
                    pos,
                )
                moon_have = int(moon_stock["deuterium"] or 0)
            fuel_rows.append(_fuel_split(legs, int(stock["deuterium"] or 0), moon_have))
            if int(fuel_rows[-1].get("missing") or 0) > 0:
                warnings_row.append("za mało D")
            depart_at = float(legs[0]["depart_at"])
            land_at = float(legs[-1]["arrive_at"])
            speed = int(legs[-1]["speed"])
            before_s = float(legs[-1].get("before_lead_s") or 0)
            if len(legs) == 1 and dest_eta > land_at:
                before_s = dest_eta - land_at
                legs[0]["before_lead_s"] = before_s
                legs[0]["before_lead_min"] = round(before_s / 60.0, 1)
        else:
            moon = account.moon(place["id"])
            origin = _coords_of_moon(moon, account)
            pick = None
            if dest_eta > moment and targets.get("dest_coords") is not None:
                pick = pick_speed_to_land_before(
                    origin,
                    targets["dest_coords"],
                    fly,
                    now=moment,
                    lead_eta=dest_eta,
                )
            if pick is None:
                used_next = True
                dest_id = str(targets.get("next_id") or "")
                dest_eta = float(targets.get("next_eta") or 0)
                warnings_row.append("nie zdąży → następny cel")
                if dest_eta > moment and targets.get("next_coords") is not None:
                    pick = pick_speed_to_land_before(
                        origin,
                        targets["next_coords"],
                        fly,
                        now=moment,
                        lead_eta=dest_eta,
                    )
            dest_name, dest_coords_s = _place_label(account, dest_id, "moon")
            if pick is None or _same_body(place["id"], dest_id):
                if pick is None:
                    warnings_row.append("nie zdąży na żaden cel wiodącego")
                speed = 100
                depart_at = moment
                land_at = moment
                before_s = 0.0
            else:
                speed = int(pick["speed_percent"])
                depart_at = float(pick["depart_at"])
                before_s = float(pick["before_s"])
                legs.append(
                    _leg(
                        from_id=place["id"],
                        from_name=place["name"],
                        to_id=dest_id,
                        to_name=dest_name,
                        to_coords=dest_coords_s,
                        speed=speed,
                        seconds=int(pick.get("seconds") or 0),
                        depart_at=depart_at,
                        fuel=int(pick["deuterium"]),
                        before_s=before_s,
                    )
                )
                land_at = float(legs[-1]["arrive_at"])
            fuel_rows.append(
                _fuel_split(
                    legs,
                    0,
                    int(stock["deuterium"] or 0),
                    start_on_moon=True,
                )
            )
            if int(fuel_rows[-1].get("missing") or 0) > 0:
                warnings_row.append("za mało D")

        stop_s = 0.0
        if len(legs) > 1:
            stop_s = max(
                0.0,
                float(legs[1].get("depart_at") or 0) - float(legs[0].get("arrive_at") or 0),
            )
        rows.append(
            {
                "place_id": place["id"],
                "place_name": place["name"],
                "kind": place["kind"],
                "legs": legs,
                "stop_s": stop_s,
                "stop_min": round(stop_s / 60.0, 1) if stop_s else 0,
                "speed_percent": speed,
                "depart_at": depart_at,
                "land_at": land_at,
                "before_lead_s": before_s,
                "before_lead_min": round(before_s / 60.0, 1) if before_s else 0,
                "ships_standing": stand,
                "ships_reserve": keep,
                "ships_fly": fly,
                "ships_standing_text": _fmt_ships(stand),
                "ships_reserve_text": _fmt_ships(keep),
                "ships_fly_text": _fmt_ships(fly),
                "fuel": fuel_rows[0] if fuel_rows else {},
                "warnings": warnings_row,
                "next_target": used_next,
                "scanned_at": stock["scanned_at"],
            }
        )

    free = int(slots.get("free_for_gather") or 0)
    peak = slot_peak(rows, now=moment)
    slots_needed = int(peak.get("peak") or 0)
    if slots_needed > free:
        warnings.append("za mało wolnych slotów na szczyt zbiórki")
        for row in rows:
            row.setdefault("warnings", []).append("brak slotu")

    slots_view = dict(slots)
    slots_view["needed"] = slots_needed
    slots_view["peak"] = slots_needed
    slots_view["now"] = int(peak.get("now") or 0)
    slots_view["later"] = int(peak.get("later") or 0)
    slots_view["peak_at"] = float(peak.get("peak_at") or 0)
    slots_view["free"] = free
    plan = {
        "dry_run": True,
        "rows": rows,
        "places": places_out,
        "slots": slots_view,
        "warnings": warnings,
        "lead_dest_id": lead_dest_id,
        "now": moment,
        "ver": load_plan().get("ver") or 0,
        "at": load_plan().get("at") or 0,
    }
    try:
        return save_plan(plan)
    except Exception as exc:
        logger.debug("zapis fs_gather_plan: %s", exc)
        return plan


def _row_stub(place, stand, keep, fly, warnings_row, stock) -> dict[str, Any]:
    return {
        "place_id": place["id"],
        "place_name": place["name"],
        "kind": place["kind"],
        "legs": [],
        "speed_percent": 0,
        "depart_at": 0,
        "land_at": 0,
        "before_lead_s": 0,
        "before_lead_min": 0,
        "ships_standing": stand,
        "ships_reserve": keep,
        "ships_fly": fly,
        "ships_standing_text": _fmt_ships(stand),
        "ships_reserve_text": _fmt_ships(keep),
        "ships_fly_text": _fmt_ships(fly),
        "fuel": {},
        "warnings": warnings_row,
        "next_target": False,
        "scanned_at": stock.get("scanned_at") or 0,
    }


def gather_card_payload(account: Any, lead: dict[str, Any] | None, state: dict[str, Any]) -> dict[str, Any]:
    from backend.bot.game.fleet.fleet_scan import scan_status_payload

    plan = build_gather_plan(account, lead, state)
    places = list_places(account) if account is not None else []
    reserves = load_reserves()
    reserve_view = []
    for place in places:
        reserve_view.append(
            {
                "id": place["id"],
                "kind": place["kind"],
                "name": place["name"],
                "coords": place["coords"],
                "reserve": reserve_for(place["id"], reserves),
            }
        )
    return {
        "gather_plan": plan,
        "gather_reserves": reserve_view,
        "gather_ship_ids": flyable_ship_ids(),
        "gather_ship_labels": {str(sid): ship_label(sid) for sid in flyable_ship_ids()},
        "fleet_scan": scan_status_payload(),
        "never_take": sorted(NEVER_TAKE),
        "default_probe_reserve": DEFAULT_PROBE_RESERVE,
    }
