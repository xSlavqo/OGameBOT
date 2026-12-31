"""Jedna oś planety, kolejki, magazyn 24 h, linia 120 min, dosył w całości."""

from __future__ import annotations

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.core.state.settings import settings
from backend.bot.game.account.axis import simulate_planet_axis
from backend.bot.game.account.demand import planet_demand_line, window_steps
from backend.bot.game.account.hub_queue import apply_queue
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.account.planner import plan_orders
from backend.bot.game.account.schedule import schedule_scheme
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.production import storage_capacity

LAB = 31
MAG_M = 22
MAG_K = 23


def _account(planets: dict, **extra) -> Account:
    body = {
        "player_name": "AxisTest",
        "economy_speed": 1,
        "research_plan": extra.pop("research_plan", []),
        "researches": extra.pop("researches", {}),
        "planets": planets,
        "pending_transports": {"transports": {}, "needs_sync": []},
    }
    body.update(extra)
    return Account.from_dict(body)


def _planet_body(
    pid: str,
    *,
    buildings: dict,
    metal: int,
    crystal: int,
    deuterium: int,
    goals: list | None = None,
    **extra,
) -> dict:
    now = time.time()
    body = {
        "id": pid,
        "name": pid,
        "galaxy": 1,
        "system": 2,
        "position": 8,
        "buildings": buildings,
        "ships": {"212": 20},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": extra.pop("energy", 50_000),
        },
        "temperature_max": 40,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals or [],
        "build_queue": [],
        "ship_queue": [],
    }
    body.update(extra)
    return body


def _lf_planet(pid: str, *, metal: int, crystal: int, deuterium: int, research: bool = False) -> dict:
    extra = {
        "lf_race": "humans",
        "lf_buildings": {"11101": 0, "11102": 0, "11103": 5 if research else 0},
        "lf_target_tier": "start",
        "lf_autobuild": True,
        "lf_technologies": {
            "1": {"slot": 1, "state": "selected", "tech_id": 11201, "level": 0, "race": "humans"}
        }
        if research
        else {},
        "lf_auto_research_target": 3 if research else 0,
        "position": 7 if pid == "lab" else 8,
    }
    return _planet_body(
        pid,
        buildings={
            "1": 16,
            "2": 14,
            "3": 12,
            "4": 18,
            "12": 0,
            "14": 6,
            "15": 2,
            "21": 4,
            "22": 12,
            "23": 12,
            "24": 11,
            "31": 10,
        },
        metal=metal,
        crystal=crystal,
        deuterium=deuterium,
        goals=[{"id": 1, "to": 17, "name": "Kopalnia metalu"}],
        **extra,
    )


def test_one_axis_first_come() -> None:
    """Tańszy kandydat zbiera pierwszy i zabiera kupkę; droższy czeka."""
    begin_test_settings()
    settings.lf_build_enabled = True
    now = 1_700_000_000.0
    acc = _account({"p1": _lf_planet("p1", metal=1100, crystal=450, deuterium=0)})
    planet = acc.planet("p1")
    planet.hourly = {"metal": 3600, "crystal": 3600, "deuterium": 0}
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    eco = [
        {
            "item_id": 1,
            "kind": "building",
            "from_level": 16,
            "to_level": 17,
            "quantity": 1,
            "metal": 20_000,
            "crystal": 10_000,
            "deuterium": 0,
            "seconds": 600,
            "start_at": now,
            "complete_at": now + 600,
            "why": "roi",
            "name": "Kopalnia metalu",
            "energy": 0,
        }
    ]
    axis = simulate_planet_axis(planet, now, eco_orders=eco, include_lf=True)
    assert axis["lf_buildings"], axis
    assert axis["buildings"], axis
    t_lf = float(axis["lf_buildings"][0]["start_at"])
    t_eco = float(axis["buildings"][0]["start_at"])
    assert t_lf <= t_eco + 1e-6, (t_lf, t_eco)
    assert t_eco > now + 1.0, t_eco


