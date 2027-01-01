"""Autobadanie 3:2:1, limity, MSBN, sufit czasu, pierwszeństwo Labu."""

from __future__ import annotations

import json
import socket
import sys
import tempfile
import threading
import time
import urllib.request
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
from backend.bot.game.account.locks import research_blocked_until
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.account.research_auto import tick_autoresearch
from backend.bot.game.account.dispatch import dispatch_board
from backend.bot.game.account.research_plan import (
    auto_status,
    cost_321,
    default_auto_levels,
    job_cost,
    msbn_auto_cap,
    need_now,
    pick_auto_job,
    plan_view,
)
from backend.bot.game.calc.costs import research_time_s
from backend.bot.game.fleet_watch import store as fleet_store

LAB = 31
HUB_ID = "hub-1"
LAB_PID = "lab-1"
COL_ID = "col-2"
_SETTING_KEYS = (
    "auto_research_enabled",
    "auto_research_max_hours",
    "auto_research_max_levels",
    "autoresearch_enabled",
    "dispatch_enabled",
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "research_lab_planet_id",
    "research_hub_enabled",
    "autobuild_enabled",
    "autobuild_paused_planets",
    "dispatch_paused_planets",
)


def _planet(
    pid: str,
    *,
    name: str,
    galaxy: int = 1,
    system: int = 2,
    position: int = 8,
    lab: int = 10,
    metal: int = 50_000_000,
    crystal: int = 50_000_000,
    deuterium: int = 20_000_000,
    energy: int = 400,
    goals: list | None = None,
    queue: list | None = None,
) -> dict:
    now = time.time()
    return {
        "id": pid,
        "name": name,
        "galaxy": galaxy,
        "system": system,
        "position": position,
        "buildings": {
            "1": 12,
            "2": 10,
            "3": 8,
            "4": 14,
            "12": 4,
            "14": 8,
            "15": 2,
            "21": 6,
            "22": 10,
            "23": 10,
            "24": 10,
            "31": lab,
        },
        "ships": {"203": 40, "212": 10},
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "energy": energy,
        },
        "temperature_max": 30,
        "resources_at": now,
        "supplies_scanned": True,
        "facilities_scanned": True,
        "build_goals": goals or [],
        "build_queue": queue or [],
        "ship_queue": [],
    }


def _account(
    planets: dict,
    *,
    researches: dict | None = None,
    research_plan: list | None = None,
    research_queue: list | None = None,
) -> Account:
    return Account.from_dict(
        {
            "player_name": "Auto",
            "economy_speed": 1,
            "universe": {"research_speed": 1},
            "researches": researches or {},
            "research_plan": research_plan or [],
            "research_queue": research_queue or [],
            "planets": planets,
            "pending_transports": {"transports": {}, "needs_sync": []},
        }
    )


def _save_settings() -> dict:
    snap = {}
    for key in _SETTING_KEYS:
        snap[key] = getattr(settings, key)
    return snap


def _restore_settings(snap: dict) -> None:
    for key, value in snap.items():
        setattr(settings, key, value)


def _use_temp(account: Account) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-auto-research-"))
    path = folder / "account.json"
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


def _only_levels(**caps: int) -> dict[str, int]:
    rows = {str(k): 0 for k in default_auto_levels()}
    for key, value in caps.items():
        rows[str(key)] = int(value)
    return rows


def test_sort_by_321_beats_faster_deuterium() -> None:
    """Szpieg jest tańszy w 3:2:1, komputer szybszy (czas ignoruje deuter)."""
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = _only_levels(**{"106": 16, "108": 99})
    acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=8)},
        researches={"106": 0, "108": 0, "113": 2},
    )
    spy = {"id": 106, "kind": "one", "from": 0, "to": 1, "name": "spy"}
    comp = {"id": 108, "kind": "one", "from": 0, "to": 1, "name": "comp"}
    spy_cost = job_cost(acc, spy)
    comp_cost = job_cost(acc, comp)
    spy_321 = cost_321(spy_cost)
    comp_321 = cost_321(comp_cost)
    spy_t = research_time_s(106, 0, 1, lab=8, research_speed=1)
    comp_t = research_time_s(108, 0, 1, lab=8, research_speed=1)
    assert spy_321 < comp_321, (spy_321, comp_321, spy_cost, comp_cost)
    assert spy_t > comp_t, (spy_t, comp_t)
    job = pick_auto_job(acc)
    assert job is not None, job
    assert int(job["id"]) == 106, job


