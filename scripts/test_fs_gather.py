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

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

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
                "ships": {"210": 5},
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
                "ships": {"210": 3, "212": 3},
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
    fleet_store._landed_own = []
    from backend.bot.game.account.fleet_stock import reset_land_keys

    reset_land_keys()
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
    assert pick["land_at"] <= lead_eta + 0.5
    assert gather.land_in_lead_window(float(pick["land_at"]), lead_eta), pick
    # Najwolniejsza, która jeszcze zdąży w oknie (ew. po postoju).
    slower = int(pick["speed_percent"]) - 10
    if slower >= 10:
        slow_info = gather._flight_info(origin, dest, ships, slower)
        slow_dur = int(slow_info.get("seconds") or 0)
        # Wolniejsza albo nie zdąży, albo lądowałaby po wiodącym nawet przy starcie teraz.
        assert now + slow_dur > lead_eta or slow_dur <= 0
    if float(pick["depart_at"]) > now + 1.0:
        assert int(pick["speed_percent"]) == 10, pick
        assert pick.get("wait") is True, pick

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
    assert int(fuel.get("from_planet") or 0) <= 100
    legs_b = row.get("legs") or []
    assert legs_b, row
    assert str(legs_b[0].get("to_id") or legs_b[0].get("to") or "") == PARTNER, legs_b
    # 005 (k) ma tylko 5 sond — to rezerwa, nic do zabrania. Drugi odcinek zostaje na wierszu planety.
    moon_row = next((r for r in plan["rows"] if r.get("kind") == "merge"), None)
    if moon_row is None:
        moon_row = next(
            (r for r in plan["rows"] if str(r.get("place_id") or "") == PARTNER and (r.get("legs") or [])),
            None,
        )
    hop_row = moon_row if moon_row is not None else row
    moon_fuel = hop_row.get("fuel") or {}
    moon_legs = hop_row.get("legs") or []
    assert moon_legs, hop_row
    if moon_row is None:
        assert len(legs_b) >= 2, legs_b
        assert int(fuel.get("from_moon") or 0) > 0 or int((legs_b[-1].get("fuel") or 0)) > 0, fuel
    else:
        assert int(moon_fuel.get("from_moon") or 0) > 0 or int(moon_fuel.get("need") or 0) > 0, moon_fuel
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
    assert legs, legs
    assert int(legs[0].get("speed") or 0) == 100, legs[0]
    assert abs(float(legs[0].get("depart_at") or 0) - now) < 1.0, legs[0]
    assert float(legs[0].get("arrive_at") or 0) > float(legs[0].get("depart_at") or 0)
    moon_row = next((r for r in plan["rows"] if r.get("kind") == "merge"), None)
    if moon_row is None:
        moon_row = next(
            (r for r in plan["rows"] if str(r.get("place_id") or "") == PARTNER and (r.get("legs") or [])),
            None,
        )
    hop_row = moon_row if moon_row is not None else row
    moon_legs = hop_row.get("legs") or []
    assert moon_legs, hop_row
    hop = moon_legs[-1]
    arrive_on_moon = float(legs[0].get("arrive_at") or 0)
    if moon_row is None:
        assert len(legs) >= 2, legs
        arrive_on_moon = float(legs[0].get("arrive_at") or 0)
    assert float(hop.get("depart_at") or 0) + 0.5 >= arrive_on_moon
    assert float(hop.get("arrive_at") or 0) <= lead_eta + 0.5
    before = lead_eta - float(hop.get("arrive_at") or 0)
    assert before <= gather.LAND_WINDOW_S + 1.5, (before, hop)
    assert gather.land_in_lead_window(float(hop.get("arrive_at") or 0), lead_eta), hop
    slower = int(hop.get("speed") or 0) - 10
    if slower >= 10:
        moon_from = (1, 50, 8)
        dest = (1, 10, 8)
        slow_info = gather._flight_info(moon_from, dest, hop_row.get("ships_fly") or {}, slower)
        land_slow_now = arrive_on_moon + int(slow_info.get("seconds") or 0)
        assert land_slow_now > lead_eta
    assert 10 <= int(hop.get("speed") or 0) <= 100
    fuel = row.get("fuel") or {}
    assert int(fuel.get("leg1") or 0) == int(legs[0].get("fuel") or 0)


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
            "metalOnPlanet": 111,
            "crystalOnPlanet": 222,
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
    assert int(planet.metal or 0) == 111
    assert int(planet.crystal or 0) == 222
    assert abs(float(planet.ships_at or 0) - now) < 0.01
    assert abs(float(planet.resources_at or 0) - now) < 0.01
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
    assert landed == 20, landed
    gather_src = (ROOT / "backend/bot/game/fleet/fs_gather.py").read_text(encoding="utf-8")
    assert "subtract_ships_on_depart" not in gather_src
    assert "add_ships_on_land" not in gather_src
    expo_src = (ROOT / "backend/bot/game/expeditions/tick.py").read_text(encoding="utf-8")
    dispatch_src = (ROOT / "backend/bot/game/fleet/tick.py").read_text(encoding="utf-8")
    fs_src = (ROOT / "backend/bot/game/fleet/continuous_fs.py").read_text(encoding="utf-8")
    assert "note_own_depart" in expo_src
    assert "note_own_depart" in dispatch_src
    assert "note_own_depart" in fs_src
    assert "add_ships_on_land" in fs_src


