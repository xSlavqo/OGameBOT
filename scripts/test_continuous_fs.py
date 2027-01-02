"""Ciągły FS: ekspo od razu, dosył w oknie, zapasy, trasa, hub, alarm."""

from __future__ import annotations

import json
import random
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.hub_resolve import (
    get_active_expedition_home_id,
    get_active_hub_id,
    reconcile_active_hub,
)
from backend.bot.game.account.model import Account
from backend.bot.game.calc.flight import Universe
from backend.bot.game.fleet.alarm_fs import alarm_fs_busy, reset_alarm_fs_state
from backend.bot.game.fleet.continuous_fs import (
    EXPO_MOON_DEUT_FALLBACK,
    EXPO_WAVE_KEEP,
    SECOND_MOON_DEUT,
    alarm_fs_runtime_on,
    blank_cycle_state,
    deut_keep_for_origin,
    dispatch_window_open,
    estimate_wave_deut_info,
    eventlist_read_ok,
    expeditions_ready_now,
    expo_wave_keep_ships,
    expeditions_must_wait_fs_confirm,
    fleet_stands_on_moon,
    fs_fleet_on_moon,
    fs_flight_from_trips,
    fs_landing_quiet,
    fs_ships_to_send,
    find_continuous_fs_flight,
    fs_cargo_from_eventlist,
    fs_panel_status,
    last_fs_lookup_status,
    FS_EMPTY_FLEET_MSG,
    FS_NO_EXPO_MOON_MSG,
    keep_ships_for_fs_origin,
    nearest_partner_candidates,
    next_fs_dest_id,
    pick_partner_moon,
    plan_fs_cargo,
    refresh_cycle_from_world,
    reset_continuous_fs_state,
    restore_cycle,
    route_is_moon_pair,
)
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.hub_sweep import plan_hub_sweeps, reset_hub_sweep_state
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
NEAR = "moon-near"
NEAR2 = "moon-near2"
FAR = "moon-far"
PLANET_A = "11"
PLANET_B = "22"
PLANET_C = "33"
PLANET_D = "44"

MOONS = {
    EXPO: {"id": EXPO, "coords": "1:10:8", "name": "Ekspo (k)", "is_moon": True, "galaxy": 1, "system": 10, "position": 8},
    NEAR: {"id": NEAR, "coords": "1:12:4", "name": "Blisko (k)", "is_moon": True, "galaxy": 1, "system": 12, "position": 4},
    NEAR2: {"id": NEAR2, "coords": "1:13:5", "name": "Blisko2 (k)", "is_moon": True, "galaxy": 1, "system": 13, "position": 5},
    FAR: {"id": FAR, "coords": "1:80:6", "name": "Daleko (k)", "is_moon": True, "galaxy": 1, "system": 80, "position": 6},
}

_SETTING_KEYS = (
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "alarm_fs_enabled",
    "dispatch_enabled",
    "expedition_enabled",
    "expedition_home_planet_id",
)


def _planet(pid: str, name: str, g: int, s: int, p: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-cont-fs-"))
    path = folder / "account.json"
    body = {
        "player_name": "Tester",
        "research_plan": [],
        "planets": {
            PLANET_A: _planet(PLANET_A, "A", 1, 10, 8),
            PLANET_B: _planet(PLANET_B, "B", 1, 12, 4),
            PLANET_C: _planet(PLANET_C, "C", 1, 13, 5),
            PLANET_D: _planet(PLANET_D, "D", 1, 80, 6),
        },
        "moons": {
            EXPO: {
                "planet_id": EXPO,
                "name": "Ekspo",
                "coords": "1:10:8",
                "parent_planet_id": PLANET_A,
                "metal": 8_000_000,
                "crystal": 4_000_000,
                "deuterium": 3_000_000,
                "ships": {"202": 20, "203": 80, "204": 10, "214": 1},
                "scanned_at": time.time(),
            },
            NEAR: {
                "planet_id": NEAR,
                "name": "Blisko",
                "coords": "1:12:4",
                "parent_planet_id": PLANET_B,
                "metal": 1_000_000,
                "crystal": 500_000,
                "deuterium": 900_000,
                "ships": {"203": 4},
                "scanned_at": time.time(),
            },
            FAR: {
                "planet_id": FAR,
                "name": "Daleko",
                "coords": "1:80:6",
                "parent_planet_id": PLANET_D,
                "metal": 100,
                "crystal": 100,
                "deuterium": 100,
                "ships": {},
                "scanned_at": time.time(),
            },
        },
        "active_hub_id": FAR,
    }
    _write_json(path, body)
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
        fleet_store._snapshot["time_delta_ms"] = 0
    reset_continuous_fs_state()
    reset_hub_sweep_state()
    reset_alarm_fs_state()
    return path


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _enable_continuous() -> None:
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = EXPO
    settings.expedition_home_planet_id = EXPO
    settings.alarm_fs_enabled = True
    settings.dispatch_enabled = True
    settings.expedition_enabled = True


def test_expo_independent_of_fs() -> None:
    """Ekspo nie czekają na FS — fala w domu jest gotowa także gdy FS leci."""
    begin_test_settings()
    from backend.bot.game.expeditions.tick import _finish_return_confirm
    import backend.bot.game.expeditions.tick as expo_tick

    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        expo_tick._resend_ready_at = None
        expo_tick._return_confirmed = False
        _finish_return_confirm()
        ready = expo_tick._resend_ready_at
        assert ready is not None
        assert ready <= time.time() + 0.05
        flying = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[
                {
                    "is_own": True,
                    "mission_type": 4,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:10:8",
                    "dest_coords": "1:12:4",
                    "arrival_time": time.time() + 600,
                }
            ],
            moon_ships={EXPO: {"203": 10}, NEAR: {}},
            origin_id=EXPO,
            match_dest_id=NEAR,
            eta=time.time() + 600,
        )
        assert flying["phase"] == "flying"
        # ekspo i tak mogą ruszyć: stan FS nie blokuje gotowości fali w domu
        assert flying["window_open"] is False
        cont_fs._save_state(flying)
        _set_fleets(
            [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:10:8",
                    "dest_coords": "1:12:4",
                    "arrival_time": time.time() + 600,
                }
            ]
        )
        assert expeditions_must_wait_fs_confirm() is False
    finally:
        _restore_settings(snap)


def test_dispatch_only_in_landing_window() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        flying = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[
                {
                    "is_own": True,
                    "mission_type": 4,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:10:8",
                    "dest_coords": "1:12:4",
                    "arrival_time": now + 400,
                }
            ],
            moon_ships={EXPO: {"203": 8}, NEAR: {"203": 40}},
            origin_id=EXPO,
            match_dest_id=NEAR,
            eta=now + 400,
            now=now,
        )
        assert flying["phase"] == "flying"
        assert flying["window_open"] is False

        landed_expo = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[],
            moon_ships={EXPO: {"203": 50, "214": 1}, NEAR: {}},
            partner_hint=NEAR,
            now=now,
        )
        assert landed_expo["phase"] == "landed"
        assert landed_expo["standing_id"] == EXPO
        assert landed_expo["window_open"] is True

        landed_near = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[],
            moon_ships={EXPO: {"203": 10}, NEAR: {"203": 60, "214": 1}},
            partner_hint=NEAR,
            dest_hint=NEAR,
            now=now,
        )
        assert landed_near["standing_id"] == NEAR
        assert landed_near["window_open"] is True
        assert next_fs_dest_id(NEAR, EXPO, NEAR) == EXPO
        assert next_fs_dest_id(EXPO, EXPO, NEAR) == NEAR
    finally:
        _restore_settings(snap)


def _set_fleets(rows: list[dict]) -> None:
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = [dict(row) for row in rows]
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"


def _expo_fleet(*, eta_s: int = 600) -> dict:
    now = int(time.time())
    return {
        "is_own": True,
        "mission_type": 15,
        "return_flight": False,
        "origin_moon": True,
        "dest_moon": False,
        "origin_coords": "1:10:8",
        "dest_coords": "1:10:16",
        "arrival_time": now + int(eta_s),
        "phase": "flying",
    }


def test_keep_expo_ships_and_four_waves_deut() -> None:
    """Gdy ekspo nie wyleciały, FS zostawia statki fali. Deuter na 4 fale bez zmian."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        _set_fleets([])
        stock = {202: 20, 203: 80, 204: 10, 214: 1}
        keep = keep_ships_for_fs_origin(
            stock, origin_id=EXPO, expo_id=EXPO, expo_slots=4
        )
        assert keep, keep
        send = fs_ships_to_send(stock, origin_id=EXPO, expo_id=EXPO, keep_ships=keep)
        for sid, n in keep.items():
            have = int(stock.get(sid) or 0)
            left_on_moon = have - int(send.get(sid) or 0)
            assert left_on_moon >= n, (sid, left_on_moon, n, send, keep)
        wave = 50_000
        assert deut_keep_for_origin(EXPO, EXPO, wave_deut=wave) == wave * EXPO_WAVE_KEEP
        cargo = plan_fs_cargo(
            {"metal": 1_000_000, "crystal": 800_000, "deuterium": 1_000_000},
            cargo_cap=5_000_000,
            fuel=10_000,
            deut_keep=wave * EXPO_WAVE_KEEP,
        )
        left_d = 1_000_000 - 10_000 - int(cargo["deuterium"])
        assert left_d >= wave * EXPO_WAVE_KEEP
    finally:
        _restore_settings(snap)


def test_fs_takes_all_ships_when_expo_flying() -> None:
    """Ekspo w drodze: FS zostawia brakującą ładowność, resztę zabiera."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        _set_fleets([_expo_fleet()])
        stock = {202: 20, 203: 80, 204: 10, 214: 1}
        keep = keep_ships_for_fs_origin(
            stock, origin_id=EXPO, expo_id=EXPO, expo_slots=4
        )
        send = fs_ships_to_send(stock, origin_id=EXPO, expo_id=EXPO, keep_ships=keep)
        for sid, n in keep.items():
            left_on_moon = int(stock.get(sid) or 0) - int(send.get(sid) or 0)
            assert left_on_moon >= n, (sid, left_on_moon, n, send, keep)
        assert expeditions_ready_now() is False
    finally:
        _restore_settings(snap)


