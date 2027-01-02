"""FS stoi na księżycu: zbiórka czeka, dosył działa, blokada 50%."""

from __future__ import annotations

import json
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

LOG_DIR = begin_test_logs()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import (
    blank_cycle_state,
    fs_hold_moon_id,
    non_fs_take_blocked,
    reset_continuous_fs_state,
)
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet import fs_gather_send as gather_send
from backend.bot.game.fleet import fs_lead as lead
from backend.bot.game.fleet import fs_registry as reg
from backend.bot.game.fleet_watch import store as fleet_store

EXPO = "moon-expo"
PARTNER = "moon-partner"
OTHER = "moon-other"
PLANET_A = "11"
PLANET_B = "22"
PLANET_C = "33"
FS_ID = "856551"


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


def _planet(pid: str, name: str, g: int, s: int, p: int, ships: dict) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {"1": 10},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 2_000_000, "energy": 50},
        "ships": ships,
        "ships_at": now,
        "temperature_max": 20,
        "resources_at": now,
        "build_goals": [],
        "deuterium": 2_000_000,
    }


def _moon(mid: str, name: str, coords: str, parent: str, ships: dict) -> dict:
    now = time.time()
    return {
        "planet_id": mid,
        "name": name,
        "coords": coords,
        "parent_planet_id": parent,
        "metal": 0,
        "crystal": 0,
        "deuterium": 1_000_000,
        "ships": ships,
        "scanned_at": now,
        "ships_at": now,
    }


