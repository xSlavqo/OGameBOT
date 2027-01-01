"""Krok 4: grupy dosyłu, bez pokrycia, nazwy (k), zbiórka na aktualny cel FS."""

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
from backend.bot.game.account.hub_queue import apply_queue, coverage_why
from backend.bot.game.account.model import Account
from backend.bot.game.account.place_names import moon_label
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet.continuous_fs import blank_cycle_state
from backend.bot.game.fleet.fs_gather import _lead_targets
from backend.bot.game.fleet.fs_gather_send import wait_fs_reason
from backend.web.tab_payloads import dispatch_groups

HUB = "hub"
P004 = "004"
P006 = "006"
P005 = "005"
EXPO = "moon-expo"
PARTNER = "moon-partner"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _account() -> Account:
    now = time.time()
    return Account.from_dict(
        {
            "player_name": "Krok4",
            "planets": {
                HUB: {
                    "id": HUB,
                    "name": "002",
                    "galaxy": 3,
                    "system": 100,
                    "position": 8,
                    "buildings": {"1": 20, "2": 18, "3": 16, "21": 8, "22": 8},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "ships": {"203": 80},
                    "temperature_max": 20,
                    "resources_at": now,
                },
                P004: {
                    "id": P004,
                    "name": "004",
                    "galaxy": 3,
                    "system": 99,
                    "position": 8,
                    "buildings": {"1": 20, "2": 18, "3": 16, "31": 12},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "temperature_max": 20,
                    "resources_at": now,
                },
                P005: {
                    "id": P005,
                    "name": "005",
                    "galaxy": 3,
                    "system": 100,
                    "position": 10,
                    "buildings": {"1": 20, "2": 18, "3": 16},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "temperature_max": 20,
                    "resources_at": now,
                },
                P006: {
                    "id": P006,
                    "name": "006",
                    "galaxy": 3,
                    "system": 100,
                    "position": 11,
                    "buildings": {"1": 20, "2": 18, "3": 16},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "temperature_max": 20,
                    "resources_at": now,
                },
            },
            "moons": {
                HUB: {
                    "id": HUB,
                    "planet_id": HUB,
                    "name": "002",
                    "coords": "3:100:8",
                    "parent_planet_id": HUB,
                    "metal": 50_000_000,
                    "crystal": 10_900_000,
                    "deuterium": 20_000_000,
                    "ships": {"202": 4000, "203": 4000},
                    "scanned_at": now,
                    "ships_at": now,
                },
                EXPO: {
                    "id": EXPO,
                    "planet_id": EXPO,
                    "name": "002",
                    "coords": "3:100:8",
                    "parent_planet_id": HUB,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 1_000_000,
                    "ships": {"203": 10},
                    "scanned_at": now,
                    "ships_at": now,
                },
                PARTNER: {
                    "id": PARTNER,
                    "planet_id": PARTNER,
                    "name": "005",
                    "coords": "3:100:10",
                    "parent_planet_id": P005,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 800_000,
                    "ships": {"203": 12},
                    "scanned_at": now,
                    "ships_at": now,
                },
            },
            "active_hub_id": HUB,
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-krok4-"))
    path = folder / "account.json"
    acc = _account()
    _write_json(path, acc.to_dict())
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    settings.dispatch_enabled = True
    settings.dispatch_reserve_metal = 0
    settings.dispatch_reserve_crystal = 0
    settings.dispatch_reserve_deuterium = 0
    return folder


def test_dispatch_groups_by_now() -> None:
    folder = _use_temp()
    acc = store.load_account()
    send_at = 1_800_000_000.0
    eta_s = 600.0
    row = {
        "planet_id": P004,
        "name": "004",
        "next_label": "Kopalnia metalu 32",
        "hub_name": "002 (k)",
        "metal": 1_000_000,
        "crystal": 400_000,
        "deuterium": 0,
        "send_at": send_at,
        "eta_s": eta_s,
        "skip_code": "",
        "can_send": True,
        "step_start_at": send_at + eta_s + 60,
    }
    board = {"rows": [row], "hub": {}}
    painted = {"planned_arrivals": {P004: [{"at": send_at + eta_s}]}, "dispatch": {P004: row}}
    before = dispatch_groups(acc, board, painted, now=send_at - 10)
    during = dispatch_groups(acc, board, painted, now=send_at + 10)
    after = dispatch_groups(acc, board, painted, now=send_at + eta_s + 10)
    (folder / "groups.json").write_text(
        json.dumps({"before": before, "during": during, "after": after}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    assert before["planned"] and before["planned"][0]["status"] == "planowany", before
    assert during["flying"] and during["flying"][0]["status"] == "leci", during
    assert after["arrived"] and after["arrived"][0]["status"] == "doleciał", after
    assert "runtime" not in str(folder)


def test_uncovered_why_numbers() -> None:
    folder = _use_temp()
    acc = store.load_account()
    hub = type("Hub", (), {"id": HUB, "is_moon": True, "planet_id": HUB, "name": "002 (k)", "flying": False})()
    first = {
        "planet_id": P004,
        "name": "004",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "skip": "",
        "send_at": time.time(),
        "need_at": time.time(),
        "eta_s": 600,
        "metal": 1_000_000,
        "crystal": 8_000_000,
        "deuterium": 0,
        "pack_kind": "research",
        "purpose": "research",
        "orders": [{"item_id": 113, "to_level": 12}],
    }
    settings.research_hub_enabled = True
    settings.research_lab_planet_id = P004
    second = {
        "planet_id": P006,
        "name": "006",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "skip": "",
        "send_at": time.time(),
        "need_at": time.time() + 10,
        "eta_s": 600,
        "metal": 1_000_000,
        "crystal": 34_700_000,
        "deuterium": 0,
        "pack_kind": "build",
        "orders": [{"item_id": 1, "to_level": 21}],
    }
    apply_queue(acc, [first, second], hub)
    why = str(second.get("coverage_why") or "")
    (folder / "uncovered.json").write_text(json.dumps({"second": second, "why": why}, ensure_ascii=False, indent=2), encoding="utf-8")
    assert second.get("skip_code") == "pula", second
    assert "kryształu" in why, why
    assert "34,7M" in why or "34.7M" in why or "34700000" in why or "34,7" in why, why
    assert "004" in why, why
    groups = dispatch_groups(
        acc,
        {"rows": [first, second]},
        {"dispatch": {P004: first, P006: second}, "planned_arrivals": {P004: [{}]}},
        now=time.time(),
    )
    assert groups["uncovered"], groups
    assert groups["uncovered"][0]["why"] == why or "kryształu" in groups["uncovered"][0]["why"]
    pool = {"metal": 10, "crystal": 10_900_000, "deuterium": 0}
    text = coverage_why({"metal": 0, "crystal": 34_700_000, "deuterium": 0}, pool, first_names=["004", "006"])
    assert "brak kryształu w hubie" in text, text
    assert "najpierw 004, 006" in text, text
    assert "runtime" not in str(folder)


def test_moon_names_have_k() -> None:
    folder = _use_temp()
    acc = store.load_account()
    expo = acc.moon(EXPO)
    partner = acc.moon(PARTNER)
    assert moon_label(acc, expo) == "002 (k)"
    assert moon_label(acc, partner) == "005 (k)"
    from backend.bot.game.expeditions.need import refresh_expo_need

    settings.expedition_home_planet_id = EXPO
    settings.continuous_fs_expo_moon_id = EXPO
    data = refresh_expo_need(acc, now=time.time())
    (folder / "expo_need.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    assert data.get("moon_name") == "002 (k)", data.get("moon_name")
    assert "runtime" not in str(folder)


def test_gather_points_at_current_fs_dest() -> None:
    folder = _use_temp()
    now = time.time()
    state = blank_cycle_state()
    state.update(
        {
            "phase": "flying",
            "standing_id": PARTNER,
            "partner_id": PARTNER,
            "dest_id": EXPO,
            "sent_dest_id": EXPO,
            "eta": now + 1800,
            "sent_at": now - 60,
            "fleet_id": "837987",
            "origin_coords": "3:100:10",
            "dest_coords": "3:100:8",
            "sent_ships": {"202": 10, "203": 20},
        }
    )

    def _put(live) -> bool:
        live.continuous_fs_state = state
        return True

    store.mutate_account(_put, save=True)
    acc = store.load_account()
    cont_fs._ram_state = dict(state)
    lead = {
        "status": "flying",
        "dest_id": EXPO,
        "eta": now + 1800,
        "ships": {"202": 10, "203": 20},
        "fleet_id": "837987",
    }
    targets = _lead_targets(acc, lead, state)
    (folder / "targets.json").write_text(json.dumps(targets, ensure_ascii=False, indent=2), encoding="utf-8")
    assert targets.get("dest_id") == EXPO, targets
    assert targets.get("dest_name") == "002 (k)", targets
    assert targets.get("next_id") == PARTNER, targets
    hop = wait_fs_reason(PARTNER, targets, can_make_hop=True, moon_name="005 (k)")
    assert hop == "", hop
    wait = wait_fs_reason(EXPO, targets, can_make_hop=False, moon_name="002 (k)")
    assert "002 (k)" in wait, wait
    assert "005 (k)" not in wait, wait
    assert "runtime" not in str(folder)


def test_no_planet_demand_fallback() -> None:
    folder = _use_temp()
    from backend.bot.game.account.demand import demand_path, painted_from_file_or_plan

    path = demand_path()
    if path.is_file():
        path.unlink()
    painted = painted_from_file_or_plan(store.load_account(), who="panel", include_lf=False)
    (folder / "painted.json").write_text(json.dumps(painted, ensure_ascii=False, indent=2), encoding="utf-8")
    assert painted.get("plan_computing") is True, painted
    src = (ROOT / "backend/bot/game/account/demand.py").read_text(encoding="utf-8")
    assert "fallback plan_account" not in src
    assert "runtime" not in str(folder)
    gather.reset_gather_memory()


if __name__ == "__main__":
    test_dispatch_groups_by_now()
    test_uncovered_why_numbers()
    test_moon_names_have_k()
    test_gather_points_at_current_fs_dest()
    test_no_planet_demand_fallback()
    print("test_panel_krok4: OK")
