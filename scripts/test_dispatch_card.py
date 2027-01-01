"""Karta Dosył: sekcje, paczka bez późnego badania, nagłówek FS, nazwa 212."""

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
from backend.bot.game.account.dispatch import _item_name, _order_label, dispatch_board
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.calc.data import UNITS
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import blank_cycle_state, reset_continuous_fs_state, stamp_fs_cargo
from backend.bot.game.fleet_watch import store as fleet_store

MOON_HUB = "moon-hub"
MOON_FROM = "moon-from"
PLANET_HUB = "p-hub"
PLANET_LAB = "p-lab"
PLANET_FREE = "p-free"
PLANET_BUSY = "p-busy"

_SETTING_KEYS = (
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "dispatch_enabled",
    "autobuild_enabled",
    "expedition_enabled",
    "research_lab_planet_id",
    "research_hub_enabled",
    "autoresearch_enabled",
    "auto_research_enabled",
)


def _save_settings() -> dict:
    return {key: getattr(settings, key) for key in _SETTING_KEYS}


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _planet(pid: str, name: str, g: int, s: int, p: int, *, metal: int, crystal: int, deuterium: int, lab: int = 1, goals=None, queue=None) -> dict:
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
            "12": 6,
            "14": 10,
            "15": 2,
            "21": 8,
            "22": 10,
            "23": 10,
            "24": 10,
            "31": lab,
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
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": list(goals or []),
        "build_queue": list(queue or []),
        "ship_queue": [],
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
        "ships": {"202": 4000, "203": 4000},
        "scanned_at": now,
        "at": now,
        "ships_at": now,
        "ver": 1,
    }


def _account_raw(*, flying: bool = True) -> dict:
    now = time.time()
    land_at = now + 2400
    state = blank_cycle_state()
    if flying:
        state["phase"] = "flying"
        state["standing_id"] = MOON_FROM
        state["partner_id"] = MOON_FROM
        state["dest_id"] = MOON_HUB
        state["sent_dest_id"] = MOON_HUB
        state["eta"] = land_at
        stamp_fs_cargo(
            state,
            {"metal": 80_000_000, "crystal": 40_000_000, "deuterium": 20_000_000},
            source="eventlista",
            fleet_id="1",
            now=now,
        )
    else:
        state["phase"] = "landed"
        state["standing_id"] = MOON_HUB
        state["dest_id"] = MOON_HUB
        state["window_open"] = True
        state["ships_confirmed"] = True
    busy_end = now + 8000
    return {
        "player_name": "Tester",
        "player_class": "none",
        "economy_speed": 1,
        "universe": {"research_speed": 1},
        "research_plan": [{"id": 106, "kind": "one", "to": 16}],
        "researches": {"106": 14, "108": 10, "113": 12},
        "research_queue": [
            {
                "id": 106,
                "name": "Technologia szpiegowska",
                "to": 15,
                "start": now,
                "end": now + 5000,
                "paid": True,
            }
        ],
        "planets": {
            PLANET_HUB: _planet(PLANET_HUB, "002", 3, 100, 8, metal=1_000_000, crystal=800_000, deuterium=400_000),
            PLANET_LAB: _planet(
                PLANET_LAB,
                "004",
                3,
                99,
                8,
                metal=1_000,
                crystal=1_000,
                deuterium=0,
                lab=12,
                goals=[{"id": 2, "to": 20}],
            ),
            PLANET_FREE: _planet(
                PLANET_FREE,
                "005",
                3,
                100,
                10,
                metal=1_000,
                crystal=1_000,
                deuterium=0,
                goals=[{"id": 1, "to": 22}],
            ),
            PLANET_BUSY: _planet(
                PLANET_BUSY,
                "003",
                3,
                101,
                8,
                metal=50_000_000,
                crystal=20_000_000,
                deuterium=10_000_000,
                goals=[{"id": 1, "to": 32}],
                queue=[
                    {
                        "id": 1,
                        "name": "Kopalnia metalu",
                        "to": 31,
                        "start": now,
                        "end": busy_end,
                        "paid": True,
                    }
                ],
            ),
        },
        "moons": {
            MOON_HUB: _moon(MOON_HUB, "002", "3:100:8", PLANET_HUB, metal=5_000_000, crystal=3_000_000, deuterium=2_000_000),
            MOON_FROM: _moon(MOON_FROM, "005", "3:100:10", PLANET_FREE, metal=0, crystal=0, deuterium=500_000),
        },
        "active_hub_id": MOON_HUB,
        "continuous_fs_state": state,
    }


