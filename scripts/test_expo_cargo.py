"""Cel ładowni ekspo, skład fali na N, brak dla FS, TOP1 i licznik znalezionych."""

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
from backend.bot.game.account.model import Account
from backend.bot.game.expeditions.compose import (
    fleet_cargo_target,
    plan_expo_wave,
    unit_transporter_cargo,
    wave_target_plan,
)
from backend.bot.game.expeditions.found import add_found_ships, load_found, on_fs_depart
from backend.bot.game.expeditions.need import fs_keep_from_gap, refresh_expo_need
from backend.bot.game.expeditions.top1 import (
    TOP1_MAX_POINTS,
    effective_top1,
    parse_top1_from_html,
    remember_top1,
    tick_top1_scan,
)
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PLANET = "11"
HS = 10
TOP1 = 100_000_000
ECO = 10.0
CLASS = "discoverer"

MODES_PF = {
    "transporterSmall": "split",
    "transporterLarge": "split",
    "espionageProbe": "one",
    "battleship": "one",
    "explorer": "one",
}
MODES_NO_PF = {
    "transporterSmall": "split",
    "transporterLarge": "split",
    "espionageProbe": "one",
    "explorer": "off",
}


def _use_temp(*, ships: dict | None = None, expedition_max: int = 16) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-expo-cargo-"))
    path = folder / "account.json"
    now = time.time()
    moon_ships = ships or {"202": 20, "203": 80, "219": 8, "210": 20, "207": 12}
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "player_class": CLASS,
            "economy_speed": ECO,
            "research_plan": [],
            "researches": {"114": HS},
            "universe": {"systems": 499, "economy_speed": ECO},
            "fleet_slots": {"fleet_max": 26, "expedition_max": expedition_max},
            "planets": {
                PLANET: {
                    "id": PLANET,
                    "name": "Dom",
                    "galaxy": 1,
                    "system": 10,
                    "position": 8,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
                    "temperature_max": 20,
                }
            },
            "moons": {
                EXPO: {
                    "planet_id": EXPO,
                    "name": "Ekspo",
                    "coords": "1:10:8",
                    "parent_planet_id": PLANET,
                    "metal": 1000,
                    "crystal": 1000,
                    "deuterium": 900_000,
                    "ships": moon_ships,
                    "ships_at": now,
                    "scanned_at": now,
                }
            },
            "active_hub_id": EXPO,
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["trips"] = []
        fleet_store._snapshot["updated_at"] = now
    settings.expedition_enabled = True
    settings.expedition_home_planet_id = EXPO
    settings.continuous_fs_expo_moon_id = EXPO
    settings.expedition_slots_limit = expedition_max
    settings.expedition_ships = dict(MODES_PF)
    settings.expedition_use_cargo_cap = True
    settings.expedition_top1_points = TOP1
    settings.expedition_lf_resource_bonus_pct = 0.0
    remember_top1(TOP1, name="TOP", now=now)
    return path


def _lad_dt() -> int:
    return unit_transporter_cargo(None, 203, hyperspace_tech=HS, player_class=CLASS)


def _lad_mt() -> int:
    return unit_transporter_cargo(None, 202, hyperspace_tech=HS, player_class=CLASS)


def test_target_without_pathfinder_is_75m() -> None:
    with_pf = fleet_cargo_target(
        top1_points=TOP1,
        player_class=CLASS,
        economy_speed=ECO,
        has_pathfinder=True,
        lf_bonus_pct=0.0,
    )
    without = fleet_cargo_target(
        top1_points=TOP1,
        player_class=CLASS,
        economy_speed=ECO,
        has_pathfinder=False,
        lf_bonus_pct=0.0,
    )
    assert with_pf == 150_000_000, with_pf
    assert without == 75_000_000, without


