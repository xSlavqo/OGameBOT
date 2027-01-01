"""Krok 5: statystyki, nazwy, dosył, bez pokrycia, logi, ID floty."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs, current_log_dir

LOG_DIR = begin_test_logs()

from backend.bot.core.state.json_io import save_file_atomic
from backend.bot.core.state.settings import settings
from backend.bot.game.account.model import Account
from backend.bot.game.account.place_names import rewrite_game_place
from backend.bot.game.account.plan_list import build_plan_list
from backend.bot.game.account.research_plan import auto_idle_why, auto_status
from backend.bot.game.expeditions import reports as expo_reports
from backend.bot.game.fleet.fleet_send_log import cargo_text, fmt_int, ships_text
from backend.bot.game.fleet.fs_value_history import history_path, record_landing
from backend.bot.game.fleet.tick import _match_new_transport
from backend.web.stats_payload import build_stats, clear_stats_cache
from backend.web.tab_payloads import dispatch_groups, fs_tab_extra

P004 = "004"
HUB = "hub"


def _account() -> Account:
    now = time.time()
    acc = Account.from_dict(
        {
            "player_name": "Krok5",
            "planets": {
                HUB: {
                    "id": HUB,
                    "name": "002",
                    "galaxy": 3,
                    "system": 100,
                    "position": 8,
                    "buildings": {"1": 20, "21": 8},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "resources_at": now,
                },
                P004: {
                    "id": P004,
                    "name": "004",
                    "galaxy": 3,
                    "system": 99,
                    "position": 8,
                    "buildings": {"1": 31, "2": 20, "3": 20, "31": 12},
                    "resources": {"metal": 1000, "crystal": 1000, "deuterium": 1000, "energy": 50},
                    "resources_at": now,
                },
            },
            "moons": {
                "moon-002": {
                    "id": "moon-002",
                    "name": "002ksiezyc",
                    "parent_planet_id": HUB,
                    "galaxy": 3,
                    "system": 100,
                    "position": 8,
                    "ships": {"203": 10},
                }
            },
        }
    )
    acc.hub_stock = {
        "metal": 50_000_000,
        "crystal": 11_300_000,
        "deuterium": 10_000_000,
        "pool_metal": 50_000_000,
        "pool_crystal": 11_300_000,
        "pool_deuterium": 10_000_000,
    }
    return acc


def test_stats_from_full_history() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-krok5-stats-"))
    path = folder / "expo_reports.json"
    now = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
    rows = []
    for i in range(8):
        day = now - timedelta(days=i)
        rows.append(
            {
                "msg_id": f"r{i}",
                "ts": int(day.timestamp()),
                "coords": "3:96:16",
                "result": "ressources" if i % 2 == 0 else "shipwrecks",
                "resources": {"metal": 1_000_000 * (i + 1), "crystal": 200_000, "deuterium": 50_000},
                "ships": {"215": 3, "202": 10} if i % 2 else {},
                "ship_names": {"215": "Pancernik", "202": "MT"},
            }
        )
    save_file_atomic(path, {"reports": rows})
    expo_reports.REPORTS_PATH = path
    expo_reports._loaded = False
    expo_reports._reports = []
    expo_reports._by_id = set()
    clear_stats_cache()
    t0 = time.perf_counter()
    data = build_stats(7, now=now.timestamp())
    elapsed_ms = (time.perf_counter() - t0) * 1000
    assert data["ok"] is True
    assert data["days"] == 7
    assert data["reports"] == 7, data["reports"]
    assert len(data["loot_days"]) == 7
    assert data["loot_sum"]["metal"] > 0
    assert data["pancernik_sum"] == 9, data["pancernik_sum"]
    names = {row["name"]: row for row in data["outcomes"]}
    assert names["surowce"]["count"] == 4
    assert names["statki"]["count"] == 3
    assert elapsed_ms < 150, f"stats {elapsed_ms:.1f} ms"
    month = build_stats(30, now=now.timestamp())
    assert month["days"] == 30
    assert "brak danych przed" in str(month.get("gap_note") or "")
    live_reports = ROOT / "runtime" / "expo_reports.json"
    assert path != live_reports


def test_place_names_and_flights() -> None:
    assert rewrite_game_place("002ksiezyc") == "002 (k)"
    assert rewrite_game_place("005ksiezyc") == "005 (k)"
    acc = _account()
    payload = fs_tab_extra({"legs": [], "lead": None}, acc)
    # live snapshot may be empty in tests; rewrite itself is the contract
    assert rewrite_game_place("Bezgraniczna dal") == "Bezgraniczna dal"
    assert payload.get("own_flights") is not None


def test_dispatch_row_dest_and_uncovered_004() -> None:
    acc = _account()
    now = time.time()
    schedule = {
        "orders": [
            {
                "item_id": 1,
                "label": "Kopalnia metalu 32",
                "name": "Kopalnia metalu",
                "to_level": 32,
                "start_at": None,
                "complete_at": None,
                "metal": 80_000_000,
                "crystal": 40_000_000,
                "deuterium": 0,
                "wait_for": "czeka na dosył",
                "queue": "buildings",
            }
        ]
    }
    packs = [
        {
            "planet_id": P004,
            "place": "004",
            "origin": "hub FS na 002 (k)",
            "metal": 10_000_000,
            "crystal": 5_000_000,
            "deuterium": 0,
            "dep_at": now + 1000,
            "arr_at": now + 2000,
            "step": "Ekstraktor deuteru 33",
        }
    ]
    # paczka jest na inny krok; kopalnia 32 nie ma pokrycia
    packs_other = [
        {
            "planet_id": P004,
            "place": "004",
            "origin": "hub",
            "metal": 10_000_000,
            "crystal": 5_000_000,
            "deuterium": 0,
            "step": "Ekstraktor deuteru 33",
        },
        {
            "planet_id": "006",
            "place": "006",
            "origin": "hub",
            "metal": 20_000_000,
            "crystal": 6_000_000,
            "deuterium": 0,
            "step": "inna",
        },
    ]
    plan = build_plan_list(
        acc.planet(P004),
        schedule,
        packs_other,
        account=acc,
        now=now,
        hub_pool=acc.hub_stock,
    )
    gaps = [row for row in plan["rows"] if row.get("kind") == "gap"]
    assert gaps, plan["rows"]
    text = str(gaps[0].get("gap_reason") or "")
    assert text.startswith("bez pokrycia:"), text
    assert "kryształu" in text or "krysztalu" in text, text
    assert "czeka na dosył" not in text
    merged = [row for row in plan["rows"] if row.get("kind") == "merged"]
    assert not merged, merged

    board = {
        "rows": [
            {
                "planet_id": P004,
                "name": "004",
                "hub_name": "hub FS na 002 (k)",
                "next_label": "Ekstraktor deuteru 33",
                "metal": 90_000_000,
                "crystal": 27_000_000,
                "deuterium": 0,
                "send_at": now + 600,
                "eta_s": 700,
            }
        ]
    }
    painted = {
        "planets": {P004: schedule},
        "dispatch": {P004: board["rows"][0]},
        "planned_arrivals": {P004: [{"arrive_at": now + 1300}]},
    }
    groups = dispatch_groups(acc, board, painted, now=now)
    planned = groups.get("planned") or []
    assert planned, groups
    assert planned[0]["planet"] == "004"
    html_need = planned[0]["from"] + " → " + planned[0]["planet"]
    assert "004" in html_need
    assert planned[0].get("step_start_at"), planned[0]


def test_log_number_format() -> None:
    assert fmt_int(1_200_000) == "1 200 000"
    assert cargo_text({"metal": 1_200_000, "crystal": 800_000, "deuterium": 200_000}) == (
        "M 1 200 000 · K 800 000 · D 200 000"
    )
    assert ships_text({"203": 5880}) == "DT 5 880"


def test_dispatch_id_among_many_fleets() -> None:
    now = time.time()
    land = now + 700
    fleets = [
        {
            "fleet_id": "827784",
            "is_own": True,
            "mission_type": 4,
            "origin_coords": "3:100:8",
            "dest_coords": "3:99:8",
            "ships_total": 5880,
            "arrival_time": land,
            "return_flight": False,
        },
        {
            "fleet_id": "900001",
            "is_own": True,
            "mission_type": 3,
            "origin_coords": "3:100:8",
            "dest_coords": "3:99:8",
            "ships_total": 120,
            "arrival_time": land,
            "return_flight": False,
        },
        {
            "fleet_id": "900002",
            "is_own": True,
            "mission_type": 4,
            "origin_coords": "3:101:8",
            "dest_coords": "3:100:8",
            "ships_total": 400,
            "arrival_time": land + 30,
            "return_flight": False,
        },
    ]
    found = _match_new_transport(
        fleets,
        origin_coords="3:100:8",
        dest_coords="3:99:8",
        before_ids={"827784"},
        ships={"203": 120},
        land_at=land,
    )
    assert found is not None
    assert found["fleet_id"] == "900001", found
    miss = _match_new_transport(
        fleets,
        origin_coords="3:100:8",
        dest_coords="3:99:8",
        before_ids=set(),
        ships={"203": 120},
        land_at=land,
    )
    assert miss is not None and miss["fleet_id"] == "900001"


def test_lab_reason_not_blank() -> None:
    settings.auto_research_enabled = True
    settings.auto_research_max_hours = 24
    from backend.bot.game.account.research_plan import default_auto_levels

    levels = {str(key): 0 for key in default_auto_levels()}
    levels["113"] = 18
    settings.auto_research_max_levels = levels
    acc = _account()
    acc.researches = {str(i): 10 for i in range(106, 125)}
    acc.researches["113"] = 17
    acc.research_queue = []
    acc.research_plan = []
    why = auto_idle_why(acc)
    assert why and why != "brak kandydata", why
    status = auto_status(acc)
    if status.get("next") is None:
        assert status.get("wait") != "brak kandydata", status


def test_fs_history_temp_only() -> None:
    record_landing(
        {
            "landed_at": time.time(),
            "fleet_id": "fs-test",
            "standing_id": "moon-002",
            "cargo_metal": 100,
            "cargo_crystal": 50,
            "cargo_deuterium": 10,
            "sent_ships": {"202": 10},
        },
        {},
    )
    path = history_path()
    assert path.parent == current_log_dir()
    assert path.is_file()
    live = ROOT / "runtime" / "fs_value_history.json"
    if live.is_file():
        raw = json.loads(live.read_text(encoding="utf-8"))
        ids = [str(row.get("fleet_id") or "") for row in (raw.get("points") or [])]
        assert "fs-test" not in ids


def main() -> None:
    test_stats_from_full_history()
    test_place_names_and_flights()
    test_dispatch_row_dest_and_uncovered_004()
    test_log_number_format()
    test_dispatch_id_among_many_fleets()
    test_lab_reason_not_blank()
    test_fs_history_temp_only()
    print("test_panel_krok5: OK")
    print("logi testu:", LOG_DIR)


if __name__ == "__main__":
    main()
