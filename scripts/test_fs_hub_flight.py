"""Hub w locie FS: ładunek z eventlisty/formularza, pula, status paczki, brak wysyłki."""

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
from backend.bot.game.account.dispatch import dispatch_board, find_dispatch_origin
from backend.bot.game.account.demand import hub_snapshot, refresh_planet_demand
from backend.bot.game.account.hub_queue import hub_pool, hub_reserve, hub_stock
from backend.bot.game.account.hub_scan import save_from_bar
from backend.bot.game.fleet.continuous_fs import SECOND_MOON_DEUT
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import (
    blank_cycle_state,
    dispatch_window_open,
    reset_continuous_fs_state,
    resolve_fs_cargo,
    stamp_fs_cargo,
)
from backend.bot.game.fleet.send import last_form_cargo, read_form_cargo, remember_form_cargo
from backend.bot.game.fleet.tick import _run_dispatch
from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_html, parse_fs_delivery_cargo
from backend.bot.game.fleet_watch import store as fleet_store

MOON_005 = "33633953"
MOON_002 = "33632184"
PLANET_004 = "33622593"
PLANET_002 = "33621488"
PLANET_005 = "33626168"
PARSE_LAND_AT = 1798749315
LAND_AT = 0
CARGO_M = 1_254_293_186
CARGO_K = 781_856_383
CARGO_D = 513_295_191
DEST_M = 117_187_500
DEST_K = 15_937_500
DEST_D = 13_279_696

FS_HTML = """
<tr class="eventFleet" id="eventRow-1855580" data-mission-type="4" data-return-flight="false" data-arrival-time="1798749315">
  <td class="icon_movement">
    <span class="tooltip tooltipTop" data-tooltip-title="&lt;table&gt;&lt;tr&gt;&lt;th colspan='2'&gt;Dostawa:&lt;/th&gt;&lt;/tr&gt;&lt;tr&gt;&lt;td&gt;Metal:&lt;/td&gt;&lt;td class='value'&gt;1.254.293.186&lt;/td&gt;&lt;/tr&gt;&lt;tr&gt;&lt;td&gt;Kryształ:&lt;/td&gt;&lt;td class='value'&gt;781.856.383&lt;/td&gt;&lt;/tr&gt;&lt;tr&gt;&lt;td&gt;Deuter:&lt;/td&gt;&lt;td class='value'&gt;513.295.191&lt;/td&gt;&lt;/tr&gt;&lt;/table&gt;"></span>
  </td>
  <td class="originFleet"><figure class="planetIcon moon"></figure>005ksiezyc</td>
  <td class="coordsOrigin"><a>[3:100:10]</a></td>
  <td class="destFleet"><figure class="planetIcon moon"></figure>002ksiezyc</td>
  <td class="destCoords"><a>[3:100:8]</a></td>
  <td class="arrivalTime">21:35:15</td>
  <td class="missionFleet"><img data-tooltip-title="Własna flota | Stacjonuj"></td>
  <td><a class="recallFleet" href="#" data-fleet-id="767017">x</a></td>
</tr>
"""

_SETTING_KEYS = (
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "dispatch_enabled",
    "autobuild_enabled",
    "expedition_enabled",
)


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _planet(pid: str, name: str, g: int, s: int, p: int, *, metal: int, crystal: int, deuterium: int, goals=None) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": g,
        "system": s,
        "position": p,
        "buildings": {
            "1": 30,
            "2": 33,
            "3": 28,
            "4": 22,
            "12": 8,
            "14": 10,
            "15": 4,
            "21": 10,
            "22": 12,
            "23": 12,
            "24": 12,
        },
        "ships": {"212": 20},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": 400,
        },
        "temperature_max": 25,
        "resources_at": now,
        "bar_at": now,
        "build_goals": list(goals or []),
        "build_queue": [],
    }


def _moon(mid: str, name: str, coords: str, parent: str, *, metal: int, crystal: int, deuterium: int) -> dict:
    now = time.time()
    return {
        "id": mid,
        "planet_id": mid,
        "name": name,
        "coords": coords,
        "parent_planet_id": parent,
        "metal": metal,
        "crystal": crystal,
        "deuterium": deuterium,
        "ships": {"202": 10, "203": 10},
        "scanned_at": now,
        "at": now,
        "ships_at": now,
        "ver": 1,
    }