def test_expo_home_goes_before_dispatch_and_fs() -> None:
    """Ekspo w domu: najpierw fala, FS i dosył czekają."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        _set_fleets([])
        assert expeditions_ready_now() is True
        from backend.bot.game.fleet.continuous_fs import _can_depart

        ok, why = _can_depart(
            {
                "phase": "landed",
                "standing_id": EXPO,
                "dispatch_idle": True,
            },
            EXPO,
        )
        assert ok is False, (ok, why)
        assert why == "najpierw ekspo", why
    finally:
        _restore_settings(snap)


def test_failed_expo_keeps_wave_ships_and_lets_fs_go() -> None:
    """Brak deuteru na ekspo: FS może lecieć, ale zostawia statki fali."""
    begin_test_settings()
    from backend.bot.game.fleet.fuel_wait import reset_fuel_wait_state, set_fuel_wait
    from backend.bot.game.fleet.continuous_fs import _can_depart

    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        _set_fleets([])
        def _low_deut(acc) -> bool:
            moon = acc.moon(EXPO)
            moon.deuterium = 10_000
            return True

        store.mutate_account(_low_deut, save=True)
        set_fuel_wait(EXPO, need_deut=200_000, have=10_000, wave_n=1)
        assert expeditions_ready_now() is False
        stock = {202: 20, 203: 80, 204: 10, 214: 1}
        keep = keep_ships_for_fs_origin(
            stock, origin_id=EXPO, expo_id=EXPO, expo_slots=4
        )
        assert keep, keep
        send = fs_ships_to_send(stock, origin_id=EXPO, expo_id=EXPO, keep_ships=keep)
        for sid, n in keep.items():
            left_on_moon = int(stock.get(sid) or 0) - int(send.get(sid) or 0)
            assert left_on_moon >= n, (sid, left_on_moon, n)
        ok, why = _can_depart(
            {
                "phase": "landed",
                "standing_id": EXPO,
                "dispatch_idle": True,
            },
            EXPO,
        )
        assert ok is True, (ok, why)
    finally:
        reset_fuel_wait_state()
        _restore_settings(snap)


def test_second_moon_leaves_500k_deut() -> None:
    begin_test_settings()
    assert deut_keep_for_origin(NEAR, EXPO, wave_deut=50_000) == SECOND_MOON_DEUT
    cargo = plan_fs_cargo(
        {"metal": 2_000_000, "crystal": 1_000_000, "deuterium": 900_000},
        cargo_cap=10_000_000,
        fuel=8_000,
        deut_keep=SECOND_MOON_DEUT,
    )
    assert cargo["metal"] == 2_000_000
    assert cargo["crystal"] == 1_000_000
    left_d = 900_000 - 8_000 - int(cargo["deuterium"])
    assert left_d >= SECOND_MOON_DEUT
    send = fs_ships_to_send(
        {203: 40, 214: 1},
        origin_id=NEAR,
        expo_id=EXPO,
        keep_ships={203: 20},
    )
    assert send.get(203) == 40


def test_next_fs_takes_returned_transports() -> None:
    """Po dosyle transportery wracają na księżyc startu — kolejny FS je zabiera."""
    begin_test_settings()
    after_dispatch_return = {202: 6, 203: 30, 214: 1}
    send_expo = fs_ships_to_send(
        {202: 26, 203: 110, 204: 10, 214: 1},
        origin_id=EXPO,
        expo_id=EXPO,
        keep_ships={},
    )
    assert int(send_expo.get(203) or 0) == 110
    send_near = fs_ships_to_send(
        after_dispatch_return,
        origin_id=NEAR,
        expo_id=EXPO,
        keep_ships={},
    )
    assert send_near.get(202) == 6
    assert send_near.get(203) == 30


def test_route_only_between_moons() -> None:
    begin_test_settings()
    uni = Universe()
    origin = MOONS[EXPO]
    cand = nearest_partner_candidates(origin, list(MOONS.values()), uni=uni)
    ids = {str(row.get("id")) for row in cand}
    assert FAR not in ids
    assert NEAR in ids or NEAR2 in ids
    picked = pick_partner_moon(origin, list(MOONS.values()), rng=random.Random(1), uni=uni)
    assert picked is not None
    assert picked.get("is_moon")
    assert str(picked.get("id")) != EXPO
    assert str(picked.get("id")) != FAR
    assert route_is_moon_pair(MOONS[EXPO], MOONS[NEAR], expo_id=EXPO, partner_id=NEAR)
    planet = {"id": PLANET_A, "is_moon": False, "galaxy": 1, "system": 10, "position": 8}
    assert not route_is_moon_pair(planet, MOONS[NEAR], expo_id=EXPO, partner_id=NEAR)
    assert not route_is_moon_pair(MOONS[EXPO], MOONS[FAR], expo_id=EXPO, partner_id=NEAR)


def test_hub_and_sweep_do_not_take_over() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        account = store.load_account()
        hid = get_active_hub_id(account, settings)
        assert hid == EXPO, hid
        home = get_active_expedition_home_id(account, settings)
        assert home == EXPO, home
        followed = reconcile_active_hub(settings)
        assert followed == EXPO
        live = store.load_account()
        assert str(live.active_hub_id or "") == EXPO

        def _park_on_near(acc) -> bool:
            expo = acc.moon(EXPO)
            near = acc.moon(NEAR)
            expo.ships = {"203": 8}
            near.ships = {"203": 70, "214": 1}
            return True

        store.mutate_account(_park_on_near, save=True)
        reset_continuous_fs_state()
        live = store.load_account()
        hid_near = get_active_hub_id(live, settings)
        assert hid_near == EXPO, hid_near
        home_still = get_active_expedition_home_id(live, settings)
        assert home_still == EXPO, home_still
        followed_near = reconcile_active_hub(settings)
        assert followed_near == EXPO
        live = store.load_account()
        assert str(live.active_hub_id or "") == EXPO
        plans = plan_hub_sweeps(
            live,
            settings,
            [],
            fleet_max=10,
            fleet_used=1,
            moons={
                EXPO: {"id": EXPO, "coords": "1:10:8"},
                NEAR: {"id": NEAR, "coords": "1:12:4"},
            },
            active_hub_id=NEAR,
        )
        assert plans == []
    finally:
        _restore_settings(snap)


def test_alarm_off_in_continuous_mode() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        settings.alarm_fs_enabled = True
        settings.continuous_fs_enabled = False
        assert alarm_fs_runtime_on() is True
        _enable_continuous()
        assert alarm_fs_runtime_on() is False
        assert alarm_fs_busy() is False
        settings.continuous_fs_enabled = False
        settings.alarm_fs_enabled = True
        assert alarm_fs_runtime_on() is True
    finally:
        _restore_settings(snap)


def test_restart_restores_from_fleets_and_moons() -> None:
    begin_test_settings()
    now = time.time()
    flying = restore_cycle(
        expo_id=EXPO,
        moons=MOONS,
        fleets=[
            {
                "is_own": True,
                "mission_type": 4,
                "origin_moon": True,
                "dest_moon": True,
                "origin_coords": "1:12:4",
                "dest_coords": "1:10:8",
                "arrival_time": now + 200,
            }
        ],
        moon_ships={EXPO: {"203": 8}, NEAR: {}},
        origin_id=NEAR,
        match_dest_id=EXPO,
        eta=now + 200,
        now=now,
    )
    assert flying["phase"] == "flying"
    assert flying["partner_id"] == NEAR
    assert flying["dest_id"] == EXPO
    cold = restore_cycle(
        expo_id=EXPO,
        moons=MOONS,
        fleets=[
            {
                "is_own": True,
                "mission_type": 4,
                "origin_moon": True,
                "dest_moon": True,
                "origin_coords": "1:12:4",
                "dest_coords": "1:10:8",
                "arrival_time": now + 200,
            }
        ],
        moon_ships={EXPO: {"203": 5}, NEAR: {"203": 70}},
        now=now,
    )
    assert cold["phase"] == "landed"
    assert cold["standing_id"] == NEAR
    landed = restore_cycle(
        expo_id=EXPO,
        moons=MOONS,
        fleets=[],
        moon_ships={EXPO: {"203": 5}, NEAR: {"203": 70}},
        dest_hint=NEAR,
        now=now,
    )
    assert landed["phase"] == "landed"
    assert landed["standing_id"] == NEAR
    assert landed["dest_id"] == EXPO


def test_default_continuous_off() -> None:
    begin_test_settings()
    from backend.bot.core.state.settings import _DEFAULTS

    assert _DEFAULTS["continuous_fs_enabled"] is False


def test_restart_empty_ram_keeps_expo_deut() -> None:
    """Restart z pustą RAM: zużycie z account.json, potem wzór, zapas nigdy 0."""
    begin_test_settings()
    from backend.bot.game.fleet.fuel_wait import (
        forget_expo_consumption_ram,
        last_expo_consumption,
        remember_expo_consumption,
        reset_fuel_wait_state,
    )

    snap = _save_settings()
    try:
        path = _use_temp()
        _enable_continuous()
        reset_fuel_wait_state()
        remember_expo_consumption(EXPO, 28_000)
        saved = json.loads(path.read_text(encoding="utf-8"))
        row = (saved.get("last_expo_consumption") or {}).get(EXPO)
        n = int(row.get("n") or 0) if isinstance(row, dict) else int(row or 0)
        assert n == 28_000
        if isinstance(row, dict):
            assert float(row.get("at") or 0) > 0
            assert int(row.get("ver") or 0) >= 1

        forget_expo_consumption_ram()
        store.reset_account_memory()
        assert last_expo_consumption(EXPO) == 28_000
        wave, src = estimate_wave_deut_info(store.load_account(), EXPO, 4)
        assert src == "pamięć", src
        assert wave == 28_000 * 3 * 4 // 2
        keep = deut_keep_for_origin(EXPO, EXPO, wave_deut=wave)
        assert keep == wave * EXPO_WAVE_KEEP
        assert keep > 0

        reset_fuel_wait_state()
        forget_expo_consumption_ram()
        wave_f, src_f = estimate_wave_deut_info(store.load_account(), EXPO, 4)
        assert src_f == "wzór", (src_f, wave_f)
        assert wave_f > 0
        keep_f = deut_keep_for_origin(EXPO, EXPO, wave_deut=wave_f)
        assert keep_f == wave_f * EXPO_WAVE_KEEP
        assert keep_f > 0

        def _empty_ships(acc) -> bool:
            moon = acc.moon(EXPO)
            moon.ships = {}
            return True

        store.mutate_account(_empty_ships, save=True)
        reset_fuel_wait_state()
        forget_expo_consumption_ram()
        wave_z, src_z = estimate_wave_deut_info(store.load_account(), EXPO, 4)
        assert src_z == "awaryjny", src_z
        assert wave_z == 0
        keep_z = deut_keep_for_origin(EXPO, EXPO, wave_deut=wave_z)
        assert keep_z == EXPO_MOON_DEUT_FALLBACK
        assert keep_z > 0
        cargo = plan_fs_cargo(
            {"metal": 8_000_000, "crystal": 4_000_000, "deuterium": 3_000_000},
            cargo_cap=20_000_000,
            fuel=10_000,
            deut_keep=keep_z,
        )
        left_d = 3_000_000 - 10_000 - int(cargo["deuterium"])
        assert left_d >= EXPO_MOON_DEUT_FALLBACK
    finally:
        reset_fuel_wait_state()
        _restore_settings(snap)


def test_quiet_window_before_landing() -> None:
    """Od ~1 min przed lądowaniem do odlotu: cisza na budowę / badania / FŻ."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["eta"] = now + 30
        cont_fs._save_state(state)
        assert fs_landing_quiet(now=now) is True
        state["eta"] = now + 180
        cont_fs._save_state(state)
        assert fs_landing_quiet(now=now) is False
        state["phase"] = "landed"
        state["eta"] = 0
        cont_fs._save_state(state)
        assert fs_landing_quiet(now=now) is True
        state["phase"] = "flying"
        state["eta"] = now + 400
        cont_fs._save_state(state)
        assert fs_landing_quiet(now=now) is False
    finally:
        _restore_settings(snap)


