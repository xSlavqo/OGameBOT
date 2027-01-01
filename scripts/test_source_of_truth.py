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


if __name__ == "__main__":
    test_decision_uses_object_not_scan()
    test_failed_save_blocks_click()
    test_empty_scan_retries_before_save()
    test_send_paths_read_object()
    print("ok")
