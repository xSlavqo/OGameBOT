"""Reguły magazynów: bez 50% cap, hub_fed wyłącza koszt > cap."""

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

from backend.bot.game.account.model import Account
from backend.bot.game.account.planner import plan_orders
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.production import storage_capacity

LAB = 31
NANITE = 15
MAG_M = 22
MAG_K = 23
TANK_D = 24


def _planet(
    pid: str,
    *,
    buildings: dict,
    metal: int,
    crystal: int,
    deuterium: int,
    goals: list,
    hourly_hint: dict | None = None,
) -> dict:
    now = time.time()
    body = {
        "id": pid,
        "name": pid,
        "galaxy": 1,
        "system": 2,
        "position": 8,
        "buildings": buildings,
        "ships": {"212": 40},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": 200,
        },
        "temperature_max": 50,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals,
        "build_queue": [],
        "ship_queue": [],
    }
    if hourly_hint:
        body["hourly"] = hourly_hint
    return body


def _account(planet: dict, *, speed: float = 1) -> Account:
    return Account.from_dict(
        {
            "player_name": "MagTest",
            "economy_speed": float(speed),
            "research_plan": [],
            "planets": {str(planet["id"]): planet},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _orders_before(orders: list, item_id: int, to_level: int) -> list:
    out = []
    for row in orders:
        if int(row.get("item_id") or 0) == int(item_id) and int(row.get("to_level") or 0) == int(
            to_level
        ):
            break
        out.append(row)
    return out


def _has_upgrade(orders: list, item_id: int, to_level: int) -> bool:
    for row in orders:
        if int(row.get("item_id") or 0) == int(item_id) and int(row.get("to_level") or 0) == int(
            to_level
        ):
            return True
    return False


def _storage_ids(orders: list) -> list[tuple[int, int]]:
    out = []
    for row in orders:
        item_id = int(row.get("item_id") or 0)
        if item_id in (MAG_M, MAG_K, TANK_D):
            out.append((item_id, int(row.get("to_level") or 0)))
    return out


def test_lab18_no_half_cap_storage() -> None:
    """Lab 18 przy capach 60,5M K / 33M D — bez Mag. K 15 i Zbiornika D 14."""
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=1.0)
    acc = _account(
        _planet(
            "lab18",
            buildings={
                "1": 24,
                "2": 25,
                "3": 24,
                "4": 20,
                "12": 0,
                "14": 10,
                "15": 6,
                "21": 4,
                "22": 15,
                "23": 14,
                "24": 13,
                "31": 17,
            },
            metal=int(cost["metal"]),
            crystal=int(cost["crystal"]),
            deuterium=int(cost["deuterium"]),
            goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
        )
    )
    planet = acc.planet("lab18")
    assert planet is not None
    assert int(planet.storage["crystal"]) == storage_capacity(14)
    assert int(planet.storage["deuterium"]) == storage_capacity(13)
    orders = plan_orders(planet, time.time(), hub_fed=True)
    before = _orders_before(orders, LAB, 18)
    assert _has_upgrade(orders, LAB, 18), orders[:8]
    assert not _has_upgrade(before, MAG_K, 15), before
    assert not _has_upgrade(before, TANK_D, 14), before


def test_nanite7_no_half_cap_storage() -> None:
    """Nanity 7 (64M M) przy capie 110,9M M — bez Mag. M 16."""
    begin_test_settings()
    cost = upgrade(NANITE, 6, 7, robotics=10, nanite=6, speed=1.0)
    acc = _account(
        _planet(
            "nan7",
            buildings={
                "1": 24,
                "2": 25,
                "3": 24,
                "4": 20,
                "12": 0,
                "14": 10,
                "15": 6,
                "21": 6,
                "22": 15,
                "23": 15,
                "24": 14,
                "31": 12,
            },
            metal=int(cost["metal"]),
            crystal=int(cost["crystal"]),
            deuterium=int(cost["deuterium"]),
            goals=[{"id": NANITE, "to": 7, "name": "Fabryka nanitów"}],
        )
    )
    planet = acc.planet("nan7")
    assert planet is not None
    assert int(planet.storage["metal"]) == storage_capacity(15)
    orders = plan_orders(planet, time.time(), hub_fed=True)
    before = _orders_before(orders, NANITE, 7)
    assert _has_upgrade(orders, NANITE, 7), orders[:8]
    assert not _has_upgrade(before, MAG_M, 16), before


def test_over_cap_depends_on_hub_fed() -> None:
    """Koszt > magazyn: nigdy nie wstawiamy magazynu pod drogi budynek."""
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=1.0)
    body = _planet(
        "over",
        buildings={
            "1": 24,
            "2": 25,
            "3": 24,
            "4": 20,
            "12": 0,
            "14": 10,
            "15": 6,
            "21": 4,
            "22": 15,
            "23": 13,
            "24": 14,
            "31": 17,
        },
        metal=int(cost["metal"]),
        crystal=min(int(cost["crystal"]) - 1, storage_capacity(13) - 1),
        deuterium=int(cost["deuterium"]),
        goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
    )
    acc_hub = _account(body)
    planet_hub = acc_hub.planet("over")
    assert planet_hub is not None
    assert int(cost["crystal"]) > int(planet_hub.storage["crystal"])
    orders_hub = plan_orders(planet_hub, time.time(), hub_fed=True)
    assert not _has_upgrade(orders_hub, MAG_K, 14), orders_hub[:8]

    acc_solo = _account(dict(body))
    planet_solo = acc_solo.planet("over")
    assert planet_solo is not None
    orders_solo = plan_orders(planet_solo, time.time(), hub_fed=False)
    assert not _has_upgrade(orders_solo, MAG_K, 14), orders_solo[:8]
    assert _has_upgrade(orders_solo, LAB, 18), orders_solo[:8]


