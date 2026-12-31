"""planet_demand.json: zapis atomowy, dosył z pliku, fallback, zgodność z plan_account()."""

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
from backend.bot.game.account.demand import (
    demand_path,
    load_planet_demand,
    painted_from_file_or_plan,
    refresh_planet_demand,
    tick_planet_demand,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account, plan_for_readers
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
PLANET = "003"


def _planet(pid: str, *, name: str, galaxy: int, system: int, position: int, metal: int) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": galaxy,
        "system": system,
        "position": position,
        "buildings": {
            "1": 10,
            "2": 8,
            "3": 6,
            "4": 8,
            "12": 4,
            "14": 5,
            "21": 4,
            "22": 6,
            "23": 6,
            "24": 5,
        },
        "ships": {"212": 10, "202": 8, "203": 20},
        "resources": {"metal": metal, "crystal": metal // 2, "deuterium": metal // 4, "energy": 80},
        "temperature_max": 25,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": [{"id": 1, "to": 14}],
        "build_queue": [],
        "ship_queue": [],
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-planet-demand-"))
    path = folder / "account.json"
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "economy_speed": 1,
            "researches": {"114": 8},
            "research_scanned_at": time.time(),
            "planets": {
                HUB_ID: _planet(HUB_ID, name="Hub", galaxy=1, system=1, position=1, metal=400_000),
                PLANET: _planet(PLANET, name="003", galaxy=1, system=2, position=3, metal=80),
            },
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    return path


def _dispatch_sig(painted: dict) -> dict:
    out = {}
    for pid, row in ((painted.get("dispatch") or {}).items()):
        if not isinstance(row, dict):
            continue
        out[str(pid)] = {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
            "can_send": bool(row.get("can_send")),
            "skip_code": str(row.get("skip_code") or ""),
        }
    return out


def test_file_writes_atomic_with_computed_at_ver() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    data = refresh_planet_demand(live, trips=[], now=now)
    path = demand_path()
    assert path.is_file(), path
    leftovers = list(path.parent.glob("planet_demand.json*.tmp"))
    assert leftovers == [], leftovers
    disk = json.loads(path.read_text(encoding="utf-8"))
    assert float(disk.get("computed_at") or 0) == now
    assert int(disk.get("ver") or 0) >= 1
    assert "inputs" in disk
    row = (disk.get("planets") or {}).get(PLANET) or {}
    assert float(row.get("computed_at") or 0) == now
    assert int(row.get("ver") or 0) == int(disk.get("ver") or 0)
    assert "steps" in row and "line" in row and "need_at" in row and "queues" in row
    src = (ROOT / "backend/bot/game/account/demand.py").read_text(encoding="utf-8")
    assert "save_file_atomic" in src
    again = refresh_planet_demand(live, trips=[], now=now + 1)
    assert int(again.get("ver") or 0) == int(data.get("ver") or 0) + 1


def test_file_matches_plan_account() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    painted = plan_account(live, trips=[], now=now)
    data = refresh_planet_demand(live, trips=[], now=now)
    from_file = data.get("painted") or {}
    assert _dispatch_sig(from_file) == _dispatch_sig(painted)
    file_row = (data.get("planets") or {}).get(PLANET) or {}
    plan_row = ((painted.get("planets") or {}).get(PLANET) or {}).get("demand") or {}
    send = plan_row.get("send") or {}
    line = file_row.get("line") or {}
    assert int(line.get("metal") or 0) == int(send.get("metal") or 0)
    assert int(line.get("crystal") or 0) == int(send.get("crystal") or 0)
    assert int(line.get("deuterium") or 0) == int(send.get("deuterium") or 0)
    assert len(file_row.get("steps") or []) == len(plan_row.get("steps") or [])


def test_dispatch_reads_file() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    data = refresh_planet_demand(live, trips=[], now=now)
    want = _dispatch_sig(data.get("painted") or {})

    def _boom(*_args, **_kwargs):
        raise AssertionError("dosył nie powinien liczyć plan_account przy świeżym pliku")

    with patch("backend.bot.game.account.orchestrator.plan_account", side_effect=_boom):
        painted = plan_for_readers(live, who="dosył", trips=[], now=now)
    assert _dispatch_sig(painted) == want
    tick_src = (ROOT / "backend/bot/game/fleet/tick.py").read_text(encoding="utf-8")
    assert "plan_for_readers" in tick_src
    assert 'who="dosył"' in tick_src


def test_stale_file_falls_back_with_log() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    refresh_planet_demand(live, trips=[], now=now)
    planet = live.planet(PLANET)
    assert planet is not None
    planet.resources_at = now + 30
    planet.metal = int(planet.metal) + 50_000
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    with patch("backend.bot.game.account.demand.logger.info", side_effect=_catch):
        painted = painted_from_file_or_plan(live, who="dosył", trips=[], now=now + 31)
    assert painted.get("dispatch") is not None
    assert any("fallback plan_account" in row and "dosył" in row for row in logs), logs
    assert any("wejście nowsze niż plik" in row for row in logs), logs


def test_tick_refreshes_when_input_changes() -> None:
    _use_temp()
    live = store.load_account()
    now = time.time()
    first = refresh_planet_demand(live, trips=[], now=now)
    planet = live.planet(PLANET)
    assert planet is not None
    planet.build_queue = [{"id": 1, "to": 11, "end": now + 600}]
    assert tick_planet_demand(live, now=now + 2) is True
    second = load_planet_demand()
    assert int(second.get("ver") or 0) == int(first.get("ver") or 0) + 1
    assert tick_planet_demand(live, now=now + 3) is False


def main() -> None:
    test_file_writes_atomic_with_computed_at_ver()
    test_file_matches_plan_account()
    test_dispatch_reads_file()
    test_stale_file_falls_back_with_log()
    test_tick_refreshes_when_input_changes()
    print("OK: planet_demand.json atomowo, dosył z pliku, fallback, zgodność z plan_account")


if __name__ == "__main__":
    main()