def test_split_on_n_slots_pathfinder_first() -> None:
    stock = {203: 80_000, 202: 20_000, 219: 8, 210: 20, 207: 12}
    fleets, leftover = plan_expo_wave(
        expo_slots=16,
        stock=stock,
        ship_modes=MODES_PF,
        use_cargo_cap=True,
        hyperspace_tech=HS,
        player_class=CLASS,
        economy_speed=ECO,
        top1_points=TOP1,
        lf_bonus_pct=0.0,
    )
    assert len(fleets) == 16, len(fleets)
    with_pf = [f for f in fleets if int(f.get(219) or 0) > 0]
    without = [f for f in fleets if int(f.get(219) or 0) <= 0]
    assert len(with_pf) == 8, len(with_pf)
    assert len(without) == 8, len(without)
    lad_dt = _lad_dt()
    lad_mt = _lad_mt()
    for fleet in with_pf:
        cargo = int(fleet.get(203) or 0) * lad_dt + int(fleet.get(202) or 0) * lad_mt
        cargo += int(fleet.get(219) or 0) * unit_transporter_cargo(
            None, 219, hyperspace_tech=HS, player_class=CLASS
        )
        cargo += int(fleet.get(207) or 0) * unit_transporter_cargo(
            None, 207, hyperspace_tech=HS, player_class=CLASS
        )
        assert cargo >= 150_000_000, (cargo, fleet)
    for fleet in without:
        cargo = int(fleet.get(203) or 0) * lad_dt + int(fleet.get(202) or 0) * lad_mt
        cargo += int(fleet.get(207) or 0) * unit_transporter_cargo(
            None, 207, hyperspace_tech=HS, player_class=CLASS
        )
        assert cargo >= 75_000_000, (cargo, fleet)
        assert cargo < 150_000_000, (cargo, fleet)
    used_dt = sum(int(f.get(203) or 0) for f in fleets)
    assert used_dt + int(leftover.get(203) or 0) == 80_000


def test_expo_need_is_wave_target_not_last_flight() -> None:
    _use_temp(ships={"202": 10, "203": 50, "219": 2, "210": 4}, expedition_max=4)
    live = store.load_account()
    data = refresh_expo_need(live, now=time.time())
    plan = wave_target_plan(
        expo_slots=4,
        stock={202: 10, 203: 50, 219: 2, 210: 4},
        ship_modes=MODES_PF,
        hyperspace_tech=HS,
        player_class=CLASS,
        economy_speed=ECO,
        top1_points=TOP1,
        lf_bonus_pct=0.0,
    )
    assert int(data.get("cargo_target_wave") or 0) == int(plan.get("cargo_target_wave") or 0)
    # 2 floty z Pionierem (150 mln) + 2 bez (75 mln)
    assert int(data.get("cargo_target_wave") or 0) == 2 * 150_000_000 + 2 * 75_000_000
    need = {int(k): int(v) for k, v in (data.get("ships_need") or {}).items()}
    # mały zapas DT nie zmniejsza celu fali
    assert int(need.get(203) or 0) > 50, need
    assert int(need.get(219) or 0) == 2, need
    last_flight = {"203": 12, "202": 1}
    assert need != last_flight


def test_missing_capacity_example_1800_dt() -> None:
    returning = {}
    for _ in range(16):
        returning[203] = int(returning.get(203) or 0) + 2000
        returning[202] = int(returning.get(202) or 0) + 1000
    gap = fs_keep_from_gap(
        cargo_target_wave=16 * 150_000_000,
        standing={},
        returning=returning,
        ships_need={},
        hyperspace_tech=HS,
        player_class=CLASS,
        ship_modes=MODES_PF,
    )
    cargo_one = 2000 * _lad_dt() + 1000 * _lad_mt()
    assert cargo_one == 82_500_000, cargo_one
    assert int(gap.get("cargo_missing") or 0) == 16 * (150_000_000 - 82_500_000)
    keep = gap.get("keep") or {}
    assert int(keep.get(203) or 0) == 28_800, keep
    per_fleet = int(keep.get(203) or 0) // 16
    assert per_fleet == 1800, per_fleet
    assert int(keep.get(202) or 0) == 0, keep