def _account_raw(*, cargo_source: str = "eventlista") -> dict:
    now = time.time()
    land_at = float(LAND_AT) if LAND_AT else now + 3600
    state = blank_cycle_state()
    state["phase"] = "flying"
    state["standing_id"] = MOON_005
    state["partner_id"] = MOON_005
    state["dest_id"] = MOON_002
    state["sent_dest_id"] = MOON_002
    state["eta"] = land_at
    state["sent_ships"] = {"202": 101079, "203": 96504}
    if cargo_source:
        stamp_fs_cargo(
            state,
            {"metal": CARGO_M, "crystal": CARGO_K, "deuterium": CARGO_D},
            source=cargo_source,
            fleet_id="767017",
            now=now,
        )
    return {
        "player_name": "Tester",
        "player_class": "none",
        "economy_speed": 1,
        "research_plan": [],
        "researches": {"108": 10, "113": 12, "114": 10, "115": 8, "117": 6, "118": 5},
        "planets": {
            PLANET_002: _planet(PLANET_002, "002", 3, 100, 8, metal=1_000_000, crystal=800_000, deuterium=400_000),
            PLANET_004: _planet(
                PLANET_004,
                "004",
                3,
                99,
                8,
                metal=66_000_000,
                crystal=22_000_000,
                deuterium=500_000,
                goals=[{"id": 2, "to": 34}],
            ),
            PLANET_005: _planet(PLANET_005, "005", 3, 100, 10, metal=1_000_000, crystal=800_000, deuterium=400_000),
        },
        "moons": {
            MOON_002: _moon(MOON_002, "002", "3:100:8", PLANET_002, metal=DEST_M, crystal=DEST_K, deuterium=DEST_D),
            MOON_005: _moon(MOON_005, "005", "3:100:10", PLANET_005, metal=0, crystal=0, deuterium=500_000),
        },
        "active_hub_id": MOON_002,
        "continuous_fs_state": state,
    }


def _use_temp(raw: dict) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-fs-hub-"))
    path = folder / "account.json"
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    land_at = int(((raw.get("continuous_fs_state") or {}).get("eta") or (time.time() + 3600)))
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = [
            {
                "is_own": True,
                "mission_type": 4,
                "return_flight": False,
                "origin_moon": True,
                "dest_moon": True,
                "origin_coords": "3:100:10",
                "dest_coords": "3:100:8",
                "arrival_time": land_at,
                "fleet_id": "767017",
                "cargo": {"Metal": CARGO_M, "Kryształ": CARGO_K, "Deuter": CARGO_D},
            }
        ]
        fleet_store._snapshot["updated_at"] = time.time()
        fleet_store._snapshot["source"] = "live"
    reset_continuous_fs_state()
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.reset_account_memory()
    cont_fs._ram_state = dict(raw.get("continuous_fs_state") or {})
    return path


def _enable() -> None:
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = MOON_005
    settings.dispatch_enabled = True
    settings.autobuild_enabled = True
    settings.expedition_enabled = False


def test_parse_fs_delivery_from_eventlist_html() -> None:
    tip = (
        "<table><tr><th colspan='2'>Dostawa:</th></tr>"
        "<tr><td>Metal:</td><td class='value'>1.254.293.186</td></tr>"
        "<tr><td>Kryształ:</td><td class='value'>781.856.383</td></tr>"
        "<tr><td>Deuter:</td><td class='value'>513.295.191</td></tr></table>"
    )
    cargo = parse_fs_delivery_cargo(tip)
    assert cargo["Metal"] == CARGO_M, cargo
    assert cargo["Kryształ"] == CARGO_K, cargo
    assert cargo["Deuter"] == CARGO_D, cargo

    rows = parse_event_fleets_from_html(FS_HTML)
    assert rows, rows
    row = rows[0]
    assert int(row.get("mission_type") or 0) == 4
    assert row.get("return_flight") is False
    assert int(row.get("arrival_time") or 0) == PARSE_LAND_AT
    assert str(row.get("fleet_id") or "") == "767017"
    assert row.get("origin_moon") is True
    assert row.get("dest_moon") is True
    got = row.get("cargo") or {}
    assert int(got.get("Metal") or 0) == CARGO_M, got
    assert int(got.get("Kryształ") or 0) == CARGO_K, got
    assert int(got.get("Deuter") or 0) == CARGO_D, got