def test_fs_depart_empties_moon() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.account.fleet_stock import note_own_depart

    _seed_scans(store.load_account())

    def _put(live) -> bool:
        moon = live.moon(PARTNER)
        moon.ships = {"202": 10, "203": 20, "210": 5}
        moon.ships_at = time.time()
        moon.deuterium = 800_000
        return True

    store.mutate_account(_put, save=True)
    sent = {"202": 10, "203": 20, "210": 5}
    assert note_own_depart(
        PARTNER,
        sent,
        cargo={"metal": 100, "crystal": 50, "deuterium": 20},
        fuel=30,
    )
    moon = store.load_account().moon(PARTNER)
    assert moon is not None
    assert not moon.ships, moon.ships
    assert int(moon.deuterium or 0) == 800_000 - 20 - 30


def test_land_and_return_add_ships() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.account.fleet_stock import apply_landed_ships, subtract_ships_on_depart

    _seed_scans(store.load_account())
    now = time.time()

    def _old_scan(live) -> bool:
        moon = live.moon(MOON_C)
        moon.ships_at = now - 60
        planet = live.planet(PLANET_A)
        planet.ships_at = now - 60
        return True

    store.mutate_account(_old_scan, save=True)
    # Stacjonuj ląduje na 006 (k).
    fleet_store._landed_own = [
        {
            "event_id": "fs-land-1",
            "mission_type": 4,
            "return_flight": False,
            "relation": "own",
            "is_own": True,
            "origin_coords": "1:50:8",
            "origin_moon": True,
            "dest_coords": "1:30:8",
            "dest_moon": True,
            "arrival_time": now - 5,
            "ships": {"203": 7},
        }
    ]
    before = int(store.load_account().moon(MOON_C).ships.get("203") or 0)
    assert apply_landed_ships(now=now) == 1
    after = int(store.load_account().moon(MOON_C).ships.get("203") or 0)
    assert after == before + 7, (before, after)
    # Drugi raz ten sam lot — bez dubla.
    assert apply_landed_ships(now=now) == 0

    # Powrót transportu na planetę 002.
    subtract_ships_on_depart(PLANET_A, {"204": 5})
    mid = int(store.load_account().planet(PLANET_A).ships.get("204") or 0)

    def _old_planet(live) -> bool:
        live.planet(PLANET_A).ships_at = now - 60
        return True

    store.mutate_account(_old_planet, save=True)
    fleet_store._landed_own.append(
        {
            "event_id": "tr-back-1",
            "mission_type": 3,
            "return_flight": True,
            "relation": "own",
            "is_own": True,
            "origin_coords": "1:10:8",
            "origin_moon": False,
            "dest_coords": "1:50:8",
            "dest_moon": False,
            "arrival_time": now - 2,
            "ships": {"204": 5},
        }
    )
    apply_landed_ships(now=now)
    back = int(store.load_account().planet(PLANET_A).ships.get("204") or 0)
    assert back == mid + 5, (mid, back)