def test_found_dt_return_reduces_missing() -> None:
    returning = {203: 16 * 2000, 202: 16 * 1000}
    before = fs_keep_from_gap(
        cargo_target_wave=16 * 150_000_000,
        standing={},
        returning=returning,
        ships_need={},
        hyperspace_tech=HS,
        player_class=CLASS,
        ship_modes=MODES_PF,
    )
    after_ships = dict(returning)
    after_ships[203] = int(after_ships[203]) + 160
    after = fs_keep_from_gap(
        cargo_target_wave=16 * 150_000_000,
        standing={},
        returning=after_ships,
        ships_need={},
        hyperspace_tech=HS,
        player_class=CLASS,
        ship_modes=MODES_PF,
    )
    assert int(after.get("cargo_missing") or 0) < int(before.get("cargo_missing") or 0)
    assert int((after.get("keep") or {}).get(203) or 0) < int((before.get("keep") or {}).get(203) or 0)


def test_top1_scan_off_uses_max_threshold() -> None:
    from unittest.mock import patch

    settings.expedition_top1_scan = False
    remember_top1(12_000, name="Mały", now=time.time())
    row = effective_top1()
    assert int(row.get("points") or 0) == TOP1_MAX_POINTS, row
    assert str(row.get("source") or "") == "najwyższy próg (ręcznie)", row
    with_pf = fleet_cargo_target(
        top1_points=int(row.get("points") or 0),
        player_class=CLASS,
        economy_speed=ECO,
        has_pathfinder=True,
        lf_bonus_pct=0.0,
    )
    without = fleet_cargo_target(
        top1_points=int(row.get("points") or 0),
        player_class=CLASS,
        economy_speed=ECO,
        has_pathfinder=False,
        lf_bonus_pct=0.0,
    )
    assert with_pf == 150_000_000, with_pf
    assert without == 75_000_000, without
    called = {"n": 0}

    def _boom(*_args, **_kwargs):
        called["n"] += 1
        raise AssertionError("skan TOP1 wyłączony — nie wchodzimy w ranking")

    with patch("backend.bot.game.nav.left.go_to_highscore", side_effect=_boom):
        out = tick_top1_scan(None)
    assert out.get("reason") == "off", out
    assert called["n"] == 0


def test_top1_from_ranking_html() -> None:
    html = """
    <table id="ranks">
      <tr class="myrank">
        <td><span class="highscorePositionIcon position100270"></span></td>
        <td class="playername">Ktoś</td>
        <td class="score">12.345</td>
      </tr>
    </table>
    <div id="highscoreContent">
      <table class="list">
        <tr>
          <td><span class="highscorePositionIcon position1"></span> 1</td>
          <td class="playername">Raymond Calitri</td>
          <td class="score
">376.195.368</td>
        </tr>
        <tr>
          <td><span class="highscorePositionIcon position2"></span> 2</td>
          <td class="playername">Drugi</td>
          <td class="score">300.000.000</td>
        </tr>
      </table>
    </div>
    """
    got = parse_top1_from_html(html)
    assert int(got.get("points") or 0) == 376_195_368, got
    assert "Raymond" in str(got.get("name") or ""), got


def test_pathfinders_from_fs_make_full_wave_target() -> None:
    """8 Pionierów na księżycu + 11453 w FS → 16 flot po 150 mln i ok. 64 000 DT."""
    path = _use_temp(
        ships={"202": 761, "203": 32759, "219": 8, "210": 9228, "207": 12},
        expedition_max=16,
    )
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["continuous_fs_state"] = {
        "phase": "flying",
        "standing_id": "moon-partner",
        "partner_id": "moon-partner",
        "dest_id": EXPO,
        "sent_dest_id": EXPO,
        "sent_ships": {"219": 11453, "203": 96504, "202": 101079},
        "landed_at": 0.0,
    }
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.reset_account_memory()
    live = store.load_account()
    data = refresh_expo_need(live, now=time.time())
    assert int(data.get("available_pathfinders") or 0) == 8 + 11453
    assert int(data.get("fleets_with_pathfinder") or 0) == 16
    assert int(data.get("cargo_target_wave") or 0) == 16 * 150_000_000
    keep = {int(k): int(v) for k, v in (data.get("fs_keep") or {}).items()}
    assert int(keep.get(219) or 0) == 16, keep
    dt = int(keep.get(203) or 0)
    assert 63_000 <= dt <= 65_000, dt
    assert path.is_file()


