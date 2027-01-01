"""Lista planu budów, /api/events zbiorczo, satelity z paska energii."""

from __future__ import annotations

import json
import math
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

from backend.bot.core.state.json_io import save_file_atomic
from backend.bot.game.account.model import Account
from backend.bot.game.account.plan_list import build_plan_list
from backend.bot.game.account.store import ACCOUNT_PATH
from backend.bot.game.calc.production import mine_energy, satellite_energy, solar_energy
from backend.bot.game.calc.roi import best_scheme
from backend.bot.log.logger import attach_file_handlers, logger
from backend.web.events import build_events

PLANET = "11"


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


def _planet_raw(**extra) -> dict:
    now = extra.pop("now", time.time())
    row = {
        "id": PLANET,
        "name": "005",
        "galaxy": 3,
        "system": 100,
        "position": 10,
        "buildings": {
            "1": 31,
            "2": 33,
            "3": 30,
            "4": 14,
            "12": 0,
            "14": 10,
            "15": 0,
            "21": 12,
            "22": 8,
            "23": 8,
            "24": 8,
        },
        "resources": {"metal": 12_000_000, "crystal": 8_000_000, "deuterium": 2_000_000, "energy": 80},
        "temperature_max": 26,
        "ships": {"212": 800},
        "build_queue": [
            {
                "id": 3,
                "name": "Ekstraktor deuteru",
                "to": 31,
                "start": now - 1000,
                "end": now + 2000,
                "paid": True,
            }
        ],
    }
    row.update(extra)
    return row


