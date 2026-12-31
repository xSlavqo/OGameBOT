"""Alarmowy FS: wykrycie, cel, ładunek D→K→M, anulowanie, pauza, brak księżyca."""

from __future__ import annotations

import json
import random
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

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.calc.flight import Universe, fleet_duration_s
from backend.bot.game.fleet.alarm_fs import (
    allowed_moon_speeds,
    collect_alarm_attacks,
    dispatch_dest_blocked,
    dispatch_paused_by_alarm,
    due_plans,
    expeditions_paused_by_alarm,
    fs_deuterium_reserve,
    is_alarm_attack,
    next_return_wave_at,
    pick_fs_target,
    plan_load_dkm,
    reset_alarm_fs_state,
    returning_count_before_attack,
    roll_flee_at,
    schedule_followup_wave,
    sync_alarm_plans,
)
from backend.bot.game.nav.left import _already_here
from backend.bot.game.fleet.send import cargo_field_needs_fill
from backend.bot.game.fleet.send import plan_load_dkm as plan_load_dkm_send

PLANET_A = {
    "id": "11",
    "name": "Dom",
    "galaxy": 1,
    "system": 10,
    "position": 8,
    "coords": "1:10:8",
    "is_moon": False,
    "parent_id": "",
    "moon_id": "91",
    "ships": {"203": 10},
}
MOON_A = {
    "id": "91",
    "name": "Dom (k)",
    "galaxy": 1,
    "system": 10,
    "position": 8,
    "coords": "1:10:8",
    "is_moon": True,
    "parent_id": "11",
    "moon_id": "",
    "ships": {"203": 20, "214": 1},
}
PLANET_B = {
    "id": "22",
    "name": "Kolonia",
    "galaxy": 1,
    "system": 20,
    "position": 4,
    "coords": "1:20:4",
    "is_moon": False,
    "parent_id": "",
    "moon_id": "",
    "ships": {"202": 5},
}
MOON_C = {
    "id": "93",
    "name": "Daleka (k)",
    "galaxy": 1,
    "system": 80,
    "position": 6,
    "coords": "1:80:6",
    "is_moon": True,
    "parent_id": "33",
    "moon_id": "",
    "ships": {"214": 1},
}
PLANET_C = {
    "id": "33",
    "name": "Daleka",
    "galaxy": 1,
    "system": 80,
    "position": 6,
    "coords": "1:80:6",
    "is_moon": False,
    "parent_id": "",
    "moon_id": "93",
    "ships": {},
}


def _use_temp_account() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-alarm-fs-"))
    path = folder / "account.json"
    account = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [],
            "planets": {
                "11": {
                    "id": "11",
                    "name": "Dom",
                    "galaxy": 1,
                    "system": 10,
                    "position": 8,
                    "buildings": {"1": 10},
                    "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
                    "temperature_max": 20,
                    "ships": {"203": 10},
                }
            },
            "alarm_fs_plans": {},
        }
    )
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    return path


def _fleet(**kwargs) -> dict:
    row = {
        "event_id": "atk-1",
        "mission_type": 1,
        "return_flight": False,
        "relation": "hostile",
        "is_own": False,
        "dest_coords": "1:10:8",
        "dest_moon": False,
        "arrival_time": int(time.time()) + 20 * 60,
        "origin_coords": "1:9:8",
    }
    row.update(kwargs)
    return row


def _expo_return(**kwargs) -> dict:
    row = {
        "event_id": "expo-r1",
        "mission_type": 15,
        "return_flight": True,
        "relation": "own",
        "is_own": True,
        "origin_coords": "1:10:8",
        "origin_moon": False,
        "dest_coords": "1:10:16",
        "dest_moon": False,
        "arrival_time": int(time.time()) + 90,
    }
    row.update(kwargs)
    return row


