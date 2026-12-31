"""Auto-hub: moon_stocks, migracja, FS, fallback 3:2:1, tryb manual."""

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
from backend.bot.game.account.hub_resolve import (
    get_active_expedition_home_id,
    get_active_hub_id,
    hub_in_flight,
    observe_hub_fs_from_fleets,
    reconcile_active_hub,
    remember_hub_fs,
)
from backend.bot.game.account.hub_scan import save_hub_bar
from backend.bot.game.account.model import Account
from backend.bot.game.fleet_watch import store as fleet_store

MOON_A = "moon-a"
MOON_B = "moon-b"
PLANET_A = "11"
PLANET_B = "22"

_SETTING_KEYS = (
    "hub_mode",
    "dispatch_hub_id",
    "expedition_home_planet_id",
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


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _use_temp(raw: dict | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-autohub-"))
    path = folder / "account.json"
    body = raw or {
        "player_name": "Tester",
        "research_plan": [],
        "planets": {
            PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
            PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
        },
        "hub_stock": {
            "id": MOON_A,
            "metal": 2_000_000,
            "crystal": 1_000_000,
            "deuterium": 400_000,
            "ships": {"202": 4, "203": 10},
        },
    }
    _write_json(path, body)
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _patch_moons() -> None:
    import backend.bot.game.account.hub_resolve as hub_resolve

    hub_resolve.own_moon_index = lambda: {
        MOON_A: {"id": MOON_A, "coords": "1:10:8", "name": "A (k)", "parent_id": PLANET_A},
        MOON_B: {"id": MOON_B, "coords": "1:20:4", "name": "B (k)", "parent_id": PLANET_B},
    }


def test_migrate_hub_stock_to_moon_stocks() -> None:
    begin_test_settings()
    path = _use_temp()
    live = store.load_account()
    assert MOON_A in (live.moon_stocks or {}), live.moon_stocks
    assert int((live.moon_stocks.get(MOON_A) or {}).get("metal") or 0) == 2_000_000
    assert int(live.hub_stock.get("metal") or 0) == 2_000_000
    assert str(live.hub_stock.get("id") or "") == MOON_A
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert MOON_A in (disk.get("moon_stocks") or {})
    assert int((disk.get("hub_stock") or {}).get("metal") or 0) == 2_000_000


def test_save_two_moon_stocks() -> None:
    begin_test_settings()
    _use_temp()
    store.load_account()
    assert save_hub_bar(MOON_A, 2_000_000, 1_000_000, 400_000)
    assert save_hub_bar(MOON_B, 9_000_000, 3_000_000, 1_000_000)
    live = store.load_account()
    a = (live.moon_stocks or {}).get(MOON_A) or {}
    b = (live.moon_stocks or {}).get(MOON_B) or {}
    assert int(a.get("metal") or 0) == 2_000_000
    assert int(b.get("metal") or 0) == 9_000_000
    assert int(live.hub_stock.get("metal") or 0) == 2_000_000
    assert str(live.hub_stock.get("id") or "") == MOON_A


def test_alarm_fs_in_flight_then_switch() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.dispatch_hub_id = MOON_A
        _use_temp()
        store.load_account()
        save_hub_bar(MOON_A, 100, 100, 100)
        save_hub_bar(MOON_B, 50, 50, 50)

        def _set_active(account: Account) -> bool:
            account.active_hub_id = MOON_A
            return True

        store.mutate_account(_set_active, save=True)
        eta = time.time() + 120
        remember_hub_fs(MOON_B, eta)
        live = store.load_account()
        assert live.hub_fs_target_id == MOON_B
        assert hub_in_flight(live) is True
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        live = store.load_account()
        assert live.active_hub_id == MOON_A
        assert hub_in_flight(live) is True

        def _land(account: Account) -> bool:
            account.hub_fs_eta_ts = time.time() - 1
            return True

        store.mutate_account(_land, save=True)
        save_hub_bar(MOON_B, 8_000_000, 2_000_000, 1_000_000)
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        hid = reconcile_active_hub(settings)
        assert hid == MOON_B, hid
        live = store.load_account()
        assert live.active_hub_id == MOON_B
        assert not live.hub_fs_target_id
        assert live.hub_fs_eta_ts in (None, 0, 0.0)
        assert hub_in_flight(live) is False
        assert str(live.hub_stock.get("id") or "") == MOON_B
        assert MOON_B in ((live.pending_transports or {}).get("needs_sync") or [])
        home = get_active_expedition_home_id(live, settings)
        assert home == MOON_B, home
    finally:
        _restore_settings(snap)


def test_manual_deploy_from_eventlist() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.dispatch_hub_id = MOON_A
        _use_temp()
        _patch_moons()
        store.load_account()
        arrival = time.time() + 90
        ok = observe_hub_fs_from_fleets(
            [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "return_flight": False,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:10:8",
                    "dest_coords": "1:20:4",
                    "arrival_time": arrival,
                }
            ]
        )
        assert ok is True
        live = store.load_account()
        assert live.hub_fs_target_id == MOON_B
        assert abs(float(live.hub_fs_eta_ts or 0) - arrival) < 1.0
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        assert hub_in_flight(store.load_account()) is True
    finally:
        _restore_settings(snap)


def test_fallback_321_hysteresis() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.dispatch_hub_id = MOON_A
        _use_temp(
            {
                "player_name": "Tester",
                "planets": {
                    PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
                    PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
                },
                "moon_stocks": {
                    MOON_A: {
                        "id": MOON_A,
                        "metal": 2_000_000,
                        "crystal": 0,
                        "deuterium": 0,
                        "ships": {"202": 1, "203": 1},
                    },
                    MOON_B: {
                        "id": MOON_B,
                        "metal": 3_000_000,
                        "crystal": 0,
                        "deuterium": 0,
                        "ships": {"202": 8, "203": 8},
                    },
                },
                "hub_stock": {"id": MOON_A, "metal": 2_000_000, "crystal": 0, "deuterium": 0},
                "active_hub_id": MOON_A,
            }
        )
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, f"histereza: 3M < 2×2M, zostaje A, jest {hid}"
        hid = reconcile_active_hub(settings)
        assert hid == MOON_A, f"reconcile histereza zostaje A, jest {hid}"

        def _rich_b(account: Account) -> bool:
            row = dict(account.moon_stocks.get(MOON_B) or {})
            row["metal"] = 5_000_000
            account.moon_stocks[MOON_B] = row
            return True

        store.mutate_account(_rich_b, save=True)
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, f"getter nie przełącza sam, jest {hid}"
        hid = reconcile_active_hub(settings)
        assert hid == MOON_B, f"B ma ≥2× więcej 3:2:1, jest {hid}"

        def _empty_a(account: Account) -> bool:
            account.active_hub_id = MOON_A
            account.moon_stocks[MOON_A] = {
                "id": MOON_A,
                "metal": 1000,
                "crystal": 0,
                "deuterium": 0,
                "ships": {"203": 1},
            }
            account.moon_stocks[MOON_B] = {
                "id": MOON_B,
                "metal": 2_000_000,
                "crystal": 0,
                "deuterium": 0,
                "ships": {"203": 4},
            }
            account.hub_stock = dict(account.moon_stocks[MOON_A])
            return True

        store.mutate_account(_empty_a, save=True)
        live = store.load_account()
        hid = reconcile_active_hub(settings)
        assert hid == MOON_B, f"pusty hub <1M, drugi ma zasoby, jest {hid}"
    finally:
        _restore_settings(snap)


def test_manual_mode_does_not_switch() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "manual"
        settings.dispatch_hub_id = MOON_A
        settings.expedition_home_planet_id = MOON_A
        _use_temp(
            {
                "player_name": "Tester",
                "planets": {
                    PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
                    PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
                },
                "moon_stocks": {
                    MOON_A: {"id": MOON_A, "metal": 1000, "crystal": 0, "deuterium": 0},
                    MOON_B: {"id": MOON_B, "metal": 9_000_000, "crystal": 0, "deuterium": 0},
                },
                "hub_stock": {"id": MOON_A, "metal": 1000, "crystal": 0, "deuterium": 0},
                "active_hub_id": MOON_A,
            }
        )
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        live = store.load_account()
        assert live.active_hub_id == MOON_A
        home = get_active_expedition_home_id(live, settings)
        assert home == MOON_A, home
        remember_hub_fs(MOON_B, time.time() - 1)
        hid = get_active_hub_id(store.load_account(), settings)
        assert hid == MOON_A, hid
    finally:
        _restore_settings(snap)


def test_getter_does_not_write_reconcile_writes_on_change() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        settings.hub_mode = "auto"
        settings.dispatch_hub_id = MOON_A
        path = _use_temp(
            {
                "player_name": "Tester",
                "planets": {
                    PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
                    PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
                },
                "moon_stocks": {
                    MOON_A: {
                        "id": MOON_A,
                        "metal": 2_000_000,
                        "crystal": 0,
                        "deuterium": 0,
                        "ships": {"203": 2},
                    },
                    MOON_B: {
                        "id": MOON_B,
                        "metal": 5_000_000,
                        "crystal": 0,
                        "deuterium": 0,
                        "ships": {"203": 8},
                    },
                },
                "hub_stock": {"id": MOON_A, "metal": 2_000_000, "crystal": 0, "deuterium": 0},
                "active_hub_id": MOON_A,
            }
        )
        store.load_account()
        before = path.read_text(encoding="utf-8")
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        after_get = path.read_text(encoding="utf-8")
        assert after_get == before, "get_active_hub_id zapisał account.json"

        hid = reconcile_active_hub(settings)
        assert hid == MOON_B, hid
        after_switch = path.read_text(encoding="utf-8")
        assert after_switch != before, "reconcile_active_hub nie zapisał zmiany huba"
        disk = json.loads(after_switch)
        assert str(disk.get("active_hub_id") or "") == MOON_B

        hid2 = reconcile_active_hub(settings)
        assert hid2 == MOON_B, hid2
        after_again = path.read_text(encoding="utf-8")
        assert after_again == after_switch, "reconcile zapisał bez realnej zmiany"
    finally:
        _restore_settings(snap)


def main() -> None:
    test_migrate_hub_stock_to_moon_stocks()
    test_save_two_moon_stocks()
    test_alarm_fs_in_flight_then_switch()
    test_manual_deploy_from_eventlist()
    test_fallback_321_hysteresis()
    test_manual_mode_does_not_switch()
    test_getter_does_not_write_reconcile_writes_on_change()
    print("OK: migracja moon_stocks, 2 księżyce, FS in_flight/ETA, Stacjonuj, 3:2:1, manual, czysty getter")


if __name__ == "__main__":
    main()