def test_default_caps_drives_laser_ion_energy_graviton() -> None:
    begin_test_settings()
    caps = default_auto_levels()
    assert caps["115"] == 0 and caps["117"] == 0 and caps["118"] == 0, caps
    assert caps["120"] == 12, caps
    assert caps["121"] == 5, caps
    assert caps["113"] == 18, caps
    assert caps["199"] == 0, caps
    assert "123" not in caps, caps

    settings.auto_research_enabled = True
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = dict(caps)
    acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=12, energy=400_000)},
        researches={
            "113": 18,
            "120": 12,
            "121": 5,
            "115": 0,
            "117": 0,
            "118": 0,
            "199": 0,
            "114": 8,
            "110": 5,
        },
    )
    job = pick_auto_job(acc)
    assert job is not None, "przy lab 12 powinien być jakiś kandydat poza wyłączonymi"
    assert int(job["id"]) not in (115, 117, 118, 199, 120, 121, 113), job


def test_msbn_cap_is_planets_minus_one() -> None:
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.auto_research_max_hours = 0
    settings.auto_research_max_levels = _only_levels(**{"123": 99})
    two = _account(
        {
            LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
            COL_ID: _planet(COL_ID, name="Kol", lab=8, position=9),
        },
        researches={"123": 1, "108": 8, "114": 8},
    )
    assert msbn_auto_cap(two) == 1
    assert pick_auto_job(two) is None

    three = _account(
        {
            LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
            COL_ID: _planet(COL_ID, name="Kol", lab=8, position=9),
            "col-3": _planet("col-3", name="Kol3", lab=7, position=10),
        },
        researches={"123": 1, "108": 8, "114": 8},
    )
    assert msbn_auto_cap(three) == 2
    job = pick_auto_job(three)
    assert job is not None and int(job["id"]) == 123, job
    assert int(job["to"]) == 2, job

    # Wpis 123 w ustawieniach nic nie zmienia — limit to zawsze planety − 1.
    settings.auto_research_max_levels = _only_levels(**{"123": 0})
    assert msbn_auto_cap(three) == 2
    job0 = pick_auto_job(three)
    assert job0 is not None and int(job0["id"]) == 123, job0


def test_max_hours_ceiling() -> None:
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.auto_research_max_levels = _only_levels(**{"111": 18})
    acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=4)},
        researches={"111": 0},
    )
    job_probe = {"id": 111, "kind": "one", "from": 0, "to": 1, "name": "armour"}
    seconds = int(job_cost(acc, job_probe)["seconds"])
    hours = seconds / 3600.0
    settings.auto_research_max_hours = max(0.0001, hours * 0.5)
    assert pick_auto_job(acc) is None
    settings.auto_research_max_hours = 0
    job = pick_auto_job(acc)
    assert job is not None and int(job["id"]) == 111, job
    settings.auto_research_max_hours = hours + 0.01
    job2 = pick_auto_job(acc)
    assert job2 is not None and int(job2["id"]) == 111, job2


def _lab_dispatch_row(account: Account) -> dict:
    painted = plan_account(account)
    dispatch = painted.get("dispatch") or {}
    return dict(dispatch.get(LAB_PID) or {})


def _research_send_held(row: dict) -> bool:
    purpose = str(row.get("purpose") or "")
    send = int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)
    if purpose == "research" and send > 0 and bool(row.get("can_send")):
        return False
    if int(row.get("research_metal") or 0) or int(row.get("research_crystal") or 0) or int(
        row.get("research_deuterium") or 0
    ):
        if purpose == "research" and send > 0:
            return False
    return True


