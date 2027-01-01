"""Jedno źródło id aktywnego huba dosyłu. Bez schedule / dispatch / autobuild."""

from __future__ import annotations

import time
from typing import Any

_MT = "202"
_DT = "203"
_EMPTY_VALUE = 1_000_000.0
_HYSTERESIS = 2.0
_last_hub_notify_id = ""


def hub_mode_of(settings: Any) -> str:
    mode = str(getattr(settings, "hub_mode", "auto") or "auto").strip().lower()
    if mode == "manual":
        return "manual"
    return "auto"


def _manual_hub_id(settings: Any) -> str:
    return str(getattr(settings, "dispatch_hub_id", "") or "").strip()


def _account_or_load(account: Any) -> Any:
    if account is not None:
        return account
    from backend.bot.game.account.store import load_account

    return load_account()


def stock_value_321(row: dict[str, Any] | None) -> float:
    """Wartość 3:2:1 — ta sama funkcja co metal_eq w kalkulatorze."""
    from backend.bot.game.calc.roi import metal_eq

    data = row or {}
    return metal_eq(data.get("metal") or 0, data.get("crystal") or 0, data.get("deuterium") or 0)


def _cargo_ships(row: dict[str, Any] | None) -> int:
    ships = (row or {}).get("ships")
    if not isinstance(ships, dict):
        return 0
    mt = int(ships.get(_MT) or ships.get(202) or 0)
    dt = int(ships.get(_DT) or ships.get(203) or 0)
    return max(0, mt) + max(0, dt)


def hub_in_flight(account: Any, now: float | None = None) -> bool:
    """True gdy FS księżyc→księżyc jeszcze leci (przed ETA)."""
    if account is None:
        return False
    target = str(getattr(account, "hub_fs_target_id", "") or "").strip()
    eta = getattr(account, "hub_fs_eta_ts", None)
    if not target or eta in (None, "", 0, 0.0):
        return False
    moment = time.time() if now is None else float(now)
    return moment < float(eta)


def _planet_coords(planet: Any) -> str:
    if planet is None:
        return ""
    g = int(getattr(planet, "galaxy", 0) or 0)
    s = int(getattr(planet, "system", 0) or 0)
    p = int(getattr(planet, "position", 0) or 0)
    if g and s and p:
        return f"{g}:{s}:{p}"
    return ""


def _watch_moon_index() -> dict[str, dict[str, Any]]:
    """Pasek planet — tylko gdy Account.moons jeszcze puste."""
    try:
        from backend.bot.game.planet_watch.store import get_planets_snapshot

        rows = list(get_planets_snapshot(incoming=False).get("planets") or [])
    except Exception:
        rows = []
    out: dict[str, dict[str, Any]] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        moon = row.get("moon")
        if not isinstance(moon, dict):
            continue
        mid = str(moon.get("planet_id") or "").strip()
        if not mid:
            continue
        coords = str(moon.get("coords") or row.get("coords") or "").strip().strip("[]").replace(" ", "")
        out[mid] = {
            "id": mid,
            "coords": coords,
            "name": str(moon.get("name") or row.get("name") or mid),
            "parent_id": str(row.get("planet_id") or "").strip(),
        }
    return out


def own_moon_index(account: Any = None) -> dict[str, dict[str, Any]]:
    """moon_id → {coords, name, parent_id} z Account.moons; pasek tylko gdy moons puste."""
    acc = account
    if acc is None:
        try:
            acc = _account_or_load(None)
        except Exception:
            acc = None
    out: dict[str, dict[str, Any]] = {}
    moons = getattr(acc, "moons", None) or {} if acc is not None else {}
    planets = getattr(acc, "planets", None) or {} if acc is not None else {}
    for mid, moon in moons.items():
        pid = str(mid or "").strip()
        if not pid or moon is None:
            continue
        parent_id = str(getattr(moon, "parent_planet_id", "") or "").strip()
        coords = str(getattr(moon, "coords", "") or "").strip().strip("[]").replace(" ", "")
        if not coords and parent_id:
            parent = planets.get(parent_id) if isinstance(planets, dict) else None
            coords = _planet_coords(parent)
        out[pid] = {
            "id": pid,
            "coords": coords,
            "name": str(getattr(moon, "name", "") or pid),
            "parent_id": parent_id,
        }
    if out:
        return out
    return _watch_moon_index()


def moon_id_at_coords(coords: str, moons: dict[str, dict[str, Any]] | None = None) -> str:
    want = str(coords or "").strip().strip("[]").replace(" ", "")
    if not want:
        return ""
    index = moons if moons is not None else own_moon_index()
    for mid, row in index.items():
        if str(row.get("coords") or "") == want:
            return str(mid)
    return ""


