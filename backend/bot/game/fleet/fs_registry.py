"""
Rejestr lotów FS: runtime/fs_registry.json.

Plik trzyma tylko loty zbiórki. Wiodący, faza i ETA zawsze z cycle_state().
"""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import settings
from backend.bot.game.account.freshness import stamp_at_ver
from backend.bot.game.calc.data import UNITS
from backend.bot.game.calc.roi import metal_eq
from backend.bot.log import logger

ROLE_LEAD = "wiodący"
ROLE_GATHER = "zbiórka"
STATUS_FLYING = "flying"
STATUS_STANDING = "standing"
_ram: dict[str, Any] = {}


def registry_path() -> Path:
    """runtime/fs_registry.json — obok account.json (testy mają własny katalog)."""
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "fs_registry.json"


def blank_registry() -> dict[str, Any]:
    return {
        "at": 0.0,
        "ver": 0,
        "lead_missing": True,
        "lead_id": "",
        "position": blank_position(),
        "flights": [],
        "lead_search": {},
    }


def blank_position() -> dict[str, Any]:
    return {
        "phase": "",
        "moon_id": "",
        "moon_name": "",
        "coords": "",
        "eta": 0.0,
    }


def ships_metal_eq(ships: Any) -> float:
    """Wartość statków: koszt z UNITS, kurs M + 1,5·K + 3·D."""
    total = 0.0
    if not isinstance(ships, dict):
        return 0.0
    for key, value in ships.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid <= 0 or n <= 0:
            continue
        unit = UNITS.get(sid)
        if not unit:
            continue
        cost = unit[2]
        total += n * metal_eq(cost[0], cost[1], cost[2])
    return total


def cargo_metal_eq(metal: Any = 0, crystal: Any = 0, deuterium: Any = 0) -> float:
    return metal_eq(metal or 0, crystal or 0, deuterium or 0)