def test_lab_priority_holds_research_and_dispatch() -> None:
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.autoresearch_enabled = False
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = _only_levels(**{"111": 18})
    settings.dispatch_enabled = True
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB_ID
    settings.research_lab_planet_id = LAB_PID
    settings.research_hub_enabled = True
    settings.autobuild_enabled = False

    now = time.time()
    planets = {
        HUB_ID: _planet(HUB_ID, name="Hub", lab=8, position=7),
        LAB_PID: _planet(
            LAB_PID,
            name="Lab",
            lab=8,
            position=8,
            metal=0,
            crystal=0,
            deuterium=0,
        ),
        COL_ID: _planet(
            COL_ID,
            name="Kol",
            lab=6,
            position=9,
            goals=[{"id": LAB, "to": 8}],
        ),
    }
    acc = _account(planets, researches={"111": 0})
    _use_temp(acc)
    live = store.load_account()

    until, why = research_blocked_until(live, now)
    # Budowa OFF: cel Lab 31 nie trzyma badań — i tak nikt tego labu nie zbuduje.
    assert why != "laby_w_planie", (until, why)
    assert need_now(live) is not None

    settings.autobuild_enabled = True
    until_on, why_on = research_blocked_until(live, now)
    assert until_on > now, (until_on, why_on)
    assert why_on == "laby_w_planie", why_on
    assert need_now(live) is None
    status = auto_status(live)
    assert status.get("wait") == "czeka na Laby w planie", status
    out = tick_autoresearch(None)
    assert out.get("reason") == "laby_w_planie", out
    row = _lab_dispatch_row(live)
    assert _research_send_held(row), row
    settings.autobuild_enabled = False

    def _queue_lab(account) -> None:
        planet = account.planet(COL_ID)
        planet.build_goals = []
        planet.build_queue = [
            {
                "id": LAB,
                "name": "Laboratorium badawcze",
                "to": 7,
                "start": now,
                "end": now + 1800,
                "paid": True,
            }
        ]

    store.mutate_account(_queue_lab)
    live = store.load_account()
    until_q, why_q = research_blocked_until(live, now)
    assert until_q > now, (until_q, why_q)
    assert need_now(live) is None
    out_q = tick_autoresearch(None)
    assert out_q.get("reason") in ("lab_building", "laby_w_planie"), out_q
    row_q = _lab_dispatch_row(live)
    assert _research_send_held(row_q), row_q

    def _clear_lab(account) -> None:
        planet = account.planet(COL_ID)
        planet.build_goals = []
        planet.build_queue = []

    store.mutate_account(_clear_lab)
    live = store.load_account()
    assert need_now(live) is not None
    out_ok = tick_autoresearch(None)
    assert out_ok.get("reason") not in ("lab_building", "laby_w_planie"), out_ok
    row_ok = _lab_dispatch_row(live)
    follow_ok = row_ok.get("followup") if isinstance(row_ok.get("followup"), dict) else {}
    research_ok = row_ok if str(row_ok.get("pack_kind") or "") in ("research", "both") else follow_ok
    send_ok = (
        int(research_ok.get("metal") or 0)
        + int(research_ok.get("crystal") or 0)
        + int(research_ok.get("deuterium") or 0)
    )
    assert str(row_ok.get("research_label") or research_ok.get("research_label") or ""), row_ok
    lack = (
        int(row_ok.get("research_metal") or 0) > int(row_ok.get("local_metal") or 0)
        or int(row_ok.get("research_crystal") or 0) > int(row_ok.get("local_crystal") or 0)
        or int(row_ok.get("research_deuterium") or 0) > int(row_ok.get("local_deuterium") or 0)
    )
    if lack:
        assert str(research_ok.get("purpose") or "") == "research", research_ok
        assert send_ok > 0, research_ok


def test_auto_job_skips_running_queue() -> None:
    """Gdy badanie już leci, automat bierze następny klik — nie to samo +1."""
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.autoresearch_enabled = False
    settings.auto_research_max_hours = 0
    settings.auto_research_max_levels = _only_levels(**{"111": 18})
    now = time.time()
    acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=10)},
        researches={"111": 0},
        research_queue=[
            {
                "id": 111,
                "name": "Opancerzenie",
                "to": 1,
                "start": now,
                "end": now + 600,
                "paid": True,
            }
        ],
    )
    job = pick_auto_job(acc)
    assert job is not None, job
    assert int(job["id"]) == 111, job
    assert int(job["from"]) == 1, job
    assert int(job["to"]) == 2, job


