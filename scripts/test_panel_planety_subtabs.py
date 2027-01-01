"""Podzakładki Planety: eko/FŻ, payload FŻ, Żywność/Mieszkania, księżyc."""

from __future__ import annotations

import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs, current_log_dir

LOG_DIR = begin_test_logs()

from backend.bot.game.account.model import Account
from backend.bot.game.account.plan_list import build_plan_list
from backend.web.tab_payloads import (
    attach_planet_panel,
    lf_food_housing_status,
    planet_lf_view,
    planet_subtabs,
    split_plan_rows,
)

P004 = "004"
HUB = "hub"
MOON = "moon-002"
HTML = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
PANEL_JS = (ROOT / "frontend" / "js" / "panel.js").read_text(encoding="utf-8")


def _account() -> Account:
    now = time.time()
    return Account.from_dict(
        {
            "player_name": "Subtabs",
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
                    "lf_race": "kaelesh",
                    "lf_scanned_at": now,
                    "lf_buildings": {"14101": 23, "14102": 24, "14103": 5},
                    "lf_building_queue": None,
                    "lf_technologies": {
                        "1": {"slot": 1, "state": "selected", "tech_id": 14201, "race": "kaelesh", "level": 2}
                    },
                    "lf_research_queue": None,
                    "lf_autobuild": True,
                    "lf_target_lab": 5,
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
                    "lf_race": "kaelesh",
                    "lf_scanned_at": now,
                    "lf_buildings": {"14101": 49, "14102": 50, "14103": 5, "14104": 8},
                    "lf_building_queue": None,
                    "lf_technologies": {
                        "1": {"slot": 1, "state": "selected", "tech_id": 14201, "race": "kaelesh", "level": 0}
                    },
                    "lf_research_queue": None,
                    "lf_autobuild": True,
                    "lf_target_lab": 5,
                },
            },
            "moons": {
                MOON: {
                    "id": MOON,
                    "name": "002",
                    "parent_planet_id": HUB,
                    "galaxy": 3,
                    "system": 100,
                    "position": 8,
                    "ships": {"203": 10},
                }
            },
        }
    )


def test_split_plan_rows_eco_lf() -> None:
    now = time.time()
    acc = _account()
    planet = acc.planet(P004)
    schedule = {
        "orders": [
            {
                "item_id": 3,
                "label": "Ekstraktor deuteru 33",
                "name": "Ekstraktor deuteru",
                "to_level": 33,
                "start_at": now + 4000,
                "complete_at": now + 8000,
                "metal": 80_000,
                "crystal": 40_000,
                "deuterium": 0,
                "queue": "buildings",
            }
        ],
        "lf_buildings": [
            {
                "item_id": 14104,
                "label": "Pawilony Poznania 9",
                "name": "Pawilony Poznania",
                "to_level": 9,
                "start_at": None,
                "complete_at": None,
                "metal": 10_000,
                "crystal": 5_000,
                "deuterium": 0,
                "wait_for": "czeka na dosył",
                "queue": "lf_buildings",
                "kind": "lf_building",
            }
        ],
    }
    packs = [
        {
            "planet_id": P004,
            "place": "004",
            "origin": "hub",
            "metal": 10_000,
            "crystal": 5_000,
            "deuterium": 0,
            "dep_at": now + 1000,
            "arr_at": now + 2000,
            "step": "Pawilony Poznania 9",
        }
    ]
    plan = build_plan_list(planet, schedule, packs, account=acc, now=now)
    split = split_plan_rows(plan)
    eco_whats = [str(row.get("what") or "") for row in split["eco"]]
    lf_whats = [str(row.get("what") or "") + " " + str(row.get("gap_reason") or "") for row in split["lf"]]
    assert any("Ekstraktor deuteru" in text for text in eco_whats), split
    assert any("Pawilony Poznania" in text or "czeka na dosył" in text or "dosył" in text.lower() for text in lf_whats), split
    assert not any("Pawilony Poznania" in text for text in eco_whats), eco_whats
    assert not any("Ekstraktor deuteru" in text for text in lf_whats), lf_whats
    for row in plan["rows"]:
        assert row.get("queue"), row


def test_lf_payload_and_food_housing() -> None:
    acc = _account()
    raw = acc.planet(P004).to_dict()
    view = planet_lf_view(raw)
    assert view["scanned"] is True
    assert view["queue_idle"] is True
    assert view["queue_missing"] is False
    names = {row["name"]: row["level"] for row in view["buildings"]}
    assert names.get("Refugium") == 49
    assert names.get("Kondensator Antymaterii") == 50
    food = lf_food_housing_status(raw)
    assert food["missing"] is False
    assert food["housing"] == 49
    assert food["food"] == 50
    assert food["ok"] is True
    assert "Żywność 50 / Mieszkania 49" in food["text"]
    assert "✓" in food["text"]

    bad = dict(raw)
    bad["lf_buildings"] = {"14101": 23, "14102": 23}
    warn = lf_food_housing_status(bad)
    assert warn["ok"] is False
    assert "Mieszkania + 1" in warn["text"]

    empty = {"lf_scanned_at": 0, "lf_race": "", "lf_buildings": {}}
    miss = planet_lf_view(empty)
    assert miss["queue_missing"] is True
    assert miss["research_missing"] is True
    assert lf_food_housing_status(empty)["text"] == "brak danych (skan FŻ)"

    data = acc.to_dict()
    attach_planet_panel(data, acc)
    assert data["planet_panel"][P004]["food_housing"]["ok"] is True
    assert data["moon_panel"][MOON]["subtabs"] == ["overview"]
    live_logs = ROOT / "logs"
    assert current_log_dir() != live_logs
    assert Path(tempfile.gettempdir()) in LOG_DIR.parents or LOG_DIR != live_logs


def test_moon_only_overview_and_panel_markup() -> None:
    assert planet_subtabs(is_moon=True) == ["overview"]
    assert planet_subtabs(is_moon=False) == ["overview", "build", "lf", "lf-research"]
    assert 'data-planet-subtab="overview"' in HTML
    assert 'data-planet-subtab="build"' in HTML
    assert 'data-planet-subtab="lf"' in HTML
    assert 'data-planet-subtab="lf-research"' in HTML
    assert "ogame-planet-subtab" in PANEL_JS
    assert "Razem (suma planet)" in HTML
    assert 'id="planet-nanite-setting"' in HTML
    assert "?v=tabs7" in HTML
    live_account = ROOT / "runtime" / "account.json"
    assert live_account != LOG_DIR


def main() -> None:
    test_split_plan_rows_eco_lf()
    test_lf_payload_and_food_housing()
    test_moon_only_overview_and_panel_markup()
    print("test_panel_planety_subtabs: OK")
    print("logi testu:", LOG_DIR)


if __name__ == "__main__":
    main()