def test_flying_pool_is_cargo_plus_dest_moon() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw())
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        hub = find_dispatch_origin(live)
        assert hub is not None
        assert hub.flying is True
        assert hub.id == MOON_002
        assert "hub FS na" in hub.name
        stock = hub_stock(live, hub)
        assert stock["metal"] == CARGO_M + DEST_M, stock
        assert stock["crystal"] == CARGO_K + DEST_K, stock
        assert stock["deuterium"] == CARGO_D + DEST_D, stock
        pool = hub_pool(live, hub)
        reserve = hub_reserve(hub.id, account=live)
        assert pool["metal"] == stock["metal"]
        assert int(reserve["deuterium"]) == SECOND_MOON_DEUT, reserve
        assert pool["deuterium"] == max(0, stock["deuterium"] - SECOND_MOON_DEUT), pool
        board = dispatch_board(live, trips=[], painted=plan_account(live, trips=[]))
        shown = board.get("hub") or {}
        assert shown.get("flying") is True
        assert int(shown.get("metal") or 0) == CARGO_M + DEST_M
        assert int(shown.get("pool_deuterium") or 0) == pool["deuterium"]
        assert "ładunek FS + kupka" in str(shown.get("pool_label") or "")
        assert str(shown.get("cargo_source") or "") == "eventlista"
        data = refresh_planet_demand(live, trips=[], now=time.time())
        hub_row = data.get("hub") or hub_snapshot(live)
        assert str(hub_row.get("id") or "") == MOON_002, hub_row
        assert bool(hub_row.get("flying")) is True
        assert abs(float(hub_row.get("available_at") or 0) - float(shown.get("land_at") or 0)) < 1.0
        assert "stock" not in hub_row
        assert "pool" not in hub_row
        fs_hub = ((data.get("inputs") or {}).get("fs_hub") or {})
        assert str(fs_hub.get("hub_id") or "") == MOON_002, fs_hub
    finally:
        _restore_settings(snap)


def test_004_waits_for_fs_landing() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw())
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        painted = plan_account(live, trips=[], now=time.time())
        row = dict((painted.get("dispatch") or {}).get(PLANET_004) or {})
        assert row, painted.get("dispatch")
        kind = str(row.get("pack_kind") or "")
        build = row if kind == "build" else dict(row.get("followup") or {})
        if str(build.get("pack_kind") or "") != "build":
            build = row
        assert str(build.get("skip_code") or "") == "po_ladowaniu", build
        land_at = float((live.continuous_fs_state or {}).get("eta") or 0)
        assert abs(float(build.get("send_at") or 0) - land_at) < 1.0, build
        assert build.get("can_send") is False
        assert str(build.get("skip_code") or "") != "pula"
        arrivals = painted.get("planned_arrivals") or {}
        assert PLANET_004 in arrivals, arrivals
        hub = find_dispatch_origin(live)
        assert hub is not None
        assert hub.name.startswith("hub FS na "), hub.name
        assert "(k)" in hub.name, hub.name
        from backend.bot.game.account.plan_list import attach_plan_lists

        attach_plan_lists(painted, live)
        planet = (painted.get("planets") or {}).get(PLANET_004) or {}
        rows = ((planet.get("plan_list") or {}).get("rows") or [])
        sources = [
            str((item.get("dispatch") or {}).get("from") or "")
            for item in rows
            if isinstance(item, dict) and item.get("kind") in ("dispatch", "merged")
        ]
        assert sources, rows
        assert any(text.startswith("hub FS na ") and "(k)" in text for text in sources), sources
    finally:
        _restore_settings(snap)


def test_form_cargo_saved_and_beats_eventlist() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        path = _use_temp(_account_raw(cargo_source=""))
        _enable()

        class _Loc:
            def __init__(self, value: str) -> None:
                self._value = value
                self.first = self

            def count(self) -> int:
                return 1

            def input_value(self) -> str:
                return self._value

        class _Page:
            def locator(self, sel: str):
                vals = {
                    "#metal": "1.254.293.186",
                    "#crystal": "781.856.383",
                    "#deuterium": "513.295.191",
                }
                return _Loc(vals.get(sel, "0"))

        form = read_form_cargo(_Page())
        assert form is not None
        assert form["metal"] == CARGO_M
        remember_form_cargo(form)
        saved_form = last_form_cargo()
        assert saved_form == form

        live = store.load_account()
        state = blank_cycle_state()
        state["phase"] = "flying"
        state["dest_id"] = MOON_002
        stamp_fs_cargo(state, saved_form, source="formularz", fleet_id="767017")
        cont_fs._save_state(state)
        body = json.loads(path.read_text(encoding="utf-8"))
        saved = body.get("continuous_fs_state") or {}
        assert saved.get("cargo_source") == "formularz"
        assert int(saved.get("cargo_metal") or 0) == CARGO_M
        assert int(saved.get("cargo_crystal") or 0) == CARGO_K
        assert int(saved.get("cargo_deuterium") or 0) == CARGO_D
        assert str(saved.get("cargo_fleet_id") or "") == "767017"
        assert float(saved.get("cargo_at") or 0) > 0
        assert int(saved.get("cargo_ver") or 0) >= 1

        with fleet_store._lock:
            fleet_store._snapshot["fleets"] = [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "return_flight": False,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "3:100:10",
                    "dest_coords": "3:100:8",
                    "arrival_time": int(time.time() + 3600),
                    "fleet_id": "767017",
                    "cargo": {"Metal": 1, "Kryształ": 2, "Deuter": 3},
                }
            ]
            fleet_store._snapshot["source"] = "live"
        resolved = resolve_fs_cargo(cont_fs.cycle_state(), account=store.load_account())
        assert resolved["source"] == "formularz"
        assert int(resolved["cargo"]["metal"]) == CARGO_M
    finally:
        remember_form_cargo(None)
        _restore_settings(snap)