def test_research_only_on_lab_planet() -> None:
    begin_test_settings()
    settings.autoresearch_enabled = True
    settings.research_lab_planet_id = "lab"
    settings.auto_research_enabled = False
    lab = _planet_body(
        "lab",
        buildings={
            "1": 16,
            "2": 14,
            "3": 12,
            "4": 18,
            "14": 6,
            "15": 2,
            "21": 4,
            "22": 12,
            "23": 12,
            "24": 11,
            "31": 10,
        },
        metal=5_000_000,
        crystal=5_000_000,
        deuterium=5_000_000,
        goals=[{"id": 1, "to": 17}],
        position=7,
    )
    other = dict(lab)
    other["id"] = "col"
    other["name"] = "col"
    other["position"] = 8
    acc = _account(
        {"lab": lab, "col": other},
        research_plan=[{"id": 113, "kind": "one", "to": 1}],
        researches={"113": 0},
    )
    now = time.time()
    axis_lab = simulate_planet_axis(acc.planet("lab"), now, eco_orders=None, include_lf=False)
    axis_col = simulate_planet_axis(acc.planet("col"), now, eco_orders=None, include_lf=False)
    assert axis_lab.get("research"), axis_lab
    assert axis_col.get("research") == [], axis_col
    line_lab = planet_demand_line(
        acc.planet("lab"), axis_lab, now, include_build=True, include_lf=False, include_research=True
    )
    line_col = planet_demand_line(
        acc.planet("col"), axis_col, now, include_build=True, include_lf=False, include_research=True
    )
    queues_lab = {str(s.get("queue") or "") for s in line_lab["steps"]}
    queues_col = {str(s.get("queue") or "") for s in line_col["steps"]}
    assert "research" in queues_lab, line_lab
    assert "research" not in queues_col, line_col


def test_lf_research_on_every_planet() -> None:
    begin_test_settings()
    settings.lf_build_enabled = True
    now = time.time()
    a = _lf_planet("a", metal=5_000_000, crystal=5_000_000, deuterium=5_000_000, research=True)
    b = _lf_planet("b", metal=5_000_000, crystal=5_000_000, deuterium=5_000_000, research=True)
    b["position"] = 9
    acc = _account({"a": a, "b": b})
    axis_a = simulate_planet_axis(acc.planet("a"), now, eco_orders=None, include_lf=True)
    axis_b = simulate_planet_axis(acc.planet("b"), now, eco_orders=None, include_lf=True)
    assert axis_a.get("lf_research"), axis_a
    assert axis_b.get("lf_research"), axis_b


def test_always_at_least_one_building() -> None:
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=1.0)
    acc = _account(
        {
            "p1": _planet_body(
                "p1",
                buildings={
                    "1": 24,
                    "2": 25,
                    "3": 24,
                    "4": 20,
                    "14": 10,
                    "15": 6,
                    "21": 4,
                    "22": 15,
                    "23": 13,
                    "24": 14,
                    "31": 17,
                },
                metal=0,
                crystal=0,
                deuterium=0,
                goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
            )
        }
    )
    planet = acc.planet("p1")
    orders = plan_orders(planet, time.time())
    buildings = [row for row in orders if str(row.get("kind") or "building") != "ship"]
    assert buildings, orders
    assert int(cost["crystal"]) > int(planet.storage["crystal"])


def test_storage_only_below_24h() -> None:
    begin_test_settings()
    acc = _account(
        {
            "hours": _planet_body(
                "hours",
                buildings={
                    "1": 24,
                    "2": 20,
                    "3": 18,
                    "4": 20,
                    "14": 8,
                    "15": 2,
                    "21": 4,
                    "22": 4,
                    "23": 12,
                    "24": 12,
                    "31": 8,
                },
                metal=50_000,
                crystal=20_000,
                deuterium=10_000,
                goals=[{"id": 1, "to": 25, "name": "Kopalnia metalu"}],
                energy=200,
            )
        }
    )
    planet = acc.planet("hours")
    cap_m = int(planet.storage["metal"])
    rate_m = int((planet.hourly or {}).get("metal") or 0)
    assert cap_m < 24 * rate_m, (cap_m, rate_m)
    orders = plan_orders(planet, time.time(), hub_fed=True)
    assert any(
        int(row.get("item_id") or 0) == MAG_M and int(row.get("to_level") or 0) == 5 for row in orders
    ), orders[:8]