def _account(planet: dict) -> Account:
    return Account.from_dict(
        {
            "player_name": "PlanList",
            "player_class": "discoverer",
            "economy_speed": 8,
            "officers": {
                "commander": True,
                "admiral": True,
                "engineer": True,
                "geologist": True,
                "technocrat": True,
            },
            "researches": {"113": 17, "108": 10, "122": 10},
            "planets": {PLANET: planet},
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _finite_row(row: dict) -> None:
    blob = json.dumps(row, ensure_ascii=False)
    assert "Infinity" not in blob, row
    assert "NaN" not in blob, row
    for key in ("start_at", "end_at", "remain_s"):
        val = row.get(key)
        if val is None:
            continue
        assert isinstance(val, (int, float)), row
        assert math.isfinite(float(val)), row


def test_plan_list_order_merge_states_impact() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-plan-list-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    log_path = folder / "plan-list.log"
    try:
        now = 1_800_000_000.0
        acc = _account(_planet_raw(now=now))
        planet = acc.planet(PLANET)
        schedule = {
            "orders": [
                {
                    "item_id": 3,
                    "name": "Ekstraktor deuteru",
                    "label": "Ekstraktor deuteru 31",
                    "to_level": 31,
                    "start_at": now - 1000,
                    "complete_at": now + 2000,
                    "paid": True,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 0,
                    "queue": "buildings",
                },
                {
                    "item_id": 1,
                    "name": "Kopalnia metalu",
                    "label": "Kopalnia metalu 32",
                    "to_level": 32,
                    "start_at": now + 8000,
                    "complete_at": now + 12000,
                    "metal": 17_300_000,
                    "crystal": 4_300_000,
                    "deuterium": 0,
                    "wait_for": "metal",
                    "queue": "buildings",
                },
                {
                    "item_id": 2,
                    "name": "Kopalnia kryształu",
                    "label": "Kopalnia kryształu 34",
                    "to_level": 34,
                    "start_at": None,
                    "complete_at": None,
                    "metal": 261_336_857,
                    "crystal": 130_668_428,
                    "deuterium": 0,
                    "wait_for": "czeka na dosył",
                    "queue": "buildings",
                },
            ]
        }
        packs = [
            {
                "planet_id": PLANET,
                "origin": "002 (k)",
                "metal": 10_000_000,
                "crystal": 4_000_000,
                "deuterium": 0,
                "dep_at": now + 3000,
                "arr_at": now + 5000,
                "step": "Kopalnia metalu 32",
                "flying": False,
            },
            {
                "planet_id": PLANET,
                "origin": "002 (k)",
                "metal": 200_000_000,
                "crystal": 90_000_000,
                "deuterium": 0,
                "dep_at": now + 13000,
                "arr_at": now + 15000,
                "step": "Kopalnia kryształu 34",
                "flying": False,
            },
        ]
        plan = build_plan_list(
            planet,
            schedule,
            packs,
            account=acc,
            now=now,
            starts_without={
                "Kopalnia metalu 32": now + 20_000,
                "Kopalnia kryształu 34": None,
            },
        )
        rows = plan["rows"]
        kinds = [row["kind"] for row in rows]
        log_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        assert kinds[0] == "running", kinds
        assert "dispatch" in kinds or "merged" in kinds, kinds
        assert kinds.index("running") < kinds.index("plan"), kinds
        merged = [row for row in rows if row["kind"] == "merged"]
        assert merged, rows
        assert merged[0]["state"] == "CZEKA NA DOSYŁ", merged[0]
        assert merged[0]["dispatch"]["status"] == "planowany"
        metal_plan = [row for row in rows if row["kind"] == "plan" and "metalu 32" in row["what"]]
        assert metal_plan and metal_plan[0]["source"] == "dispatch", metal_plan
        crystal_plan = [row for row in rows if row["kind"] == "plan" and "kryształu 34" in row["what"]]
        assert crystal_plan, rows
        crystal_merged = [row for row in merged if "kryształu 34" in str((row.get("dispatch") or {}).get("step") or row.get("what") or "")]
        impact = (crystal_merged[0] if crystal_merged else merged[-1]).get("impact") or {}
        assert impact.get("without_late") is True, impact
        dispatch_rows = [row for row in rows if row["kind"] in ("dispatch", "merged")]
        assert len(dispatch_rows) == 2, dispatch_rows
        for row in rows:
            _finite_row(row)
            if row.get("remain_s") is None:
                assert row.get("remain_why"), row

        flying = build_plan_list(
            planet,
            schedule,
            packs,
            account=acc,
            now=now + 3500,
            starts_without={"Kopalnia metalu 32": now + 20_000, "Kopalnia kryształu 34": None},
        )
        fly = [row for row in flying["rows"] if (row.get("dispatch") or {}).get("status") == "leci"]
        assert fly, flying["rows"]
        landed = build_plan_list(
            planet,
            schedule,
            packs,
            account=acc,
            now=now + 6000,
            starts_without={"Kopalnia metalu 32": now + 20_000, "Kopalnia kryształu 34": None},
        )
        done = [row for row in landed["rows"] if (row.get("dispatch") or {}).get("step") == "Kopalnia metalu 32"]
        assert done and done[0]["dispatch"]["status"] == "doleciał", landed["rows"]
        (folder / "states.json").write_text(
            json.dumps(
                {
                    "planned": merged[0]["dispatch"]["status"],
                    "flying": fly[0]["dispatch"]["status"],
                    "landed": done[0]["dispatch"]["status"],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        assert ACCOUNT_PATH.resolve().parent != folder
        assert "runtime" not in str(folder)
    finally:
        _restore_log_dir(saved, handlers)


def test_events_grouped_and_goals() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-plan-events-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    try:
        now = time.time()
        raw = {
            "player_name": "Ev",
            "planets": {
                PLANET: _planet_raw(
                    now=now,
                    build_queue=[
                        {
                            "id": 3,
                            "name": "Ekstraktor deuteru",
                            "to": 31,
                            "start": now - 10,
                            "end": now + 400,
                            "paid": True,
                        },
                        {
                            "id": 1,
                            "name": "Kopalnia metalu",
                            "to": 32,
                            "start": now + 400,
                            "end": now + 1400,
                            "paid": False,
                        },
                    ],
                )
            },
            "research_queue": [
                {"id": 106, "name": "Technologia szpiegowska", "to": 16, "start": now - 10, "end": now + 200, "paid": True}
            ],
            "research_plan": [{"id": 106, "name": "Technologia szpiegowska", "to": 16, "from": 11}],
            "expedition_state": {"sent": 16, "returned": 3, "next_wave_at": now + 5000},
            "pending_transports": {
                "transports": {
                    "e:1": {
                        "planet_id": PLANET,
                        "metal": 100,
                        "crystal": 50,
                        "deuterium": 0,
                        "eta": now + 700,
                        "label": "Kopalnia metalu 32",
                    }
                },
                "needs_sync": [],
            },
        }
        path = folder / "account.json"
        save_file_atomic(path, raw)
        acc = Account.from_dict(raw)
        trips = []
        for i in range(13):
            trips.append(
                {
                    "is_own": True,
                    "mission_type": 15,
                    "dest_coords": f"3:100:{16}",
                    "return": {"arrival_time": now + 1000 + i * 10},
                    "ret_at": now + 1000 + i * 10,
                }
            )
        rows = build_events(acc, trips=trips, now=now, limit=30)
        (folder / "events.json").write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
        expo = [row for row in rows if row["kind"] == "ekspedycja"]
        returns = [row for row in expo if "wracają" in row["what"] or "wraca" in row["what"]]
        assert len(returns) == 1, expo
        assert "3/16" in returns[0]["what"], returns[0]
        waves = [row for row in expo if "Następna fala" in row["what"]]
        assert waves, expo
        dispatch = [row for row in rows if row["kind"] == "dosył"]
        assert dispatch and dispatch[0]["goal"] == "Kopalnia metalu 32", dispatch
        builds = [row for row in rows if row["kind"] == "budowa"]
        assert builds and builds[0]["goal"], builds
        research = [row for row in rows if row["kind"] == "badanie"]
        assert research, rows
    finally:
        _restore_log_dir(saved, handlers)


def test_sats_from_energy_bar_not_empty_scan() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-plan-sats-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    try:
        raw = {
            "id": "44",
            "name": "004",
            "galaxy": 3,
            "system": 99,
            "position": 8,
            "buildings": {
                "1": 31,
                "2": 34,
                "3": 32,
                "4": 14,
                "12": 0,
                "14": 10,
                "21": 12,
                "22": 10,
                "23": 10,
                "24": 10,
            },
            "resources": {"metal": 6_000_000, "crystal": 5_000_000, "deuterium": 2_000_000, "energy": 72},
            "temperature_max": 55,
            "ships": {"208": 2},
        }
        acc = Account.from_dict(
            {
                "player_name": "Sat",
                "player_class": "discoverer",
                "economy_speed": 8,
                "officers": {
                    "commander": True,
                    "admiral": True,
                    "engineer": True,
                    "geologist": True,
                    "technocrat": True,
                },
                "researches": {"113": 17, "108": 10, "122": 10},
                "planets": {"44": raw},
            }
        )
        planet = acc.planet("44")
        scanned = planet.scanned_sats()
        effective = planet.effective_sats()
        factor = 1.12
        per = math.floor(satellite_energy(55) * factor + 1e-9)
        used = sum(mine_energy(m, planet.level(m)) for m in (1, 2, 3))
        produced_bar = used + 72
        solar = solar_energy(14)
        produced_solar = math.floor(solar * factor + 1e-9)
        report = {
            "scanned": scanned,
            "effective": effective,
            "per": per,
            "used": used,
            "produced_bar": produced_bar,
            "produced_solar": produced_solar,
        }
        (folder / "sats.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        assert scanned == 0, report
        assert effective > 100, report
        used_d33 = used + (mine_energy(3, 33) - mine_energy(3, 32))
        hole = max(0, used_d33 - produced_bar)
        sat_qty = int(math.ceil(hole / float(per))) if hole else 0
        produced_scan = produced_solar
        hole_empty = max(0, used_d33 - produced_scan)
        empty_qty = int(math.ceil(hole_empty / float(per))) if hole_empty else 0
        report["used_d33"] = used_d33
        report["hole"] = hole
        report["sat_qty"] = sat_qty
        report["empty_qty"] = empty_qty
        (folder / "sats.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
        # Ze skanem 0 wychodziło ~823. Z paskiem energii ma być dużo mniej.
        assert sat_qty < 200, report
        assert empty_qty > 700, report
    finally:
        _restore_log_dir(saved, handlers)


def test_004_gap_before_dispatch_merges() -> None:
    """004: przerwa „brak metalu” przed krokiem z paczką ma się scalić z dosyłem."""
    folder = Path(tempfile.mkdtemp(prefix="ogame-plan-004-"))
    saved, handlers = _swap_log_dir(folder / "logs")
    log_path = folder / "plan-004.log"
    try:
        now = 1_800_000_000.0
        acc = _account(_planet_raw(now=now, name="004"))
        planet = acc.planet(PLANET)
        schedule = {
            "orders": [
                {
                    "item_id": 3,
                    "name": "Ekstraktor deuteru",
                    "label": "Ekstraktor deuteru 31",
                    "to_level": 31,
                    "start_at": now - 1000,
                    "complete_at": now + 2000,
                    "paid": True,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 0,
                    "queue": "buildings",
                },
                {
                    "item_id": 1,
                    "name": "Kopalnia metalu",
                    "label": "Kopalnia metalu 32",
                    "to_level": 32,
                    "start_at": now + 8000,
                    "complete_at": now + 12000,
                    "metal": 17_300_000,
                    "crystal": 4_300_000,
                    "deuterium": 0,
                    "wait_for": "metal",
                    "queue": "buildings",
                },
            ]
        }
        packs = [
            {
                "planet_id": PLANET,
                "origin": "002 (k)",
                "metal": 10_000_000,
                "crystal": 4_000_000,
                "deuterium": 0,
                "dep_at": now + 3000,
                "arr_at": now + 5000,
                "step": "Kopalnia metalu 32",
                "flying": False,
            }
        ]
        plan = build_plan_list(planet, schedule, packs, account=acc, now=now)
        rows = plan["rows"]
        log_path.write_text(json.dumps(plan, ensure_ascii=False, indent=2), encoding="utf-8")
        gaps = [row for row in rows if row.get("kind") == "gap"]
        merged = [row for row in rows if row.get("kind") == "merged"]
        assert not any(str(row.get("gap_reason") or "") == "brak metalu" for row in gaps), rows
        assert merged, rows
        assert merged[0].get("gap_reason") == "czeka na dosył", merged[0]
        assert "runtime" not in str(folder)
    finally:
        _restore_log_dir(saved, handlers)


if __name__ == "__main__":
    test_plan_list_order_merge_states_impact()
    test_004_gap_before_dispatch_merges()
    test_events_grouped_and_goals()
    test_sats_from_energy_bar_not_empty_scan()
    print("test_plan_list: OK")
