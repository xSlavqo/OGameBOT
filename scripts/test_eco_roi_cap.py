"""Sufit zwrotu kopalń: 59 dni wchodzi, 61 nie; MAX loguje się raz."""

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

from backend.bot.core.state.settings import settings
from backend.bot.log.logger import begin_test_logs, current_log_dir

LOG_DIR = begin_test_logs()

from backend.bot.game.account import store
from backend.bot.game.account.axis import simulate_planet_axis
from backend.bot.game.account.eco_roi import (
    mine_payback_days,
    note_planet_eco_roi,
    planet_mine_rows,
    planet_mines_max,
    reset_eco_roi_state,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.planner import roi_next_pack

_TMP = Path(tempfile.mkdtemp(prefix="ogame-eco-roi-"))
store.ACCOUNT_PATH = _TMP / "account.json"

_OFFICERS = {
    "commander": True,
    "admiral": True,
    "engineer": True,
    "geologist": True,
    "technocrat": True,
}


def _planet(*, metal: int, crystal: int, deut: int, sats: int = 900) -> dict:
    now = time.time()
    return {
        "id": "p006",
        "name": "006",
        "galaxy": 3,
        "system": 100,
        "position": 11,
        "buildings": {
            "1": metal,
            "2": crystal,
            "3": deut,
            "4": 20,
            "12": 0,
            "14": 10,
            "15": 6,
            "21": 11,
            "22": 16,
            "23": 16,
            "24": 16,
        },
        "ships": {"212": sats, "217": 0},
        "resources": {
            "metal": 80_000_000,
            "crystal": 40_000_000,
            "deuterium": 20_000_000,
            "energy": 20_000,
        },
        "temperature_max": 38,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "storage": {"metal": 500_000_000, "crystal": 250_000_000, "deuterium": 80_000_000},
        "build_queue": [],
        "ship_queue": [],
    }


def _account(body: dict, *, speed: float = 10) -> Account:
    return Account.from_dict(
        {
            "player_name": "EcoRoi",
            "player_class": "discoverer",
            "economy_speed": speed,
            "officers": dict(_OFFICERS),
            "researches": {"113": 17, "122": 11, "108": 17},
            "planets": {"p006": body},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _mine_ids_in_pack(planet) -> set[int]:
    pack = roi_next_pack(
        planet,
        {int(k): int(v) for k, v in planet.buildings.items()},
        int(planet.effective_sats()),
        0,
    )
    return {int(step.get("item_id") or 0) for step in pack if int(step.get("item_id") or 0) in (1, 2, 3)}


def test_cap_59_enters_61_skips() -> None:
    begin_test_settings()
    reset_eco_roi_state()
    settings.eco_roi_max_days = 60

    acc_59 = _account(_planet(metal=33, crystal=33, deut=31), speed=10)
    planet_59 = acc_59.planet("p006")
    days_59 = mine_payback_days(planet_59, 1)
    assert 58.5 <= days_59 <= 59.5, days_59
    assert days_59 <= 60.0
    assert 1 in _mine_ids_in_pack(planet_59), days_59

    acc_61 = _account(_planet(metal=33, crystal=33, deut=31), speed=9.7)
    planet_61 = acc_61.planet("p006")
    days_61 = mine_payback_days(planet_61, 1)
    assert 60.5 <= days_61 <= 61.5, days_61
    assert days_61 > 60.0
    assert 1 not in _mine_ids_in_pack(planet_61), days_61


def test_all_mines_over_cap_logs_max_once() -> None:
    begin_test_settings()
    reset_eco_roi_state()
    settings.eco_roi_max_days = 1
    acc = _account(_planet(metal=33, crystal=33, deut=31))
    planet = acc.planet("p006")
    rows = planet_mine_rows(planet)
    assert all(row["over"] for row in rows), rows
    axis = simulate_planet_axis(planet, time.time(), eco_orders=None, include_lf=False)
    orders = list(axis.get("orders") or [])
    mine_orders = [row for row in orders if int(row.get("item_id") or 0) in (1, 2, 3)]
    assert not mine_orders, mine_orders
    assert planet_mines_max(planet, orders)

    log_path = Path(current_log_dir()) / "bot.log"
    before = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    note_planet_eco_roi(planet, orders)
    mid = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    note_planet_eco_roi(planet, orders)
    after = log_path.read_text(encoding="utf-8") if log_path.is_file() else ""
    def _max_info_lines(text: str) -> list[str]:
        return [
            line
            for line in text.splitlines()
            if "wszystkie kopalnie na max wg sufitu 1 dni" in line and "[USER]" not in line
        ]

    assert len(_max_info_lines(mid)) == len(_max_info_lines(before)) + 1, mid[len(before) :]
    assert len(_max_info_lines(after)) == len(_max_info_lines(mid)), after[len(mid) :]
    skip_hits = [line for line in after.splitlines() if "pomijam" in line and "006" in line]
    assert len(skip_hits) == 3, skip_hits


if __name__ == "__main__":
    test_cap_59_enters_61_skips()
    test_all_mines_over_cap_logs_max_once()
    print("OK: sufit zwrotu 59/61 i komunikat MAX raz")