def test_step_over_storage_waits_for_dispatch() -> None:
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=1.0)
    acc = _account(
        {
            "over": _planet_body(
                "over",
                buildings={
                    "1": 24,
                    "2": 25,
                    "3": 24,
                    "4": 20,
                    "14": 10,
                    "15": 6,
                    "21": 4,
                    "22": 15,
                    "23": 13,
                    "24": 14,
                    "31": 17,
                },
                metal=int(cost["metal"]),
                crystal=min(int(cost["crystal"]) - 1, storage_capacity(13) - 1),
                deuterium=int(cost["deuterium"]),
                goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
            )
        }
    )
    planet = acc.planet("over")
    assert int(cost["crystal"]) > int(planet.storage["crystal"])
    orders = plan_orders(planet, time.time(), hub_fed=False)
    assert not any(int(row.get("item_id") or 0) == MAG_K for row in orders), orders[:8]
    lab = [
        row
        for row in orders
        if int(row.get("item_id") or 0) == LAB and int(row.get("to_level") or 0) == 18
    ]
    assert lab, orders[:8]
    assert str(lab[0].get("status") or lab[0].get("wait_for") or "") == "czeka na dosył", lab[0]


def test_demand_line_120_stock_once() -> None:
    begin_test_settings()
    now = time.time()
    acc = _account(
        {
            "p1": _planet_body(
                "p1",
                buildings={
                    "1": 10,
                    "2": 10,
                    "3": 8,
                    "4": 12,
                    "14": 5,
                    "21": 4,
                    "22": 10,
                    "23": 10,
                    "24": 9,
                    "31": 8,
                },
                metal=5_000,
                crystal=3_000,
                deuterium=1_000,
                goals=[{"id": 1, "to": 12}],
            )
        }
    )
    planet = acc.planet("p1")
    planet.hourly = {"metal": 0, "crystal": 0, "deuterium": 0}
    axis = {
        "buildings": [
            {
                "item_id": 1,
                "to_level": 11,
                "metal": 8_000,
                "crystal": 2_000,
                "deuterium": 0,
                "seconds": 40 * 60,
                "start_at": now,
                "kind": "building",
                "queue": "buildings",
                "label": "Kopalnia metalu 11",
            },
            {
                "item_id": 1,
                "to_level": 12,
                "metal": 8_000,
                "crystal": 2_000,
                "deuterium": 0,
                "seconds": 50 * 60,
                "start_at": now + 40 * 60,
                "kind": "building",
                "queue": "buildings",
                "label": "Kopalnia metalu 12",
            },
            {
                "item_id": 1,
                "to_level": 13,
                "metal": 8_000,
                "crystal": 2_000,
                "deuterium": 0,
                "seconds": 50 * 60,
                "start_at": now + 90 * 60,
                "kind": "building",
                "queue": "buildings",
                "label": "Kopalnia metalu 13",
            },
        ],
        "shipyard": [],
        "lf_buildings": [
            {
                "tech_id": 11102,
                "item_id": 11102,
                "metal": 4_000,
                "crystal": 1_000,
                "deuterium": 0,
                "seconds": 130 * 60,
                "start_at": now,
                "kind": "lf_building",
                "queue": "lf_buildings",
                "label": "Farma 1",
            }
        ],
        "lf_research": [],
        "research": [],
    }
    eco_win = window_steps(axis["buildings"], 120 * 60)
    assert len(eco_win) == 3, eco_win
    lf_win = window_steps(axis["lf_buildings"], 120 * 60)
    assert len(lf_win) == 1, lf_win
    line = planet_demand_line(
        planet, axis, now, include_build=True, include_lf=True, include_research=False
    )
    # Suma kosztów 3×(8k/2k) + 4k/1k = 28k / 7k. Zapas 5k/3k raz.
    assert int(line["cost"]["metal"]) == 28_000, line
    assert int(line["cost"]["crystal"]) == 7_000, line
    assert int(line["send"]["metal"]) == 23_000, line
    assert int(line["send"]["crystal"]) == 4_000, line


def test_pay_line_only_in_full() -> None:
    begin_test_settings()
    acc = _account(
        {
            "hub": _planet_body(
                "hub",
                buildings={"1": 10, "2": 8, "3": 6, "4": 8, "21": 4, "22": 8, "23": 8, "24": 7},
                metal=10_000,
                crystal=10_000,
                deuterium=10_000,
            ),
            "col": _planet_body(
                "col",
                buildings={"1": 10, "2": 8, "3": 6, "4": 8, "21": 4, "22": 8, "23": 8, "24": 7},
                metal=0,
                crystal=0,
                deuterium=0,
            ),
        }
    )
    hub = type("Hub", (), {"id": "hub", "is_moon": False, "planet_id": "hub", "name": "Hub"})()
    row = {
        "planet_id": "col",
        "name": "col",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "priority": "sredni",
        "send_at": time.time(),
        "metal": 20_000,
        "crystal": 0,
        "deuterium": 0,
        "orders": [
            {"item_id": 1, "to_level": 11, "metal": 12_000, "crystal": 0, "deuterium": 0, "seconds": 600, "role": "eco"},
            {"item_id": 1, "to_level": 12, "metal": 8_000, "crystal": 0, "deuterium": 0, "seconds": 600, "role": "eco"},
        ],
        "n": 2,
    }
    apply_queue(acc, [row], hub)
    assert row["can_send"] is False, row
    assert str(row.get("skip_code") or "") == "pula", row
    # Linia zostaje w całości — bez ucięcia do tego, na co stać hub.
    assert int(row["metal"]) == 20_000, row
    assert int(row["n"]) == 2, row


