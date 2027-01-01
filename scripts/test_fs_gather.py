"""Zbiórka FS na sucho: rezerwy, księżyc, prędkość, paliwo, sloty."""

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

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import blank_cycle_state
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet import fs_registry as reg
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PARTNER = "moon-partner"
MOON_C = "moon-c"
PLANET_A = "11"
PLANET_B = "22"
PLANET_C = "33"
FLEET_ID = "817916"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _planet(pid: str, name: str, g: int, s: int, p: int, ships: dict, deut: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": deut, "energy": 50},
        "ships": ships,
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _account_raw() -> dict:
    now = time.time()
    state = blank_cycle_state()
    state.update(
        {
            "phase": "flying",
            "standing_id": PARTNER,
            "partner_id": PARTNER,
            "dest_id": EXPO,
            "sent_dest_id": EXPO,
            "eta": now + 4 * 3600,
            "sent_at": now - 120,
            "fleet_id": FLEET_ID,
            "origin_coords": "1:50:8",
            "dest_coords": "1:10:8",
            "sent_ships": {"202": 10, "203": 20, "210": 5},
            "cargo_metal": 1000,
            "cargo_crystal": 500,
            "cargo_deuterium": 250,
        }
    )
    return {
        "player_name": "Tester",
        "player_class": "discoverer",
        "research_plan": [],
        "researches": {"114": 10, "115": 12, "117": 10, "118": 8},
        "planets": {
            PLANET_A: _planet(PLANET_A, "002", 1, 10, 8, {"204": 50, "210": 250, "212": 9, "208": 1}, 5_000_000),
            PLANET_B: _planet(PLANET_B, "005", 1, 50, 8, {"203": 30, "210": 200, "217": 4}, 100),
            PLANET_C: _planet(PLANET_C, "006", 1, 30, 8, {"202": 80, "210": 200}, 50),
        },
        "moons": {
            EXPO: {
                "planet_id": EXPO,
                "name": "002",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 0,
                "crystal": 0,
                "deuterium": 1_000_000,
                "ships": {"203": 40, "210": 500},
                "scanned_at": now,
                "ships_at": now,
            },
            PARTNER: {
                "planet_id": PARTNER,
                "name": "005",
                "coords": "1:50:8",
                "parent_planet_id": PLANET_B,
                "metal": 0,
                "crystal": 0,
                "deuterium": 800_000,
                "ships": {"202": 10, "203": 20, "210": 5},
                "scanned_at": now,
                "ships_at": now,
            },
            MOON_C: {
                "planet_id": MOON_C,
                "name": "006",
                "coords": "1:30:8",
                "parent_planet_id": PLANET_C,
                "metal": 0,
                "crystal": 0,
                "deuterium": 900_000,
                "ships": {"204": 12, "210": 260, "212": 3},
                "scanned_at": now,
                "ships_at": now,
            },
        },
        "fleet_slots": {"fleet_max": 10, "expedition_max": 4, "at": now, "ver": 1},
        "continuous_fs_state": state,
        "universe": {
            "speed_economy": 10,
            "fleet_speed_holding": 3,
            "fleet_speed_peaceful": 6,
            "galaxies": 9,
            "systems": 499,
        },
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-gather-"))
    path = folder / "account.json"
    _write_json(path, _account_raw())
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
        fleet_store._snapshot["time_delta_ms"] = 0
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = EXPO
    settings.continuous_fs_speed_percent = 10
    settings.expedition_enabled = True
    settings.fs_gather_reserves = {}
    cont_fs._ram_state = dict(store.load_account().continuous_fs_state or {})
    reg.reset_registry_memory()
    gather.reset_gather_memory()
    return path


def _seed_scans(account) -> None:
    """Odczyt floty = ships_at na obiekcie. Plan czyta tylko konto."""
    now = time.time()

    def _apply(live) -> bool:
        for planet in (live.planets or {}).values():
            planet.ships_at = now
        for moon in (live.moons or {}).values():
            if float(getattr(moon, "ships_at", 0) or 0) <= 0:
                moon.ships_at = now
        return True

    store.mutate_account(_apply, save=True)


def test_reserves_and_never_take() -> None:
    begin_test_settings()
    stand, keep, fly = gather.split_take(
        {"210": 250, "204": 10, "212": 5, "217": 2, "208": 1},
        {"210": 200},
    )
    assert fly.get("210") == 50, fly
    assert keep.get("210") == 200, keep
    assert fly.get("204") == 10, fly
    assert "212" not in fly and keep.get("212") == 5, (fly, keep)
    assert "217" not in fly and keep.get("217") == 2, (fly, keep)
    assert "208" not in fly and keep.get("208") == 1, (fly, keep)
    assert stand.get("210") == 250


def test_nearest_moon_and_tie() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    planet = acc.planet(PLANET_C)
    ships = {"202": 80}
    # 006 jest przy swoim księżycu 1:30:8 — najbliższy.
    hop = gather.nearest_own_moon(
        acc, planet, ships, lead_dest_id=EXPO, lead_dest_coords=(1, 10, 8)
    )
    assert hop and hop["id"] == MOON_C, hop

    # Planeta w połowie: 1:20:8 — dystans do 002 (1:10:8) i 006 (1:30:8) podobny?
    # 1:20:8 vs 1:10:8 = 1000+5*12=1060; vs 1:30:8 = 1060. Remis → cel wiodącego 002.
    mid = acc.planet(PLANET_C)
    mid.galaxy, mid.system, mid.position = 1, 20, 8
    hop2 = gather.nearest_own_moon(
        acc, mid, ships, lead_dest_id=EXPO, lead_dest_coords=(1, 10, 8)
    )
    assert hop2 and hop2["id"] == EXPO, hop2

    # Remis, ale cel wiodącego nie jest żadnym z dwóch — bierz bliżej celu wiodącego.
    hop3 = gather.nearest_own_moon(
        acc, mid, ships, lead_dest_id=PARTNER, lead_dest_coords=(1, 50, 8)
    )
    assert hop3 and hop3["id"] == MOON_C, hop3


def test_speed_lands_before_lead() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    ships = {"203": 20, "204": 12}
    origin = (1, 30, 8)
    dest = (1, 10, 8)
    now = time.time()
    lead_eta = now + 3 * 3600
    pick = gather.pick_speed_to_land_before(
        origin, dest, ships, now=now, lead_eta=lead_eta
    )
    assert pick is not None, "powinien zdążyć"
    assert 10 <= int(pick["speed_percent"]) <= 100
    assert int(pick["speed_percent"]) % 10 == 0
    assert pick["land_at"] < lead_eta
    assert lead_eta - pick["land_at"] <= gather.LAND_WINDOW_S + 1.5

    too_soon = gather.pick_speed_to_land_before(
        origin, dest, ships, now=now, lead_eta=now + 5
    )
    assert too_soon is None


def test_fuel_two_legs_and_missing_d() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    # Planeta 005 ma prawie zero D — paliwo ma iść z księżyca po dolocie.
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": time.time() + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}
    )
    row = next((r for r in plan["rows"] if r["place_id"] == PLANET_B), None)
    assert row is not None, plan["rows"]
    fuel = row.get("fuel") or {}
    assert int(fuel.get("leg1") or 0) > 0, fuel
    assert int(fuel.get("leg2") or 0) > 0, fuel
    assert int(fuel.get("need") or 0) >= int(fuel.get("leg1") or 0) + int(fuel.get("leg2") or 0)
    assert int(fuel.get("from_planet") or 0) <= 100
    assert int(fuel.get("from_moon") or 0) > 0 or int(fuel.get("missing") or 0) > 0, fuel
    assert len(row.get("legs") or []) == 2, row.get("legs")
    # Planeta 002 ma dużo D — paliwo z planety. Najbliższy księżyc = cel wiodącego → 1 odcinek.
    row_a = next((r for r in plan["rows"] if r["place_id"] == PLANET_A), None)
    assert row_a is not None, plan["rows"]
    fuel_a = row_a.get("fuel") or {}
    assert int(fuel_a.get("from_planet") or 0) > 0, fuel_a
    assert int(fuel_a.get("missing") or 0) == 0, fuel_a
    assert len(row_a.get("legs") or []) == 1, row_a.get("legs")
    assert int(fuel_a.get("leg2") or 0) == 0, fuel_a


def test_expo_moon_skipped_and_slots() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": time.time() + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}
    )
    expo_place = next(p for p in plan["places"] if p["id"] == EXPO)
    assert expo_place["status"] == "wyprawy", expo_place
    assert "nie bierze udziału" in str(expo_place.get("note") or "")
    assert all(r["place_id"] != EXPO for r in plan["rows"])
    slots = plan.get("slots") or {}
    assert "needed" in slots and "free" in slots, slots
    assert int(slots.get("peak") or slots.get("needed") or 0) >= 1, slots
    assert "now" in slots and "later" in slots, slots


