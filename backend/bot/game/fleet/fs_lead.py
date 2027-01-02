"""
Wybór i zmiana wiodącego FS.

Start bez cyklu: eventlista → skan flot → pierwszy lot.
Wiodący to flota ciągłego FS z rejestru. Najcenniejsza flota tylko gdy FS nie leci i nie stoi.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.fleet.fs_registry import (
    cargo_from_fleet_row,
    cargo_metal_eq,
    copy_ships,
    ships_from_fleet_row,
    ships_metal_eq,
)
from backend.bot.log import logger

SEARCH_TEXT = "brak wiodącego – szukam"
_search: dict[str, Any] = {}
_scan_requested_at = 0.0
_last_switch_key = ""


def blank_search() -> dict[str, Any]:
    return {
        "phase": "",
        "text": "",
        "done": 0,
        "total": 0,
        "candidates": [],
        "chosen": {},
        "reason": "",
    }


def copy_search(raw: Any) -> dict[str, Any]:
    data = blank_search()
    row = raw if isinstance(raw, dict) else {}
    data["phase"] = str(row.get("phase") or "")
    data["text"] = str(row.get("text") or "")
    data["done"] = max(0, int(row.get("done") or 0))
    data["total"] = max(0, int(row.get("total") or 0))
    cands = []
    for item in row.get("candidates") or []:
        if isinstance(item, dict):
            cands.append(
                {
                    "kind": str(item.get("kind") or ""),
                    "place_id": str(item.get("place_id") or ""),
                    "name": str(item.get("name") or ""),
                    "fleet_id": str(item.get("fleet_id") or ""),
                    "value": float(item.get("value") or 0),
                }
            )
    data["candidates"] = cands
    chosen = row.get("chosen") if isinstance(row.get("chosen"), dict) else {}
    data["chosen"] = dict(chosen) if chosen else {}
    data["reason"] = str(row.get("reason") or "")
    return data


def search_state() -> dict[str, Any]:
    if _search:
        return copy_search(_search)
    try:
        from backend.bot.game.fleet.fs_registry import load_registry

        return copy_search(load_registry().get("lead_search"))
    except Exception:
        return blank_search()


def reset_lead_memory() -> None:
    global _search, _scan_requested_at, _last_switch_key
    _search = {}
    _scan_requested_at = 0.0
    _last_switch_key = ""


def _save_search(data: dict[str, Any]) -> dict[str, Any]:
    global _search
    body = copy_search(data)
    _search = body
    try:
        from backend.bot.game.fleet.fs_registry import load_registry, save_registry

        reg = load_registry()
        reg["lead_search"] = body
        save_registry(reg)
    except Exception as exc:
        logger.debug("zapis szukania wiodącego: %s", exc)
    return body


def _norm_coords(text: Any) -> str:
    return str(text or "").strip().strip("[]").replace(" ", "")


def _place_name(account: Any, place_id: str) -> str:
    from backend.bot.game.fleet.fs_gather import _place_label

    if account is None or not place_id:
        return str(place_id or "")
    if hasattr(account, "moon") and account.moon(place_id) is not None:
        name, _c = _place_label(account, place_id, "moon")
        return name
    name, _c = _place_label(account, place_id, "planet")
    return name


def _moon_id_at(account: Any, coords: str) -> str:
    from backend.bot.game.account.fleet_stock import place_id_by_coords

    return place_id_by_coords(account, coords, moon=True)


def _planet_id_at(account: Any, coords: str) -> str:
    from backend.bot.game.account.fleet_stock import place_id_by_coords

    return place_id_by_coords(account, coords, moon=False)


def flyable_above_reserve(ships: dict[str, int], place_id: str) -> dict[str, int]:
    """Statki ponad rezerwy, bez satelit / pełzaczy / kolonizatorów."""
    from backend.bot.game.fleet.fs_gather import reserve_for, split_take

    _stand, _keep, fly = split_take(copy_ships(ships), reserve_for(place_id))
    return fly


def standing_candidates(account: Any) -> list[dict[str, Any]]:
    from backend.bot.game.fleet.fs_gather import list_places, place_stock

    out: list[dict[str, Any]] = []
    if account is None:
        return out
    for place in list_places(account):
        stock = place_stock(place)
        ships = stock["ships"] if stock.get("from_scan") else copy_ships(place.get("ships"))
        fly = flyable_above_reserve(ships, str(place["id"]))
        value = ships_metal_eq(fly)
        if value <= 0:
            continue
        out.append(
            {
                "kind": "standing",
                "place_id": str(place["id"]),
                "place_kind": str(place.get("kind") or ""),
                "name": str(place.get("name") or place["id"]),
                "coords": str(place.get("coords") or ""),
                "fleet_id": "",
                "ships": fly,
                "value": value,
                "cargo_metal": 0,
                "cargo_crystal": 0,
                "cargo_deuterium": 0,
            }
        )
    out.sort(key=lambda row: (-float(row["value"]), str(row["place_id"])))
    return out


def flying_candidates(account: Any, fleets: list | None) -> list[dict[str, Any]]:
    """Własne Stacjonuj, których cel lądowania to własny księżyc."""
    out: list[dict[str, Any]] = []
    if account is None:
        return out
    now = time.time()
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if fleet.get("is_own") is False and str(fleet.get("relation") or "") != "own":
            continue
        if int(fleet.get("mission_type") or 0) != 4:
            continue
        eta = float(fleet.get("arrival_time") or fleet.get("eta") or 0)
        if eta > 0 and eta <= now:
            continue
        returning = bool(fleet.get("return_flight"))
        land_coords = _norm_coords(
            fleet.get("origin_coords") if returning else fleet.get("dest_coords")
        )
        dest_moon = bool(fleet.get("origin_moon") if returning else fleet.get("dest_moon"))
        land_id = _moon_id_at(account, land_coords)
        if not land_id and dest_moon:
            land_id = _moon_id_at(account, land_coords)
        if not land_id:
            continue
        origin_coords = _norm_coords(
            fleet.get("dest_coords") if returning else fleet.get("origin_coords")
        )
        origin_moon = bool(fleet.get("dest_moon") if returning else fleet.get("origin_moon"))
        origin_id = _moon_id_at(account, origin_coords) if origin_moon else ""
        if not origin_id:
            origin_id = _planet_id_at(account, origin_coords) or _moon_id_at(account, origin_coords)
        ships = ships_from_fleet_row(fleet.get("ships"))
        metal, crystal, deuterium = cargo_from_fleet_row(fleet.get("cargo"))
        value = ships_metal_eq(ships) + cargo_metal_eq(metal, crystal, deuterium)
        if value <= 0:
            n = max(0, int(fleet.get("ships_total") or 0))
            if n <= 0:
                continue
        fid = str(fleet.get("fleet_id") or "").strip()
        out.append(
            {
                "kind": "flying",
                "place_id": land_id,
                "place_kind": "moon",
                "name": _place_name(account, land_id),
                "coords": land_coords,
                "origin_id": origin_id,
                "origin_coords": origin_coords,
                "dest_id": land_id,
                "dest_coords": land_coords,
                "fleet_id": fid,
                "ships": ships,
                "value": value,
                "eta": eta,
                "cargo_metal": metal,
                "cargo_crystal": crystal,
                "cargo_deuterium": deuterium,
                "returning": returning,
            }
        )
    out.sort(key=lambda row: (-float(row["value"]), str(row.get("fleet_id") or "")))
    return out


def _best_standing_value(standing: list[dict[str, Any]]) -> float:
    if not standing:
        return 0.0
    return max(float(row.get("value") or 0) for row in standing)


def pick_flying_over_standing(
    flying: list[dict[str, Any]],
    standing: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Lot Stacjonuj wart więcej niż każda stojąca flota."""
    if not flying:
        return None
    best = flying[0]
    if float(best.get("value") or 0) > _best_standing_value(standing):
        return best
    return None