def test_restart_uses_saved_dest_as_standing() -> None:
    """Po restarcie cel wysłanego FS = księżyc postoju, nawet gdy statki są gdzie indziej."""
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp()
        _enable_continuous()
        _set_fleets([])
        landed_hint = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[],
            moon_ships={EXPO: {"203": 80}, NEAR: {"203": 4}},
            dest_hint=NEAR,
        )
        assert landed_hint["standing_id"] == NEAR
        assert landed_hint["sent_dest_id"] == NEAR

        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = time.time() - 10
        cont_fs._save_state(state)
        saved = json.loads(path.read_text(encoding="utf-8"))
        assert str((saved.get("continuous_fs_state") or {}).get("sent_dest_id") or "") == NEAR

        cont_fs._ram_state = {}
        store.reset_account_memory()
        restored = refresh_cycle_from_world()
        assert restored["phase"] == "landed", restored
        assert restored["standing_id"] == NEAR, restored
        assert restored["ships_confirmed"] is False
        assert restored["window_open"] is False
        assert dispatch_window_open() is False
    finally:
        _restore_settings(snap)


def test_failed_eventlist_is_not_landing() -> None:
    """Nieudany odczyt eventlisty nie przestawia FS na lądowanie."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = time.time() + 200
        cont_fs._save_state(state)
        with fleet_store._lock:
            fleet_store._snapshot["fleets"] = []
            fleet_store._snapshot["source"] = "memory"
            fleet_store._snapshot["updated_at"] = time.time()
        assert eventlist_read_ok() is False
        kept = refresh_cycle_from_world()
        assert kept["phase"] == "flying", kept
        assert kept["dest_id"] == NEAR
        assert kept["window_open"] is False

        with fleet_store._lock:
            fleet_store._snapshot["source"] = "empty"
        kept_empty = refresh_cycle_from_world()
        assert kept_empty["phase"] == "flying", kept_empty

        with fleet_store._lock:
            fleet_store._snapshot["fleets"] = []
            fleet_store._snapshot["source"] = "live"
            fleet_store._snapshot["updated_at"] = time.time()
        still_flying = refresh_cycle_from_world()
        assert still_flying["phase"] == "flying", still_flying
        assert still_flying["window_open"] is False
    finally:
        _restore_settings(snap)


def test_recalled_fs_return_flight_goes_home() -> None:
    """Zawrócony Stacjonuj wraca na księżyc startu, nie na stary cel."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        back_row = {
            "is_own": True,
            "mission_type": 4,
            "return_flight": True,
            "origin_moon": True,
            "dest_moon": True,
            "origin_coords": "1:12:4",
            "dest_coords": "1:10:8",
            "arrival_time": now + 180,
        }
        found = find_continuous_fs_flight([back_row], MOONS, EXPO, returning=True)
        assert found is not None
        assert found["dest_id"] == NEAR
        assert found["away_id"] == EXPO
        assert find_continuous_fs_flight([back_row], MOONS, EXPO) is None

        flying_back = restore_cycle(
            expo_id=EXPO,
            moons=MOONS,
            fleets=[back_row],
            moon_ships={EXPO: {"203": 8}, NEAR: {}},
            partner_hint=NEAR,
            origin_id=NEAR,
            match_dest_id=EXPO,
            now=now,
        )
        assert flying_back["phase"] == "flying"
        assert flying_back["standing_id"] == NEAR
        assert flying_back["dest_id"] == NEAR
        assert flying_back["partner_id"] == NEAR
        assert flying_back["window_open"] is False

        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = NEAR
        state["partner_id"] = NEAR
        state["dest_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["eta"] = now + 800
        cont_fs._save_state(state)
        _set_fleets([back_row])
        refreshed = refresh_cycle_from_world()
        assert refreshed["phase"] == "flying", refreshed
        assert refreshed["dest_id"] == NEAR, refreshed
        assert refreshed["standing_id"] == NEAR, refreshed
        assert abs(float(refreshed["eta"]) - (now + 180)) < 2

        landed = cont_fs._land_recalled_fs(refreshed, NEAR, EXPO)
        assert landed["phase"] == "landed"
        assert landed["standing_id"] == NEAR
        assert landed["sent_dest_id"] == NEAR
        assert landed["dest_id"] == EXPO
        assert landed["ships_confirmed"] is True
        assert landed["window_open"] is True
    finally:
        _restore_settings(snap)


def _put_scan_on_object(scan: dict) -> dict:
    from backend.bot.game.account.fleet_stock import save_body_fleet

    body = dict(scan)
    body.setdefault("scanned_at", time.time())
    body.setdefault("metalOnPlanet", 8_000_000)
    body.setdefault("crystalOnPlanet", 4_000_000)
    body.setdefault("deuteriumOnPlanet", 3_000_000)
    save_body_fleet(body, source="test")
    body["_save_ok"] = True
    return body


def test_fs_refreshes_fleet_before_scan() -> None:
    """Po lądowaniu Flota musi wejść od nowa, inaczej shipsOnPlanet zostaje stare."""
    from unittest.mock import MagicMock, patch

    begin_test_settings()
    _use_temp()
    page = MagicMock()
    scan = {
        "originPlanetId": EXPO,
        "shipsOnPlanet": [{"id": 203, "number": 10}],
    }
    _put_scan_on_object(scan)
    state = blank_cycle_state()
    state["sent_ships"] = {"203": 10}
    cont_fs._ram_state = dict(state)
    with (
        patch("backend.bot.game.expeditions.ui.switch_home_planet"),
        patch("backend.bot.game.expeditions.ui.refresh_fleet_page") as refresh,
        patch("backend.bot.game.fleet.continuous_fs.scan_fleetdispatch", return_value=scan),
        patch("backend.bot.game.fleet.continuous_fs._apply_confirm_scan"),
        patch("backend.bot.game.fleet.continuous_fs.human_delay"),
    ):
        assert cont_fs.confirm_standing_on_moon(page, EXPO) is True
        refresh.assert_called_once_with(page)


def test_refresh_fleet_only_when_already_there() -> None:
    """Z innej zakładki wystarczy wejść na Flotę. Odświeżenie tylko gdy już tam stoimy."""
    from unittest.mock import MagicMock, patch

    from backend.bot.game.expeditions.ui import refresh_fleet_page

    away = MagicMock()
    away.url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=overview"
    with (
        patch("backend.bot.game.nav.left.go_to_overview") as overview,
        patch("backend.bot.game.expeditions.ui.open_fleet_page") as open_fleet,
        patch("backend.bot.game.expeditions.ui.human_delay"),
    ):
        refresh_fleet_page(away)
        overview.assert_not_called()
        open_fleet.assert_called_once_with(away)

    on_fleet = MagicMock()
    on_fleet.url = (
        "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=fleetdispatch"
    )
    with (
        patch("backend.bot.game.nav.left.go_to_overview", return_value=True) as overview,
        patch("backend.bot.game.expeditions.ui.open_fleet_page") as open_fleet,
        patch("backend.bot.game.expeditions.ui.human_delay"),
    ):
        refresh_fleet_page(on_fleet)
        overview.assert_called_once_with(on_fleet)
        open_fleet.assert_called_once_with(on_fleet)


def test_send_requires_fleet_on_standing_moon() -> None:
    """Przed nowym FS obiekt księżyca postoju musi mieć ruchome statki."""
    begin_test_settings()
    _use_temp()
    ok_scan = {
        "originPlanetId": NEAR,
        "shipsOnPlanet": [{"id": 203, "number": 40}, {"id": 212, "number": 8}],
        "metalOnPlanet": 1_000_000,
        "crystalOnPlanet": 500_000,
        "deuteriumOnPlanet": 900_000,
    }
    _put_scan_on_object(ok_scan)
    assert fleet_stands_on_moon(ok_scan, NEAR) is True
    wrong_moon = dict(ok_scan)
    wrong_moon["originPlanetId"] = EXPO
    assert fleet_stands_on_moon(wrong_moon, NEAR) is False
    empty = {
        "originPlanetId": NEAR,
        "shipsOnPlanet": [{"id": 212, "number": 8}],
        "metalOnPlanet": 1_000_000,
        "crystalOnPlanet": 500_000,
        "deuteriumOnPlanet": 900_000,
    }
    _put_scan_on_object(empty)
    assert fleet_stands_on_moon(empty, NEAR) is False
    assert fleet_stands_on_moon(None, NEAR) is False


def test_confirm_rejects_expo_leftovers_until_fs_fleet() -> None:
    """Na 002 resztki fali nie przechodzą confirm. Po flocie FS pula idzie ze skanu."""
    from unittest.mock import MagicMock, patch

    from backend.bot.game.account.store import load_account

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        leftover = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 202, "number": 296}, {"id": 203, "number": 2433}],
            "metalOnPlanet": 238_125_000,
            "crystalOnPlanet": 73_125_000,
            "deuteriumOnPlanet": 61_927,
        }
        fs_scan = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 202, "number": 93609}, {"id": 203, "number": 58003}],
            "metalOnPlanet": 1_199_504_932,
            "crystalOnPlanet": 958_972_863,
            "deuteriumOnPlanet": 483_093_112,
        }
        sent = {"202": 93000, "203": 55000}
        _put_scan_on_object(leftover)
        assert fs_fleet_on_moon(leftover, EXPO, sent) is False
        _put_scan_on_object(fs_scan)
        assert fs_fleet_on_moon(fs_scan, EXPO, sent) is True
        after_wave = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 202, "number": 93609}, {"id": 203, "number": 20000}],
            "metalOnPlanet": 1_199_504_932,
            "crystalOnPlanet": 958_972_863,
            "deuteriumOnPlanet": 483_093_112,
        }
        _put_scan_on_object(after_wave)
        assert fs_fleet_on_moon(after_wave, EXPO, sent) is False
        assert fs_fleet_on_moon(after_wave, EXPO, sent, {"203": 40000}) is True

        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["landed_at"] = time.time()
        state["ships_confirmed"] = False
        state["sent_ships"] = sent
        cont_fs._save_state(state)

        page = MagicMock()
        with (
            patch("backend.bot.game.expeditions.ui.switch_home_planet"),
            patch("backend.bot.game.expeditions.ui.refresh_fleet_page"),
            patch(
                "backend.bot.game.fleet.continuous_fs.scan_fleetdispatch",
                side_effect=lambda _page: _put_scan_on_object(leftover),
            ),
            patch("backend.bot.game.fleet.continuous_fs.human_delay"),
        ):
            assert cont_fs.confirm_standing_on_moon(page, EXPO) is False

        with (
            patch("backend.bot.game.expeditions.ui.switch_home_planet"),
            patch("backend.bot.game.expeditions.ui.refresh_fleet_page"),
            patch(
                "backend.bot.game.fleet.continuous_fs.scan_fleetdispatch",
                side_effect=lambda _page: _put_scan_on_object(fs_scan),
            ),
            patch("backend.bot.game.fleet.continuous_fs.human_delay"),
        ):
            assert cont_fs.confirm_standing_on_moon(page, EXPO) is True

        account = load_account()
        moon = account.moon(EXPO)
        assert moon is not None
        assert int(moon.metal) == 1_199_504_932
        assert int(moon.deuterium) == 483_093_112
        ships = moon.ships or {}
        assert int(ships.get("203") or ships.get(203) or 0) == 58003
        assert int(ships.get("202") or ships.get(202) or 0) == 93609
    finally:
        _restore_settings(snap)


