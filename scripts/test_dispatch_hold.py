"""Incoming w kupce ETA, hold paska po dolocie, blokada dużej paczki na starym skanie."""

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

begin_test_logs()

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.dispatch import (
    _local_at_eta,
    large_send_allowed,
    large_send_needs_refresh,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
COL_ID = "col-002"
_HUB_PATCH: list[tuple[object, str, object]] = []
_OLD_SETTINGS: dict[str, object] = {}


def _planet(pid: str, name: str, g: int, s: int, p: int, *, metal: int, crystal: int, deuterium: int) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {
            "1": 20,
            "2": 18,
            "3": 16,
            "4": 20,
            "12": 8,
            "14": 10,
            "15": 4,
            "21": 8,
            "22": 12,
            "23": 12,
            "24": 12,
        },
        "ships": {"203": 80, "212": 20} if pid == HUB_ID else {"212": 10},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": 200,
        },
        "temperature_max": 25,
        "resources_at": now,
        "bar_at": now,
        "build_goals": [{"id": 1, "to": 28}] if pid == COL_ID else [],
    }


def _account(
    *,
    metal: int,
    crystal: int,
    deuterium: int,
    pending: dict | None = None,
    pending_lands: list | None = None,
    bar_at: float | None = None,
) -> Account:
    now = time.time()
    body = {
        "player_name": "Tester",
        "player_class": "none",
        "research_plan": [],
        "economy_speed": 1,
        "researches": {"108": 10, "113": 10, "114": 10, "115": 8},
        "planets": {
            HUB_ID: _planet(HUB_ID, "Hub", 1, 1, 1, metal=80_000_000, crystal=80_000_000, deuterium=40_000_000),
            COL_ID: _planet(COL_ID, "002", 3, 100, 8, metal=metal, crystal=crystal, deuterium=deuterium),
        },
        "pending_transports": pending or {"transports": {}, "needs_sync": []},
    }
    if bar_at is not None:
        body["planets"][COL_ID]["bar_at"] = bar_at
        body["planets"][COL_ID]["resources_at"] = bar_at
    if pending_lands:
        body["planets"][COL_ID]["pending_lands"] = pending_lands
    body["planets"][HUB_ID]["resources_at"] = now
    body["planets"][HUB_ID]["bar_at"] = now
    return Account.from_dict(body)


def _use_temp(account: Account) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-dispatch-hold-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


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


def _patch_settings() -> None:
    _OLD_SETTINGS["autobuild_enabled"] = settings.autobuild_enabled
    _OLD_SETTINGS["dispatch_enabled"] = settings.dispatch_enabled
    settings.autobuild_enabled = True
    settings.dispatch_enabled = True


def _restore_settings() -> None:
    if "autobuild_enabled" in _OLD_SETTINGS:
        settings.autobuild_enabled = bool(_OLD_SETTINGS["autobuild_enabled"])
    if "dispatch_enabled" in _OLD_SETTINGS:
        settings.dispatch_enabled = bool(_OLD_SETTINGS["dispatch_enabled"])
    _OLD_SETTINGS.clear()


def _dispatch_row() -> dict:
    live = store.load_account()
    planned = plan_account(live, trips=[])
    row = (planned.get("dispatch") or {}).get(COL_ID) or {}
    assert row, planned.get("dispatch")
    return row


def test_local_at_eta_keeps_stock_over_cap() -> None:
    begin_test_settings()
    stock = {"metal": 163_340_000, "crystal": 81_590_000, "deuterium": 4_000_000}
    rates = {"metal": 200_000, "crystal": 160_000, "deuterium": 80_000}
    caps = {"metal": 110_925_000, "crystal": 33_005_000, "deuterium": 18_005_000}
    local = _local_at_eta(stock, rates, caps, 3600)
    # Kupka ponad magazyn zostaje; produkcja nic nie dokłada.
    assert local["metal"] == 163_340_000, local
    assert local["crystal"] == 81_590_000, local
    # Pod capem produkcja dochodzi najwyżej do magazynu.
    low = _local_at_eta(
        {"metal": 1000, "crystal": 1000, "deuterium": 1000},
        rates,
        {"metal": 1500, "crystal": 1500, "deuterium": 1500},
        3600,
    )
    assert low["metal"] == 1500, low
    assert low["crystal"] == 1500, low


