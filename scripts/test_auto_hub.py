"""Hub zawsze z ciągłego FS: current_fs_hub_id, zapis active_hub_id."""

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
    reconcile_active_hub,
)
from backend.bot.game.account.hub_scan import save_hub_bar
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import blank_cycle_state, reset_continuous_fs_state
from backend.bot.game.fleet_watch import store as fleet_store

MOON_A = "moon-a"
MOON_B = "moon-b"
PLANET_A = "11"
PLANET_B = "22"

_SETTING_KEYS = (
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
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
        "moons": {
            MOON_A: {
                "planet_id": MOON_A,
                "name": "A (k)",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 2_000_000,
                "crystal": 1_000_000,
                "deuterium": 400_000,
                "ships": {"202": 4, "203": 10},
            }
        },
        "active_hub_id": MOON_A,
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
    assert MOON_A in (disk.get("moons") or {})
    assert "moon_stocks" not in disk
    assert "hub_stock" not in disk
    assert int(((disk.get("moons") or {}).get(MOON_A) or {}).get("metal") or 0) == 2_000_000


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


def _enable_fs(moon_id: str) -> None:
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = moon_id
    reset_continuous_fs_state()


def _park_fs(moon_id: str, *, flying_to: str = "") -> None:
    state = blank_cycle_state()
    if flying_to:
        state["phase"] = "flying"
        state["standing_id"] = moon_id
        state["dest_id"] = flying_to
        state["sent_dest_id"] = flying_to
        state["eta"] = time.time() + 600
    else:
        state["phase"] = "landed"
        state["standing_id"] = moon_id
        state["dest_id"] = moon_id
        state["window_open"] = True
        state["ships_confirmed"] = True
    cont_fs._save_state(state)


def test_hub_follows_fs_cycle() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(
            {
                "player_name": "Tester",
                "planets": {
                    PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
                    PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
                },
                "moons": {
                    MOON_A: {
                        "planet_id": MOON_A,
                        "name": "A (k)",
                        "coords": "1:10:8",
                        "parent_planet_id": PLANET_A,
                    },
                    MOON_B: {
                        "planet_id": MOON_B,
                        "name": "B (k)",
                        "coords": "1:20:4",
                        "parent_planet_id": PLANET_B,
                    },
                },
                "active_hub_id": MOON_A,
            }
        )
        _enable_fs(MOON_A)
        _park_fs(MOON_A)
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_A, hid
        home = get_active_expedition_home_id(live, settings)
        assert home == MOON_A, home

        _park_fs(MOON_A, flying_to=MOON_B)
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_B, hid
        hid = reconcile_active_hub(settings)
        assert hid == MOON_B, hid
        live = store.load_account()
        assert str(live.active_hub_id or "") == MOON_B
    finally:
        _restore_settings(snap)


def test_getter_does_not_write_reconcile_writes_on_change() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp(
            {
                "player_name": "Tester",
                "planets": {
                    PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
                    PLANET_B: _planet(PLANET_B, "B", 1, 20, 4),
                },
                "moons": {
                    MOON_A: {
                        "planet_id": MOON_A,
                        "name": "A (k)",
                        "coords": "1:10:8",
                        "parent_planet_id": PLANET_A,
                    },
                    MOON_B: {
                        "planet_id": MOON_B,
                        "name": "B (k)",
                        "coords": "1:20:4",
                        "parent_planet_id": PLANET_B,
                    },
                },
                "active_hub_id": MOON_A,
            }
        )
        _enable_fs(MOON_A)
        _park_fs(MOON_B)
        store.load_account()
        before = path.read_text(encoding="utf-8")
        live = store.load_account()
        hid = get_active_hub_id(live, settings)
        assert hid == MOON_B, hid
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
    test_hub_follows_fs_cycle()
    test_getter_does_not_write_reconcile_writes_on_change()
    print("OK: hub z FS, czysty getter, reconcile zapisuje active_hub_id")


if __name__ == "__main__":
    main()