def test_expo_wait_only_when_fs_lands_on_expo_moon() -> None:
    """Ekspo z 002 startują, gdy FS leci na drugi księżyc. Czekają przy lądowaniu na 002."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        flying_near = blank_cycle_state()
        flying_near["phase"] = "flying"
        flying_near["standing_id"] = EXPO
        flying_near["partner_id"] = NEAR
        flying_near["dest_id"] = NEAR
        flying_near["sent_dest_id"] = NEAR
        flying_near["eta"] = now + 30
        cont_fs._save_state(flying_near)
        _set_fleets(
            [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:10:8",
                    "dest_coords": "1:12:4",
                    "arrival_time": now + 30,
                }
            ]
        )
        assert expeditions_must_wait_fs_confirm(now=now) is False

        flying_expo = dict(flying_near)
        flying_expo["standing_id"] = NEAR
        flying_expo["dest_id"] = EXPO
        flying_expo["sent_dest_id"] = EXPO
        flying_expo["eta"] = now + 30
        cont_fs._save_state(flying_expo)
        _set_fleets(
            [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "1:12:4",
                    "dest_coords": "1:10:8",
                    "arrival_time": now + 30,
                }
            ]
        )
        assert expeditions_must_wait_fs_confirm(now=now) is True

        landed = blank_cycle_state()
        landed["phase"] = "landed"
        landed["standing_id"] = EXPO
        landed["sent_dest_id"] = EXPO
        landed["landed_at"] = now
        landed["ships_confirmed"] = False
        landed["sent_ships"] = {"203": 50000}
        cont_fs._save_state(landed)
        cont_fs._need_fresh_ships = False
        _set_fleets([])
        assert expeditions_must_wait_fs_confirm(now=now) is True

        landed["standing_id"] = NEAR
        landed["sent_dest_id"] = NEAR
        cont_fs._save_state(landed)
        assert expeditions_must_wait_fs_confirm(now=now) is False
    finally:
        _restore_settings(snap)


def test_old_scan_does_not_overwrite_hub_after_landing() -> None:
    """Skan starszy niż lądowanie nie cofa kupki, statków ani paliwa huba."""
    from backend.bot.game.account.hub_queue import hub_cargo_ships, remember_hub_ships
    from backend.bot.game.account.hub_scan import moon_hub_stock, save_from_fleet_scan, save_hub_bar
    from backend.bot.game.account.store import load_account, mutate_account
    from backend.bot.game.fleet.fuel_wait import last_expo_consumption, remember_expo_consumption
    from backend.bot.game.fleet_watch.store import get_slots, save_fleet_slots

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        save_hub_bar(EXPO, 1_199_504_932, 958_972_863, 483_093_112)
        remember_hub_ships(
            type("Hub", (), {"id": EXPO, "is_moon": True})(),
            [{"id": 202, "number": 12}, {"id": 203, "number": 40}],
        )
        remember_expo_consumption(EXPO, 28_000)
        save_fleet_slots(fleet_max=10, expedition_max=4)
        landed_at = time.time()
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["landed_at"] = landed_at
        state["ships_confirmed"] = True
        state["window_open"] = True
        cont_fs._save_state(state)
        old = {
            "originPlanetId": EXPO,
            "metalOnPlanet": 238_125_000,
            "crystalOnPlanet": 73_125_000,
            "deuteriumOnPlanet": 61_927,
            "scanned_at": landed_at - 20,
        }
        assert save_from_fleet_scan(old, EXPO) is False
        moon = load_account().moon(EXPO)
        assert moon is not None
        assert int(moon.deuterium) == 483_093_112
        assert int(moon.metal) == 1_199_504_932
        assert float(moon.at or 0) > 0
        assert int(moon.ver or 0) >= 1

        # Stary skan statków nie nadpisuje; czytnik odrzuca wpis sprzed lądowania.
        remember_hub_ships(
            type("Hub", (), {"id": EXPO, "is_moon": True})(),
            [{"id": 202, "number": 1}, {"id": 203, "number": 1}],
            scan_at=landed_at - 15,
        )
        moon = load_account().moon(EXPO)
        assert moon is not None
        assert int(moon.ships.get("203") or 0) == 40
        assert float(moon.ships_at or 0) > 0
        assert int(moon.ships_ver or 0) >= 1

        def _age_hub(account) -> None:
            live = account.moon(EXPO)
            if live is None:
                return
            live.at = landed_at - 30
            live.scanned_at = landed_at - 30
            live.ships_at = landed_at - 30
            rows = dict(account.last_expo_consumption or {})
            fuel = dict(rows.get(EXPO) or {})
            fuel["n"] = 28_000
            fuel["at"] = landed_at - 30
            fuel["ver"] = int(fuel.get("ver") or 1)
            rows[EXPO] = fuel
            account.last_expo_consumption = rows

        mutate_account(_age_hub, save=True)
        stale = moon_hub_stock(type("Hub", (), {"id": EXPO, "is_moon": True})())
        assert stale == {"metal": 0, "crystal": 0, "deuterium": 0}
        ships, known = hub_cargo_ships(
            load_account(),
            type("Hub", (), {"id": EXPO, "is_moon": True})(),
        )
        assert known is False
        assert int(ships.get(203) or 0) == 0
        assert last_expo_consumption(EXPO) == 28_000

        # Świeży zapis po lądowaniu znowu wchodzi.
        save_hub_bar(EXPO, 1_199_504_932, 958_972_863, 483_093_112)
        remember_hub_ships(
            type("Hub", (), {"id": EXPO, "is_moon": True})(),
            [{"id": 202, "number": 12}, {"id": 203, "number": 40}],
        )
        remember_expo_consumption(EXPO, 28_000)
        moon = load_account().moon(EXPO)
        assert moon is not None
        assert int(moon.deuterium) == 483_093_112
        assert last_expo_consumption(EXPO) == 28_000
        ships, known = hub_cargo_ships(
            load_account(),
            type("Hub", (), {"id": EXPO, "is_moon": True})(),
        )
        assert known is True
        assert int(ships.get(203) or 0) == 40

        slots = get_slots()
        assert int(slots.get("fleet_max") or 0) == 10
        assert float(slots.get("at") or 0) > 0
        assert int(slots.get("ver") or 0) >= 1
        fs_state = load_account().continuous_fs_state or {}
        assert float(fs_state.get("at") or 0) > 0
        assert int(fs_state.get("ver") or 0) >= 1
    finally:
        _restore_settings(snap)


def patch_trip_rows(rows: dict):
    from unittest.mock import patch

    return patch("backend.bot.game.fleet.continuous_fs._trip_rows", return_value=rows)


def test_trip_memory_keeps_fs_flying_when_eventlist_misses() -> None:
    """Gdy eventlista zgubi FS, pamięć trasy trzyma lot do ETA."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        trip = fs_flight_from_trips(
            {
                "4|1:12:4|1:10:8|1": {
                    "mission_type": 4,
                    "origin_coords": "1:12:4",
                    "dest_coords": "1:10:8",
                    "out_at": now + 400,
                }
            },
            MOONS,
            EXPO,
            now=now,
        )
        assert trip is not None
        assert trip["dest_id"] == EXPO
        assert trip["origin_id"] == NEAR

        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = NEAR
        state["dest_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["eta"] = now + 400
        cont_fs._save_state(state)
        _set_fleets([])
        with patch_trip_rows(
            {
                "fs": {
                    "mission_type": 4,
                    "origin_coords": "1:12:4",
                    "dest_coords": "1:10:8",
                    "out_at": now + 400,
                }
            }
        ):
            kept = refresh_cycle_from_world()
        assert kept["phase"] == "flying", kept
        assert kept["dest_id"] == EXPO, kept
        assert kept["window_open"] is False

        landed = blank_cycle_state()
        landed["phase"] = "landed"
        landed["standing_id"] = EXPO
        landed["partner_id"] = NEAR
        landed["dest_id"] = NEAR
        landed["sent_dest_id"] = EXPO
        landed["ships_confirmed"] = True
        landed["window_open"] = True
        cont_fs._save_state(landed)
        with patch_trip_rows(
            {
                "fs": {
                    "mission_type": 4,
                    "origin_coords": "1:12:4",
                    "dest_coords": "1:10:8",
                    "out_at": now + 400,
                }
            }
        ):
            stayed = refresh_cycle_from_world()
        assert stayed["phase"] == "landed", stayed
        assert stayed["standing_id"] == EXPO, stayed
        assert stayed["ships_confirmed"] is True
    finally:
        _restore_settings(snap)


def test_landed_at_stays_while_waiting_confirm() -> None:
    """Kolejne odświeżenie cyklu nie przesuwa landed_at — inaczej hub odrzuca świeży skan."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        landed_at = time.time() - 30
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = EXPO
        state["landed_at"] = landed_at
        state["ships_confirmed"] = False
        state["window_open"] = False
        cont_fs._save_state(state)
        _set_fleets([])
        refreshed = refresh_cycle_from_world()
        assert refreshed["phase"] == "landed", refreshed
        assert abs(float(refreshed.get("landed_at") or 0) - landed_at) < 0.01, refreshed
    finally:
        _restore_settings(snap)


def test_missing_flight_scans_home_then_dest() -> None:
    """Przed ETA zero wizyt. Po ETA + margines najpierw cel, potem start, nie częściej niż co 90 s."""
    from unittest.mock import MagicMock, patch

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        trip = {
            "fs": {
                "mission_type": 4,
                "origin_coords": "1:12:4",
                "dest_coords": "1:10:8",
                "out_at": now + 400,
            }
        }
        page = MagicMock()
        page.url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame"
        visits: list[str] = []

        def _flying_state(*, eta: float, fleet_id: str = "") -> dict:
            state = blank_cycle_state()
            state["phase"] = "flying"
            state["standing_id"] = NEAR
            state["partner_id"] = NEAR
            state["dest_id"] = EXPO
            state["sent_dest_id"] = EXPO
            state["eta"] = eta
            state["fleet_id"] = fleet_id
            state["sent_ships"] = {"202": 90000, "203": 55000}
            cont_fs._save_state(state)
            cont_fs._recall_scan_at = 0.0
            cont_fs._recall_next_is_dest = True
            return state

        def _confirm(_page, moon_id, **_kw):
            visits.append(str(moon_id))
            return False

        _set_fleets([])
        state = _flying_state(eta=now + 400)
        with (
            patch_trip_rows(trip),
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch(
                "backend.bot.game.fleet.continuous_fs.confirm_standing_on_moon",
                side_effect=_confirm,
            ),
        ):
            cont_fs._check_recalled_fs(None, state, EXPO)
        assert visits == [], visits
        still_early = cont_fs.cycle_state()
        assert still_early["phase"] == "flying", still_early

        visits.clear()
        state = _flying_state(eta=now - 70)
        with (
            patch_trip_rows({}),
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch(
                "backend.bot.game.fleet.continuous_fs.confirm_standing_on_moon",
                side_effect=lambda _page, moon_id, **_kw: moon_id == EXPO,
            ),
        ):
            cont_fs._check_recalled_fs(None, state, EXPO)
        arrived = cont_fs.cycle_state()
        assert arrived["phase"] == "landed", arrived
        assert arrived["standing_id"] == EXPO, arrived
        assert arrived["ships_confirmed"] is True
        with patch_trip_rows({}):
            stayed = refresh_cycle_from_world()
        assert stayed["phase"] == "landed", stayed
        assert stayed["standing_id"] == EXPO, stayed

        visits.clear()
        state = _flying_state(eta=now - 70)
        with (
            patch_trip_rows({}),
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch(
                "backend.bot.game.fleet.continuous_fs.confirm_standing_on_moon",
                side_effect=_confirm,
            ),
        ):
            cont_fs._check_recalled_fs(None, state, EXPO)
            cont_fs._check_recalled_fs(None, state, EXPO)
        assert visits == [EXPO], visits
        still = cont_fs.cycle_state()
        assert still["phase"] == "flying", still
        assert still["dest_id"] == EXPO, still

        visits.clear()
        state = _flying_state(eta=now - 70)
        cont_fs._recall_scan_at = now - 91
        with (
            patch_trip_rows({}),
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch(
                "backend.bot.game.fleet.continuous_fs.confirm_standing_on_moon",
                side_effect=lambda _page, moon_id, **_kw: moon_id == NEAR,
            ),
        ):
            cont_fs._recall_next_is_dest = False
            cont_fs._check_recalled_fs(None, state, EXPO)
        recalled = cont_fs.cycle_state()
        assert recalled["phase"] == "landed", recalled
        assert recalled["standing_id"] == NEAR, recalled
        assert recalled["ships_confirmed"] is True
    finally:
        _restore_settings(snap)


def test_scan_before_game_arrival_is_rejected() -> None:
    """Skan 3 s przed przylotem z gry jest odrzucony, skan 1 s po jest przyjęty."""
    from backend.bot.game.account.freshness import hub_entry_fresh, scan_older_than_landing
    from backend.bot.game.account.hub_queue import hub_stock
    from backend.bot.game.account.hub_scan import save_from_fleet_scan, save_hub_bar
    from backend.bot.game.account.store import load_account

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        fleet_store.remember_eventlist_time_delta(0)
        landed_at = time.time()
        early = landed_at - 3.0
        late = landed_at + 1.0
        assert scan_older_than_landing(early, landed_at) is True
        assert scan_older_than_landing(late, landed_at) is False
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["landed_at"] = landed_at
        state["ships_confirmed"] = True
        state["window_open"] = True
        cont_fs._save_state(state)
        save_hub_bar(EXPO, 100, 100, 100, at=landed_at - 40)
        assert hub_entry_fresh(EXPO, early, what="kupka") is False
        old = {
            "originPlanetId": EXPO,
            "metalOnPlanet": 238_125_000,
            "crystalOnPlanet": 73_125_000,
            "deuteriumOnPlanet": 61_927,
            "scanned_at": early,
        }
        assert save_from_fleet_scan(old, EXPO, force=True, source="FS") is False
        assert hub_entry_fresh(EXPO, late, what="kupka") is True
        fresh = {
            "originPlanetId": EXPO,
            "metalOnPlanet": 1_216_092_554,
            "crystalOnPlanet": 611_058_867,
            "deuteriumOnPlanet": 524_893_817,
            "scanned_at": late,
        }
        assert save_from_fleet_scan(fresh, EXPO, force=True, source="FS") is True
        stock = hub_stock(
            load_account(),
            type("Hub", (), {"id": EXPO, "is_moon": True, "flying": False})(),
        )
        assert int(stock["metal"]) == 1_216_092_554
    finally:
        _restore_settings(snap)


def test_plan_before_confirm_is_not_used() -> None:
    """Plan policzony przed confirm nie idzie do dosyłu."""
    from backend.bot.game.account.demand import (
        demand_stale_reason,
        load_planet_demand,
        refresh_planet_demand,
    )
    from backend.bot.game.account.orchestrator import plan_for_readers
    from backend.bot.game.account.store import load_account

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["landed_at"] = now - 20
        state["ships_confirmed"] = False
        state["confirmed_at"] = 0.0
        cont_fs._save_state(state)
        live = load_account()
        refresh_planet_demand(live, trips=[], now=now - 5)
        before = load_planet_demand()
        assert float(before.get("computed_at") or 0) == now - 5

        state["ships_confirmed"] = True
        state["confirmed_at"] = now
        state["window_open"] = True
        cont_fs._save_state(state)
        live = load_account()
        reason = demand_stale_reason(load_planet_demand(), live)
        assert reason in ("plan sprzed confirm", "wejście nowsze niż plik"), reason

        called = {"n": 0}
        real_plan = __import__(
            "backend.bot.game.account.orchestrator", fromlist=["plan_account"]
        ).plan_account

        def _count(*args, **kwargs):
            called["n"] += 1
            return real_plan(*args, **kwargs)

        from unittest.mock import patch

        with patch("backend.bot.game.account.orchestrator.plan_account", side_effect=_count):
            painted = plan_for_readers(live, who="dosył", trips=[], now=now + 1)
        assert painted.get("dispatch") is not None or painted.get("plan_computing")
        assert called["n"] == 0
    finally:
        _restore_settings(snap)


def test_rejected_pool_does_not_close_dispatch_window() -> None:
    """Pula odrzucona jako stara nie oznacza dosyłu za skończony."""
    from backend.bot.game.account.store import mutate_account
    from backend.bot.game.fleet.continuous_fs import hub_dispatch_data_fresh, mark_dispatch_idle

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        landed_at = time.time()
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["sent_dest_id"] = EXPO
        state["landed_at"] = landed_at
        state["ships_confirmed"] = True
        state["confirmed_at"] = landed_at
        state["window_open"] = True
        state["dispatch_idle"] = False
        state["cargo_metal"] = 800_000_000
        state["cargo_crystal"] = 200_000_000
        state["cargo_deuterium"] = 50_000_000
        state["cargo_source"] = "formularz"
        cont_fs._save_state(state)

        def _age_hub(account) -> None:
            moon = account.moon(EXPO)
            if moon is None:
                return
            moon.at = landed_at - 30
            moon.scanned_at = landed_at - 30
            moon.metal = 1_216_092_554
            moon.crystal = 611_058_867
            moon.deuterium = 524_893_817

        mutate_account(_age_hub, save=True)
        fresh, why = hub_dispatch_data_fresh()
        assert fresh is False, why
        mark_dispatch_idle()
        after = cont_fs.cycle_state()
        assert after.get("dispatch_idle") is False, after
        assert dispatch_window_open() is True
    finally:
        _restore_settings(snap)


def test_fs_waits_for_dispatch_until_idle_or_limit() -> None:
    """FS nie odlatuje, dopóki dosył nie skończy okna. Po 5 min wolno lecieć."""
    from backend.bot.game.fleet.continuous_fs import DISPATCH_WAIT_LIMIT_S, _can_depart

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        _set_fleets([])
        now = time.time()
        waiting = {
            "phase": "landed",
            "standing_id": NEAR,
            "dispatch_idle": False,
            "landed_at": now,
        }
        ok, why = _can_depart(waiting, EXPO)
        assert ok is False, (ok, why)
        assert why == "najpierw dosył", why

        late = dict(waiting)
        late["landed_at"] = now - DISPATCH_WAIT_LIMIT_S - 1
        ok, why = _can_depart(late, EXPO)
        assert ok is True, (ok, why)
    finally:
        _restore_settings(snap)


def _stacjonuj_row(
    *,
    origin: str,
    dest: str,
    eta: float,
    fleet_id: str = "",
    ships_total: int = 0,
    cargo: dict | None = None,
    returning: bool = False,
) -> dict:
    row = {
        "is_own": True,
        "mission_type": 4,
        "return_flight": returning,
        "origin_moon": True,
        "dest_moon": True,
        "origin_coords": origin,
        "dest_coords": dest,
        "arrival_time": eta,
        "fleet_id": fleet_id,
        "ships_total": ships_total,
    }
    if cargo:
        row["cargo"] = cargo
    return row


def test_fs_cargo_uses_saved_fleet_id() -> None:
    """Dwa Stacjonuj na tej samej trasie: ładunek tylko z zapisanego id FS."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        eta = now + 500
        fs_row = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta,
            fleet_id="fs-1",
            ships_total=90000,
            cargo={"Metal": 111, "Kryształ": 222, "Deuter": 333},
        )
        other = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta + 40,
            fleet_id="man-9",
            ships_total=12,
            cargo={"Metal": 9, "Kryształ": 8, "Deuter": 7},
        )
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        state["fleet_id"] = "fs-1"
        state["cargo_fleet_id"] = "fs-1"
        cont_fs._save_state(state)
        _set_fleets([other, fs_row])
        live = fs_cargo_from_eventlist([other, fs_row], store.load_account())
        assert live.get("source") == "eventlista", live
        assert str(live.get("fleet_id") or "") == "fs-1", live
        cargo = live.get("cargo") or {}
        assert int(cargo.get("metal") or 0) == 111, cargo
        refreshed = refresh_cycle_from_world()
        assert refreshed["phase"] == "flying", refreshed
        assert str(refreshed.get("fleet_id") or "") == "fs-1", refreshed
        assert int(refreshed.get("cargo_metal") or 0) == 111, refreshed
        found = find_continuous_fs_flight(
            [other, fs_row],
            MOONS,
            EXPO,
            fleet_id="fs-1",
        )
        assert found is not None
        assert str((found.get("fleet") or {}).get("fleet_id") or "") == "fs-1"
    finally:
        _restore_settings(snap)