def test_merge_same_moon() -> None:
    begin_test_settings()
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)

    def _put(live) -> bool:
        moon = live.moon(PARTNER)
        moon.ships = {"203": 8, "210": 5}
        moon.ships_at = time.time()
        planet = live.planet(PLANET_C)
        planet.galaxy, planet.system, planet.position = 1, 51, 8
        planet.ships_at = time.time()
        return True

    store.mutate_account(_put, save=True)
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
    merged = [r for r in plan.get("rows") or [] if r.get("kind") == "merge"]
    assert len(merged) == 1, plan.get("rows")
    hop = merged[0]
    assert hop.get("sources_text"), hop
    legs = hop.get("legs") or []
    assert len(legs) == 1, legs
    assert str(legs[0].get("from")) == PARTNER, legs[0]
    assert str(legs[0].get("to")) == EXPO, legs[0]
    # Jeden slot na wspólny odcinek.
    slots = plan.get("slots") or {}
    peak = int(slots.get("peak") or 0)
    flights = 0
    for row in plan.get("rows") or []:
        flights += len(row.get("legs") or [])
    assert peak <= flights, (peak, flights)
    row_b = next(r for r in plan["rows"] if r["place_id"] == PLANET_B)
    assert all(str(leg.get("from")) != PARTNER or str(leg.get("to")) != EXPO for leg in (row_b.get("legs") or []))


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


def _lead_flying(now: float | None = None) -> dict:
    moment = time.time() if now is None else float(now)
    return {
        "status": "flying",
        "dest_id": EXPO,
        "eta": moment + 5 * 3600,
        "ships": {"202": 10, "203": 20, "210": 5},
    }


def test_leg1_ready_now_leg2_at_depart() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet import fs_gather_send as send

    send.reset_gather_send_memory()
    acc = store.load_account()
    _seed_scans(acc)
    acc = store.load_account()
    now = time.time()
    lead = _lead_flying(now)
    state = {"partner_id": PARTNER, "standing_id": PARTNER}
    plan = gather.build_gather_plan(acc, lead, state, now=now)
    jobs = send.choose_ready_jobs(acc, plan, lead, state, now=now)
    planet_jobs = [j for j in jobs if not j.get("from_moon")]
    assert planet_jobs, jobs
    assert all(int(j.get("leg_index") or 0) == 0 for j in planet_jobs), planet_jobs
    def _put_moon(live) -> bool:
        moon = live.moon(MOON_C)
        moon.ships = {"203": 18, "210": 3}
        moon.ships_at = time.time()
        moon.deuterium = 900_000
        return True

    store.mutate_account(_put_moon, save=True)
    acc = store.load_account()
    plan2 = gather.build_gather_plan(acc, lead, state, now=now)
    moon_row = next((r for r in plan2["rows"] if r["place_id"] == MOON_C), None)
    merge_row = next(
        (
            r
            for r in plan2["rows"]
            if r.get("kind") == "merge" and str((r.get("legs") or [{}])[0].get("from_id") or "") == MOON_C
        ),
        None,
    )
    hop_row = merge_row or moon_row
    assert hop_row is not None, plan2["rows"]
    depart = float((hop_row.get("legs") or [{}])[0].get("depart_at") or hop_row.get("depart_at") or 0)
    jobs_early = send.choose_ready_jobs(acc, plan2, lead, state, now=depart - 30)
    moon_early = [j for j in jobs_early if j.get("from_id") == MOON_C]
    if depart > now + 5:
        assert not moon_early, moon_early
    jobs_ok = send.choose_ready_jobs(acc, plan2, lead, state, now=depart + 1.0)
    moon_ok = [j for j in jobs_ok if j.get("from_id") == MOON_C]
    assert moon_ok, (jobs_ok, plan2.get("rows"), plan2.get("merged"), depart)