def _no_same_place_legs(plan: dict) -> None:
    for row in plan.get("rows") or []:
        for leg in row.get("legs") or []:
            assert str(leg.get("from") or leg.get("from_id")) != str(leg.get("to") or leg.get("to_id")), leg
            assert "arrive_at" in leg and "depart_at" in leg and "speed" in leg and "fuel" in leg, leg


def test_one_leg_when_moon_is_lead_dest() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    now = time.time()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": now + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}, now=now
    )
    _no_same_place_legs(plan)
    row = next(r for r in plan["rows"] if r["place_id"] == PLANET_A)
    legs = row.get("legs") or []
    assert len(legs) == 1, legs
    assert str(legs[0].get("to")) == EXPO, legs[0]
    assert int(legs[0].get("speed") or 0) == 100, legs[0]
    assert abs(float(legs[0].get("depart_at") or 0) - now) < 1.0, legs[0]
    fuel = row.get("fuel") or {}
    assert int(fuel.get("leg1") or 0) > 0, fuel
    assert int(fuel.get("leg2") or 0) == 0, fuel
    assert int(fuel.get("need") or 0) >= int(fuel.get("leg1") or 0), fuel


def test_two_legs_times_and_stop() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    now = time.time()
    lead_eta = now + 5 * 3600
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": lead_eta,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}, now=now
    )
    row = next(r for r in plan["rows"] if r["place_id"] == PLANET_B)
    legs = row.get("legs") or []
    assert len(legs) == 2, legs
    assert int(legs[0].get("speed") or 0) == 100, legs[0]
    assert abs(float(legs[0].get("depart_at") or 0) - now) < 1.0, legs[0]
    assert float(legs[0].get("arrive_at") or 0) > float(legs[0].get("depart_at") or 0)
    assert float(legs[1].get("depart_at") or 0) >= float(legs[0].get("arrive_at") or 0)
    assert float(row.get("stop_s") or 0) > 0, row
    assert float(legs[1].get("arrive_at") or 0) < lead_eta
    assert lead_eta - float(legs[1].get("arrive_at") or 0) <= gather.LAND_WINDOW_S + 1.5
    assert 10 <= int(legs[1].get("speed") or 0) <= 100
    fuel = row.get("fuel") or {}
    assert int(fuel.get("leg1") or 0) == int(legs[0].get("fuel") or 0)
    assert int(fuel.get("leg2") or 0) == int(legs[1].get("fuel") or 0)


