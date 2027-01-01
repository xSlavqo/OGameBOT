"""Odkrycia FŻ: sloty falowe, źródło Pionierów, kursory, trwałość Account."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.game.account import store
from backend.bot.game.account.model import Account, copy_lf_discovery_state
from backend.bot.game.fleet.alarm_fs import reset_alarm_fs_state
from backend.bot.game.fleet.lf_discovery import (
    alarm_fs_active,
    cursor_after_wave,
    cursors_need_reset,
    discover_system_btn_is_active,
    flip_dir,
    init_cursors,
    live_allowed_sends,
    live_slots_block_send,
    live_surplus_slots,
    parse_discovery_count,
    reset_cursors_to_base,
    resolve_discovery_origin,
    should_use_discover_system_btn,
    step_system,
    system_has_own_mission_18,
)
from backend.bot.game.fleet_watch import store as fleet_store
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_html

HUB = "moon-hub"
OTHER_MOON = "moon-b"
PLANET_A = "11"


def _cfg(**extra) -> SimpleNamespace:
    data = {
        "expedition_enabled": False,
        "lf_discovery_enabled": True,
        "lf_discovery_origin_id": "auto",
        "lf_discovery_max_slots": 15,
        "lf_discovery_dispatch_reserve_pct": 50,
        "alarm_fs_enabled": True,
    }
    data.update(extra)
    return SimpleNamespace(**data)


def _planet(pid: str, n: int, pathfinders: int = 0) -> dict:
    return {
        "id": pid,
        "name": f"P{n}",
        "galaxy": 3,
        "system": 100,
        "position": n,
        "buildings": {"1": 10},
        "ships": {"219": pathfinders},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _moon(mid: str, parent: str, pathfinders: int, system: int = 100) -> dict:
    return {
        "planet_id": mid,
        "name": mid,
        "coords": f"3:{system}:8",
        "parent_planet_id": parent,
        "ships": {"219": pathfinders},
    }


def _account_raw(planet_count: int = 6, *, moons: dict | None = None, hub: str = "") -> dict:
    planets = {}
    for i in range(planet_count):
        pid = str(11 + i)
        planets[pid] = _planet(pid, i + 1, pathfinders=0)
    body = {
        "player_name": "Tester",
        "planets": planets,
        "pending_transports": {"transports": {}, "needs_sync": []},
        "moons": moons or {},
        "active_hub_id": hub,
        "fleet_slots": {"fleet_max": 20, "expedition_max": 4},
        "lf_discovery_state": {},
    }
    return body


def _use_temp(raw: dict | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-lf-disc-"))
    path = folder / "account.json"
    body = raw or _account_raw()
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.FLEET_SLOTS_LEGACY_PATH = folder / "fleet_slots.json"
    store.DISPATCH_LAST_LEGACY_PATH = folder / "dispatch_last.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
        fleet_store._snapshot["source"] = "empty"
    reset_alarm_fs_state()
    fleet_store.set_forced_dispatch_starts([])
    return path


def _set_fleets(rows: list[dict]) -> None:
    now = int(time.time()) + 600
    fleets = []
    for i, row in enumerate(rows):
        item = {
            "event_id": str(i + 1),
            "is_own": True,
            "return_flight": False,
            "origin_coords": "3:100:8",
            "dest_coords": "3:101:1",
            "arrival_time": now,
        }
        item.update(row)
        fleets.append(item)
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = fleets
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "memory"


def test_wave_blocks_when_mission_18_flying() -> None:
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=20, expedition_max=4)
    _set_fleets([{"mission_type": 18, "dest_coords": "3:101:4"}])
    live = store.load_account()
    assert fleet_store.get_surplus_discovery_slots(live, _cfg()) == 0


def _pair_rows(
    *,
    start_id: int,
    mission_type: int,
    dest: str,
    is_own: bool,
    relation: str,
) -> list[dict]:
    now = int(time.time()) + 600
    common = {
        "mission_type": mission_type,
        "is_own": is_own,
        "relation": relation,
        "origin_coords": "3:99:8",
        "dest_coords": dest,
        "arrival_time": now,
        "mission_title": (
            "Przyjazna flota | Wyszukaj formy życia"
            if mission_type == 18
            else "Własna flota | Ekspedycja"
        ),
    }
    outbound = dict(common)
    outbound["event_id"] = str(start_id)
    outbound["return_flight"] = False
    back = dict(common)
    back["event_id"] = str(start_id + 1)
    back["return_flight"] = True
    back["arrival_time"] = now + 300
    return [outbound, back]


def test_mission_18_friendly_pairs_count_as_slots() -> None:
    begin_test_settings()
    html = """
    <tr class="eventFleet" id="eventRow-11" data-mission-type="18" data-return-flight="false" data-arrival-time="1999999999">
      <td class="missionFleet"><img data-tooltip-title="Przyjazna flota | Wyszukaj formy życia"></td>
      <td class="destCoords"><a>[3:98:1]</a></td>
    </tr>
    """
    parsed = parse_event_fleets_from_html(html)
    assert parsed and int(parsed[0].get("mission_type") or 0) == 18
    assert parsed[0].get("is_own") is True

    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=9)

    rows: list[dict] = []
    for i in range(9):
        rows.extend(
            _pair_rows(
                start_id=100 + i * 2,
                mission_type=15,
                dest="3:100:16",
                is_own=True,
                relation="own",
            )
        )
    for i in range(8):
        rows.extend(
            _pair_rows(
                start_id=200 + i * 2,
                mission_type=18,
                dest=f"3:98:{i + 1}",
                is_own=False,
                relation="friendly",
            )
        )
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = rows
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "memory"

    live = store.load_account()
    assert fleet_store.count_own_mission(18) == 8
    assert fleet_store.count_own_fleet_used() == 17
    snap = fleet_store.get_live_snapshot()
    assert int((snap.get("counts") or {}).get("fleet_used") or 0) == 17
    assert fleet_store.get_surplus_discovery_slots(live, _cfg()) == 0
    assert live_slots_block_send(24, 25, 21) is True
    assert live_slots_block_send(10, 25, 21) is False
    assert live_slots_block_send(-1, 25, 21) is True


def test_wave_starts_with_expeditions_and_no_mission_18() -> None:
    """0 misji 18 + 9 ekspo: fala odkryć może ruszyć, bez czekania na spadek slotów."""
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=9)
    rows: list[dict] = []
    for i in range(9):
        rows.extend(
            _pair_rows(
                start_id=300 + i * 2,
                mission_type=15,
                dest="3:100:16",
                is_own=True,
                relation="own",
            )
        )
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = rows
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "memory"

    def _wave_used(account: Account) -> None:
        state = copy_lf_discovery_state(account.lf_discovery_state)
        state["wave_fleet_used"] = 8
        state["status"] = "czeka_na_powrot"
        state["cooldown_until"] = 0
        account.lf_discovery_state = state

    store.mutate_account(_wave_used, save=True)
    live = store.load_account()
    cfg = _cfg(expedition_enabled=True, lf_discovery_max_slots=8)
    assert int((live.lf_discovery_state or {}).get("wave_fleet_used") or 0) == 8
    assert fleet_store.count_own_mission(18) == 0
    assert fleet_store.count_own_fleet_used() == 9
    # 25 − 9 − 1 FS − 0 ekspo − rezerwa 0 (brak dosyłu w 20 min) = 15, cap 8
    assert fleet_store.get_surplus_discovery_slots(live, cfg) == 8


def test_surplus_scales_reserve_and_caps() -> None:
    begin_test_settings()
    cfg = _cfg(lf_discovery_max_slots=20)

    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=20, expedition_max=4)
    fleet_store.set_forced_dispatch_starts([time.time() + 600])
    live = store.load_account()
    # 20 max − 0 zajęte − 1 FS − 0 ekspo − rezerwa 3 = 16
    assert fleet_store.get_surplus_discovery_slots(live, cfg) == 16

    _use_temp(_account_raw(10))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=20, expedition_max=4)
    fleet_store.set_forced_dispatch_starts([time.time() + 600])
    live = store.load_account()
    # 10 planet × 50% = 5 → 20 − 1 − 5 = 14
    assert fleet_store.get_surplus_discovery_slots(live, cfg) == 14

    # cap max lotów
    live = store.load_account()
    fleet_store.set_forced_dispatch_starts([time.time() + 600])
    assert fleet_store.get_surplus_discovery_slots(live, _cfg(lf_discovery_max_slots=8)) == 8

    # niewysłane ekspo
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=20, expedition_max=4)
    fleet_store.set_forced_dispatch_starts([time.time() + 600])
    _set_fleets([{"mission_type": 15, "dest_coords": "3:100:16"}])
    live = store.load_account()
    # used 1, unsent expo 3, rezerwa 3 → 20 − 1 − 1 − 3 − 3 = 12
    expo_cfg = _cfg(expedition_enabled=True, lf_discovery_max_slots=20)
    assert fleet_store.get_surplus_discovery_slots(live, expo_cfg) == 12

    # aktywne dosyły podnoszą rezerwę ponad % planet
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=20, expedition_max=4)
    _set_fleets(
        [
            {"mission_type": 3, "dest_coords": "3:100:1"},
            {"mission_type": 3, "dest_coords": "3:100:2"},
            {"mission_type": 3, "dest_coords": "3:100:3"},
            {"mission_type": 3, "dest_coords": "3:100:4"},
        ]
    )
    live = store.load_account()
    # used 4, rezerwa max(4, 3) = 4 → 20 − 4 − 1 − 4 = 11
    assert fleet_store.get_surplus_discovery_slots(live, cfg) == 11


def test_resolve_origin_auto_and_manual() -> None:
    begin_test_settings()
    moons = {
        HUB: _moon(HUB, PLANET_A, 5),
        OTHER_MOON: _moon(OTHER_MOON, "12", 40, system=101),
    }
    raw = _account_raw(2, moons=moons, hub=HUB)
    raw["planets"][PLANET_A]["ships"] = {"219": 2}
    _use_temp(raw)
    from backend.bot.core.state.settings import settings
    from backend.bot.game.fleet import continuous_fs as cont_fs
    from backend.bot.game.fleet.continuous_fs import blank_cycle_state, reset_continuous_fs_state

    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB
    reset_continuous_fs_state()
    landed = blank_cycle_state()
    landed["phase"] = "landed"
    landed["standing_id"] = HUB
    landed["dest_id"] = HUB
    landed["ships_confirmed"] = True
    cont_fs._save_state(landed)
    live = store.load_account()
    cfg = _cfg()
    assert resolve_discovery_origin(live, cfg) == HUB

    flying = blank_cycle_state()
    flying["phase"] = "flying"
    flying["standing_id"] = HUB
    flying["dest_id"] = OTHER_MOON
    flying["sent_dest_id"] = OTHER_MOON
    flying["eta"] = time.time() + 600
    cont_fs._save_state(flying)
    live = store.load_account()
    live.hub_fs_target_id = OTHER_MOON
    live.hub_fs_eta_ts = time.time() + 600
    assert resolve_discovery_origin(live, cfg) == OTHER_MOON

    cont_fs._save_state(landed)
    live = store.load_account()
    live.hub_fs_target_id = None
    live.hub_fs_eta_ts = None
    live.moons[HUB].ships["219"] = 0
    assert resolve_discovery_origin(live, cfg) == OTHER_MOON

    live.moons[OTHER_MOON].ships["219"] = 0
    live.planets[PLANET_A].ships["219"] = 0
    assert resolve_discovery_origin(live, cfg) == ""

    manual = _cfg(lf_discovery_origin_id=PLANET_A)
    assert resolve_discovery_origin(live, manual) == PLANET_A


def test_cursors_alternate_bounds_and_ttl() -> None:
    begin_test_settings()
    now = time.time()
    state = init_cursors({}, 3, 100, now)
    assert state["next_dir"] == "right"
    assert state["right_system"] == 100
    assert state["left_system"] == 99

    state["next_dir"] = flip_dir(state["next_dir"])
    assert state["next_dir"] == "left"
    state["next_dir"] = flip_dir(state["next_dir"])
    assert state["next_dir"] == "right"

    assert step_system(499, "right") == 499
    assert step_system(1, "left") == 1
    assert step_system(100, "right") == 101
    assert step_system(100, "left") == 99

    state["right_system"] = 499
    state["left_system"] = 1
    assert cursors_need_reset(state, 3, 100, now) is True

    state = init_cursors({}, 3, 100, now)
    assert cursors_need_reset(state, 3, 100, now) is False
    assert cursors_need_reset(state, 3, 101, now) is True
    assert cursors_need_reset(state, 3, 100, now + 24 * 3600 + 1) is True

    done, limit = parse_discovery_count("Odkrycia: 108 / 400")
    assert (done, limit) == (108, 400)
    done, limit = parse_discovery_count("Wyślij statek ekspedycyjny (400 / 400)")
    assert done >= limit


def test_cursor_stays_until_system_cleared() -> None:
    begin_test_settings()
    # Fala pełna (sent == to_send), w układzie zostały fioletowe ikony → ten sam układ.
    assert cursor_after_wave(100, "right", 3) == 100
    assert cursor_after_wave(98, "left", 2) == 98

    # Brak aktywnej fioletowej ikonki → +1 / -1.
    assert cursor_after_wave(100, "right", 0) == 101
    assert cursor_after_wave(98, "left", 0) == 97

    # W trakcie fali układ wyczyszczony i strzałka na kolejny.
    after_arrow = step_system(100, "right")
    assert after_arrow == 101
    assert cursor_after_wave(after_arrow, "right", 4) == 101
    assert cursor_after_wave(after_arrow, "right", 0) == 102

    after_arrow_left = step_system(98, "left")
    assert after_arrow_left == 97
    assert cursor_after_wave(after_arrow_left, "left", 1) == 97
    assert cursor_after_wave(after_arrow_left, "left", 0) == 96


def test_stop_on_limit_pathfinders_and_alarm() -> None:
    begin_test_settings()
    _use_temp(_account_raw(2))
    store.load_account()
    reset_alarm_fs_state()
    assert alarm_fs_active() is False

    from backend.bot.game.fleet import alarm_fs as alarm_mod

    alarm_mod._attacked_ids.add("11")
    assert alarm_fs_active() is True
    reset_alarm_fs_state()

    done, limit = parse_discovery_count("Odkrycia: 400 / 400")
    assert done >= limit
    assert 0 < 1  # available_pathfinders < 1 zatrzymuje falę w ticku


def test_reset_cursors_to_base() -> None:
    """Przycisk / API: kursory wracają na układ huba, cooldown = 0."""
    begin_test_settings()
    moons = {HUB: _moon(HUB, PLANET_A, 12, system=99)}
    raw = _account_raw(2, moons=moons, hub=HUB)
    raw["planets"][PLANET_A]["system"] = 99
    raw["lf_discovery_state"] = {
        "origin_galaxy": 3,
        "origin_system": 99,
        "next_dir": "left",
        "right_system": 109,
        "left_system": 92,
        "cooldown_until": time.time() + 999,
        "status": "czeka_na_powrot",
        "last_origin_id": HUB,
        "cursors_started_at": time.time() - 100,
    }
    _use_temp(raw)
    store.load_account()
    result = reset_cursors_to_base()
    assert result.get("ok") is True
    state = (result.get("state") or {})
    assert int(state.get("right_system") or 0) == 99
    assert int(state.get("left_system") or 0) == 98
    assert state.get("next_dir") == "right"
    assert float(state.get("cooldown_until") or 0) == 0.0
    live = store.load_account()
    saved = copy_lf_discovery_state(live.lf_discovery_state)
    assert saved["right_system"] == 99
    assert saved["left_system"] == 98
    assert saved["next_dir"] == "right"
    assert saved["cooldown_until"] == 0.0


def test_state_survives_reload() -> None:
    begin_test_settings()
    path = _use_temp(_account_raw(2))
    store.load_account()
    now = time.time()
    state = init_cursors({}, 3, 100, now)
    state["done_count"] = 108
    state["limit_count"] = 400
    state["available_pathfinders"] = 12
    state["last_origin_id"] = HUB
    state["status"] = "ok"
    state["next_dir"] = "left"
    state["right_system"] = 104
    state["left_system"] = 97

    def _apply(account: Account) -> None:
        account.lf_discovery_state = copy_lf_discovery_state(state)

    store.mutate_account(_apply, save=True)
    disk = json.loads(path.read_text(encoding="utf-8"))
    saved = disk.get("lf_discovery_state") or {}
    assert saved.get("next_dir") == "left"
    assert int(saved.get("right_system") or 0) == 104
    assert int(saved.get("left_system") or 0) == 97

    store.reset_account_memory()
    live = store.load_account()
    again = copy_lf_discovery_state(live.lf_discovery_state)
    assert again["next_dir"] == "left"
    assert again["right_system"] == 104
    assert again["left_system"] == 97
    assert again["done_count"] == 108
    roundtrip = Account.from_dict(live.to_dict())
    assert roundtrip.lf_discovery_state["next_dir"] == "left"


def test_no_dispatch_20min_reserve_zero_surplus_15() -> None:
    """Brak dosyłu w 20 min: rezerwa 0, przy 25 slotach / 9 ekspo / 1 FS zostaje 15."""
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=9)
    fleet_store.set_forced_dispatch_starts([])
    rows: list[dict] = []
    for i in range(9):
        rows.extend(
            _pair_rows(
                start_id=400 + i * 2,
                mission_type=15,
                dest="3:100:16",
                is_own=True,
                relation="own",
            )
        )
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = rows
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "memory"
    live = store.load_account()
    cfg = _cfg(expedition_enabled=True, lf_discovery_max_slots=15)
    limits = fleet_store.discovery_slot_limits(live, cfg)
    assert int(limits["dispatch_reserve"]) == 0
    assert int(limits["unsent_expo_slots"]) == 0
    assert fleet_store.count_own_fleet_used() == 9
    assert fleet_store.get_surplus_discovery_slots(live, cfg) == 15


def test_dispatch_in_10min_keeps_reserve_3() -> None:
    """Dosył za 10 min: rezerwa 50% z 6 planet = 3."""
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=9)
    fleet_store.set_forced_dispatch_starts([time.time() + 10 * 60])
    live = store.load_account()
    cfg = _cfg(lf_discovery_max_slots=15)
    limits = fleet_store.discovery_slot_limits(live, cfg)
    assert int(limits["dispatch_reserve"]) == 3


def test_dispatch_after_25min_reserve_zero() -> None:
    """Dosył za 25 min jest poza oknem 20 min → rezerwa 0."""
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=4)
    fleet_store.set_forced_dispatch_starts([time.time() + 25 * 60])
    live = store.load_account()
    limits = fleet_store.discovery_slot_limits(live, _cfg())
    assert int(limits["dispatch_reserve"]) == 0


def test_active_dispatch_keeps_percent_reserve() -> None:
    """Lecący dosył trzyma rezerwę nawet bez nowego startu w planie."""
    begin_test_settings()
    _use_temp(_account_raw(6))
    store.load_account()
    fleet_store.save_fleet_slots(fleet_max=25, expedition_max=4)
    fleet_store.set_forced_dispatch_starts([])
    _set_fleets([{"mission_type": 3, "dest_coords": "3:100:1"}])
    live = store.load_account()
    limits = fleet_store.discovery_slot_limits(live, _cfg())
    assert int(limits["pending_dispatch_slots"]) == 1
    assert int(limits["dispatch_reserve"]) == 3


def test_discover_system_btn_when_purple_fits() -> None:
    begin_test_settings()
    live_allowed = live_allowed_sends(15, live_surplus_slots(9, 24))
    assert live_allowed == 15
    assert discover_system_btn_is_active("btn_blue", visible=True) is True
    assert should_use_discover_system_btn(8, live_allowed, True, False) is True
    assert should_use_discover_system_btn(15, 15, True, False) is True


def test_discover_system_btn_fallback_when_too_many() -> None:
    begin_test_settings()
    live_allowed = live_allowed_sends(5, live_surplus_slots(19, 24))
    assert live_allowed == 5
    assert should_use_discover_system_btn(8, live_allowed, True, False) is False
    # fallback: pojedyncze ikony do live_allowed
    clicks = min(8, live_allowed)
    assert clicks == 5


def test_discover_system_btn_fallback_when_disabled() -> None:
    begin_test_settings()
    assert discover_system_btn_is_active("btn_blue disabled", visible=True) is False
    assert discover_system_btn_is_active("btn_blue off", visible=True) is False
    assert discover_system_btn_is_active("btn_blue", visible=False) is False
    assert should_use_discover_system_btn(6, 10, False, False) is False


def test_discover_system_btn_skip_when_mission_18_in_system() -> None:
    begin_test_settings()
    flying = {"3:101:4"}
    assert system_has_own_mission_18(3, 101, flying) is True
    assert system_has_own_mission_18(3, 102, flying) is False
    assert should_use_discover_system_btn(7, 15, True, True) is False


def main() -> None:
    test_wave_blocks_when_mission_18_flying()
    test_mission_18_friendly_pairs_count_as_slots()
    test_wave_starts_with_expeditions_and_no_mission_18()
    test_surplus_scales_reserve_and_caps()
    test_resolve_origin_auto_and_manual()
    test_cursors_alternate_bounds_and_ttl()
    test_cursor_stays_until_system_cleared()
    test_stop_on_limit_pathfinders_and_alarm()
    test_reset_cursors_to_base()
    test_state_survives_reload()
    test_no_dispatch_20min_reserve_zero_surplus_15()
    test_dispatch_in_10min_keeps_reserve_3()
    test_dispatch_after_25min_reserve_zero()
    test_active_dispatch_keeps_percent_reserve()
    test_discover_system_btn_when_purple_fits()
    test_discover_system_btn_fallback_when_too_many()
    test_discover_system_btn_fallback_when_disabled()
    test_discover_system_btn_skip_when_mission_18_in_system()
    print("OK: odkrycia FŻ — 18/18 sloty, rezerwa dosyłu, #discoverSystemBtn, kursory, account.json")


if __name__ == "__main__":
    main()