def test_live_scan_skip_when_empty() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.account.fleet_stock import save_body_fleet
    from backend.bot.game.fleet.fs_gather_send import ships_from_live_scan

    now = time.time()
    save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [],
            "metalOnPlanet": 1000,
            "crystalOnPlanet": 800,
            "deuteriumOnPlanet": 5_000_000,
            "scanned_at": now,
        },
        source="test",
        at=now,
    )
    empty = ships_from_live_scan({"shipsOnPlanet": []}, PLANET_A)
    assert empty == {}, empty
    save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [{"id": 210, "number": 200}, {"id": 212, "number": 4}],
            "metalOnPlanet": 1000,
            "crystalOnPlanet": 800,
            "deuteriumOnPlanet": 5_000_000,
            "scanned_at": now + 1,
        },
        source="test",
        at=now + 1,
    )
    only_reserve = ships_from_live_scan(
        {"shipsOnPlanet": [{"id": 210, "number": 200}, {"id": 212, "number": 4}]},
        PLANET_A,
    )
    assert only_reserve == {}, only_reserve
    save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [{"id": 204, "number": 50}, {"id": 210, "number": 250}, {"id": 208, "number": 1}],
            "metalOnPlanet": 1000,
            "crystalOnPlanet": 800,
            "deuteriumOnPlanet": 5_000_000,
            "scanned_at": now + 2,
        },
        source="test",
        at=now + 2,
    )
    fly = ships_from_live_scan(
        {"shipsOnPlanet": [{"id": 204, "number": 50}, {"id": 210, "number": 250}, {"id": 208, "number": 1}]},
        PLANET_A,
    )
    assert fly.get("204") == 50, fly
    assert fly.get("210") == 50, fly
    assert "208" not in fly, fly


def test_fuel_priority_and_wait() -> None:
    begin_test_settings()
    from backend.bot.game.fleet.fs_gather_send import (
        cargo_deuterium_for_leg2,
        moon_leg_fuel_gap,
        planet_leg1_fuel_ok,
    )

    assert planet_leg1_fuel_ok(1000, 100) is True
    assert planet_leg1_fuel_ok(50, 100) is False
    assert cargo_deuterium_for_leg2(1000, 100, 400) == 400
    assert cargo_deuterium_for_leg2(250, 100, 400) == 150
    assert cargo_deuterium_for_leg2(80, 100, 400) == 0
    assert moon_leg_fuel_gap(10, 50) == 40
    assert moon_leg_fuel_gap(80, 50) == 0


def test_wait_when_moon_is_next_lead_target() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet import fs_gather_send as send
    from backend.bot.game.fleet.fs_gather_send import wait_fs_reason

    targets = {
        "flying": True,
        "dest_id": EXPO,
        "dest_eta": time.time() + 600,
        "dest_name": "002 (k)",
        "next_id": PARTNER,
        "next_eta": time.time() + 4000,
        "next_name": "005 (k)",
    }
    text = wait_fs_reason(PARTNER, targets, can_make_hop=True, moon_name="005 (k)")
    assert text == "", text
    text_wait = wait_fs_reason(PARTNER, targets, can_make_hop=False, moon_name="005 (k)")
    assert "czeka na FS na 005 (k)" in text_wait, text_wait
    assert "następny cel" in text_wait, text_wait
    text2 = wait_fs_reason(EXPO, targets, can_make_hop=False, moon_name="002 (k)")
    assert "002 (k)" in text2, text2
    assert "lądowaniu FS" in text2, text2
    assert wait_fs_reason(MOON_C, targets, can_make_hop=True, moon_name="006 (k)") == ""
    # Księżyc z flotą bez odcinka (już na następnym celu) też dostaje komunikat.
    acc = store.load_account()

    def _put_partner(live) -> bool:
        moon = live.moon(PARTNER)
        moon.ships = {"203": 12}
        moon.ships_at = time.time()
        return True

    store.mutate_account(_put_partner, save=True)
    acc = store.load_account()
    now = time.time()
    lead = _lead_flying(now)
    state = {"partner_id": PARTNER, "standing_id": EXPO}
    plan = gather.build_gather_plan(acc, lead, state, now=now)
    send.choose_ready_jobs(acc, plan, lead, state, now=now)
    waits = plan.get("waits") or []
    dest_id = str((gather._lead_targets(acc, lead, state) or {}).get("dest_id") or "")
    assert dest_id == EXPO, dest_id
    rows = plan.get("rows") or []
    partner_rows = [row for row in rows if str(row.get("place_id") or "") == PARTNER]
    if partner_rows and (partner_rows[0].get("legs") or []):
        to_id = str(((partner_rows[0].get("legs") or [{}])[0]).get("to_id") or "")
        assert to_id == EXPO, partner_rows[0]
    for wait in waits:
        text = str(wait.get("text") or "")
        assert "005 (k)" not in text or "002 (k)" in text or "następny cel" in text, text


