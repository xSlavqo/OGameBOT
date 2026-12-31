"""Regresja dubla 003/004: Lab 17 rusza w grze, dispatch nie wysyła drugiej paczki."""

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

from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.account.supplies import apply_buildings_scan
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
COL_ID = "col-003"
LAB_ID = 31
LAB_TO = 17
_HUB_PATCH: list[tuple[object, str, object]] = []


def _planet(pid: str, name: str, g: int, s: int, p: int, *, metal: int, crystal: int, deuterium: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {
            "1": 20,
            "2": 18,
            "3": 16,
            "4": 20,
            "12": 8,
            "14": 10,
            "15": 4,
            "21": 8,
            "22": 12,
            "23": 12,
            "24": 12,
            "31": 16,
        },
        "ships": {"203": 80, "212": 20} if pid == HUB_ID else {"212": 10},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": 200,
        },
        "temperature_max": 25,
        "resources_at": time.time(),
        "build_goals": [{"id": LAB_ID, "to": 18}] if pid == COL_ID else [],
    }


def _account(*, queue: list[dict], metal: int, crystal: int, deuterium: int) -> Account:
    now = time.time()
    body = {
        "player_name": "Tester",
        "player_class": "none",
        "research_plan": [],
        "economy_speed": 1,
        "researches": {"108": 16, "113": 12, "114": 10, "115": 8, "117": 8, "118": 8},
        "planets": {
            HUB_ID: _planet(HUB_ID, "Hub", 1, 1, 1, metal=80_000_000, crystal=80_000_000, deuterium=40_000_000),
            COL_ID: _planet(COL_ID, "003", 3, 101, 8, metal=metal, crystal=crystal, deuterium=deuterium),
        },
        "pending_transports": {"transports": {}, "needs_sync": []},
    }
    body["planets"][COL_ID]["build_queue"] = queue
    body["planets"][COL_ID]["resources_at"] = now
    body["planets"][HUB_ID]["resources_at"] = now
    return Account.from_dict(body)


def _use_temp(account: Account) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-queue-paid-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


def _patch_hub() -> None:
    def _hid(account, _settings) -> str:
        del account, _settings
        return HUB_ID

    import backend.bot.game.account.dispatch as dispatch_mod
    import backend.bot.game.account.hub_resolve as hub_resolve
    import backend.bot.game.account.orchestrator as orch

    _restore_hub()
    for mod in (hub_resolve, dispatch_mod, orch):
        _HUB_PATCH.append((mod, "get_active_hub_id", mod.get_active_hub_id))
        mod.get_active_hub_id = _hid


def _restore_hub() -> None:
    while _HUB_PATCH:
        mod, name, original = _HUB_PATCH.pop()
        setattr(mod, name, original)


def _lab_cost(account: Account) -> dict[str, int]:
    planet = account.planet(COL_ID)
    assert planet is not None
    return planet.queued_upgrade({"id": LAB_ID, "to": LAB_TO})


def _lab_row(account: Account) -> dict:
    planet = account.planet(COL_ID)
    assert planet is not None
    for row in planet.build_queue or []:
        if int(row.get("id") or 0) == LAB_ID and int(row.get("to") or 0) == LAB_TO:
            return row
    raise AssertionError(f"brak Lab {LAB_TO} w kolejce: {planet.build_queue}")


def _dispatch_row() -> dict:
    live = store.load_account()
    planned = plan_account(live, trips=[])
    dispatch = planned.get("dispatch") or {}
    row = dispatch.get(COL_ID) or {}
    assert row, dispatch
    return row


def _assert_no_second_pack(row: dict, cost: dict[str, int]) -> None:
    sent = int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)
    # Druga pełna paczka Lab 17 to właśnie ten dubl.
    lab_pack = int(cost["metal"]) + int(cost["crystal"]) + int(cost["deuterium"])
    assert sent < lab_pack // 2, row
    assert row.get("can_send") is False, row


def test_bar_drop_after_lab_start_blocks_second_pack() -> None:
    """003/004: paczka wylądowała, Lab 17 ruszył, pasek spadł, paid było false."""
    begin_test_settings()
    seed = _account(queue=[], metal=0, crystal=0, deuterium=0)
    cost = _lab_cost(seed)
    leftover = {"metal": 3544, "crystal": 2100, "deuterium": 1800}
    landed = {
        "metal": cost["metal"] + leftover["metal"],
        "crystal": cost["crystal"] + leftover["crystal"],
        "deuterium": cost["deuterium"] + leftover["deuterium"],
    }
    account = _account(
        queue=[
            {
                "id": LAB_ID,
                "name": "Laboratorium",
                "to": LAB_TO,
                "start": 0,
                "end": 0,
                "paid": False,
            }
        ],
        metal=landed["metal"],
        crystal=landed["crystal"],
        deuterium=landed["deuterium"],
    )
    _use_temp(account)
    _patch_hub()
    try:
        store.correct_planet_stocks(
            COL_ID,
            leftover["metal"],
            leftover["crystal"],
            leftover["deuterium"],
        )
        live = store.load_account()
        row = _lab_row(live)
        assert row.get("paid") is True, row
        planet = live.planet(COL_ID)
        assert planet is not None
        unpaid = planet.unpaid_build_steps()
        assert not any(int(s.get("item_id") or 0) == LAB_ID and int(s.get("to_level") or 0) == LAB_TO for s in unpaid), unpaid
        _assert_no_second_pack(_dispatch_row(), cost)
    finally:
        _restore_hub()