def pick_best_standing(standing: list[dict[str, Any]]) -> dict[str, Any] | None:
    if not standing:
        return None
    return standing[0]


def current_lead_value(state: dict[str, Any] | None = None) -> float:
    from backend.bot.game.fleet.continuous_fs import cycle_state, has_own_fs_cycle
    from backend.bot.game.fleet.fs_registry import lead_from_cycle

    st = state if isinstance(state, dict) else cycle_state()
    if not has_own_fs_cycle(st):
        return 0.0
    lead = lead_from_cycle(st)
    value = 0.0
    if lead is None:
        ships = copy_ships(st.get("sent_ships"))
        cargo = cargo_metal_eq(
            st.get("cargo_metal"),
            st.get("cargo_crystal"),
            st.get("cargo_deuterium"),
        )
        value = ships_metal_eq(ships) + cargo
    else:
        value = float(lead.get("value_total") or 0)
    if str(st.get("phase") or "") == "landed":
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
            standing = str(st.get("standing_id") or "")
            moon = acc.moon(standing) if standing and hasattr(acc, "moon") else None
            if moon is not None:
                fly = flyable_above_reserve(copy_ships(getattr(moon, "ships", None) or {}), standing)
                value = max(value, ships_metal_eq(fly))
        except Exception:
            pass
    return value