def test_slots_expo_then_dispatch_then_gather() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.fs_gather import _slot_budget
    from backend.bot.game.fleet_watch.store import save_fleet_slots

    save_fleet_slots(fleet_max=10, expedition_max=4)
    settings.expedition_enabled = True
    acc = store.load_account()
    budget = _slot_budget(acc)
    # Ekspo jeszcze nie wyleciały w teście (brak lotów) — zbiórka nie bierze ich slotów.
    if int(budget.get("unsent_expo") or 0) > 0:
        assert int(budget.get("free_for_gather") or 0) <= int(budget.get("free_now") or 0)
        reserved = int(budget.get("unsent_expo") or 0) + int(budget.get("dispatch_reserve") or 0)
        assert int(budget.get("free_for_gather") or 0) == max(
            0, int(budget.get("free_now") or 0) - reserved
        )
    # Po rozesłaniu ekspo zbiórka może wziąć wolne sloty.
    settings.expedition_enabled = False
    budget2 = _slot_budget(acc)
    assert int(budget2.get("unsent_expo") or 0) == 0, budget2
    assert int(budget2.get("free_for_gather") or 0) == int(budget2.get("free_now") or 0), budget2


def test_registry_gather_survives_restart() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.fs_registry import (
        gather_flights_flying,
        load_registry,
        reset_registry_memory,
        upsert_gather_flight,
    )

    upsert_gather_flight(
        {
            "fleet_id": "g-101",
            "role": "zbiórka",
            "status": "flying",
            "origin_id": PLANET_A,
            "origin_name": "002",
            "dest_id": MOON_C,
            "dest_name": "006 (k)",
            "eta": time.time() + 300,
            "ships": {"204": 50},
            "speed_percent": 100,
            "fuel": 120,
            "place_id": PLANET_A,
        }
    )
    reset_registry_memory()
    flying = gather_flights_flying()
    assert len(flying) == 1, flying
    assert flying[0].get("fleet_id") == "g-101", flying
    assert flying[0].get("role") == "zbiórka", flying
    from backend.bot.game.fleet.fs_registry import refresh_gather_flights, load_registry as _load_reg

    # Po oznaczeniu postoju wpis zostaje, aż tick zapisze lądowanie.
    data = _load_reg()
    for row in data.get("flights") or []:
        if row.get("fleet_id") == "g-101":
            row["status"] = "standing"
            row["eta"] = time.time() - 10
    from backend.bot.game.fleet.fs_registry import save_registry

    save_registry(data)
    standing = refresh_gather_flights([])
    assert any(r.get("fleet_id") == "g-101" for r in standing), standing
    kept = [r for r in _load_reg().get("flights") or [] if r.get("fleet_id") == "g-101"]
    assert kept, _load_reg()
    disk = load_registry()
    roles = [r.get("role") for r in disk.get("flights") or []]
    assert "zbiórka" in roles, disk


