"""Niezależne źródła dosyłu: Budowa / FŻ / Badania."""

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
from backend.bot.game.account.hub_queue import planned_arrivals
from backend.bot.game.account.locks import research_blocked_until
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.fleet_watch import store as fleet_store
from backend.bot.game.lifeforms.click import _pick_planet, clear_lf_backoff
from backend.bot.game.lifeforms.dispatch import lf_energia_fz_qty

HUB_ID = "hub-1"
COL_ID = "col-2"
LAB_PID = "lab-1"
LAB = 31

_SETTING_KEYS = (
    "autobuild_enabled",
    "autobuild_paused_planets",
    "lf_build_enabled",
    "lf_budget_pct",
    "dispatch_enabled",
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "dispatch_paused_planets",
    "dispatch_reserve_metal",
    "dispatch_reserve_crystal",
    "dispatch_reserve_deuterium",
    "autoresearch_enabled",
    "auto_research_enabled",
    "research_hub_enabled",
    "research_lab_planet_id",
    "expedition_enabled",
)


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _planet(
    pid: str,
    *,
    name: str,
    position: int,
    metal: int = 0,
    crystal: int = 0,
    deuterium: int = 0,
    energy: int = 400,
    lab: int = 8,
    yard: int = 6,
    goals: list | None = None,
    lf: bool = False,
    ships: dict | None = None,
) -> dict:
    now = time.time()
    body = {
        "id": pid,
        "name": name,
        "galaxy": 1,
        "system": 20,
        "position": position,
        "buildings": {
            "1": 12,
            "2": 10,
            "3": 8,
            "4": 12,
            "12": 4,
            "14": 8,
            "15": 2,
            "21": yard,
            "22": 12,
            "23": 12,
            "24": 10,
            "31": lab,
        },
        "ships": ships or {"203": 40, "212": 8},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": energy,
        },
        "temperature_max": 30,
        "resources_at": now,
        "bar_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals or [{"id": 1, "to": 16}],
        "build_queue": [],
        "ship_queue": [],
    }
    if lf:
        body.update(
            {
                "lf_race": "humans",
                "lf_autobuild": True,
                "lf_target_tier": "start",
                "lf_buildings": {"11101": 0, "11102": 0, "11103": 0},
                "lf_population": 0,
            }
        )
    return body