def test_lab_research_dispatch_before_build() -> None:
    """Lab z budową i badaniem: dosył na badania nie czeka na koniec budowy."""
    begin_test_settings()
    settings.auto_research_enabled = False
    settings.autoresearch_enabled = True
    settings.dispatch_enabled = True
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB_ID
    settings.research_lab_planet_id = LAB_PID
    settings.research_hub_enabled = True
    settings.autobuild_enabled = True
    settings.autobuild_paused_planets = []
    settings.dispatch_paused_planets = []

    now = time.time()
    planets = {
        HUB_ID: _planet(HUB_ID, name="Hub", lab=8, position=7),
        LAB_PID: _planet(
            LAB_PID,
            name="004",
            lab=10,
            position=8,
            metal=2_000_000,
            crystal=2_000_000,
            deuterium=0,
            queue=[
                {
                    "id": 2,
                    "name": "Kopalnia kryształu",
                    "to": 11,
                    "start": now,
                    "end": now + 7200,
                    "paid": True,
                }
            ],
        ),
    }
    acc = _account(
        planets,
        researches={"113": 10},
        research_plan=[{"id": 113, "kind": "one", "to": 12}],
        research_queue=[
            {
                "id": 113,
                "name": "Technologia energetyczna",
                "to": 11,
                "start": now,
                "end": now + 1800,
                "paid": True,
            }
        ],
    )
    _use_temp(acc)
    live = store.load_account()
    painted = plan_account(live, now=now)
    row = dict((painted.get("dispatch") or {}).get(LAB_PID) or {})
    assert str(row.get("research_label") or ""), row
    assert "12" in str(row.get("research_label") or ""), row
    assert int(row.get("research_deuterium") or 0) > 0, row
    kind = str(row.get("pack_kind") or "")
    follow = row.get("followup") if isinstance(row.get("followup"), dict) else {}
    research_row = row if kind in ("research", "both") else follow
    build_row = follow if kind == "research" else row
    assert str(research_row.get("pack_kind") or "") in ("research", "both"), (row, follow)
    send_at = float(research_row.get("send_at") or 0)
    eta_s = float(research_row.get("eta_s") or row.get("eta_s") or 0)
    remain_r = 1800.0
    remain_b = 7200.0
    # Okno wczesnego przylotu: dispatch_early_arrival_max_s (domyślnie 300 s).
    early_s = 300
    research_wait = max(0.0, remain_r - eta_s - early_s)
    build_wait = max(0.0, remain_b - eta_s - early_s)
    expect = now + research_wait
    # Start wg badania (od razu, gdy lot dłuższy niż resztka badania), nie wg końca budowy.
    assert abs(send_at - expect) < 8 or (research_wait <= 1 and send_at <= now + 5), (
        send_at,
        expect,
        eta_s,
        research_row,
    )
    if build_wait > research_wait + 60:
        assert send_at < now + build_wait - 30, (send_at, build_wait, research_row)
    if build_row and str(build_row.get("pack_kind") or "") == "build":
        build_at = float(build_row.get("send_at") or 0)
        if build_at > 0:
            assert build_at > send_at + 60, (build_at, send_at, build_row)

    board = dispatch_board(live, [], painted)
    labels = [
        str(item.get("research_label") or "")
        for item in (board.get("rows") or [])
        if str(item.get("planet_id") or "") == LAB_PID
    ]
    assert any(labels), board.get("rows")
    kinds = [
        str(item.get("pack_kind") or "")
        for item in (board.get("rows") or [])
        if str(item.get("planet_id") or "") == LAB_PID
    ]
    assert "research" in kinds or "both" in kinds, kinds


