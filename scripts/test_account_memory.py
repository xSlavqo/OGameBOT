"""Etap 1: wspólny Account w pamięci, lock, brak lost-update."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.game.account import store
from backend.bot.game.account.model import Account


def _planet_body() -> dict:
    return {
        "id": "11",
        "name": "Test",
        "galaxy": 1,
        "system": 2,
        "position": 3,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time() - 10,
        "build_goals": [],
    }


def _write_seed(path: Path) -> None:
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "planets": {"11": _planet_body()},
        }
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")


def _use_temp_account() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-account-"))
    path = folder / "account.json"
    _write_seed(path)
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    return path


def test_snapshot_does_not_mutate_live() -> None:
    begin_test_settings()
    _use_temp_account()
    snap = store.load_account()
    snap.player_name = "HACK"
    planet = snap.planet("11")
    assert planet is not None
    planet.metal = 1
    live = store.load_account()
    assert live.player_name == "Tester"
    assert live.planet("11") is not None
    assert int(live.planet("11").metal) == 1000


def test_concurrent_goals_and_scan() -> None:
    begin_test_settings()
    path = _use_temp_account()
    errors: list[str] = []

    def goals() -> None:
        try:
            for i in range(40):
                def _apply(account, n=i) -> None:
                    planet = account.planet("11")
                    assert planet is not None
                    planet.build_goals = [{"id": 1, "to": 40}]

                store.mutate_account(_apply)
        except Exception as exc:
            errors.append(f"goals: {exc}")

    def scan() -> None:
        try:
            for i in range(40):
                def _apply(account, n=i) -> None:
                    planet = account.planet("11")
                    assert planet is not None
                    planet.buildings["1"] = 12 + (n % 3)
                    account.research_plan = [{"id": 113, "kind": "one", "to": 5, "name": "Energia"}]

                store.mutate_account(_apply)
        except Exception as exc:
            errors.append(f"scan: {exc}")

    t1 = threading.Thread(target=goals)
    t2 = threading.Thread(target=scan)
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errors, errors

    live = store.load_account()
    planet = live.planet("11")
    assert planet is not None
    assert planet.build_goals, "zniknęły cele budowy"
    assert int(planet.buildings.get("1") or 0) >= 12, "zniknął skan budynku"
    assert live.research_plan, "zniknął plan badań"

    disk = json.loads(path.read_text(encoding="utf-8"))
    disk_planet = (disk.get("planets") or {}).get("11") or {}
    assert disk_planet.get("build_goals"), "dysk bez celów budowy"
    assert int((disk_planet.get("buildings") or {}).get("1") or 0) >= 12
    assert disk.get("research_plan"), "dysk bez planu badań"


def test_tick_does_not_rewrite_file() -> None:
    begin_test_settings()
    path = _use_temp_account()
    store.load_account()
    before = path.stat().st_mtime_ns
    time.sleep(0.05)
    original = store.apply_landed_cargo
    store.apply_landed_cargo = lambda account=None, now=None: store.load_account()
    try:
        store.tick_account()
    finally:
        store.apply_landed_cargo = original
    after = path.stat().st_mtime_ns
    live = store.load_account()
    planet = live.planet("11")
    assert planet is not None
    assert int(planet.metal) >= 1000
    assert after == before, "tick_account zapisał account.json bez realnej zmiany"


def main() -> None:
    test_snapshot_does_not_mutate_live()
    test_concurrent_goals_and_scan()
    test_tick_does_not_rewrite_file()
    print("OK: snapshot, współbieżne mutacje, tick bez zapisu co obieg")


if __name__ == "__main__":
    main()
