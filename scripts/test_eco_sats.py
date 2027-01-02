"""Satelity eko: ID kroku, bilans energii, dokładka, zapotrzebowanie."""

from __future__ import annotations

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

LOG_DIR = begin_test_logs()

from backend.bot.game.account.demand import planet_demand_line
from backend.bot.game.account.eco_energy import (
    eco_sats_needed,
    energy_after_builds,
    energy_log_line,
    fmt_num,
    sat_energy_each,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.plan_list import build_plan_list
from backend.bot.game.account.schedule import (
    _delay_new_starts,
    _snap_ready_first_start,
    pick_visit_batch,
)
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.production import mine_energy

_OFFICERS = {
    "commander": True,
    "admiral": True,
    "engineer": True,
    "geologist": True,
    "technocrat": True,
}


def _planet_006(*, energy: int, crystal_lvl: int, queue: list | None = None, crystal: int = 80_000_000) -> dict:
    now = time.time()
    return {
        "id": "33626172",
        "name": "006",
        "galaxy": 3,
        "system": 100,
        "position": 11,
        "buildings": {
            "1": 31,
            "2": crystal_lvl,
            "3": 30,
            "4": 14,
            "12": 0,
            "14": 10,
            "15": 6,
            "21": 9,
            "22": 15,
            "23": 14,
            "24": 13,
        },
        "ships": {"212": 747},
        "resources": {
            "metal": 400_000_000,
            "crystal": crystal if crystal < 1_000_000 else 200_000_000,
            "deuterium": 40_000_000,
            "energy": energy,
        },
        "temperature_max": 38,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "storage": {"metal": 500_000_000, "crystal": 250_000_000, "deuterium": 80_000_000},
        "build_queue": queue or [],
        "ship_queue": [],
    }


def _account(planet: dict, pid: str = "33626172") -> Account:
    return Account.from_dict(
        {
            "player_name": "EcoSats",
            "player_class": "discoverer",
            "economy_speed": 8,
            "officers": dict(_OFFICERS),
            "researches": {"113": 17},
            "planets": {pid: planet},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def test_006_snap_keeps_28_sats() -> None:
    now = time.time()
    extra = mine_energy(2, 33) - mine_energy(2, 32)
    assert extra == 908, extra
    acc = _account(_planet_006(energy=37, crystal_lvl=32))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = 37
    planet.temperature_max = 38
    assert sat_energy_each(planet) == 32
    after = energy_after_builds(
        planet,
        [{"item_id": 2, "from_level": 32, "to_level": 33}],
    )
    assert after == 37 - 908, after
    assert eco_sats_needed(planet, [{"item_id": 2, "from_level": 32, "to_level": 33}]) == 28

    cost = upgrade(2, 32, 33, robotics=10, nanite=6, speed=8)
    orders = [
        {
            "item_id": 2,
            "kind": "building",
            "from_level": 32,
            "to_level": 33,
            "step_id": "eco:2:33",
            "metal": int(cost["metal"]),
            "crystal": int(cost["crystal"]),
            "deuterium": 0,
            "seconds": int(cost["seconds"]),
            "start_at": now,
            "complete_at": now + int(cost["seconds"]),
        },
        {
            "item_id": 212,
            "kind": "ship",
            "quantity": 28,
            "step_id": "eco:2:33",
            "for_step": "eco:2:33",
            "metal": 0,
            "crystal": 56_000,
            "deuterium": 14_000,
            "seconds": 40,
            "start_at": now,
            "complete_at": now + 40,
        },
    ]
    delayed = _delay_new_starts(orders, now)
    mine = next(row for row in delayed if int(row.get("item_id") or 0) == 2)
    sat = next(row for row in delayed if int(row.get("item_id") or 0) == 212)
    assert float(mine["start_at"]) > now + 4
    assert abs(float(sat["start_at"]) - float(mine["start_at"])) < 0.1
    snapped = _snap_ready_first_start(planet, delayed, now)
    mine2 = next(row for row in snapped if int(row.get("item_id") or 0) == 2)
    sat2 = next(row for row in snapped if int(row.get("item_id") or 0) == 212)
    assert abs(float(mine2["start_at"]) - now) < 0.1, mine2
    assert abs(float(sat2["start_at"]) - float(mine2["start_at"])) < 0.1, (mine2, sat2)
    batch = pick_visit_batch(planet, snapped, now=now)
    assert batch.get("ok") is True, batch
    assert int(batch.get("sat_qty") or 0) == 28, batch
    built = batch.get("buildings") or []
    assert built and int(built[0].get("item_id") or 0) == 2, batch
    line = energy_log_line(planet, clicking=built, sat_qty=28)
    assert "006" in line and "po 32" in line, line
    assert "×56" not in line


def test_006_running_build_adds_32() -> None:
    now = time.time()
    queue = [
        {
            "id": 2,
            "name": "Kopalnia kryształu",
            "to": 33,
            "start": now - 1000,
            "end": now + 8000,
            "paid": True,
        }
    ]
    acc = _account(_planet_006(energy=-1010, crystal_lvl=32, queue=queue))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = -1010
    planet.temperature_max = 38
    assert sat_energy_each(planet) == 32
    assert eco_sats_needed(planet, None) == 32
    batch = pick_visit_batch(planet, [], now=now)
    assert str(batch.get("reason") or "") == "energy_patch", batch
    assert int(batch.get("sat_qty") or 0) == 32, batch
    line = energy_log_line(planet, clicking=None, sat_qty=32)
    assert "pasek −1 010" in line, line
    assert "satelity +32 (po 32)" in line, line
    assert "brak 1 010" in line, line
    assert fmt_num(1010) == "1 010"


def test_005_minus_4_one_sat() -> None:
    now = time.time()
    body = _planet_006(energy=-4, crystal_lvl=33)
    body["id"] = "33626168"
    body["name"] = "005"
    body["temperature_max"] = 26
    body["ships"] = {"212": 839}
    body["build_queue"] = [
        {
            "id": 1,
            "name": "Kopalnia metalu",
            "to": 32,
            "start": now - 100,
            "end": now + 4000,
            "paid": True,
        }
    ]
    acc = _account(body, pid="33626168")
    planet = acc.planet("33626168")
    assert planet is not None
    planet.energy_left = -4
    planet.temperature_max = 26
    assert sat_energy_each(planet) == 30
    batch = pick_visit_batch(planet, [], now=now)
    assert int(batch.get("sat_qty") or 0) == 1, batch


def test_plus_after_builds_zero_sats() -> None:
    now = time.time()
    acc = _account(_planet_006(energy=5_000, crystal_lvl=32))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = 5_000
    cost = upgrade(2, 32, 33, robotics=10, nanite=6, speed=8)
    orders = [
        {
            "item_id": 2,
            "kind": "building",
            "from_level": 32,
            "to_level": 33,
            "step_id": "eco:2:33",
            "metal": int(cost["metal"]),
            "crystal": int(cost["crystal"]),
            "deuterium": 0,
            "seconds": int(cost["seconds"]),
            "start_at": now,
            "complete_at": now + int(cost["seconds"]),
        }
    ]
    after = energy_after_builds(planet, orders)
    assert after > 0, after
    batch = pick_visit_batch(planet, orders, now=now)
    assert batch.get("ok") is True, batch
    assert int(batch.get("sat_qty") or 0) == 0, batch


def test_missing_crystal_sats_in_dispatch() -> None:
    now = time.time()
    queue = [
        {
            "id": 2,
            "name": "Kopalnia kryształu",
            "to": 33,
            "start": now - 1000,
            "end": now + 8000,
            "paid": True,
        }
    ]
    acc = _account(_planet_006(energy=-1010, crystal_lvl=32, queue=queue, crystal=100))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = -1010
    planet.crystal = 100
    planet.deuterium = 0
    axis = {"buildings": [], "shipyard": [], "lf_buildings": [], "lf_research": [], "research": []}
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    steps = line.get("steps") or []
    labels = " ".join(str(row.get("label") or row.get("name") or "") for row in steps)
    assert "Kopalnia kryształu 33" not in labels, steps
    sat_qty = 0
    for row in steps:
        sat_qty += int(row.get("sat_qty") or 0)
        if int(row.get("item_id") or 0) == 212:
            sat_qty += max(1, int(row.get("quantity") or 1))
    assert sat_qty == 32, (sat_qty, steps)
    assert int(line["cost"]["crystal"]) >= 32 * 2000, line
    assert int(line["send"]["crystal"]) > 0, line


def test_demand_no_double_count_56() -> None:
    now = time.time()
    acc = _account(_planet_006(energy=37, crystal_lvl=32))
    planet = acc.planet("33626172")
    assert planet is not None
    axis = {
        "buildings": [
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 33,
                "step_id": "eco:2:33",
                "metal": 1,
                "crystal": 1,
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 33",
            },
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 34,
                "step_id": "eco:2:34",
                "metal": 1,
                "crystal": 1,
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 34",
            },
        ],
        "shipyard": [
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:33",
                "for_step": "eco:2:33",
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "seconds": 40,
                "start_at": None,
            },
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:34",
                "for_step": "eco:2:34",
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "seconds": 40,
                "start_at": None,
            },
        ],
        "lf_buildings": [],
        "lf_research": [],
        "research": [],
    }
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    steps = line.get("steps") or []
    first = next(row for row in steps if int(row.get("to_level") or 0) == 33)
    assert int(first.get("sat_qty") or 0) == 28, first
    blob = " ".join(str(row.get("label") or "") for row in steps)
    assert "×56" not in blob, steps


