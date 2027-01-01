"""Cztery wzajemne blokady silnika OGame: schedule, dispatch, autobuild, badania."""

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

from backend.bot.game.account.locks import (
    any_lab_building_until,
    building_blocked_until,
    research_blocked_until,
    research_busy_until,
    shipyard_blocked_until,
    shipyard_busy_until,
    shipyard_locked_by_building_until,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.planner import plan_orders
from backend.bot.game.account.research_plan import lab_status, need_now
from backend.bot.game.account.schedule import (
    _scheme_fingerprint,
    pick_visit_batch,
    request_and_schedule,
)

LAB = 31
NANITE = 15
YARD = 21
ROBOT = 14
MINE = 1
SAT = 212
DT = 203


def _planet(
    pid: str,
    *,
    name: str,
    goals: list | None = None,
    metal: int = 50_000_000,
    lab: int = 8,
    nanite: int = 2,
    yard: int = 6,
    robot: int = 8,
    mine: int = 10,
) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": 1,
        "system": 2,
        "position": 8,
        "buildings": {
            "1": mine,
            "2": 8,
            "3": 6,
            "4": 12,
            "12": 4,
            "14": robot,
            "15": nanite,
            "21": yard,
            "22": 16,
            "23": 16,
            "24": 14,
            "31": lab,
        },
        "ships": {"212": 20, "203": 10},
        "resources": {
            "metal": metal,
            "crystal": metal // 2,
            "deuterium": metal // 4,
            "energy": 200,
        },
        "temperature_max": 30,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals or [],
        "build_queue": [],
        "ship_queue": [],
    }


