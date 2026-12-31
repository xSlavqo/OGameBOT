"""Stan fali ekspo w Account + publiczne API slotów floty."""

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
from backend.bot.game.expeditions import tick as expo_tick
from backend.bot.game.fleet_watch import store as fleet_store

PLANET_A = "11"


def _planet() -> dict:
    return {
        "id": PLANET_A,
        "name": "Dom",
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "buildings": {"1": 10},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _use_temp(raw: dict | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-wave-slots-"))
    path = folder / "account.json"
    body = raw or {
        "player_name": "Tester",
        "planets": {PLANET_A: _planet()},
        "pending_transports": {"transports": {}, "needs_sync": []},
        "moons": {},
    }
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.FLEET_SLOTS_LEGACY_PATH = folder / "fleet_slots.json"
    store.DISPATCH_LAST_LEGACY_PATH = folder / "dispatch_last.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
        fleet_store._snapshot["source"] = "empty"
    expo_tick._wave_state_loaded = False
    expo_tick._last_wave_saved = None
    expo_tick._blank_wave_globals()
    return path


def test_wave_state_survives_reload() -> None:
    begin_test_settings()
    path = _use_temp()
    store.load_account()
    ready = time.time() + 180
    expo_tick._wave_started_at = time.time() - 30
    expo_tick._resend_ready_at = ready
    expo_tick._fill_remaining = True
    expo_tick._slots_blocked_until = time.time() + 60
    expo_tick._wait_until_seen_expo = True
    expo_tick._wave_busy = False
    expo_tick.persist_wave_state_to_account()

    disk = json.loads(path.read_text(encoding="utf-8"))
    state = disk.get("expedition_state") or {}
    assert state.get("fill_remaining") is True
    assert abs(float(state.get("resend_ready_at") or 0) - ready) < 1.0
    assert state.get("wait_until_seen_expo") is True

    store.reset_account_memory()
    expo_tick._wave_state_loaded = False
    expo_tick._blank_wave_globals()
    expo_tick.load_wave_state_from_account()
    assert expo_tick._fill_remaining is True
    assert expo_tick._wait_until_seen_expo is True
    assert expo_tick._resend_ready_at is not None
    assert abs(float(expo_tick._resend_ready_at) - ready) < 1.0
    live = store.load_account()
    assert live.expedition_state.get("fill_remaining") is True
    again = Account.from_dict(live.to_dict())
    assert again.expedition_state.get("fill_remaining") is True


def test_fleet_slots_public_api() -> None:
    begin_test_settings()
    _use_temp()
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=10, expedition_max=4)
    slots = fleet_store.get_slots()
    assert int(slots.get("fleet_max") or 0) == 10
    assert int(slots.get("expedition_max") or 0) == 4

    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = [
            {
                "event_id": "1",
                "is_own": True,
                "mission_type": 3,
                "return_flight": False,
                "origin_coords": "1:10:8",
                "dest_coords": "1:11:8",
                "arrival_time": int(time.time()) + 600,
            },
            {
                "event_id": "2",
                "is_own": True,
                "mission_type": 15,
                "return_flight": False,
                "origin_coords": "1:10:8",
                "dest_coords": "1:10:16",
                "arrival_time": int(time.time()) + 600,
            },
        ]
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "memory"
    snap = fleet_store.get_snapshot()
    assert len(snap.get("fleets") or []) == 2
    key = fleet_store.get_fleet_key((snap.get("fleets") or [])[0])
    assert key == "e:1", key

    # 10 max, 2 zajęte, rezerwa 1 na FS → 7 wolnych
    free = fleet_store.get_free_fleet_slots()
    assert free == 7, free
    free_scan = fleet_store.get_free_fleet_slots(fleet_max=10, fleet_used=9, reserve_fs=1)
    assert free_scan == 0, free_scan

    live = store.load_account()
    assert int((live.fleet_slots or {}).get("fleet_max") or 0) == 10
    store.reset_account_memory()
    again = store.load_account()
    assert int((again.fleet_slots or {}).get("expedition_max") or 0) == 4
    assert fleet_store.get_free_fleet_slots(fleet_max=5, fleet_used=5, reserve_fs=1) == 0


def main() -> None:
    test_wave_state_survives_reload()
    test_fleet_slots_public_api()
    print("OK: fala ekspo w Account, publiczne sloty floty z rezerwą FS")


if __name__ == "__main__":
    main()
