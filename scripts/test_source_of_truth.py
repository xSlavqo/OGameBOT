"""Jedno źródło prawdy: skan → zapis → decyzja z obiektu."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.game.account import store
from backend.bot.game.account.fleet_stock import (
    body_ships_total,
    fleet_scan_saved,
    resources_on_body,
    save_body_fleet,
    scan_looks_empty_vs_object,
    ships_on_body,
)
from backend.bot.game.fleet.send import pack_transports, scan_fleetdispatch
from backend.bot.game.fleet.tick import _hub_has_pack

PLANET_A = "11"
MOON_A = "91"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-truth-"))
    path = folder / "account.json"
    now = time.time()
    body = {
        "player_name": "Tester",
        "planets": {
            PLANET_A: {
                "id": PLANET_A,
                "name": "Dom",
                "galaxy": 1,
                "system": 10,
                "position": 8,
                "buildings": {"1": 10},
                "resources": {"metal": 50_000, "crystal": 40_000, "deuterium": 30_000, "energy": 50},
                "ships": {"202": 20, "203": 80},
                "ships_at": now,
                "resources_at": now,
                "temperature_max": 20,
            }
        },
        "moons": {
            MOON_A: {
                "planet_id": MOON_A,
                "name": "Dom (k)",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 9_000_000,
                "crystal": 8_000_000,
                "deuterium": 7_000_000,
                "ships": {"202": 100, "203": 200},
                "ships_at": now,
                "scanned_at": now,
            }
        },
    }
    _write_json(path, body)
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    return path


def test_decision_uses_object_not_scan() -> None:
    """Paczka i transportery liczone z obiektu, nawet gdy skan kłamie."""
    begin_test_settings()
    _use_temp()
    save_body_fleet(
        {
            "originPlanetId": MOON_A,
            "shipsOnPlanet": [{"id": 202, "number": 4}, {"id": 203, "number": 6}],
            "metalOnPlanet": 1_000,
            "crystalOnPlanet": 1_000,
            "deuteriumOnPlanet": 1_000,
            "scanned_at": time.time(),
        },
        source="test",
    )
    cargo = {"metal": 50_000, "crystal": 0, "deuterium": 0}
    assert _hub_has_pack(MOON_A, cargo) is False
    ships = pack_transports(
        {"metal": 100, "crystal": 0, "deuterium": 0},
        [{"id": int(sid), "number": n} for sid, n in ships_on_body(MOON_A).items()],
        {"202": {"baseCargoCapacity": 5000}, "203": {"baseCargoCapacity": 25000}},
    )
    assert ships.get(203) == 1, ships
    stock = resources_on_body(MOON_A)
    assert int(stock["metal"]) == 1000, stock


def test_failed_save_blocks_click() -> None:
    """Gdy zapis obiektu pada, skan oznacza brak zapisu — wysyłka nie klika."""
    begin_test_settings()
    _use_temp()
    page = MagicMock()
    page.evaluate.return_value = {
        "originPlanetId": PLANET_A,
        "shipsOnPlanet": [{"id": 203, "number": 10}],
        "metalOnPlanet": 10,
        "crystalOnPlanet": 10,
        "deuteriumOnPlanet": 10,
    }
    notes: list[str] = []

    def _boom(*_a, **_k):
        raise OSError("dysk padł")

    def _note(msg, *args, **_k):
        notes.append(str(msg) % args if args else str(msg))

    with (
        patch("backend.bot.game.account.fleet_stock.save_body_fleet", side_effect=_boom),
        patch("backend.bot.game.account.fleet_stock.note_save_failed", side_effect=lambda pid: _note("nie zapisałem stanu %s, wysyłka wstrzymana", pid)),
        patch("backend.bot.game.fleet.send.human_delay"),
    ):
        scan = scan_fleetdispatch(page)
    assert scan.get("_save_ok") is False, scan
    assert fleet_scan_saved(scan) is False
    assert any("wysyłka wstrzymana" in row for row in notes), notes


def test_empty_scan_retries_before_save() -> None:
    """Pusty skan przy dużej flocie na obiekcie — drugi odczyt przed zapisem."""
    begin_test_settings()
    _use_temp()
    empty = {
        "originPlanetId": MOON_A,
        "shipsOnPlanet": [],
        "metalOnPlanet": 9_000_000,
        "crystalOnPlanet": 8_000_000,
        "deuteriumOnPlanet": 7_000_000,
    }
    full = {
        "originPlanetId": MOON_A,
        "shipsOnPlanet": [{"id": 202, "number": 100}, {"id": 203, "number": 200}],
        "metalOnPlanet": 9_000_000,
        "crystalOnPlanet": 8_000_000,
        "deuteriumOnPlanet": 7_000_000,
    }
    assert scan_looks_empty_vs_object(empty) is True
    page = MagicMock()
    page.evaluate.side_effect = [empty, full]
    with patch("backend.bot.game.fleet.send.human_delay"):
        scan = scan_fleetdispatch(page)
    assert page.evaluate.call_count == 2, page.evaluate.call_count
    assert scan.get("_save_ok") is True, scan
    assert body_ships_total(MOON_A) == 300, ships_on_body(MOON_A)


def test_resources_saved_together() -> None:
    """M/K/D jednym zapisem; nowszy odczyt wygrywa; samo D nie rusza starych M/K."""
    begin_test_settings()
    _use_temp()
    t1 = time.time()
    save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [{"id": 203, "number": 8}],
            "metalOnPlanet": 11_000,
            "crystalOnPlanet": 22_000,
            "deuteriumOnPlanet": 33_000,
            "scanned_at": t1,
        },
        source="test",
        at=t1,
    )
    planet = store.load_account().planet(PLANET_A)
    assert planet is not None
    assert int(planet.metal) == 11_000
    assert int(planet.crystal) == 22_000
    assert int(planet.deuterium) == 33_000
    assert abs(float(planet.resources_at) - t1) < 0.01

    from backend.bot.game.account.store import correct_planet_stocks

    t2 = t1 + 5
    assert correct_planet_stocks(PLANET_A, 44_000, 55_000, 66_000, now=t2)
    planet = store.load_account().planet(PLANET_A)
    assert int(planet.metal) == 44_000
    assert int(planet.crystal) == 55_000
    assert int(planet.deuterium) == 66_000
    assert abs(float(planet.resources_at) - t2) < 0.01

    save_body_fleet(
        {
            "originPlanetId": PLANET_A,
            "shipsOnPlanet": [{"id": 203, "number": 8}],
            "metalOnPlanet": 1,
            "crystalOnPlanet": 2,
            "deuteriumOnPlanet": 3,
            "scanned_at": t1,
        },
        source="test",
        at=t1,
    )
    planet = store.load_account().planet(PLANET_A)
    assert int(planet.metal) == 44_000, planet.metal
    assert int(planet.crystal) == 55_000, planet.crystal
    assert int(planet.deuterium) == 66_000, planet.deuterium

    t3 = t2 + 5
    save_body_fleet(
        {
            "originPlanetId": MOON_A,
            "shipsOnPlanet": [{"id": 203, "number": 9}],
            "metalOnPlanet": 70_000,
            "crystalOnPlanet": 80_000,
            "deuteriumOnPlanet": 90_000,
            "scanned_at": t3,
        },
        source="test",
        at=t3,
    )
    moon = store.load_account().moon(MOON_A)
    assert moon is not None
    assert int(moon.metal) == 70_000, moon.metal
    assert int(moon.crystal) == 80_000, moon.crystal
    assert int(moon.deuterium) == 90_000, moon.deuterium
    assert abs(float(getattr(moon, "resources_at", 0) or moon.at) - t3) < 0.05

    src = (ROOT / "backend/bot/game/account/fleet_stock.py").read_text(encoding="utf-8")
    assert "planet.deuterium = deut" not in src
    assert "save_hub_bar(origin, metal, crystal, deut" not in src


def test_dispatch_live_stock_from_object() -> None:
    """Plan sprzed chwili widział 100M; obiekt ma 70M → brak liczony od 70M."""
    begin_test_settings()
    from backend.bot.game.account.demand import refresh_planet_demand
    from backend.bot.game.account.orchestrator import plan_for_readers

    folder = Path(tempfile.mkdtemp(prefix="ogame-truth-demand-"))
    path = folder / "account.json"
    now = time.time()
    body = {
        "player_name": "Tester",
        "planets": {
            PLANET_A: {
                "id": PLANET_A,
                "name": "Dom",
                "galaxy": 1,
                "system": 10,
                "position": 8,
                "buildings": {
                    "1": 10, "2": 8, "3": 6, "4": 8, "12": 4, "14": 5,
                    "21": 4, "22": 6, "23": 6, "24": 5,
                },
                "ships": {"212": 10, "202": 8, "203": 20},
                "resources": {"metal": 100_000_000, "crystal": 50_000_000, "deuterium": 20_000_000, "energy": 80},
                "temperature_max": 25,
                "resources_at": now,
                "supplies_scanned": True,
                "facilities_scanned": True,
                "build_goals": [{"id": 1, "to": 14}],
            }
        },
        "moons": {
            MOON_A: {
                "planet_id": MOON_A,
                "name": "Hub",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 200_000_000,
                "crystal": 100_000_000,
                "deuterium": 80_000_000,
                "ships": {"202": 40, "203": 80},
                "ships_at": now,
                "scanned_at": now,
            }
        },
        "active_hub_id": MOON_A,
    }
    _write_json(path, body)
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    live = store.load_account()
    refresh_planet_demand(live, trips=[], now=now)
    disk = json.loads((folder / "planet_demand.json").read_text(encoding="utf-8"))
    assert isinstance(disk.get("painted"), dict) and disk["painted"].get("planets")
    row = (disk.get("planets") or {}).get(PLANET_A) or {}
    assert "steps" in row and "cost" in row
    assert "stock_metal" not in json.dumps(disk.get("planets") or {})

    def _drop(account):
        planet = account.planet(PLANET_A)
        planet.metal = 70_000_000
        planet.resources_at = time.time()
        return True

    store.mutate_account(_drop, save=True)
    live2 = store.load_account()
    painted = plan_for_readers(live2, who="dosył", trips=[], now=time.time())
    drow = ((painted.get("dispatch") or {}).get(PLANET_A) or {})
    assert int(drow.get("stock_metal") or 0) == 70_000_000, drow
    cost_m = int(drow.get("cost_metal") or 0)
    send_m = int(drow.get("metal") or 0)
    if cost_m > 70_000_000:
        assert send_m >= cost_m - 70_000_000 - 5_000_000, (cost_m, send_m, drow)


def test_send_paths_read_object() -> None:
    """Kod wysyłek nie liczy składu / paliwa z pól skanu."""
    files = {
        "backend/bot/game/fleet/tick.py": ["_hub_has_pack(scan", "scan.get(\"shipsOnPlanet\")", "deuteriumOnPlanet"],
        "backend/bot/game/expeditions/tick.py": ["stock_by_id(scan.get(\"shipsOnPlanet\"))", "deuteriumOnPlanet"],
        "backend/bot/game/fleet/fs_gather_send.py": ["deuteriumOnPlanet"],
        "backend/bot/game/fleet/send.py": ["have\": int(scan.get(\"deuteriumOnPlanet\")"],
    }
    for rel, needles in files.items():
        src = (ROOT / rel).read_text(encoding="utf-8")
        for needle in needles:
            assert needle not in src, f"{rel} nadal liczy z {needle}"
    send_src = (ROOT / "backend/bot/game/fleet/send.py").read_text(encoding="utf-8")
    assert "except Exception:\n        pass" not in send_src.split("def scan_fleetdispatch")[1].split("def pack_transports")[0]


def test_lead_fs_only_from_cycle() -> None:
    """Wiodący FS na dysku nie siedzi w fs_registry; karta i need czytają cykl."""
    begin_test_settings()
    from backend.bot.game.fleet import continuous_fs as cont_fs
    from backend.bot.game.fleet import fs_registry as reg
    from backend.bot.game.expeditions.need import expo_panel_payload, refresh_expo_need

    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-cycle-"))
    path = folder / "account.json"
    now = time.time()
    body = {
        "player_name": "Tester",
        "planets": {
            PLANET_A: {
                "id": PLANET_A,
                "name": "Dom",
                "galaxy": 1,
                "system": 10,
                "position": 8,
                "buildings": {"1": 10},
                "resources": {"metal": 50_000, "crystal": 40_000, "deuterium": 30_000, "energy": 50},
                "ships": {"203": 10},
                "temperature_max": 20,
            }
        },
        "moons": {
            MOON_A: {
                "planet_id": MOON_A,
                "name": "Dom (k)",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "ships": {"203": 80},
                "ships_at": now,
            }
        },
        "continuous_fs_state": {
            "phase": "flying",
            "standing_id": MOON_A,
            "partner_id": MOON_A,
            "dest_id": MOON_A,
            "sent_dest_id": MOON_A,
            "fleet_id": "fs-lead-1",
            "eta": now + 600,
            "ships_confirmed": True,
            "cargo_metal": 100,
            "cargo_crystal": 50,
            "cargo_deuterium": 25,
        },
    }
    _write_json(path, body)
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    cont_fs._ram_state = {}
    reg.reset_registry_memory()
    state = cont_fs.cycle_state()
    assert state.get("ships_confirmed") is True, state
    view = reg.sync_lead_from_cycle(state)
    disk = json.loads((folder / "fs_registry.json").read_text(encoding="utf-8"))
    roles = [str(row.get("role") or "") for row in (disk.get("flights") or [])]
    assert "wiodący" not in roles, disk
    lead = next((row for row in (view.get("flights") or []) if row.get("role") == "wiodący"), None)
    assert lead and lead.get("fleet_id") == "fs-lead-1", view
    card = reg.fs_card_payload()
    assert (card.get("lead") or {}).get("fleet_id") == "fs-lead-1", card
    live = store.load_account()
    refresh_expo_need(live, now=now)
    need_disk = json.loads((folder / "expo_need.json").read_text(encoding="utf-8"))
    assert "fs_phase" not in need_disk, need_disk
    payload = expo_panel_payload()
    assert payload.get("fs_phase") == "flying", payload
    assert abs(float(payload.get("fs_eta") or 0) - float(state.get("eta") or 0)) < 1.0, payload


def test_hub_only_from_fs() -> None:
    """Brak ustawień huba; hub = current_fs_hub_id()."""
    begin_test_settings()
    from backend.bot.core.state.settings import _DEFAULTS, settings
    from backend.bot.game.account.hub_resolve import get_active_hub_id
    from backend.bot.game.fleet.continuous_fs import current_fs_hub_id

    assert "dispatch_hub_id" not in _DEFAULTS
    assert "hub_mode" not in _DEFAULTS
    assert "hub_auto_sweep_enabled" not in _DEFAULTS
    html = (ROOT / "frontend/index.html").read_text(encoding="utf-8")
    assert "dispatch_hub_id" not in html
    assert "hub_mode" not in html
    assert "hub_auto_sweep" not in html
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = MOON_A
    _use_temp()
    live = store.load_account()
    assert get_active_hub_id(live, settings) == current_fs_hub_id(live)


def test_cleanup_moons_cache_pathfinders() -> None:
    """Brak moon_stocks/hub_stock na dysku; cache obok konta; jedna liczba Pionierów."""
    begin_test_settings()
    from backend.bot.game.account.fleet_stock import count_pathfinders
    from backend.bot.game.account.schedule import cache_path
    from backend.bot.game.expeditions.need import refresh_expo_need
    from backend.bot.game.fleet.lf_discovery import lf_discovery_panel_status

    path = _use_temp()
    live = store.load_account()
    store.mutate_account(lambda acc: True, save=True)
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert "moon_stocks" not in disk, disk.keys()
    assert "hub_stock" not in disk, disk.keys()
    assert cache_path().parent == path.parent
    n = count_pathfinders(live)
    need = refresh_expo_need(live, now=time.time())
    assert int(need.get("available_pathfinders") or 0) == n
    panel = lf_discovery_panel_status()
    assert int(panel.get("pathfinders") or 0) == n


def test_atomic_save_and_bak_restore() -> None:
    """Zapis atomowy z .bak; uszkodzony account.json wraca z kopii."""
    begin_test_settings()
    from backend.bot.core.state.json_io import bak_path, save_file_atomic

    path = _use_temp()
    store.load_account()
    store.mutate_account(lambda acc: True, save=True)
    good = json.loads(path.read_text(encoding="utf-8"))
    save_file_atomic(path, good)
    assert bak_path(path).is_file(), "brak account.json.bak po drugim zapisie"
    leftover = path.parent / "account.json.deadbeef.tmp"
    leftover.write_text("{}", encoding="utf-8")
    path.write_text("{nie-json", encoding="utf-8")
    store.reset_account_memory()
    notes: list[str] = []

    def _catch(msg, *args, **_k):
        notes.append(str(msg) % args if args else str(msg))

    from unittest.mock import patch

    with patch("backend.bot.game.account.store.logger.notify", side_effect=_catch):
        live = store.load_account()
    assert live.planet(PLANET_A) is not None
    assert any("bak" in row for row in notes), notes
    restored = json.loads(path.read_text(encoding="utf-8"))
    assert restored.get("player_name") == "Tester", restored
    assert not leftover.is_file()


if __name__ == "__main__":
    test_decision_uses_object_not_scan()
    test_failed_save_blocks_click()
    test_empty_scan_retries_before_save()
    test_resources_saved_together()
    test_dispatch_live_stock_from_object()
    test_send_paths_read_object()
    test_lead_fs_only_from_cycle()
    test_hub_only_from_fs()
    test_cleanup_moons_cache_pathfinders()
    test_atomic_save_and_bak_restore()
    print("ok")
