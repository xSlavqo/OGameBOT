"""Grupy dosyłu i kolejność: badania > goni > zwykła, need_at, bez przewagi po braku puli."""

from __future__ import annotations

import sys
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
from backend.bot.game.account.hub_queue import apply_queue
from backend.bot.game.account.model import Account

HUB = "hub"
LAB = "lab"
CATCH = "goni"
PLAIN = "zwykla"
PLAIN2 = "zwykla2"


def _planet(pid: str, name: str, *, metal_h: int, crystal: int = 18) -> dict:
    now = time.time()
    metal_lvl = 30 if metal_h > 200_000 else 10
    return {
        "id": pid,
        "name": name,
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "buildings": {
            "1": metal_lvl,
            "2": crystal,
            "3": 16,
            "4": 20,
            "12": 8,
            "14": 10,
            "21": 8,
            "22": 10,
            "31": 12 if pid == LAB else 1,
        },
        "ships": {"203": 80} if pid == HUB else {"212": 10},
        "resources": {"metal": 1_000_000, "crystal": 1_000_000, "deuterium": 1_000_000, "energy": 200},
        "temperature_max": 25,
        "resources_at": now,
        "bar_at": now,
        "build_goals": [],
    }


def _account() -> Account:
    now = time.time()
    body = {
        "player_name": "Tester",
        "planets": {
            HUB: _planet(HUB, "Hub", metal_h=400_000),
            LAB: _planet(LAB, "Lab", metal_h=400_000),
            CATCH: _planet(CATCH, "Goni", metal_h=50_000),
            PLAIN: _planet(PLAIN, "Zwykla", metal_h=400_000),
            PLAIN2: _planet(PLAIN2, "Zwykla2", metal_h=400_000),
        },
        "moons": {
            HUB: {
                "id": HUB,
                "planet_id": HUB,
                "name": "Hub",
                "coords": "1:1:1",
                "metal": 50_000_000,
                "crystal": 50_000_000,
                "deuterium": 50_000_000,
                "ships": {"202": 5000, "203": 5000},
                "scanned_at": now,
                "ships_at": now,
            }
        },
        "active_hub_id": HUB,
    }
    return Account.from_dict(body)


def _hub():
    return type("Hub", (), {"id": HUB, "is_moon": True, "planet_id": HUB, "name": "Hub (k)", "flying": False})()


def _row(pid: str, name: str, *, metal: int, kind: str = "build", need_at: float = 0, send_at: float = 0, later: bool = False) -> dict:
    now = time.time()
    return {
        "planet_id": pid,
        "name": name,
        "is_hub": False,
        "pack_kind": kind,
        "purpose": "research" if kind == "research" else "",
        "can_send": not later,
        "skip_code": "za_wczesnie" if later else "",
        "skip": "za_wczesnie" if later else "",
        "send_at": send_at or (now + 3600 if later else now),
        "need_at": need_at or (now + 7200 if later else now),
        "eta_s": 600,
        "metal": metal,
        "crystal": 0,
        "deuterium": 0,
        "orders": [{"item_id": 1, "to_level": 11, "metal": metal, "crystal": 0, "deuterium": 0}],
        "n": 1,
        "queue_running": later,
        "remain_s": 7200 if later else 0,
    }


def test_research_beats_catch_beats_plain() -> None:
    begin_test_settings()
    settings.research_hub_enabled = True
    settings.research_lab_planet_id = LAB
    acc = _account()
    hub = _hub()
    hub.metal = 25_000_000
    acc.moon(HUB).metal = 2_500_000
    acc.moon(HUB).crystal = 2_500_000
    acc.moon(HUB).deuterium = 2_500_000
    lab_build = _row(LAB, "Lab", metal=500_000, kind="build")
    rows = [
        _row(PLAIN, "Zwykla", metal=1_000_000),
        _row(CATCH, "Goni", metal=1_000_000),
        _row(LAB, "Lab", metal=1_000_000, kind="research"),
        lab_build,
    ]
    apply_queue(acc, rows, hub)
    by_id = {str(row["planet_id"]): row for row in rows if str(row.get("pack_kind") or "") != "build" or str(row["planet_id"]) != LAB}
    assert lab_build["priority"] != "pilne", lab_build
    assert by_id[LAB]["priority"] == "pilne", by_id[LAB]
    assert by_id[CATCH]["priority"] == "wysokie", by_id[CATCH]
    assert by_id[PLAIN]["priority"] == "sredni", by_id[PLAIN]
    assert by_id[LAB]["can_send"] is True, by_id[LAB]
    assert by_id[CATCH]["can_send"] is True, by_id[CATCH]
    assert str(by_id[PLAIN].get("skip_code") or "") == "pula", by_id[PLAIN]
    assert int(by_id[LAB].get("group") or 0) == 1
    assert int(by_id[CATCH].get("group") or 0) == 1
    assert int(by_id[PLAIN].get("group") or 0) == 2