def test_started_mine_leaves_only_sats() -> None:
    now = time.time()
    queue = [
        {
            "id": 2,
            "name": "Kopalnia kryształu",
            "to": 33,
            "start": now - 1000,
            "end": now + 8000,
            "paid": True,
        }
    ]
    acc = _account(_planet_006(energy=-1010, crystal_lvl=32, queue=queue))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = -1010
    axis = {
        "buildings": [
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 33,
                "step_id": "eco:2:33",
                "metal": 10,
                "crystal": 10,
                "deuterium": 0,
                "seconds": 100,
                "start_at": now - 1000,
                "label": "Kopalnia kryształu 33",
            }
        ],
        "shipyard": [
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:33",
                "for_step": "eco:2:33",
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "seconds": 40,
                "start_at": None,
            }
        ],
        "lf_buildings": [],
        "lf_research": [],
        "research": [],
    }
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    steps = line.get("steps") or []
    labels = [str(row.get("label") or row.get("name") or "") for row in steps]
    assert not any(text.startswith("Kopalnia kryształu 33") for text in labels), labels
    sat_qty = 0
    for row in steps:
        sat_qty += int(row.get("sat_qty") or 0)
        if int(row.get("item_id") or 0) == 212:
            sat_qty += max(1, int(row.get("quantity") or 1))
    assert sat_qty == 32, (sat_qty, steps)


