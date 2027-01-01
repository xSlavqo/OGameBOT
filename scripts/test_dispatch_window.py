"""Nazwy planet, okno przylotu dosyłu, pełna linia paczki."""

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

from backend.bot.game.account.dispatch import arrival_in_window
from backend.bot.game.account.model import Account
from backend.bot.game.account.plan_list import build_plan_list
from backend.bot.game.account import store
from backend.bot.game.account.store import ACCOUNT_PATH
from backend.bot.game.account.times import build_dispatch_packs
from backend.bot.log.logger import attach_file_handlers, logger
from backend.web.events import build_events

PLANET = "p10"


def _swap_log_dir(folder: Path):
    saved = list(logger._logger.handlers)
    for handler in saved:
        logger._logger.removeHandler(handler)
    handlers = attach_file_handlers(logger._logger, folder)
    return saved, handlers


def _restore_log_dir(saved, handlers) -> None:
    for handler in handlers.values():
        logger._logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    for handler in saved:
        logger._logger.addHandler(handler)


def _account() -> Account:
    now = time.time()
    return Account.from_dict(
        {
            "player_name": "Names",
            "planets": {
                PLANET: {
                    "id": PLANET,
                    "name": "005",
                    "galaxy": 3,
                    "system": 100,
                    "position": 10,
                    "buildings": {"1": 31, "2": 33, "3": 30, "14": 10},
                    "resources": {"metal": 2_800_000, "crystal": 2_200_000, "deuterium": 5_000_000, "energy": 40},
                    "temperature_max": 45,
                    "build_queue": [
                        {
                            "id": 2,
                            "name": "Kopalnia kryształu",
                            "to": 34,
                            "start": now - 100,
                            "end": now + 4000,
                            "paid": True,
                        }
                    ],
                },
                "p8": {
                    "id": "p8",
                    "name": "004",
                    "galaxy": 3,
                    "system": 99,
                    "position": 8,
                    "buildings": {"1": 31, "2": 33, "3": 32},
                    "resources": {"metal": 6_000_000, "crystal": 5_000_000, "deuterium": 2_000_000, "energy": 70},
                    "temperature_max": 55,
                },
                "p11": {
                    "id": "p11",
                    "name": "006",
                    "galaxy": 3,
                    "system": 100,
                    "position": 11,
                    "buildings": {"1": 32, "2": 32, "3": 31},
                    "resources": {"metal": 40_000, "crystal": 80_000, "deuterium": 4_000_000, "energy": 10},
                    "temperature_max": 38,
                },
            },
            "moons": {
                "m10": {
                    "id": "m10",
                    "planet_id": "m10",
                    "name": "005",
                    "parent_planet_id": PLANET,
                    "coords": "3:100:10",
                }
            },
        }
    )


def test_planet_names_not_positions() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-names-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    try:
        acc = _account()
        path = folder / "account.json"
        path.write_text(json.dumps(acc.to_dict(), indent=2), encoding="utf-8")
        store.ACCOUNT_PATH = path
        store.reset_account_memory()
        now = time.time()
        rows = build_events(acc, trips=[], now=now, limit=30)
        (folder / "events.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        blob = json.dumps(rows, ensure_ascii=False)
        for bad in ("008", "010", "011"):
            assert bad not in blob, blob
        builds = [row for row in rows if row["kind"] == "budowa"]
        assert builds, rows
        assert builds[0]["place"] == "005", builds[0]
        assert "005" in builds[0]["what"], builds[0]
        packs = build_dispatch_packs(
            acc,
            {
                "dispatch": {
                    PLANET: {
                        "planet_id": PLANET,
                        "name": "005",
                        "send_at": now + 100,
                        "eta_s": 400,
                        "metal": 10,
                        "crystal": 0,
                        "deuterium": 0,
                        "next_label": "Kopalnia metalu 32",
                        "hub_name": "hub FS na 002 (k) od 21:56",
                    }
                },
                "planned_arrivals": {PLANET: [{"arrive_at": now + 500, "metal": 10}]},
            },
        )
        assert packs and packs[0]["place"] == "005", packs
        assert ACCOUNT_PATH.resolve().parent != folder
        assert "runtime" not in str(folder)
    finally:
        _restore_log_dir(saved, handlers)


def test_arrival_window() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-window-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    try:
        queue_end = 1_800_000_000.0
        early_6 = queue_end - 6 * 60
        early_4 = queue_end - 4 * 60
        after = queue_end + 30
        report = {
            "early_6": arrival_in_window(arrive_at=early_6, queue_end_at=queue_end),
            "early_4": arrival_in_window(arrive_at=early_4, queue_end_at=queue_end),
            "after": arrival_in_window(arrive_at=after, queue_end_at=queue_end),
        }
        (folder / "window.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        assert report["early_6"] is False, report
        assert report["early_4"] is True, report
        assert report["after"] is True, report
    finally:
        _restore_log_dir(saved, handlers)


def test_full_line_003_uncovered_pack_hidden() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-line-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    try:
        now = 1_800_000_000.0
        acc = _account()
        planet = acc.planet(PLANET)
        schedule = {
            "orders": [
                {
                    "item_id": 2,
                    "name": "Kopalnia kryształu",
                    "label": "Kopalnia kryształu 34",
                    "to_level": 34,
                    "start_at": now - 100,
                    "complete_at": now + 4000,
                    "paid": True,
                    "queue": "buildings",
                },
                {
                    "item_id": 1,
                    "name": "Kopalnia metalu",
                    "label": "Kopalnia metalu 32",
                    "to_level": 32,
                    "start_at": now + 140_000,
                    "complete_at": now + 145_000,
                    "metal": 17_257_595,
                    "crystal": 4_314_398,
                    "deuterium": 0,
                    "wait_for": "metal",
                    "queue": "buildings",
                },
            ]
        }
        painted = {
            "dispatch": {
                PLANET: {
                    "planet_id": PLANET,
                    "name": "005",
                    "send_at": now + 3000,
                    "eta_s": 700,
                    "metal": 111_404_397,
                    "crystal": 34_719_675,
                    "deuterium": 0,
                    "next_label": "Kopalnia metalu 32 + Satelita słoneczny ×41",
                    "hub_name": "hub FS na 002 (k) od 21:56",
                    "cost_metal": 114_331_568,
                    "local_metal": 2_927_171,
                }
            },
            "planned_arrivals": {},
        }
        packs = build_dispatch_packs(acc, painted)
        (folder / "packs.json").write_text(json.dumps(packs, indent=2), encoding="utf-8")
        assert packs == [], packs
        plan = build_plan_list(planet, schedule, packs, account=acc, now=now)
        (folder / "plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        kinds = [row["kind"] for row in plan["rows"]]
        assert "dispatch" not in kinds and "merged" not in kinds, plan["rows"]
        gaps = [row for row in plan["rows"] if row["kind"] == "gap"]
        assert gaps and "metal" in str(gaps[0].get("gap_reason") or gaps[0].get("what") or ""), plan["rows"]
        local = 2_927_171
        send = 111_404_397
        cost = 17_257_595
        assert local + send >= cost
        short_send = 1_000_000
        assert local + short_send < cost
    finally:
        _restore_log_dir(saved, handlers)


if __name__ == "__main__":
    test_planet_names_not_positions()
    test_arrival_window()
    test_full_line_003_uncovered_pack_hidden()
    print("test_dispatch_window: OK")