def _account(
    planets: dict,
    *,
    research_queue: list | None = None,
    research_plan: list | None = None,
) -> Account:
    return Account.from_dict(
        {
            "player_name": "Locks",
            "economy_speed": 1,
            "research_plan": research_plan or [],
            "research_queue": research_queue or [],
            "planets": planets,
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _first_building(orders: list) -> dict | None:
    for row in orders:
        if str(row.get("kind") or "building") == "ship":
            continue
        if int(row.get("item_id") or 0) == SAT:
            continue
        if row.get("paid"):
            continue
        return row
    return None


def _first_ship(orders: list) -> dict | None:
    for row in orders:
        if str(row.get("kind") or "") == "ship" or int(row.get("item_id") or 0) == SAT:
            if row.get("paid"):
                continue
            return row
    return None


def _ids(orders: list) -> list[int]:
    out = []
    for row in orders:
        if row.get("paid"):
            continue
        if str(row.get("kind") or "building") == "ship":
            continue
        out.append(int(row.get("item_id") or 0))
    return out


def test_locks_leaf_functions() -> None:
    begin_test_settings()
    now = time.time()
    acc = _account(
        {
            "p1": _planet("p1", name="A", goals=[{"id": LAB, "to": 9}]),
            "p2": _planet("p2", name="B"),
        },
        research_queue=[
            {"id": 113, "name": "Energia", "to": 12, "start": now, "end": now + 3600, "paid": True}
        ],
    )
    p1 = acc.planet("p1")
    p2 = acc.planet("p2")
    assert research_busy_until(acc, now) > now + 3500
    until, why = building_blocked_until(acc, p1, LAB, now)
    assert until > now + 3500, (until, why)
    assert "badanie" in why
    until14, why14 = building_blocked_until(acc, p1, ROBOT, now)
    assert until14 <= now + 1e-6, (until14, why14)

    p2.build_queue = [
        {"id": LAB, "name": "Lab", "to": 9, "start": now, "end": now + 1800, "paid": True}
    ]
    assert any_lab_building_until(acc, now) > now + 1700
    r_until, r_why = research_blocked_until(acc, now)
    assert r_until > now + 1700, (r_until, r_why)

    p1.ship_queue = [
        {"id": DT, "name": "DT", "quantity": 5, "start": now, "end": now + 2400, "paid": True}
    ]
    assert shipyard_busy_until(p1, now) > now + 2300
    n_until, n_why = building_blocked_until(acc, p1, NANITE, now)
    y_until, y_why = building_blocked_until(acc, p1, YARD, now)
    assert n_until > now + 2300, (n_until, n_why)
    assert y_until > now + 2300, (y_until, y_why)
    rbt, _ = building_blocked_until(acc, p1, ROBOT, now)
    assert rbt <= now + 1e-6

    p1.ship_queue = []
    p1.build_queue = [
        {"id": NANITE, "name": "Nanity", "to": 3, "start": now, "end": now + 1200, "paid": True}
    ]
    assert shipyard_locked_by_building_until(p1, now) > now + 1100
    s_until, s_why = shipyard_blocked_until(p1, now)
    assert s_until > now + 1100, (s_until, s_why)

    p1.build_queue = [
        {"id": ROBOT, "name": "Roboty", "to": 9, "start": now, "end": now + 1200, "paid": True}
    ]
    s_until, _ = shipyard_blocked_until(p1, now)
    assert s_until <= now + 1e-6, s_until


def test_research_skips_lab_then_lab_returns() -> None:
    begin_test_settings()
    now = time.time()
    research_end = now + 4 * 3600
    acc = _account(
        {
            "p1": _planet(
                "p1",
                name="Kolonia",
                goals=[{"id": LAB, "to": 9}, {"id": MINE, "to": 11}],
            )
        },
        research_queue=[
            {
                "id": 113,
                "name": "Energia",
                "to": 10,
                "start": now,
                "end": research_end,
                "paid": True,
            }
        ],
    )
    planet = acc.planet("p1")
    orders = plan_orders(planet, now)
    first = _first_building(orders)
    assert first is not None, orders
    assert int(first["item_id"]) != LAB, orders[:4]
    lab_starts = [
        float(row["start_at"])
        for row in orders
        if int(row.get("item_id") or 0) == LAB and not row.get("paid")
    ]
    assert not lab_starts or min(lab_starts) >= research_end - 2, (lab_starts, research_end)
    mine_before_lab = False
    seen_lab = False
    for row in orders:
        iid = int(row.get("item_id") or 0)
        if iid == LAB:
            seen_lab = True
        if iid == MINE and not seen_lab:
            mine_before_lab = True
    assert mine_before_lab, _ids(orders)

    painted = request_and_schedule(planet, now=now)
    batch = pick_visit_batch(planet, list(painted.get("orders") or []), now=now)
    built_ids = [int(row.get("item_id") or 0) for row in (batch.get("buildings") or [])]
    assert LAB not in built_ids, batch
    until, _ = building_blocked_until(acc, planet, LAB, now)
    assert until > now

    acc.research_queue = []
    planet = acc.planet("p1")
    later = now + 10
    orders2 = plan_orders(planet, later)
    ids2 = _ids(orders2)
    assert LAB in ids2, ids2
    if MINE in ids2:
        assert ids2.index(LAB) < ids2.index(MINE), ids2


def test_lab_goal_holds_research_only_when_build_on() -> None:
    begin_test_settings()
    from backend.bot.core.state.settings import settings
    from backend.bot.game.account.locks import labs_hold_research

    now = time.time()
    acc = _account(
        {
            "lab": _planet("lab", name="LabPlan", lab=10),
            "col": _planet("col", name="Kopalnia", goals=[{"id": LAB, "to": 9}]),
        },
        research_plan=[{"id": 113, "kind": "one", "to": 11}],
    )
    old_auto = bool(settings.autobuild_enabled)
    old_paused = list(settings.autobuild_paused_planets or [])
    try:
        settings.autobuild_enabled = False
        settings.autobuild_paused_planets = []
        assert labs_hold_research(acc) is False
        until, why = research_blocked_until(acc, now)
        assert why != "laby_w_planie", (until, why)

        settings.autobuild_enabled = True
        assert labs_hold_research(acc) is True
        until_on, why_on = research_blocked_until(acc, now)
        assert why_on == "laby_w_planie", (until_on, why_on)

        settings.autobuild_paused_planets = ["col"]
        assert labs_hold_research(acc) is False
    finally:
        settings.autobuild_enabled = old_auto
        settings.autobuild_paused_planets = old_paused


def test_lab_building_holds_research() -> None:
    begin_test_settings()
    now = time.time()
    lab_end = now + 2 * 3600
    acc = _account(
        {
            "lab": _planet("lab", name="LabPlan", lab=10),
            "col": _planet("col", name="Kopalnia"),
        },
        research_plan=[{"id": 113, "kind": "one", "to": 11}],
    )
    col = acc.planet("col")
    col.build_queue = [
        {"id": LAB, "name": "Laboratorium badawcze", "to": 9, "start": now, "end": lab_end, "paid": True}
    ]
    until, why = research_blocked_until(acc, now)
    assert until >= lab_end - 1, (until, why)
    assert need_now(acc) is None
    status = lab_status(acc)
    assert status.get("idle") is False, status
    assert float(status.get("research_blocked_until") or 0) >= lab_end - 1

    from backend.bot.core.state.settings import settings
    from backend.bot.game.account import store
    from backend.bot.game.account.research_auto import tick_autoresearch

    folder = Path(tempfile.mkdtemp(prefix="ogame-locks-research-"))
    path = folder / "account.json"
    path.write_text(json.dumps(acc.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    old = bool(settings.autoresearch_enabled)
    settings.autoresearch_enabled = True
    try:
        out = tick_autoresearch(None)
        assert out.get("reason") == "lab_building", out
    finally:
        settings.autoresearch_enabled = old

    col.build_queue = []
    acc.research_queue = []
    assert need_now(acc) is not None
    assert lab_status(acc).get("idle") is True


def test_shipyard_queue_delays_nanite_and_yard() -> None:
    begin_test_settings()
    from backend.bot.core.state.settings import settings

    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = "hub"
    settings.dispatch_enabled = True
    settings.autobuild_enabled = True
    now = time.time()
    yard_free = now + 3 * 3600
    for goal_id in (NANITE, YARD):
        acc = _account(
            {
                "hub": _planet("hub", name="Hub"),
                "p1": _planet(
                    "p1",
                    name="Stocznia",
                    goals=[{"id": goal_id, "to": 8 if goal_id == YARD else 3}],
                    nanite=2,
                    yard=6,
                ),
            }
        )
        planet = acc.planet("p1")
        planet.ship_queue = [
            {
                "id": DT,
                "name": "Duży transporter",
                "quantity": 4,
                "start": now,
                "end": yard_free,
                "paid": True,
            }
        ]
        orders = plan_orders(planet, now)
        hit = None
        for row in orders:
            if int(row.get("item_id") or 0) == goal_id and not row.get("paid"):
                hit = row
                break
        assert hit is not None, (goal_id, orders[:6])
        assert float(hit["start_at"]) >= yard_free - 2, (goal_id, hit, yard_free)

        painted = request_and_schedule(planet, now=now)
        batch = pick_visit_batch(planet, list(painted.get("orders") or []), now=now)
        built_ids = [int(row.get("item_id") or 0) for row in (batch.get("buildings") or [])]
        assert goal_id not in built_ids, (goal_id, batch)
        until, _ = building_blocked_until(acc, planet, goal_id, now)
        assert until >= yard_free - 1

        from backend.bot.game.account.dispatch import _pending_from_orders, _row_from_planet, find_hub

        pending = _pending_from_orders(planet, list(painted.get("orders") or []))
        if pending and int(pending[0].get("item_id") or 0) == goal_id:
            row = _row_from_planet(planet, find_hub(acc), orders=painted.get("orders"), account=acc)
            assert float(row.get("lock_remain_s") or 0) > 3600, row


def test_nanite_or_yard_delays_sats() -> None:
    begin_test_settings()
    now = time.time()
    build_end = now + 2 * 3600
    for lock_id in (NANITE, YARD):
        acc = _account(
            {
                "p1": _planet(
                    "p1",
                    name="Saty",
                    goals=[{"id": MINE, "to": 12}],
                    mine=10,
                )
            }
        )
        planet = acc.planet("p1")
        planet.energy_left = -40
        planet.build_queue = [
            {
                "id": lock_id,
                "name": "Nanity" if lock_id == NANITE else "Stocznia",
                "to": 3 if lock_id == NANITE else 7,
                "start": now,
                "end": build_end,
                "paid": True,
            }
        ]
        orders = plan_orders(planet, now)
        sat = _first_ship(orders)
        if sat is not None:
            assert float(sat["start_at"]) >= build_end - 2, (lock_id, sat, build_end)
        painted = request_and_schedule(planet, now=now)
        batch = pick_visit_batch(planet, list(painted.get("orders") or []), now=now)
        assert int(batch.get("sat_qty") or 0) == 0, (lock_id, batch)
        until, _ = shipyard_blocked_until(planet, now)
        assert until >= build_end - 1


def test_robot_factory_independent_of_shipyard() -> None:
    begin_test_settings()
    now = time.time()
    yard_free = now + 3 * 3600
    acc = _account(
        {
            "p1": _planet(
                "p1",
                name="Roboty",
                goals=[{"id": ROBOT, "to": 9}],
                robot=8,
            )
        }
    )
    planet = acc.planet("p1")
    planet.ship_queue = [
        {"id": SAT, "name": "Satelita", "quantity": 8, "start": now, "end": yard_free, "paid": True}
    ]
    until, why = building_blocked_until(acc, planet, ROBOT, now)
    assert until <= now + 1e-6, (until, why)
    orders = plan_orders(planet, now)
    first = _first_building(orders)
    assert first is not None, orders
    assert int(first["item_id"]) == ROBOT, first
    # Roboty mogą ruszyć w trakcie produkcji stoczni.
    assert float(first["start_at"]) < yard_free - 60, (first, yard_free)

    planet.ship_queue = []
    robot_end = now + 1800
    planet.build_queue = [
        {"id": ROBOT, "name": "Fabryka robotów", "to": 9, "start": now, "end": robot_end, "paid": True}
    ]
    s_until, s_why = shipyard_blocked_until(planet, now)
    assert s_until <= now + 1e-6, (s_until, s_why)
    planet.energy_left = -30
    painted = request_and_schedule(planet, now=now)
    batch = pick_visit_batch(planet, list(painted.get("orders") or []), now=now)
    # Roboty nie blokują stoczni — łatka satelit przy dziurze energii może wejść.
    if str(batch.get("reason") or "") == "energy_patch":
        assert int(batch.get("sat_qty") or 0) > 0, batch
    else:
        # Albo wizyta i tak nie zeruje satelit z powodu budowy robotów.
        yard_until, _ = shipyard_blocked_until(planet, now)
        assert yard_until <= now + 1e-6


def test_dispatch_packs_mine_while_lab_skipped() -> None:
    begin_test_settings()
    now = time.time()
    acc = _account(
        {
            "p1": _planet(
                "p1",
                name="Dosyl",
                goals=[{"id": LAB, "to": 9}, {"id": MINE, "to": 11}],
            )
        },
        research_queue=[
            {"id": 113, "name": "Energia", "to": 10, "start": now, "end": now + 5 * 3600, "paid": True}
        ],
    )
    planet = acc.planet("p1")
    painted = request_and_schedule(planet, now=now)
    from backend.bot.game.account.dispatch import _pending_from_orders

    pending = _pending_from_orders(planet, list(painted.get("orders") or []))
    assert pending, painted.get("orders")
    assert int(pending[0].get("item_id") or 0) != LAB, pending[:3]
    assert int(pending[0].get("item_id") or 0) == MINE, pending[0]


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_idle_busy_until_keeps_plan_fingerprint() -> None:
    """Wolny lab i stocznia: busy_until=0, odcisk planu stoi między sekundami."""
    begin_test_settings()
    now = time.time()
    acc = _account({"p1": _planet("p1", name="Idle", goals=[{"id": LAB, "to": 9}])})
    planet = acc.planet("p1")
    assert research_busy_until(acc, now) == 0
    assert shipyard_busy_until(planet, now) == 0
    finger1 = _scheme_fingerprint(planet, 10, now=now)
    time.sleep(1.1)
    later = time.time()
    assert research_busy_until(acc, later) == 0
    assert shipyard_busy_until(planet, later) == 0
    finger2 = _scheme_fingerprint(planet, 10, now=later)
    assert finger1 == finger2, (finger1, finger2)


def test_stale_ship_queue_does_not_send_nanites_to_year_33658() -> None:
    """003: satelity start=0 end=0 to stary skan, nie blokada na 10**12."""
    begin_test_settings()
    now = time.time()
    acc = _account({"p1": _planet("p1", name="003", nanite=6, yard=1)})
    planet = acc.planet("p1")
    planet.ship_queue = [
        {"id": SAT, "name": "Satelita słoneczny", "quantity": 1, "start": 0.0, "end": 0.0, "paid": True},
        {"id": SAT, "name": "Satelita słoneczny", "quantity": 3, "start": 0.0, "end": 0.0, "paid": True},
    ]
    assert shipyard_busy_until(planet, now) == 0
    until, _why = building_blocked_until(acc, planet, NANITE, now)
    assert until < now + 10, (until, now)
    orders = plan_orders(planet, now)
    assert orders, "plan 003 nie może być pusty przez stary skan stoczni"
    for row in orders:
        assert float(row.get("start_at") or 0) < now + 40 * 24 * 3600, row
    planet.catch_up(now - 5, now)
    assert planet.ship_queue == []


def test_shipyard_without_end_keeps_plan_fingerprint() -> None:
    """Wpis stoczni bez end: stała zajętość, odcisk nie tyka co sekundę."""
    begin_test_settings()
    now = time.time()
    acc = _account({"p1": _planet("p1", name="Yard", goals=[{"id": LAB, "to": 9}])})
    planet = acc.planet("p1")
    planet.ship_queue = [{"id": DT, "name": "DT", "quantity": 3, "start": now, "end": 0, "paid": True}]
    busy1 = shipyard_busy_until(planet, now)
    assert busy1 > now, busy1
    finger1 = _scheme_fingerprint(planet, 10, now=now)
    later = now + 1.2
    busy2 = shipyard_busy_until(planet, later)
    assert busy2 == busy1, (busy1, busy2)
    finger2 = _scheme_fingerprint(planet, 10, now=later)
    assert finger1 == finger2, (finger1, finger2)


def test_ready_lab_does_not_escape_start_delay() -> None:
    """Pusta kolejka + pełna kupka (jak kielbaskowo / Lab 17): po 2 tickach da się kliknąć."""
    begin_test_settings()
    now = time.time()
    acc = _account(
        {
            "p1": _planet(
                "p1",
                name="kielbaskowo",
                goals=[{"id": LAB, "to": 18}],
                metal=13_300_000,
                lab=16,
            )
        }
    )
    planet = acc.planet("p1")
    planet.snap_stocks(13_280_000, 26_380_000, 13_220_000, at=now)
    planet.recalc()
    painted1 = request_and_schedule(planet, now=now)
    first1 = _first_building(list(painted1.get("orders") or []))
    assert first1 is not None, painted1.get("orders")
    assert int(first1.get("item_id") or 0) == LAB, first1
    assert int(first1.get("to_level") or 0) == 17, first1
    assert float(first1.get("start_at") or 0) <= now + 1e-6, first1

    later = now + 2.0
    painted2 = request_and_schedule(planet, now=later)
    first2 = _first_building(list(painted2.get("orders") or []))
    assert first2 is not None, painted2.get("orders")
    start2 = float(first2.get("start_at") or 0)
    assert start2 <= later + 1e-6, (start2, later, first2)
    batch = pick_visit_batch(planet, list(painted2.get("orders") or []), now=later)
    built_ids = [int(row.get("item_id") or 0) for row in (batch.get("buildings") or [])]
    assert batch.get("ok"), batch
    assert LAB in built_ids, batch


def test_web_panel_starts_on_free_port() -> None:
    begin_test_settings()
    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="locks-web", daemon=True)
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
    test_locks_leaf_functions()
    test_research_skips_lab_then_lab_returns()
    test_lab_goal_holds_research_only_when_build_on()
    test_lab_building_holds_research()
    test_shipyard_queue_delays_nanite_and_yard()
    test_nanite_or_yard_delays_sats()
    test_robot_factory_independent_of_shipyard()
    test_dispatch_packs_mine_while_lab_skipped()
    test_idle_busy_until_keeps_plan_fingerprint()
    test_stale_ship_queue_does_not_send_nanites_to_year_33658()
    test_shipyard_without_end_keeps_plan_fingerprint()
    test_ready_lab_does_not_escape_start_delay()
    test_web_panel_starts_on_free_port()
    print("OK: 4 blokady OGame, schedule/dispatch/autobuild/research, panel WWW")


if __name__ == "__main__":
    main()
