"""
Zwózka na aktywny hub: z nieaktywnego księżyca Stacjonuj 100% ze statkami i surką.

Działa tylko w hub_mode=auto, gdy hub nie jest w locie FS.
Zawsze zostaje min. 1 wolny slot floty na Alarmowy FS.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import settings
from backend.bot.game.account.hub_resolve import (
    get_active_hub_id,
    hub_in_flight,
    hub_mode_of,
    moon_id_at_coords,
    own_moon_index,
)
from backend.bot.game.account.model import moon_stock_row
from backend.bot.game.fleet.alarm_fs import (
    alarm_fs_plans,
    attacked_object_ids,
    movable_ships,
)
from backend.bot.game.fleet.send import NoDeuteriumError, scan_fleetdispatch, send_fleet
from backend.bot.log import logger

_COOLDOWN_S = 180.0
_EMPTY_SCAN_COOLDOWN_S = 10.0 * 60.0
_busy = False
_expo_returns: dict[str, dict[str, Any]] = {}
_moon_arrivals: dict[str, dict[str, Any]] = {}
_needs_scan: set[str] = set()
_last_attempt: dict[str, float] = {}


def reset_hub_sweep_state() -> None:
    """Testy: wyczyść pamięć powrotów, skanów i cooldownu."""
    global _busy
    _expo_returns.clear()
    _moon_arrivals.clear()
    _needs_scan.clear()
    _last_attempt.clear()
    _busy = False


def needs_scan_ids() -> set[str]:
    return set(_needs_scan)


def mark_moon_scanned(moon_id: str) -> None:
    pid = str(moon_id or "").strip()
    if pid:
        _needs_scan.discard(pid)


def _norm_coords(text: Any) -> str:
    return str(text or "").strip().strip("[]").replace(" ", "")


def _raw_fleets() -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        return list(get_snapshot().get("fleets") or [])
    except Exception:
        return []


def observe_expo_returns(
    fleets: list[dict[str, Any]] | None,
    *,
    now: float | None = None,
    moons: dict[str, dict[str, Any]] | None = None,
) -> set[str]:
    """
    Własna ekspo (misja 15, powrót) zniknęła po ETA → księżyc do skanu.
    Zwraca aktualną listę moon_id czekających na skan.
    """
    moment = time.time() if now is None else float(now)
    index = moons if moons is not None else own_moon_index()
    from backend.bot.game.fleet_watch.store import get_fleet_key

    live_keys: set[str] = set()
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        if int(fleet.get("mission_type") or 0) != 15:
            continue
        if not fleet.get("return_flight"):
            continue
        dest_id = moon_id_at_coords(_norm_coords(fleet.get("dest_coords")), index)
        if not dest_id:
            continue
        if fleet.get("dest_moon") is False:
            continue
        key = get_fleet_key(fleet)
        live_keys.add(key)
        _expo_returns[key] = {
            "moon_id": dest_id,
            "arrival_time": float(fleet.get("arrival_time") or 0),
            "dest_coords": _norm_coords(fleet.get("dest_coords")),
        }

    for key, row in list(_expo_returns.items()):
        if key in live_keys:
            continue
        arrival = float(row.get("arrival_time") or 0)
        moon_id = str(row.get("moon_id") or "").strip()
        del _expo_returns[key]
        if not moon_id:
            continue
        if arrival > 0 and moment + 2 < arrival:
            continue
        _needs_scan.add(moon_id)
        logger.info("Zwózka: powrót ekspo na księżyc %s — skan floty/surki", moon_id)
    observe_moon_arrivals(fleets, now=moment, moons=index)
    return set(_needs_scan)


def observe_moon_arrivals(
    fleets: list[dict[str, Any]] | None,
    *,
    now: float | None = None,
    moons: dict[str, dict[str, Any]] | None = None,
) -> set[str]:
    """Własna flota dolatuje na księżyc → ten księżyc znów do skanu."""
    moment = time.time() if now is None else float(now)
    index = moons if moons is not None else own_moon_index()
    from backend.bot.game.fleet_watch.store import get_fleet_key

    live_keys: set[str] = set()
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        dest_id = moon_id_at_coords(_norm_coords(fleet.get("dest_coords")), index)
        if not dest_id:
            continue
        if fleet.get("dest_moon") is False:
            continue
        key = get_fleet_key(fleet)
        live_keys.add(key)
        _moon_arrivals[key] = {
            "moon_id": dest_id,
            "arrival_time": float(fleet.get("arrival_time") or 0),
        }

    for key, row in list(_moon_arrivals.items()):
        if key in live_keys:
            continue
        arrival = float(row.get("arrival_time") or 0)
        moon_id = str(row.get("moon_id") or "").strip()
        del _moon_arrivals[key]
        if not moon_id:
            continue
        if arrival > 0 and moment + 2 < arrival:
            continue
        _needs_scan.add(moon_id)
    return set(_needs_scan)


def _alarm_blocks_moon(moon_id: str) -> bool:
    pid = str(moon_id or "").strip()
    if not pid:
        return False
    if pid in attacked_object_ids():
        return True
    for plan in (alarm_fs_plans() or {}).values():
        if str(plan.get("object_id") or "") != pid:
            continue
        if plan.get("handled") or plan.get("cancelled"):
            continue
        return True
    return False


def _deploy_already_flying(
    fleets: list[dict[str, Any]] | None,
    origin_id: str,
    dest_id: str,
    moons: dict[str, dict[str, Any]],
) -> bool:
    origin_c = _norm_coords((moons.get(origin_id) or {}).get("coords"))
    dest_c = _norm_coords((moons.get(dest_id) or {}).get("coords"))
    if not origin_c or not dest_c:
        return False
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        if int(fleet.get("mission_type") or 0) != 4:
            continue
        if fleet.get("return_flight"):
            continue
        if _norm_coords(fleet.get("origin_coords")) != origin_c:
            continue
        if _norm_coords(fleet.get("dest_coords")) != dest_c:
            continue
        if fleet.get("origin_moon") is False:
            continue
        if fleet.get("dest_moon") is False:
            continue
        return True
    return False


def _moon_already_scanned(row: dict[str, Any] | None) -> bool:
    """Pusty ships=={} nie znaczy „nigdy nie skanowany” — liczy się scanned_at."""
    data = row or {}
    scanned_at = float(data.get("scanned_at") or 0)
    if scanned_at > 0:
        return True
    ships = data.get("ships")
    if isinstance(ships, dict) and any(int(v or 0) > 0 for v in ships.values()):
        return True
    return False


def plan_hub_sweeps(
    account: Any,
    settings_obj: Any,
    fleets: list[dict[str, Any]] | None,
    *,
    now: float | None = None,
    fleet_max: int | None = None,
    fleet_used: int | None = None,
    moons: dict[str, dict[str, Any]] | None = None,
    active_hub_id: str | None = None,
) -> list[dict[str, Any]]:
    """
    Plan zwózki bez klikania.
    action=scan — najpierw odczyt księżyca; action=send — Stacjonuj na hub.
    """
    moment = time.time() if now is None else float(now)
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on

    if continuous_fs_on(settings_obj):
        return []
    if hub_mode_of(settings_obj) != "auto":
        return []
    if not bool(getattr(settings_obj, "hub_auto_sweep_enabled", True)):
        return []
    if hub_in_flight(account, moment):
        return []

    hub_id = str(active_hub_id or get_active_hub_id(account, settings_obj) or "").strip()
    if not hub_id:
        return []
    index = moons if moons is not None else own_moon_index()
    moons_map = getattr(account, "moons", None) or {}
    if hub_id not in index and hub_id not in moons_map:
        return []

    from backend.bot.game.fleet_watch.store import get_free_fleet_slots, get_slots

    if fleet_max is None:
        fleet_max = int(get_slots().get("fleet_max") or 0)
    fleet_max_i = int(fleet_max or 0)
    if fleet_used is None:
        free_after_fs = get_free_fleet_slots(fleet_max=fleet_max_i, reserve_fs=1)
    else:
        free_after_fs = get_free_fleet_slots(
            fleet_max=fleet_max_i,
            fleet_used=int(fleet_used or 0),
            reserve_fs=1,
        )
    slots_ok = fleet_max_i > 0 and free_after_fs > 0

    observe_expo_returns(fleets, now=moment, moons=index)

    out: list[dict[str, Any]] = []
    moon_ids = set(index.keys()) | set((getattr(account, "moons", None) or {}).keys())
    for moon_id in sorted(moon_ids):
        if not moon_id or moon_id == hub_id:
            continue
        if _alarm_blocks_moon(moon_id):
            continue
        if _deploy_already_flying(fleets, moon_id, hub_id, index):
            continue
        dest = index.get(hub_id) or {}
        origin = index.get(moon_id) or {}
        row = moon_stock_row(account, moon_id)
        ships = movable_ships(row.get("ships") if isinstance(row, dict) else None)

        scanned_at = float((row or {}).get("scanned_at") or 0)
        need_scan = moon_id in _needs_scan or not _moon_already_scanned(row)
        if (
            not need_scan
            and scanned_at > 0
            and not ships
            and (moment - scanned_at) < _EMPTY_SCAN_COOLDOWN_S
        ):
            continue
        if need_scan:
            out.append(
                {
                    "action": "scan",
                    "moon_id": moon_id,
                    "hub_id": hub_id,
                    "origin_coords": str(origin.get("coords") or ""),
                    "dest_coords": str(dest.get("coords") or ""),
                }
            )
            continue

        last = float(_last_attempt.get(moon_id) or 0)
        if last > 0 and moment - last < _COOLDOWN_S:
            continue
        if not ships:
            continue
        if not slots_ok:
            continue
        if not dest.get("coords") or not origin.get("coords"):
            continue
        g, s, p = _coords_tuple(str(dest.get("coords") or ""))
        if not (g and s and p):
            continue
        out.append(
            {
                "action": "send",
                "moon_id": moon_id,
                "hub_id": hub_id,
                "origin_name": str(origin.get("name") or moon_id),
                "dest_name": str(dest.get("name") or hub_id),
                "origin_coords": str(origin.get("coords") or ""),
                "dest_coords": str(dest.get("coords") or ""),
                "galaxy": g,
                "system": s,
                "position": p,
                "mission": 4,
                "target_type": 3,
                "speed_percent": 100,
                "ships": dict(ships),
                "ships_n": sum(int(n) for n in ships.values()),
            }
        )
    return out


def _coords_tuple(text: str) -> tuple[int, int, int]:
    parts = _norm_coords(text).split(":")
    if len(parts) != 3:
        return (0, 0, 0)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (TypeError, ValueError):
        return (0, 0, 0)


def _scan_moon(page, moon_id: str) -> bool:
    from backend.bot.game.account.hub_queue import remember_hub_ships
    from backend.bot.game.account.hub_scan import save_from_bar, save_from_fleet_scan
    from backend.bot.game.account.dispatch import HubPlace
    from backend.bot.game.expeditions.ui import (
        apply_resource_bar_correction,
        open_fleet_page,
        read_resource_bar,
        switch_home_planet,
    )

    switch_home_planet(page, moon_id)
    human_delay(0.6, 0.2)
    apply_resource_bar_correction(read_resource_bar(page), fallback_planet_id=moon_id, page=page)
    save_from_bar(read_resource_bar(page), source="zwózka")
    open_fleet_page(page)
    human_delay(0.5, 0.15)
    scan = scan_fleetdispatch(page)
    scan["scanned_at"] = time.time()
    save_from_fleet_scan(scan, moon_id, source="zwózka")
    remember_hub_ships(
        HubPlace(
            id=moon_id,
            name=moon_id,
            galaxy=0,
            system=0,
            position=0,
            is_moon=True,
            planet_id="",
        ),
        scan.get("shipsOnPlanet"),
        scan_at=float(scan.get("scanned_at") or 0) or time.time(),
        source="zwózka",
    )
    _stamp_moon_scanned(moon_id)
    mark_moon_scanned(moon_id)
    return True


def _stamp_moon_scanned(moon_id: str) -> None:
    """Po skanie (także 0 statków) zapisz scanned_at, żeby nie wracać co tick."""
    from backend.bot.game.account.store import mutate_account

    pid = str(moon_id or "").strip()
    if not pid:
        return

    def _apply(account: Any) -> bool:
        from backend.bot.game.account.hub_scan import commit_moon_row, save_moon_ships_on

        row = moon_stock_row(account, pid) or {"id": pid}
        now = time.time()
        if float(row.get("scanned_at") or row.get("at") or 0) <= 0:
            commit_moon_row(account, pid, row, at=now, source="zwózka", what="kupka")
        if not isinstance(row.get("ships"), dict):
            save_moon_ships_on(account, pid, {}, at=now, source="zwózka")
        return True

    mutate_account(_apply, save=True)


def _zero_moon_after_send(moon_id: str, ships: dict[int, int]) -> None:
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Any) -> bool:
        from backend.bot.game.account.hub_scan import commit_moon_row, save_moon_ships_on

        row = moon_stock_row(account, moon_id) or {"id": moon_id}
        old = dict(row.get("ships") or {}) if isinstance(row.get("ships"), dict) else {}
        for sid, n in (ships or {}).items():
            key = str(int(sid))
            have = int(old.get(key) or old.get(int(sid)) or 0)
            old[key] = max(0, have - int(n or 0))
        now = time.time()
        row["metal"] = 0
        row["crystal"] = 0
        row["deuterium"] = 0
        commit_moon_row(account, moon_id, row, at=now, source="zwózka", what="kupka")
        save_moon_ships_on(account, moon_id, old, at=now, source="zwózka")
        return True

    mutate_account(_apply, save=True)


def _notify_sweep(plan: dict[str, Any]) -> None:
    msg = "Zwózka: %s statków %s → %s" % (
        int(plan.get("ships_n") or 0),
        plan.get("origin_name") or plan.get("moon_id"),
        plan.get("dest_name") or plan.get("hub_id"),
    )
    logger.info(msg)
    try:
        logger.notify(
            msg,
            kind="dispatch",
            fields={
                "Statki": str(int(plan.get("ships_n") or 0)),
                "Z": str(plan.get("origin_name") or plan.get("moon_id") or "—"),
                "Na": str(plan.get("dest_name") or plan.get("hub_id") or "—"),
            },
        )
    except Exception as exc:
        logger.debug("zwózka discord: %s", exc)


def _send_sweep(page, plan: dict[str, Any]) -> bool:
    origin_id = str(plan.get("moon_id") or "")
    ships = {int(k): int(v) for k, v in (plan.get("ships") or {}).items() if int(v or 0) > 0}
    if not origin_id or not ships:
        return False
    try:
        send_fleet(
            page,
            origin_id=origin_id,
            ships=ships,
            galaxy=int(plan.get("galaxy") or 0),
            system=int(plan.get("system") or 0),
            position=int(plan.get("position") or 0),
            mission=4,
            target_type=3,
            speed_percent=100,
            max_cargo_dkm=True,
            send_all_ships=True,
        )
    except StopRequested:
        raise
    except NoDeuteriumError as exc:
        from backend.bot.game.fleet.fuel_wait import set_fuel_wait

        set_fuel_wait(
            origin_id,
            need_deut=int(exc.need or exc.consumption),
            have=int(exc.have or 0),
        )
        return False
    except Exception as exc:
        if "brak_statkow" in str(exc):
            logger.info("Zwózka: %s — brak statków", origin_id)
            return False
        raise
    try:
        from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now

        refresh_eventlist_now(page)
    except Exception as exc:
        logger.debug("zwózka eventlist: %s", exc)
    try:
        _scan_moon(page, origin_id)
    except Exception:
        _zero_moon_after_send(origin_id, ships)
    _notify_sweep(plan)
    return True


def tick_hub_sweep(context) -> None:
    """Jeden krok: skan nieaktywnego księżyca albo jedna zwózka na hub."""
    global _busy

    from backend.bot.game.fleet.continuous_fs import continuous_fs_on

    if continuous_fs_on(settings):
        return
    if hub_mode_of(settings) != "auto":
        return
    if not bool(getattr(settings, "hub_auto_sweep_enabled", True)):
        return
    if _busy:
        return

    from backend.bot.game.account.store import load_account

    account = load_account()
    if hub_in_flight(account):
        return

    fleets = _raw_fleets()
    plans = plan_hub_sweeps(account, settings, fleets)
    if not plans:
        return

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = str(page.url or "")
    except Exception:
        return
    if not is_game_url(url):
        return

    step = plans[0]
    moon_id = str(step.get("moon_id") or "")
    from backend.bot.game.fleet.fuel_wait import fuel_wait_blocks, origin_deuterium

    if moon_id and fuel_wait_blocks(moon_id, deuterium=origin_deuterium(moon_id)):
        return
    _busy = True
    try:
        control.set_state(STATE_RUNNING, "zwózka na hub")
        if step.get("action") == "scan":
            _scan_moon(page, moon_id)
        elif step.get("action") == "send":
            _last_attempt[moon_id] = time.time()
            _send_sweep(page, step)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("Zwózka: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False