def test_park_eco_lf_still_starts() -> None:
    """K33 za drogi parkuje tylko budowę; FŻ startuje na tej samej osi."""
    begin_test_settings()
    settings.lf_build_enabled = True
    settings.axis_wait_dosyl_h = 48
    now = 1_700_000_000.0
    body = _lf_planet("p1", metal=50_000, crystal=50_000, deuterium=10_000)
    body["buildings"]["2"] = 32
    body["build_goals"] = [{"id": 2, "to": 33, "name": "Kopalnia kryształu"}]
    acc = _account({"p1": body})
    planet = acc.planet("p1")
    planet.storage = {"metal": 20_000_000, "crystal": 20_000_000, "deuterium": 5_000_000}
    axis = simulate_planet_axis(planet, now, eco_orders=None, include_lf=True)
    assert axis["buildings"], axis
    eco = axis["buildings"][0]
    assert int(eco.get("item_id") or 0) == 2, eco
    assert int(eco.get("to_level") or 0) == 33, eco
    assert eco.get("start_at") is None, eco
    assert str(eco.get("wait_for") or eco.get("status") or "") == "czeka na dosył", eco
    assert axis["lf_buildings"], axis
    assert axis["lf_buildings"][0].get("start_at") is not None, axis["lf_buildings"][0]


def test_park_when_gather_over_48h() -> None:
    """Krok mieści się w magazynie, ale zbieranie > 48 h → czeka na dosył i brakuje."""
    begin_test_settings()
    settings.axis_wait_dosyl_h = 48
    settings.autoresearch_enabled = True
    settings.research_lab_planet_id = "slow"
    now = 1_700_000_000.0
    acc = _account(
        {
            "slow": _planet_body(
                "slow",
                buildings={"1": 10, "2": 8, "3": 6, "4": 10, "14": 4, "21": 4, "22": 10, "23": 10, "24": 8},
                metal=0,
                crystal=0,
                deuterium=0,
            )
        }
    )
    planet = acc.planet("slow")
    planet.hourly = {"metal": 1000, "crystal": 0, "deuterium": 0}
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    eco = [
        {
            "item_id": 1,
            "kind": "building",
            "from_level": 10,
            "to_level": 11,
            "quantity": 1,
            "metal": 200_000,
            "crystal": 0,
            "deuterium": 0,
            "seconds": 600,
            "name": "Kopalnia metalu",
            "energy": 0,
        }
    ]
    axis = simulate_planet_axis(
        planet, now, eco_orders=eco, include_lf=False, include_research=True
    )
    row = axis["buildings"][0]
    assert row.get("start_at") is None, row
    assert str(row.get("wait_for") or "") == "czeka na dosył", row
    assert int(row.get("lack_metal") or 0) == 200_000, row
    assert int(row.get("lack_crystal") or 0) == 0, row


def test_gather_within_48h_starts() -> None:
    """Krok, na który planeta uzbiera w ≤ 48 h, dostaje zwykły start."""
    begin_test_settings()
    settings.axis_wait_dosyl_h = 48
    settings.autoresearch_enabled = True
    settings.research_lab_planet_id = "fast"
    now = 1_700_000_000.0
    acc = _account(
        {
            "fast": _planet_body(
                "fast",
                buildings={"1": 10, "2": 8, "3": 6, "4": 10, "14": 4, "21": 4, "22": 10, "23": 10, "24": 8},
                metal=0,
                crystal=0,
                deuterium=0,
            )
        }
    )
    planet = acc.planet("fast")
    planet.hourly = {"metal": 3600, "crystal": 0, "deuterium": 0}
    planet.storage = {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000}
    eco = [
        {
            "item_id": 1,
            "kind": "building",
            "from_level": 10,
            "to_level": 11,
            "quantity": 1,
            "metal": 10_000,
            "crystal": 0,
            "deuterium": 0,
            "seconds": 600,
            "name": "Kopalnia metalu",
            "energy": 0,
        }
    ]
    axis = simulate_planet_axis(
        planet, now, eco_orders=eco, include_lf=False, include_research=True
    )
    row = axis["buildings"][0]
    assert row.get("start_at") is not None, row
    assert float(row["start_at"]) <= now + 48 * 3600, row
    assert str(row.get("wait_for") or "") != "czeka na dosył", row