def test_switch_next_target_in_plan() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    now = time.time()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": now + 40,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}, now=now
    )
    _no_same_place_legs(plan)
    row = next(r for r in plan["rows"] if r["place_id"] == PLANET_C)
    assert row.get("next_target") is True, row
    assert any("następny cel" in str(w) for w in (row.get("warnings") or [])), row
    legs = row.get("legs") or []
    assert legs, row
    assert str(legs[-1].get("to")) == PARTNER, legs


def test_slot_peak() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    now = time.time()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": now + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER}, now=now
    )
    slots = plan.get("slots") or {}
    peak = int(slots.get("peak") or 0)
    assert peak >= int(slots.get("now") or 0), slots
    assert peak >= 1, slots
    # Szczyt nie może być większy niż suma wszystkich odcinków.
    legs_n = sum(len(r.get("legs") or []) for r in plan.get("rows") or [])
    assert peak <= legs_n, (peak, legs_n)
    # Ręczne sprawdzenie osi: dwa loty nachodzące = szczyt 2.
    fake = [
        {"legs": [{"depart_at": now, "arrive_at": now + 100}]},
        {"legs": [{"depart_at": now + 10, "arrive_at": now + 80}]},
        {"legs": [{"depart_at": now + 200, "arrive_at": now + 250}]},
    ]
    got = gather.slot_peak(fake, now=now)
    assert int(got.get("peak") or 0) == 2, got
    assert int(got.get("now") or 0) == 1, got
    assert int(got.get("later") or 0) == 2, got