def test_preview_blocking_labs_and_candidates() -> None:
    """Podgląd: Laby, labs_done_at, Top 5 i łańcuch czasów — także przy blokadzie."""
    begin_test_settings()
    settings.auto_research_enabled = True
    settings.autoresearch_enabled = False
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = _only_levels(
        **{"106": 16, "108": 99, "109": 18, "110": 18, "111": 18, "113": 12}
    )
    settings.research_lab_planet_id = LAB_PID
    settings.autobuild_enabled = True

    now = time.time()
    idle = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=10)},
        researches={"106": 0, "108": 1, "113": 4},
    )
    idle_view = plan_view(idle)
    idle_auto = idle_view.get("auto") or {}
    assert idle_auto.get("blocking_labs") == [], idle_auto.get("blocking_labs")
    assert idle_auto.get("labs_done_at") is None, idle_auto.get("labs_done_at")
    cands = idle_auto.get("candidates") or []
    assert 1 <= len(cands) <= 5, cands
    assert len(cands) == 5, cands
    first = pick_auto_job(idle)
    assert first is not None
    assert int(cands[0]["id"]) == int(first["id"]), (cands[0], first)
    for i, row in enumerate(cands):
        for key in (
            "id",
            "name",
            "from_level",
            "to_level",
            "metal",
            "crystal",
            "deuterium",
            "cost_321",
            "seconds",
            "est_start",
            "est_end",
        ):
            assert key in row, (key, row)
        assert int(row["to_level"]) == int(row["from_level"]) + 1, row
        assert abs(float(row["est_end"]) - (float(row["est_start"]) + int(row["seconds"]))) < 1e-6, row
        if i:
            assert float(row["est_start"]) + 1e-6 >= float(cands[i - 1]["est_end"]), (cands[i - 1], row)
        else:
            assert float(row["est_start"]) + 1e-6 >= now, row

    settings.auto_research_max_levels = _only_levels(**{"123": 99})
    two = _account(
        {
            LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
            COL_ID: _planet(COL_ID, name="Kol", lab=8, position=9),
        },
        researches={"123": 1, "108": 8, "114": 8},
    )
    two_cands = (plan_view(two).get("auto") or {}).get("candidates") or []
    assert all(int(row["id"]) != 123 for row in two_cands), two_cands

    settings.auto_research_max_levels = _only_levels(**{"111": 18})
    slow = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=4)},
        researches={"111": 0},
    )
    probe = {"id": 111, "kind": "one", "from": 0, "to": 1, "name": "armour"}
    hours = int(job_cost(slow, probe)["seconds"]) / 3600.0
    settings.auto_research_max_hours = max(0.0001, hours * 0.5)
    slow_cands = (plan_view(slow).get("auto") or {}).get("candidates") or []
    assert slow_cands == [], slow_cands
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = _only_levels(
        **{"106": 16, "108": 99, "109": 18, "110": 18, "111": 18, "113": 12}
    )

    queued_end = now + 1800
    blocked_q = _account(
        {
            LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
            COL_ID: _planet(
                COL_ID,
                name="002",
                lab=7,
                position=9,
                queue=[
                    {
                        "id": LAB,
                        "name": "Laboratorium badawcze",
                        "to": 8,
                        "start": now,
                        "end": queued_end,
                        "paid": True,
                    }
                ],
            ),
        },
        researches={"106": 0, "108": 1, "113": 4},
    )
    q_view = plan_view(blocked_q)
    q_auto = q_view.get("auto") or {}
    q_labs = q_auto.get("blocking_labs") or []
    assert len(q_labs) == 1, q_labs
    assert q_labs[0]["planet_id"] == COL_ID, q_labs[0]
    assert q_labs[0]["in_queue"] is True, q_labs[0]
    assert int(q_labs[0]["current_level"]) == 7, q_labs[0]
    assert int(q_labs[0]["target_level"]) >= 8, q_labs[0]
    assert float(q_labs[0]["est_done_at"]) + 1e-6 >= queued_end, q_labs[0]
    assert abs(float(q_auto.get("labs_done_at")) - float(q_labs[0]["est_done_at"])) < 1e-6
    q_cands = q_auto.get("candidates") or []
    assert len(q_cands) == 5, q_cands
    assert q_auto.get("next") is None, q_auto
    assert float(q_cands[0]["est_start"]) + 1e-6 >= float(q_auto["labs_done_at"]), (
        q_cands[0],
        q_auto["labs_done_at"],
    )
    assert need_now(blocked_q) is None

    goal_end_planets = {
        LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
        COL_ID: _planet(
            COL_ID,
            name="004",
            lab=6,
            position=9,
            goals=[{"id": LAB, "to": 8}],
        ),
        "col-3": _planet(
            "col-3",
            name="005",
            lab=6,
            position=10,
            goals=[{"id": LAB, "to": 8}],
        ),
    }
    blocked_g = _account(goal_end_planets, researches={"106": 0, "108": 1, "113": 4})
    g_view = plan_view(blocked_g)
    g_auto = g_view.get("auto") or {}
    g_labs = g_auto.get("blocking_labs") or []
    assert len(g_labs) == 2, g_labs
    assert all(row.get("in_queue") is False for row in g_labs), g_labs
    assert all(row.get("est_done_at") for row in g_labs), g_labs
    g_done = max(float(row["est_done_at"]) for row in g_labs)
    assert abs(float(g_auto.get("labs_done_at")) - g_done) < 1e-6, (g_auto.get("labs_done_at"), g_done)
    g_cands = g_auto.get("candidates") or []
    assert len(g_cands) == 5, g_cands
    assert float(g_cands[0]["est_start"]) + 1e-6 >= float(g_auto["labs_done_at"]), (
        g_cands[0],
        g_auto["labs_done_at"],
    )
    for i, row in enumerate(g_cands):
        if i:
            assert abs(float(row["est_start"]) - float(g_cands[i - 1]["est_end"])) < 1e-6, (
                g_cands[i - 1],
                row,
            )

    plan_acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=10)},
        researches={"111": 0, "109": 0, "106": 0, "108": 1, "113": 4},
        research_plan=[
            {"id": 111, "kind": "one", "to": 1, "from": 0, "name": "Opancerzenie"},
            {"id": 109, "kind": "one", "to": 1, "from": 0, "name": "Technologia bojowa"},
        ],
    )
    p_view = plan_view(plan_acc)
    p_rows = p_view.get("plan") or []
    assert len(p_rows) == 2, p_rows
    assert float(p_rows[0]["est_end"]) == float(p_rows[0]["est_start"]) + int(p_rows[0]["seconds"])
    assert abs(float(p_rows[1]["est_start"]) - float(p_rows[0]["est_end"])) < 1e-6, p_rows
    p_cands = (p_view.get("auto") or {}).get("candidates") or []
    assert p_cands, p_cands
    assert abs(float(p_cands[0]["est_start"]) - float(p_rows[-1]["est_end"])) < 1e-6, (
        p_rows[-1],
        p_cands[0],
    )

    busy_end = now + 900
    busy = _account(
        {
            LAB_PID: _planet(LAB_PID, name="Lab", lab=10),
            COL_ID: _planet(
                COL_ID,
                name="002",
                lab=7,
                position=9,
                goals=[{"id": LAB, "to": 8}],
            ),
        },
        researches={"111": 0, "106": 0, "108": 1, "113": 4},
        research_plan=[{"id": 111, "kind": "one", "to": 1, "from": 0, "name": "Opancerzenie"}],
        research_queue=[
            {
                "id": 111,
                "name": "Opancerzenie",
                "to": 1,
                "start": now - 30,
                "end": busy_end,
                "paid": True,
            }
        ],
    )
    b_view = plan_view(busy)
    b_auto = b_view.get("auto") or {}
    b_plan = b_view.get("plan") or []
    assert b_plan and b_plan[0].get("started") is True, b_plan
    assert abs(float(b_plan[0]["est_end"]) - busy_end) < 1.0, b_plan[0]
    b_cands = b_auto.get("candidates") or []
    assert b_cands, b_cands
    start_need = max(busy_end, float(b_auto.get("labs_done_at") or 0))
    assert float(b_cands[0]["est_start"]) + 1e-6 >= start_need, (b_cands[0], start_need)


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_web_panel_starts_on_free_port() -> None:
    begin_test_settings()
    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="auto-research-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=5) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        assert "alive" in status
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/settings", timeout=5) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        values = payload.get("values") or {}
        assert "auto_research_enabled" in values
        assert "auto_research_max_hours" in values
        assert "auto_research_max_levels" in values
        assert "123" not in (values.get("auto_research_max_levels") or {})
        assert "msbn_cap" in values
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
        assert "Dobór 3:2:1" in html
        assert "Limity poziomów (3:2:1)" in html
        assert "Max h" in html
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_research_queue_drops_duplicate_scan() -> None:
    begin_test_settings()
    from backend.bot.game.account.research import apply_research_scan

    now = time.time()
    dup = {
        "id": 106,
        "name": "Technologia szpiegowska",
        "to": 11,
        "start": now - 30,
        "end": now + 600,
        "paid": True,
    }
    loaded = Account.from_dict({"research_queue": [dup, dict(dup)]})
    assert len(loaded.research_queue) == 1, loaded.research_queue
    acc = _account({LAB_PID: _planet(LAB_PID, name="Lab", lab=10)})
    apply_research_scan(
        acc,
        {
            "researches": {"106": 10},
            "queue": [
                {"id": 106, "to": 11, "start": now - 30, "end": now + 600},
                {"id": 106, "to": 11, "start": now - 30, "end": now + 600},
            ],
        },
        now=now,
    )
    assert len(acc.research_queue) == 1, acc.research_queue
    assert int(acc.research_queue[0]["id"]) == 106
    assert int(acc.research_queue[0]["to"]) == 11


