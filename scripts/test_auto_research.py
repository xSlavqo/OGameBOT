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

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.locks import research_blocked_until
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.account.research_auto import tick_autoresearch
from backend.bot.game.account.research_plan import (
    auto_status,
    cost_321,
    default_auto_levels,
    job_cost,
    msbn_auto_cap,
    need_now,
    pick_auto_job,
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
    "dispatch_hub_id",
    "research_lab_planet_id",
    "research_hub_enabled",
    "autobuild_enabled",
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
) -> Account:
    return Account.from_dict(
        {
            "player_name": "Auto",
            "economy_speed": 1,
            "universe": {"research_speed": 1},
            "researches": researches or {},
            "research_plan": research_plan or [],
            "research_queue": [],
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
    caps = default_auto_levels()
    assert caps["115"] == 0 and caps["117"] == 0 and caps["118"] == 0, caps
    assert caps["120"] == 12, caps
    assert caps["121"] == 5, caps
    assert caps["113"] == 12, caps
    assert caps["199"] == 0, caps

    settings.auto_research_enabled = True
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = dict(caps)
    acc = _account(
        {LAB_PID: _planet(LAB_PID, name="Lab", lab=12, energy=400_000)},
        researches={
            "113": 12,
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


def test_max_hours_ceiling() -> None:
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
    settings.auto_research_enabled = True
    settings.autoresearch_enabled = False
    settings.auto_research_max_hours = 24.0
    settings.auto_research_max_levels = _only_levels(**{"111": 18})
    settings.dispatch_enabled = True
    settings.dispatch_hub_id = HUB_ID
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
    assert until > now, (until, why)
    assert why == "laby_w_planie", why
    assert need_now(live) is None
    status = auto_status(live)
    assert status.get("wait") == "czeka na Laby w planie", status
    out = tick_autoresearch(None)
    assert out.get("reason") == "laby_w_planie", out
    row = _lab_dispatch_row(live)
    assert _research_send_held(row), row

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
    send_ok = (
        int(row_ok.get("metal") or 0)
        + int(row_ok.get("crystal") or 0)
        + int(row_ok.get("deuterium") or 0)
    )
    assert str(row_ok.get("purpose") or "") == "research", row_ok
    assert send_ok > 0, row_ok


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_web_panel_starts_on_free_port() -> None:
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
        html = urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5).read().decode("utf-8")
        assert "Autobadanie (3:2:1)" in html
        assert "Max czas (h)" in html
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def main() -> None:
    snap = _save_settings()
    try:
        test_sort_by_321_beats_faster_deuterium()
        test_default_caps_drives_laser_ion_energy_graviton()
        test_msbn_cap_is_planets_minus_one()
        test_max_hours_ceiling()
        test_lab_priority_holds_research_and_dispatch()
        test_web_panel_starts_on_free_port()
        print("OK: autobadanie 3:2:1, limity, MSBN, sufit czasu, Laby w planie, panel WWW")
    finally:
        _restore_settings(snap)


if __name__ == "__main__":
    main()