def _save_plan(plan: dict) -> None:
    from backend.bot.game.account.store import mutate_account

    def _apply(account):
        plans = dict(account.alarm_fs_plans or {})
        plans[str(plan.get("event_id"))] = dict(plan)
        account.alarm_fs_plans = plans
        return True

    mutate_account(_apply, save=True)


def test_ignore_spy_and_returns() -> None:
    begin_test_settings()
    spy = _fleet(event_id="spy", mission_type=6)
    ret = _fleet(event_id="ret", mission_type=1, return_flight=True)
    own = _fleet(event_id="own", relation="own", is_own=True)
    atk = _fleet(event_id="atk", mission_type=1)
    acs = _fleet(event_id="acs", mission_type=2)
    rip = _fleet(event_id="rip", mission_type=9)
    assert is_alarm_attack(spy) is False
    assert is_alarm_attack(ret) is False
    assert is_alarm_attack(own) is False
    live = collect_alarm_attacks([spy, ret, own, atk, acs, rip])
    ids = {row["event_id"] for row in live}
    assert ids == {"atk", "acs", "rip"}, ids


def test_pick_target_and_speed() -> None:
    begin_test_settings()
    objects = [PLANET_A, MOON_A, PLANET_B, PLANET_C, MOON_C]
    rng = random.Random(1)
    drives = {"combustion": 10, "impulse": 8, "hyperspace": 6}
    uni = Universe()

    own = pick_fs_target(
        PLANET_A,
        objects,
        ships={203: 10},
        rng=rng,
        drives=drives,
        uni=uni,
    )
    assert own is not None
    assert own["id"] == "91"
    assert own["speed_percent"] == 100
    assert own["mission"] == 4
    assert own["target_type"] == 3

    near = pick_fs_target(
        PLANET_B,
        objects,
        ships={202: 5},
        rng=rng,
        drives=drives,
        uni=uni,
    )
    assert near is not None
    assert near["id"] == "91", near
    assert near["speed_percent"] == 100

    moon_ships = {203: 20}
    picked = pick_fs_target(
        MOON_A,
        objects,
        ships=moon_ships,
        max_flight_h=5.0,
        rng=random.Random(7),
        drives=drives,
        uni=uni,
    )
    assert picked is not None
    assert picked["id"] != "91"
    assert picked["id"] == "93"
    allowed = allowed_moon_speeds(
        MOON_A,
        MOON_C,
        moon_ships,
        max_flight_h=5.0,
        drives=drives,
        uni=uni,
    )
    assert picked["speed_percent"] in allowed
    assert picked["flight_s"] <= 5 * 3600

    far_ships = {214: 1}
    far_allowed = allowed_moon_speeds(
        MOON_A,
        MOON_C,
        far_ships,
        max_flight_h=5.0,
        drives=drives,
        uni=uni,
    )
    slow = fleet_duration_s(
        2700 + 95 * 70,
        100,
        percent=10,
        uni_speed=1,
    )
    assert slow > 5 * 3600, slow
    assert 10 not in far_allowed, far_allowed
    assert far_allowed[-1] == 100 or 100 in far_allowed
    far_pick = pick_fs_target(
        MOON_A,
        objects,
        ships=far_ships,
        max_flight_h=5.0,
        rng=random.Random(3),
        drives=drives,
        uni=uni,
    )
    assert far_pick is not None
    assert far_pick["speed_percent"] in far_allowed
    assert far_pick["speed_percent"] != 10 or 10 in far_allowed