def test_click_starts_tk16_not_tk17() -> None:
    """Lab wolny, TK=15, surowce na 16: następny klik to 16, nie 17."""
    begin_test_settings()
    settings.autoresearch_enabled = True
    settings.auto_research_enabled = False
    settings.research_lab_planet_id = LAB_PID
    settings.autobuild_enabled = True
    acc = _account(
        {
            LAB_PID: _planet(
                LAB_PID,
                name="Lab",
                lab=18,
                metal=64_900_000,
                crystal=34_900_000,
                deuterium=20_300_000,
            )
        },
        researches={"108": 15},
        research_plan=[
            {"id": 108, "kind": "one", "to": 16, "from": 15, "name": "Technologia komputerowa"},
            {"id": 108, "kind": "one", "to": 17, "from": 16, "name": "Technologia komputerowa"},
        ],
    )
    _use_temp(acc)
    live = store.load_account()
    before_plan = [dict(row) for row in live.research_plan]
    planned = plan_account(live)
    job = (planned.get("research") or {}).get("job") or {}
    assert int(job.get("to") or 0) == 16, planned.get("research")
    assert int(live.research(108)) == 15
    assert [int(row.get("to") or 0) for row in live.research_plan] == [16, 17]
    assert before_plan[0]["to"] == 16
    from backend.bot.game.account.research_plan import job_cost, lab_status

    status = lab_status(live)
    assert int((status.get("job") or {}).get("to") or 0) == 16, status
    cost = job_cost(live, status["job"])
    planet = live.planet(LAB_PID)
    assert int(planet.crystal) >= int(cost["crystal"])
    assert int(planet.deuterium) >= int(cost["deuterium"])
    out = tick_autoresearch(None)
    assert out.get("reason") != "wait_stock", out
    assert int(store.load_account().research(108)) == 15