def pid_is_own_moon(pid: str, account: Any = None) -> bool:
    moon_id = str(pid or "").strip()
    if not moon_id:
        return False
    acc = account
    if acc is None:
        try:
            acc = _account_or_load(None)
        except Exception:
            acc = None
    if acc is not None:
        moons = getattr(acc, "moons", None) or {}
        if moon_id in moons:
            return True
        if getattr(acc, "planet", None) and acc.planet(moon_id) is not None:
            return False
    if moon_id in own_moon_index(acc):
        return True
    return False


def remember_hub_fs(target_id: str, eta_ts: float) -> None:
    """Zapisz cel i ETA FS księżyc→księżyc w Account."""
    dest = str(target_id or "").strip()
    eta = float(eta_ts or 0)
    if not dest or eta <= 0:
        return
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Any) -> bool:
        account.hub_fs_target_id = dest
        account.hub_fs_eta_ts = eta
        return True

    mutate_account(_apply, save=True)


def observe_hub_fs_from_fleets(fleets: list[dict[str, Any]] | None) -> bool:
    """
    Własny Stacjonuj (misja 4) między dwoma własnymi księżycami
    → hub_fs_target_id + hub_fs_eta_ts.
    """
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on

        if continuous_fs_on():
            return False
    except Exception:
        pass
    moons = own_moon_index()
    if not moons:
        return False
    best_eta = 0.0
    best_dest = ""
    now = time.time()
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        if int(fleet.get("mission_type") or 0) != 4:
            continue
        if fleet.get("return_flight"):
            continue
        if not fleet.get("origin_moon") or not fleet.get("dest_moon"):
            continue
        origin_id = moon_id_at_coords(str(fleet.get("origin_coords") or ""), moons)
        dest_id = moon_id_at_coords(str(fleet.get("dest_coords") or ""), moons)
        if not origin_id or not dest_id or origin_id == dest_id:
            continue
        arrival = float(fleet.get("arrival_time") or 0)
        if arrival <= 0:
            continue
        if arrival < now - 5:
            continue
        if arrival >= best_eta:
            best_eta = arrival
            best_dest = dest_id
    if not best_dest:
        return False
    remember_hub_fs(best_dest, best_eta)
    return True


def _live_fleets() -> list[dict[str, Any]]:
    """Surowa eventlista z pamięci — bez get_live_snapshot (tam jest expo home)."""
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        return list(get_snapshot().get("fleets") or [])
    except Exception:
        return []


def _fs_still_listed(target_id: str, fleets: list[dict[str, Any]] | None = None) -> bool:
    dest = str(target_id or "").strip()
    if not dest:
        return False
    moons = own_moon_index()
    dest_coords = str((moons.get(dest) or {}).get("coords") or "")
    rows = fleets if fleets is not None else _live_fleets()
    for fleet in rows:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        if int(fleet.get("mission_type") or 0) != 4:
            continue
        if fleet.get("return_flight"):
            continue
        if dest_coords:
            got = str(fleet.get("dest_coords") or "").strip().strip("[]").replace(" ", "")
            if got == dest_coords and fleet.get("dest_moon"):
                return True
        elif fleet.get("dest_moon") and fleet.get("origin_moon"):
            return True
    return False


def _copy_hub_state(src: Any, dst: Any) -> None:
    if dst is None or src is None or dst is src:
        return
    from backend.bot.game.account.model import Moon, copy_pending_transports, refresh_moon_views

    dst.active_hub_id = getattr(src, "active_hub_id", None)
    dst.hub_fs_target_id = getattr(src, "hub_fs_target_id", None)
    dst.hub_fs_eta_ts = getattr(src, "hub_fs_eta_ts", None)
    src_moons = getattr(src, "moons", None) or {}
    dst.moons = {str(mid): Moon(moon.to_dict()) for mid, moon in src_moons.items() if moon is not None}
    refresh_moon_views(dst)
    dst.pending_transports = copy_pending_transports(getattr(src, "pending_transports", None))


def _mark_hub_needs_sync(account: Any, hub_id: str) -> None:
    pid = str(hub_id or "").strip()
    if not pid:
        return
    from backend.bot.game.account.model import copy_pending_transports

    pending = copy_pending_transports(getattr(account, "pending_transports", None))
    sync = list(pending.get("needs_sync") or [])
    if pid not in sync:
        sync.append(pid)
    pending["needs_sync"] = sync
    account.pending_transports = pending


def reset_hub_notify_state() -> None:
    """Testy: zapomnij ostatni notify huba."""
    global _last_hub_notify_id
    _last_hub_notify_id = ""


