"""Zwózka na hub: powrót ekspo, skipi, slot FS, tryb manual."""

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
from backend.bot.game.fleet.alarm_fs import reset_alarm_fs_state, sync_alarm_plans
from backend.bot.game.fleet.hub_sweep import (
    mark_moon_scanned,
    needs_scan_ids,
    observe_expo_returns,
    plan_hub_sweeps,
    reset_hub_sweep_state,
)
from backend.bot.game.fleet_watch import store as fleet_store

MOON_A = "moon-a"
MOON_B = "moon-b"
PLANET_A = "11"
PLANET_B = "22"

MOONS = {
    MOON_A: {"id": MOON_A, "coords": "1:10:8", "name": "A (k)", "parent_id": PLANET_A},
    MOON_B: {"id": MOON_B, "coords": "1:20:4", "name": "B (k)", "parent_id": PLANET_B},
}

_SETTING_KEYS = (
    "hub_mode",
    "hub_auto_sweep_enabled",
    "dispatch_hub_id",
    "expedition_home_planet_id",
    "alarm_fs_enabled",
)


def _planet(pid: str, name: str, g: int, s: int, p: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _account_raw() -> dict:
    return {
        "player_name": "Tester",
        "planets": {
            PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
            PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
        },
        "moon_stocks": {
            MOON_A: {
                "id": MOON_A,
                "metal": 500000,
                "crystal": 200000,
                "deuterium": 80000,
                "ships": {"202": 2, "203": 8, "212": 4},
            },
            MOON_B: {
                "id": MOON_B,
                "metal": 8000000,
                "crystal": 2000000,
                "deuterium": 1000000,
                "ships": {"203": 20},
            },
        },
        "hub_stock": {"id": MOON_B, "metal": 8000000, "crystal": 2000000, "deuterium": 1000000},
        "active_hub_id": MOON_B,
    }


def _use_temp() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-sweep-"))
    path = folder / "account.json"
    path.write_text(json.dumps(_account_raw(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=10, expedition_max=5)
    reset_hub_sweep_state()
    reset_alarm_fs_state()


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _expo_return(*, arrival: float, event_id: str = "ex1") -> dict:
    return {
        "event_id": event_id,
        "is_own": True,
        "mission_type": 15,
        "return_flight": True,
        "origin_coords": "1:10:16",
        "dest_coords": "1:10:8",
        "origin_moon": False,
        "dest_moon": True,
        "arrival_time": arrival,
    }


def _deploy_a_to_b() -> dict:
    return {
        "event_id": "fs1",
        "is_own": True,
        "mission_type": 4,
        "return_flight": False,
        "origin_coords": "1:10:8",
        "dest_coords": "1:20:4",
        "origin_moon": True,
        "dest_moon": True,
        "arrival_time": time.time() + 120,
    }


def _plan(account: Account, fleets: list | None = None, **extra) -> list[dict]:
    return plan_hub_sweeps(
        account,
        settings,
        fleets or [],
        moons=MOONS,
        active_hub_id=MOON_B,
        fleet_max=extra.get("fleet_max", 10),
        fleet_used=extra.get("fleet_used", 2),
        now=extra.get("now"),
    )


def _send_plans(rows: list[dict]) -> list[dict]:
    return [row for row in rows if row.get("action") == "send"]


def test_expo_return_then_sweep() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        _use_temp()
        now = time.time()
        observe_expo_returns([_expo_return(arrival=now + 30)], now=now, moons=MOONS)
        observe_expo_returns([], now=now + 31, moons=MOONS)
        assert MOON_A in needs_scan_ids()
        live = store.load_account()
        scans = [row for row in _plan(live, now=now + 31) if row.get("action") == "scan"]
        assert any(row.get("moon_id") == MOON_A for row in scans), scans

        mark_moon_scanned(MOON_A)
        sends = _send_plans(_plan(live, now=now + 31))
        assert len(sends) == 1, sends
        row = sends[0]
        assert row["moon_id"] == MOON_A
        assert row["hub_id"] == MOON_B
        assert int(row["mission"]) == 4
        assert int(row["speed_percent"]) == 100
        assert int(row["ships"].get(203) or 0) == 8
        assert int(row["ships"].get(202) or 0) == 2
        assert 212 not in row["ships"]
    finally:
        _restore_settings(snap)
        reset_hub_sweep_state()


def test_no_sweep_manual_or_disabled() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        live = store.load_account()
        settings.hub_auto_sweep_enabled = True
        settings.hub_mode = "manual"
        assert _plan(live) == []
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = False
        assert _plan(live) == []
    finally:
        _restore_settings(snap)


def test_no_sweep_when_hub_in_flight() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        _use_temp()

        def _fly(account: Account) -> bool:
            account.hub_fs_target_id = MOON_B
            account.hub_fs_eta_ts = time.time() + 90
            return True

        store.mutate_account(_fly, save=True)
        live = store.load_account()
        assert _plan(live) == []
    finally:
        _restore_settings(snap)


def test_no_sweep_when_alarm_on_moon() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        settings.alarm_fs_enabled = True
        _use_temp()
        now = int(time.time())
        objects = [
            {
                "id": MOON_A,
                "name": "A (k)",
                "galaxy": 1,
                "system": 10,
                "position": 8,
                "coords": "1:10:8",
                "is_moon": True,
            }
        ]
        sync_alarm_plans(
            [
                {
                    "event_id": "atk-a",
                    "relation": "hostile",
                    "is_own": False,
                    "return_flight": False,
                    "mission_type": 1,
                    "dest_coords": "1:10:8",
                    "dest_moon": True,
                    "arrival_time": now + 20 * 60,
                }
            ],
            objects,
            now=now,
        )
        live = store.load_account()
        sends = _send_plans(_plan(live))
        assert sends == [], sends
    finally:
        reset_alarm_fs_state()
        _restore_settings(snap)


def test_no_duplicate_deploy() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        _use_temp()
        live = store.load_account()
        sends = _send_plans(_plan(live, [_deploy_a_to_b()]))
        assert sends == [], sends
    finally:
        _restore_settings(snap)


def test_empty_moon_not_rescanned_every_tick() -> None:
    """Pusty księżyc po pierwszym skanie nie wraca na Flotę co tick."""
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        _use_temp()
        now = time.time()

        def _empty(account: Account) -> bool:
            moon = account.moons.get(MOON_A)
            if moon is None:
                return False
            moon.ships = {}
            moon.scanned_at = 0.0
            return True

        store.mutate_account(_empty, save=True)
        live = store.load_account()
        first = [row for row in _plan(live, now=now) if row.get("moon_id") == MOON_A]
        assert first and first[0].get("action") == "scan", first

        def _stamp(account: Account) -> bool:
            moon = account.moons.get(MOON_A)
            if moon is None:
                return False
            moon.ships = {}
            moon.scanned_at = now
            return True

        store.mutate_account(_stamp, save=True)
        live = store.load_account()
        again = [row for row in _plan(live, now=now + 1) if row.get("moon_id") == MOON_A]
        assert again == [], again
        later = [row for row in _plan(live, now=now + 30) if row.get("moon_id") == MOON_A]
        assert later == [], later
    finally:
        _restore_settings(snap)
        reset_hub_sweep_state()


def test_send_uses_send_all_ships() -> None:
    """Zwózka woła send_fleet z całą flotą (#sendall), ładunek DKM bez zmian."""
    begin_test_settings()
    from unittest.mock import patch

    from backend.bot.game.fleet import hub_sweep as sweep_mod

    captured: dict = {}

    def fake_send(page, **kwargs):
        captured.update(kwargs)

    plan = {
        "moon_id": MOON_A,
        "hub_id": MOON_B,
        "ships": {202: 2, 203: 8},
        "ships_n": 10,
        "galaxy": 1,
        "system": 20,
        "position": 4,
        "origin_name": "A (k)",
        "dest_name": "B (k)",
    }
    with (
        patch.object(sweep_mod, "send_fleet", side_effect=fake_send),
        patch.object(sweep_mod, "_scan_moon", return_value=True),
        patch.object(sweep_mod, "_notify_sweep"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
    ):
        ok = sweep_mod._send_sweep(object(), plan)

    assert ok is True
    assert captured.get("send_all_ships") is True, captured
    assert captured.get("max_cargo_dkm") is True, captured


def test_keep_one_fleet_slot() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.hub_auto_sweep_enabled = True
        _use_temp()
        live = store.load_account()
        sends = _send_plans(_plan(live, fleet_max=5, fleet_used=4))
        assert sends == [], sends
        sends_ok = _send_plans(_plan(live, fleet_max=5, fleet_used=3))
        assert len(sends_ok) == 1, sends_ok
    finally:
        _restore_settings(snap)


def main() -> None:
    test_expo_return_then_sweep()
    test_no_sweep_manual_or_disabled()
    test_no_sweep_when_hub_in_flight()
    test_no_sweep_when_alarm_on_moon()
    test_no_duplicate_deploy()
    test_keep_one_fleet_slot()
    test_empty_moon_not_rescanned_every_tick()
    test_send_uses_send_all_ships()
    print("OK: zwózka A→B, skip manual/off/FS/alarm/duplikat/1 slot, pusty księżyc raz, sendall")


if __name__ == "__main__":
    main()