def test_stale_paid_false_with_timer_is_paid() -> None:
    """Aktywny slot z timerem i paid=false i tak jest opłacony."""
    begin_test_settings()
    now = time.time()
    seed = _account(queue=[], metal=0, crystal=0, deuterium=0)
    cost = _lab_cost(seed)
    account = _account(
        queue=[
            {
                "id": LAB_ID,
                "name": "Laboratorium",
                "to": LAB_TO,
                "start": now - 30,
                "end": now + 3600,
                "paid": False,
            }
        ],
        metal=2000,
        crystal=1500,
        deuterium=800,
    )
    planet = account.planet(COL_ID)
    assert planet is not None
    assert planet.row_is_paid(planet.build_queue[0], 0, now) is True
    loaded = Account.from_dict(account.to_dict())
    loaded_row = _lab_row(loaded)
    assert loaded_row.get("paid") is True, loaded_row

    _use_temp(account)
    _patch_hub()
    try:
        live = store.load_account()
        live_row = _lab_row(live)
        # from_dict / load ustawia paid na slocie 0 z timerem.
        planet = live.planet(COL_ID)
        assert planet is not None
        planet.ensure_running_paid(now)
        assert planet.build_queue[0].get("paid") is True, live_row
        _assert_no_second_pack(_dispatch_row(), cost)
    finally:
        _restore_hub()


def test_catch_up_starts_next_queued_as_paid() -> None:
    """Poprzedni budynek schodzi, następny ma surowce → paid=True i koszt zdjęty."""
    begin_test_settings()
    now = time.time()
    seed = _account(queue=[], metal=0, crystal=0, deuterium=0)
    cost = _lab_cost(seed)
    account = _account(
        queue=[
            {
                "id": 24,
                "name": "Zbiornik deuteru",
                "to": 13,
                "start": now - 600,
                "end": now - 5,
                "paid": True,
            },
            {
                "id": LAB_ID,
                "name": "Laboratorium",
                "to": LAB_TO,
                "start": 0,
                "end": 0,
                "paid": False,
            },
        ],
        metal=cost["metal"] + 1000,
        crystal=cost["crystal"] + 1000,
        deuterium=cost["deuterium"] + 1000,
    )
    planet = account.planet(COL_ID)
    assert planet is not None
    planet.catch_up(now - 10, now)
    lab = None
    for row in planet.build_queue:
        if int(row.get("id") or 0) == LAB_ID:
            lab = row
    assert lab is not None, planet.build_queue
    assert lab.get("paid") is True, lab
    assert float(lab.get("end") or 0) > now, lab
    assert int(planet.metal) < cost["metal"], planet.metal
    assert int(planet.crystal) < cost["crystal"], planet.crystal
    assert int(planet.deuterium) < cost["deuterium"], planet.deuterium


def test_scan_saves_active_build_as_paid() -> None:
    """Skan Surowce/Stacja: aktywnie budowany slot zawsze paid=True."""
    begin_test_settings()
    now = time.time()
    account = _account(queue=[], metal=1000, crystal=800, deuterium=400)
    planet = account.planet(COL_ID)
    assert planet is not None
    apply_buildings_scan(
        planet,
        {
            "view": "facilities",
            "buildings": {"31": 16},
            "queue": [
                {
                    "id": LAB_ID,
                    "to": LAB_TO,
                    "start": now - 10,
                    "end": now + 1800,
                }
            ],
        },
        now=now,
    )
    assert planet.build_queue, planet.build_queue
    assert planet.build_queue[0].get("paid") is True, planet.build_queue[0]


def test_bar_drop_when_previous_still_marked_running() -> None:
    """Kolejka ruszyła w grze, a Account jeszcze trzyma poprzedni timer."""
    begin_test_settings()
    now = time.time()
    seed = _account(queue=[], metal=0, crystal=0, deuterium=0)
    cost = _lab_cost(seed)
    leftover = {"metal": 4000, "crystal": 3000, "deuterium": 2000}
    landed = {
        "metal": cost["metal"] + leftover["metal"],
        "crystal": cost["crystal"] + leftover["crystal"],
        "deuterium": cost["deuterium"] + leftover["deuterium"],
    }
    account = _account(
        queue=[
            {
                "id": 24,
                "name": "Zbiornik deuteru",
                "to": 13,
                "start": now - 600,
                "end": now + 20,
                "paid": True,
            },
            {
                "id": LAB_ID,
                "name": "Laboratorium",
                "to": LAB_TO,
                "start": 0,
                "end": 0,
                "paid": False,
            },
        ],
        metal=landed["metal"],
        crystal=landed["crystal"],
        deuterium=landed["deuterium"],
    )
    _use_temp(account)
    _patch_hub()
    try:
        store.correct_planet_stocks(
            COL_ID,
            leftover["metal"],
            leftover["crystal"],
            leftover["deuterium"],
        )
        live = store.load_account()
        planet = live.planet(COL_ID)
        assert planet is not None
        lab = None
        for row in planet.build_queue:
            if int(row.get("id") or 0) == LAB_ID:
                lab = row
        assert lab is not None, planet.build_queue
        assert lab.get("paid") is True, lab
        _assert_no_second_pack(_dispatch_row(), cost)
    finally:
        _restore_hub()


def main() -> None:
    test_bar_drop_after_lab_start_blocks_second_pack()
    test_stale_paid_false_with_timer_is_paid()
    test_catch_up_starts_next_queued_as_paid()
    test_scan_saves_active_build_as_paid()
    test_bar_drop_when_previous_still_marked_running()
    print("OK: paid na aktywnym slocie, start kolejki, bezpiecznik paska, brak dubla Lab 17")


if __name__ == "__main__":
    main()
