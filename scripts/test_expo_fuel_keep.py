"""Paliwo wypraw: zapis po lądowaniu FS, wzór 1,5 × fale × 4, panel tylko czyta."""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

LOG_DIR = begin_test_logs()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.expeditions.compose import expo_split_keep_dispatch, resolve_ship_modes
from backend.bot.game.expeditions.need import expo_panel_payload, need_path, refresh_expo_need
from backend.bot.game.expeditions.top1 import effective_top1_points
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import (
    _formula_one_expo_deut,
    blank_cycle_state,
    estimate_wave_deut_info,
)
from backend.bot.game.fleet.fuel_wait import (
    expo_keep_deut,
    expo_wave_deut,
    forget_expo_consumption_ram,
    last_expo_consumption,
    remember_expo_consumption,
    reset_fuel_wait_state,
)
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PLANET = "11"
FUEL = 21_952
SLOTS = 17
KEEP = 2_239_104


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-expo-fuel-"))
    path = folder / "account.json"
    now = time.time()
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "economy_speed": 1,
            "researches": {"114": 10, "115": 10, "117": 10, "118": 10},
            "universe": {"systems": 499},
            "fleet_slots": {"fleet_max": 20, "expedition_max": SLOTS},
            "planets": {
                PLANET: {
                    "id": PLANET,
                    "name": "Dom",
                    "galaxy": 3,
                    "system": 100,
                    "position": 8,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
                    "temperature_max": 20,
                }
            },
            "moons": {
                EXPO: {
                    "planet_id": EXPO,
                    "name": "002 (k)",
                    "coords": "3:100:8",
                    "parent_planet_id": PLANET,
                    "metal": 1000,
                    "crystal": 1000,
                    "deuterium": 3_000_000,
                    "ships": {"202": 40, "203": 200, "204": 20, "210": 20, "219": 20},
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
    settings.expedition_slots_limit = SLOTS
    settings.expedition_speed_percent = 100
    reset_fuel_wait_state()
    cont_fs._ram_state = {}
    return path


def _land_fs() -> None:
    state = blank_cycle_state()
    state["phase"] = "landed"
    state["standing_id"] = EXPO
    state["sent_dest_id"] = EXPO
    state["landed_at"] = time.time()
    state["ships_confirmed"] = True
    state["window_open"] = True
    cont_fs._save_state(state)


def test_formula_example() -> None:
    assert expo_wave_deut(FUEL, SLOTS) == FUEL * 3 * SLOTS // 2
    assert expo_keep_deut(FUEL, SLOTS, 4) == KEEP
    assert FUEL * 3 * SLOTS // 2 * 4 == KEEP


def test_saved_fuel_survives_fs_landing() -> None:
    path = _use_temp()
    remember_expo_consumption(EXPO, FUEL)
    saved_at = time.time() - 3600
    raw = json.loads(path.read_text(encoding="utf-8"))
    raw["last_expo_consumption"][EXPO]["at"] = saved_at
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.reset_account_memory()
    forget_expo_consumption_ram()
    _land_fs()
    assert last_expo_consumption(EXPO) == FUEL
    wave, src = estimate_wave_deut_info(store.load_account(), EXPO, SLOTS)
    assert src == "pamięć", src
    assert wave == expo_wave_deut(FUEL, SLOTS)
    data = refresh_expo_need(store.load_account())
    assert int(data.get("wave_d") or 0) == expo_wave_deut(FUEL, SLOTS)
    assert int(data.get("deut_need") or 0) == KEEP


def test_no_save_uses_calculator() -> None:
    _use_temp()
    live = store.load_account()
    moon = live.moon(EXPO)
    stock = {int(k): int(v) for k, v in (moon.ships or {}).items()}
    modes = resolve_ship_modes(
        expedition_ships=settings.expedition_ships,
        allow_ships=settings.expedition_allow_ships,
        send_probe=bool(settings.expedition_send_probe),
        send_explorer=bool(settings.expedition_send_explorer),
    )
    fleets, _left = expo_split_keep_dispatch(
        expo_slots=SLOTS,
        stock=stock,
        ship_modes=modes,
        use_cargo_cap=True,
        hyperspace_tech=int(live.research(114)),
        player_class=str(live.player_class or "none"),
        economy_speed=float(live.economy_speed or 1) or 1.0,
        top1_points=effective_top1_points(),
        lf_bonus_pct=float(settings.expedition_lf_resource_bonus_pct or 0.0),
    )
    assert fleets, fleets
    one = _formula_one_expo_deut(fleets[0], galaxy=3, home_system=100, home_pos=8)
    assert one > 0, one
    wave, src = estimate_wave_deut_info(live, EXPO, SLOTS)
    assert src == "wzór", (src, wave)
    assert wave == expo_wave_deut(one, SLOTS)
    data = refresh_expo_need(live)
    assert int(data.get("deut_need") or 0) == expo_keep_deut(one, SLOTS, 4)


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_status_reads_file_only() -> None:
    _use_temp()
    remember_expo_consumption(EXPO, FUEL)
    refresh_expo_need(store.load_account())
    path = need_path()
    before = path.read_bytes()
    mtime = path.stat().st_mtime
    src = (ROOT / "backend/bot/game/expeditions/need.py").read_text(encoding="utf-8")
    panel_fn = src.split("def expo_panel_payload", 1)[1]
    assert "refresh_expo_need" not in panel_fn
    app_src = (ROOT / "backend/web/app.py").read_text(encoding="utf-8")
    assert "refresh_expo_need" not in app_src

    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    def _boom(*_a, **_k):
        raise AssertionError("panel nie powinien wołać refresh_expo_need")

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="fuel-status", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel testowy nie wstał"
    try:
        with patch("backend.bot.game.expeditions.need.refresh_expo_need", side_effect=_boom):
            for _ in range(8):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                need = payload.get("expo_need") or {}
                assert int(need.get("deut_need") or 0) == KEEP, need
        after = path.read_bytes()
        assert after == before
        assert path.stat().st_mtime == mtime
        payload = expo_panel_payload()
        assert int(payload.get("deut_need") or 0) == KEEP
    finally:
        server.should_exit = True
        thread.join(timeout=4)


def test_fuel_log_not_repeated() -> None:
    _use_temp()
    remember_expo_consumption(EXPO, FUEL)
    _land_fs()
    log_path = LOG_DIR / "bot.log"
    before = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    for _ in range(40):
        last_expo_consumption(EXPO)
        expo_panel_payload()
    after = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    added = after[len(before) :]
    assert "paliwo ekspo starsze" not in added
    assert added.count("Paliwo wypraw:") == 0, added
    remember_expo_consumption(EXPO, FUEL)
    again = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    assert again.count("Paliwo wypraw:") == after.count("Paliwo wypraw:")


def test_panel_js_serial_poll() -> None:
    js = (ROOT / "frontend/js/panel.js").read_text(encoding="utf-8")
    assert "function startSerialPoll" in js
    assert "startSerialPoll(refreshStatus, 1000)" in js
    assert "setInterval(refreshStatus, 1000)" not in js


def main() -> None:
    test_formula_example()
    test_saved_fuel_survives_fs_landing()
    test_no_save_uses_calculator()
    test_status_reads_file_only()
    test_fuel_log_not_repeated()
    test_panel_js_serial_poll()
    print("OK: paliwo wypraw, wzór 1,5, panel tylko czyta, log bez powtórzeń")


if __name__ == "__main__":
    main()