def _account(planets: dict, *, research_plan: list | None = None) -> Account:
    return Account.from_dict(
        {
            "player_name": "Sources",
            "player_class": "none",
            "economy_speed": 1,
            "universe": {"research_speed": 1},
            "researches": {"111": 0, "113": 4, "114": 8},
            "research_plan": research_plan or [],
            "research_queue": [],
            "planets": planets,
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _use_temp(account: Account) -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-dispatch-sources-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0


def _base_settings() -> None:
    settings.dispatch_enabled = True
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB_ID
    settings.dispatch_paused_planets = []
    settings.dispatch_reserve_metal = 0
    settings.dispatch_reserve_crystal = 0
    settings.dispatch_reserve_deuterium = 0
    settings.autobuild_paused_planets = []
    settings.expedition_enabled = False
    settings.lf_budget_pct = 50
    settings.research_lab_planet_id = LAB_PID
    settings.autoresearch_enabled = False
    settings.auto_research_enabled = False
    settings.research_hub_enabled = False
    settings.lf_build_enabled = False
    settings.autobuild_enabled = False


def _row(account: Account, pid: str) -> dict:
    painted = plan_account(account, trips=[])
    return dict((painted.get("dispatch") or {}).get(pid) or {})


def _send_n(row: dict) -> int:
    follow = row.get("followup") if isinstance(row.get("followup"), dict) else {}
    total = int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)
    total += int(follow.get("metal") or 0) + int(follow.get("crystal") or 0) + int(follow.get("deuterium") or 0)
    return total


def _hub_planets(*, col_lf: bool = False, col_energy: int = 400, lab_stock: int = 0) -> dict:
    return {
        HUB_ID: _planet(
            HUB_ID,
            name="Hub",
            position=7,
            metal=80_000_000,
            crystal=80_000_000,
            deuterium=40_000_000,
            ships={"202": 20, "203": 80, "212": 10},
        ),
        COL_ID: _planet(
            COL_ID,
            name="Kol",
            position=8,
            energy=col_energy,
            lf=col_lf,
        ),
        LAB_PID: _planet(
            LAB_PID,
            name="Lab",
            position=9,
            lab=10,
            metal=lab_stock,
            crystal=lab_stock,
            deuterium=lab_stock,
        ),
    }


def test_build_off_lf_on_without_energy_hole() -> None:
    """(a) Budowa OFF + FŻ ON, energia starcza: leci koszt FŻ, bez paczki eko."""
    begin_test_settings()
    _base_settings()
    settings.lf_build_enabled = True
    acc = _account(_hub_planets(col_lf=True, col_energy=50_000))
    _use_temp(acc)
    live = store.load_account()
    row = _row(live, COL_ID)
    assert str(row.get("skip_code") or "") != "autobudowa", row
    assert str(row.get("skip_code") or "") != "brak_zadan", row
    assert row.get("build_on") is False, row
    assert row.get("lf_on") is True, row
    orders = row.get("orders") or []
    assert all(str(step.get("queue") or "") != "buildings" for step in orders), row
    kind = str(row.get("pack_kind") or "")
    follow = row.get("followup") if isinstance(row.get("followup"), dict) else {}
    lf_row = row if kind == "lf" else follow
    assert str(lf_row.get("pack_kind") or "") == "lf" or str(row.get("lf_label") or ""), row
    assert int(row.get("lf_sat_qty") or lf_row.get("lf_sat_qty") or 0) == 0, row
    assert _send_n(row) > 0 or str(row.get("skip_code") or "") in ("pula", "za_wczesnie", "brak_paczki"), row
    if _send_n(row) > 0:
        planned = plan_account(live, trips=[])
        arrivals = planned_arrivals(planned.get("dispatch") or {}, account=live)
        assert COL_ID in arrivals or str(row.get("skip_code") or "") == "pula", arrivals


def test_build_off_lf_on_with_energy_hole() -> None:
    """(a) Budowa OFF + FŻ ON + brak energii: dosył dolicza saty energia_fz."""
    begin_test_settings()
    _base_settings()
    settings.lf_build_enabled = True
    acc = _account(_hub_planets(col_lf=True, col_energy=0))
    _use_temp(acc)
    live = store.load_account()
    planet = live.planet(COL_ID)
    qty = lf_energia_fz_qty(planet)
    assert qty >= 1, qty
    row = _row(live, COL_ID)
    follow = row.get("followup") if isinstance(row.get("followup"), dict) else {}
    sat_qty = int(row.get("lf_sat_qty") or follow.get("lf_sat_qty") or 0)
    assert sat_qty >= 1, row
    assert "sat." in str(row.get("lf_label") or follow.get("lf_label") or ""), row
    orders = row.get("orders") or []
    assert all(str(step.get("queue") or "") != "buildings" for step in orders), row
    clear_lf_backoff()
    settings.lf_build_enabled = True
    picked = _pick_planet(live)
    # Starcza na saty z huba jeszcze nie — planeta ma 0. Pick satów wymaga kupki planety.
    planet.metal = 5_000_000
    planet.crystal = 5_000_000
    planet.deuterium = 5_000_000
    picked = _pick_planet(live)
    assert picked is not None and str(picked.id) == COL_ID, picked


def test_research_dispatch_gated_by_hub_flag() -> None:
    """(b) Budowa OFF + FŻ OFF + Badania: dosył tylko przy research_hub_enabled."""
    begin_test_settings()
    _base_settings()
    settings.auto_research_enabled = True
    settings.research_hub_enabled = True
    acc = _account(
        _hub_planets(lab_stock=0),
        research_plan=[],
    )
    _use_temp(acc)
    live = store.load_account()
    row_on = _row(live, LAB_PID)
    follow = row_on.get("followup") if isinstance(row_on.get("followup"), dict) else {}
    research_row = row_on if str(row_on.get("pack_kind") or "") in ("research", "both") else follow
    assert str(row_on.get("research_label") or research_row.get("research_label") or ""), row_on
    send_on = _send_n(row_on)
    lack = (
        int(row_on.get("research_metal") or 0) > int(row_on.get("local_metal") or 0)
        or int(row_on.get("research_crystal") or 0) > int(row_on.get("local_crystal") or 0)
        or int(row_on.get("research_deuterium") or 0) > int(row_on.get("local_deuterium") or 0)
    )
    if lack:
        assert send_on > 0, row_on
        assert str(research_row.get("purpose") or row_on.get("purpose") or "") == "research", row_on
    col = _row(live, COL_ID)
    assert str(col.get("skip_code") or "") == "brak_zadan", col
    assert _send_n(col) == 0, col

    settings.research_hub_enabled = False
    live = store.load_account()
    row_off = _row(live, LAB_PID)
    assert not str(row_off.get("research_label") or ""), row_off
    follow_off = row_off.get("followup") if isinstance(row_off.get("followup"), dict) else {}
    assert str(follow_off.get("pack_kind") or "") != "research", row_off
    assert str(row_off.get("skip_code") or "") == "brak_zadan", row_off
    assert _send_n(row_off) == 0, row_off


def test_lab_goal_does_not_hold_when_build_off() -> None:
    """(c) Budowa OFF + cel Lab 31 + Badania ON: badania nie czekają na lab."""
    begin_test_settings()
    _base_settings()
    settings.auto_research_enabled = True
    settings.research_hub_enabled = True
    planets = _hub_planets(lab_stock=0)
    planets[COL_ID]["build_goals"] = [{"id": LAB, "to": 8}]
    planets[COL_ID]["buildings"]["31"] = 4
    acc = _account(planets)
    _use_temp(acc)
    live = store.load_account()
    until, why = research_blocked_until(live, time.time())
    assert why != "laby_w_planie", (until, why)
    row = _row(live, LAB_PID)
    assert str(row.get("skip_code") or "") != "autobudowa", row
    if (
        int(row.get("research_metal") or 0)
        or int(row.get("research_crystal") or 0)
        or int(row.get("research_deuterium") or 0)
    ):
        lack = (
            int(row.get("research_metal") or 0) > int(row.get("local_metal") or 0)
            or int(row.get("research_crystal") or 0) > int(row.get("local_crystal") or 0)
            or int(row.get("research_deuterium") or 0) > int(row.get("local_deuterium") or 0)
        )
        if lack:
            assert _send_n(row) > 0, row


def test_all_sources_off_dispatch_on() -> None:
    """(d) Wszystkie 3 źródła OFF + Dosył ON → Brak aktywnych zadań, kwota 0."""
    begin_test_settings()
    _base_settings()
    acc = _account(_hub_planets())
    _use_temp(acc)
    live = store.load_account()
    painted = plan_account(live, trips=[])
    dispatch = painted.get("dispatch") or {}
    for pid in (COL_ID, LAB_PID):
        row = dict(dispatch.get(pid) or {})
        assert str(row.get("skip_code") or "") == "brak_zadan", row
        assert _send_n(row) == 0, row
        assert row.get("can_send") is False, row
        assert not (row.get("orders") or []), row
    arrivals = planned_arrivals(dispatch, account=live)
    assert COL_ID not in arrivals, arrivals
    assert LAB_PID not in arrivals, arrivals


def main() -> None:
    snap = _save_settings()
    try:
        test_build_off_lf_on_without_energy_hole()
        test_build_off_lf_on_with_energy_hole()
        test_research_dispatch_gated_by_hub_flag()
        test_lab_goal_does_not_hold_when_build_off()
        test_all_sources_off_dispatch_on()
        print("OK: niezależne źródła dosyłu Budowa / FŻ / Badania")
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    main()