def test_cargo_priority_dkm() -> None:
    begin_test_settings()
    stock = {
        "metal": 50_000,
        "crystal": 40_000,
        "deuterium": 30_000,
        "food": 9_000,
        "pozywienie": 9_000,
    }
    loaded = plan_load_dkm(stock, cargo_cap=12_000, fuel=500)
    assert loaded["deuterium"] == 12_000
    assert loaded["crystal"] == 0
    assert loaded["metal"] == 0
    assert "food" not in loaded
    assert sum(loaded.values()) == 12_000

    loaded2 = plan_load_dkm(stock, cargo_cap=35_000, fuel=500)
    assert loaded2["deuterium"] == 29_500
    assert loaded2["crystal"] == 5_500
    assert loaded2["metal"] == 0

    loaded3 = plan_load_dkm(stock, cargo_cap=80_000, fuel=500)
    assert loaded3["deuterium"] == 29_500
    assert loaded3["crystal"] == 40_000
    assert loaded3["metal"] == 10_500
    assert plan_load_dkm_send(stock, cargo_cap=12_000, fuel=500) == loaded

    reserved = plan_load_dkm(stock, cargo_cap=80_000, fuel=500, deuterium_reserve=10_000)
    assert reserved["deuterium"] == 19_500
    assert reserved["crystal"] == 40_000
    assert reserved["metal"] == 20_500


def test_skip_zero_cargo_fields() -> None:
    """Zero nie ruszamy, gdy pole jest puste albo już 0. Niezerowe zeroujemy."""
    begin_test_settings()
    assert cargo_field_needs_fill(0, "") is False
    assert cargo_field_needs_fill(0, "0") is False
    assert cargo_field_needs_fill(0, " 0 ") is False
    assert cargo_field_needs_fill(0, "0.000") is False
    assert cargo_field_needs_fill(0, "1.200") is True
    assert cargo_field_needs_fill(8500, "") is True
    assert cargo_field_needs_fill(8500, "0") is True


def test_plan_survives_account_reload() -> None:
    begin_test_settings()
    path = _use_temp_account()
    reset_alarm_fs_state()
    objects = [PLANET_A, MOON_A]
    now = int(time.time())
    fleet = _fleet(arrival_time=now + 30 * 60)
    first = sync_alarm_plans(
        [fleet],
        objects,
        now=now,
        rng=random.Random(7),
        lead_min_m=3,
        lead_max_m=7,
    )
    assert "atk-1" in first["plans"]
    flee_at = float(first["plans"]["atk-1"]["flee_at"])
    lead_s = float(first["plans"]["atk-1"]["lead_s"])
    disk = json.loads(path.read_text(encoding="utf-8"))
    saved = (disk.get("alarm_fs_plans") or {}).get("atk-1") or {}
    assert abs(float(saved.get("flee_at") or 0) - flee_at) < 1e-6, saved

    store.reset_account_memory()
    live = store.load_account()
    reloaded = (live.alarm_fs_plans or {}).get("atk-1") or {}
    assert abs(float(reloaded.get("flee_at") or 0) - flee_at) < 1e-6, reloaded

    again = sync_alarm_plans(
        [fleet],
        objects,
        now=now + 5,
        rng=random.Random(99),
        lead_min_m=3,
        lead_max_m=7,
    )
    plan = again["plans"]["atk-1"]
    assert abs(float(plan.get("flee_at") or 0) - flee_at) < 1e-6, plan
    assert abs(float(plan.get("lead_s") or 0) - lead_s) < 1e-6, plan
    reset_alarm_fs_state()


def test_cancel_when_attack_gone() -> None:
    begin_test_settings()
    _use_temp_account()
    reset_alarm_fs_state()
    objects = [PLANET_A, MOON_A]
    now = int(time.time())
    fleet = _fleet(arrival_time=now + 30 * 60)
    first = sync_alarm_plans(
        [fleet],
        objects,
        now=now,
        rng=random.Random(2),
        lead_min_m=3,
        lead_max_m=7,
    )
    assert "atk-1" in first["plans"]
    plan = first["plans"]["atk-1"]
    lead_m = float(plan["lead_s"]) / 60.0
    assert 3.0 <= lead_m <= 7.0, lead_m
    gone = sync_alarm_plans([], objects, now=now + 10)
    assert "atk-1" in gone["cancelled"]
    assert "atk-1" not in gone["plans"]
    reset_alarm_fs_state()