def test_last_wave_cargo_from_saved_flights() -> None:
    path = _use_temp(ships={"203": 100, "219": 8}, expedition_max=16)
    flights = {
        "flights": [
            {
                "flight_id": "E-1",
                "status": "returned",
                "sent_at": 1_000_000,
                "ships_sent": {"203": 4000, "219": 1, "207": 1},
            },
            {
                "flight_id": "E-2",
                "status": "returned",
                "sent_at": 1_000_010,
                "ships_sent": {"203": 2000},
            },
            {
                "flight_id": "E-OLD",
                "status": "returned",
                "sent_at": 900_000,
                "ships_sent": {"203": 10},
            },
        ]
    }
    (path.parent / "expo_flights.json").write_text(json.dumps(flights), encoding="utf-8")
    live = store.load_account()
    data = refresh_expo_need(live, now=time.time())
    lad_dt = _lad_dt()
    lad_pf = unit_transporter_cargo(None, 219, hyperspace_tech=HS, player_class=CLASS)
    lad_ow = unit_transporter_cargo(None, 207, hyperspace_tech=HS, player_class=CLASS)
    want = 4000 * lad_dt + lad_pf + lad_ow + 2000 * lad_dt
    assert int(data.get("last_wave_cargo") or 0) == want, (data.get("last_wave_cargo"), want)


def test_found_counter_sums_and_resets_only_on_expo_moon() -> None:
    _use_temp()
    add_found_ships({203: 124, 202: 10}, seen_id="E-1", now=1000.0)
    add_found_ships({203: 20, 207: 5, 215: 5}, seen_id="E-2", now=1100.0)
    row = load_found()
    ships = {int(k): int(v) for k, v in (row.get("ships") or {}).items()}
    assert ships.get(203) == 144, ships
    assert ships.get(202) == 10, ships
    assert ships.get(207) == 5, ships
    assert ships.get(215) == 5, ships

    same = add_found_ships({203: 999}, seen_id="E-1", now=1200.0)
    ships2 = {int(k): int(v) for k, v in (same.get("ships") or {}).items()}
    assert ships2.get(203) == 144, ships2

    other = on_fs_depart("moon-other", EXPO, {203: 1000}, now=1300.0)
    ships3 = {int(k): int(v) for k, v in (other.get("ships") or {}).items()}
    assert ships3.get(203) == 144, ships3

    reset = on_fs_depart(EXPO, EXPO, {203: 800, 202: 20}, now=1400.0)
    assert dict(reset.get("ships") or {}) == {}
    prev = {int(k): int(v) for k, v in ((reset.get("prev") or {}).get("ships") or {}).items()}
    assert prev.get(203) == 144, prev
    took = {int(k): int(v) for k, v in (reset.get("last_fs_took") or {}).items()}
    assert took.get(203) == 800, took
    assert float(reset.get("last_fs_depart_at") or 0) == 1400.0


def main() -> None:
    test_target_without_pathfinder_is_75m()
    test_split_on_n_slots_pathfinder_first()
    test_expo_need_is_wave_target_not_last_flight()
    test_missing_capacity_example_1800_dt()
    test_found_dt_return_reduces_missing()
    test_top1_scan_off_uses_max_threshold()
    test_top1_from_ranking_html()
    test_found_counter_sums_and_resets_only_on_expo_moon()
    test_pathfinders_from_fs_make_full_wave_target()
    test_last_wave_cargo_from_saved_flights()
    print("OK: cel ładowni, N slotów, brak FS, TOP1, licznik znalezionych")


if __name__ == "__main__":
    main()