def test_manual_stacjonuj_does_not_land_fs() -> None:
    """Ręczny Stacjonuj na księżyc huba nie uznaje lądowania FS i nie rusza stanu."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        eta = now + 400
        fs_row = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta,
            fleet_id="fs-1",
            ships_total=80000,
        )
        manual = _stacjonuj_row(
            origin="1:13:5",
            dest="1:12:4",
            eta=now + 80,
            fleet_id="man-2",
            ships_total=20,
        )
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        state["fleet_id"] = "fs-1"
        cont_fs._save_state(state)
        _set_fleets([fs_row, manual])
        flying = refresh_cycle_from_world()
        assert flying["phase"] == "flying", flying
        assert flying["dest_id"] == NEAR

        _set_fleets([manual])
        still = refresh_cycle_from_world()
        assert still["phase"] == "flying", still
        assert still["window_open"] is False
        assert dispatch_window_open() is False

        landed = blank_cycle_state()
        landed["phase"] = "landed"
        landed["standing_id"] = NEAR
        landed["partner_id"] = NEAR
        landed["dest_id"] = EXPO
        landed["sent_dest_id"] = NEAR
        landed["landed_at"] = now - 20
        landed["ships_confirmed"] = True
        landed["window_open"] = True
        cont_fs._save_state(landed)
        _set_fleets([manual])
        stayed = refresh_cycle_from_world()
        assert stayed["phase"] == "landed", stayed
        assert stayed["standing_id"] == NEAR, stayed
        assert abs(float(stayed.get("landed_at") or 0) - (now - 20)) < 0.01, stayed
    finally:
        _restore_settings(snap)


def test_fallback_picks_fs_or_warns() -> None:
    """Bez id: zapas bierze wiersz z trasą, ETA i większą flotą; remis = bez zgadywania."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        eta = now + 360
        fs_row = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta,
            fleet_id="fs-1",
            ships_total=70000,
            cargo={"Metal": 50, "Kryształ": 40, "Deuter": 30},
        )
        small = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta + 2,
            fleet_id="man-3",
            ships_total=15,
            cargo={"Metal": 1, "Kryształ": 1, "Deuter": 1},
        )
        picked = find_continuous_fs_flight(
            [small, fs_row],
            MOONS,
            EXPO,
            origin_id=EXPO,
            dest_id=NEAR,
            eta=eta,
            warn=True,
        )
        assert picked is not None
        assert str((picked.get("fleet") or {}).get("fleet_id") or "") == "fs-1"
        assert last_fs_lookup_status() == "ok"

        twin = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=eta + 1,
            fleet_id="man-4",
            ships_total=70000,
            cargo={"Metal": 2, "Kryształ": 2, "Deuter": 2},
        )
        missed = find_continuous_fs_flight(
            [fs_row, twin],
            MOONS,
            EXPO,
            origin_id=EXPO,
            dest_id=NEAR,
            eta=eta,
            warn=True,
        )
        assert missed is None
        assert last_fs_lookup_status() == "ambiguous"

        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        cont_fs._save_state(state)
        _set_fleets([fs_row, twin])
        kept = refresh_cycle_from_world()
        assert kept["phase"] == "flying", kept
        assert kept["window_open"] is False
        cargo = fs_cargo_from_eventlist([fs_row, twin], store.load_account())
        assert str(cargo.get("source") or "") == "", cargo
        assert dispatch_window_open() is False

        long_eta = now + 4 * 3600
        drifted = _stacjonuj_row(
            origin="1:10:8",
            dest="1:12:4",
            eta=long_eta + 20,
            fleet_id="fs-drift",
            ships_total=70000,
        )
        drifted["origin_moon"] = False
        drifted["dest_moon"] = False
        matched = find_continuous_fs_flight(
            [drifted],
            MOONS,
            EXPO,
            origin_id=EXPO,
            dest_id=NEAR,
            eta=long_eta,
            sent_at=now,
            warn=True,
        )
        assert matched is not None
        assert str((matched.get("fleet") or {}).get("fleet_id") or "") == "fs-drift"

        logs: list[str] = []

        def _catch(message, *args, **_kwargs):
            text = str(message) % args if args else str(message)
            logs.append(text)

        from unittest.mock import patch

        with patch("backend.bot.game.fleet.continuous_fs.logger.warning", side_effect=_catch):
            missed_diag = find_continuous_fs_flight(
                [small],
                MOONS,
                EXPO,
                origin_id=EXPO,
                dest_id=NEAR,
                eta=now + 9000,
                sent_at=now,
                warn=True,
            )
        assert missed_diag is None
        joined = " | ".join(logs)
        assert "diagnostyka dopasowania" in joined, logs
        assert "man-3" in joined, logs
        assert "1:10:8" in joined, logs
        assert "1:12:4" in joined, logs
    finally:
        _restore_settings(snap)