def test_pause_expo_and_dispatch() -> None:
    begin_test_settings()
    _use_temp_account()
    reset_alarm_fs_state()
    old_home = str(settings.expedition_home_planet_id or "")
    old_on = bool(settings.alarm_fs_enabled)
    old_mode = str(getattr(settings, "hub_mode", "auto") or "auto")
    try:
        settings.alarm_fs_enabled = True
        settings.hub_mode = "manual"
        settings.expedition_home_planet_id = "11"
        objects = [PLANET_A, MOON_A, PLANET_B]
        now = int(time.time())
        sync_alarm_plans(
            [_fleet(dest_coords="1:10:8", dest_moon=False, arrival_time=now + 25 * 60)],
            objects,
            now=now,
            rng=random.Random(4),
        )
        assert expeditions_paused_by_alarm() is True
        assert dispatch_paused_by_alarm("11") is True
        assert dispatch_dest_blocked("11") is True
        assert dispatch_dest_blocked("22") is False
        settings.expedition_home_planet_id = "22"
        assert expeditions_paused_by_alarm() is False
        sync_alarm_plans(
            [_fleet(dest_coords="1:20:4", dest_moon=False, arrival_time=now + 25 * 60)],
            objects,
            now=now,
            rng=random.Random(5),
        )
        assert dispatch_dest_blocked("22") is True
        assert dispatch_paused_by_alarm("91") is False
    finally:
        settings.expedition_home_planet_id = old_home
        settings.alarm_fs_enabled = old_on
        settings.hub_mode = old_mode
        reset_alarm_fs_state()


def test_no_second_moon_alert() -> None:
    begin_test_settings()
    reset_alarm_fs_state()
    lonely_moon = dict(MOON_A)
    objects = [PLANET_A, lonely_moon]
    target = pick_fs_target(lonely_moon, objects, ships={203: 4})
    assert target is None
    planet_only = dict(PLANET_B)
    target2 = pick_fs_target(planet_only, [planet_only], ships={202: 2})
    assert target2 is None
    reset_alarm_fs_state()


class _FakeLoc:
    def __init__(self, n: int = 0, visible: bool = False) -> None:
        self._n = n
        self._visible = visible

    @property
    def first(self):
        return self

    def count(self) -> int:
        return self._n

    def is_visible(self) -> bool:
        return self._visible


class _FakePage:
    def __init__(self, url: str, *, fleet_selected: bool = False) -> None:
        self.url = url
        self.fleet_selected = fleet_selected

    def locator(self, sel: str):
        if self.fleet_selected and "fleetdispatch" in sel and (
            ".selected" in sel or ".active" in sel
        ):
            return _FakeLoc(1, True)
        return _FakeLoc(0, False)


def test_fleet_not_ready_on_movement() -> None:
    """Ruch floty: przycisk Flota selected, ale to nie jest zakładka Flota."""
    begin_test_settings()
    page = _FakePage(
        "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=movement",
        fleet_selected=True,
    )
    here = _already_here(
        page,
        component="fleetdispatch",
        href_part="component=fleetdispatch",
        markers=("#fleet1", "#fleet2", "#fleetdispatchcomponent", "#sendFleet"),
    )
    assert here is False
    page.url = (
        "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"
    )
    here2 = _already_here(
        page,
        component="fleetdispatch",
        href_part="component=fleetdispatch",
        markers=("#fleet1", "#fleet2", "#fleetdispatchcomponent", "#sendFleet"),
    )
    assert here2 is True


