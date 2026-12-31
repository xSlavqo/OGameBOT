"""Etap 3: orkiestrator, jeden hub, pending w osi, needs_sync, panel WWW."""

from __future__ import annotations

import ast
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

from backend.bot.core.state.settings import settings
from backend.bot.game.account import store
from backend.bot.game.account.dispatch import _restore_build_dispatch, dispatch_from_plan, find_hub
from backend.bot.game.account.hub_resolve import get_active_hub_id
from backend.bot.game.account.hub_scan import hub_id
from backend.bot.game.account.model import Account
from backend.bot.game.account.orchestrator import plan_account
from backend.bot.game.fleet.tick import same_dispatch_expo_hub
from backend.bot.game.fleet_watch import store as fleet_store

HUB_ID = "hub-1"
COLONY_ID = "col-2"
PLAN_MODS = ("schedule", "dispatch", "autobuild", "research_plan", "orchestrator")
ACCOUNT_DIR = ROOT / "backend" / "bot" / "game" / "account"


def _planet(pid: str, *, name: str, galaxy: int, system: int, position: int, metal: int) -> dict:
    return {
        "id": pid,
        "name": name,
        "galaxy": galaxy,
        "system": system,
        "position": position,
        "buildings": {
            "1": 10,
            "2": 8,
            "3": 6,
            "4": 8,
            "12": 4,
            "14": 5,
            "21": 4,
            "22": 4,
            "23": 4,
            "24": 3,
        },
        "resources": {"metal": metal, "crystal": metal // 2, "deuterium": metal // 4, "energy": 80},
        "temperature_max": 25,
        "resources_at": time.time(),
        "build_goals": [{"id": 1, "to": 12}],
    }


def _account_body(*, pending: dict | None = None) -> dict:
    body = {
        "player_name": "Tester",
        "research_plan": [],
        "economy_speed": 1,
        "planets": {
            HUB_ID: _planet(HUB_ID, name="Hub", galaxy=1, system=1, position=1, metal=80000),
            COLONY_ID: _planet(COLONY_ID, name="Kolonia", galaxy=1, system=2, position=3, metal=50),
        },
        "pending_transports": pending
        or {"transports": {}, "needs_sync": []},
    }
    return body


def _use_temp(pending: dict | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-etap3-"))
    path = folder / "account.json"
    account = Account.from_dict(_account_body(pending=pending))
    path.write_text(json.dumps(account.to_dict(), indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.reset_account_memory()
    fleet_store._landed_transports = []
    with fleet_store._lock:
        fleet_store._snapshot["fleets"] = []
        fleet_store._snapshot["updated_at"] = 0
    return path


_HUB_PATCH: list[tuple[object, str, object]] = []


def _patch_hub() -> None:
    """Testowy hub zamiast id z żywego settings.json."""

    def _hid(account, _settings) -> str:
        del account, _settings
        return HUB_ID

    import backend.bot.game.account.dispatch as dispatch_mod
    import backend.bot.game.account.hub_resolve as hub_resolve
    import backend.bot.game.account.orchestrator as orch

    _restore_hub()
    for mod in (hub_resolve, dispatch_mod, orch):
        _HUB_PATCH.append((mod, "get_active_hub_id", mod.get_active_hub_id))
        mod.get_active_hub_id = _hid


def _restore_hub() -> None:
    while _HUB_PATCH:
        mod, name, original = _HUB_PATCH.pop()
        setattr(mod, name, original)


def _imports_of(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: set[str] = set()
    prefix = "backend.bot.game.account."
    for node in ast.walk(tree):
        names: list[str] = []
        if isinstance(node, ast.ImportFrom) and node.module:
            names.append(node.module)
        elif isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        for name in names:
            if name.startswith(prefix):
                leaf = name[len(prefix) :].split(".")[0]
                if leaf in PLAN_MODS:
                    found.add(leaf)
            elif name in PLAN_MODS:
                found.add(name)
    return found


def test_no_import_cycles() -> None:
    begin_test_settings()
    graph = {name: _imports_of(ACCOUNT_DIR / f"{name}.py") for name in PLAN_MODS}
    assert "dispatch" not in graph["schedule"], graph["schedule"]
    assert "autobuild" not in graph["schedule"], graph["schedule"]
    assert "schedule" not in graph["dispatch"], graph["dispatch"]
    assert "autobuild" not in graph["dispatch"], graph["dispatch"]
    assert "dispatch" not in graph["autobuild"], graph["autobuild"]
    assert "schedule" not in graph["research_plan"], graph["research_plan"]
    assert "dispatch" not in graph["research_plan"], graph["research_plan"]
    assert "autobuild" not in graph["research_plan"], graph["research_plan"]

    visiting: set[str] = set()
    seen: set[str] = set()

    def walk(node: str, stack: list[str]) -> None:
        if node in visiting:
            raise AssertionError("cykl importów: " + " → ".join(stack + [node]))
        if node in seen:
            return
        visiting.add(node)
        for nxt in sorted(graph.get(node) or []):
            walk(nxt, stack + [node])
        visiting.remove(node)
        seen.add(node)

    for name in PLAN_MODS:
        walk(name, [])


def test_pending_enters_timeline_and_blocks_duplicate() -> None:
    begin_test_settings()
    settings.autobuild_enabled = True
    settings.dispatch_enabled = True
    eta = time.time() + 600
    pending = {
        "transports": {
            "e:fly": {
                "key": "e:fly",
                "planet_id": COLONY_ID,
                "coords": "1:2:3",
                "eta": eta,
                "metal": 20000,
                "crystal": 8000,
                "deuterium": 2000,
            }
        },
        "needs_sync": [],
    }
    _use_temp(pending)
    _patch_hub()
    account = store.load_account()
    planned = plan_account(account)
    incoming = planned.get("incoming") or []
    assert any(str(row.get("planet_id") or "") == COLONY_ID for row in incoming), incoming

    colony = (planned.get("planets") or {}).get(COLONY_ID) or {}
    events = colony.get("events") or []
    fleet_hits = [
        row
        for row in events
        if str(row.get("kind") or "") == "fleet" and int(row.get("metal") or 0) >= 20000
    ]
    assert fleet_hits, f"oś kolonii nie widzi dolotu z Account: {events[:8]}"

    row = (planned.get("dispatch") or {}).get(COLONY_ID) or {}
    assert row.get("can_send") is False, row
    # Linia może zejść do zera, gdy dolot + produkcja pokryją start; i tak nie dublujemy lotu.
    assert str(row.get("skip_code") or "") in ("tam_w_locie", "brak_paczki"), row


def test_restore_respects_needs_sync() -> None:
    begin_test_settings()
    _use_temp(
        {
            "transports": {},
            "needs_sync": [COLONY_ID],
        }
    )
    account = store.load_account()
    ticket = {
        "planet_id": COLONY_ID,
        "is_hub": False,
        "dispatch_on": True,
        "skip_code": "needs_sync",
        "skip": "needs_sync",
        "can_send": False,
        "local_metal": 0,
        "local_crystal": 0,
        "local_deuterium": 0,
        "cost_metal": 5000,
        "cost_crystal": 1000,
        "cost_deuterium": 0,
        "remain_s": 0,
        "queue_running": False,
        "eta_s": 120,
        "gap_s": 120,
    }
    restored = dict(ticket)
    _restore_build_dispatch(restored, account)
    assert restored.get("skip_code") == "needs_sync", restored
    assert restored.get("can_send") is False, restored

    packed = dispatch_from_plan(dict(ticket), {"orders": []}, account)
    assert packed.get("skip_code") == "needs_sync", packed
    assert packed.get("can_send") is False, packed

    packed2 = dispatch_from_plan(
        dict(ticket),
        {
            "orders": [
                {
                    "item_id": 1,
                    "to_level": 11,
                    "metal": 5000,
                    "crystal": 1000,
                    "deuterium": 0,
                    "seconds": 60,
                    "paid": False,
                }
            ]
        },
        account,
    )
    assert packed2.get("skip_code") == "needs_sync", packed2
    assert packed2.get("can_send") is False, packed2


def test_hub_choice_goes_through_helper() -> None:
    begin_test_settings()
    class Fake:
        dispatch_hub_id = "abc-hub"
        hub_mode = "manual"

    assert get_active_hub_id(None, Fake()) == "abc-hub"
    old_mode = str(getattr(settings, "hub_mode", "auto") or "auto")
    settings.hub_mode = "manual"
    try:
        assert get_active_hub_id(None, settings) == str(settings.dispatch_hub_id or "").strip()
    finally:
        settings.hub_mode = old_mode
    _restore_hub()
    assert hub_id() == get_active_hub_id(None, settings)

    files = {
        "dispatch.find_hub": ACCOUNT_DIR / "dispatch.py",
        "hub_scan.hub_id": ACCOUNT_DIR / "hub_scan.py",
        "fleet.tick": ROOT / "backend" / "bot" / "game" / "fleet" / "tick.py",
    }
    for label, path in files.items():
        src = path.read_text(encoding="utf-8")
        assert "get_active_hub_id" in src, f"{label} nie woła get_active_hub_id"
        assert "settings.dispatch_hub_id" not in src, f"{label} nadal czyta settings.dispatch_hub_id"

    tick_src = (ROOT / "backend" / "bot" / "game" / "fleet" / "tick.py").read_text(encoding="utf-8")
    assert tick_src.count("get_active_hub_id") >= 2, "same_dispatch_expo_hub i _run_dispatch mają wołać helper"

    _use_temp()
    _patch_hub()
    account = store.load_account()
    hub = find_hub(account)
    assert hub is not None
    assert str(hub.id) == HUB_ID
    _restore_hub()
    # Wołanie nie może czytać settings.dispatch_hub_id z pominięciem helpera.
    same_dispatch_expo_hub()


def _free_port() -> int:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = int(sock.getsockname()[1])
    sock.close()
    if port == 8766:
        return _free_port()
    return port


def test_web_panel_account_and_dispatch() -> None:
    begin_test_settings()
    _use_temp()
    store.load_account()

    from backend.web.app import create_app
    import uvicorn

    class Dummy:
        is_alive = False

    app = create_app(Dummy())
    port = _free_port()
    config = uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, name="etap3-web", daemon=True)
    thread.start()
    deadline = time.time() + 8
    while time.time() < deadline and not server.started:
        time.sleep(0.05)
    assert server.started, "panel WWW nie wstał na wolnym porcie"
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/account", timeout=8) as resp:
            account = json.loads(resp.read().decode("utf-8"))
        assert "hub_stock" in account
        assert "pending_transports" in account
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/account/dispatch", timeout=15) as resp:
            dispatch = json.loads(resp.read().decode("utf-8"))
        assert dispatch.get("ok") is True
        assert "rows" in dispatch
    finally:
        server.should_exit = True
        thread.join(timeout=5)


def test_grow_last_unit_fills_storage() -> None:
    """Ostatnia jednostka magazynu musi dobić cap — inaczej oś staje w miejscu."""
    begin_test_settings()
    from backend.bot.game.account.timeline import _effective, _grow, _next_fill_at

    stock = {"metal": 110924999, "crystal": 1000, "deuterium": 1000}
    storage = {"metal": 110925000, "crystal": 100000, "deuterium": 100000}
    potential = {"metal": 134240, "crystal": 80000, "deuterium": 40000}
    t = 1_800_256_030.7661874
    for _ in range(8):
        eff = _effective(stock, storage, potential)
        fill_at = _next_fill_at(t, stock, storage, eff)
        assert fill_at is not None
        _grow(stock, storage, eff, fill_at - t)
        t = fill_at
        if stock["metal"] >= storage["metal"]:
            break
    assert stock["metal"] == storage["metal"]


def main() -> None:
    test_no_import_cycles()
    test_pending_enters_timeline_and_blocks_duplicate()
    test_restore_respects_needs_sync()
    test_hub_choice_goes_through_helper()
    test_grow_last_unit_fills_storage()
    test_web_panel_account_and_dispatch()
    print("OK: cykle importów, pending w osi, needs_sync, hub helper, ostatnia jednostka, panel WWW")


if __name__ == "__main__":
    main()