def _notify_hub_switch(old_id: str, new_id: str) -> None:
    global _last_hub_notify_id
    from backend.bot.log import logger

    dest = str(new_id or "").strip()
    prev = str(old_id or "").strip()
    if not dest or dest == prev:
        return
    if dest == _last_hub_notify_id:
        return
    _last_hub_notify_id = dest
    logger.info("Hub: przełączono %s → %s", prev or "—", dest)
    try:
        logger.notify(
            "Hub: aktywny księżyc %s (było %s)",
            dest,
            prev or "—",
            kind="dispatch",
            fields={"Nowy hub": dest, "Poprzedni": prev or "—"},
        )
    except Exception:
        pass


def _switch_active_hub(account: Any, new_id: str, *, reason: str, notify: bool = True) -> None:
    from backend.bot.game.account.model import sync_hub_stock_from_moons

    dest = str(new_id or "").strip()
    if not dest:
        return
    old = str(getattr(account, "active_hub_id", "") or "").strip()
    account.active_hub_id = dest
    account.hub_fs_target_id = None
    account.hub_fs_eta_ts = None
    sync_hub_stock_from_moons(account)
    _mark_hub_needs_sync(account, dest)
    if not notify:
        return
    if old and old != dest:
        _notify_hub_switch(old, dest)
    elif not old:
        from backend.bot.log import logger

        logger.info("Hub: aktywny %s (%s)", dest, reason)


def _pick_fallback_hub(account: Any, current: str, settings: Any) -> str:
    moons = getattr(account, "moons", None) or {}
    stocks = {
        str(mid): moon.to_stock_dict()
        for mid, moon in moons.items()
        if moon is not None and str(mid or "").strip()
    }
    cur = str(current or "").strip()
    sync = ((getattr(account, "pending_transports", None) or {}).get("needs_sync") or [])
    if cur and cur in {str(x) for x in sync}:
        return cur
    if not stocks:
        return _manual_hub_id(settings) or current

    ranked: list[tuple[float, int, str]] = []
    for mid, row in stocks.items():
        pid = str(mid or "").strip()
        if not pid or not isinstance(row, dict):
            continue
        ranked.append((stock_value_321(row), _cargo_ships(row), pid))
    if not ranked:
        return _manual_hub_id(settings) or current
    ranked.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    best_val, best_ships, best_id = ranked[0]

    cur = str(current or "").strip()
    if not cur or cur not in stocks:
        return best_id or _manual_hub_id(settings)

    cur_row = stocks.get(cur) if isinstance(stocks.get(cur), dict) else {}
    cur_val = stock_value_321(cur_row)
    cur_ships = _cargo_ships(cur_row)
    if best_id == cur:
        return cur
    if cur_val < _EMPTY_VALUE and best_val > 0:
        return best_id
    if cur_val > 0 and best_val >= _HYSTERESIS * cur_val:
        return best_id
    if best_val == cur_val and best_ships > cur_ships:
        return best_id
    return cur


def _stored_hub_id(account: Any, settings: Any) -> str:
    current = str(getattr(account, "active_hub_id", "") or "").strip()
    if not current:
        current = str((getattr(account, "hub_stock", None) or {}).get("id") or "").strip()
    if not current:
        current = _manual_hub_id(settings)
    return current


def _hub_state_tuple(account: Any) -> tuple:
    pending = getattr(account, "pending_transports", None) or {}
    sync = tuple(str(x) for x in (pending.get("needs_sync") or []))
    return (
        str(getattr(account, "active_hub_id", "") or ""),
        str(getattr(account, "hub_fs_target_id", "") or ""),
        float(getattr(account, "hub_fs_eta_ts", None) or 0),
        str((getattr(account, "hub_stock", None) or {}).get("id") or ""),
        sync,
    )


def _apply_resolve(live: Any, settings: Any, now: float, *, notify: bool = True) -> tuple[str, bool]:
    """Przełącz hub na żywym Account. Zwraca (id, czy stan się zmienił). Bez zapisu na dysk."""
    before = _hub_state_tuple(live)
    current = _stored_hub_id(live, settings)

    target = str(getattr(live, "hub_fs_target_id", "") or "").strip()
    eta = getattr(live, "hub_fs_eta_ts", None)
    eta_f = float(eta or 0)
    if target and eta_f > 0:
        listed = _fs_still_listed(target)
        if now < eta_f:
            if not str(getattr(live, "active_hub_id", "") or "").strip() and current:
                live.active_hub_id = current
            hid = str(live.active_hub_id or current)
            return hid, before != _hub_state_tuple(live)
        # Po ETA: wylądował, albo lot zniknął z eventlisty.
        del listed
        _switch_active_hub(live, target, reason="FS", notify=notify)
        return target, before != _hub_state_tuple(live)

    picked = _pick_fallback_hub(live, current, settings)
    if not picked:
        picked = _manual_hub_id(settings)
    old = str(getattr(live, "active_hub_id", "") or "").strip()
    if picked and picked != old:
        if old:
            _switch_active_hub(live, picked, reason="3:2:1", notify=notify)
        else:
            live.active_hub_id = picked
            from backend.bot.game.account.model import sync_hub_stock_from_moons

            sync_hub_stock_from_moons(live)
    elif picked and not old:
        live.active_hub_id = picked
    hid = str(live.active_hub_id or picked or "")
    return hid, before != _hub_state_tuple(live)