def test_start_from_zero_sends_first_fs() -> None:
    """Brak stanu FS i flota na księżycu ekspo: bot wysyła pierwszy FS i zapisuje fleet_id."""
    from unittest.mock import MagicMock, patch

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        settings.expedition_enabled = False
        settings.dispatch_enabled = False
        now = time.time()
        manual = [
            _stacjonuj_row(origin="1:13:5", dest="1:12:4", eta=now + 90, fleet_id="man-1", ships_total=8),
            _stacjonuj_row(origin="1:80:6", dest="1:10:8", eta=now + 120, fleet_id="man-2", ships_total=5),
        ]
        _set_fleets(manual)
        started = refresh_cycle_from_world()
        assert started["phase"] == "idle", started
        assert str(started.get("fleet_id") or "") == ""

        state = cont_fs.cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["ships_confirmed"] = True
        state["window_open"] = True
        state["dispatch_idle"] = True
        state["depart_at"] = now - 1
        cont_fs._save_state(state)

        page = MagicMock()
        page.url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame"
        scan = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [
                {"id": 202, "number": 20},
                {"id": 203, "number": 80},
                {"id": 204, "number": 10},
            ],
            "maxFleetCount": 10,
            "maxExpeditionCount": 1,
        }
        sent = {}

        def _fake_send(_page, **kwargs):
            sent.update(kwargs)
            dest = MOONS[NEAR]
            ships = {int(k): int(v) for k, v in (kwargs.get("ships") or {}).items()}
            eta = cont_fs.expected_fs_arrival(MOONS[EXPO], dest, ships, sent_at=time.time())
            _set_fleets(
                manual
                + [
                    _stacjonuj_row(
                        origin="1:10:8",
                        dest="1:12:4",
                        eta=eta,
                        fleet_id="fs-new",
                        ships_total=sum(ships.values()),
                    )
                ]
            )

        with (
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch("backend.bot.game.expeditions.ui.switch_home_planet"),
            patch("backend.bot.game.expeditions.ui.refresh_fleet_page"),
            patch("backend.bot.game.fleet.continuous_fs.scan_fleetdispatch", return_value=scan),
            patch("backend.bot.game.fleet.continuous_fs.send_fleet", side_effect=_fake_send),
            patch("backend.bot.game.fleet.continuous_fs.human_delay"),
            patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now"),
            patch("backend.bot.game.fleet.continuous_fs._objects_moons", return_value=list(MOONS.values())),
        ):
            cont_fs.tick_continuous_fs(None)
        after = cont_fs.cycle_state()
        assert sent, "FS nie wystartował"
        assert after["phase"] == "flying", after
        assert str(after.get("fleet_id") or "") == "fs-new", after
        assert after["standing_id"] == EXPO
        assert after["dest_id"] == NEAR
        assert str(after.get("origin_coords") or "") == "1:10:8", after
        assert str(after.get("dest_coords") or "") == "1:12:4", after
    finally:
        _restore_settings(snap)