def test_stale_ship_queue_not_cover() -> None:
    """Stary wpis kolejki (koniec w przeszłości) nie zasłania dziury energii."""
    now = time.time()
    acc = _account(_planet_006(energy=-879, crystal_lvl=33))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = -879
    planet.temperature_max = 38
    planet.ship_queue = [
        {
            "id": 212,
            "name": "Satelita słoneczny",
            "quantity": 32,
            "start": now - 4000,
            "end": now - 3900,
            "paid": True,
        }
    ]
    planet.drop_stale_ship_queue(now)
    assert planet.pending_sats() == 0, planet.pending_sats()
    assert eco_sats_needed(planet, None) == 28, eco_sats_needed(planet, None)
    batch = pick_visit_batch(planet, [], now=now)
    assert str(batch.get("reason") or "") == "energy_patch", batch
    assert int(batch.get("sat_qty") or 0) == 28, batch


def test_open_sat_order_blocks_second() -> None:
    """Otwarte zamówienie satelitów blokuje drugą paczkę do świeżego paska po końcu."""
    now = time.time()
    acc = _account(_planet_006(energy=-879, crystal_lvl=33))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = -879
    planet.temperature_max = 38
    planet.bar_at = now
    planet.note_sat_order(28, now + 40)
    assert planet.sat_order_open(now) is True
    assert eco_sats_needed(planet, None) == 0, eco_sats_needed(planet, None)
    batch = pick_visit_batch(planet, [], now=now)
    assert str(batch.get("reason") or "") != "energy_patch", batch
    planet.bar_at = now + 50
    planet.clear_sat_hold_if_fresh(now + 50)
    assert planet.sat_order_open(now + 50) is False


