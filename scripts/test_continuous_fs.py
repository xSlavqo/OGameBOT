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
    fleet_stands_on_moon,
    fs_landing_quiet,
    fs_ships_to_send,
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
    "hub_mode",
    "hub_auto_sweep_enabled",
    "dispatch_enabled",
    "expedition_enabled",
    "expedition_home_planet_id",
    "dispatch_hub_id",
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
    settings.hub_mode = "auto"
    settings.hub_auto_sweep_enabled = True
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
        )
        assert flying["phase"] == "flying"
        # ekspo i tak mogą ruszyć: stan FS nie blokuje gotowości fali w domu
        assert flying["window_open"] is False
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
    """Ekspo w drodze: FS nie zostawia DT ani innych statków na księżycu."""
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
        assert keep == {}, keep
        send = fs_ships_to_send(stock, origin_id=EXPO, expo_id=EXPO, keep_ships=keep)
        assert send.get(202) == 20
        assert send.get(203) == 80
        assert send.get(204) == 10
        assert send.get(214) == 1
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
        assert hid_near == NEAR, hid_near
        home_still = get_active_expedition_home_id(live, settings)
        assert home_still == EXPO, home_still
        followed_near = reconcile_active_hub(settings)
        assert followed_near == NEAR
        live = store.load_account()
        assert str(live.active_hub_id or "") == NEAR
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
        now=now,
    )
    assert flying["phase"] == "flying"
    assert flying["partner_id"] == NEAR
    assert flying["dest_id"] == EXPO
    landed = restore_cycle(
        expo_id=EXPO,
        moons=MOONS,
        fleets=[],
        moon_ships={EXPO: {"203": 5}, NEAR: {"203": 70}},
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
        assert int((saved.get("last_expo_consumption") or {}).get(EXPO) or 0) == 28_000

        forget_expo_consumption_ram()
        store.reset_account_memory()
        assert last_expo_consumption(EXPO) == 28_000
        wave, src = estimate_wave_deut_info(store.load_account(), EXPO, 4)
        assert src == "pamięć", src
        assert wave == 28_000 * 4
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
    print("test_continuous_fs: ok")