def test_idle_build_dispatch_does_not_wait_for_lab() -> None:
    """Pusta budowa na labie dostaje paczkę od razu, badanie czeka na swój termin."""
    begin_test_settings()
    settings.auto_research_enabled = False
    settings.autoresearch_enabled = True
    settings.dispatch_enabled = True
    settings.continuous_fs_enabled = True
    settings.continuous_fs_expo_moon_id = HUB_ID
    settings.research_lab_planet_id = LAB_PID
    settings.research_hub_enabled = True
    settings.autobuild_enabled = True
    settings.autobuild_paused_planets = []
    settings.dispatch_paused_planets = []

    now = time.time()
    planets = {
        HUB_ID: _planet(
            HUB_ID,
            name="Hub",
            lab=8,
            position=7,
            metal=500_000_000,
            crystal=500_000_000,
            deuterium=200_000_000,
        ),
        LAB_PID: _planet(
            LAB_PID,
            name="004",
            lab=10,
            position=8,
            metal=1_000,
            crystal=1_000,
            deuterium=0,
        ),
    }
    planets[HUB_ID]["ships"] = {"203": 4000, "212": 10}
    acc = _account(
        planets,
        researches={"113": 10},
        research_plan=[{"id": 113, "kind": "one", "to": 12}],
        research_queue=[
            {
                "id": 113,
                "name": "Technologia energetyczna",
                "to": 11,
                "start": now,
                "end": now + 20000,
                "paid": True,
            }
        ],
    )
    _use_temp(acc)
    live = store.load_account()
    painted = plan_account(live, now=now)
    row = dict((painted.get("dispatch") or {}).get(LAB_PID) or {})
    follow = row.get("followup") if isinstance(row.get("followup"), dict) else {}
    kind = str(row.get("pack_kind") or "")
    build_row = row if kind == "build" else follow
    research_row = row if kind in ("research", "both") else follow
    assert str(build_row.get("pack_kind") or "") == "build", (row, follow)
    assert float(build_row.get("send_at") or 0) <= now + 5, build_row
    assert str(build_row.get("skip_code") or "") != "za_wczesnie", build_row
    assert int(build_row.get("metal") or 0) + int(build_row.get("crystal") or 0) > 0, build_row
    assert str(research_row.get("pack_kind") or "") == "research", (row, follow)
    research_at = float(research_row.get("send_at") or 0)
    assert research_at > now + 3600, (research_at, research_row)
    assert str(row.get("pack_kind") or "") != "both", row


def test_build_does_not_wait_for_research() -> None:
    """Budowa na labie nie stoi, gdy badanie czeka albo już trwa."""
    begin_test_settings()
    settings.autoresearch_enabled = True
    settings.research_lab_planet_id = LAB_PID
    settings.autobuild_enabled = True
    from backend.bot.game.account.locks import building_blocked_until
    from backend.bot.game.account.research_plan import lab_blocks_build, lab_status

    waiting = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=18, crystal=40_000_000, deuterium=20_300_000)},
        researches={"108": 15},
        research_plan=[{"id": 108, "kind": "one", "to": 16, "from": 15}],
    )
    assert lab_blocks_build(waiting, LAB_PID) is False
    assert lab_status(waiting).get("blocked", {}).get(LAB_PID) is False
    until, why = building_blocked_until(waiting, waiting.planet(LAB_PID), 3, time.time())
    assert why == "", (until, why)

    now = time.time()
    busy = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=18)},
        researches={"108": 15},
        research_plan=[{"id": 108, "kind": "one", "to": 16, "from": 15}],
        research_queue=[
            {"id": 108, "name": "Technologia komputerowa", "to": 16, "start": now, "end": now + 600, "paid": True}
        ],
    )
    until_mine, why_mine = building_blocked_until(busy, busy.planet(LAB_PID), 3, now)
    assert why_mine == "", (until_mine, why_mine)
    until_lab, why_lab = building_blocked_until(busy, busy.planet(LAB_PID), LAB, now)
    assert why_lab == "trwa badanie", (until_lab, why_lab)