def test_two_mines_empty_start_keep_own_sats() -> None:
    """Dwie kopalnie bez startu nie sklejają satelitów w jedną paczkę ×56."""
    now = time.time()
    acc = _account(_planet_006(energy=37, crystal_lvl=32))
    planet = acc.planet("33626172")
    assert planet is not None
    axis = {
        "buildings": [
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 33,
                "step_id": "eco:2:33",
                "metal": 1,
                "crystal": 1,
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 33",
            },
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 34,
                "step_id": "eco:2:34",
                "metal": 1,
                "crystal": 1,
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 34",
            },
        ],
        "shipyard": [
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:33",
                "for_step": "eco:2:33",
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "seconds": 40,
                "start_at": None,
            },
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:34",
                "for_step": "eco:2:34",
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "seconds": 40,
                "start_at": None,
            },
        ],
        "lf_buildings": [],
        "lf_research": [],
        "research": [],
    }
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    steps = line.get("steps") or []
    first = next(row for row in steps if int(row.get("to_level") or 0) == 33)
    assert int(first.get("sat_qty") or 0) == 28, first
    blob = " ".join(str(row.get("label") or "") for row in steps)
    assert "×56" not in blob, steps


def test_plan_row_shows_sats_and_balance() -> None:
    now = time.time()
    acc = _account(_planet_006(energy=37, crystal_lvl=32))
    planet = acc.planet("33626172")
    assert planet is not None
    planet.energy_left = 37
    schedule = {
        "orders": [
            {
                "item_id": 2,
                "kind": "building",
                "name": "Kopalnia kryształu",
                "label": "Kopalnia kryształu 33",
                "to_level": 33,
                "from_level": 32,
                "step_id": "eco:2:33",
                "start_at": now + 30,
                "complete_at": now + 8000,
                "metal": 1000,
                "crystal": 1000,
                "deuterium": 0,
                "queue": "buildings",
            },
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 28,
                "step_id": "eco:2:33",
                "for_step": "eco:2:33",
                "start_at": now + 30,
                "complete_at": now + 70,
                "metal": 0,
                "crystal": 56_000,
                "deuterium": 14_000,
                "queue": "shipyard",
            },
        ]
    }
    plan = build_plan_list(planet, schedule, [], account=acc, now=now)
    whats = [str(row.get("what") or "") for row in plan.get("rows") or []]
    blob = " | ".join(whats)
    assert "Satelita słoneczny ×28" in blob, blob
    assert blob.count("Satelita słoneczny ×28") == 1, blob
    assert "energia" in blob, blob
    assert "runtime" not in str(LOG_DIR)


def main() -> None:
    test_006_snap_keeps_28_sats()
    test_006_running_build_adds_32()
    test_005_minus_4_one_sat()
    test_plus_after_builds_zero_sats()
    test_missing_crystal_sats_in_dispatch()
    test_demand_no_double_count_56()
    test_started_mine_leaves_only_sats()
    test_stale_ship_queue_not_cover()
    test_open_sat_order_blocks_second()
    test_two_mines_empty_start_keep_own_sats()
    test_plan_row_shows_sats_and_balance()
    print("OK: satelity eko po ID kroku i bilansie energii")


if __name__ == "__main__":
    main()