def test_two_stacjonuj_rows_use_fs_cargo_only() -> None:
    """Dwa Stacjonuj 005→002: pula i ładunek tylko z wiersza FS."""
    begin_test_settings()
    snap = _save_settings()
    try:
        raw = _account_raw()
        raw["continuous_fs_state"]["fleet_id"] = "767017"
        _use_temp(raw)
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        land_at = float((live.continuous_fs_state or {}).get("eta") or 0)
        with fleet_store._lock:
            fleet_store._snapshot["fleets"] = [
                {
                    "is_own": True,
                    "mission_type": 4,
                    "return_flight": False,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "3:100:10",
                    "dest_coords": "3:100:8",
                    "arrival_time": int(land_at + 90),
                    "fleet_id": "111000",
                    "ships_total": 40,
                    "cargo": {"Metal": 11, "Kryształ": 22, "Deuter": 33},
                },
                {
                    "is_own": True,
                    "mission_type": 4,
                    "return_flight": False,
                    "origin_moon": True,
                    "dest_moon": True,
                    "origin_coords": "3:100:10",
                    "dest_coords": "3:100:8",
                    "arrival_time": int(land_at),
                    "fleet_id": "767017",
                    "ships_total": 197583,
                    "cargo": {"Metal": CARGO_M, "Kryształ": CARGO_K, "Deuter": CARGO_D},
                },
            ]
            fleet_store._snapshot["source"] = "live"
        resolved = resolve_fs_cargo(cont_fs.cycle_state(), account=store.load_account())
        assert str(resolved.get("fleet_id") or "") == "767017", resolved
        assert int((resolved.get("cargo") or {}).get("metal") or 0) == CARGO_M, resolved
        hub = find_dispatch_origin(store.load_account())
        stock = hub_stock(store.load_account(), hub)
        assert stock["metal"] == CARGO_M + DEST_M, stock
        flying = cont_fs.refresh_cycle_from_world()
        assert flying["phase"] == "flying", flying
        assert str(flying.get("fleet_id") or flying.get("cargo_fleet_id") or "") == "767017"
    finally:
        _restore_settings(snap)


def test_bar_of_other_moon_is_not_hub_scan() -> None:
    begin_test_settings()
    snap = _save_settings()
    logs: list[str] = []

    def _catch(message, *args, **_kwargs):
        text = str(message) % args if args else str(message)
        logs.append(text)

    try:
        _use_temp(_account_raw())
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        from unittest.mock import patch

        with patch("backend.bot.game.account.hub_scan.logger.info", side_effect=_catch), patch(
            "backend.bot.game.account.freshness.logger.info", side_effect=_catch
        ):
            assert save_from_bar(
                {"id": MOON_005, "metal": 0, "crystal": 0, "deuterium": 500_000},
                source="pasek",
            )
        assert any("pasek księżyca" in row and MOON_005 in row for row in logs), logs
        assert not any("skan huba" in row for row in logs), logs
    finally:
        _restore_settings(snap)


def test_dispatch_does_not_send_before_landing() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw())
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        assert dispatch_window_open() is False
        _run_dispatch(None)
        assert dispatch_window_open() is False
    finally:
        _restore_settings(snap)


def main() -> None:
    snap = _save_settings()
    try:
        test_parse_fs_delivery_from_eventlist_html()
        test_flying_pool_is_cargo_plus_dest_moon()
        test_bar_of_other_moon_is_not_hub_scan()
        test_004_waits_for_fs_landing()
        test_form_cargo_saved_and_beats_eventlist()
        test_dispatch_does_not_send_before_landing()
        test_two_stacjonuj_rows_use_fs_cargo_only()
        print("OK: hub FS w locie, ładunek eventlista/formularz, pula, status 004, brak wysyłki przed lądowaniem")
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    main()
