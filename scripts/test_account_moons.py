"""Account.moons: migracja moon_stocks, hub po restarcie, widok API."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.dispatch import find_hub
from backend.bot.game.account.hub_resolve import own_moon_index
from backend.bot.game.account.hub_scan import apply_moon_landed_on
from backend.bot.game.account.model import Account
from backend.bot.game.fleet_watch import store as fleet_store
from backend.bot.game.planet_watch import store as watch_store

MOON_A = "moon-a"
PLANET_A = "11"
COORDS = "1:10:8"


def _planet() -> dict:
    return {
        "id": PLANET_A,
        "name": "Dom",
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
        "ships": {"203": 4},
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _empty_watch() -> None:
    watch_store.save_planets({"used": 0, "max": 0, "planets": []}, source="empty")
    with watch_store._lock:
        watch_store._snapshot["source"] = "empty"
        watch_store._snapshot["planets"] = []
        watch_store._snapshot["updated_at"] = 0.0


def _use_temp(raw: dict) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-moons-"))
    path = folder / "account.json"
    _write_json(path, raw)
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    _empty_watch()
    return path


def _old_moon_stocks_raw() -> dict:
    return {
        "player_name": "Tester",
        "research_plan": [],
        "planets": {PLANET_A: _planet()},
        "moon_stocks": {
            MOON_A: {
                "id": MOON_A,
                "metal": 2_000_000,
                "crystal": 1_000_000,
                "deuterium": 400_000,
                "storage_metal": 10_000,
                "storage_crystal": 10_000,
                "storage_deuterium": 10_000,
                "ships": {"202": 4, "203": 10},
                "scanned_at": time.time() - 20,
            }
        },
        "hub_stock": {
            "id": MOON_A,
            "metal": 2_000_000,
            "crystal": 1_000_000,
            "deuterium": 400_000,
        },
        "active_hub_id": MOON_A,
    }


def _moons_ready_raw() -> dict:
    raw = _old_moon_stocks_raw()
    raw["moons"] = {
        MOON_A: {
            "planet_id": MOON_A,
            "name": "Dom",
            "coords": COORDS,
            "parent_planet_id": PLANET_A,
            "metal": 2_000_000,
            "crystal": 1_000_000,
            "deuterium": 400_000,
            "storage_metal": 10_000,
            "storage_crystal": 10_000,
            "storage_deuterium": 10_000,
            "ships": {"202": 4, "203": 10},
            "scanned_at": time.time() - 20,
        }
    }
    return raw


def test_migrate_moon_stocks_to_moons() -> None:
    path = _use_temp(_old_moon_stocks_raw())
    live = store.load_account()
    moon = live.moon(MOON_A)
    assert moon is not None, live.moons
    assert moon.planet_id == MOON_A
    assert int(moon.metal) == 2_000_000
    assert int(moon.crystal) == 1_000_000
    assert int(moon.deuterium) == 400_000
    assert moon.ships.get("203") == 10
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert MOON_A in (disk.get("moons") or {}), disk.get("moons")
    row = (disk.get("moons") or {}).get(MOON_A) or {}
    assert int(row.get("metal") or 0) == 2_000_000
    assert str(row.get("planet_id") or "") == MOON_A


def test_api_view_hub_and_moon_stocks() -> None:
    _use_temp(_old_moon_stocks_raw())
    live = store.load_account()
    dumped = live.to_dict()
    stocks = dumped.get("moon_stocks") or {}
    hub = dumped.get("hub_stock") or {}
    moon = live.moon(MOON_A)
    assert moon is not None
    assert MOON_A in stocks
    assert int(stocks[MOON_A].get("metal") or 0) == int(moon.metal)
    assert str(stocks[MOON_A].get("id") or "") == MOON_A
    assert str(hub.get("id") or "") == MOON_A
    assert int(hub.get("metal") or 0) == int(moon.metal)
    assert int((live.moon_stocks.get(MOON_A) or {}).get("crystal") or 0) == int(moon.crystal)
    assert int(live.hub_stock.get("deuterium") or 0) == int(moon.deuterium)


def test_hub_after_restart_empty_watch() -> None:
    path = _use_temp(_moons_ready_raw())
    store.load_account()
    store.reset_account_memory()
    _empty_watch()
    live = store.load_account()
    snap = watch_store.get_planets_snapshot(incoming=False)
    assert not (snap.get("planets") or []), snap
    assert str(snap.get("source") or "") == "empty"

    index = own_moon_index(live)
    assert MOON_A in index, index
    assert index[MOON_A]["coords"] == COORDS
    assert index[MOON_A]["parent_id"] == PLANET_A

    old_mode = settings.hub_mode
    settings.hub_mode = "auto"
    try:
        hub = find_hub(live)
        assert hub is not None, "find_hub po restarcie bez paska"
        assert hub.id == MOON_A
        assert hub.is_moon is True
        assert hub.planet_id == PLANET_A
        assert f"{hub.galaxy}:{hub.system}:{hub.position}" == COORDS
    finally:
        settings.hub_mode = old_mode

    landed_at = time.time() - 5
    fleet_store._landed_transports = [
        {
            "event_id": "moon-land",
            "mission_type": 3,
            "return_flight": False,
            "arrival_time": landed_at,
            "dest_coords": COORDS,
            "dest_moon": True,
            "origin_coords": "9:9:9",
            "cargo": {"Metal": 100, "Kryształ": 50, "Deuter": 20},
        }
    ]

    def _land(account: Account) -> bool:
        return apply_moon_landed_on(account, MOON_A, "")

    assert store.mutate_account(_land, save=True) is True
    live = store.load_account()
    moon = live.moon(MOON_A)
    assert moon is not None
    assert int(moon.metal) == 2_000_100
    assert int(moon.crystal) == 1_000_050
    assert int(moon.deuterium) == 400_020
    disk = json.loads(path.read_text(encoding="utf-8"))
    row = ((disk.get("moons") or {}).get(MOON_A) or {})
    assert int(row.get("metal") or 0) == 2_000_100
    fleet_store._landed_transports = []


def main() -> None:
    test_migrate_moon_stocks_to_moons()
    test_api_view_hub_and_moon_stocks()
    test_hub_after_restart_empty_watch()
    print("OK: migracja moons, find_hub/own_moon_index/dolot bez paska, widok API")


if __name__ == "__main__":
    main()
