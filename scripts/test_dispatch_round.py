"""Runda dosyłu: jedno odświeżenie Floty, stary pasek celu nie przerywa wysyłki."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.fleet import tick as dispatch_tick
from backend.bot.game.fleet_watch import store as fleet_store

HUB = "moon-hub"
DEST_A = "p-a"
DEST_B = "p-b"
DEST_C = "p-c"


def _planet(pid: str, name: str, pos: int, *, bar_at: float) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": 3,
        "system": 100,
        "position": pos,
        "buildings": {"1": 20, "2": 18, "3": 16},
        "resources": {
            "metal": 2_000_000,
            "crystal": 1_000_000,
            "deuterium": 3_000_000,
            "energy": 40,
        },
        "temperature_max": 30,
        "resources_at": bar_at,
        "bar_at": bar_at,
        "build_goals": [],
    }


def _account(*, stale_a: bool) -> Account:
    now = time.time()
    stale_at = now - 50 * 60
    fresh_at = now
    return Account.from_dict(
        {
            "player_name": "Round",
            "research_plan": [],
            "planets": {
                DEST_A: _planet(DEST_A, "002", 8, bar_at=stale_at if stale_a else fresh_at),
                DEST_B: _planet(DEST_B, "003", 9, bar_at=fresh_at),
                DEST_C: _planet(DEST_C, "006", 11, bar_at=fresh_at),
            },
            "moons": {
                HUB: {
                    "planet_id": HUB,
                    "name": "005 (k)",
                    "coords": "3:100:10",
                    "parent_planet_id": DEST_A,
                    "metal": 900_000_000,
                    "crystal": 400_000_000,
                    "deuterium": 200_000_000,
                    "ships": {"203": 8000},
                    "scanned_at": now,
                    "bar_at": now,
                }
            },
        }
    )


def _use_temp(account: Account) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-dispatch-round-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["trips"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


def _hub() -> SimpleNamespace:
    return SimpleNamespace(
        id=HUB,
        name="005 (k)",
        is_moon=True,
        galaxy=3,
        system=100,
        position=10,
    )


def _row(pid: str, name: str, pos: int) -> dict:
    return {
        "planet_id": pid,
        "name": name,
        "galaxy": 3,
        "system": 100,
        "position": pos,
        "metal": 80_000_000,
        "crystal": 20_000_000,
        "deuterium": 0,
        "eta_s": 400,
        "orders": [],
    }


def _scan() -> dict:
    return {
        "originPlanetId": HUB,
        "fleetCount": 1,
        "maxFleetCount": 20,
        "maxExpeditionCount": 17,
        "shipsOnPlanet": [{"id": 203, "number": 8000}],
        "shipsData": {"203": {"baseCargoCapacity": 50_000}},
        "_save_ok": True,
    }


def _run_with_mocks(todo: list[dict], *, stale_a: bool):
    _use_temp(_account(stale_a=stale_a))
    page = MagicMock()
    refresh = MagicMock()
    send = MagicMock()
    switched: list[str] = []

    def _switch(_page, pid: str) -> None:
        switched.append(str(pid))

    def _fresh_bar(data, **_kwargs):
        pid = str((data or {}).get("id") or "")

        def _apply(account) -> bool:
            planet = account.planet(pid)
            if planet is None:
                return False
            planet.bar_at = time.time()
            planet.resources_at = planet.bar_at
            return True

        store.mutate_account(_apply)
        return True

    patches = [
        patch.object(dispatch_tick, "refresh_fleet_page", refresh),
        patch.object(dispatch_tick, "switch_home_planet", _switch),
        patch.object(dispatch_tick, "scan_fleetdispatch", return_value=_scan()),
        patch.object(dispatch_tick, "send_fleet", send),
        patch.object(dispatch_tick, "human_delay"),
        patch.object(dispatch_tick, "save_fleet_slots"),
        patch.object(dispatch_tick, "refresh_eventlist_now"),
        patch.object(dispatch_tick, "get_live_snapshot", return_value={"trips": []}),
        patch.object(dispatch_tick.random, "uniform", return_value=0.0),
        patch.object(dispatch_tick.time, "sleep"),
        patch("backend.bot.game.fleet.alarm_fs.poll_alarm_from_page", return_value=False),
        patch("backend.bot.game.fleet.alarm_fs.dispatch_dest_blocked", return_value=False),
        patch("backend.bot.game.account.dispatch_audit.audit"),
        patch("backend.bot.game.expeditions.ui.switch_home_planet", _switch),
        patch("backend.bot.game.expeditions.ui.refresh_fleet_page", refresh),
        patch(
            "backend.bot.game.expeditions.ui.read_resource_bar",
            return_value={
                "id": DEST_A,
                "metal": 2_000_000,
                "crystal": 1_000_000,
                "deuterium": 3_000_000,
            },
        ),
        patch("backend.bot.game.expeditions.ui.apply_resource_bar_correction", _fresh_bar),
        patch.object(dispatch_tick, "_refresh_hub_after_send"),
        patch.object(dispatch_tick, "_log_dispatch_send_line"),
        patch.object(dispatch_tick, "remember_dispatch_pack"),
        patch("backend.bot.game.account.store.record_sent_delivery"),
        patch("backend.bot.game.fleet.fleet_send_log.log_dispatch_send"),
    ]
    for item in patches:
        item.start()
    try:
        sent = dispatch_tick._run_round(page, _hub(), todo)
    finally:
        for item in reversed(patches):
            item.stop()
    return sent, refresh, send, switched


def test_one_refresh_for_several_packs() -> None:
    todo = [
        _row(DEST_A, "002", 8),
        _row(DEST_B, "003", 9),
        _row(DEST_C, "006", 11),
    ]
    sent, refresh, send, _switched = _run_with_mocks(todo, stale_a=False)
    assert sent == 3, sent
    assert refresh.call_count == 1, refresh.call_count
    assert send.call_count == 3, send.call_count


def test_stale_dest_bar_does_not_abort_round() -> None:
    todo = [
        _row(DEST_A, "002", 8),
        _row(DEST_B, "003", 9),
    ]
    sent, refresh, send, switched = _run_with_mocks(todo, stale_a=True)
    assert sent == 2, sent
    assert send.call_count == 2, send.call_count
    assert DEST_A in switched
    assert HUB in switched
    # Start rundy + powrót z celu na hub.
    assert refresh.call_count == 2, refresh.call_count


def main() -> None:
    test_one_refresh_for_several_packs()
    test_stale_dest_bar_does_not_abort_round()
    print("OK: jedno odświeżenie Floty na rundę, stary pasek celu nie przerywa dosyłu")


if __name__ == "__main__":
    main()