def copy_ships(raw: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[str(sid)] = n
    return out


def copy_flight(raw: Any) -> dict[str, Any]:
    row = raw if isinstance(raw, dict) else {}
    ships = copy_ships(row.get("ships"))
    metal = max(0, int(row.get("cargo_metal") or 0))
    crystal = max(0, int(row.get("cargo_crystal") or 0))
    deuterium = max(0, int(row.get("cargo_deuterium") or 0))
    value_ships = float(row.get("value_ships") or 0) or ships_metal_eq(ships)
    value_cargo = float(row.get("value_cargo") or 0) or cargo_metal_eq(metal, crystal, deuterium)
    role = str(row.get("role") or ROLE_LEAD)
    if role not in (ROLE_LEAD, ROLE_GATHER):
        role = ROLE_LEAD
    status = str(row.get("status") or "")
    if status not in (STATUS_FLYING, STATUS_STANDING):
        status = STATUS_STANDING if status == "landed" else (status or STATUS_STANDING)
    return {
        "fleet_id": str(row.get("fleet_id") or ""),
        "role": role,
        "status": status,
        "origin_id": str(row.get("origin_id") or ""),
        "origin_name": str(row.get("origin_name") or ""),
        "origin_coords": str(row.get("origin_coords") or ""),
        "dest_id": str(row.get("dest_id") or ""),
        "dest_name": str(row.get("dest_name") or ""),
        "dest_coords": str(row.get("dest_coords") or ""),
        "sent_at": float(row.get("sent_at") or 0),
        "eta": float(row.get("eta") or 0),
        "ships": ships,
        "cargo_metal": metal,
        "cargo_crystal": crystal,
        "cargo_deuterium": deuterium,
        "value_ships": value_ships,
        "value_cargo": value_cargo,
        "value_total": float(row.get("value_total") or 0) or (value_ships + value_cargo),
        "at": float(row.get("at") or 0),
        "ver": max(0, int(row.get("ver") or 0)),
        "speed_percent": max(0, int(row.get("speed_percent") or row.get("speed") or 0)),
        "fuel": max(0, int(row.get("fuel") or 0)),
        "before_lead_min": float(row.get("before_lead_min") or 0),
        "place_id": str(row.get("place_id") or ""),
        "leg_index": max(0, int(row.get("leg_index") or 0)),
    }


def copy_position(raw: Any) -> dict[str, Any]:
    row = raw if isinstance(raw, dict) else {}
    data = blank_position()
    data["phase"] = str(row.get("phase") or "")
    data["moon_id"] = str(row.get("moon_id") or "")
    data["moon_name"] = str(row.get("moon_name") or "")
    data["coords"] = str(row.get("coords") or "")
    data["eta"] = float(row.get("eta") or 0)
    return data


def copy_registry(raw: Any) -> dict[str, Any]:
    data = blank_registry()
    if not isinstance(raw, dict) or not raw:
        return data
    data["at"] = float(raw.get("at") or 0)
    data["ver"] = max(0, int(raw.get("ver") or 0))
    data["lead_missing"] = bool(raw.get("lead_missing", True))
    data["lead_id"] = str(raw.get("lead_id") or "")
    data["position"] = copy_position(raw.get("position"))
    flights = []
    for item in raw.get("flights") or []:
        if not isinstance(item, dict):
            continue
        row = copy_flight(item)
        if str(row.get("role") or "") != ROLE_GATHER:
            continue
        flights.append(row)
    data["flights"] = flights
    data["lead_missing"] = True
    data["lead_id"] = ""
    data["position"] = blank_position()
    try:
        from backend.bot.game.fleet.fs_lead import copy_search

        data["lead_search"] = copy_search(raw.get("lead_search"))
    except Exception:
        data["lead_search"] = raw.get("lead_search") if isinstance(raw.get("lead_search"), dict) else {}
    return data


def load_registry() -> dict[str, Any]:
    """Świeży odczyt z dysku. RAM tylko gdy plik jeszcze pusty w tym procesie."""
    global _ram
    disk = copy_registry(load_file(registry_path()))
    if disk.get("ver") or disk.get("flights") or float(disk.get("at") or 0) > 0:
        _ram = disk
        return copy_registry(disk)
    if _ram:
        return copy_registry(_ram)
    return disk


def save_registry(data: dict[str, Any]) -> dict[str, Any]:
    global _ram
    body = copy_registry(data)
    stamp_at_ver(body, prev_ver=body.get("ver"))
    save_file_atomic(registry_path(), body)
    _ram = copy_registry(body)
    return copy_registry(body)


def reset_registry_memory() -> None:
    """Testy: zapomnij RAM, następny odczyt idzie z pliku."""
    global _ram
    _ram = {}


def _moon_label(account: Any, moon_id: str) -> tuple[str, str]:
    mid = str(moon_id or "").strip()
    if not mid or account is None:
        return "", ""
    moon = account.moon(mid) if hasattr(account, "moon") else None
    if moon is None:
        return mid, ""
    from backend.bot.game.account.place_names import moon_label

    name = moon_label(account, moon) or str(getattr(moon, "name", "") or mid).strip()
    coords = str(getattr(moon, "coords", "") or "").strip()
    if not coords:
        parent = None
        pid = str(getattr(moon, "parent_planet_id", "") or "")
        if pid and hasattr(account, "planet"):
            parent = account.planet(pid)
        if parent is not None:
            coords = f"{int(parent.galaxy)}:{int(parent.system)}:{int(parent.position)}"
    return name, coords


def _origin_id_from_state(state: dict[str, Any]) -> str:
    phase = str(state.get("phase") or "")
    standing = str(state.get("standing_id") or "")
    dest = str(state.get("dest_id") or state.get("sent_dest_id") or "")
    partner = str(state.get("partner_id") or "")
    if phase == "flying":
        return standing
    if standing and dest and dest != standing:
        return dest
    if standing and partner and partner != standing:
        return partner
    return standing


def lead_from_cycle(state: dict[str, Any] | None, account: Any | None = None) -> dict[str, Any] | None:
    """Wpis wiodącego FS z continuous_fs_state. None = brak złożonej floty FS."""
    from backend.bot.game.fleet.continuous_fs import (
        copy_cycle_state,
        copy_sent_ships,
        has_own_fs_cycle,
    )

    st = copy_cycle_state(state)
    if not has_own_fs_cycle(st):
        return None
    acc = account
    if acc is None:
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
        except Exception:
            acc = None
    phase = str(st.get("phase") or "")
    status = STATUS_FLYING if phase == "flying" else STATUS_STANDING
    origin_id = _origin_id_from_state(st)
    if status == STATUS_FLYING:
        dest_id = str(st.get("dest_id") or st.get("sent_dest_id") or "")
    else:
        dest_id = str(st.get("standing_id") or "")
    origin_name, origin_coords = _moon_label(acc, origin_id)
    dest_name, dest_coords = _moon_label(acc, dest_id)
    origin_coords = origin_coords or str(st.get("origin_coords") or "")
    dest_coords = dest_coords or str(st.get("dest_coords") or "")
    ships = copy_sent_ships(st.get("sent_ships"))
    metal = max(0, int(st.get("cargo_metal") or 0))
    crystal = max(0, int(st.get("cargo_crystal") or 0))
    deuterium = max(0, int(st.get("cargo_deuterium") or 0))
    value_ships = ships_metal_eq(ships)
    value_cargo = cargo_metal_eq(metal, crystal, deuterium)
    eta = float(st.get("eta") or 0) if status == STATUS_FLYING else 0.0
    return copy_flight(
        {
            "fleet_id": str(st.get("fleet_id") or st.get("cargo_fleet_id") or ""),
            "role": ROLE_LEAD,
            "status": status,
            "origin_id": origin_id,
            "origin_name": origin_name,
            "origin_coords": origin_coords,
            "dest_id": dest_id,
            "dest_name": dest_name,
            "dest_coords": dest_coords,
            "sent_at": float(st.get("sent_at") or 0),
            "eta": eta,
            "ships": ships,
            "cargo_metal": metal,
            "cargo_crystal": crystal,
            "cargo_deuterium": deuterium,
            "value_ships": value_ships,
            "value_cargo": value_cargo,
            "value_total": value_ships + value_cargo,
        }
    )


def position_from_cycle(state: dict[str, Any] | None, account: Any | None = None) -> dict[str, Any]:
    """W locie: cel + ETA. Po lądowaniu: księżyc postoju."""
    from backend.bot.game.fleet.continuous_fs import copy_cycle_state, has_own_fs_cycle

    st = copy_cycle_state(state)
    pos = blank_position()
    if not has_own_fs_cycle(st):
        return pos
    acc = account
    if acc is None:
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
        except Exception:
            acc = None
    phase = str(st.get("phase") or "")
    if phase == "flying":
        moon_id = str(st.get("dest_id") or st.get("sent_dest_id") or "")
        pos["phase"] = STATUS_FLYING
        pos["eta"] = float(st.get("eta") or 0)
    else:
        moon_id = str(st.get("standing_id") or "")
        pos["phase"] = STATUS_STANDING
        pos["eta"] = 0.0
    name, coords = _moon_label(acc, moon_id)
    pos["moon_id"] = moon_id
    pos["moon_name"] = name
    pos["coords"] = coords or (
        str(st.get("dest_coords") or "") if phase == "flying" else ""
    )
    return pos


def _keep_gather_flights(prev: dict[str, Any]) -> list[dict[str, Any]]:
    lead_id = ""
    try:
        from backend.bot.game.fleet.continuous_fs import cycle_state, saved_fs_fleet_id

        lead_id = saved_fs_fleet_id(cycle_state())
    except Exception:
        lead_id = ""
    out = []
    for row in prev.get("flights") or []:
        if str(row.get("role") or "") != ROLE_GATHER:
            continue
        fid = str(row.get("fleet_id") or "").strip()
        if lead_id and fid == lead_id:
            continue
        out.append(copy_flight(row))
    return out


def sync_lead_from_cycle(
    state: dict[str, Any] | None = None,
    account: Any | None = None,
    *,
    fleets: list | None = None,
) -> dict[str, Any]:
    """Rejestr trzyma tylko zbiórkę. Wiodący zawsze z cycle_state()."""
    from backend.bot.game.fleet.continuous_fs import copy_cycle_state, cycle_state

    st = copy_cycle_state(state) if state is not None else copy_cycle_state(cycle_state())
    acc = account
    if acc is None:
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
        except Exception:
            acc = None
    prev = load_registry()
    gather = _keep_gather_flights(prev)
    body = {
        "lead_missing": True,
        "lead_id": "",
        "position": blank_position(),
        "flights": gather,
        "ver": prev.get("ver") or 0,
        "at": prev.get("at") or 0,
        "lead_search": prev.get("lead_search") or {},
    }
    try:
        saved = save_registry(body)
    except Exception as exc:
        logger.debug("zapis fs_registry: %s", exc)
        saved = copy_registry(body)
    lead = lead_from_cycle(st, acc)
    if lead is not None and fleets is not None:
        lead = _refresh_lead_from_eventlist(lead, fleets)
    view = dict(saved)
    view["lead_missing"] = lead is None
    view["lead_id"] = str((lead or {}).get("fleet_id") or "")
    view["position"] = position_from_cycle(st, acc) if lead is not None else blank_position()
    flights = []
    if lead is not None:
        flights.append(lead)
    flights.extend(gather)
    view["flights"] = flights
    return view


def _fleet_by_id(fleets: list | None, fleet_id: str) -> dict[str, Any] | None:
    want = str(fleet_id or "").strip()
    if not want:
        return None
    for row in fleets or []:
        if not isinstance(row, dict):
            continue
        fid = str(row.get("fleet_id") or row.get("id") or "").strip()
        if fid == want:
            return row
    return None


def _refresh_lead_from_eventlist(lead: dict[str, Any], fleets: list | None) -> dict[str, Any]:
    """Po skanie: ETA i ładunek z eventlisty, gdy fleet_id jest na liście."""
    row = _fleet_by_id(fleets, str(lead.get("fleet_id") or ""))
    if row is None:
        return lead
    out = copy_flight(lead)
    arrive = float(row.get("arrival_time") or row.get("eta") or 0)
    if arrive > 0:
        out["eta"] = arrive
        out["status"] = STATUS_FLYING
    cargo = row.get("cargo") if isinstance(row.get("cargo"), dict) else {}
    metal = int(cargo.get("metal") or cargo.get("M") or 0)
    crystal = int(cargo.get("crystal") or cargo.get("K") or 0)
    deuterium = int(cargo.get("deuterium") or cargo.get("D") or 0)
    if metal + crystal + deuterium > 0:
        out["cargo_metal"] = max(0, metal)
        out["cargo_crystal"] = max(0, crystal)
        out["cargo_deuterium"] = max(0, deuterium)
        out["value_cargo"] = cargo_metal_eq(out["cargo_metal"], out["cargo_crystal"], out["cargo_deuterium"])
        out["value_total"] = float(out["value_ships"]) + float(out["value_cargo"])
    ships = copy_ships(row.get("ships"))
    if ships:
        out["ships"] = ships
        out["value_ships"] = ships_metal_eq(ships)
        out["value_total"] = float(out["value_ships"]) + float(out["value_cargo"])
    return out


def check_registry_on_eventlist(fleets: list | None = None) -> dict[str, Any]:
    """Po restarcie / skanie: wiodący fleet_id na eventliście → flying + ETA."""
    live = fleets
    if live is None:
        try:
            from backend.bot.game.fleet_watch.store import get_snapshot

            live = list(get_snapshot().get("fleets") or [])
        except Exception:
            live = []
    data = load_registry()
    state = {}
    try:
        from backend.bot.game.fleet.continuous_fs import cycle_state

        state = cycle_state()
        lead = lead_from_cycle(state)
    except Exception:
        lead = None
    view = dict(data)
    gather = _keep_gather_flights(data)
    flights = []
    if lead is not None:
        found = _fleet_by_id(live, str(lead.get("fleet_id") or ""))
        if found is not None:
            lead = _refresh_lead_from_eventlist(lead, live)
        flights.append(lead)
        view["lead_missing"] = False
        view["lead_id"] = str(lead.get("fleet_id") or "")
        view["position"] = position_from_cycle(state)
    flights.extend(gather)
    view["flights"] = flights
    return view


def boot_fs_registry() -> dict[str, Any]:
    """Start bota: czytaj plik, złóż z continuous_fs_state, sprawdź eventlistę."""
    reset_registry_memory()
    load_registry()
    try:
        from backend.bot.game.account.fleet_stock import migrate_fleet_positions

        migrate_fleet_positions()
    except Exception as exc:
        logger.debug("migracja fleet_positions: %s", exc)
    try:
        from backend.bot.game.fleet.continuous_fs import cycle_state

        state = cycle_state()
    except Exception:
        state = {}
    data = sync_lead_from_cycle(state)
    try:
        data = check_registry_on_eventlist()
        data = sync_lead_from_cycle(state)
        refresh_gather_flights()
    except Exception as exc:
        logger.debug("fs_registry start: %s", exc)
    return data


def after_eventlist_scan(fleets: list | None = None) -> None:
    """Haczyk po zapisie eventlisty — bez własnej logiki lotu."""
    try:
        check_registry_on_eventlist(fleets)
        sync_lead_from_cycle(fleets=fleets)
        refresh_gather_flights(fleets)
    except Exception as exc:
        logger.debug("fs_registry po skanie: %s", exc)


def upsert_gather_flight(flight: dict[str, Any]) -> dict[str, Any]:
    """Dopisz albo podmień lot zbiórki. Przetrwa restart w fs_registry.json."""
    data = load_registry()
    row = copy_flight(flight)
    row["role"] = ROLE_GATHER
    fid = str(row.get("fleet_id") or "")
    place = str(row.get("place_id") or "")
    origin = str(row.get("origin_id") or "")
    kept = []
    replaced = False
    for item in data.get("flights") or []:
        same_id = fid and str(item.get("fleet_id") or "") == fid
        same_leg = (
            str(item.get("role") or "") == ROLE_GATHER
            and str(item.get("origin_id") or "") == origin
            and str(item.get("place_id") or "") == place
            and str(item.get("status") or "") == STATUS_FLYING
        )
        if same_id or same_leg:
            kept.append(row)
            replaced = True
            continue
        kept.append(copy_flight(item))
    if not replaced:
        kept.append(row)
    data["flights"] = kept
    return save_registry(data)


def drop_gather_flight(*, fleet_id: str = "", origin_id: str = "", dest_id: str = "") -> dict[str, Any]:
    data = load_registry()
    want_id = str(fleet_id or "").strip()
    want_o = str(origin_id or "").strip()
    want_d = str(dest_id or "").strip()
    kept = []
    for item in data.get("flights") or []:
        if str(item.get("role") or "") != ROLE_GATHER:
            kept.append(copy_flight(item))
            continue
        if want_id and str(item.get("fleet_id") or "") == want_id:
            continue
        if (not want_id) and want_o and str(item.get("origin_id") or "") == want_o:
            if not want_d or str(item.get("dest_id") or "") == want_d:
                continue
        kept.append(copy_flight(item))
    data["flights"] = kept
    return save_registry(data)


def gather_flights_flying() -> list[dict[str, Any]]:
    out = []
    for row in load_registry().get("flights") or []:
        if str(row.get("role") or "") == ROLE_GATHER and str(row.get("status") or "") == STATUS_FLYING:
            out.append(copy_flight(row))
    return out


def refresh_gather_flights(fleets: list | None = None) -> list[dict[str, Any]]:
    """Po eventliście: ETA z żywego lotu; po zniknięciu i ETA — lądowanie."""
    live = fleets
    if live is None:
        try:
            from backend.bot.game.fleet_watch.store import get_snapshot

            live = list(get_snapshot().get("fleets") or [])
        except Exception:
            live = []
    now = time.time()
    landed: list[dict[str, Any]] = []
    data = load_registry()
    kept = []
    changed = False
    for row in data.get("flights") or []:
        item = copy_flight(row)
        if str(item.get("role") or "") != ROLE_GATHER:
            kept.append(item)
            continue
        if str(item.get("status") or "") != STATUS_FLYING:
            kept.append(item)
            if str(item.get("status") or "") == STATUS_STANDING:
                landed.append(copy_flight(item))
            continue
        found = _fleet_by_id(live, str(item.get("fleet_id") or ""))
        if found is not None:
            arrive = float(found.get("arrival_time") or found.get("eta") or 0)
            if arrive > 0 and abs(arrive - float(item.get("eta") or 0)) > 0.5:
                item["eta"] = arrive
                changed = True
            ships = copy_ships(found.get("ships"))
            if ships:
                item["ships"] = ships
                item["value_ships"] = ships_metal_eq(ships)
                item["value_total"] = float(item["value_ships"]) + float(item.get("value_cargo") or 0)
                changed = True
            kept.append(item)
            continue
        eta = float(item.get("eta") or 0)
        if eta > 0 and now + 2.0 < eta:
            kept.append(item)
            continue
        item["status"] = STATUS_STANDING
        landed.append(copy_flight(item))
        kept.append(item)
        changed = True
    if changed:
        data["flights"] = kept
        try:
            save_registry(data)
        except Exception as exc:
            logger.debug("zapis lotów zbiórki: %s", exc)
    standing = []
    for row in (load_registry().get("flights") or []):
        if str(row.get("role") or "") == ROLE_GATHER and str(row.get("status") or "") == STATUS_STANDING:
            standing.append(copy_flight(row))
    return standing or landed


def _name_to_ship_id() -> dict[str, int]:
    from backend.bot.game.expeditions.compose import SHIP_META

    out: dict[str, int] = {}
    for sid, meta in SHIP_META.items():
        out[str(meta.get("label") or "")] = int(sid)
        out[str(meta.get("short") or "")] = int(sid)
        out[str(sid)] = int(sid)
    out["Satelita słoneczny"] = 212
    out["Pełzacz"] = 217
    return out


def ships_from_fleet_row(raw: Any) -> dict[str, int]:
    """Statki z eventlisty: klucze-ID albo polskie nazwy."""
    if not isinstance(raw, dict):
        return {}
    names = _name_to_ship_id()
    out: dict[str, int] = {}
    for key, value in raw.items():
        try:
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if n <= 0:
            continue
        sid = 0
        try:
            sid = int(key)
        except (TypeError, ValueError):
            sid = int(names.get(str(key), 0) or 0)
        if sid > 0:
            out[str(sid)] = out.get(str(sid), 0) + n
    return out


def cargo_from_fleet_row(raw: Any) -> tuple[int, int, int]:
    cargo = raw if isinstance(raw, dict) else {}
    metal = int(cargo.get("metal") or cargo.get("Metal") or cargo.get("M") or 0)
    crystal = int(cargo.get("crystal") or cargo.get("Kryształ") or cargo.get("K") or 0)
    deuterium = int(
        cargo.get("deuterium") or cargo.get("Deuter") or cargo.get("D") or 0
    )
    return max(0, metal), max(0, crystal), max(0, deuterium)


def _body_coords(body: Any, account: Any, *, moon: bool) -> str:
    if moon:
        raw = str(getattr(body, "coords", "") or "").strip()
        if raw:
            return raw.replace("[", "").replace("]", "")
        pid = str(getattr(body, "parent_planet_id", "") or "")
        parent = account.planet(pid) if pid and hasattr(account, "planet") else None
        if parent is not None:
            return f"{int(parent.galaxy)}:{int(parent.system)}:{int(parent.position)}"
        return ""
    return f"{int(body.galaxy)}:{int(body.system)}:{int(body.position)}"


def _find_origin_body(account: Any, coords: str, is_moon: bool) -> tuple[Any, str]:
    want = str(coords or "").replace("[", "").replace("]", "").strip()
    if not want or account is None:
        return None, ""
    if is_moon:
        for mid, moon in (getattr(account, "moons", None) or {}).items():
            if _body_coords(moon, account, moon=True) == want:
                return moon, str(mid)
        return None, ""
    for pid, planet in (getattr(account, "planets", None) or {}).items():
        if _body_coords(planet, account, moon=False) == want:
            return planet, str(pid)
    return None, ""


def _origin_scan_at(body: Any, *, moon: bool) -> float:
    if body is None:
        return 0.0
    if moon:
        return float(getattr(body, "ships_at", 0) or getattr(body, "scanned_at", 0) or 0)
    return float(getattr(body, "resources_at", 0) or 0)


def _subtract_ships(have: dict[str, int], gone: dict[str, int]) -> dict[str, int]:
    out = dict(have)
    for sid, n in gone.items():
        left = max(0, int(out.get(sid, 0) or 0) - int(n or 0))
        if left > 0:
            out[sid] = left
        elif sid in out:
            del out[sid]
    return out


def _ships_cover(have: dict[str, int], need: dict[str, int]) -> bool:
    if not need:
        return False
    for sid, n in need.items():
        if int(have.get(sid, 0) or 0) < int(n or 0):
            return False
    return True


def _live_own_flying_fleets() -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import get_live_snapshot

        rows = list((get_live_snapshot() or {}).get("fleets") or [])
    except Exception:
        rows = []
    out = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if row.get("is_own") is False:
            continue
        if str(row.get("status") or "flight") == "done":
            continue
        eta = float(row.get("arrival_time") or row.get("eta") or 0)
        if eta > 0 and eta <= time.time():
            continue
        out.append(row)
    return out


def account_metal_eq(account: Any, registry: dict[str, Any] | None = None) -> float:
    """
    Mianownik % konta:
    statki + surowce na planetach i księżycach + wszystkie własne floty w locie.
    Ładunek liczony raz. Budynków nie ma. Gdy skan miejsca jest starszy niż wylot,
    statki odlotu nie siedzą drugi raz na księżycu/planecie.
    """
    if account is None:
        return 0.0
    standing_ships: dict[str, dict[str, int]] = {}
    total = 0.0
    for pid, planet in (getattr(account, "planets", None) or {}).items():
        total += cargo_metal_eq(
            getattr(planet, "metal", 0),
            getattr(planet, "crystal", 0),
            getattr(planet, "deuterium", 0),
        )
        standing_ships[f"p:{pid}"] = copy_ships(getattr(planet, "ships", None) or {})
    for mid, moon in (getattr(account, "moons", None) or {}).items():
        total += cargo_metal_eq(
            getattr(moon, "metal", 0),
            getattr(moon, "crystal", 0),
            getattr(moon, "deuterium", 0),
        )
        standing_ships[f"m:{mid}"] = copy_ships(getattr(moon, "ships", None) or {})

    live = _live_own_flying_fleets()
    flying_rows: list[dict[str, Any]] = []
    if live:
        flying_rows = live
    else:
        data = registry if isinstance(registry, dict) else load_registry()
        for flight in data.get("flights") or []:
            if str(flight.get("status") or "") == STATUS_FLYING:
                flying_rows.append(flight)

    seen_ids: set[str] = set()
    for flight in flying_rows:
        fid = str(flight.get("fleet_id") or flight.get("id") or "")
        if fid and fid in seen_ids:
            continue
        if fid:
            seen_ids.add(fid)
        ships = ships_from_fleet_row(flight.get("ships"))
        metal, crystal, deuterium = cargo_from_fleet_row(flight.get("cargo"))
        if metal + crystal + deuterium <= 0:
            metal = max(0, int(flight.get("cargo_metal") or 0))
            crystal = max(0, int(flight.get("cargo_crystal") or 0))
            deuterium = max(0, int(flight.get("cargo_deuterium") or 0))
        total += ships_metal_eq(ships)
        total += cargo_metal_eq(metal, crystal, deuterium)

        origin_moon = bool(flight.get("origin_moon"))
        origin_coords = str(flight.get("origin_coords") or "")
        if not origin_coords:
            origin_id = str(flight.get("origin_id") or "")
            if origin_id and hasattr(account, "moon") and account.moon(origin_id) is not None:
                origin_moon = True
                body = account.moon(origin_id)
                key = f"m:{origin_id}"
            elif origin_id and hasattr(account, "planet") and account.planet(origin_id) is not None:
                origin_moon = False
                body = account.planet(origin_id)
                key = f"p:{origin_id}"
            else:
                continue
        else:
            body, bid = _find_origin_body(account, origin_coords, origin_moon)
            if body is None:
                continue
            key = f"{'m' if origin_moon else 'p'}:{bid}"
        have = standing_ships.get(key) or {}
        scan_at = _origin_scan_at(body, moon=origin_moon)
        sent_at = float(flight.get("sent_at") or 0)
        stale = bool(sent_at > 0 and scan_at > 0 and scan_at < sent_at)
        same_as_fleet = _ships_cover(have, ships) and ships_metal_eq(have) <= ships_metal_eq(ships) + 1.0
        if stale or same_as_fleet:
            standing_ships[key] = _subtract_ships(have, ships)

    for ships in standing_ships.values():
        total += ships_metal_eq(ships)
    return total


def _moon_stock(account: Any, moon_id: str) -> dict[str, int]:
    empty = {"metal": 0, "crystal": 0, "deuterium": 0}
    if account is None or not moon_id:
        return empty
    moon = account.moon(moon_id) if hasattr(account, "moon") else None
    if moon is None:
        return empty
    return {
        "metal": int(getattr(moon, "metal", 0) or 0),
        "crystal": int(getattr(moon, "crystal", 0) or 0),
        "deuterium": int(getattr(moon, "deuterium", 0) or 0),
    }


def _fs_keep_deuterium(moon_id: str, account: Any) -> int:
    from backend.bot.game.fleet.continuous_fs import (
        deut_keep_for_origin,
        estimate_wave_deut_info,
        expo_moon_id,
        expo_waves_keep,
    )

    expo = expo_moon_id(settings, account)
    if str(moon_id or "") != str(expo or ""):
        return deut_keep_for_origin(moon_id, expo, wave_deut=0)
    wave = 0
    try:
        from backend.bot.game.expeditions.need import load_expo_need

        wave = int((load_expo_need() or {}).get("wave_d") or 0)
    except Exception:
        wave = 0
    if wave <= 0 and account is not None:
        slots = int(getattr(settings, "expedition_slots_limit", 0) or 0) or 16
        try:
            wave, _src = estimate_wave_deut_info(account, expo, slots)
        except Exception:
            wave = 0
    keep = deut_keep_for_origin(moon_id, expo, wave_deut=wave)
    if wave > 0:
        return max(0, int(wave)) * expo_waves_keep()
    return keep


def _next_flight_plan(account: Any, state: dict[str, Any], lead: dict[str, Any] | None) -> dict[str, Any]:
    from backend.bot.game.calc.account import flight_params
    from backend.bot.game.calc.flight import flight
    from backend.bot.game.fleet.continuous_fs import (
        expo_moon_id,
        fs_speed_once_armed,
        fs_speed_percent,
        next_fs_dest_id,
    )

    empty = {
        "dest_id": "",
        "dest_name": "",
        "dest_coords": "",
        "speed_percent": 100 if fs_speed_once_armed(state) else fs_speed_percent(),
        "seconds": 0,
        "deuterium": 0,
        "from_id": "",
        "from_name": "",
    }
    if lead is None or account is None:
        return empty
    expo = expo_moon_id(settings, account)
    partner = str(state.get("partner_id") or "")
    if str(lead.get("status") or "") == STATUS_FLYING:
        stand = str(lead.get("dest_id") or "")
    else:
        stand = str(state.get("standing_id") or lead.get("dest_id") or "")
    dest_id = next_fs_dest_id(stand, expo, partner)
    dest_name, dest_coords = _moon_label(account, dest_id)
    from_name, _from_c = _moon_label(account, stand)
    ships: dict[int, int] = {}
    for key, value in (lead.get("ships") or {}).items():
        try:
            ships[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    seconds = 0
    fuel = 0
    origin = account.moon(stand) if stand and hasattr(account, "moon") else None
    dest = account.moon(dest_id) if dest_id and hasattr(account, "moon") else None
    if origin is not None and dest is not None and ships:
        try:
            params = flight_params()
            oc = _coords_tuple(origin, account)
            dc = _coords_tuple(dest, account)
            # Misja 4 „Stacjonuj” w grze idzie prędkością flot przyjaznych,
            # nie prędkością obrońców (`holding`). Inaczej czas wychodzi ×2.
            info = flight(
                oc,
                dc,
                ships,
                uni=params.get("uni"),
                drives=params.get("drives"),
                percent=100 if fs_speed_once_armed(state) else fs_speed_percent(),
                mission="peaceful",
                player_class=str(params.get("player_class") or "none"),
                hyperspace_tech=int(params.get("hyperspace_tech") or 0),
            )
            seconds = int(info.get("seconds") or 0)
            fuel = int(info.get("deuterium") or 0)
        except Exception:
            seconds = 0
            fuel = 0
    return {
        "dest_id": dest_id,
        "dest_name": dest_name,
        "dest_coords": dest_coords,
        "speed_percent": 100 if fs_speed_once_armed(state) else fs_speed_percent(),
        "seconds": seconds,
        "deuterium": fuel,
        "from_id": stand,
        "from_name": from_name,
    }


def _coords_tuple(moon: Any, account: Any) -> tuple[int, int, int]:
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
        return int(parent.galaxy), int(parent.system), int(parent.position)
    return 0, 0, 0


def _hub_plan(account: Any, state: dict[str, Any], lead: dict[str, Any] | None) -> dict[str, Any]:
    from backend.bot.game.account.dispatch import find_hub
    from backend.bot.game.account.hub_queue import hub_pool, hub_reserve, hub_stock
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

    empty = {
        "hub_id": "",
        "flying": False,
        "land_at": 0.0,
        "dest_name": "",
        "stock": {"metal": 0, "crystal": 0, "deuterium": 0},
        "pool": {"metal": 0, "crystal": 0, "deuterium": 0},
        "reserve": {"metal": 0, "crystal": 0, "deuterium": 0},
        "cargo": {"metal": 0, "crystal": 0, "deuterium": 0},
        "dest_stock": {"metal": 0, "crystal": 0, "deuterium": 0},
    }
    if account is None:
        return empty
    hub = None
    try:
        hub = find_hub(account)
    except Exception:
        hub = None
    hid = ""
    if continuous_fs_on():
        hid = str(current_fs_hub_id(account) or "")
    if not hid and hub is not None:
        hid = str(getattr(hub, "id", "") or "")
    flying = bool(lead and str(lead.get("status") or "") == STATUS_FLYING)
    land_at = float((lead or {}).get("eta") or 0) if flying else 0.0
    dest_name = str((lead or {}).get("dest_name") or "")
    dest_stock = _moon_stock(account, hid)
    cargo = {
        "metal": int((lead or {}).get("cargo_metal") or 0) if flying else 0,
        "crystal": int((lead or {}).get("cargo_crystal") or 0) if flying else 0,
        "deuterium": int((lead or {}).get("cargo_deuterium") or 0) if flying else 0,
    }
    stock = dest_stock
    pool = {"metal": 0, "crystal": 0, "deuterium": 0}
    reserve = {"metal": 0, "crystal": 0, "deuterium": 0}
    if hub is not None:
        try:
            stock = hub_stock(account, hub)
            pool = hub_pool(account, hub)
            reserve = hub_reserve(str(getattr(hub, "id", "") or hid), account=account)
            flying = bool(getattr(hub, "flying", False)) or flying
            land_at = float(getattr(hub, "land_at", 0) or land_at)
            dest_name = str(getattr(hub, "dest_name", "") or dest_name)
        except Exception:
            pass
    if flying:
        stock = {
            "metal": int(dest_stock["metal"]) + int(cargo["metal"]),
            "crystal": int(dest_stock["crystal"]) + int(cargo["crystal"]),
            "deuterium": int(dest_stock["deuterium"]) + int(cargo["deuterium"]),
        }
        reserve = hub_reserve(hid, account=account)
        pool = {key: max(0, int(stock[key]) - int(reserve[key])) for key in stock}
    return {
        "hub_id": hid,
        "flying": flying,
        "land_at": land_at,
        "dest_name": dest_name,
        "stock": stock,
        "pool": pool,
        "reserve": reserve,
        "cargo": cargo,
        "dest_stock": dest_stock,
    }


def _slots_plan() -> dict[str, int]:
    try:
        from backend.bot.game.fleet_watch.store import count_own_fleet_used, count_own_mission, get_slots

        slots = get_slots()
        return {
            "fleet_used": int(count_own_fleet_used() or 0),
            "fleet_max": int(slots.get("fleet_max") or 0),
            "expo_used": int(count_own_mission(15) or 0),
            "expo_max": int(slots.get("expedition_max") or 0),
        }
    except Exception:
        return {"fleet_used": 0, "fleet_max": 0, "expo_used": 0, "expo_max": 0}


def fs_card_payload() -> dict[str, Any]:
    """Dane karty FS: rejestr + plan wokół wiodącego."""
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.continuous_fs import (
        copy_cycle_state,
        cycle_state,
        expo_moon_id,
        expo_waves_keep,
        fs_speed_once_payload,
        fs_speed_percent,
        partner_deut_keep,
    )

    account = None
    try:
        account = load_account()
    except Exception:
        account = None
    try:
        state = copy_cycle_state(cycle_state())
    except Exception:
        state = {}
    registry = load_registry()
    lead = lead_from_cycle(state, account)
    gather = _keep_gather_flights(registry)
    lead_missing = lead is None
    expo_id = expo_moon_id(settings, account) if account is not None else str(
        getattr(settings, "continuous_fs_expo_moon_id", "") or ""
    )
    partner_id = str(state.get("partner_id") or "")
    if lead is not None:
        ends = {str(lead.get("origin_id") or ""), str(lead.get("dest_id") or "")}
        if expo_id in ends:
            other = [mid for mid in ends if mid and mid != expo_id]
            if other:
                partner_id = other[0]
    expo_name, expo_coords = _moon_label(account, expo_id)
    partner_name, partner_coords = _moon_label(account, partner_id)
    expo_stock = _moon_stock(account, expo_id)
    partner_stock = _moon_stock(account, partner_id)
    expo_keep = _fs_keep_deuterium(expo_id, account) if expo_id else 0
    partner_keep = partner_deut_keep()
    account_value = account_metal_eq(account, registry)
    lead_value = float((lead or {}).get("value_total") or 0)
    pct = (100.0 * lead_value / account_value) if account_value > 0 else 0.0
    search_fields = {}
    try:
        from backend.bot.game.fleet.fs_lead import lead_card_fields

        search_fields = lead_card_fields()
    except Exception:
        search_fields = {}
    missing_text = ""
    if lead_missing:
        if bool(getattr(settings, "continuous_fs_enabled", False)):
            missing_text = str(search_fields.get("lead_missing_text") or "brak wiodącego – szukam")
        else:
            missing_text = "brak wiodącego FS"
    payload = {
        "ok": True,
        "at": float(registry.get("at") or 0),
        "ver": int(registry.get("ver") or 0),
        "lead_missing": bool(lead_missing),
        "lead_missing_text": missing_text,
        "lead_search": search_fields.get("lead_search") or registry.get("lead_search") or {},
        "lead_pick_reason": str(search_fields.get("lead_pick_reason") or ""),
        "lead_candidates": list(search_fields.get("lead_candidates") or []),
        "lead": lead,
        "position": position_from_cycle(state, account) if lead is not None else blank_position(),
        "flights": ([lead] if lead is not None else []) + gather,
        "account_value": account_value,
        "lead_value_pct": pct,
        "next_flight": _next_flight_plan(account, state, lead),
        "expo_moon": {
            "id": expo_id,
            "name": expo_name,
            "coords": expo_coords,
            "deuterium": int(expo_stock["deuterium"]),
            "keep_deuterium": int(expo_keep),
            "waves_keep": expo_waves_keep(),
        },
        "partner_moon": {
            "id": partner_id,
            "name": partner_name,
            "coords": partner_coords,
            "deuterium": int(partner_stock["deuterium"]),
            "keep_deuterium": int(partner_keep),
        },
        "hub": _hub_plan(account, state, lead),
        "slots": _slots_plan(),
        "settings": {
            "continuous_fs_enabled": bool(getattr(settings, "continuous_fs_enabled", False)),
            "continuous_fs_expo_moon_id": str(getattr(settings, "continuous_fs_expo_moon_id", "") or ""),
            "continuous_fs_speed_percent": fs_speed_percent(),
            "continuous_fs_expo_waves": expo_waves_keep(),
            "continuous_fs_partner_deut": partner_deut_keep(),
        },
        "speed_once": fs_speed_once_payload(state),
        "now": time.time(),
        "legs": list(state.get("legs") or []),
        "dep_at": float(state.get("depart_at") or state.get("sent_at") or 0) or None,
        "arr_at": float(state.get("eta") or state.get("landed_at") or 0) or None,
    }
    try:
        from backend.bot.game.fleet.fs_gather import gather_card_payload

        payload.update(gather_card_payload(account, lead, state))
    except Exception as exc:
        logger.debug("karta FS zbiórka: %s", exc)
        payload["gather_plan"] = {"dry_run": True, "rows": [], "places": [], "slots": {}}
        payload["fleet_scan"] = {"text": "błąd planu zbiórki"}
    return payload
