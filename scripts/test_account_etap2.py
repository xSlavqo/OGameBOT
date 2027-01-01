"""Etap 2: hub i TAM w Account — migracja, atomowy zapis, panel WWW."""

from __future__ import annotations

import json
import socket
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

from backend.bot.game.account import store
from backend.bot.game.account.hub_scan import save_hub_bar
from backend.bot.game.account.model import Account
from backend.bot.game.fleet_watch import pending_transports
from backend.bot.game.fleet_watch import store as fleet_store


HUB_ID = "moon-1"
PLANET_ID = "11"


def _planet_body() -> dict:
    return {
        "id": PLANET_ID,
        "name": "Test",
        "galaxy": 1,
        "system": 2,
        "position": 3,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _hub_body() -> dict:
    return {
        "id": HUB_ID,
        "metal": 50000,
        "crystal": 20000,
        "deuterium": 8000,
        "scanned_at": time.time() - 30,
        "prev_metal": 50000,
        "prev_crystal": 20000,
        "prev_deuterium": 8000,
        "prev_scanned_at": time.time() - 60,
        "storage_metal": 10000,
        "storage_crystal": 10000,
        "storage_deuterium": 10000,
        "landed_keys": ["e:old"],
        "pending_lands": [],
    }


def _pending_body() -> dict:
    return {
        "transports": {
            "e:fly": {
                "key": "e:fly",
                "planet_id": PLANET_ID,
                "coords": "1:2:3",
                "eta": time.time() + 600,
                "metal": 100,
                "crystal": 50,
                "deuterium": 20,
            }
        },
        "needs_sync": [PLANET_ID],
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _use_temp(*, with_fields: bool = False, migrate: bool = True) -> dict[str, Path]:
    folder = Path(tempfile.mkdtemp(prefix="ogame-etap2-"))
    account_path = folder / "account.json"
    hub_path = folder / "hub_stock.json"
    pending_path = folder / "pending_transports.json"
    raw = {
        "player_name": "Tester",
        "research_plan": [],
        "planets": {PLANET_ID: _planet_body()},
        "moons": {
            HUB_ID: {
                "planet_id": HUB_ID,
                "name": "Hub",
                "coords": "1:2:3",
                **_hub_body(),
            }
        },
        "active_hub_id": HUB_ID,
        "pending_transports": _pending_body() if migrate and not with_fields else {"transports": {}, "needs_sync": []},
    }
    if with_fields:
        raw["moons"][HUB_ID]["metal"] = 1
        raw["moons"][HUB_ID]["crystal"] = 2
        raw["moons"][HUB_ID]["deuterium"] = 3
        raw["pending_transports"] = {"transports": {}, "needs_sync": []}
    _write_json(account_path, raw)
    store.ACCOUNT_PATH = account_path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    pending_transports._startup_done = False
    return {
        "folder": folder,
        "account": account_path,
        "hub": hub_path,
        "pending": pending_path,
    }


def _file_stamp(path: Path) -> tuple[int, str]:
    if not path.is_file():
        return 0, ""
    return path.stat().st_mtime_ns, path.read_text(encoding="utf-8")


def test_migration_from_legacy_files() -> None:
    begin_test_settings()
    paths = _use_temp(with_fields=False, migrate=True)
    live = store.load_account()
    assert live.hub_stock.get("id") == HUB_ID
    assert int(live.hub_stock.get("metal") or 0) == 50000
    assert live.hub_stock.get("landed_keys") == ["e:old"]
    trans = (live.pending_transports or {}).get("transports") or {}
    assert "e:fly" in trans
    assert PLANET_ID in ((live.pending_transports or {}).get("needs_sync") or [])

    disk = json.loads(paths["account"].read_text(encoding="utf-8"))
    assert "hub_stock" not in disk
    assert "moon_stocks" not in disk
    assert "pending_transports" in disk
    assert int(((disk.get("moons") or {}).get(HUB_ID) or {}).get("metal") or 0) == 50000
    assert "e:fly" in ((disk.get("pending_transports") or {}).get("transports") or {})


def test_migration_skips_when_fields_exist() -> None:
    begin_test_settings()
    paths = _use_temp(with_fields=True, migrate=True)
    live = store.load_account()
    assert int(live.hub_stock.get("metal") or 0) == 1
    assert not ((live.pending_transports or {}).get("transports") or {})
    disk = json.loads(paths["account"].read_text(encoding="utf-8"))
    assert int(((disk.get("moons") or {}).get(HUB_ID) or {}).get("metal") or 0) == 1


def test_send_is_atomic() -> None:
    begin_test_settings()
    paths = _use_temp(with_fields=False, migrate=True)
    store.load_account()
    hub_before = _file_stamp(paths["hub"])
    pending_before = _file_stamp(paths["pending"])

    key = store.record_sent_delivery(
        hub_id=HUB_ID,
        hub_is_moon=True,
        dest_planet_id=PLANET_ID,
        dest_coords="1:2:3",
        cargo={"metal": 1000, "crystal": 400, "deuterium": 100},
        eta=time.time() + 120,
        key="send:test",
    )
    assert key == "send:test"
    live = store.load_account()
    assert int(live.hub_stock.get("metal") or 0) == 49000
    assert int(live.hub_stock.get("crystal") or 0) == 19600
    assert int(live.hub_stock.get("deuterium") or 0) == 7900
    row = ((live.pending_transports or {}).get("transports") or {}).get("send:test") or {}
    assert int(row.get("metal") or 0) == 1000
    assert str(row.get("planet_id") or "") == PLANET_ID

    disk = json.loads(paths["account"].read_text(encoding="utf-8"))
    assert int(((disk.get("moons") or {}).get(HUB_ID) or {}).get("metal") or 0) == 49000
    assert "send:test" in ((disk.get("pending_transports") or {}).get("transports") or {})


def test_land_is_atomic() -> None:
    begin_test_settings()
    paths = _use_temp(with_fields=False, migrate=True)
    store.load_account()
    hub_before = _file_stamp(paths["hub"])
    pending_before = _file_stamp(paths["pending"])

    landed_at = time.time() - 5
    fleet_store._landed_transports = [
        {
            "event_id": "fly",
            "mission_type": 3,
            "return_flight": False,
            "arrival_time": landed_at,
            "dest_coords": "1:2:3",
            "origin_coords": "9:9:9",
            "cargo": {"Metal": 100, "Kryształ": 50, "Deuter": 20},
        }
    ]
    before = store.load_account()
    planet = before.planet(PLANET_ID)
    assert planet is not None
    metal0 = int(planet.metal)

    store.apply_landed_cargo(now=time.time())
    live = store.load_account()
    planet = live.planet(PLANET_ID)
    assert planet is not None
    assert int(planet.metal) == metal0 + 100
    assert int(planet.crystal) == int(before.planet(PLANET_ID).crystal) + 50
    trans = (live.pending_transports or {}).get("transports") or {}
    assert "e:fly" not in trans, "dolot ma zdjąć wpis TAM z pending"

    disk = json.loads(paths["account"].read_text(encoding="utf-8"))
    disk_planet = (disk.get("planets") or {}).get(PLANET_ID) or {}
    disk_res = disk_planet.get("resources") or {}
    assert int(disk_res.get("metal") or 0) == metal0 + 100
    assert "e:fly" not in ((disk.get("pending_transports") or {}).get("transports") or {})
    assert not paths["hub"].is_file()
    assert not paths["pending"].is_file()
    fleet_store._landed_transports = []


def test_no_writes_to_legacy_files() -> None:
    begin_test_settings()
    paths = _use_temp(with_fields=False, migrate=True)
    store.load_account()
    hub_before = _file_stamp(paths["hub"])
    pending_before = _file_stamp(paths["pending"])

    import backend.bot.game.account.hub_scan as hub_scan

    hub_scan.hub_id = lambda: HUB_ID
    assert save_hub_bar(HUB_ID, 51000, 21000, 9000)
    pending_transports.persist_from_fleets(
        [
            {
                "event_id": "99",
                "mission_type": 3,
                "return_flight": False,
                "arrival_time": time.time() + 300,
                "dest_coords": "1:2:3",
                "origin_coords": "4:5:6",
                "cargo": {"Metal": 10, "Kryształ": 5, "Deuter": 1},
            }
        ]
    )
    pending_transports.remove_transport("e:fly")
    bar = store.load_account().hub_stock
    assert int(bar.get("metal") or 0) == 51000

    live = store.load_account()
    assert int(live.hub_stock.get("metal") or 0) == 51000
    assert "e:99" in ((live.pending_transports or {}).get("transports") or {})
    assert not paths["hub"].is_file(), "kod odtworzył hub_stock.json"
    assert not paths["pending"].is_file(), "kod odtworzył pending_transports.json"

    hub_src = (ROOT / "backend" / "bot" / "game" / "account" / "hub_scan.py").read_text(encoding="utf-8")
    pending_src = (ROOT / "backend" / "bot" / "game" / "fleet_watch" / "pending_transports.py").read_text(
        encoding="utf-8"
    )
    assert "save_file_atomic" not in hub_src
    assert "save_file_atomic" not in pending_src
    assert "hub_stock.json" not in hub_src
    assert "pending_transports.json" not in pending_src


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_web_panel_starts_on_free_port() -> None:
    begin_test_settings()
    _use_temp(with_fields=False, migrate=True)
    store.load_account()

    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="etap2-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        assert "alive" in status
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/account", timeout=5) as resp:
            account = json.loads(resp.read().decode("utf-8"))
        assert "hub_stock" in account
        assert "pending_transports" in account
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/account/dispatch", timeout=5) as resp:
            dispatch = json.loads(resp.read().decode("utf-8"))
        assert dispatch.get("ok") is True
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/fleets", timeout=5) as resp:
            fleets = json.loads(resp.read().decode("utf-8"))
        assert "fleets" in fleets
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def main() -> None:
    test_migration_from_legacy_files()
    test_migration_skips_when_fields_exist()
    test_send_is_atomic()
    test_land_is_atomic()
    test_no_writes_to_legacy_files()
    test_web_panel_starts_on_free_port()
    print("OK: migracja, atomowy send/land, brak zapisów legacy, panel WWW")


if __name__ == "__main__":
    main()