def test_send_uses_send_all_ships() -> None:
    """Alarm FS woła send_fleet z całą flotą (#sendall)."""
    begin_test_settings()
    from unittest.mock import patch

    from backend.bot.game.fleet import alarm_fs as alarm_mod

    _use_temp_account()
    reset_alarm_fs_state()
    captured: dict = {}

    def fake_send(page, **kwargs):
        captured.update(kwargs)

    plan = {
        "event_id": "atk-sendall",
        "object_id": "11",
        "object": dict(PLANET_A),
        "arrival_time": int(time.time()) + 600,
    }
    objects = [PLANET_A, MOON_A]
    scan = {"shipsOnPlanet": [{"id": 203, "number": 10}]}
    target = {
        "id": "91",
        "name": "Dom (k)",
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "coords": "1:10:8",
        "is_moon": True,
        "speed_percent": 100,
        "flight_s": 12,
    }

    class _Page:
        url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"

    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.open_fleet_page"),
        patch.object(alarm_mod, "human_delay"),
        patch.object(alarm_mod, "_wait_fleet_ships", return_value=True),
        patch.object(alarm_mod, "scan_fleetdispatch", return_value=scan),
        patch.object(alarm_mod, "pick_fs_target", return_value=target),
        patch.object(alarm_mod, "send_fleet", side_effect=fake_send),
        patch.object(alarm_mod, "mark_handled"),
        patch.object(alarm_mod, "_notify"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
    ):
        alarm_mod._execute_plan(_Page(), plan, objects)

    assert captured.get("send_all_ships") is True, captured
    assert captured.get("max_cargo_dkm") is True, captured
    reset_alarm_fs_state()


def _base_started_plan(now: int, arrival: int) -> dict:
    return {
        "event_id": "atk-1",
        "object_id": "11",
        "object": dict(PLANET_A),
        "dest_coords": "1:10:8",
        "dest_moon": False,
        "arrival_time": arrival,
        "mission_type": 1,
        "lead_s": 300.0,
        "flee_at": float(now),
        "handled": False,
        "cancelled": False,
        "started": True,
        "clean": False,
        "waves_sent": 1,
        "no_ships": False,
        "target": {
            "id": "91",
            "name": "Dom (k)",
            "galaxy": 1,
            "system": 10,
            "position": 8,
            "coords": "1:10:8",
            "is_moon": True,
            "speed_percent": 100,
            "flight_s": 12,
        },
        "sweep_lead_s": 75.0,
        "sweep_at": float(arrival) - 75.0,
        "sweep_done": False,
        "landed_pending": False,
        "watch_landings": {},
        "retry_at": 0.0,
        "last_wave_at": float(now),
        "last_land_at": 0.0,
        "awaiting_sweep": False,
    }


def test_second_wave_after_expo_return() -> None:
    """(a) Po 1. FS wraca ekspo → 2. fala na ten sam cel, max ładunek."""
    begin_test_settings()
    from unittest.mock import patch

    from backend.bot.game.fleet import alarm_fs as alarm_mod

    _use_temp_account()
    reset_alarm_fs_state()
    now = int(time.time())
    arrival = now + 180
    plan = _base_started_plan(now - 30, arrival)
    ret_eta = now + 40
    fleets = [_fleet(arrival_time=arrival), _expo_return(arrival_time=ret_eta)]
    schedule_followup_wave(plan, fleets, now=float(now))
    assert plan.get("handled") is False, plan
    assert abs(float(plan.get("flee_at") or 0) - (ret_eta + 5)) < 1.0, plan
    _save_plan(plan)

    later = ret_eta + 5
    due = due_plans(now=float(later))
    assert due and due[0]["event_id"] == "atk-1", due

    captured: dict = {}

    def fake_send(page, **kwargs):
        captured.update(kwargs)

    scan = {
        "shipsOnPlanet": [{"id": 203, "number": 8}],
        "fleetCount": 1,
        "maxFleetCount": 8,
    }

    class _Page:
        url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"

    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.open_fleet_page"),
        patch.object(alarm_mod, "human_delay"),
        patch.object(alarm_mod, "_wait_fleet_ships", return_value=True),
        patch.object(alarm_mod, "scan_fleetdispatch", return_value=scan),
        patch.object(alarm_mod, "send_fleet", side_effect=fake_send),
        patch.object(alarm_mod, "_notify"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
        patch("backend.bot.game.fleet_watch.store.get_live_snapshot", return_value={"fleets": fleets}),
        patch.object(alarm_mod.time, "time", return_value=float(later)),
    ):
        alarm_mod._execute_plan(_Page(), due[0], [PLANET_A, MOON_A], fleets)

    assert captured.get("galaxy") == 1, captured
    assert captured.get("system") == 10, captured
    assert captured.get("position") == 8, captured
    assert captured.get("max_cargo_dkm") is True, captured
    assert captured.get("send_all_ships") is True, captured
    saved = alarm_mod.alarm_fs_plans().get("atk-1") or {}
    assert int((saved.get("target") or {}).get("id") or 0) == 91 or str(
        (saved.get("target") or {}).get("id")
    ) == "91"
    reset_alarm_fs_state()