def test_empty_levels_patch_keeps_caps() -> None:
    """Pusta lista z panelu nie zeruje limitów."""
    begin_test_settings()
    from backend.web.settings_api import apply_settings_patch

    settings.auto_research_max_levels = dict(default_auto_levels())
    before = dict(settings.auto_research_max_levels)
    out = apply_settings_patch({"auto_research_max_levels": {}})
    assert out.get("ok") is False, out
    after = dict(settings.auto_research_max_levels)
    assert after == before, (before, after)
    assert after["106"] == 16, after


def test_one_level_patch_changes_one_key() -> None:
    """Zmiana jednego limitu rusza tylko ten klucz."""
    begin_test_settings()
    from backend.web.settings_api import apply_settings_patch

    settings.auto_research_max_levels = dict(default_auto_levels())
    before = dict(settings.auto_research_max_levels)
    out = apply_settings_patch({"auto_research_max_levels": {"106": 12}})
    assert out.get("ok") is True, out
    after = dict(settings.auto_research_max_levels)
    assert int(after["106"]) == 12, after
    for key, value in before.items():
        if key == "106":
            continue
        assert int(after[key]) == int(value), (key, before, after)
    assert "123" not in after, after


def test_partial_levels_patch_keeps_missing() -> None:
    """Niepełna lista zmienia tylko podane klucze."""
    begin_test_settings()
    from backend.web.settings_api import apply_settings_patch

    settings.auto_research_max_levels = dict(default_auto_levels())
    before = dict(settings.auto_research_max_levels)
    out = apply_settings_patch({"auto_research_max_levels": {"106": 10, "108": 20}})
    assert out.get("ok") is True, out
    after = dict(settings.auto_research_max_levels)
    assert int(after["106"]) == 10, after
    assert int(after["108"]) == 20, after
    assert int(after["113"]) == int(before["113"]), after
    assert int(after["124"]) == int(before["124"]), after


def test_plan_does_not_mutate_account() -> None:
    """Oś i plan konta nie zmieniają poziomów ani kolejek stanu."""
    begin_test_settings()
    settings.autoresearch_enabled = True
    settings.research_lab_planet_id = LAB_PID
    acc = _account(
        {
            LAB_PID: _planet(
                LAB_PID,
                name="Lab",
                lab=18,
                crystal=34_900_000,
                deuterium=20_300_000,
                goals=[{"id": 3, "to": 32}],
            )
        },
        researches={"108": 15, "113": 17},
        research_plan=[
            {"id": 108, "kind": "one", "to": 16, "from": 15},
            {"id": 108, "kind": "one", "to": 17, "from": 16},
        ],
    )
    planet = acc.planet(LAB_PID)
    planet.lf_race = "kaelesh"
    planet.lf_buildings = {"14101": 10}
    before = {
        "researches": dict(acc.researches),
        "plan": [dict(row) for row in acc.research_plan],
        "queue": [dict(row) for row in acc.research_queue],
        "buildings": dict(planet.buildings),
        "goals": [dict(row) for row in planet.build_goals],
        "lf": dict(planet.lf_buildings),
    }
    plan_account(acc)
    assert dict(acc.researches) == before["researches"]
    assert [dict(row) for row in acc.research_plan] == before["plan"]
    assert [dict(row) for row in acc.research_queue] == before["queue"]
    assert dict(planet.buildings) == before["buildings"]
    assert [dict(row) for row in planet.build_goals] == before["goals"]
    assert dict(planet.lf_buildings) == before["lf"]


def main() -> None:
    snap = _save_settings()
    try:
        test_sort_by_321_beats_faster_deuterium()
        test_default_caps_drives_laser_ion_energy_graviton()
        test_msbn_cap_is_planets_minus_one()
        test_max_hours_ceiling()
        test_lab_priority_holds_research_and_dispatch()
        test_auto_job_skips_running_queue()
        test_lab_research_dispatch_before_build()
        test_idle_build_dispatch_does_not_wait_for_lab()
        test_preview_blocking_labs_and_candidates()
        test_research_queue_drops_duplicate_scan()
        test_click_starts_tk16_not_tk17()
        test_build_does_not_wait_for_research()
        test_empty_levels_patch_keeps_caps()
        test_one_level_patch_changes_one_key()
        test_partial_levels_patch_keeps_missing()
        test_plan_does_not_mutate_account()
        test_web_panel_starts_on_free_port()
        print("OK: autobadanie 3:2:1, limity, MSBN, sufit czasu, Laby w planie, dosył badań przed budową, podgląd kolejki, panel WWW")
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    main()
