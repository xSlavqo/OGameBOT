"""Lista upcoming w statusie panelu + czyszczenie komunikatu [USER]."""

from __future__ import annotations

import sys
import time
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.game.account.model import Account
from backend.web.status_view import build_upcoming, clean_notice, notice_kind_of

PLANET_A = "11"
PLANET_B = "22"


def _planet(pid: str, pos: int, queue: list | None = None) -> dict:
    return {
        "id": pid,
        "name": f"P{pos}",
        "galaxy": 1,
        "system": 20,
        "position": pos,
        "buildings": {"1": 10, "2": 8, "3": 6},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
        "build_queue": queue or [],
    }


def _account(*, research_end: float = 0, build_end: float = 0, lf_cool: float = 0) -> Account:
    now = time.time()
    queue = []
    if build_end > 0:
        queue = [
            {
                "id": 1,
                "name": "Kopalnia metalu",
                "to": 12,
                "start": now - 30,
                "end": build_end,
                "paid": True,
            }
        ]
    research_queue = []
    if research_end > 0:
        research_queue = [
            {
                "id": 113,
                "name": "Energia",
                "to": 8,
                "start": now - 10,
                "end": research_end,
                "paid": True,
            }
        ]
    acc = Account.from_dict(
        {
            "player_name": "Tester",
            "research_plan": [{"id": 113, "kind": "one", "to": 9}],
            "research_queue": research_queue,
            "planets": {
                PLANET_A: _planet(PLANET_A, 4, queue),
                PLANET_B: _planet(PLANET_B, 8),
            },
            "lf_discovery_state": {"cooldown_until": lf_cool},
        }
    )
    return acc


def _cfg(**kwargs) -> SimpleNamespace:
    base = {
        "dispatch_enabled": False,
        "autobuild_enabled": False,
        "autoresearch_enabled": False,
        "auto_research_enabled": False,
        "expedition_enabled": False,
        "lf_discovery_enabled": False,
    }
    base.update(kwargs)
    return SimpleNamespace(**base)


def test_clean_notice_strips_user_prefix() -> None:
    begin_test_settings()
    assert clean_notice("[USER] Dosył: wysłano 1 paczek") == "Dosył: wysłano 1 paczek"
    assert notice_kind_of("[USER] Dosył: wysłano 1 paczek") == "ok"
    assert notice_kind_of("Dosył: wysłano 1 paczek", "ok") == "ok"
    assert notice_kind_of("kolejka pełna", "warn") == "warn"
    assert notice_kind_of("wątek bota padł", "error") == "error"


def test_upcoming_sorts_and_caps() -> None:
    begin_test_settings()
    now = 1_700_000_000.0
    acc = _account(research_end=now + 400, build_end=now + 90, lf_cool=now + 50)
    rows = build_upcoming(
        acc,
        now=now,
        trips=[
            {
                "is_own": True,
                "mission_type": 15,
                "dest_coords": "1:20:16",
                "active_eta_s": 200,
                "return": {"arrival_time": now + 200},
            }
        ],
        dispatch_rows=[
            {
                "is_hub": False,
                "send_at": now + 30,
                "pack_kind": "research",
                "position": 4,
                "name": "P4",
            }
        ],
        expedition_timer={"phase": "flying", "next_at": None},
        settings_obj=_cfg(
            dispatch_enabled=True,
            autobuild_enabled=True,
            autoresearch_enabled=True,
            expedition_enabled=True,
            lf_discovery_enabled=True,
        ),
        limit=5,
    )
    kinds = [row["kind"] for row in rows]
    assert kinds == ["dispatch", "lf", "build", "expo", "research"], kinds
    assert rows[0]["label"] == "Dosył (badania)"
    assert rows[0]["detail"] == "004"
    assert rows[0]["eta_s"] == 30
    assert rows[2]["detail"].startswith("Kopalnia metalu 12")
    assert rows[3]["detail"].startswith("powrót")
    assert len(rows) <= 5


def test_upcoming_skips_disabled_sources() -> None:
    begin_test_settings()
    now = time.time()
    acc = _account(research_end=now + 120, build_end=now + 80, lf_cool=now + 40)
    rows = build_upcoming(
        acc,
        now=now,
        trips=[],
        dispatch_rows=[
            {"is_hub": False, "send_at": now + 10, "pack_kind": "build", "position": 3}
        ],
        expedition_timer={"phase": "resend_pause", "next_at": now + 15},
        settings_obj=_cfg(),
    )
    assert rows == []


def test_upcoming_limit_five() -> None:
    begin_test_settings()
    now = time.time()
    acc = _account(research_end=now + 500, build_end=now + 100, lf_cool=now + 70)
    rows = build_upcoming(
        acc,
        now=now,
        trips=[
            {
                "is_own": True,
                "mission_type": 15,
                "dest_coords": "1:2:16",
                "return": {"arrival_time": now + 300},
                "active_eta_s": 300,
            }
        ],
        dispatch_rows=[
            {"send_at": now + 20, "pack_kind": "build", "position": 8, "is_hub": False}
        ],
        expedition_timer={"phase": "flying", "next_at": None},
        settings_obj=_cfg(
            dispatch_enabled=True,
            autobuild_enabled=True,
            autoresearch_enabled=True,
            expedition_enabled=True,
            lf_discovery_enabled=True,
        ),
        limit=3,
    )
    assert len(rows) == 3
    etas = [row["eta_s"] for row in rows]
    assert etas == sorted(etas)


def main() -> None:
    test_clean_notice_strips_user_prefix()
    test_upcoming_sorts_and_caps()
    test_upcoming_skips_disabled_sources()
    test_upcoming_limit_five()
    print("OK: upcoming sort/limit, wyłączone źródła, czyszczenie [USER]")


if __name__ == "__main__":
    main()
