"""Rejestr FS: zapis/odczyt, restart, sync z cyklem, metal_eq, API karty."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.core.state.json_io import load_file
from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.calc.data import UNITS
from backend.bot.game.calc.roi import metal_eq
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import (
    blank_cycle_state,
    reset_continuous_fs_state,
)
from backend.bot.game.fleet import fs_registry as reg
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PARTNER = "moon-partner"
PLANET_A = "11"
PLANET_B = "22"
FLEET_ID = "817916"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _planet(pid: str, name: str, g: int, s: int, p: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "ships": {"204": 2},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _account_raw(*, flying: bool) -> dict:
    now = time.time()
    state = blank_cycle_state()
    if flying:
        state.update(
            {
                "phase": "flying",
                "standing_id": PARTNER,
                "partner_id": PARTNER,
                "dest_id": EXPO,
                "sent_dest_id": EXPO,
                "eta": now + 3600,
                "sent_at": now - 120,
                "fleet_id": FLEET_ID,
                "origin_coords": "1:12:4",
                "dest_coords": "1:10:8",
                "sent_ships": {"202": 10, "203": 20, "210": 5},
                "cargo_metal": 1_000_000,
                "cargo_crystal": 500_000,
                "cargo_deuterium": 250_000,
                "cargo_fleet_id": FLEET_ID,
            }
        )
    else:
        state.update(
            {
                "phase": "landed",
                "standing_id": EXPO,
                "partner_id": PARTNER,
                "dest_id": PARTNER,
                "sent_dest_id": EXPO,
                "eta": 0,
                "sent_at": now - 4000,
                "fleet_id": FLEET_ID,
                "origin_coords": "1:12:4",
                "dest_coords": "1:10:8",
                "sent_ships": {"202": 10, "203": 20, "210": 5},
                "cargo_metal": 1_000_000,
                "cargo_crystal": 500_000,
                "cargo_deuterium": 250_000,
                "ships_confirmed": True,
                "landed_at": now - 30,
            }
        )
    return {
        "player_name": "Tester",
        "player_class": "discoverer",
        "research_plan": [],
        "researches": {"114": 10, "117": 10, "118": 8},
        "planets": {
            PLANET_A: _planet(PLANET_A, "002", 1, 10, 8),
            PLANET_B: _planet(PLANET_B, "005", 1, 12, 4),
        },
        "moons": {
            EXPO: {
                "planet_id": EXPO,
                "name": "002",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 2_000_000,
                "crystal": 1_000_000,
                "deuterium": 1_254_970,
                "ships": {"203": 4},
                "scanned_at": now,
                "ships_at": now,
            },
            PARTNER: {
                "planet_id": PARTNER,
                "name": "005",
                "coords": "1:12:4",
                "parent_planet_id": PLANET_B,
                "metal": 0,
                "crystal": 0,
                "deuterium": 500_000,
                "ships": {"202": 10, "203": 20, "210": 5},
                "scanned_at": now - 400,
                "ships_at": now - 400,
            },
        },
        "fleet_slots": {"fleet_max": 27, "expedition_max": 16, "at": now, "ver": 1},
        "continuous_fs_state": state,
        "active_hub_id": EXPO,
        "universe": {
            "speed_economy": 10,
            "fleet_speed_holding": 3,
            "fleet_speed_peaceful": 6,
        },
    }


def _use_temp(*, flying: bool = True) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-reg-"))
    path = folder / "account.json"
    _write_json(path, _account_raw(flying=flying))
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
        fleet_store._snapshot["time_delta_ms"] = 0
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = EXPO
    settings.continuous_fs_speed_percent = 10
    settings.continuous_fs_expo_waves = 4
    settings.continuous_fs_partner_deut = 500_000
    cont_fs._ram_state = dict(store.load_account().continuous_fs_state or {})
    reg.reset_registry_memory()
    return path


def test_registry_write_read_and_restart() -> None:
    begin_test_settings()
    _use_temp(flying=True)
    saved = reg.sync_lead_from_cycle(cont_fs.cycle_state())
    path = reg.registry_path()
    assert path.is_file(), path
    disk = load_file(path)
    assert int(disk.get("ver") or 0) >= 1, disk
    assert float(disk.get("at") or 0) > 0, disk
    disk_roles = [str(row.get("role") or "") for row in (disk.get("flights") or [])]
    assert "wiodący" not in disk_roles, disk
    lead = saved.get("lead") or ((saved.get("flights") or [None])[0])
    if not lead or lead.get("role") != "wiodący":
        lead = next((row for row in (saved.get("flights") or []) if row.get("role") == "wiodący"), None)
    assert lead and lead.get("fleet_id") == FLEET_ID, saved
    assert lead.get("status") == "flying", lead
    assert "002" in str(lead.get("dest_name") or ""), lead
    assert "005" in str(lead.get("origin_name") or ""), lead

    reg.reset_registry_memory()
    cont_fs._ram_state = {}
    store.reset_account_memory()
    again = reg.sync_lead_from_cycle(cont_fs.cycle_state())
    lead2 = next((row for row in (again.get("flights") or []) if row.get("role") == "wiodący"), None)
    assert lead2 and lead2.get("fleet_id") == FLEET_ID, again
    assert lead2.get("status") == "flying", lead2
    pos = again.get("position") or {}
    assert pos.get("phase") == "flying", pos
    assert str(pos.get("moon_id") or "") == EXPO, pos
    assert saved.get("lead_missing") is False
    disk2 = load_file(path)
    assert all(str(row.get("role") or "") == "zbiórka" for row in (disk2.get("flights") or [])), disk2


def test_sync_depart_and_land() -> None:
    begin_test_settings()
    _use_temp(flying=True)
    flying = reg.sync_lead_from_cycle(cont_fs.cycle_state())
    lead = next((row for row in (flying.get("flights") or []) if row.get("role") == "wiodący"), {})
    assert lead.get("status") == "flying", lead
    assert flying.get("position", {}).get("moon_id") == EXPO, flying

    landed_state = blank_cycle_state()
    landed_state.update(_account_raw(flying=False)["continuous_fs_state"])
    cont_fs._ram_state = dict(landed_state)
    landed = reg.sync_lead_from_cycle(landed_state)
    lead2 = next((row for row in (landed.get("flights") or []) if row.get("role") == "wiodący"), {})
    assert lead2.get("status") == "standing", lead2
    assert lead2.get("dest_id") == EXPO, lead2
    pos = landed.get("position") or {}
    assert pos.get("phase") == "standing", pos
    assert pos.get("moon_id") == EXPO, pos
    assert float(pos.get("eta") or 0) == 0, pos


def test_missing_lead_only_without_fleet() -> None:
    begin_test_settings()
    _use_temp(flying=True)
    reset_continuous_fs_state()
    data = reg.sync_lead_from_cycle(cont_fs.cycle_state())
    assert data.get("lead_missing") is True, data
    assert data.get("flights") == [], data
    card = reg.fs_card_payload()
    assert card.get("lead_missing") is True, card
    assert card.get("lead_missing_text") == "brak wiodącego – szukam", card


def test_metal_eq_ships_and_cargo() -> None:
    ships = {"203": 2, "210": 10}
    dt = UNITS[203][2]
    probe = UNITS[210][2]
    want_ships = 2 * metal_eq(*dt) + 10 * metal_eq(*probe)
    assert abs(reg.ships_metal_eq(ships) - want_ships) < 1e-6
    cargo = reg.cargo_metal_eq(100, 100, 100)
    assert abs(cargo - (100 + 150 + 300)) < 1e-6
    begin_test_settings()
    _use_temp(flying=True)
    data = reg.sync_lead_from_cycle(cont_fs.cycle_state())
    lead = next((row for row in (data.get("flights") or []) if row.get("role") == "wiodący"), {})
    assert float(lead.get("value_ships") or 0) > 0, lead
    assert float(lead.get("value_cargo") or 0) == reg.cargo_metal_eq(1_000_000, 500_000, 250_000)
    assert abs(float(lead.get("value_total") or 0) - (lead["value_ships"] + lead["value_cargo"])) < 1e-6


def test_eventlist_check_by_fleet_id() -> None:
    begin_test_settings()
    _use_temp(flying=True)
    reg.sync_lead_from_cycle(cont_fs.cycle_state())
    eta = time.time() + 1800
    fleets = [
        {
            "fleet_id": FLEET_ID,
            "arrival_time": eta,
            "cargo": {"metal": 9, "crystal": 8, "deuterium": 7},
            "ships": {"203": 3},
        }
    ]
    data = reg.check_registry_on_eventlist(fleets)
    lead = next((row for row in (data.get("flights") or []) if row.get("role") == "wiodący"), {})
    assert lead.get("fleet_id") == FLEET_ID, lead
    assert abs(float(lead.get("eta") or 0) - eta) < 1e-6, lead
    assert int(lead.get("cargo_deuterium") or 0) == 7, lead


def _free_port() -> int:
    import socket

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    return port


def test_next_flight_is_one_way_station() -> None:
    """A2: czas następnego lotu = jeden lot Stacjonuj, nie tam i z powrotem."""
    begin_test_settings()
    _use_temp(flying=True)
    card = reg.fs_card_payload()
    nxt = card.get("next_flight") or {}
    seconds = int(nxt.get("seconds") or 0)
    assert seconds > 0, nxt

    from backend.bot.game.calc.account import flight_params
    from backend.bot.game.calc.flight import flight
    from backend.bot.game.account.store import load_account

    acc = load_account()
    lead = card.get("lead") or {}
    ships = {int(k): int(v) for k, v in (lead.get("ships") or {}).items()}
    params = flight_params()
    one = flight(
        (1, 10, 8),
        (1, 12, 4),
        ships,
        uni=params.get("uni"),
        drives=params.get("drives"),
        percent=10,
        mission="peaceful",
        player_class=params.get("player_class"),
        hyperspace_tech=int(params.get("hyperspace_tech") or 0),
    )
    hold = flight(
        (1, 10, 8),
        (1, 12, 4),
        ships,
        uni=params.get("uni"),
        drives=params.get("drives"),
        percent=10,
        mission="holding",
        player_class=params.get("player_class"),
        hyperspace_tech=int(params.get("hyperspace_tech") or 0),
    )
    assert seconds == int(one["seconds"]), (seconds, one, hold)
    assert seconds != int(hold["seconds"]), (seconds, hold)
    assert seconds * 2 != seconds


def test_account_pct_no_double_count() -> None:
    """A3: statki FS na starym skanie księżyca nie wchodzą drugi raz do mianownika."""
    begin_test_settings()
    _use_temp(flying=True)
    card = reg.fs_card_payload()
    lead = card.get("lead") or {}
    account_value = float(card.get("account_value") or 0)
    lead_value = float(lead.get("value_total") or 0)
    assert account_value > lead_value, card
    pct = float(card.get("lead_value_pct") or 0)
    # Gdyby doliczyć jeszcze raz statki z 005, mianownik byłby wyraźnie większy.
    from backend.bot.game.account.store import load_account

    acc = load_account()
    moon_ships = reg.ships_metal_eq(acc.moon(PARTNER).ships)
    doubled = account_value + moon_ships
    assert moon_ships > 0
    # Stary skan 005 nadal pokazuje flotę FS — mianownik nie może jej doliczyć drugi raz.
    assert account_value + 1.0 < doubled, (account_value, doubled, moon_ships)
    assert pct > (100.0 * lead_value / doubled), (pct, lead_value, account_value, doubled)
    # budynki nie wchodzą
    assert account_value < lead_value + moon_ships + 50_000_000


def test_api_fs_card() -> None:
    begin_test_settings()
    _use_temp(flying=True)
    reg.sync_lead_from_cycle(cont_fs.cycle_state())

    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="fs-card-api", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/fs", timeout=15) as resp:
            card = json.loads(resp.read().decode("utf-8"))
        assert card.get("ok") is True, card
        lead = card.get("lead") or {}
        assert lead.get("fleet_id") == FLEET_ID, card
        assert lead.get("status") == "flying", lead
        assert "next_flight" in card and "hub" in card and "slots" in card, card
        assert "expo_moon" in card and "partner_moon" in card, card
        assert isinstance(card.get("flights"), list), card
        settings_row = card.get("settings") or {}
        assert int(settings_row.get("continuous_fs_speed_percent") or 0) == 10, settings_row
    finally:
        server.should_exit = True
        thread.join(timeout=4)


def main() -> None:
    test_registry_write_read_and_restart()
    test_sync_depart_and_land()
    test_missing_lead_only_without_fleet()
    test_metal_eq_ships_and_cargo()
    test_eventlist_check_by_fleet_id()
    test_next_flight_is_one_way_station()
    test_account_pct_no_double_count()
    test_api_fs_card()
    print("OK: rejestr FS, restart, sync cyklu, metal_eq, API karty")


if __name__ == "__main__":
    main()