def get_active_hub_id(account: Any, settings: Any) -> str:
    """
    Czysty odczyt id huba. Nigdy nie zapisuje account.json.
    manual: dispatch_hub_id z ustawień.
    auto: zapisany active_hub_id; gdy pusty — fallback 3:2:1 bez zapisu.
    Przełączenie po FS / histerezie robi reconcile_active_hub.
    Ciągły FS: hub = księżyc, na którym właśnie ląduje albo stoi FS.
    """
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

    if continuous_fs_on(settings):
        hid = current_fs_hub_id(account)
        if hid:
            return hid
    if hub_mode_of(settings) == "manual":
        return _manual_hub_id(settings)
    acc = _account_or_load(account)
    current = _stored_hub_id(acc, settings)
    if hub_in_flight(acc):
        return current
    if current:
        return current
    picked = _pick_fallback_hub(acc, current, settings)
    return picked or _manual_hub_id(settings)


def reconcile_active_hub(settings: Any, now: float | None = None) -> str:
    """
    Jedno miejsce zapisu active_hub_id: lądowanie FS albo histereza 3:2:1.
    mutate_account(..., save=True) tylko gdy stan faktycznie się zmienił.
    """
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

    if continuous_fs_on(settings):
        from backend.bot.game.account.store import load_account, mutate_account

        live = load_account()
        hid = current_fs_hub_id(live)
        if not hid:
            return ""
        live_id = str(getattr(live, "active_hub_id", "") or "").strip()
        fs_left = str(getattr(live, "hub_fs_target_id", "") or "").strip()
        if live_id == hid and not fs_left:
            return hid

        def _follow(account: Any) -> str:
            account.active_hub_id = hid
            account.hub_fs_target_id = None
            account.hub_fs_eta_ts = None
            return hid

        return str(mutate_account(_follow, save=True) or hid)
    if hub_mode_of(settings) == "manual":
        return _manual_hub_id(settings)
    moment = time.time() if now is None else float(now)
    observe_hub_fs_from_fleets(_live_fleets())

    from backend.bot.game.account.model import Account
    from backend.bot.game.account.store import load_account, mutate_account

    live = load_account()
    probe = Account.from_dict(live.to_dict())
    hid, changed = _apply_resolve(probe, settings, moment, notify=False)
    if not changed:
        return hid or get_active_hub_id(live, settings)

    def _apply(account: Any) -> str:
        new_id, _did = _apply_resolve(account, settings, moment)
        return str(new_id or "")

    return str(mutate_account(_apply, save=True) or "")


def _id_is_moon(hub_id: str, account: Any) -> bool:
    hid = str(hub_id or "").strip()
    if not hid:
        return False
    if account is not None:
        moons = getattr(account, "moons", None) or {}
        if hid in moons:
            return True
        if getattr(account, "planet", None) and account.planet(hid) is not None:
            return False
    if hid in own_moon_index(account):
        return True
    return False


def get_active_expedition_home_id(account: Any, settings: Any) -> str:
    """W auto: aktywny hub gdy to księżyc. W manual: expedition_home_planet_id."""
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on, expo_moon_id

    if continuous_fs_on(settings):
        pinned = expo_moon_id(settings, account)
        if pinned:
            return pinned
    if hub_mode_of(settings) == "manual":
        return str(getattr(settings, "expedition_home_planet_id", "") or "").strip()
    acc = _account_or_load(account)
    hub = get_active_hub_id(acc, settings)
    if hub and _id_is_moon(hub, acc):
        return hub
    return str(getattr(settings, "expedition_home_planet_id", "") or "").strip()


def planet_hub_fed(planet: Any, account: Any = None) -> bool:
    """
    Planeta dostaje dosył z huba: dosył włączony, aktywny hub inny niż ta planeta,
    planeta nie jest w dispatch_paused_planets.
    """
    del account
    from backend.bot.core.state.settings import settings

    if not bool(settings.dispatch_enabled):
        return False
    hub_id = get_active_hub_id(getattr(planet, "account", None), settings)
    if not hub_id:
        return False
    if str(getattr(planet, "id", "") or "") == str(hub_id):
        return False
    paused = settings.dispatch_paused_planets or []
    return str(getattr(planet, "id", "") or "") not in {str(x) for x in paused}