def test_demand_fills_waiting_short_queue() -> None:
    """Czekający krok 40 min dobiera następne, aż linia ma ≥ 120 min."""
    begin_test_settings()
    now = 1_700_000_000.0
    acc = _account(
        {
            "p1": _planet_body(
                "p1",
                buildings={
                    "1": 10,
                    "2": 10,
                    "3": 8,
                    "4": 12,
                    "14": 5,
                    "21": 4,
                    "22": 10,
                    "23": 10,
                    "24": 9,
                    "31": 8,
                },
                metal=1_000,
                crystal=1_000,
                deuterium=0,
                goals=[{"id": 1, "to": 14}],
            )
        }
    )
    planet = acc.planet("p1")
    axis = {
        "buildings": [
            {
                "item_id": 1,
                "to_level": 11,
                "metal": 8_000,
                "crystal": 2_000,
                "deuterium": 0,
                "seconds": 40 * 60,
                "start_at": None,
                "wait_for": "czeka na dosył",
                "kind": "building",
                "queue": "buildings",
                "label": "Kopalnia metalu 11",
            }
        ],
        "shipyard": [],
        "lf_buildings": [],
        "lf_research": [],
        "research": [],
    }
    line = planet_demand_line(
        planet, axis, now, include_build=True, include_lf=False, include_research=False
    )
    assert int(line["seconds"]) >= 120 * 60, line
    assert int(line["n"]) >= 2, line
    assert int(line["steps"][0]["seconds"]) == 40 * 60, line["steps"][0]


def test_plan_no_duplicate_no_epoch() -> None:
    """Plan ma jeden wiersz z pełną nazwą; start czekającego kroku to None, nie 0."""
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=1.0)
    acc = _account(
        {
            "over": _planet_body(
                "over",
                buildings={
                    "1": 24,
                    "2": 25,
                    "3": 24,
                    "4": 20,
                    "14": 10,
                    "15": 6,
                    "21": 4,
                    "22": 15,
                    "23": 13,
                    "24": 14,
                    "31": 17,
                },
                metal=int(cost["metal"]),
                crystal=min(int(cost["crystal"]) - 1, storage_capacity(13) - 1),
                deuterium=int(cost["deuterium"]),
                goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
            )
        }
    )
    planet = acc.planet("over")
    plan = schedule_scheme(planet, now=1_700_000_000.0, include_lf=False)
    orders = [row for row in (plan.get("orders") or []) if not row.get("paid")]
    labs = [
        row
        for row in orders
        if int(row.get("item_id") or 0) == LAB and int(row.get("to_level") or 0) == 18
    ]
    assert len(labs) == 1, orders
    assert str(labs[0].get("label") or "") == "Laboratorium badawcze 18", labs[0]
    assert labs[0].get("start_at") is None, labs[0]
    assert labs[0].get("complete_at") is None, labs[0]
    assert labs[0].get("start_at") != 0
    shorts = [str(row.get("label") or "") for row in orders]
    assert "Lab18" not in shorts and "b3118" not in shorts, shorts


def main() -> None:
    test_one_axis_first_come()
    test_research_only_on_lab_planet()
    test_lf_research_on_every_planet()
    test_always_at_least_one_building()
    test_storage_only_below_24h()
    test_step_over_storage_waits_for_dispatch()
    test_demand_line_120_stock_once()
    test_pay_line_only_in_full()
    test_park_eco_lf_still_starts()
    test_park_when_gather_over_48h()
    test_gather_within_48h_starts()
    test_demand_fills_waiting_short_queue()
    test_plan_no_duplicate_no_epoch()
    print("OK: jedna oś, kolejki, 24 h mag, 48 h dosył, linia 120 min, dosył w całości")


if __name__ == "__main__":
    main()
