"""expo_need.json: atomowy zapis, FS z pliku, fallback, zgodność ze starą ścieżką."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.expeditions.need import (
    fs_need_from_file_or_fallback,
    load_expo_need,
    need_path,
    refresh_expo_need,
)
from backend.bot.game.fleet.continuous_fs import (
    EXPO_WAVE_KEEP,
    estimate_wave_deut_info,
    expo_wave_keep_ships,
)
from backend.bot.game.fleet.fuel_wait import remember_expo_consumption, reset_fuel_wait_state
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PLANET = "11"


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-expo-need-"))
    path = folder / "account.json"
    now = time.time()
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "economy_speed": 1,
            "researches": {"114": 10},
            "universe": {"systems": 499},
            "fleet_slots": {"fleet_max": 10, "expedition_max": 4},
            "planets": {
                PLANET: {
                    "id": PLANET,
                    "name": "Dom",
                    "galaxy": 1,
                    "system": 10,
                    "position": 8,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
                    "temperature_max": 20,
                }
            },
            "moons": {
                EXPO: {
                    "planet_id": EXPO,
                    "name": "Ekspo",
                    "coords": "1:10:8",
                    "parent_planet_id": PLANET,
                    "metal": 1000,
                    "crystal": 1000,
                    "deuterium": 900_000,
                    "ships": {"202": 20, "203": 80, "204": 10, "210": 4},
                    "ships_at": now,
                    "scanned_at": now,
                }
            },
            "active_hub_id": EXPO,
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = now
    settings.expedition_enabled = True
    settings.expedition_home_planet_id = EXPO
    settings.continuous_fs_expo_moon_id = EXPO
    settings.continuous_fs_enabled = True
    settings.expedition_slots_limit = 4
    reset_fuel_wait_state()
    return path


def test_file_has_at_ver_and_atomic_write() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    data = refresh_expo_need(live, now=now)
    path = need_path()
    assert path.is_file(), path
    leftovers = list(path.parent.glob("expo_need.json*.tmp"))
    assert leftovers == [], leftovers
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert float(disk.get("at") or 0) == now
    assert int(disk.get("ver") or 0) >= 1
    assert disk.get("moon_id") == EXPO
    assert str(disk.get("moon_name") or "").endswith("(k)"), disk.get("moon_name")
    assert int(disk.get("waves_keep") or 0) == EXPO_WAVE_KEEP
    assert int(disk.get("deut_need") or 0) == int(disk.get("wave_d") or 0) * EXPO_WAVE_KEEP
    assert disk.get("source") in ("pomiar", "wzór", "awaryjny")
    src = (ROOT / "backend/bot/game/expeditions/need.py").read_text(encoding="utf-8")
    assert "save_file_atomic" in src
    again = refresh_expo_need(live, now=now + 1)
    assert int(again.get("ver") or 0) == int(data.get("ver") or 0) + 1


def test_file_matches_old_path() -> None:
    _use_temp()
    remember_expo_consumption(EXPO, 28_000)
    live = store.load_account()
    data = refresh_expo_need(live, now=time.time())
    wave, src = estimate_wave_deut_info(live, EXPO, 4)
    assert int(data.get("wave_d") or 0) == int(wave)
    assert int(data.get("deut_need") or 0) == int(wave) * EXPO_WAVE_KEEP
    assert int(data.get("cargo_target_wave") or 0) > 0
    got = {int(k): int(v) for k, v in (data.get("ships_need") or {}).items()}
    assert got, got
    # cel fali, nie ostatni lot: przy małym zapasie cel i tak liczy pełne sloty
    assert int(data.get("flights") or 0) == 4
    assert data.get("source") == ("pomiar" if src == "pamięć" else src)


def test_fs_reads_file() -> None:
    _use_temp()
    remember_expo_consumption(EXPO, 28_000)
    live = store.load_account()
    data = refresh_expo_need(live, now=time.time())
    stock = {202: 20, 203: 80, 204: 10, 210: 4}

    def _boom(*_args, **_kwargs):
        raise AssertionError("FS nie powinien liczyć starego wzoru przy świeżym pliku")

    with (
        patch("backend.bot.game.fleet.continuous_fs.estimate_wave_deut_info", side_effect=_boom),
        patch("backend.bot.game.fleet.continuous_fs.expo_wave_keep_ships", side_effect=_boom),
    ):
        wave, src, ships = fs_need_from_file_or_fallback(live, EXPO, 4, stock)
    assert wave == int(data.get("wave_d") or 0)
    assert src == data.get("source")
    want = {int(k): int(v) for k, v in (data.get("fs_keep") or {}).items()}
    assert ships == want
    fs_src = (ROOT / "backend/bot/game/fleet/continuous_fs.py").read_text(encoding="utf-8")
    assert "fs_need_from_file_or_fallback" in fs_src
    assert "resolve_fs_wave_deut" in fs_src


def test_missing_file_falls_back_with_log() -> None:
    _use_temp()
    remember_expo_consumption(EXPO, 28_000)
    live = store.load_account()
    path = need_path()
    if path.is_file():
        path.unlink()
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    stock = {202: 20, 203: 80, 204: 10, 210: 4}
    with patch("backend.bot.game.expeditions.need.logger.info", side_effect=_catch):
        wave, src, ships = fs_need_from_file_or_fallback(live, EXPO, 4, stock)
    old_wave, old_src = estimate_wave_deut_info(live, EXPO, 4)
    assert wave == old_wave
    assert src == ("pomiar" if old_src == "pamięć" else old_src)
    assert isinstance(ships, dict)
    assert any("fallback FS" in row and "brak pliku" in row for row in logs), logs
    disk = load_expo_need()
    assert int(disk.get("cargo_target_wave") or 0) > 0
    assert disk.get("moon_id") == EXPO


def main() -> None:
    test_file_has_at_ver_and_atomic_write()
    test_file_matches_old_path()
    test_fs_reads_file()
    test_missing_file_falls_back_with_log()
    print("OK: expo_need.json atomowo, FS z pliku, fallback, zgodność ze starą ścieżką")


if __name__ == "__main__":
    main()