def test_storage_hours_still_inserts() -> None:
    """Cap < 24 h produkcji nadal wstawia magazyn."""
    begin_test_settings()
    acc = _account(
        _planet(
            "hours",
            buildings={
                "1": 24,
                "2": 20,
                "3": 18,
                "4": 20,
                "12": 0,
                "14": 8,
                "15": 2,
                "21": 4,
                "22": 4,
                "23": 12,
                "24": 12,
                "31": 8,
            },
            metal=50_000,
            crystal=20_000,
            deuterium=10_000,
            goals=[{"id": 1, "to": 25, "name": "Kopalnia metalu"}],
        )
    )
    planet = acc.planet("hours")
    assert planet is not None
    cap_m = int(planet.storage["metal"])
    rate_m = int((planet.hourly or {}).get("metal") or 0)
    assert cap_m < 24 * rate_m, (cap_m, rate_m)
    orders = plan_orders(planet, time.time(), hub_fed=True)
    assert _has_upgrade(orders, MAG_M, 5), orders[:8]


def test_hub_fed_lab18_no_fake_wait_tank() -> None:
    """Jak 004: Lab 18 przy hub_fed nie wstawia Zbiornika D 14 przez czekanie na kryształ."""
    begin_test_settings()
    cost = upgrade(LAB, 17, 18, robotics=10, nanite=6, speed=10.0)
    acc = _account(
        _planet(
            "p004",
            buildings={
                "1": 26,
                "2": 28,
                "3": 27,
                "4": 14,
                "12": 0,
                "14": 10,
                "15": 6,
                "21": 6,
                "22": 16,
                "23": 14,
                "24": 13,
                "31": 17,
            },
            metal=9_912_376,
            crystal=44_306_395,
            deuterium=26_240_989,
            goals=[{"id": LAB, "to": 18, "name": "Laboratorium badawcze"}],
        ),
        speed=10,
    )
    planet = acc.planet("p004")
    assert planet is not None
    assert int(planet.storage["crystal"]) == storage_capacity(14)
    assert int(planet.storage["deuterium"]) == storage_capacity(13)
    assert int(cost["crystal"]) > int(planet.crystal)
    assert int(cost["crystal"]) < int(planet.storage["crystal"])
    orders = plan_orders(planet, time.time(), hub_fed=True)
    before = _orders_before(orders, LAB, 18)
    assert not _has_upgrade(before, TANK_D, 14), (before, orders[:8])
    assert not _has_upgrade(before, MAG_K, 15), (before, orders[:8])


def test_natural_overflow_still_inserts() -> None:
    """Cap ≥ 24 h produkcji: przepełnienie w oknie nie wstawia magazynu."""
    begin_test_settings()
    cost = upgrade(NANITE, 5, 6, robotics=10, nanite=5, speed=1.0)
    cap_m = storage_capacity(13)
    stock_m = int(0.96 * cap_m)
    assert stock_m < int(cost["metal"]) < cap_m, (stock_m, cost["metal"], cap_m)
    acc = _account(
        _planet(
            "over95",
            buildings={
                "1": 24,
                "2": 25,
                "3": 24,
                "4": 20,
                "12": 0,
                "14": 10,
                "15": 5,
                "21": 6,
                "22": 13,
                "23": 14,
                "24": 13,
                "31": 12,
            },
            metal=stock_m,
            crystal=int(cost["crystal"]) + 1_000_000,
            deuterium=int(cost["deuterium"]) + 1_000_000,
            goals=[{"id": NANITE, "to": 6, "name": "Fabryka nanitów"}],
        )
    )
    planet = acc.planet("over95")
    assert planet is not None
    orders = plan_orders(planet, time.time(), hub_fed=True)
    assert not _has_upgrade(orders, MAG_M, 14), (orders[:8], _storage_ids(orders))
    assert _has_upgrade(orders, NANITE, 6), orders[:8]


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
    from backend.web.app import create_app
    import uvicorn

    folder = Path(tempfile.mkdtemp(prefix="ogame-storage-web-"))
    path = folder / "account.json"
    path.write_text(
        json.dumps(
            {
                "player_name": "MagTest",
                "planets": {},
                "pending_transports": {"transports": {}, "needs_sync": []},
                "moons": {},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.FLEET_SLOTS_LEGACY_PATH = folder / "fleet_slots.json"
    store.DISPATCH_LAST_LEGACY_PATH = folder / "dispatch_last.json"
    store.reset_account_memory()

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="storage-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        assert "alive" in status
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def main() -> None:
    test_lab18_no_half_cap_storage()
    test_nanite7_no_half_cap_storage()
    test_over_cap_depends_on_hub_fed()
    test_storage_hours_still_inserts()
    test_hub_fed_lab18_no_fake_wait_tank()
    test_natural_overflow_still_inserts()
    test_web_panel_starts_on_free_port()
    print("OK: magazyny tylko przy cap < 24 h, krok > mag zostaje w planie, panel WWW")


if __name__ == "__main__":
    main()