def _account_raw() -> dict:
    return {
        "player_name": "Tester",
        "player_class": "discoverer",
        "research_plan": [],
        "researches": {"114": 10, "115": 12, "117": 10, "118": 8},
        "planets": {
            PLANET_A: _planet(PLANET_A, "002", 1, 10, 8, {"204": 5, "210": 200}),
            PLANET_B: _planet(PLANET_B, "005", 1, 50, 8, {"203": 8, "210": 200}),
            PLANET_C: _planet(PLANET_C, "006", 1, 30, 8, {"202": 8, "210": 200}),
        },
        "moons": {
            EXPO: _moon(EXPO, "002", "1:10:8", PLANET_A, {"203": 4, "210": 200}),
            PARTNER: _moon(PARTNER, "005", "1:50:8", PLANET_B, {"202": 8000, "203": 2000, "210": 250}),
            OTHER: _moon(OTHER, "006", "1:30:8", PLANET_C, {"203": 12, "210": 250}),
        },
        "fleet_slots": {"fleet_max": 12, "expedition_max": 4, "at": time.time(), "ver": 1},
        "continuous_fs_state": blank_cycle_state(),
        "universe": {
            "speed_economy": 10,
            "fleet_speed_holding": 3,
            "fleet_speed_peaceful": 6,
            "galaxies": 9,
            "systems": 499,
        },
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-hold-"))
    path = folder / "account.json"
    _write_json(path, _account_raw())
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
        fleet_store._snapshot["time_delta_ms"] = 0
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = EXPO
    settings.continuous_fs_speed_percent = 10
    settings.fs_gather_reserves = {PARTNER: {"210": 200}, OTHER: {"210": 200}}
    settings.fs_gather_auto = True
    settings.dispatch_enabled = True
    reg.reset_registry_memory()
    gather.reset_gather_memory()
    lead.reset_lead_memory()
    reset_continuous_fs_state()
    gather_send.reset_gather_send_memory()
    return folder


def _land_fs_on_partner() -> dict:
    now = time.time()
    state = blank_cycle_state()
    state.update(
        {
            "phase": "landed",
            "standing_id": PARTNER,
            "partner_id": PARTNER,
            "dest_id": EXPO,
            "fleet_id": FS_ID,
            "cargo_fleet_id": FS_ID,
            "landed_at": now - 30,
            "depart_at": now + 12,
            "ships_confirmed": True,
            "window_open": True,
            "dispatch_idle": True,
            "sent_ships": {"202": 8000, "203": 2000, "210": 250},
        }
    )
    cont_fs._save_state(state)
    return cont_fs.cycle_state()


def _fly_fs() -> dict:
    now = time.time()
    state = blank_cycle_state()
    state.update(
        {
            "phase": "flying",
            "standing_id": PARTNER,
            "partner_id": PARTNER,
            "dest_id": EXPO,
            "sent_dest_id": EXPO,
            "fleet_id": FS_ID,
            "cargo_fleet_id": FS_ID,
            "eta": now + 3600,
            "sent_at": now - 60,
            "origin_coords": "1:50:8",
            "dest_coords": "1:10:8",
            "sent_ships": {"202": 8000, "203": 2000, "210": 50},
        }
    )
    cont_fs._save_state(state)
    return cont_fs.cycle_state()


def _lead_from_state(acc) -> dict:
    return reg.lead_from_cycle(cont_fs.cycle_state(), acc)


def test_gather_sends_nothing_while_fs_stands() -> None:
    begin_test_settings()
    folder = _use_temp()
    state = _land_fs_on_partner()
    acc = store.load_account()
    lead_row = _lead_from_state(acc)
    plan = gather.build_gather_plan(acc, lead_row, state)
    partner = None
    for place in plan.get("places") or []:
        if str(place.get("id") or "") == PARTNER:
            partner = place
    assert partner is not None, plan.get("places")
    assert partner.get("status") == "FS", partner
    note = str(partner.get("note") or "")
    assert "pomijam" in note, note
    assert FS_ID in note, note
    assert "lądowanie" in note and "odlot" in note, note
    jobs = gather_send.choose_ready_jobs(acc, plan, lead_row, state)
    from_partner = [j for j in jobs if str(j.get("from_id") or "") == PARTNER]
    assert from_partner == [], jobs
    assert fs_hold_moon_id(state) == PARTNER
    log_text = (LOG_DIR / "bot.log").read_text(encoding="utf-8")
    assert "pomijam" in log_text and FS_ID in log_text, log_text[-800:]
    assert folder != Path("logs")


def test_dispatch_works_while_fs_stands() -> None:
    begin_test_settings()
    _use_temp()
    _land_fs_on_partner()
    # Paczka dosyłu: 1 000 DT z 10 250 statków — poniżej 50%.
    blocked, why = non_fs_take_blocked(PARTNER, {203: 1000}, fs_send=False)
    assert blocked is False, why
    blocked_fs, _why_fs = non_fs_take_blocked(PARTNER, {202: 8000, "203": 2000}, fs_send=True)
    assert blocked_fs is False


def test_lead_is_registry_fs_even_if_other_richer() -> None:
    begin_test_settings()
    _use_temp()
    state = _fly_fs()
    acc = store.load_account()

    def _richer(live) -> bool:
        moon = live.moon(OTHER)
        moon.ships = {"202": 50000, "214": 20, "210": 200}
        moon.ships_at = time.time()
        return True

    store.mutate_account(_richer, save=True)
    store.reset_account_memory()
    acc = store.load_account()
    switched = lead.maybe_switch_lead(acc, [])
    assert switched is False
    now = cont_fs.cycle_state()
    assert str(now.get("fleet_id") or "") == FS_ID, now
    lead_row = reg.lead_from_cycle(now, acc)
    assert str(lead_row.get("fleet_id") or now.get("fleet_id") or "") == FS_ID, lead_row
    assert str(state.get("fleet_id") or "") == FS_ID


def test_block_over_half_logs_error() -> None:
    begin_test_settings()
    _use_temp()
    _land_fs_on_partner()
    blocked, why = non_fs_take_blocked(PARTNER, {202: 8000, 203: 2000}, fs_send=False)
    assert blocked is True, why
    assert "50%" in why, why
    err_path = LOG_DIR / "errors.log"
    text = err_path.read_text(encoding="utf-8") if err_path.exists() else ""
    bot = (LOG_DIR / "bot.log").read_text(encoding="utf-8")
    blob = text + "\n" + bot
    assert "Blokada FS" in blob, blob[-800:]
    assert "10 250" in blob or "10250" in blob or "8 000" in blob, blob[-800:]


def test_after_fs_depart_gather_keeps_probe_reserve() -> None:
    begin_test_settings()
    _use_temp()
    state = _fly_fs()

    def _left(live) -> bool:
        moon = live.moon(PARTNER)
        moon.ships = {"210": 250, "203": 4}
        moon.ships_at = time.time()
        return True

    store.mutate_account(_left, save=True)
    store.reset_account_memory()
    acc = store.load_account()
    lead_row = _lead_from_state(acc)
    plan = gather.build_gather_plan(acc, lead_row, state)
    row = None
    for item in plan.get("rows") or []:
        if str(item.get("place_id") or "") == PARTNER:
            row = item
    fly = gather_send.ships_from_body(PARTNER)
    assert int(fly.get("210") or 0) == 50, fly
    assert int(fly.get("203") or 0) == 4, fly
    moon = store.load_account().moon(PARTNER)
    assert moon is not None
    assert int(moon.ships.get("210") or 0) == 250, moon.ships
    if row is not None:
        ships_fly = row.get("ships_fly") or {}
        assert int(ships_fly.get("210") or ships_fly.get(210) or 0) == 50, row


def test_speed_once_arm_send_then_ten() -> None:
    begin_test_settings()
    folder = _use_temp()
    settings.continuous_fs_speed_percent = 10
    _fly_fs()
    armed = cont_fs.arm_fs_speed_once()
    assert int(armed.get("recover_speed_once") or 0) == 100, armed
    assert cont_fs.fs_send_speed_attempts(armed) == [100, 10]
    # Po wysłaniu flaga znika — kolejny lot 10%.
    sent = dict(armed)
    cont_fs.clear_fs_speed_once(sent)
    cont_fs._save_state(sent)
    after = cont_fs.cycle_state()
    assert int(after.get("recover_speed_once") or 0) == 0, after
    assert cont_fs.fs_send_speed_attempts(after) == [10]
    disk = store.load_account().continuous_fs_state or {}
    assert int(disk.get("recover_speed_once") or 0) == 0, disk
    bak = Path(str(store.ACCOUNT_PATH) + ".bak")
    assert bak.exists() or Path(store.ACCOUNT_PATH).exists(), folder
    log_text = (LOG_DIR / "bot.log").read_text(encoding="utf-8")
    assert "uzbrojony" in log_text, log_text[-600:]


def test_speed_once_cancel() -> None:
    begin_test_settings()
    _use_temp()
    _fly_fs()
    cont_fs.arm_fs_speed_once()
    cancelled = cont_fs.cancel_fs_speed_once()
    assert int(cancelled.get("recover_speed_once") or 0) == 0, cancelled
    assert cont_fs.fs_send_speed_attempts(cancelled) == [10]
    log_text = (LOG_DIR / "bot.log").read_text(encoding="utf-8")
    assert "anulowano" in log_text, log_text[-600:]


def test_speed_once_error_falls_back_to_ten() -> None:
    begin_test_settings()
    _use_temp()
    settings.continuous_fs_speed_percent = 10
    state = _fly_fs()
    state["recover_speed_once"] = 100
    attempts = cont_fs.fs_send_speed_attempts(state)
    assert attempts == [100, 10], attempts
    # Błąd 100% → druga próba 10%, flota nie zostaje na miejscu.
    assert attempts[1] == 10


def main() -> None:
    test_gather_sends_nothing_while_fs_stands()
    test_dispatch_works_while_fs_stands()
    test_lead_is_registry_fs_even_if_other_richer()
    test_block_over_half_logs_error()
    test_after_fs_depart_gather_keeps_probe_reserve()
    test_speed_once_arm_send_then_ten()
    test_speed_once_cancel()
    test_speed_once_error_falls_back_to_ten()
    print("OK: postój FS, wiodący, blokada 50%, rezerwa po odlocie, 100% raz")


if __name__ == "__main__":
    main()