def test_fs_after_no_ships_when_expo_returns() -> None:
    """(b) Najpierw no_ships, potem ekspo wraca przed atakiem → FS po powrocie."""
    begin_test_settings()
    from unittest.mock import patch

    from backend.bot.game.fleet import alarm_fs as alarm_mod

    _use_temp_account()
    reset_alarm_fs_state()
    now = int(time.time())
    arrival = now + 200
    plan = _base_started_plan(now, arrival)
    plan["waves_sent"] = 0
    plan["no_ships"] = True
    plan["target"] = {}
    ret_eta = now + 50
    fleets = [_fleet(arrival_time=arrival), _expo_return(arrival_time=ret_eta)]
    alarm_mod._finish_wave("atk-1", plan, fleets, now=float(now))
    saved = alarm_mod.alarm_fs_plans().get("atk-1") or {}
    assert saved.get("handled") is False, saved
    assert abs(float(saved.get("flee_at") or 0) - (ret_eta + 5)) < 1.0, saved

    later = ret_eta + 6
    due = due_plans(now=float(later))
    assert due, due
    captured: dict = {}

    def fake_send(page, **kwargs):
        captured.update(kwargs)

    scan = {
        "shipsOnPlanet": [{"id": 203, "number": 12}],
        "fleetCount": 0,
        "maxFleetCount": 8,
    }
    target = {
        "id": "91",
        "name": "Dom (k)",
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "coords": "1:10:8",
        "is_moon": True,
        "speed_percent": 100,
        "flight_s": 12,
    }

    class _Page:
        url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"

    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.open_fleet_page"),
        patch.object(alarm_mod, "human_delay"),
        patch.object(alarm_mod, "_wait_fleet_ships", return_value=True),
        patch.object(alarm_mod, "scan_fleetdispatch", return_value=scan),
        patch.object(alarm_mod, "pick_fs_target", return_value=target),
        patch.object(alarm_mod, "send_fleet", side_effect=fake_send),
        patch.object(alarm_mod, "_notify"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
        patch(
            "backend.bot.game.fleet_watch.store.get_live_snapshot",
            return_value={"fleets": [_fleet(arrival_time=arrival)]},
        ),
        patch.object(alarm_mod.time, "time", return_value=float(later)),
    ):
        alarm_mod._execute_plan(_Page(), due[0], [PLANET_A, MOON_A], [_fleet(arrival_time=arrival)])

    assert captured.get("send_all_ships") is True, captured
    assert captured.get("max_cargo_dkm") is True, captured
    reset_alarm_fs_state()


