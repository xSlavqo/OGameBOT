"""planet_demand.json: zapis atomowy, dosył z pliku, fallback, zgodność z plan_account()."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.demand import (
    demand_path,
    demand_stale_reason,
    load_planet_demand,
    painted_from_file_or_plan,
    planet_demand_line,
    refresh_planet_demand,
    tick_planet_demand,
    window_steps,
)
from backend.bot.game.account.dispatch import _local_at_eta
from backend.bot.game.account.schedule import pick_visit_batch
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account, plan_for_readers
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
PLANET = "003"


def _planet(pid: str, *, name: str, galaxy: int, system: int, position: int, metal: int) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": galaxy,
        "system": system,
        "position": position,
        "buildings": {
            "1": 10,
            "2": 8,
            "3": 6,
            "4": 8,
            "12": 4,
            "14": 5,
            "21": 4,
            "22": 6,
            "23": 6,
            "24": 5,
        },
        "ships": {"212": 10, "202": 8, "203": 20},
        "resources": {"metal": metal, "crystal": metal // 2, "deuterium": metal // 4, "energy": 80},
        "temperature_max": 25,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": [{"id": 1, "to": 14}],
        "build_queue": [],
        "ship_queue": [],
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-planet-demand-"))
    path = folder / "account.json"
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "economy_speed": 1,
            "researches": {"114": 8},
            "research_scanned_at": time.time(),
            "planets": {
                HUB_ID: _planet(HUB_ID, name="Hub", galaxy=1, system=1, position=1, metal=400_000),
                PLANET: _planet(PLANET, name="003", galaxy=1, system=2, position=3, metal=80),
            },
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    return path


def _dispatch_sig(painted: dict) -> dict:
    out = {}
    for pid, row in ((painted.get("dispatch") or {}).items()):
        if not isinstance(row, dict):
            continue
        out[str(pid)] = {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
            "can_send": bool(row.get("can_send")),
            "skip_code": str(row.get("skip_code") or ""),
        }
    return out


def test_file_writes_atomic_with_computed_at_ver() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    data = refresh_planet_demand(live, trips=[], now=now)
    path = demand_path()
    assert path.is_file(), path
    leftovers = list(path.parent.glob("planet_demand.json*.tmp"))
    assert leftovers == [], leftovers
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert float(disk.get("computed_at") or 0) == now
    assert int(disk.get("ver") or 0) >= 1
    assert "inputs" in disk
    row = (disk.get("planets") or {}).get(PLANET) or {}
    assert float(row.get("computed_at") or 0) == now
    assert int(row.get("ver") or 0) == int(disk.get("ver") or 0)
    assert "steps" in row and "cost" in row and "need_at" in row and "queues" in row
    assert "line" not in row
    assert isinstance(disk.get("painted"), dict) and disk["painted"].get("planets")
    assert "stock" not in (disk.get("hub") or {})
    planets_blob = json.dumps(disk.get("planets") or {})
    assert "stock_metal" not in planets_blob
    assert "hourly" not in planets_blob
    src = (ROOT / "backend/bot/game/account/demand.py").read_text(encoding="utf-8")
    assert "save_file_atomic" in src
    again = refresh_planet_demand(live, trips=[], now=now + 1)
    assert int(again.get("ver") or 0) == int(data.get("ver") or 0) + 1


def test_file_matches_plan_account() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    painted = plan_account(live, trips=[], now=now)
    data = refresh_planet_demand(live, trips=[], now=now)
    file_row = (data.get("planets") or {}).get(PLANET) or {}
    plan_row = ((painted.get("planets") or {}).get(PLANET) or {}).get("demand") or {}
    assert len(file_row.get("steps") or []) == len(plan_row.get("steps") or [])
    live_painted = plan_for_readers(live, who="dosył", trips=[], now=now)
    assert _dispatch_sig(live_painted) == _dispatch_sig(painted)


def test_dispatch_reads_file() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    data = refresh_planet_demand(live, trips=[], now=now)
    painted = plan_for_readers(live, who="dosył", trips=[], now=now)
    row = ((painted.get("dispatch") or {}).get(PLANET) or {})
    planet = live.planet(PLANET)
    assert planet is not None
    assert int(row.get("stock_metal") or 0) == int(planet.metal)
    assert isinstance(data.get("painted"), dict) and data["painted"].get("planets")
    tick_src = (ROOT / "backend/bot/game/fleet/tick.py").read_text(encoding="utf-8")
    assert "plan_for_readers" in tick_src
    assert 'who="dosył"' in tick_src


def test_stale_file_falls_back_with_log() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    refresh_planet_demand(live, trips=[], now=now)
    planet = live.planet(PLANET)
    assert planet is not None
    planet.build_queue = [{"id": 1, "to": 12, "end": now + 600}]
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    with patch("backend.bot.game.account.demand.logger.info", side_effect=_catch):
        painted = painted_from_file_or_plan(live, who="dosył", trips=[], now=now + 1)
        painted_from_file_or_plan(live, who="dosył", trips=[], now=now + 2)
    assert painted.get("dispatch") is not None
    assert not painted.get("plan_computing")
    fallbacks = [row for row in logs if "fallback plan_account" in row]
    assert fallbacks == [], logs


def test_missing_file_does_not_recompute() -> None:
    _use_temp()
    live = store.load_account()
    from backend.bot.game.account.demand import demand_path

    path = demand_path()
    if path.is_file():
        path.unlink()
    painted = painted_from_file_or_plan(live, who="panel", trips=[], now=time.time(), include_lf=False)
    assert painted.get("plan_computing") is True, painted
    assert painted.get("planets") == {}


def test_catch_up_and_bar_do_not_stale_file() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    refresh_planet_demand(live, trips=[], now=now)
    planet = live.planet(PLANET)
    assert planet is not None
    planet.resources_at = now + 30
    planet.bar_at = now + 30
    planet.metal = int(planet.metal) + 50_000
    planet.crystal = int(planet.crystal) + 10_000
    assert demand_stale_reason(load_planet_demand(), live) == ""
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    with patch("backend.bot.game.account.demand.logger.info", side_effect=_catch):
        painted = painted_from_file_or_plan(live, who="panel", trips=[], now=now + 31)
    assert painted.get("dispatch") is not None
    assert not any("fallback plan_account" in row for row in logs), logs


def test_tick_refreshes_every_60s_without_panel_fallback() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    first = refresh_planet_demand(live, trips=[], now=now)
    data = load_planet_demand()
    data["computed_at"] = now - 61
    from backend.bot.game.account.demand import save_planet_demand

    save_planet_demand(data)
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    with patch("backend.bot.game.account.demand.logger.info", side_effect=_catch):
        painted = painted_from_file_or_plan(live, who="panel", trips=[], now=now)
    assert painted.get("dispatch") is not None
    assert not any("fallback plan_account" in row for row in logs), logs
    assert tick_planet_demand(live, now=now) is True
    second = load_planet_demand()
    assert int(second.get("ver") or 0) == int(first.get("ver") or 0) + 1
    stale = load_planet_demand()
    stale["computed_at"] = time.time() - 91
    save_planet_demand(stale)
    assert demand_stale_reason(load_planet_demand(), live) == "plik starszy niż 90 s"


def test_tick_refreshes_when_input_changes() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    first = refresh_planet_demand(live, trips=[], now=now)
    planet = live.planet(PLANET)
    assert planet is not None
    planet.build_queue = [{"id": 1, "to": 11, "end": now + 600}]
    assert tick_planet_demand(live, now=now + 2) is True
    second = load_planet_demand()
    assert int(second.get("ver") or 0) == int(first.get("ver") or 0) + 1
    assert tick_planet_demand(live, now=now + 3) is False


def _mine_planet(pid: str, *, metal: int, crystal: int, deuterium: int, crystal_lvl: int) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": pid,
        "galaxy": 1,
        "system": 7,
        "position": 6,
        "buildings": {
            "1": 31,
            "2": crystal_lvl,
            "3": 32,
            "4": 13,
            "12": 0,
            "14": 10,
            "15": 6,
            "21": 9,
            "22": 15,
            "23": 14,
            "24": 13,
        },
        "ships": {"212": 700},
        "resources": {"metal": metal, "crystal": crystal, "deuterium": deuterium, "energy": 13},
        "temperature_max": 64,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "hourly": {"metal": 0, "crystal": 0, "deuterium": 0},
        "storage": {"metal": 110_925_000, "crystal": 60_510_000, "deuterium": 33_005_000},
        "build_queue": [],
        "ship_queue": [],
    }


def test_long_mine_pack_includes_sats() -> None:
    begin_test_settings()
    now = time.time()
    body = _mine_planet("kiel", metal=1_000, crystal=1_000, deuterium=1_000, crystal_lvl=33)
    acc = Account.from_dict(
        {
            "player_name": "SatPack",
            "economy_speed": 8,
            "planets": {"kiel": body},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    planet = acc.planet("kiel")
    assert planet is not None
    cost = upgrade(2, 33, 34, robotics=10, nanite=6, speed=8)
    axis = {
        "buildings": [
            {
                "item_id": 2,
                "kind": "building",
                "from_level": 33,
                "to_level": 34,
                "metal": int(cost["metal"]),
                "crystal": int(cost["crystal"]),
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 34",
                "name": "Kopalnia kryształu",
                "step_id": "eco:2:34",
            }
        ],
        "shipyard": [
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 34,
                "metal": 0,
                "crystal": 68_000,
                "deuterium": 17_000,
                "seconds": 68,
                "start_at": None,
                "step_id": "eco:2:34",
                "for_step": "eco:2:34",
                "label": "Satelita słoneczny ×34",
            }
        ],
        "lf_buildings": [],
        "lf_research": [],
        "research": [],
    }
    packed = window_steps(axis["buildings"] + axis["shipyard"], 120 * 60)
    assert any(int(row.get("item_id") or 0) == 212 for row in packed), packed
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    steps = line.get("steps") or []
    assert len(steps) == 1, steps
    step = steps[0]
    assert int(step.get("sat_qty") or 0) == 34, step
    assert "Kopalnia kryształu 34 + Satelita słoneczny ×34" in str(step.get("label") or step.get("name") or ""), step
    assert int(line["cost"]["crystal"]) == int(cost["crystal"]) + 68_000, line
    assert int(line["cost"]["deuterium"]) == 17_000, line
    assert int(line["seconds"]) >= 120 * 60, line


def test_kielbaskowo_topup_not_storage_clip() -> None:
    begin_test_settings()
    now = time.time()
    body = _mine_planet(
        "kiel",
        metal=261_341_560,
        crystal=130_650_030,
        deuterium=3_737_267,
        crystal_lvl=33,
    )
    acc = Account.from_dict(
        {
            "player_name": "Kiel",
            "economy_speed": 8,
            "planets": {"kiel": body},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    planet = acc.planet("kiel")
    assert planet is not None
    planet.storage = {"metal": 110_925_000, "crystal": 60_510_000, "deuterium": 33_005_000}
    local = _local_at_eta(
        {"metal": planet.metal, "crystal": planet.crystal, "deuterium": planet.deuterium},
        {"metal": 0, "crystal": 0, "deuterium": 0},
        planet.storage,
        1800,
    )
    assert local["crystal"] == 130_650_030, local
    axis = {
        "buildings": [
            {
                "item_id": 2,
                "kind": "building",
                "to_level": 34,
                "metal": 261_336_857,
                "crystal": 130_668_428,
                "deuterium": 0,
                "seconds": 80_183,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "label": "Kopalnia kryształu 34",
            }
        ],
        "shipyard": [
            {
                "item_id": 212,
                "kind": "ship",
                "quantity": 34,
                "metal": 0,
                "crystal": 68_000,
                "deuterium": 17_000,
                "seconds": 68,
                "start_at": None,
            }
        ],
    }
    line = planet_demand_line(planet, axis, now, include_build=True, include_lf=False)
    lack_k = max(0, int(line["cost"]["crystal"]) - local["crystal"])
    assert lack_k < 1_000_000, (lack_k, line)
    assert lack_k != 70_000_000
    assert int(line["cost"]["crystal"]) >= 130_668_428 + 68_000, line
    assert lack_k == int(line["cost"]["crystal"]) - 130_650_030, (lack_k, line)


def test_005_topup_crystal_not_second_pack() -> None:
    begin_test_settings()
    stock = {"metal": 163_340_000, "crystal": 81_590_000, "deuterium": 3_900_000}
    caps = {"metal": 110_925_000, "crystal": 33_005_000, "deuterium": 18_005_000}
    local = _local_at_eta(stock, {"metal": 0, "crystal": 0, "deuterium": 0}, caps, 1200)
    assert local["crystal"] == 81_590_000, local
    lack = max(0, 81_667_768 - local["crystal"])
    assert 70_000 <= lack <= 90_000, lack
    clipped = min(local["crystal"], caps["crystal"])
    assert 81_667_768 - clipped > 40_000_000


def test_energy_patch_runs_when_pack_flies() -> None:
    begin_test_settings()
    folder = Path(tempfile.mkdtemp(prefix="ogame-sat-hold-"))
    path = folder / "account.json"
    now = time.time()
    body = _mine_planet("p-sat", metal=2_000_000, crystal=2_000_000, deuterium=2_000_000, crystal_lvl=20)
    body["resources"]["energy"] = -40
    acc = Account.from_dict(
        {
            "player_name": "Hold",
            "economy_speed": 1,
            "planets": {"p-sat": body},
            "pending_transports": {
                "transports": {
                    "e:fly": {
                        "key": "e:fly",
                        "planet_id": "p-sat",
                        "coords": "1:7:6",
                        "eta": now + 600,
                        "metal": 10_000_000,
                        "crystal": 5_000_000,
                        "deuterium": 0,
                    }
                },
                "needs_sync": [],
            },
        }
    )
    path.write_text(json.dumps(acc.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    planet = acc.planet("p-sat")
    assert planet is not None
    planet.energy_left = -40
    planet.temperature_max = 64
    batch = pick_visit_batch(planet, [], now=now)
    assert str(batch.get("reason") or "") == "energy_patch", batch
    assert int(batch.get("sat_qty") or 0) >= 1, batch


def test_energy_patch_runs_when_mine_not_ready() -> None:
    begin_test_settings()
    now = time.time()
    body = _mine_planet("p-wait", metal=2_000_000, crystal=2_000_000, deuterium=2_000_000, crystal_lvl=20)
    body["resources"]["energy"] = -40
    acc = Account.from_dict(
        {
            "player_name": "Wait",
            "economy_speed": 1,
            "planets": {"p-wait": body},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    planet = acc.planet("p-wait")
    assert planet is not None
    planet.energy_left = -40
    planet.temperature_max = 64
    orders = [
        {
            "item_id": 2,
            "kind": "building",
            "to_level": 21,
            "metal": 50_000_000,
            "crystal": 50_000_000,
            "deuterium": 0,
            "seconds": 8000,
            "start_at": now + 600,
            "complete_at": now + 8600,
        }
    ]
    batch = pick_visit_batch(planet, orders, now=now)
    assert str(batch.get("reason") or "") == "energy_patch", batch
    assert int(batch.get("sat_qty") or 0) >= 1, batch
    assert not (batch.get("buildings") or []), batch


def test_autobuild_sats_with_building_same_visit() -> None:
    begin_test_settings()
    now = time.time()
    cost = upgrade(2, 20, 21, robotics=10, nanite=6, speed=1)
    body = _mine_planet(
        "p-go",
        metal=int(cost["metal"]) + 10_000,
        crystal=int(cost["crystal"]) + 200_000,
        deuterium=200_000,
        crystal_lvl=20,
    )
    body["resources"]["energy"] = 40
    acc = Account.from_dict(
        {
            "player_name": "Visit",
            "economy_speed": 1,
            "planets": {"p-go": body},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    planet = acc.planet("p-go")
    assert planet is not None
    planet.energy_left = 40
    orders = [
        {
            "item_id": 2,
            "kind": "building",
            "to_level": 21,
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
            "quantity": 5,
            "metal": 0,
            "crystal": 10_000,
            "deuterium": 2_500,
            "seconds": 20,
            "start_at": now,
            "complete_at": now + 20,
        },
    ]
    batch = pick_visit_batch(planet, orders, now=now)
    assert batch.get("ok") is True, batch
    from backend.bot.game.account.eco_energy import eco_sats_needed

    expect = eco_sats_needed(planet, batch.get("buildings") or orders[:1])
    assert int(batch.get("sat_qty") or 0) == expect, (batch, expect)
    built = batch.get("buildings") or []
    assert built and int(built[0].get("item_id") or 0) == 2, batch


def main() -> None:
    test_file_writes_atomic_with_computed_at_ver()
    test_file_matches_plan_account()
    test_dispatch_reads_file()
    test_stale_file_falls_back_with_log()
    test_missing_file_does_not_recompute()
    test_catch_up_and_bar_do_not_stale_file()
    test_tick_refreshes_every_60s_without_panel_fallback()
    test_tick_refreshes_when_input_changes()
    test_long_mine_pack_includes_sats()
    test_kielbaskowo_topup_not_storage_clip()
    test_005_topup_crystal_not_second_pack()
    test_energy_patch_runs_when_pack_flies()
    test_energy_patch_runs_when_mine_not_ready()
    test_autobuild_sats_with_building_same_visit()
    print("OK: planet_demand.json atomowo, dosył z pliku, bez fallbacku, zgodność z plan_account")


if __name__ == "__main__":
    main()