def test_local_at_eta_adds_incoming() -> None:
    begin_test_settings()
    stock = {"metal": 1_000, "crystal": 200, "deuterium": 50}
    rates = {"metal": 0, "crystal": 0, "deuterium": 0}
    caps = {"metal": 10_000_000, "crystal": 10_000_000, "deuterium": 10_000_000}
    incoming = {"metal": 5_000_000, "crystal": 1_000_000, "deuterium": 0}
    local = _local_at_eta(stock, rates, caps, 0, incoming)
    assert local["metal"] == 5_001_000, local
    assert local["crystal"] == 1_000_200, local
    # Bez incoming zostaje sama kupka.
    bare = _local_at_eta(stock, rates, caps, 0)
    assert bare["metal"] == 1_000, bare


def test_dispatch_counts_pending_flight() -> None:
    """Lot w pending wchodzi do local — brak maleje, nawet bez flagi eventlisty."""
    begin_test_settings()
    eta = time.time() + 600
    pending = {
        "transports": {
            "e:fly": {
                "key": "e:fly",
                "planet_id": COL_ID,
                "coords": "3:100:8",
                "eta": eta,
                "metal": 8_000_000,
                "crystal": 2_000_000,
                "deuterium": 0,
            }
        },
        "needs_sync": [],
    }
    account = _account(metal=50_000, crystal=20_000, deuterium=10_000, pending=pending)
    _use_temp(account)
    _patch_hub()
    _patch_settings()
    try:
        row = _dispatch_row()
        # Kupka 50 tys. + lot 8 mln — kalkulator widzi ładunek w drodze.
        assert int(row.get("local_metal") or 0) >= 8_000_000, row
        send = int(row.get("metal") or 0)
        cost = int(row.get("cost_metal") or 0)
        if cost > 0:
            assert send <= max(0, cost - 8_000_000) + 50_000, row
        assert row.get("can_send") is False, row
        skip = str(row.get("skip_code") or "")
        assert skip in ("tam_w_locie", "brak_paczki"), row
    finally:
        _restore_settings()
        _restore_hub()


def test_late_bar_after_land_keeps_hold() -> None:
    """002: pasek wyższy od starej bazy, ale bez księgowania paczki — bez dopłaty."""
    begin_test_settings()
    now = time.time()
    cargo_m = 26_952_301
    cargo_k = 8_463_057
    base_m = 1_770_707
    landed_m = base_m + cargo_m
    landed_k = 1_191_224 + cargo_k
    lands = [
        {
            "key": "e:land-002",
            "at": now - 5,
            "metal": cargo_m,
            "crystal": cargo_k,
            "deuterium": 0,
            "base_metal": base_m,
            "base_crystal": 1_191_224,
            "base_deuterium": 1_242_282,
        }
    ]
    account = _account(
        metal=landed_m,
        crystal=landed_k,
        deuterium=1_242_282,
        pending_lands=lands,
    )
    _use_temp(account)
    _patch_hub()
    _patch_settings()
    try:
        store.correct_planet_stocks(COL_ID, 27_052_257, 19_834_681, 26_348_408, now=now)
        live = store.load_account()
        planet = live.planet(COL_ID)
        assert planet is not None
        assert int(planet.metal) >= landed_m - 2_000, planet.metal
        assert planet.pending_lands, planet.pending_lands
        row = _dispatch_row()
        assert str(row.get("skip_code") or "") == "dolot_hold", row
        assert row.get("can_send") is False, row
        send = int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)
        # Hold nie puszcza dopłaty 1,67 mln jak 27.12 01:01.
        assert send == 0 or row.get("can_send") is False, row
    finally:
        _restore_settings()
        _restore_hub()


def test_bar_revert_to_base_does_not_double() -> None:
    """004/005: pasek wraca do starej niskiej kupki — hold trzyma ładunek."""
    begin_test_settings()
    now = time.time()
    cargo_m = 54_606_561
    cargo_k = 24_596_866
    base_m = 327_213
    lands = [
        {
            "key": "e:land-004",
            "at": now - 4,
            "metal": cargo_m,
            "crystal": cargo_k,
            "deuterium": 0,
            "base_metal": base_m,
            "base_crystal": 251_418,
            "base_deuterium": 469_063,
        }
    ]
    account = _account(
        metal=base_m + cargo_m,
        crystal=251_418 + cargo_k,
        deuterium=469_063,
        pending_lands=lands,
    )
    _use_temp(account)
    _patch_hub()
    _patch_settings()
    try:
        store.correct_planet_stocks(COL_ID, 36_691, 63_478, 374_833, now=now)
        live = store.load_account()
        planet = live.planet(COL_ID)
        assert planet is not None
        assert int(planet.metal) >= cargo_m, planet.metal
        assert planet.pending_lands, planet.pending_lands
        row = _dispatch_row()
        assert str(row.get("skip_code") or "") == "dolot_hold", row
        assert row.get("can_send") is False, row
    finally:
        _restore_settings()
        _restore_hub()