def test_fs_takes_gathered_ships_minus_reserve() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.continuous_fs import fs_ships_to_send, leave_gather_reserve_on_fs

    settings.fs_gather_reserves = {PARTNER: {"210": 200}}
    stock = {202: 6, 203: 30, 210: 250, 208: 1}
    send = fs_ships_to_send(stock, origin_id=PARTNER, expo_id=EXPO, keep_ships={})
    after = leave_gather_reserve_on_fs(send, origin_id=PARTNER, expo_id=EXPO)
    assert after.get(202) == 6, after
    assert after.get(203) == 30, after
    assert after.get(210) == 50, after
    assert 208 not in after and "208" not in after, after
    # Na księżycu wypraw rezerwa zbiórki nie zmienia zasad wypraw.
    expo_send = fs_ships_to_send(stock, origin_id=EXPO, expo_id=EXPO, keep_ships={203: 10})
    expo_after = leave_gather_reserve_on_fs(expo_send, origin_id=EXPO, expo_id=EXPO)
    assert expo_after == expo_send, (expo_after, expo_send)
    assert 208 not in expo_send, expo_send


def test_no_recall_when_lead_plan_changes() -> None:
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.fs_registry import gather_flights_flying, upsert_gather_flight

    upsert_gather_flight(
        {
            "fleet_id": "g-202",
            "role": "zbiórka",
            "status": "flying",
            "origin_id": MOON_C,
            "dest_id": EXPO,
            "eta": time.time() + 800,
            "ships": {"203": 12},
            "place_id": MOON_C,
        }
    )
    # Zmiana celu wiodącego nie rusza lecącej zbiórki.
    lead = _lead_flying()
    lead["dest_id"] = PARTNER
    acc = store.load_account()
    gather.build_gather_plan(acc, lead, {"partner_id": PARTNER, "standing_id": EXPO})
    flying = gather_flights_flying()
    assert len(flying) == 1, flying
    assert flying[0].get("dest_id") == EXPO, flying
    src = (ROOT / "backend/bot/game/fleet/fs_gather_send.py").read_text(encoding="utf-8")
    assert "recall" not in src.lower()
    assert "zawró" not in src.lower()


def test_moon_only_reserve_not_in_gather() -> None:
    """Księżyc z samą rezerwą: brak wiersza zbiórki, obiekt nadal ma pełne sondy."""
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.fs_gather_send import ships_from_body

    settings.fs_gather_reserves = {MOON_C: {"210": 200}, PARTNER: {"210": 200}}

    def _put(live) -> bool:
        moon = live.moon(MOON_C)
        moon.ships = {"210": 200, "212": 3}
        moon.ships_at = time.time()
        partner = live.moon(PARTNER)
        partner.ships = {"210": 200}
        partner.ships_at = time.time()
        return True

    store.mutate_account(_put, save=True)
    acc = store.load_account()
    lead = _lead_flying()
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER, "phase": "flying"}
    )
    assert all(str(r.get("place_id") or "") != MOON_C for r in plan.get("rows") or []), plan.get("rows")
    assert all(str(r.get("place_id") or "") != PARTNER for r in plan.get("rows") or []), plan.get("rows")
    moon = store.load_account().moon(MOON_C)
    assert moon is not None
    assert int(moon.ships.get("210") or 0) == 200, moon.ships
    partner = store.load_account().moon(PARTNER)
    assert partner is not None
    assert int(partner.ships.get("210") or 0) == 200, partner.ships
    assert ships_from_body(MOON_C) == {}, ships_from_body(MOON_C)
    assert ships_from_body(PARTNER) == {}, ships_from_body(PARTNER)
    waits = plan.get("waits") or []
    assert all(str(w.get("place_id") or "") not in {MOON_C, PARTNER} for w in waits), waits