def test_no_ships_no_returns_no_loop() -> None:
    """(c) Brak statków i brak powrotów → plan zamknięty, bez ponownego due."""
    begin_test_settings()
    from backend.bot.game.fleet import alarm_fs as alarm_mod

    _use_temp_account()
    reset_alarm_fs_state()
    now = int(time.time())
    arrival = now + 200
    plan = _base_started_plan(now, arrival)
    plan["waves_sent"] = 0
    plan["target"] = {}
    fleets = [_fleet(arrival_time=arrival)]
    alarm_mod._finish_wave("atk-1", plan, fleets, now=float(now))
    saved = alarm_mod.alarm_fs_plans().get("atk-1") or {}
    assert saved.get("handled") is True, saved
    assert saved.get("clean") is True, saved
    assert due_plans(now=float(now) + 10) == []
    sync_alarm_plans(fleets, [PLANET_A, MOON_A], now=now + 15)
    again = alarm_mod.alarm_fs_plans().get("atk-1") or {}
    assert again.get("handled") is True, again
    assert due_plans(now=float(now) + 20) == []
    reset_alarm_fs_state()


def test_fs_deuterium_reserve_formula() -> None:
    begin_test_settings()
    assert fs_deuterium_reserve(0) == 0
    assert fs_deuterium_reserve(1) == 200_000
    assert fs_deuterium_reserve(2) == 200_000
    assert fs_deuterium_reserve(3) == 300_000
    assert fs_deuterium_reserve(10) == 1_000_000
    assert fs_deuterium_reserve(12) == 1_000_000


def test_multiwave_fs_keeps_deuterium_reserve() -> None:
    """Gdy ekspo jeszcze wraca, fala FS zostawia reserve_d; ostatnia fala bierze D do 0."""
    begin_test_settings()
    from unittest.mock import patch

    from backend.bot.game.fleet import alarm_fs as alarm_mod

    _use_temp_account()
    reset_alarm_fs_state()
    now = int(time.time())
    arrival = now + 240
    later_eta = now + 80
    origin = dict(PLANET_A)
    fleets_mid = [
        _fleet(arrival_time=arrival),
        _expo_return(event_id="expo-r1", arrival_time=later_eta),
        _expo_return(event_id="expo-r2", arrival_time=later_eta + 15),
    ]
    n_mid = returning_count_before_attack(
        fleets_mid,
        origin,
        attack_arrival=arrival,
        now=float(now),
    )
    assert n_mid == 2, n_mid
    assert fs_deuterium_reserve(n_mid) == 200_000

    captured_mid: dict = {}

    def fake_send_mid(page, **kwargs):
        captured_mid.update(kwargs)

    plan_mid = {
        "event_id": "atk-reserve",
        "object_id": "11",
        "object": origin,
        "arrival_time": arrival,
        "started": True,
        "target": {
            "id": "91",
            "name": "Dom (k)",
            "galaxy": 1,
            "system": 10,
            "position": 8,
            "coords": "1:10:8",
            "is_moon": True,
            "speed_percent": 100,
            "flight_s": 12,
        },
    }
    scan = {
        "shipsOnPlanet": [{"id": 203, "number": 8}],
        "fleetCount": 1,
        "maxFleetCount": 8,
        "deuteriumOnPlanet": 800_000,
        "crystalOnPlanet": 10_000,
        "metalOnPlanet": 10_000,
        "maxresources": 2_000_000,
        "consumption": 1_000,
    }

    class _Page:
        url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"

    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.open_fleet_page"),
        patch.object(alarm_mod, "human_delay"),
        patch.object(alarm_mod, "_wait_fleet_ships", return_value=True),
        patch.object(alarm_mod, "scan_fleetdispatch", return_value=scan),
        patch.object(alarm_mod, "send_fleet", side_effect=fake_send_mid),
        patch.object(alarm_mod, "_notify"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
        patch("backend.bot.game.fleet_watch.store.get_live_snapshot", return_value={"fleets": fleets_mid}),
        patch.object(alarm_mod.time, "time", return_value=float(now)),
    ):
        alarm_mod._execute_plan(_Page(), plan_mid, [PLANET_A, MOON_A], fleets_mid)

    assert captured_mid.get("max_cargo_dkm") is True, captured_mid
    assert int(captured_mid.get("deuterium_reserve") or 0) == 200_000, captured_mid
    loaded_mid = plan_load_dkm(
        {"metal": 10_000, "crystal": 10_000, "deuterium": 800_000},
        cargo_cap=2_000_000,
        fuel=1_000,
        deuterium_reserve=int(captured_mid.get("deuterium_reserve") or 0),
    )
    assert loaded_mid["deuterium"] == 599_000, loaded_mid

    fleets_last = [_fleet(arrival_time=arrival)]
    n_last = returning_count_before_attack(
        fleets_last,
        origin,
        attack_arrival=arrival,
        now=float(now),
    )
    assert n_last == 0, n_last
    captured_last: dict = {}

    def fake_send_last(page, **kwargs):
        captured_last.update(kwargs)

    plan_last = dict(plan_mid)
    plan_last["event_id"] = "atk-last"
    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.open_fleet_page"),
        patch.object(alarm_mod, "human_delay"),
        patch.object(alarm_mod, "_wait_fleet_ships", return_value=True),
        patch.object(alarm_mod, "scan_fleetdispatch", return_value=scan),
        patch.object(alarm_mod, "send_fleet", side_effect=fake_send_last),
        patch.object(alarm_mod, "_notify"),
        patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
        patch("backend.bot.game.fleet_watch.store.get_live_snapshot", return_value={"fleets": fleets_last}),
        patch.object(alarm_mod.time, "time", return_value=float(now)),
    ):
        alarm_mod._execute_plan(_Page(), plan_last, [PLANET_A, MOON_A], fleets_last)

    assert int(captured_last.get("deuterium_reserve") or 0) == 0, captured_last
    loaded_last = plan_load_dkm(
        {"metal": 10_000, "crystal": 10_000, "deuterium": 800_000},
        cargo_cap=2_000_000,
        fuel=1_000,
        deuterium_reserve=int(captured_last.get("deuterium_reserve") or 0),
    )
    assert loaded_last["deuterium"] == 799_000, loaded_last
    reset_alarm_fs_state()