def test_low_priority_gets_no_hub_when_pool_short() -> None:
    begin_test_settings()
    settings.research_hub_enabled = True
    settings.research_lab_planet_id = LAB
    acc = _account()
    acc.moon(HUB).metal = 1_200_000
    rows = [
        _row(PLAIN, "Zwykla", metal=1_000_000),
        _row(LAB, "Lab", metal=1_000_000, kind="research"),
    ]
    apply_queue(acc, rows, _hub())
    by_id = {str(row["planet_id"]): row for row in rows}
    assert by_id[LAB]["can_send"] is True, by_id[LAB]
    assert str(by_id[PLAIN].get("skip_code") or "") == "pula", by_id[PLAIN]


def test_pula_gives_no_advantage_next_window() -> None:
    begin_test_settings()
    acc = _account()
    acc.moon(HUB).metal = 1_200_000
    now = time.time()
    first = [
        _row(PLAIN, "Aaa", metal=1_000_000, need_at=now + 10),
        _row(PLAIN2, "Bbb", metal=1_000_000, need_at=now + 20),
    ]
    apply_queue(acc, first, _hub())
    by_first = {str(row["planet_id"]): row for row in first}
    assert by_first[PLAIN]["can_send"] is True
    assert str(by_first[PLAIN2].get("skip_code") or "") == "pula"

    second = [
        _row(PLAIN, "Aaa", metal=1_000_000, need_at=now + 30),
        _row(PLAIN2, "Bbb", metal=1_000_000, need_at=now + 5),
    ]
    apply_queue(acc, second, _hub())
    by_second = {str(row["planet_id"]): row for row in second}
    assert by_second[PLAIN2]["can_send"] is True, by_second[PLAIN2]
    assert str(by_second[PLAIN].get("skip_code") or "") == "pula", by_second[PLAIN]


def test_group3_sorts_by_priority_then_need_at() -> None:
    begin_test_settings()
    settings.research_hub_enabled = True
    settings.research_lab_planet_id = LAB
    acc = _account()
    now = time.time()
    rows = [
        _row(PLAIN, "Zwykla", metal=100_000, need_at=now + 1000, send_at=now + 400, later=True),
        _row(CATCH, "Goni", metal=100_000, need_at=now + 3000, send_at=now + 800, later=True),
        _row(LAB, "Lab", metal=100_000, kind="research", need_at=now + 5000, send_at=now + 900, later=True),
        _row(PLAIN2, "Zwykla2", metal=100_000, need_at=now + 500, send_at=now + 200, later=True),
    ]
    apply_queue(acc, rows, _hub())
    ordered = sorted(rows, key=lambda row: (int(row.get("group") or 0), {"pilne": 0, "wysokie": 1, "sredni": 2}.get(str(row.get("priority") or ""), 9), float(row.get("need_at") or 0)))
    names = [str(row.get("name") or "") for row in ordered]
    assert names == ["Lab", "Goni", "Zwykla2", "Zwykla"], names
    for row in rows:
        assert str(row.get("skip_code") or "") == "za_wczesnie", row
        assert int(row.get("group") or 0) == 3, row


def main() -> None:
    test_research_beats_catch_beats_plain()
    test_low_priority_gets_no_hub_when_pool_short()
    test_pula_gives_no_advantage_next_window()
    test_group3_sorts_by_priority_then_need_at()
    print("OK: grupy dosyłu, priorytet linii, need_at, brak przewagi po braku puli")


if __name__ == "__main__":
    main()