def test_send_saves_fleet_id_when_row_appears_late() -> None:
    """Wiersz Stacjonuj pojawia się po kilku sekundach — bot zapisuje fleet_id."""
    from unittest.mock import MagicMock, patch

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        settings.expedition_enabled = False
        settings.dispatch_enabled = False
        now = time.time()
        _set_fleets([])
        state = cont_fs.cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["ships_confirmed"] = True
        state["window_open"] = True
        state["dispatch_idle"] = True
        state["depart_at"] = now - 1
        cont_fs._save_state(state)

        page = MagicMock()
        page.url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame"
        scan = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [
                {"id": 202, "number": 20},
                {"id": 203, "number": 80},
                {"id": 204, "number": 10},
            ],
            "maxFleetCount": 10,
            "maxExpeditionCount": 1,
        }
        polls = {"n": 0}

        def _fake_send(_page, **kwargs):
            return None

        def _refresh(_page):
            polls["n"] += 1
            if polls["n"] < 2:
                _set_fleets([])
                return
            dest = MOONS[NEAR]
            ships = {202: 20, 203: 80}
            eta = cont_fs.expected_fs_arrival(MOONS[EXPO], dest, ships, sent_at=time.time())
            _set_fleets(
                [
                    _stacjonuj_row(
                        origin="1:10:8",
                        dest="1:12:4",
                        eta=eta,
                        fleet_id="fs-late",
                        ships_total=100,
                    )
                ]
            )

        with (
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch("backend.bot.game.expeditions.ui.switch_home_planet"),
            patch("backend.bot.game.expeditions.ui.refresh_fleet_page"),
            patch("backend.bot.game.fleet.continuous_fs.scan_fleetdispatch", return_value=scan),
            patch("backend.bot.game.fleet.continuous_fs.send_fleet", side_effect=_fake_send),
            patch("backend.bot.game.fleet.continuous_fs.human_delay"),
            patch("backend.bot.game.fleet_watch.watcher.refresh_eventlist_now", side_effect=_refresh),
            patch("backend.bot.game.fleet.continuous_fs._objects_moons", return_value=list(MOONS.values())),
        ):
            cont_fs.tick_continuous_fs(None)
        after = cont_fs.cycle_state()
        assert polls["n"] >= 2, polls
        assert after["phase"] == "flying", after
        assert str(after.get("fleet_id") or "") == "fs-late", after
    finally:
        _restore_settings(snap)


def test_unidentified_before_eta_skips_moons() -> None:
    """Niezidentyfikowany lot przed ETA: stan w locie, zero wizyt na księżycach."""
    from unittest.mock import MagicMock, patch

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = now + 800
        state["fleet_id"] = ""
        state["sent_at"] = now
        cont_fs._save_state(state)
        _set_fleets([])
        page = MagicMock()
        page.url = "https://s1-pl.ogame.gameforge.com/game/index.php?page=ingame"
        visits: list[str] = []
        with (
            patch("backend.bot.game.fleet.continuous_fs.find_game_page", return_value=page),
            patch(
                "backend.bot.game.fleet.continuous_fs.confirm_standing_on_moon",
                side_effect=lambda _page, moon_id, **_kw: visits.append(str(moon_id)) or False,
            ),
        ):
            kept = refresh_cycle_from_world()
            cont_fs._check_recalled_fs(None, kept, EXPO)
        assert kept["phase"] == "flying", kept
        assert str(kept.get("fleet_id") or "") == ""
        assert last_fs_lookup_status() == "unidentified"
        assert visits == [], visits
    finally:
        _restore_settings(snap)


def test_wave_deut_uses_scan_stock_when_moon_empty() -> None:
    """Brak składu na koncie: wzór z aktualnego skanu, nie od razu 2 000 000 D."""
    from backend.bot.game.fleet.fuel_wait import reset_fuel_wait_state

    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        reset_fuel_wait_state()

        def _empty_ships(acc) -> bool:
            moon = acc.moon(EXPO)
            moon.ships = {}
            return True

        store.mutate_account(_empty_ships, save=True)
        live = store.load_account()
        wave0, src0 = estimate_wave_deut_info(live, EXPO, 4)
        assert src0 == "awaryjny", src0
        assert wave0 == 0
        wave, src, _keep = cont_fs.resolve_fs_wave_deut(
            live,
            EXPO,
            4,
            {202: 20, 203: 80, 204: 10, 214: 1},
        )
        assert wave > 0, (wave, src)
        assert src == "wzór", src
        keep = deut_keep_for_origin(EXPO, EXPO, wave_deut=wave, reason=src)
        assert keep == wave * EXPO_WAVE_KEEP
        assert keep != EXPO_MOON_DEUT_FALLBACK
    finally:
        reset_fuel_wait_state()
        _restore_settings(snap)


def test_manual_stacjonuj_ignored_on_cold_start() -> None:
    """Bez własnego cyklu refresh nie zgaduje lotu FS z eventlisty — wybór robi fs_lead."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        _set_fleets(
            [
                _stacjonuj_row(origin="1:10:8", dest="1:12:4", eta=now + 300, fleet_id="man-a", ships_total=40),
                _stacjonuj_row(origin="1:12:4", dest="1:80:6", eta=now + 200, fleet_id="man-b", ships_total=12),
            ]
        )
        refreshed = refresh_cycle_from_world()
        assert refreshed["phase"] == "idle", refreshed
        assert str(refreshed.get("fleet_id") or "") == ""
        cargo = fs_cargo_from_eventlist(account=store.load_account())
        assert str(cargo.get("source") or "") == "", cargo
    finally:
        _restore_settings(snap)


def test_empty_expo_moon_blocks_fs_start() -> None:
    """Pusty księżyc ekspo nie startuje FS ze starej ścieżki — najpierw wybór wiodącego."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()

        def _empty(account):
            moon = account.moon(EXPO)
            moon.ships = {"212": 4}
            return True

        store.mutate_account(_empty, save=True)
        store.reset_account_memory()
        from backend.bot.game.fleet.fs_lead import reset_lead_memory
        from backend.bot.game.fleet.fleet_scan import reset_fleet_scan_memory

        reset_lead_memory()
        reset_fleet_scan_memory()
        cont_fs.tick_continuous_fs(None)
        state = cont_fs.cycle_state()
        assert str(state.get("phase") or "") != "flying", state
        assert str(state.get("fleet_id") or "") == ""

        settings.continuous_fs_expo_moon_id = ""
        settings.expedition_home_planet_id = ""
        cont_fs.tick_continuous_fs(None)
        missing = fs_panel_status()
        assert missing.get("message") == FS_NO_EXPO_MOON_MSG, missing
    finally:
        _restore_settings(snap)


