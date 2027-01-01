"""Jeden zapis kupki i statków księżyca: bramka, odjęcie ładunku, brak zapisów z boku."""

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
from backend.bot.game.account.hub_queue import remember_hub_ships
from backend.bot.game.account.hub_scan import save_from_bar, save_from_fleet_scan, save_hub_bar
from backend.bot.game.account.model import Account
from backend.bot.game.account.store import load_account, record_sent_delivery

MOON = "moon-hub"
PLANET = "11"

# Tylko model (obiekt) i hub_scan (jedyna warstwa zapisu) mogą ruszać pola księżyca.
_ALLOW_WRITE = {
    Path("backend/bot/game/account/model.py"),
    Path("backend/bot/game/account/hub_scan.py"),
}
_WRITE_MARKS = (
    "moon.metal =",
    "moon.crystal =",
    "moon.deuterium =",
    "moon.ships =",
    "moon.ships_at =",
    "moon.at =",
    "write_moon_stock(",
)


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-moon-write-"))
    path = folder / "account.json"
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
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
                MOON: {
                    "planet_id": MOON,
                    "name": "Hub",
                    "coords": "1:10:8",
                    "parent_planet_id": PLANET,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 0,
                }
            },
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    return path


def test_modules_do_not_write_moon_fields_directly() -> None:
    """Ekspo, dosył, FS, pasek i zwózka nie piszą kupki/statków księżyca z pominięciem bramki."""
    hits: list[str] = []
    backend = ROOT / "backend"
    for path in backend.rglob("*.py"):
        rel = path.relative_to(ROOT)
        if rel in _ALLOW_WRITE:
            continue
        text = path.read_text(encoding="utf-8")
        for mark in _WRITE_MARKS:
            if mark in text:
                hits.append(f"{rel}: {mark}")
    assert not hits, "bezpośredni zapis księżyca:\n" + "\n".join(hits)


def test_callers_use_hub_write_api() -> None:
    """Moduły wołają zapis huba, zamiast pisać pola same."""
    files = {
        "ekspedycje": ROOT / "backend/bot/game/expeditions/tick.py",
        "pasek": ROOT / "backend/bot/game/expeditions/ui.py",
        "dosył": ROOT / "backend/bot/game/fleet/tick.py",
        "FS": ROOT / "backend/bot/game/fleet/continuous_fs.py",
        "zwózka": ROOT / "backend/bot/game/fleet/hub_sweep.py",
    }
    expo = files["ekspedycje"].read_text(encoding="utf-8")
    assert "scan_fleetdispatch" in expo
    bar = files["pasek"].read_text(encoding="utf-8")
    assert "save_from_bar" in bar
    dispatch = files["dosył"].read_text(encoding="utf-8")
    assert "save_from_bar" in dispatch and "scan_fleetdispatch" in dispatch
    fs = files["FS"].read_text(encoding="utf-8")
    assert "save_from_fleet_scan" in fs and "scan_fleetdispatch" in fs
    stock = (ROOT / "backend/bot/game/account/fleet_stock.py").read_text(encoding="utf-8")
    assert "save_from_fleet_scan" in stock and "save_moon_ships_on" in stock
    sweep = files["zwózka"].read_text(encoding="utf-8")
    assert "save_from_bar" in sweep and "commit_moon_row" in sweep
    assert "write_moon_stock" not in sweep


def test_old_scan_after_dispatch_subtract_does_not_restore_stock() -> None:
    """Po odjęciu ładunku stary skan nie przywraca kupki; świeższy skan przechodzi."""
    _use_temp()
    assert save_hub_bar(MOON, 1_000_000, 500_000, 200_000, source="pasek")
    moon = load_account().moon(MOON)
    assert moon is not None
    assert float(moon.at or 0) > 0
    assert int(moon.ver or 0) >= 1
    sent_at = time.time()
    record_sent_delivery(
        hub_id=MOON,
        hub_is_moon=True,
        dest_planet_id=PLANET,
        dest_coords="1:10:8",
        cargo={"metal": 100_000, "crystal": 50_000, "deuterium": 20_000},
        eta=sent_at + 60,
    )
    moon = load_account().moon(MOON)
    assert moon is not None
    assert int(moon.metal) == 900_000
    assert int(moon.crystal) == 450_000
    assert int(moon.deuterium) == 180_000
    after_send = float(moon.at or 0)
    assert after_send >= sent_at - 0.01

    old = {
        "originPlanetId": MOON,
        "metalOnPlanet": 1_000_000,
        "crystalOnPlanet": 500_000,
        "deuteriumOnPlanet": 200_000,
        "scanned_at": after_send - 5,
    }
    assert save_from_fleet_scan(old, MOON, source="dosył") is False
    moon = load_account().moon(MOON)
    assert moon is not None
    assert int(moon.metal) == 900_000
    assert int(moon.deuterium) == 180_000

    fresh_at = time.time()
    fresh = {
        "originPlanetId": MOON,
        "metalOnPlanet": 900_000,
        "crystalOnPlanet": 450_000,
        "deuteriumOnPlanet": 180_000,
        "scanned_at": fresh_at,
    }
    assert save_from_fleet_scan(fresh, MOON, source="ekspedycje") is True
    moon = load_account().moon(MOON)
    assert moon is not None
    assert int(moon.metal) == 900_000
    assert float(moon.at or 0) >= fresh_at - 0.01
    assert int(moon.ver or 0) >= 2

    remember_hub_ships(
        type("Hub", (), {"id": MOON, "is_moon": True})(),
        [{"id": 202, "number": 3}, {"id": 203, "number": 8}],
        scan_at=time.time(),
        source="FS",
    )
    moon = load_account().moon(MOON)
    assert moon is not None
    assert int(moon.ships.get("203") or 0) == 8
    assert float(moon.ships_at or 0) > 0
    remember_hub_ships(
        type("Hub", (), {"id": MOON, "is_moon": True})(),
        [{"id": 203, "number": 1}],
        scan_at=float(moon.ships_at) - 10,
        source="FS",
    )
    moon = load_account().moon(MOON)
    assert moon is not None
    assert int(moon.ships.get("203") or 0) == 8

    assert save_from_bar(
        {"id": MOON, "metal": 900_000, "crystal": 450_000, "deuterium": 180_000},
        source="pasek",
    )


def main() -> None:
    test_modules_do_not_write_moon_fields_directly()
    test_callers_use_hub_write_api()
    test_old_scan_after_dispatch_subtract_does_not_restore_stock()
    print("OK: jeden zapis kupki/statków księżyca, stary skan po dosyle, świeży skan")


if __name__ == "__main__":
    main()