def test_scan_writes_planet_object() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.account.fleet_stock import save_body_fleet

    now = time.time()
    ok = save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [{"id": 203, "number": 12}, {"id": 210, "number": 40}],
            "deuteriumOnPlanet": 12345,
            "scanned_at": now,
        },
        source="test",
        at=now,
    )
    assert ok
    planet = store.load_account().planet(PLANET_A)
    assert planet is not None
    assert int(planet.ships.get("203") or 0) == 12, planet.ships
    assert int(planet.ships.get("210") or 0) == 40, planet.ships
    assert int(planet.deuterium or 0) == 12345
    assert abs(float(planet.ships_at or 0) - now) < 0.01
    send_src = (ROOT / "backend/bot/game/fleet/send.py").read_text(encoding="utf-8")
    assert "save_body_fleet" in send_src
    assert "def scan_fleetdispatch" in send_src


def test_no_read_means_empty() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    # Statki z Origin bez ships_at — plan ma uznać miejsce za puste.
    planet = acc.planet(PLANET_A)
    assert planet is not None
    planet.ships_at = 0
    place = next(p for p in gather.list_places(acc) if p["id"] == PLANET_A)
    place["ships_at"] = 0
    stock = gather.place_stock(place)
    assert stock["from_scan"] is False
    assert stock["ships"] == {}
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": time.time() + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER})
    row = next(p for p in plan["places"] if p["id"] == PLANET_A)
    assert row["status"] == "nic do zabrania", row
    assert "brak odczytu" in str(row.get("note") or "")
    assert all(r["place_id"] != PLANET_A for r in plan["rows"])


def test_plan_reads_account_objects() -> None:
    begin_test_settings()
    path = _use_temp()
    _seed_scans(store.load_account())
    acc = store.load_account()
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": time.time() + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }
    plan = gather.build_gather_plan(acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER})
    assert any(r["place_id"] == PLANET_A for r in plan["rows"]), plan["rows"]
    assert not (path.parent / "fleet_positions.json").exists()
    gather_src = (ROOT / "backend/bot/game/fleet/fs_gather.py").read_text(encoding="utf-8")
    assert "fleet_positions" not in gather_src


def test_subtract_and_add_ships() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.account.fleet_stock import add_ships_on_land, subtract_ships_on_depart

    _seed_scans(store.load_account())
    before = int(store.load_account().planet(PLANET_A).ships.get("204") or 0)
    assert before == 50
    assert subtract_ships_on_depart(PLANET_A, {"204": 20})
    mid = int(store.load_account().planet(PLANET_A).ships.get("204") or 0)
    assert mid == 30, mid
    assert add_ships_on_land(MOON_C, {"204": 20})
    landed = int(store.load_account().moon(MOON_C).ships.get("204") or 0)
    assert landed == 32, landed
    gather_src = (ROOT / "backend/bot/game/fleet/fs_gather.py").read_text(encoding="utf-8")
    assert "subtract_ships_on_depart" not in gather_src
    assert "add_ships_on_land" not in gather_src


def test_next_target_when_too_late() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    ships = {"203": 40}
    origin = (1, 50, 8)
    dest = (1, 10, 8)
    now = time.time()
    pick = gather.pick_speed_to_land_before(
        origin, dest, ships, now=now, lead_eta=now + 30
    )
    assert pick is None


def main() -> None:
    test_reserves_and_never_take()
    test_nearest_moon_and_tie()
    test_speed_lands_before_lead()
    test_fuel_two_legs_and_missing_d()
    test_expo_moon_skipped_and_slots()
    test_next_target_when_too_late()
    test_one_leg_when_moon_is_lead_dest()
    test_two_legs_times_and_stop()
    test_switch_next_target_in_plan()
    test_slot_peak()
    test_scan_writes_planet_object()
    test_no_read_means_empty()
    test_plan_reads_account_objects()
    test_subtract_and_add_ships()
    print("OK: zbiórka FS — rezerwy, księżyc, prędkość, paliwo, sloty")


if __name__ == "__main__":
    main()
