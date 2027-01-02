"""Lab: linia badań i linia budowy osobno, nawet gdy obie kolejki wolne."""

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
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import blank_cycle_state
from backend.bot.game.fleet.tick import _merge_same_dest_lines
from backend.bot.game.fleet_watch import store as fleet_store
from backend.web.tab_payloads import dispatch_groups

HUB = "moon-hub"
PLANET_HUB = "p-hub"
LAB = "004"
MINE = "006"


def _planet(pid: str, name: str, pos: int, *, metal: int, crystal: int, deuterium: int, lab: int, goals: list) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": 3,
        "system": 99,
        "position": pos,
        "buildings": {
            "1": 20,
            "2": 18,
            "3": 16,
            "4": 22,
            "12": 6,
            "14": 10,
            "15": 7 if pid == LAB else 2,
            "21": 8,
            "22": 16,
            "23": 16,
            "24": 14,
            "31": lab,
        },
        "ships": {"212": 20},
        "resources": {"metal": metal, "crystal": crystal, "deuterium": deuterium, "energy": 800},
        "temperature_max": 25,
        "resources_at": now,
        "bar_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals,
        "build_queue": [],
        "ship_queue": [],
    }


def _account(*, hub_crystal: int, hub_metal: int = 80_000_000) -> dict:
    now = time.time()
    state = blank_cycle_state()
    state["phase"] = "landed"
    state["standing_id"] = HUB
    state["dest_id"] = HUB
    state["window_open"] = True
    state["ships_confirmed"] = True
    return {
        "player_name": "LabLines",
        "player_class": "none",
        "economy_speed": 1,
        "universe": {"research_speed": 1},
        "researches": {"110": 14, "113": 8, "114": 8},
        "research_plan": [{"id": 110, "kind": "one", "to": 15}],
        "research_queue": [],
        "research_scanned_at": now,
        "planets": {
            PLANET_HUB: _planet(
                PLANET_HUB, "002", 8, metal=1_000_000, crystal=800_000, deuterium=400_000, lab=1, goals=[]
            ),
            LAB: _planet(
                LAB,
                "004",
                9,
                metal=1_000,
                crystal=1_000,
                deuterium=0,
                lab=12,
                goals=[{"id": 15, "to": 8}],
            ),
            MINE: _planet(
                MINE,
                "006",
                10,
                metal=1_000,
                crystal=1_000,
                deuterium=0,
                lab=1,
                goals=[{"id": 1, "to": 21}],
            ),
        },
        "moons": {
            HUB: {
                "id": HUB,
                "planet_id": HUB,
                "name": "002",
                "coords": "3:99:8",
                "parent_planet_id": PLANET_HUB,
                "metal": hub_metal,
                "crystal": hub_crystal,
                "deuterium": 40_000_000,
                "ships": {"202": 20000, "203": 20000},
                "scanned_at": now,
                "ships_at": now,
                "at": now,
            }
        },
        "active_hub_id": HUB,
        "continuous_fs_state": state,
        "pending_transports": {"transports": {}, "needs_sync": []},
    }


def _use_temp(raw: dict) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-lab-lines-"))
    path = folder / "account.json"
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
    store.reset_account_memory()
    live = store.load_account()
    cont_fs._ram_state = dict(live.continuous_fs_state or raw.get("continuous_fs_state") or {})
    return folder


def _enable() -> None:
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB
    settings.dispatch_enabled = True
    settings.autobuild_enabled = True
    settings.expedition_enabled = False
    settings.research_lab_planet_id = LAB
    settings.research_hub_enabled = True
    settings.autoresearch_enabled = True
    settings.auto_research_enabled = False
    settings.dispatch_reserve_metal = 0
    settings.dispatch_reserve_crystal = 0
    settings.dispatch_reserve_deuterium = 0
    settings.lf_build_enabled = False


def _cards(painted: dict, pid: str) -> list[dict]:
    row = dict((painted.get("dispatch") or {}).get(pid) or {})
    out = [row] if row else []
    follow = row.get("followup")
    if isinstance(follow, dict):
        out.append(follow)
    return out


def _research_and_build(cards: list[dict]) -> tuple[dict, dict]:
    research = next((row for row in cards if str(row.get("pack_kind") or "") == "research"), {})
    build = next((row for row in cards if str(row.get("pack_kind") or "") in ("build", "lf")), {})
    return research, build


def test_hub_covers_research_not_build() -> None:
    begin_test_settings()
    _enable()
    folder = _use_temp(_account(hub_crystal=12_000_000))
    live = store.load_account()
    painted = plan_account(live, trips=[], now=time.time())
    cards = _cards(painted, LAB)
    research, build = _research_and_build(cards)
    assert research, cards
    assert build, cards
    assert str(research.get("pack_kind") or "") != "both", research
    assert str(build.get("pack_kind") or "") != "both", build
    for order in build.get("orders") or []:
        assert str(order.get("queue") or "") != "research", order
    assert research.get("can_send") is True, research
    assert str(build.get("skip_code") or "") == "pula", build
    assert "runtime" not in str(folder)
    groups = dispatch_groups(live, {"rows": cards}, painted, now=time.time())
    going = (groups.get("planned") or []) + (groups.get("flying") or [])
    uncovered = groups.get("uncovered") or []
    assert any(row.get("research") for row in going), groups
    assert any(str(row.get("planet_id") or "") == LAB and not row.get("research") for row in uncovered), groups


def test_hub_covers_both_lines() -> None:
    begin_test_settings()
    _enable()
    folder = _use_temp(_account(hub_crystal=200_000_000, hub_metal=250_000_000))
    live = store.load_account()
    painted = plan_account(live, trips=[], now=time.time())
    cards = _cards(painted, LAB)
    research, build = _research_and_build(cards)
    assert research.get("can_send") is True, research
    assert build.get("can_send") is True, build
    merged = _merge_same_dest_lines([research, build])
    assert len(merged) == 1, merged
    total = int(merged[0].get("metal") or 0) + int(merged[0].get("crystal") or 0)
    assert total > int(research.get("crystal") or 0), merged
    assert "runtime" not in str(folder)


def test_panel_dispatch_table_markup() -> None:
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "frontend" / "js" / "panel.js").read_text(encoding="utf-8")
    assert "W hubie" not in html
    assert "dispatch-hub-stock" not in html
    assert "Na co (krok)" in js
    assert "DOSYŁ · leci" not in js
    assert "dispatch-chip-research" in js
    assert "Doleciały" in js


def main() -> None:
    test_hub_covers_research_not_build()
    test_hub_covers_both_lines()
    test_panel_dispatch_table_markup()
    print("OK: lab linie badań/budowy osobno, hub pokrywa badanie albo obie")


if __name__ == "__main__":
    main()