def test_bar_jump_books_land_and_releases_hold() -> None:
    """Gdy pasek skoczy o wielkość paczki, hold schodzi."""
    begin_test_settings()
    now = time.time()
    cargo_m = 26_952_301
    cargo_k = 8_463_057
    lands = [
        {
            "key": "e:land-002b",
            "at": now - 20,
            "metal": cargo_m,
            "crystal": cargo_k,
            "deuterium": 0,
            "base_metal": 1_770_707,
            "base_crystal": 1_191_224,
            "base_deuterium": 1_242_282,
            "seen_metal": 27_052_257,
            "seen_crystal": 19_834_681,
            "seen_deuterium": 26_348_408,
        }
    ]
    account = _account(
        metal=1_770_707 + cargo_m,
        crystal=1_191_224 + cargo_k,
        deuterium=1_242_282,
        pending_lands=lands,
    )
    _use_temp(account)
    try:
        store.correct_planet_stocks(COL_ID, 54_033_324, 28_318_069, 26_357_292, now=now)
        live = store.load_account()
        planet = live.planet(COL_ID)
        assert planet is not None
        assert not planet.pending_lands, planet.pending_lands
        assert abs(int(planet.metal) - 54_033_324) < 5_000, planet.metal
    finally:
        pass


def test_land_hold_scan_once_per_hold() -> None:
    """Po 180 s jeden odczyt paska; ten sam hold nie wraca na listę w każdym ticku."""
    begin_test_settings()
    now = time.time()
    lands = [
        {
            "key": "e:hold-once",
            "at": now - 200,
            "metal": 26_952_301,
            "crystal": 8_463_057,
            "deuterium": 0,
            "base_metal": 1_770_707,
            "base_crystal": 1_191_224,
            "base_deuterium": 1_242_282,
        }
    ]
    account = _account(
        metal=1_770_707 + 26_952_301,
        crystal=1_191_224 + 8_463_057,
        deuterium=1_242_282,
        pending_lands=lands,
    )
    _use_temp(account)
    try:
        waiting = store.planets_waiting_land_scan(now=now)
        assert COL_ID in waiting, waiting
        store.mark_land_hold_scanned(COL_ID, now=now)
        waiting_again = store.planets_waiting_land_scan(now=now)
        assert COL_ID not in waiting_again, waiting_again
    finally:
        store.reset_account_memory()


def test_large_send_blocked_on_stale_scan() -> None:
    begin_test_settings()
    now = time.time()
    stale = _account(
        metal=1_770_707,
        crystal=400_000,
        deuterium=300_000,
        bar_at=now - 40 * 60,
    )
    planet = stale.planet(COL_ID)
    cargo = {"metal": 26_952_301, "crystal": 8_463_057, "deuterium": 0}
    assert large_send_needs_refresh(planet, cargo, now) is True
    assert large_send_allowed(planet, cargo, now, refreshed=False) is False
    # Mała paczka na starym pasku może iść bez wymuszonego skanu.
    small = {"metal": 1_000_000, "crystal": 0, "deuterium": 0}
    assert large_send_needs_refresh(planet, small, now) is False
    assert large_send_allowed(planet, small, now, refreshed=False) is True
    planet.bar_at = now
    assert large_send_allowed(planet, cargo, now, refreshed=True) is True


def main() -> None:
    test_local_at_eta_keeps_stock_over_cap()
    test_local_at_eta_adds_incoming()
    test_dispatch_counts_pending_flight()
    test_late_bar_after_land_keeps_hold()
    test_bar_revert_to_base_does_not_double()
    test_bar_jump_books_land_and_releases_hold()
    test_land_hold_scan_once_per_hold()
    test_large_send_blocked_on_stale_scan()
    print("OK: incoming w ETA, hold paska po dolocie, blokada dużej paczki na starym skanie")


if __name__ == "__main__":
    main()
