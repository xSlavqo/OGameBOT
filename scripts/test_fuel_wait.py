"""Brak deuteru: overmark, fala N ekspo, czekanie z eventlisty, alarm FS wolny."""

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
from backend.bot.game.fleet.alarm_fs import alarm_fs_busy, reset_alarm_fs_state, sync_alarm_plans
from backend.bot.game.fleet.fuel_wait import (
    compute_fuel_wait_until,
    fuel_wait_blocks,
    maybe_clear_fuel_wait,
    reset_fuel_wait_state,
    set_fuel_wait,
)
from backend.bot.game.fleet.send import (
    consumption_has_overmark,
    fuel_shortage,
    parse_consumption_text,
)

MOON_ID = "91"
PLANET_ID = "11"


def _use_temp_account() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fuel-wait-"))
    path = folder / "account.json"
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "planets": {
                PLANET_ID: {
                    "id": PLANET_ID,
                    "name": "Dom",
                    "galaxy": 1,
                    "system": 10,
                    "position": 8,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1000, "crystal": 800, "deuterium": 50000, "energy": 50},
                    "temperature_max": 20,
                    "ships": {"203": 10},
                }
            },
            "moons": {
                MOON_ID: {
                    "planet_id": MOON_ID,
                    "name": "004ksiezyc",
                    "coords": "1:10:8",
                    "parent_planet_id": PLANET_ID,
                    "deuterium": 80000,
                    "metal": 0,
                    "crystal": 0,
                }
            },
            "fuel_wait": {},
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    return path


def test_parse_consumption_overmark() -> None:
    """(a) 38.934 → 38934 oraz #consumption .overmark."""
    begin_test_settings()
    assert parse_consumption_text("38.934") == 38934
    assert parse_consumption_text(" 38.934 ") == 38934
    html = '<span id="consumption" class="overmark">38.934</span>'
    assert consumption_has_overmark("overmark", html) is True
    assert consumption_has_overmark("", '<span class="overmark">1</span>') is True
    assert consumption_has_overmark("", "38.934") is False
    assert fuel_shortage(consumption=38934, have=100000, overmark=True) is True
    assert fuel_shortage(consumption=38934, have=100000, overmark=False) is False
    assert fuel_shortage(consumption=38934, have=1000, overmark=False) is True


def test_wave_aborts_when_deut_not_enough_for_n() -> None:
    """(b) Deuter starczy na 1–2 ekspo, nie na całą falę N."""
    begin_test_settings()
    consumption = 40_000
    have = 90_000
    wave_n = 9
    assert have >= consumption
    assert have >= 2 * consumption
    assert fuel_shortage(
        consumption=consumption,
        have=have,
        need=wave_n * consumption,
    ) is True
    # decyzja przed 1. ekspo: nie startujemy fali
    start_wave = not (have < wave_n * consumption)
    assert start_wave is False


def test_wait_from_eventlist_and_unlock() -> None:
    """(c) Czekanie do dolotu + 5 s i odblokowanie gdy deuter >= need."""
    begin_test_settings()
    _use_temp_account()
    reset_fuel_wait_state()
    now = 1_000_000.0
    land_eta = now + 120
    origin = {
        "id": MOON_ID,
        "name": "004ksiezyc",
        "is_moon": True,
        "coords": "1:10:8",
        "hourly_d": 0,
    }
    fleets = [
        {
            "event_id": "expo-r",
            "mission_type": 15,
            "return_flight": True,
            "relation": "own",
            "is_own": True,
            "origin_coords": "1:10:8",
            "origin_moon": True,
            "dest_coords": "1:10:16",
            "dest_moon": False,
            "arrival_time": land_eta,
        }
    ]
    until, reason = compute_fuel_wait_until(
        origin,
        need_deut=200_000,
        have=80_000,
        fleets=fleets,
        now=now,
    )
    assert reason == "dolot", reason
    assert abs(until - (land_eta + 5)) < 1e-6, until

    row = set_fuel_wait(
        MOON_ID,
        need_deut=200_000,
        have=80_000,
        wave_n=9,
        fleets=fleets,
        now=now,
    )
    assert abs(float(row["fuel_wait_until"]) - (land_eta + 5)) < 1.0, row
    assert fuel_wait_blocks(MOON_ID, deuterium=80_000, now=now + 1) is True
    assert maybe_clear_fuel_wait(MOON_ID, 200_000) is True
    assert fuel_wait_blocks(MOON_ID, deuterium=200_000, now=now + 2) is False
    reset_fuel_wait_state()


def test_fuel_wait_does_not_block_alarm_fs() -> None:
    """(d) fuel_wait nie blokuje alarm_fs."""
    begin_test_settings()
    _use_temp_account()
    reset_fuel_wait_state()
    reset_alarm_fs_state()
    now = time.time()
    set_fuel_wait(
        MOON_ID,
        need_deut=500_000,
        have=10,
        wave_n=9,
        fleets=[],
        now=now,
    )
    assert fuel_wait_blocks(MOON_ID, deuterium=10, now=now + 1) is True
    objects = [
        {
            "id": PLANET_ID,
            "name": "Dom",
            "galaxy": 1,
            "system": 10,
            "position": 8,
            "coords": "1:10:8",
            "is_moon": False,
            "parent_id": "",
            "moon_id": MOON_ID,
            "ships": {},
        },
        {
            "id": MOON_ID,
            "name": "004ksiezyc",
            "galaxy": 1,
            "system": 10,
            "position": 8,
            "coords": "1:10:8",
            "is_moon": True,
            "parent_id": PLANET_ID,
            "moon_id": "",
            "ships": {"203": 4},
        },
    ]
    attack = {
        "event_id": "atk-fuel",
        "mission_type": 1,
        "return_flight": False,
        "relation": "hostile",
        "is_own": False,
        "dest_coords": "1:10:8",
        "dest_moon": True,
        "arrival_time": int(now) + 20 * 60,
        "origin_coords": "1:9:8",
    }
    sync_alarm_plans([attack], objects, now=int(now))
    assert alarm_fs_busy() is True
    # alarm_fs nie czyta fuel_wait — obiekt nadal w planie ucieczki
    from backend.bot.game.fleet.alarm_fs import alarm_fs_plans

    assert "atk-fuel" in alarm_fs_plans()
    reset_fuel_wait_state()
    reset_alarm_fs_state()


def main() -> None:
    test_parse_consumption_overmark()
    test_wave_aborts_when_deut_not_enough_for_n()
    test_wait_from_eventlist_and_unlock()
    test_fuel_wait_does_not_block_alarm_fs()
    print("OK: brak deuteru — overmark, fala N, czekanie/odblokowanie, alarm FS wolny")


if __name__ == "__main__":
    main()
