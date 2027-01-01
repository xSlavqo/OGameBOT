"""Czasy w obiektach, /api/events, clock/dur, szybkie /api/fs."""

from __future__ import annotations

import json
import os
import socket
import subprocess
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

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.account import store
from backend.bot.game.account.model import Account
from backend.bot.game.account.times import append_fs_leg, queue_times, store_full_at
from backend.bot.game.fleet import continuous_fs as cont_fs
from backend.bot.game.fleet.continuous_fs import blank_cycle_state, copy_cycle_state
from backend.bot.game.fleet import fs_gather as gather
from backend.bot.game.fleet import fs_registry as reg
from backend.bot.log.logger import attach_file_handlers, logger
from backend.web.events import build_events, upcoming_from_events

PLANET_A = "11"
PLANET_B = "22"
CHROME_CANDIDATES = [
    Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
    Path(r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe"),
    Path(os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe")),
]


def _chrome() -> Path:
    for path in CHROME_CANDIDATES:
        if path.is_file():
            return path
    raise AssertionError("brak Chrome do testu clock")


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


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


def _planet(pid: str, pos: int, *, end: float, start: float, res_at: float, ships_at: float) -> dict:
    return {
        "id": pid,
        "name": f"P{pos}",
        "galaxy": 1,
        "system": 20,
        "position": pos,
        "buildings": {"1": 20, "2": 18, "3": 16, "22": 8, "23": 8, "24": 8},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": res_at,
        "ships_at": ships_at,
        "build_goals": [],
        "build_queue": [
            {
                "id": 1,
                "name": "Kopalnia metalu",
                "to": 21,
                "start": start,
                "end": end,
                "paid": True,
            }
        ],
    }


def _use_temp() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-panel-times-"))
    now = time.time()
    state = blank_cycle_state()
    state.update(
        {
            "phase": "flying",
            "standing_id": "moon-a",
            "partner_id": "moon-a",
            "dest_id": "moon-b",
            "eta": now + 1800,
            "depart_at": now - 600,
            "sent_at": now - 600,
            "fleet_id": "fs-1",
            "cargo_metal": 1000,
            "cargo_crystal": 200,
            "cargo_deuterium": 50,
            "legs": [
                {
                    "fleet_id": "fs-0",
                    "origin_id": "moon-b",
                    "dest_id": "moon-a",
                    "dep_at": now - 7200,
                    "arr_at": now - 3600,
                    "cargo_metal": 10,
                    "cargo_crystal": 20,
                    "cargo_deuterium": 30,
                }
            ],
        }
    )
    raw = {
        "player_name": "Tester",
        "planets": {
            PLANET_A: _planet(PLANET_A, 4, end=now + 400, start=now - 100, res_at=now - 120, ships_at=now - 80),
            PLANET_B: _planet(PLANET_B, 5, end=now + 900, start=now - 50, res_at=now - 30, ships_at=now - 20),
        },
        "research_queue": [
            {"id": 113, "name": "Technologia energetyczna", "to": 12, "start": now - 10, "end": now + 200, "paid": True}
        ],
        "continuous_fs_state": state,
        "expedition_state": {
            "wave_started_at": now - 500,
            "last_wave_at": now - 500,
            "next_wave_at": now + 2400,
            "sent": 8,
            "returned": 3,
            "resend_ready_at": now + 2400,
        },
        "pending_transports": {
            "transports": {
                "e:99": {
                    "planet_id": PLANET_B,
                    "metal": 100,
                    "crystal": 50,
                    "deuterium": 10,
                    "eta": now + 700,
                    "label": "Kopalnia kryształu 19",
                }
            },
            "needs_sync": [],
        },
        "moons": {
            "moon-a": {
                "planet_id": "moon-a",
                "name": "004",
                "coords": "1:20:4",
                "parent_planet_id": PLANET_A,
                "metal": 1,
                "crystal": 1,
                "deuterium": 1,
                "ships_at": now - 15,
                "scanned_at": now - 15,
                "resources_at": now - 15,
            }
        },
    }
    path = folder / "account.json"
    save_file_atomic(path, raw)
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    cont_fs._ram_state = dict(store.load_account().continuous_fs_state or {})
    reg.reset_registry_memory()
    gather.reset_gather_memory()
    return folder


def test_restart_keeps_time_fields() -> None:
    begin_test_settings()
    folder = _use_temp()
    saved_logs, handlers = _swap_log_dir(folder / "logs")
    try:
        live = store.load_account()
        dumped = live.to_dict()
        save_file_atomic(store.ACCOUNT_PATH, dumped)
        store.reset_account_memory()
        again = store.load_account()
        planet = again.planet(PLANET_A)
        assert planet is not None
        view = planet.to_dict()
        assert float(view.get("res_read_at") or 0) > 0, view
        assert float(view.get("fleet_read_at") or 0) > 0, view
        q = (view.get("build_queue") or [{}])[0]
        assert q.get("start_at"), q
        assert q.get("end_at"), q
        full = view.get("store_full_at") or {}
        assert "metal" in full and "crystal" in full and "deuterium" in full, full
        moon = again.moon("moon-a")
        assert moon is not None
        moon_view = moon.to_dict()
        assert float(moon_view.get("fleet_read_at") or 0) > 0, moon_view
        legs = (again.continuous_fs_state or {}).get("legs") or []
        assert legs and legs[0].get("fleet_id") == "fs-0", legs
        expo = again.expedition_state or {}
        assert int(expo.get("sent") or 0) == 8, expo
        assert int(expo.get("returned") or 0) == 3, expo
        disk = load_file(store.ACCOUNT_PATH)
        assert ((disk.get("planets") or {}).get(PLANET_A) or {}).get("res_read_at"), disk
        start_at, end_at = queue_times({"end": 1000, "seconds": 40})
        assert start_at == 960 and end_at == 1000
        start_none, end_none = queue_times({"end": 1000})
        assert start_none is None and end_none == 1000
        full_now = store_full_at(
            {"metal": 100, "crystal": 10, "deuterium": 10},
            {"metal": 100, "crystal": 50, "deuterium": 0},
            {"metal": 10, "crystal": 10, "deuterium": 10},
            now=50,
        )
        assert full_now["metal"] == 0.0
        assert full_now["crystal"] == 50 + (40 / 10) * 3600
        assert full_now["deuterium"] is None
        body = {"landed_at": 2000, "fleet_id": "fs-1", "standing_id": "moon-b", "cargo_metal": 5}
        append_fs_leg(body, {"standing_id": "moon-a", "depart_at": 1000, "legs": legs})
        assert len(body["legs"]) == 2
        copied = copy_cycle_state(body)
        assert len(copied.get("legs") or []) == 2
    finally:
        _restore_log_dir(saved_logs, handlers)


def test_events_order_and_upcoming() -> None:
    begin_test_settings()
    folder = _use_temp()
    saved_logs, handlers = _swap_log_dir(folder / "logs")
    try:
        now = time.time()
        acc = store.load_account()
        rows = build_events(
            acc,
            trips=[
                {
                    "is_own": True,
                    "mission_type": 15,
                    "dest_coords": "1:20:16",
                    "return": {"arrival_time": now + 1500},
                    "ret_at": now + 1500,
                }
            ],
            now=now,
            limit=30,
        )
        assert rows, rows
        times = [float(row["at"]) for row in rows]
        assert times == sorted(times), rows
        kinds = [row["kind"] for row in rows]
        assert "fs" in kinds, rows
        assert "budowa" in kinds, rows
        assert "badanie" in kinds, rows
        assert "dosył" in kinds, rows
        for row in rows:
            assert not str(row.get("place") or "").startswith("e:"), row
        assert "ekspedycja" in kinds, rows
        for row in rows:
            assert set(row) >= {"at", "kind", "place", "what", "goal"}, row
        upcoming = upcoming_from_events(rows, now=now, limit=4)
        assert len(upcoming) <= 4
        assert upcoming[0]["at"] == rows[0]["at"]
        assert upcoming[0]["what"] == rows[0]["what"]
    finally:
        _restore_log_dir(saved_logs, handlers)


def test_api_fs_under_300ms() -> None:
    begin_test_settings()
    folder = _use_temp()
    saved_logs, handlers = _swap_log_dir(folder / "logs")
    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="times-api", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel testowy nie wstał"
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/fs", timeout=10).read()
        t0 = time.perf_counter()
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/fs", timeout=10) as resp:
            card = json.loads(resp.read().decode("utf-8"))
        elapsed_ms = (time.perf_counter() - t0) * 1000
        (folder / "api-fs-ms.txt").write_text(str(round(elapsed_ms, 1)), encoding="utf-8")
        assert card.get("ok") is True, card
        assert elapsed_ms < 300, f"/api/fs {elapsed_ms:.1f} ms"
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/events", timeout=10) as resp:
            events = json.loads(resp.read().decode("utf-8"))
        assert events.get("ok") is True
        assert isinstance(events.get("events"), list)
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/status", timeout=10) as resp:
            status = json.loads(resp.read().decode("utf-8"))
        upcoming = status.get("upcoming") or []
        ev = events.get("events") or []
        if upcoming and ev:
            assert upcoming[0].get("at") == ev[0].get("at")
    finally:
        server.should_exit = True
        thread.join(timeout=4)
        _restore_log_dir(saved_logs, handlers)


def test_clock_dur_today_tomorrow_later() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-clock-"))
    clock_js = (ROOT / "frontend" / "js" / "clock.js").read_text(encoding="utf-8")
    page = folder / "clock.html"
    page.write_text(
        """<!DOCTYPE html><html><body><pre id="out">wait</pre>
<script>
"""
        + clock_js
        + """
const now = Date.now() / 1000;
const today = clock(now);
const tomorrow = clock(now + 86400);
const later = clock(now + 86400 * 3);
const d1 = dur(3900);
const d2 = dur(750);
const ok = /^\\d{2}:\\d{2}$/.test(today)
  && tomorrow.indexOf("jutro ") === 0
  && /^\\d{2}\\.\\d{2} \\d{2}:\\d{2}$/.test(later)
  && d1 === "1h 05m"
  && d2 === "12m 30s";
document.getElementById("out").textContent = ok ? "OK" : ("FAIL " + [today, tomorrow, later, d1, d2].join("|"));
</script></body></html>
""",
        encoding="utf-8",
    )
    chrome = _chrome()
    cmd = [
        str(chrome),
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--user-data-dir=" + str(folder / "chrome-profile"),
        "--virtual-time-budget=4000",
        "--dump-dom",
        page.as_uri(),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
    out = (proc.stdout or "") + "\n" + (proc.stderr or "")
    (folder / "clock-test.log").write_text(out, encoding="utf-8")
    assert '<pre id="out">OK</pre>' in (proc.stdout or ""), out[-2000:]


if __name__ == "__main__":
    test_restart_keeps_time_fields()
    test_events_order_and_upcoming()
    test_api_fs_under_300ms()
    test_clock_dur_today_tomorrow_later()
    print("test_panel_times: OK")