def test_group_returns_in_short_window() -> None:
    begin_test_settings()
    now = 1_000_000.0
    wave = next_return_wave_at(
        [now + 10, now + 25],
        attack_arrival=now + 180,
        now=now,
    )
    assert wave is not None
    assert abs(wave - (now + 30)) < 1e-6, wave


def test_flee_now_when_late() -> None:
    begin_test_settings()
    now = 1_000_000
    flee_at, lead_s = roll_flee_at(
        now + 60,
        now,
        lead_min_m=3,
        lead_max_m=7,
        rng=random.Random(1),
    )
    assert flee_at == float(now)
    assert 180.0 <= lead_s <= 420.0


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_web_panel_free_port() -> None:
    begin_test_settings()
    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="alarm-fs-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=10) as resp:
            assert resp.status == 200
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=10) as resp:
            body = resp.read().decode("utf-8")
        assert "alarm_fs_enabled" in body
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def main() -> None:
    test_ignore_spy_and_returns()
    test_pick_target_and_speed()
    test_cargo_priority_dkm()
    test_skip_zero_cargo_fields()
    test_cancel_when_attack_gone()
    test_plan_survives_account_reload()
    test_pause_expo_and_dispatch()
    test_no_second_moon_alert()
    test_flee_now_when_late()
    test_fleet_not_ready_on_movement()
    test_send_uses_send_all_ships()
    test_second_wave_after_expo_return()
    test_fs_after_no_ships_when_expo_returns()
    test_no_ships_no_returns_no_loop()
    test_fs_deuterium_reserve_formula()
    test_multiwave_fs_keeps_deuterium_reserve()
    test_group_returns_in_short_window()
    test_web_panel_free_port()
    print("OK: alarm FS — szpieg/powrót, cel/prędkość, DKM, anulowanie, pauza, restart planu, brak księżyca, Flota, sendall, fale powrotów, zapas D, WWW")


if __name__ == "__main__":
    main()