def _live_fleets() -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        return list(get_snapshot().get("fleets") or [])
    except Exception:
        return []


def _candidate_rows(flying: list[dict[str, Any]], standing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows = []
    for item in flying + standing:
        rows.append(
            {
                "kind": str(item.get("kind") or ""),
                "place_id": str(item.get("place_id") or ""),
                "name": str(item.get("name") or ""),
                "fleet_id": str(item.get("fleet_id") or ""),
                "value": float(item.get("value") or 0),
            }
        )
    rows.sort(key=lambda row: -float(row["value"]))
    return rows


def _partner_for(account: Any, standing_id: str, expo_id: str) -> str:
    from backend.bot.game.fleet.continuous_fs import pick_partner_moon

    stand = str(standing_id or "")
    expo = str(expo_id or "")
    if stand and stand != expo:
        return stand
    moons = []
    for mid, moon in (getattr(account, "moons", None) or {}).items():
        moons.append(
            {
                "id": str(mid),
                "coords": str(getattr(moon, "coords", "") or ""),
                "is_moon": True,
                "galaxy": 0,
                "system": 0,
                "position": 0,
            }
        )
        parent = None
        pid = str(getattr(moon, "parent_planet_id", "") or "")
        if pid and hasattr(account, "planet"):
            parent = account.planet(pid)
        if parent is not None:
            moons[-1]["galaxy"] = int(parent.galaxy)
            moons[-1]["system"] = int(parent.system)
            moons[-1]["position"] = int(parent.position)
    origin = None
    for row in moons:
        if str(row.get("id") or "") == expo:
            origin = row
            break
    if origin is None:
        return ""
    picked = pick_partner_moon(origin, moons)
    return str((picked or {}).get("id") or "")


def adopt_flying_lead(cand: dict[str, Any], account: Any, *, switched: bool = False, prev_value: float = 0.0) -> dict[str, Any]:
    from backend.bot.game.fleet.continuous_fs import (
        blank_cycle_state,
        expo_moon_id,
        _save_state,
    )

    expo = expo_moon_id(settings, account)
    origin_id = str(cand.get("origin_id") or "")
    dest_id = str(cand.get("dest_id") or cand.get("place_id") or "")
    partner = dest_id if dest_id != expo else origin_id
    if dest_id == expo:
        partner = origin_id if origin_id and origin_id != expo else _partner_for(account, dest_id, expo)
    elif origin_id == expo:
        partner = dest_id
    state = blank_cycle_state()
    state["phase"] = "flying"
    state["standing_id"] = origin_id or dest_id
    state["partner_id"] = partner
    state["dest_id"] = dest_id
    state["sent_dest_id"] = dest_id
    state["eta"] = float(cand.get("eta") or 0)
    state["fleet_id"] = str(cand.get("fleet_id") or "")
    state["cargo_fleet_id"] = state["fleet_id"]
    state["origin_coords"] = str(cand.get("origin_coords") or "")
    state["dest_coords"] = str(cand.get("dest_coords") or "")
    state["sent_ships"] = copy_ships(cand.get("ships"))
    state["cargo_metal"] = max(0, int(cand.get("cargo_metal") or 0))
    state["cargo_crystal"] = max(0, int(cand.get("cargo_crystal") or 0))
    state["cargo_deuterium"] = max(0, int(cand.get("cargo_deuterium") or 0))
    state["cargo_source"] = "eventlista"
    state["lead_ferry"] = False
    state["window_open"] = False
    state["ships_confirmed"] = False
    _save_state(state)
    _note_choice(cand, switched=switched, prev_value=prev_value)
    logger.info(
        "Wiodący FS: przyjęty lot %s → %s id=%s wartość %s",
        origin_id,
        dest_id,
        state["fleet_id"],
        int(float(cand.get("value") or 0)),
    )
    return state


def adopt_standing_moon(cand: dict[str, Any], account: Any, *, switched: bool = False, prev_value: float = 0.0) -> dict[str, Any]:
    from backend.bot.game.fleet.continuous_fs import (
        blank_cycle_state,
        expo_moon_id,
        next_fs_dest_id,
        _save_state,
    )

    expo = expo_moon_id(settings, account)
    standing = str(cand.get("place_id") or "")
    partner = _partner_for(account, standing, expo)
    state = blank_cycle_state()
    state["phase"] = "landed"
    state["standing_id"] = standing
    state["partner_id"] = partner
    state["dest_id"] = next_fs_dest_id(standing, expo, partner)
    state["sent_dest_id"] = standing
    state["sent_ships"] = copy_ships(cand.get("ships"))
    state["lead_ferry"] = False
    state["window_open"] = False
    state["ships_confirmed"] = False
    state["landed_at"] = time.time()
    _save_state(state)
    _note_choice(cand, switched=switched, prev_value=prev_value)
    logger.info(
        "Wiodący FS: postój %s wartość %s, następny cel %s",
        standing,
        int(float(cand.get("value") or 0)),
        state["dest_id"],
    )
    return state


def _note_choice(cand: dict[str, Any], *, switched: bool, prev_value: float) -> None:
    where = str(cand.get("name") or cand.get("place_id") or "")
    value = float(cand.get("value") or 0)
    reason = "lot Stacjonuj" if str(cand.get("kind") or "") == "flying" else "stojąca flota"
    search = search_state()
    search["phase"] = "picked"
    search["chosen"] = {
        "kind": str(cand.get("kind") or ""),
        "place_id": str(cand.get("place_id") or ""),
        "name": where,
        "fleet_id": str(cand.get("fleet_id") or ""),
        "value": value,
    }
    search["reason"] = f"{reason}, wartość {int(value)}"
    search["text"] = f"wybrany {where} ({search['reason']})"
    _save_search(search)
    if switched:
        logger.notify(
            "nowy wiodący FS: %s, wartość %s (poprzedni %s)",
            where,
            int(value),
            int(prev_value),
            kind="dispatch",
        )


def first_fs_dest_id(standing_id: str, expo_id: str, partner_id: str) -> str:
    """Z księżyca: na ekspo. Ze księżyca ekspo: na partnera."""
    from backend.bot.game.fleet.continuous_fs import next_fs_dest_id

    return next_fs_dest_id(standing_id, expo_id, partner_id)


def nearest_moon_for_planet(account: Any, planet_id: str, ships: dict[str, int], lead_dest_id: str = "") -> dict[str, Any] | None:
    from backend.bot.game.fleet.fs_gather import _coords_of_moon, nearest_own_moon

    planet = account.planet(planet_id) if account is not None and hasattr(account, "planet") else None
    dest_coords = None
    if lead_dest_id and account is not None and hasattr(account, "moon"):
        moon = account.moon(lead_dest_id)
        if moon is not None:
            dest_coords = _coords_of_moon(moon, account)
    return nearest_own_moon(
        account,
        planet,
        ships,
        lead_dest_id=lead_dest_id,
        lead_dest_coords=dest_coords,
    )


def _scan_progress() -> tuple[int, int, bool, str]:
    from backend.bot.game.fleet.fleet_scan import scan_status_payload

    payload = scan_status_payload()
    done = int(payload.get("done") or 0)
    total = int(payload.get("total") or 0)
    busy = bool(payload.get("busy") or payload.get("queued"))
    text = str(payload.get("text") or "")
    return done, total, busy, text


def _places_need_scan(account: Any) -> bool:
    from backend.bot.game.fleet.fs_gather import list_places

    if account is None:
        return True
    for place in list_places(account):
        if float(place.get("ships_at") or 0) <= 0:
            return True
    return False


def _scan_finished_after_request() -> bool:
    from backend.bot.game.fleet.fleet_scan import scan_status_payload

    if _scan_requested_at <= 0:
        return False
    payload = scan_status_payload()
    if payload.get("busy") or payload.get("queued"):
        return False
    at = float(payload.get("at") or 0)
    return at + 0.001 >= _scan_requested_at


def request_lead_scan() -> None:
    global _scan_requested_at
    from backend.bot.game.fleet.fleet_scan import request_fleet_scan

    request_fleet_scan()
    _scan_requested_at = time.time()


def _send_ferry(page, account: Any, planet_id: str, moon_id: str, ships: dict[str, int]) -> bool:
    from backend.bot.game.account.fleet_stock import note_own_depart
    from backend.bot.game.expeditions.ui import refresh_fleet_page, switch_home_planet
    from backend.bot.game.fleet.continuous_fs import (
        FS_MISSION,
        FS_TARGET_MOON,
        blank_cycle_state,
        _save_state,
        copy_sent_ships,
    )
    from backend.bot.game.fleet.fs_gather import _coords_of_moon, _coords_of_planet
    from backend.bot.game.fleet.send import NoDeuteriumError, scan_fleetdispatch, send_fleet
    from backend.bot.browser.human.delays import human_delay

    planet = account.planet(planet_id)
    moon = account.moon(moon_id)
    if planet is None or moon is None:
        return False
    switch_home_planet(page, planet_id)
    human_delay(0.6, 0.2)
    refresh_fleet_page(page)
    scan = scan_fleetdispatch(page)
    from backend.bot.game.account.fleet_stock import fleet_scan_saved, ships_on_body

    if not fleet_scan_saved(scan):
        logger.info("Wiodący FS: nie zapisałem stanu %s — wysyłka wstrzymana", planet_id)
        return False
    fly = flyable_above_reserve(ships_on_body(planet_id), planet_id)
    if not fly:
        fly = dict(ships)
    dest = _coords_of_moon(moon, account)
    before = set()
    for fleet in _live_fleets():
        fid = str((fleet or {}).get("fleet_id") or "").strip()
        if fid:
            before.add(fid)
    send_ships = {int(k): int(v) for k, v in fly.items() if int(v or 0) > 0}
    if not send_ships:
        return False
    try:
        send_fleet(
            page,
            origin_id=planet_id,
            ships=send_ships,
            galaxy=int(dest[0]),
            system=int(dest[1]),
            position=int(dest[2]),
            mission=FS_MISSION,
            target_type=FS_TARGET_MOON,
            speed_percent=100,
        )
    except NoDeuteriumError:
        logger.info("Wiodący FS: brak deuteru na hop z planety %s", planet_id)
        return False
    try:
        note_own_depart(planet_id, send_ships)
    except Exception:
        pass
    fleet_id = ""
    eta = 0.0
    deadline = time.time() + 30.0
    origin_c = "%s:%s:%s" % _coords_of_planet(planet)
    dest_c = "%s:%s:%s" % dest
    while time.time() < deadline:
        try:
            from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now

            refresh_eventlist_now(page)
        except Exception:
            pass
        for fleet in _live_fleets():
            if int(fleet.get("mission_type") or 0) != 4:
                continue
            if bool(fleet.get("return_flight")):
                continue
            if _norm_coords(fleet.get("origin_coords")) != origin_c:
                continue
            if _norm_coords(fleet.get("dest_coords")) != dest_c:
                continue
            fid = str(fleet.get("fleet_id") or "").strip()
            if fid and fid in before:
                continue
            fleet_id = fid
            eta = float(fleet.get("arrival_time") or 0)
            break
        if fleet_id or eta:
            break
        human_delay(3.0, 0.3)
    state = blank_cycle_state()
    state["phase"] = "flying"
    state["standing_id"] = planet_id
    state["dest_id"] = moon_id
    state["sent_dest_id"] = moon_id
    state["partner_id"] = moon_id
    state["eta"] = eta
    state["fleet_id"] = fleet_id
    state["cargo_fleet_id"] = fleet_id
    state["origin_coords"] = origin_c
    state["dest_coords"] = dest_c
    state["sent_ships"] = copy_sent_ships(send_ships)
    state["sent_at"] = time.time()
    state["lead_ferry"] = True
    state["window_open"] = False
    _save_state(state)
    logger.info("Wiodący FS: hop 100%% %s → %s id=%s", planet_id, moon_id, fleet_id or "—")
    return True


def _same_lead(cand: dict[str, Any], state: dict[str, Any]) -> bool:
    fid = str(cand.get("fleet_id") or "")
    have = str(state.get("fleet_id") or state.get("cargo_fleet_id") or "")
    if fid and have and fid == have:
        return True
    if str(state.get("phase") or "") == "landed":
        if str(cand.get("kind") or "") == "standing" and str(cand.get("place_id") or "") == str(state.get("standing_id") or ""):
            return True
    if str(state.get("phase") or "") == "flying":
        if str(cand.get("kind") or "") == "flying" and fid and fid == have:
            return True
    return False


def maybe_switch_lead(account: Any, fleets: list | None = None) -> bool:
    """True gdy zmieniono wiodącego. Lotów w powietrzu nie zawraca."""
    global _last_switch_key
    from backend.bot.game.fleet.continuous_fs import (
        cycle_state,
        fs_cycle_flying_or_standing,
        has_own_fs_cycle,
    )

    state = cycle_state()
    if not has_own_fs_cycle(state):
        return False
    if fs_cycle_flying_or_standing(state):
        return False
    live = fleets if fleets is not None else _live_fleets()
    flying = flying_candidates(account, live)
    standing = standing_candidates(account)
    lead_val = current_lead_value(state)
    best = None
    for row in flying + standing:
        if _same_lead(row, state):
            continue
        if float(row.get("value") or 0) > lead_val + 1.0:
            if best is None or float(row["value"]) > float(best["value"]):
                best = row
    if best is None:
        return False
    key = "%s:%s:%s" % (best.get("kind"), best.get("fleet_id"), best.get("place_id"))
    if key == _last_switch_key:
        return False
    _last_switch_key = key
    if str(best.get("kind") or "") == "flying":
        adopt_flying_lead(best, account, switched=True, prev_value=lead_val)
        return True
    if str(best.get("place_kind") or "") == "moon":
        adopt_standing_moon(best, account, switched=True, prev_value=lead_val)
        return True
    # Planeta: zapamiętaj wybór, hop zrobi tick gdy będzie karta gry.
    search = search_state()
    search["phase"] = "ferry"
    search["chosen"] = {
        "kind": "standing",
        "place_id": str(best.get("place_id") or ""),
        "name": str(best.get("name") or ""),
        "value": float(best.get("value") or 0),
        "place_kind": "planet",
        "ships": dict(best.get("ships") or {}),
        "prev_value": lead_val,
        "switched": True,
    }
    search["reason"] = "stojąca flota na planecie, najpierw hop na księżyc"
    _save_search(search)
    logger.notify(
        "nowy wiodący FS: %s, wartość %s (poprzedni %s)",
        best.get("name") or best.get("place_id"),
        int(float(best.get("value") or 0)),
        int(lead_val),
        kind="dispatch",
    )
    return True


def _try_adopt_from_eventlist(account: Any, fleets: list | None) -> bool:
    flying = flying_candidates(account, fleets)
    standing = standing_candidates(account)
    picked = pick_flying_over_standing(flying, standing)
    search = search_state()
    search["candidates"] = _candidate_rows(flying, standing)
    if picked is None:
        search["phase"] = "eventlist"
        search["text"] = SEARCH_TEXT
        _save_search(search)
        return False
    adopt_flying_lead(picked, account)
    return True


def _try_pick_after_scan(account: Any) -> dict[str, Any] | None:
    standing = standing_candidates(account)
    flying = flying_candidates(account, _live_fleets())
    search = search_state()
    search["candidates"] = _candidate_rows(flying, standing)
    picked_fly = pick_flying_over_standing(flying, standing)
    if picked_fly is not None:
        adopt_flying_lead(picked_fly, account)
        return picked_fly
    best = pick_best_standing(standing)
    if best is None:
        search["phase"] = "empty"
        search["text"] = "brak wiodącego – brak floty po skanie"
        _save_search(search)
        return None
    if str(best.get("place_kind") or "") == "moon":
        adopt_standing_moon(best, account)
        return best
    search["phase"] = "ferry"
    search["chosen"] = {
        "kind": "standing",
        "place_id": str(best.get("place_id") or ""),
        "name": str(best.get("name") or ""),
        "value": float(best.get("value") or 0),
        "place_kind": "planet",
        "ships": dict(best.get("ships") or {}),
    }
    search["reason"] = "najcenniejsza flota stoi na planecie"
    search["text"] = f"wybrany {best.get('name')} — hop na księżyc"
    _save_search(search)
    return best


def tick_fs_lead(context) -> bool:
    """
    True = ten tick zajął się wiodącym (szukanie / hop / zmiana), zwykły cykl czeka.
    False = jest wiodący i nic nie trzeba zmieniać.
    """
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.continuous_fs import (
        continuous_fs_on,
        cycle_state,
        expo_moon_id,
        has_own_fs_cycle,
    )

    if not continuous_fs_on():
        return False
    account = load_account()
    expo = expo_moon_id(settings, account)
    if not expo:
        return False
    state = cycle_state()
    live = _live_fleets()

    if has_own_fs_cycle(state) and not bool(state.get("lead_ferry")):
        maybe_switch_lead(account, live)
        state = cycle_state()
        search = search_state()
        if str(search.get("phase") or "") == "ferry" and str((search.get("chosen") or {}).get("place_kind") or "") == "planet":
            return _tick_ferry(context, account, search)
        return False

    if bool(state.get("lead_ferry")):
        return False

    search = search_state()
    if str(search.get("phase") or "") == "ferry":
        return _tick_ferry(context, account, search)

    search["phase"] = "eventlist"
    search["text"] = SEARCH_TEXT
    done, total, busy, scan_text = _scan_progress()
    search["done"] = done
    search["total"] = total
    _save_search(search)

    if _try_adopt_from_eventlist(account, live):
        return True

    if not _scan_finished_after_request():
        if not busy:
            request_lead_scan()
        done, total, busy, scan_text = _scan_progress()
        search = search_state()
        search["phase"] = "scan"
        search["done"] = done
        search["total"] = total
        extra = f" {done}/{total}" if total else ""
        search["text"] = SEARCH_TEXT + extra
        if scan_text:
            search["text"] += f" · {scan_text}"
        _save_search(search)
        return True

    picked = _try_pick_after_scan(account)
    if picked is None:
        return True
    if str(picked.get("place_kind") or "") == "planet" or str(search_state().get("phase") or "") == "ferry":
        return _tick_ferry(context, account, search_state())
    return True


def _tick_ferry(context, account: Any, search: dict[str, Any]) -> bool:
    chosen = search.get("chosen") if isinstance(search.get("chosen"), dict) else {}
    planet_id = str(chosen.get("place_id") or "")
    ships = copy_ships(chosen.get("ships"))
    if not planet_id:
        return True
    from backend.bot.game.fleet.continuous_fs import expo_moon_id

    expo = expo_moon_id(settings, account)
    near = nearest_moon_for_planet(account, planet_id, ships, lead_dest_id=expo)
    if near is None:
        logger.info("Wiodący FS: brak księżyca na hop z planety %s", planet_id)
        return True
    page = None
    try:
        from backend.bot.browser.chrome import find_game_page, is_game_url

        page = find_game_page(context)
        if page is None:
            return True
        url = str(page.url or "")
        if not is_game_url(url):
            return True
    except Exception:
        return True
    sent = _send_ferry(page, account, planet_id, str(near.get("id") or ""), ships)
    if sent:
        search["phase"] = "ferry_flying"
        search["text"] = f"hop na {near.get('id')}"
        _save_search(search)
    return True


def lead_card_fields() -> dict[str, Any]:
    search = search_state()
    text = str(search.get("text") or "")
    phase = str(search.get("phase") or "")
    missing_text = SEARCH_TEXT
    if phase == "scan" and text:
        missing_text = text
    elif phase in {"ferry", "empty"} and text:
        missing_text = text
    return {
        "lead_search": search,
        "lead_missing_text": missing_text,
        "lead_pick_reason": str(search.get("reason") or ""),
        "lead_candidates": list(search.get("candidates") or []),
    }