def test_moon_surplus_gather_takes_only_over_reserve() -> None:
    """Księżyc z nadwyżką: zbiórka bierze tylko statki ponad rezerwę."""
    begin_test_settings()
    _use_temp()
    from backend.bot.game.fleet.fs_gather_send import ships_from_body

    settings.fs_gather_reserves = {MOON_C: {"210": 200}}

    def _put(live) -> bool:
        moon = live.moon(MOON_C)
        moon.ships = {"210": 250, "203": 12, "212": 4}
        moon.ships_at = time.time()
        moon.deuterium = 900_000
        return True

    store.mutate_account(_put, save=True)
    acc = store.load_account()
    lead = _lead_flying()
    plan = gather.build_gather_plan(
        acc, lead, {"partner_id": PARTNER, "standing_id": PARTNER, "phase": "flying"}
    )
    row = next((r for r in plan.get("rows") or [] if str(r.get("place_id") or "") == MOON_C), None)
    merge = next(
        (
            r
            for r in plan.get("rows") or []
            if r.get("kind") == "merge"
            and any(str(s.get("place_id") or "") == MOON_C for s in (r.get("sources") or []))
        ),
        None,
    )
    hop = merge or row
    assert hop is not None, plan.get("rows")
    fly = hop.get("ships_fly") or {}
    if merge is not None:
        src = next(s for s in (merge.get("sources") or []) if str(s.get("place_id") or "") == MOON_C)
        fly = src.get("ships") or {}
    assert int(fly.get("210") or 0) == 50, fly
    assert int(fly.get("203") or 0) == 12, fly
    assert "212" not in fly and 212 not in fly, fly
    moon = store.load_account().moon(MOON_C)
    assert moon is not None
    assert int(moon.ships.get("210") or 0) == 250, moon.ships
    assert int(moon.ships.get("203") or 0) == 12, moon.ships
    live_fly = ships_from_body(MOON_C)
    assert int(live_fly.get("210") or 0) == 50, live_fly
    assert int(live_fly.get("203") or 0) == 12, live_fly


def test_gather_auto_switch_default_on() -> None:
    begin_test_settings()
    from backend.bot.game.fleet.fs_gather import gather_auto_on

    assert gather_auto_on() is True
    settings.fs_gather_auto = False
    assert gather_auto_on() is False
    _use_temp()
    acc = store.load_account()
    _seed_scans(acc)
    plan = gather.build_gather_plan(
        store.load_account(),
        _lead_flying(),
        {"partner_id": PARTNER, "standing_id": PARTNER},
    )
    assert plan.get("dry_run") is True, plan
    settings.fs_gather_auto = True
    plan2 = gather.build_gather_plan(
        store.load_account(),
        _lead_flying(),
        {"partner_id": PARTNER, "standing_id": PARTNER},
    )
    assert plan2.get("dry_run") is False, plan2
    send_src = (ROOT / "backend/bot/game/fleet/fs_gather_send.py").read_text(encoding="utf-8")
    assert "if not gather_auto_on()" in send_src
    expo_src = (ROOT / "backend/bot/game/expeditions/tick.py").read_text(encoding="utf-8")
    dispatch_src = (ROOT / "backend/bot/game/fleet/tick.py").read_text(encoding="utf-8")
    assert "fs_gather_send" not in expo_src
    assert "fs_gather_send" not in dispatch_src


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
    test_fs_depart_empties_moon()
    test_land_and_return_add_ships()
    test_merge_same_moon()
    test_leg1_ready_now_leg2_at_depart()
    test_live_scan_skip_when_empty()
    test_fuel_priority_and_wait()
    test_wait_when_moon_is_next_lead_target()
    test_slots_expo_then_dispatch_then_gather()
    test_registry_gather_survives_restart()
    test_fs_takes_gathered_ships_minus_reserve()
    test_no_recall_when_lead_plan_changes()
    test_moon_only_reserve_not_in_gather()
    test_moon_surplus_gather_takes_only_over_reserve()
    test_gather_auto_switch_default_on()
    print("OK: zbiórka FS — rezerwy, księżyc, prędkość, paliwo, sloty, wysyłka")


if __name__ == "__main__":
    main()
