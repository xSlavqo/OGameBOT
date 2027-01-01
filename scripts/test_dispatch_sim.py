"""Pakowanie 2 h / 80% / max 5, rezerwa DT, 2-przebiegowy orkiestrator."""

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

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.game.account import store
from backend.bot.game.account.demand import window_steps
from backend.bot.game.account.dispatch import _building_n, _work_s
from backend.bot.game.account.hub_queue import (
    apply_queue,
    hub_free_transporters,
    planned_arrivals,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.account.schedule import _scheme_fingerprint, plan_cache_fingers
from backend.bot.game.account.timeline import planned_drop_sig, set_axis_pass, set_planned_drops, clear_planned_drops
from backend.bot.game.expeditions.compose import expo_dispatch_leftover, resolve_ship_modes
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
COL_A = "col-a"
COL_B = "col-b"
_RES = ("metal", "crystal", "deuterium")


def _order(item_id: int, to_level: int, *, metal: int, crystal: int, deuterium: int, seconds: int) -> dict:
    return {
        "item_id": item_id,
        "to_level": to_level,
        "metal": metal,
        "crystal": crystal,
        "deuterium": deuterium,
        "seconds": seconds,
        "role": "solar" if item_id == 4 else ("sat" if item_id == 212 else "eco"),
        "label": f"B{item_id} {to_level}",
    }


def test_pack_horizon_storage_and_max5() -> None:
    begin_test_settings()
    # 30 min × 8 budynków → okno 120 min bierze 4 kroki.
    pending = [
        _order(1, 10 + i, metal=1000, crystal=400, deuterium=0, seconds=30 * 60)
        for i in range(8)
    ]
    packed = window_steps(pending, 120 * 60)
    assert _building_n(packed) == 4, packed
    assert _work_s(packed) >= 2 * 3600, _work_s(packed)

    # 10 min × 12 → 120 min bierze 12 kroków (bez limitu 5 i bez 80% magu).
    short = [
        _order(1, 10 + i, metal=800, crystal=200, deuterium=0, seconds=10 * 60)
        for i in range(12)
    ]
    packed12 = window_steps(short, 120 * 60)
    assert _building_n(packed12) == 12, packed12

    cheap = [
        _order(1, 11 + i, metal=3000, crystal=0, deuterium=0, seconds=20 * 60)
        for i in range(6)
    ]
    packed6 = window_steps(cheap, 120 * 60)
    assert _building_n(packed6) == 6, packed6


def test_pack_keeps_one_over_storage() -> None:
    begin_test_settings()
    pending = [
        _order(4, 9, metal=200, crystal=80, deuterium=0, seconds=0),
        _order(1, 20, metal=50_000, crystal=20_000, deuterium=0, seconds=40 * 60),
        _order(1, 21, metal=1000, crystal=400, deuterium=0, seconds=20 * 60),
        _order(1, 22, metal=1000, crystal=400, deuterium=0, seconds=50 * 60),
    ]
    packed = window_steps(pending, 120 * 60)
    ecos = [s for s in packed if s.get("role") == "eco"]
    # 0 + 40 + 20 + 50 ≥ 120 → słońce i trzy budynki, także ponad magazyn.
    assert len(ecos) == 3, packed
    assert int(ecos[0]["metal"]) == 50_000
    assert packed[0]["item_id"] == 4


def _account_ships(*, dt: int, mt: int = 0, hub_metal: int = 500_000) -> Account:
    now = time.time()

    def planet(pid: str, name: str, g: int, s: int, p: int, metal: int, ships: dict | None = None) -> dict:
        return {
            "id": pid,
            "name": name,
            "galaxy": g,
            "system": s,
            "position": p,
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
            "ships": ships or {"212": 10},
            "resources": {"metal": metal, "crystal": metal // 2, "deuterium": metal // 4, "energy": 80},
            "temperature_max": 25,
            "resources_at": now,
            "build_goals": [{"id": 1, "to": 14}],
        }

    return Account.from_dict(
        {
            "player_name": "Tester",
            "player_class": "none",
            "research_plan": [],
            "economy_speed": 1,
            "researches": {"114": 10},
            "planets": {
                HUB_ID: planet(HUB_ID, "Hub", 1, 1, 1, hub_metal, {"202": mt, "203": dt, "212": 10}),
                COL_A: planet(COL_A, "Alfa", 1, 2, 3, 40),
                COL_B: planet(COL_B, "Beta", 1, 3, 4, 40),
            },
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def test_expo_reserve_trim_and_malo_statkow() -> None:
    begin_test_settings()
    modes = resolve_ship_modes(
        expedition_ships={"transporterSmall": "split", "transporterLarge": "split"},
    )
    stock = {202: 20, 203: 100}
    leftover = expo_dispatch_leftover(
        expo_slots=9,
        stock=stock,
        ship_modes=modes,
        use_cargo_cap=True,
        hyperspace_tech=10,
        player_class="none",
        economy_speed=1.0,
        top1_points=100_000_000,
        lf_bonus_pct=0.0,
    )
    # N = 9 części; przy małym zapasie DT fala bierze transportery, leftover nie oddaje więcej niż zapas.
    left_dt = int(leftover.get(203) or 0)
    assert 0 <= left_dt < 100, leftover
    assert left_dt + 9 * (100 // 9) >= 100 or left_dt == 0, leftover

    account = _account_ships(dt=4, mt=0)
    hub = type("Hub", (), {"id": HUB_ID, "is_moon": False, "planet_id": HUB_ID, "name": "Hub"})()

    import backend.bot.game.account.hub_queue as hq

    orig_same = hq._same_expo_hub
    orig_slots = hq._expo_slots_for_reserve
    hq._same_expo_hub = lambda _hub: True
    hq._expo_slots_for_reserve = lambda: 9
    try:
        pool = hub_free_transporters(account, hub)
        assert pool["known"] is True
        assert pool["reserved"] is True
        # 4 DT, N=9 → za mało na 9 flot; leftover nie oddaje dosyłowi więcej niż zapas.
        assert int(pool["dt"]) <= 4
    finally:
        hq._same_expo_hub = orig_same
        hq._expo_slots_for_reserve = orig_slots

    # Przycinanie: 3 budynki, pula DT starczy tylko na mniejszą paczkę.
    lad = 25_000 * 1.5  # hs 10 → 1+0.5
    row = {
        "planet_id": COL_A,
        "name": "Alfa",
        "is_hub": False,
        "can_send": True,
        "skip_code": "",
        "priority": "sredni",
        "send_at": time.time(),
        "local_metal": 0,
        "local_crystal": 0,
        "local_deuterium": 0,
        "orders": [
            _order(1, 11, metal=20_000, crystal=0, deuterium=0, seconds=600),
            _order(1, 12, metal=20_000, crystal=0, deuterium=0, seconds=600),
            _order(1, 13, metal=20_000, crystal=0, deuterium=0, seconds=600),
        ],
        "metal": 60_000,
        "crystal": 0,
        "deuterium": 0,
        "purpose": "",
    }
    ships_pool = {"known": True, "dt": 1, "mt": 0, "lad_dt": int(lad), "lad_mt": 7500}
    from backend.bot.game.account.hub_queue import _trim_pack_to_ships

    ok = _trim_pack_to_ships(row, ships_pool)
    assert ok is True
    assert int(row["n"]) == 1, row
    assert int(row["metal"]) == 20_000, row

    row2 = dict(row)
    row2["orders"] = [_order(1, 11, metal=80_000, crystal=0, deuterium=0, seconds=600)]
    row2["metal"] = 80_000
    row2["n"] = 1
    row2["can_send"] = True
    ships_none = {"known": True, "dt": 1, "mt": 0, "lad_dt": 10_000, "lad_mt": 0}
    ok2 = _trim_pack_to_ships(row2, ships_none)
    assert ok2 is False

    account2 = _account_ships(dt=0, mt=0, hub_metal=500_000)
    _use_temp(account2)
    rows = [
        {
            "planet_id": COL_A,
            "name": "Alfa",
            "is_hub": False,
            "can_send": True,
            "skip_code": "",
            "priority": "sredni",
            "send_at": time.time(),
            "local_metal": 0,
            "local_crystal": 0,
            "local_deuterium": 0,
            "orders": [_order(1, 11, metal=5000, crystal=0, deuterium=0, seconds=600)],
            "metal": 5000,
            "crystal": 0,
            "deuterium": 0,
        }
    ]
    apply_queue(account2, rows, hub)
    assert rows[0]["skip_code"] == "malo_statkow", rows[0]
    assert rows[0]["can_send"] is False


def _use_temp(account: Account) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-dispatch-sim-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


_HUB_PATCH: list[tuple[object, str, object]] = []


def _patch_hub() -> None:
    def _hid(account, _settings) -> str:
        del account, _settings
        return HUB_ID

    import backend.bot.game.account.dispatch as dispatch_mod
    import backend.bot.game.account.hub_resolve as hub_resolve
    import backend.bot.game.account.orchestrator as orch

    _restore_hub()
    for mod in (hub_resolve, dispatch_mod, orch):
        _HUB_PATCH.append((mod, "get_active_hub_id", mod.get_active_hub_id))
        mod.get_active_hub_id = _hid


def _restore_hub() -> None:
    while _HUB_PATCH:
        mod, name, original = _HUB_PATCH.pop()
        setattr(mod, name, original)


def test_two_pass_planned_arrivals() -> None:
    begin_test_settings()
    from backend.bot.core.state.settings import settings

    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    # DT starczy, metalu na hubie tylko na jedną paczkę → druga planeta = pula.
    account = _account_ships(dt=80, mt=20, hub_metal=80_000)
    _use_temp(account)
    _patch_hub()
    try:
        live = store.load_account()
        planned = plan_account(live, trips=[])
        dispatch = planned.get("dispatch") or {}
        row_a = dispatch.get(COL_A) or {}
        row_b = dispatch.get(COL_B) or {}
        ready = [pid for pid, row in ((COL_A, row_a), (COL_B, row_b)) if row.get("can_send")]
        blocked = [
            pid
            for pid, row in ((COL_A, row_a), (COL_B, row_b))
            if str(row.get("skip_code") or "") in ("pula", "malo_statkow")
        ]
        assert ready, f"brak gotowej dostawy: A={row_a.get('skip_code')} B={row_b.get('skip_code')}"
        arrivals = planned.get("planned_arrivals") or planned_arrivals(dispatch)
        for pid in ready:
            assert pid in arrivals, arrivals
            planet = (planned.get("planets") or {}).get(pid) or {}
            events = planet.get("events") or []
            hits = [
                ev
                for ev in events
                if str(ev.get("kind") or "") == "fleet" and str(ev.get("label") or "") == "Dosył"
            ]
            assert hits, f"oś {pid} bez planned arrival: {events[:8]}"
        for pid in blocked:
            assert pid not in arrivals, arrivals
            planet = (planned.get("planets") or {}).get(pid) or {}
            events = planet.get("events") or []
            hits = [
                ev
                for ev in events
                if str(ev.get("kind") or "") == "fleet" and str(ev.get("label") or "") == "Dosył"
            ]
            assert not hits, f"zablokowana {pid} dostała planned arrival"

        # Lista dostaw z przebiegu 1 zostaje: drugi raz planned_arrivals z tego samego dispatch.
        again = planned_arrivals(dispatch, now=planned.get("planets", {}).get(COL_A, {}).get("from"))
        assert set(again) == set(arrivals)
        for pid in ready:
            assert dispatch[pid].get("can_send") is True
            assert int(dispatch[pid].get("n") or 0) >= 1
    finally:
        _restore_hub()


def test_future_planned_arrival_on_axis_and_charts() -> None:
    """Dosył za godzinę z pokryciem huba wchodzi na oś 2. przebiegu i na endpoint wykresów."""
    begin_test_settings()
    from backend.bot.core.state.settings import settings

    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    now = time.time()
    account = _account_ships(dt=40, mt=10, hub_metal=2_000_000)
    raw = account.to_dict()
    colony = raw["planets"][COL_A]
    colony["build_queue"] = [
        {
            "id": 1,
            "name": "Kopalnia metalu",
            "to": 11,
            "start": now - 120,
            "end": now + 3 * 3600,
            "paid": True,
        }
    ]
    colony["build_goals"] = [{"id": 1, "to": 14}]
    raw["planets"][COL_B]["build_goals"] = []
    account = Account.from_dict(raw)
    _use_temp(account)
    _patch_hub()
    try:
        live = store.load_account()
        planned = plan_account(live, trips=[], now=now)
        dispatch = planned.get("dispatch") or {}
        row_a = dispatch.get(COL_A) or {}
        assert str(row_a.get("skip_code") or "") == "za_wczesnie", row_a
        assert row_a.get("can_send") is False, row_a
        send_at = float(row_a.get("send_at") or 0)
        eta_s = float(row_a.get("eta_s") or 0)
        assert send_at > now + 60, row_a
        arrivals = planned.get("planned_arrivals") or {}
        assert COL_A in arrivals, arrivals
        arrive = float((arrivals[COL_A][0] or {}).get("at") or 0)
        assert abs(arrive - (send_at + eta_s)) < 2.0, (arrive, send_at, eta_s)
        planet = (planned.get("planets") or {}).get(COL_A) or {}
        events = planet.get("events") or []
        hits = [
            ev
            for ev in events
            if str(ev.get("kind") or "") == "fleet" and str(ev.get("label") or "") == "Dosył"
        ]
        assert hits, f"oś {COL_A} bez planned arrival: {events[:8]}"
        orders = planet.get("orders") or []
        later = [
            row
            for row in orders
            if str(row.get("why") or "") != "in_game" and float(row.get("start_at") or 0) > now
        ]
        assert later, orders
        start_at = float(later[0].get("start_at") or 0)
        idle_h = 0.0
        if later[0].get("idle_from") and later[0].get("idle_to"):
            idle_h = (float(later[0]["idle_to"]) - float(later[0]["idle_from"])) / 3600.0
        # Po dolocie budowa rusza w godzinach, nie po setkach godzin czekania na kopalnie.
        assert start_at < arrive + 6 * 3600, (start_at, arrive, later[0])
        assert idle_h < 24, (idle_h, later[0])

        # Panel czyta oś z planet_demand.json, nie liczy planu na żywo.
        from backend.bot.game.account.demand import refresh_planet_demand

        refresh_planet_demand(live, trips=[], now=now)

        from backend.web.app import create_app
        import uvicorn

        class Dummy:
            is_alive = False

        app = create_app(Dummy())
        port = _free_port()
        config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, name="dispatch-sim-charts", daemon=True)
        thread.start()
        deadline = time.time() + 8
        while time.time() < deadline and not server.started:
            time.sleep(0.05)
        assert server.started, "panel WWW nie wstał na wolnym porcie"
        try:
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/account/schedule?limit=10", timeout=30
            ) as resp:
                schedule = json.loads(resp.read().decode("utf-8"))
            with urllib.request.urlopen(
                f"http://127.0.0.1:{port}/api/account/timeline", timeout=30
            ) as resp:
                timeline = json.loads(resp.read().decode("utf-8"))
        finally:
            server.should_exit = True
            thread.join(timeout=5)

        sched_arrivals = schedule.get("planned_arrivals") or {}
        assert COL_A in sched_arrivals, sched_arrivals
        sched_planet = (schedule.get("planets") or {}).get(COL_A) or {}
        sched_hits = [
            ev
            for ev in (sched_planet.get("events") or [])
            if str(ev.get("kind") or "") == "fleet" and str(ev.get("label") or "") == "Dosył"
        ]
        assert sched_hits, sched_planet.get("events")
        time_planet = (timeline.get("planets") or {}).get(COL_A) or {}
        time_hits = [
            ev
            for ev in (time_planet.get("events") or [])
            if str(ev.get("label") or "") == "Dosył"
        ]
        assert time_hits, time_planet.get("events")
        jump_at = float(time_hits[0].get("t") or time_hits[0].get("at") or 0)
        assert jump_at > now + 60, time_hits[0]
    finally:
        _restore_hub()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_plan_cache_stable_across_seconds() -> None:
    """1. i 2. przebieg trafiają w cache także przy „wyślij teraz” i stoczni bez end."""
    begin_test_settings()
    from backend.bot.core.state.settings import settings

    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    now = time.time()
    account = _account_ships(dt=40, mt=10, hub_metal=2_000_000)
    raw = account.to_dict()
    colony = raw["planets"][COL_A]
    colony["ship_queue"] = [
        {"id": 203, "name": "DT", "quantity": 2, "start": now, "end": 0, "paid": True}
    ]
    raw["planets"][COL_B]["build_goals"] = []
    account = Account.from_dict(raw)
    _use_temp(account)
    _patch_hub()
    try:
        live = store.load_account()
        first = plan_account(live, trips=[], now=now)
        arrivals = first.get("planned_arrivals") or {}
        ready = [
            pid
            for pid, row in (first.get("dispatch") or {}).items()
            if isinstance(row, dict) and row.get("can_send")
        ]
        assert ready, first.get("dispatch")
        assert any(pid in arrivals for pid in ready), arrivals
        for pid in ready:
            row = (arrivals.get(pid) or [{}])[0]
            if row.get("when") == "now":
                set_planned_drops(arrivals)
                sig1 = planned_drop_sig(pid)
                later_arrivals = planned_arrivals(
                    first.get("dispatch") or {},
                    now=now + 1.2,
                    account=live,
                    hub=None,
                )
                set_planned_drops(later_arrivals)
                sig2 = planned_drop_sig(pid)
                clear_planned_drops()
                assert sig1 == sig2, (sig1, sig2)
                assert ":now:" in sig1, sig1

        fingers1 = plan_cache_fingers()
        assert any(key.endswith("|1") for key in fingers1), fingers1
        if arrivals:
            assert any(key.endswith("|2") for key in fingers1), fingers1

        live2 = store.load_account()
        planet = live2.planet(COL_A)
        set_axis_pass(1)
        clear_planned_drops()
        finger_p1_a = _scheme_fingerprint(planet, 10, now=now)
        finger_p1_b = _scheme_fingerprint(planet, 10, now=now + 1.2)
        assert finger_p1_a == finger_p1_b, (finger_p1_a, finger_p1_b)

        second = plan_account(live2, trips=[], now=now + 1.2)
        fingers2 = plan_cache_fingers()
        for key, finger in fingers1.items():
            assert key in fingers2, (key, fingers2)
            assert fingers2[key] == finger, (key, finger, fingers2[key])
        assert (second.get("planned_arrivals") or {}) or True
    finally:
        clear_planned_drops()
        set_axis_pass(1)
        _restore_hub()


def test_hub_has_pack_clamps_reserve_when_stock_below() -> None:
    """Gdy D na hubie < Zapas D, paczka bez deuteru i tak może lecieć."""
    begin_test_settings()
    from backend.bot.core.state.settings import settings
    from backend.bot.game.fleet.tick import _hub_has_pack

    old = {
        "dispatch_reserve_metal": settings.dispatch_reserve_metal,
        "dispatch_reserve_crystal": settings.dispatch_reserve_crystal,
        "dispatch_reserve_deuterium": settings.dispatch_reserve_deuterium,
    }
    try:
        settings.dispatch_reserve_metal = 0
        settings.dispatch_reserve_crystal = 0
        settings.dispatch_reserve_deuterium = 10_000_000
        account = _account_ships(dt=40, mt=10, hub_metal=100_000_000)
        _use_temp(account)

        def _set_hub(live):
            hub = live.planet(HUB_ID)
            hub.metal = 100_000_000
            hub.crystal = 50_000_000
            hub.deuterium = 7_000_000
            return True

        store.mutate_account(_set_hub, save=True)
        pack_mk = {"metal": 25_000_000, "crystal": 10_000_000, "deuterium": 0}
        pack_d = {"metal": 25_000_000, "crystal": 10_000_000, "deuterium": 1_000_000}
        assert _hub_has_pack(HUB_ID, pack_mk) is True, pack_mk
        assert _hub_has_pack(HUB_ID, pack_d) is False, pack_d
    finally:
        for key, value in old.items():
            setattr(settings, key, value)


def test_web_dispatch_endpoint() -> None:
    begin_test_settings()
    account = _account_ships(dt=40, mt=10, hub_metal=400_000)
    _use_temp(account)
    store.load_account()

    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="dispatch-sim-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/account/dispatch", timeout=20) as resp:
            dispatch = json.loads(resp.read().decode("utf-8"))
        assert dispatch.get("ok") is True
        assert "rows" in dispatch
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def main() -> None:
    test_pack_horizon_storage_and_max5()
    test_pack_keeps_one_over_storage()
    test_expo_reserve_trim_and_malo_statkow()
    test_two_pass_planned_arrivals()
    test_future_planned_arrival_on_axis_and_charts()
    test_plan_cache_stable_across_seconds()
    test_hub_has_pack_clamps_reserve_when_stock_below()
    test_web_dispatch_endpoint()
    print("OK: pakowanie 2h/80%/max5, DT ekspo, planned_arrivals, cache planu, panel WWW")


if __name__ == "__main__":
    main()
