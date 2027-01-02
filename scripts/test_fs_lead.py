"""Etap 4: wybór i zmiana wiodącego FS."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.alarm_fs import movable_ships
from backend.bot.game.fleet.continuous_fs import (
    blank_cycle_state,
    fs_ships_to_send,
    reset_continuous_fs_state,
)
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet import fs_lead as lead
from backend.bot.game.fleet import fs_registry as reg
from backend.bot.game.fleet.fleet_scan import reset_fleet_scan_memory
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PARTNER = "moon-partner"
OTHER = "moon-other"
PLANET_A = "11"
PLANET_B = "22"
PLANET_C = "33"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _planet(pid: str, name: str, g: int, s: int, p: int, ships: dict) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 2_000_000, "energy": 50},
        "ships": ships,
        "ships_at": now,
        "temperature_max": 20,
        "resources_at": now,
        "build_goals": [],
        "deuterium": 2_000_000,
    }


def _moon(mid: str, name: str, coords: str, parent: str, ships: dict) -> dict:
    now = time.time()
    return {
        "planet_id": mid,
        "name": name,
        "coords": coords,
        "parent_planet_id": parent,
        "metal": 0,
        "crystal": 0,
        "deuterium": 1_000_000,
        "ships": ships,
        "scanned_at": now,
        "ships_at": now,
    }


def _account_raw() -> dict:
    return {
        "player_name": "Tester",
        "player_class": "discoverer",
        "research_plan": [],
        "researches": {"114": 10, "117": 10, "118": 8},
        "planets": {
            PLANET_A: _planet(PLANET_A, "002", 1, 10, 8, {"204": 5, "210": 200, "208": 1}),
            PLANET_B: _planet(PLANET_B, "005", 1, 12, 4, {"210": 200}),
            PLANET_C: _planet(PLANET_C, "006", 1, 40, 8, {"203": 8, "210": 200}),
        },
        "moons": {
            EXPO: _moon(EXPO, "002", "1:10:8", PLANET_A, {"203": 4, "210": 200}),
            PARTNER: _moon(PARTNER, "005", "1:12:4", PLANET_B, {"203": 6, "210": 200}),
            OTHER: _moon(OTHER, "006", "1:40:8", PLANET_C, {"202": 3, "210": 200}),
        },
        "fleet_slots": {"fleet_max": 12, "expedition_max": 4, "at": time.time(), "ver": 1},
        "continuous_fs_state": blank_cycle_state(),
        "universe": {
            "speed_economy": 10,
            "fleet_speed_holding": 3,
            "fleet_speed_peaceful": 6,
            "galaxies": 9,
            "systems": 499,
        },
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-lead-"))
    path = folder / "account.json"
    _write_json(path, _account_raw())
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
        fleet_store._snapshot["time_delta_ms"] = 0
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = EXPO
    settings.continuous_fs_speed_percent = 10
    settings.fs_gather_reserves = {}
    settings.fs_gather_auto = True
    reg.reset_registry_memory()
    gather.reset_gather_memory()
    lead.reset_lead_memory()
    reset_fleet_scan_memory()
    reset_continuous_fs_state()
    return path


def _set_fleets(rows: list[dict]) -> None:
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = [dict(row) for row in rows]
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"


def _flight_row(*, fleet_id: str, origin: str, dest: str, ships: dict, cargo: dict | None = None) -> dict:
    return {
        "is_own": True,
        "mission_type": 4,
        "return_flight": False,
        "origin_moon": True,
        "dest_moon": True,
        "origin_coords": origin,
        "dest_coords": dest,
        "arrival_time": time.time() + 1800,
        "fleet_id": fleet_id,
        "ships": ships,
        "cargo": cargo or {"metal": 0, "crystal": 0, "deuterium": 0},
        "ships_total": sum(int(v) for v in ships.values()),
    }


def test_start_adopts_valuable_flight() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    row = _flight_row(
        fleet_id="fly-1",
        origin="1:12:4",
        dest="1:10:8",
        ships={"203": 400, "202": 200},
        cargo={"metal": 5_000_000, "crystal": 1_000_000, "deuterium": 500_000},
    )
    _set_fleets([row])
    flying = lead.flying_candidates(acc, [row])
    standing = lead.standing_candidates(acc)
    picked = lead.pick_flying_over_standing(flying, standing)
    assert picked is not None, (flying, standing)
    assert picked.get("fleet_id") == "fly-1", picked
    lead.adopt_flying_lead(picked, acc)
    state = cont_fs.cycle_state()
    assert state["phase"] == "flying", state
    assert state["fleet_id"] == "fly-1", state
    assert state["dest_id"] == EXPO, state
    assert int(state.get("cargo_metal") or 0) == 5_000_000, state
    data = reg.sync_lead_from_cycle(state)
    assert data.get("lead_missing") is False, data
    assert data.get("lead_id") == "fly-1", data


def test_start_scan_picks_richest_moon_and_first_dest() -> None:
    begin_test_settings()
    _use_temp()

    def _rich(account):
        moon = account.moon(OTHER)
        moon.ships = {"203": 800, "202": 100, "210": 200, "208": 2, "212": 9}
        moon.ships_at = time.time()
        return True

    store.mutate_account(_rich, save=True)
    store.reset_account_memory()
    acc = store.load_account()
    standing = lead.standing_candidates(acc)
    best = lead.pick_best_standing(standing)
    assert best is not None, standing
    assert best.get("place_id") == OTHER, standing
    assert "208" not in (best.get("ships") or {}), best
    lead.adopt_standing_moon(best, acc)
    state = cont_fs.cycle_state()
    assert state["phase"] == "landed", state
    assert state["standing_id"] == OTHER, state
    dest = lead.first_fs_dest_id(OTHER, EXPO, str(state.get("partner_id") or OTHER))
    assert dest == EXPO, dest

    lead.adopt_standing_moon(
        {"place_id": EXPO, "ships": {"203": 10}, "value": 1, "name": "002 (k)", "kind": "standing"},
        acc,
    )
    expo_state = cont_fs.cycle_state()
    partner = str(expo_state.get("partner_id") or "")
    dest_expo = lead.first_fs_dest_id(EXPO, EXPO, partner)
    assert dest_expo == partner, (dest_expo, partner)
    assert dest_expo != EXPO


def test_planet_lead_hops_to_nearest_moon() -> None:
    begin_test_settings()
    _use_temp()

    def _rich_planet(account):
        planet = account.planet(PLANET_C)
        planet.ships = {"203": 900, "210": 200}
        planet.ships_at = time.time()
        return True

    store.mutate_account(_rich_planet, save=True)
    store.reset_account_memory()
    acc = store.load_account()
    standing = lead.standing_candidates(acc)
    best = lead.pick_best_standing(standing)
    assert best is not None and best.get("place_id") == PLANET_C, standing
    assert best.get("place_kind") == "planet", best
    near = lead.nearest_moon_for_planet(acc, PLANET_C, best.get("ships") or {}, lead_dest_id=EXPO)
    assert near is not None, near
    assert str(near.get("id") or "") == OTHER, near


def test_switch_lead_recomputes_gather() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    small = {
        "place_id": PARTNER,
        "ships": {"203": 6, "210": 200},
        "value": 90_000,
        "name": "005 (k)",
        "kind": "standing",
        "place_kind": "moon",
    }
    lead.adopt_standing_moon(small, acc)
    old_state = cont_fs.cycle_state()
    old_lead = reg.lead_from_cycle(old_state, acc)
    gather.build_gather_plan(acc, old_lead, old_state)

    def _bigger(account):
        moon = account.moon(OTHER)
        moon.ships = {"203": 500, "214": 1, "210": 200}
        moon.ships_at = time.time()
        return True

    store.mutate_account(_bigger, save=True)
    store.reset_account_memory()
    acc = store.load_account()
    switched = lead.maybe_switch_lead(acc, [])
    # Ciągły FS stoi — wiodący zostaje, nawet gdy inna flota jest cenniejsza.
    assert switched is False
    state = cont_fs.cycle_state()
    assert state["standing_id"] == PARTNER, state
    new_lead = reg.lead_from_cycle(state, acc)
    plan = gather.build_gather_plan(acc, new_lead, state)
    targets_ok = False
    for row in plan.get("rows") or []:
        for leg in row.get("legs") or []:
            to_id = str(leg.get("to_id") or leg.get("to") or "")
            if to_id in {OTHER, EXPO, str(state.get("dest_id") or "")}:
                targets_ok = True
    assert plan.get("rows") is not None
    assert targets_ok or not (plan.get("rows") or []), plan

    from backend.bot.game.fleet.fs_registry import gather_flights_flying, upsert_gather_flight

    upsert_gather_flight(
        {
            "fleet_id": "g-keep",
            "role": "zbiórka",
            "status": "flying",
            "origin_id": PARTNER,
            "dest_id": EXPO,
            "eta": time.time() + 900,
            "ships": {"203": 4},
            "place_id": PARTNER,
        }
    )
    flying = gather_flights_flying()
    assert flying and flying[0].get("dest_id") == EXPO, flying


def test_colonizers_stay_out_of_fs() -> None:
    stock = {203: 10, 208: 2, 212: 4, 217: 3, 202: 5}
    moved = movable_ships(stock)
    assert 208 not in moved, moved
    assert 212 not in moved, moved
    assert 217 not in moved, moved
    send = fs_ships_to_send(stock, origin_id=PARTNER, expo_id=EXPO, keep_ships={})
    assert 208 not in send, send
    assert send.get(203) == 10, send


def test_card_search_text() -> None:
    begin_test_settings()
    _use_temp()
    reset_continuous_fs_state()
    lead.reset_lead_memory()
    reg.reset_registry_memory()
    card = reg.fs_card_payload()
    assert card.get("lead_missing") is True, card
    assert "szukam" in str(card.get("lead_missing_text") or ""), card


def main() -> None:
    test_start_adopts_valuable_flight()
    test_start_scan_picks_richest_moon_and_first_dest()
    test_planet_lead_hops_to_nearest_moon()
    test_switch_lead_recomputes_gather()
    test_colonizers_stay_out_of_fs()
    test_card_search_text()
    print("OK: wybór i zmiana wiodącego FS")


if __name__ == "__main__":
    main()