def _use_temp(raw: dict) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-dispatch-card-"))
    path = folder / "account.json"
    path.write_text(json.dumps(raw, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.reset_account_memory()
    fleet_store._landed_transports = []
    land_at = int(((raw.get("continuous_fs_state") or {}).get("eta") or 0))
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        if str((raw.get("continuous_fs_state") or {}).get("phase") or "") == "flying":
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
                    "fleet_id": "1",
                    "cargo": {"Metal": 80_000_000, "Kryształ": 40_000_000, "Deuter": 20_000_000},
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
    settings.continuous_fs_expo_moon_id = MOON_FROM
    settings.dispatch_enabled = True
    settings.autobuild_enabled = True
    settings.expedition_enabled = False
    settings.research_lab_planet_id = PLANET_LAB
    settings.research_hub_enabled = True
    settings.autoresearch_enabled = True
    settings.auto_research_enabled = False


def _cards(painted: dict, pid: str) -> list[dict]:
    row = dict((painted.get("dispatch") or {}).get(pid) or {})
    out = [row] if row else []
    follow = row.get("followup")
    if isinstance(follow, dict):
        out.append(follow)
    return out


def _step_keys(row: dict) -> set[str]:
    keys: set[str] = set()
    for order in row.get("orders") or []:
        if not isinstance(order, dict):
            continue
        iid = int(order.get("item_id") or 0)
        to_level = int(order.get("to_level") or 0)
        keys.add(f"{iid}:{to_level}")
    label = str(row.get("research_label") or "").strip()
    if label:
        keys.add(f"research:{label}")
    return keys


def test_free_queue_and_pool_goes_after_landing() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw(flying=True))
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        painted = plan_account(live, trips=[], now=time.time())
        cards = _cards(painted, PLANET_FREE)
        build = next((row for row in cards if str(row.get("pack_kind") or "") != "research"), cards[0] if cards else {})
        assert build, painted.get("dispatch")
        assert str(build.get("skip_code") or "") == "po_ladowaniu", build
        assert int(build.get("group") or 0) == 1, build
        assert str(build.get("skip_code") or "") != "pula", build
    finally:
        _restore_settings(snap)


def test_late_research_stays_out_of_build_package() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        now = time.time()
        raw = _account_raw(flying=True)
        land_at = float((raw.get("continuous_fs_state") or {}).get("eta") or 0)
        raw["research_queue"][0]["end"] = land_at + 20000
        _use_temp(raw)
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        painted = plan_account(live, trips=[], now=now)
        cards = _cards(painted, PLANET_LAB)
        build = next((row for row in cards if str(row.get("pack_kind") or "") == "build"), {})
        research = next((row for row in cards if str(row.get("pack_kind") or "") == "research"), {})
        assert build, cards
        assert research, cards
        assert str(build.get("pack_kind") or "") != "both", build
        assert not str(build.get("research_label") or "").strip(), build
        for order in build.get("orders") or []:
            assert str(order.get("queue") or "") != "research", order
            assert int(order.get("item_id") or 0) != 106, order
        assert str(build.get("priority") or "") != "pilne", build
        assert str(research.get("priority") or "") == "pilne", research
        assert "szpiegowska" in str(research.get("research_label") or "").lower() or any(
            int(order.get("item_id") or 0) == 106 for order in (research.get("orders") or [])
        ), research
        overlap = _step_keys(build) & _step_keys(research)
        assert not overlap, (overlap, build, research)
        land = float((live.continuous_fs_state or {}).get("eta") or 0)
        research_at = float(research.get("send_at") or 0)
        assert research_at > land + 1.0, (research_at, land, research)
        skip = str(research.get("skip_code") or "")
        assert skip in ("za_wczesnie", "pula", "malo_statkow"), research
        if skip in ("pula", "malo_statkow"):
            assert str(research.get("coverage_why") or ""), research
    finally:
        _restore_settings(snap)


def test_flying_header_and_hub_select() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw(flying=True))
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        board = dispatch_board(live, trips=[], painted=plan_account(live, trips=[]))
        hub = board.get("hub") or {}
        assert hub.get("flying") is True, hub
        assert float(hub.get("land_at") or 0) > time.time(), hub
        dest = str(hub.get("dest_name") or "")
        assert "002" in dest, hub
        assert str(hub.get("select_label") or "") == "ruchomy (FS)", hub
        assert hub.get("continuous") is True, hub
    finally:
        _restore_settings(snap)


def test_landed_hub_select_shows_standing_moon() -> None:
    begin_test_settings()
    snap = _save_settings()
    try:
        _use_temp(_account_raw(flying=False))
        _enable()
        live = store.load_account()
        cont_fs._ram_state = dict(live.continuous_fs_state or {})
        board = dispatch_board(live, trips=[], painted=plan_account(live, trips=[]))
        hub = board.get("hub") or {}
        assert hub.get("flying") is False, hub
        label = str(hub.get("select_label") or "")
        assert "002" in label, hub
        assert "(k)" in label, hub
        assert label != "ruchomy (FS)", hub
    finally:
        _restore_settings(snap)


def test_unit_labels_include_solar_sat() -> None:
    assert _item_name(212, 0) == "Satelita słoneczny"
    assert "Satelita słoneczny" in _order_label({"item_id": 212, "quantity": 27, "label": "Budynek 212"})
    assert _item_name(203, 0) == "Duży transporter"
    assert _item_name(401, 0) == "Wyrzutnia rakiet"
    assert _item_name(503, 0) == "Rakieta międzyplanetarna"
    for item_id, row in UNITS.items():
        assert _item_name(int(item_id), 0) == str(row[1]), (item_id, row)


def main() -> None:
    snap = _save_settings()
    try:
        test_free_queue_and_pool_goes_after_landing()
        test_late_research_stays_out_of_build_package()
        test_flying_header_and_hub_select()
        test_landed_hub_select_shows_standing_moon()
        test_unit_labels_include_solar_sat()
        print("OK: karta Dosył, paczka bez późnego badania, nagłówek FS, Satelita słoneczny")
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    main()