def _simulate_panel_restart() -> None:
    """Jak Reset / restart procesu: RAM pusta, stan tylko z account.json."""
    cont_fs._ram_state = {}
    cont_fs._need_fresh_ships = False
    store.reset_account_memory()


def test_fs_state_saved_in_account_file() -> None:
    """fleet_id, start, cel i ETA FS są w account.json."""
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp()
        _enable_continuous()
        eta = time.time() + 420
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        state["fleet_id"] = "fs-save"
        state["cargo_fleet_id"] = "fs-save"
        cont_fs._save_state(state)
        saved = json.loads(path.read_text(encoding="utf-8")).get("continuous_fs_state") or {}
        assert str(saved.get("fleet_id") or "") == "fs-save", saved
        assert str(saved.get("standing_id") or "") == EXPO, saved
        assert str(saved.get("dest_id") or "") == NEAR, saved
        assert str(saved.get("sent_dest_id") or "") == NEAR, saved
        assert abs(float(saved.get("eta") or 0) - eta) < 0.01, saved
    finally:
        _restore_settings(snap)


def test_restart_during_flight_keeps_fleet_id() -> None:
    """Po restarcie w locie bot śledzi ten sam fleet_id z eventlisty."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        now = time.time()
        eta = now + 380
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        state["fleet_id"] = "fs-fly"
        state["cargo_fleet_id"] = "fs-fly"
        cont_fs._save_state(state)
        _simulate_panel_restart()
        _set_fleets(
            [
                _stacjonuj_row(
                    origin="1:10:8",
                    dest="1:12:4",
                    eta=eta,
                    fleet_id="fs-fly",
                    ships_total=90,
                ),
                _stacjonuj_row(
                    origin="1:13:5",
                    dest="1:12:4",
                    eta=now + 50,
                    fleet_id="man-x",
                    ships_total=7,
                ),
            ]
        )
        restored = refresh_cycle_from_world()
        assert restored["phase"] == "flying", restored
        assert str(restored.get("fleet_id") or "") == "fs-fly", restored
        assert restored["standing_id"] == EXPO, restored
        assert restored["dest_id"] == NEAR, restored
        assert abs(float(restored.get("eta") or 0) - eta) < 1.0, restored
    finally:
        _restore_settings(snap)


def test_restart_after_landing_continues_from_dest_moon() -> None:
    """Po restarcie, gdy lot zniknął i ETA minęło, cykl idzie z księżyca celu."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = time.time() - 15
        state["fleet_id"] = "fs-land"
        cont_fs._save_state(state)
        _simulate_panel_restart()
        _set_fleets([])
        restored = refresh_cycle_from_world()
        assert restored["phase"] == "landed", restored
        assert restored["standing_id"] == NEAR, restored
        assert restored["standing_id"] != EXPO
        assert restored["ships_confirmed"] is False

        landed = blank_cycle_state()
        landed["phase"] = "landed"
        landed["standing_id"] = NEAR
        landed["partner_id"] = NEAR
        landed["dest_id"] = EXPO
        landed["sent_dest_id"] = NEAR
        landed["ships_confirmed"] = True
        landed["window_open"] = True
        cont_fs._save_state(landed)
        _simulate_panel_restart()
        again = refresh_cycle_from_world()
        assert again["phase"] == "landed", again
        assert again["standing_id"] == NEAR, again
        assert again["ships_confirmed"] is True, again
    finally:
        _restore_settings(snap)


def test_reset_does_not_drop_fs_flight() -> None:
    """Reset panelu nie kasuje fleet_id ani celu lotu FS."""
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp()
        _enable_continuous()
        eta = time.time() + 500
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["dest_id"] = NEAR
        state["sent_dest_id"] = NEAR
        state["eta"] = eta
        state["fleet_id"] = "fs-reset"
        cont_fs._save_state(state)

        src = Path(ROOT / "backend" / "web" / "app.py").read_text(encoding="utf-8")
        assert "reset_continuous_fs_state" not in src
        reset_src = Path(ROOT / "backend" / "web" / "restart.py").read_text(encoding="utf-8")
        assert "reset_continuous_fs_state" not in reset_src
        assert "continuous_fs_state" not in reset_src

        _simulate_panel_restart()
        loaded = cont_fs.cycle_state()
        assert str(loaded.get("fleet_id") or "") == "fs-reset", loaded
        assert str(loaded.get("dest_id") or "") == NEAR, loaded
        saved = json.loads(path.read_text(encoding="utf-8")).get("continuous_fs_state") or {}
        assert str(saved.get("fleet_id") or "") == "fs-reset", saved
        assert str(saved.get("sent_dest_id") or "") == NEAR, saved
    finally:
        _restore_settings(snap)


def test_confirm_accepts_mm_only_fleet() -> None:
    """FS z samych MM przechodzi confirm. Brak MM na księżycu — nie."""
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp()
        _enable_continuous()
        sent = {"204": 400}
        mm_scan = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 204, "number": 400}],
        }
        empty = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 212, "number": 8}],
        }
        _put_scan_on_object(mm_scan)
        assert fs_fleet_on_moon(mm_scan, EXPO, sent) is True
        _put_scan_on_object(empty)
        assert fs_fleet_on_moon(empty, EXPO, sent) is False
        mixed = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 204, "number": 400}, {"id": 203, "number": 2}],
        }
        _put_scan_on_object(mixed)
        assert fs_fleet_on_moon(mixed, EXPO, sent) is True
    finally:
        _restore_settings(snap)


def test_empty_sent_ships_need_bigger_fleet_than_partner() -> None:
    """Bez składu z odlotu resztki na 002 nie przechodzą, gdy drugi księżyc ma flotę FS."""
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp()
        _enable_continuous()
        body = json.loads(path.read_text(encoding="utf-8"))
        body["moons"][NEAR]["ships"] = {"202": 0, "203": 50000}
        path.write_text(json.dumps(body, indent=2), encoding="utf-8")
        store.reset_account_memory()
        state = blank_cycle_state()
        state["phase"] = "landed"
        state["standing_id"] = EXPO
        state["partner_id"] = NEAR
        state["sent_ships"] = {}
        cont_fs._save_state(state)
        leftover = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 202, "number": 296}, {"id": 203, "number": 2433}],
        }
        _put_scan_on_object(leftover)
        assert fs_fleet_on_moon(leftover, EXPO, {}) is False
        big = {
            "originPlanetId": EXPO,
            "shipsOnPlanet": [{"id": 202, "number": 90000}, {"id": 203, "number": 55000}],
        }
        body["moons"][NEAR]["ships"] = {"203": 4}
        path.write_text(json.dumps(body, indent=2), encoding="utf-8")
        store.reset_account_memory()
        cont_fs._save_state(state)
        _put_scan_on_object(big)
        assert fs_fleet_on_moon(big, EXPO, {}) is True
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    test_default_continuous_off()
    test_expo_independent_of_fs()
    test_dispatch_only_in_landing_window()
    test_keep_expo_ships_and_four_waves_deut()
    test_fs_takes_all_ships_when_expo_flying()
    test_expo_home_goes_before_dispatch_and_fs()
    test_failed_expo_keeps_wave_ships_and_lets_fs_go()
    test_second_moon_leaves_500k_deut()
    test_next_fs_takes_returned_transports()
    test_route_only_between_moons()
    test_hub_and_sweep_do_not_take_over()
    test_alarm_off_in_continuous_mode()
    test_restart_restores_from_fleets_and_moons()
    test_restart_empty_ram_keeps_expo_deut()
    test_quiet_window_before_landing()
    test_restart_uses_saved_dest_as_standing()
    test_failed_eventlist_is_not_landing()
    test_recalled_fs_return_flight_goes_home()
    test_fs_refreshes_fleet_before_scan()
    test_refresh_fleet_only_when_already_there()
    test_send_requires_fleet_on_standing_moon()
    test_confirm_rejects_expo_leftovers_until_fs_fleet()
    test_confirm_accepts_mm_only_fleet()
    test_expo_wait_only_when_fs_lands_on_expo_moon()
    test_old_scan_does_not_overwrite_hub_after_landing()
    test_trip_memory_keeps_fs_flying_when_eventlist_misses()
    test_landed_at_stays_while_waiting_confirm()
    test_missing_flight_scans_home_then_dest()
    test_scan_before_game_arrival_is_rejected()
    test_plan_before_confirm_is_not_used()
    test_rejected_pool_does_not_close_dispatch_window()
    test_fs_waits_for_dispatch_until_idle_or_limit()
    test_empty_sent_ships_need_bigger_fleet_than_partner()
    test_fs_cargo_uses_saved_fleet_id()
    test_manual_stacjonuj_does_not_land_fs()
    test_fallback_picks_fs_or_warns()
    test_start_from_zero_sends_first_fs()
    test_send_saves_fleet_id_when_row_appears_late()
    test_unidentified_before_eta_skips_moons()
    test_wave_deut_uses_scan_stock_when_moon_empty()
    test_manual_stacjonuj_ignored_on_cold_start()
    test_empty_expo_moon_blocks_fs_start()
    test_fs_state_saved_in_account_file()
    test_restart_during_flight_keeps_fleet_id()
    test_restart_after_landing_continues_from_dest_moon()
    test_reset_does_not_drop_fs_flight()
    print("test_continuous_fs: ok")
