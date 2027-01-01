"""Magazyn huba-księżyca: 0/h, kupka tylko z paska (doloty: transport / ekspo)."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.hub_resolve import get_active_hub_id, own_moon_index, pid_is_own_moon
from backend.bot.log import logger

_BAR_LOG_GAP_S = 60.0
_bar_log_at: dict[str, float] = {}
from backend.bot.game.account.model import (
    Account,
    copy_hub_stock,
    moon_stock_row,
    write_moon_stock,
)

_RES = ("metal", "crystal", "deuterium")


def hub_id() -> str:
    from backend.bot.game.account.store import load_account

    return get_active_hub_id(load_account(), settings)


def _hub_row(account: Account) -> dict[str, Any]:
    return copy_hub_stock(account.hub_stock)


def _moon_row(account: Account, pid: str) -> dict[str, Any]:
    moon = account.moon(pid) if hasattr(account, "moon") else (account.moons or {}).get(pid)
    if moon is not None:
        return moon.to_stock_dict()
    return moon_stock_row(account, pid)


def commit_moon_row(
    account: Account,
    moon_id: str,
    row: dict[str, Any],
    *,
    at: float,
    source: str,
    what: str = "kupka",
    prev_at: float | None = None,
    touch_scanned: bool = True,
) -> bool:
    """Jedyny zapis wiersza księżyca: bramka świeżości, potem at/ver."""
    from backend.bot.game.account.freshness import moon_write_allowed, next_ver

    mid = str(moon_id or "").strip()
    moment = float(at or 0)
    prev = _moon_row(account, mid)
    have = float(prev_at) if prev_at is not None else float(prev.get("at") or prev.get("scanned_at") or 0)
    if not moon_write_allowed(mid, moment, prev_at=have, source=source, what=what):
        return False
    body = dict(row or {})
    body["id"] = mid
    body["at"] = moment
    body["resources_at"] = moment
    if touch_scanned:
        body["scanned_at"] = moment
    else:
        body["scanned_at"] = float(prev.get("scanned_at") or 0) or moment
    body["ver"] = next_ver(prev.get("ver"))
    if "ships" not in body:
        body["ships"] = dict(prev.get("ships") or {}) if isinstance(prev.get("ships"), dict) else {}
        body["ships_at"] = float(prev.get("ships_at") or 0)
        body["ships_ver"] = int(prev.get("ships_ver") or 0)
    write_moon_stock(account, mid, body)
    return True


def save_moon_ships_on(
    account: Account,
    moon_id: str,
    ships: dict[str, int] | None,
    *,
    at: float,
    source: str,
) -> bool:
    """Jedyny zapis statków księżyca."""
    from backend.bot.game.account.freshness import moon_write_allowed, next_ver
    from backend.bot.game.account.model import Moon, refresh_moon_views

    mid = str(moon_id or "").strip()
    moment = float(at or 0)
    moon = account.moon(mid) if hasattr(account, "moon") else (account.moons or {}).get(mid)
    if moon is None and mid:
        moon = Moon({"planet_id": mid})
        account.moons[mid] = moon
    if moon is None:
        return False
    prev_at = float(getattr(moon, "ships_at", 0) or 0)
    if not moon_write_allowed(mid, moment, prev_at=prev_at, source=source, what="statki"):
        return False
    moon.ships = {str(key): int(value or 0) for key, value in (ships or {}).items()}
    moon.ships_at = moment
    moon.ships_ver = next_ver(getattr(moon, "ships_ver", 0))
    refresh_moon_views(account)
    return True


def subtract_moon_cargo_on(
    account: Account,
    moon_id: str,
    cargo: dict[str, int] | None,
    *,
    at: float,
    source: str,
) -> bool:
    """Odejmij ładunek z kupki księżyca — godzina wysyłki, nie skanu."""
    mid = str(moon_id or "").strip()
    prev = _moon_row(account, mid) or {"id": mid, "metal": 0, "crystal": 0, "deuterium": 0}
    add = cargo or {}
    row = dict(prev)
    row["metal"] = max(0, int(prev.get("metal") or 0) - max(0, int(add.get("metal") or 0)))
    row["crystal"] = max(0, int(prev.get("crystal") or 0) - max(0, int(add.get("crystal") or 0)))
    row["deuterium"] = max(0, int(prev.get("deuterium") or 0) - max(0, int(add.get("deuterium") or 0)))
    row["prev_metal"] = int(prev.get("metal") or 0)
    row["prev_crystal"] = int(prev.get("crystal") or 0)
    row["prev_deuterium"] = int(prev.get("deuterium") or 0)
    row["prev_scanned_at"] = float(prev.get("at") or prev.get("scanned_at") or 0)
    return commit_moon_row(
        account,
        mid,
        row,
        at=at,
        source=source,
        what="kupka",
        touch_scanned=False,
    )


def save_hub_bar(
    pid: str,
    metal: int,
    crystal: int,
    deuterium: int,
    *,
    storage_metal: int | None = None,
    storage_crystal: int | None = None,
    storage_deuterium: int | None = None,
    at: float | None = None,
    source: str = "pasek",
) -> bool:
    moon_id = str(pid or "").strip()
    if not moon_id:
        return False
    from backend.bot.game.account.store import mutate_account

    moment = time.time() if at is None else float(at or 0)

    def _apply(account: Account) -> bool:
        prev = _moon_row(account, moon_id)
        metal_i, crystal_i, deuterium_i = max(0, int(metal)), max(0, int(crystal)), max(0, int(deuterium))
        held = _hold_hub_pending(prev, metal_i, crystal_i, deuterium_i)
        if held is not None:
            metal_i, crystal_i, deuterium_i = held
        row: dict[str, Any] = {
            "id": moon_id,
            "metal": metal_i,
            "crystal": crystal_i,
            "deuterium": deuterium_i,
            "prev_metal": int(prev.get("metal") or 0),
            "prev_crystal": int(prev.get("crystal") or 0),
            "prev_deuterium": int(prev.get("deuterium") or 0),
            "prev_scanned_at": float(prev.get("scanned_at") or prev.get("at") or 0),
            "storage_metal": int(prev.get("storage_metal") or 0),
            "storage_crystal": int(prev.get("storage_crystal") or 0),
            "storage_deuterium": int(prev.get("storage_deuterium") or 0),
            "landed_keys": list(prev.get("landed_keys") or [])[-30:],
            "pending_lands": list(prev.get("pending_lands") or [])[-12:],
            "ships": dict(prev.get("ships") or {}) if isinstance(prev.get("ships"), dict) else {},
            "ships_at": float(prev.get("ships_at") or 0),
            "ships_ver": int(prev.get("ships_ver") or 0),
        }
        if storage_metal:
            row["storage_metal"] = int(storage_metal)
        if storage_crystal:
            row["storage_crystal"] = int(storage_crystal)
        if storage_deuterium:
            row["storage_deuterium"] = int(storage_deuterium)
        return commit_moon_row(account, moon_id, row, at=moment, source=source, what="kupka")

    return bool(mutate_account(_apply, save=True))


def save_from_bar(data: dict[str, Any] | None, *, source: str = "pasek") -> bool:
    if not data:
        return False
    pid = str(data.get("id") or "").strip()
    metal, crystal, deuterium = data.get("metal"), data.get("crystal"), data.get("deuterium")
    if not pid or metal is None or crystal is None or deuterium is None:
        return False
    if not pid_is_own_moon(pid):
        return False

    def _cap(key: str) -> int | None:
        raw = data.get(key)
        if raw is None:
            return None
        try:
            n = int(raw)
        except (TypeError, ValueError):
            return None
        return n if n > 0 else None

    scan_at = float(data.get("scanned_at") or 0) or time.time()
    ok = save_hub_bar(
        pid,
        int(metal),
        int(crystal),
        int(deuterium),
        storage_metal=_cap("storage_metal"),
        storage_crystal=_cap("storage_crystal"),
        storage_deuterium=_cap("storage_deuterium"),
        at=scan_at,
        source=source,
    )
    _log_bar_or_hub(
        pid,
        scan_at,
        accepted=bool(ok),
        source=source,
    )
    try:
        from backend.bot.game.fleet.fuel_wait import maybe_clear_fuel_wait

        maybe_clear_fuel_wait(pid, int(deuterium))
    except Exception:
        pass
    if ok:
        _clear_needs_sync_after_bar(pid)
    return ok


def _log_bar_or_hub(pid: str, scan_at: float, *, accepted: bool, source: str) -> None:
    """Pasek: raz na minutę. „skan huba” tylko gdy id = aktualny hub FS."""
    now = time.time()
    last = float(_bar_log_at.get(pid) or 0)
    if now - last < _BAR_LOG_GAP_S:
        return
    _bar_log_at[pid] = now
    hub = ""
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

        if continuous_fs_on():
            hub = str(current_fs_hub_id() or "")
    except Exception:
        hub = ""
    if hub and pid == hub:
        from backend.bot.game.account.freshness import log_hub_scan

        log_hub_scan(
            pid,
            scan_at,
            accepted=accepted,
            reason=f"moduł {source}" if accepted else f"zapis odrzucony ({source})",
        )
        return
    name = pid
    try:
        from backend.bot.game.account.store import load_account

        moon = load_account().moon(pid)
        if moon is not None:
            name = str(getattr(moon, "name", "") or pid)
    except Exception:
        name = pid
    logger.info("pasek księżyca %s %s", name, pid)


def _clear_needs_sync_after_bar(pid: str) -> None:
    """Udany pasek księżyca zdejmuje needs_sync — correct_planet_stocks widzi tylko planety."""
    moon_id = str(pid or "").strip()
    if not moon_id:
        return
    try:
        from backend.bot.game.fleet_watch.pending_transports import mark_planet_synced, planet_needs_sync

        if planet_needs_sync(moon_id):
            mark_planet_synced(moon_id)
    except Exception:
        pass


def fleet_scan_may_update_hub(moon_id: str, scan_at: float, *, force: bool = False) -> bool:
    """Skan starszy niż lądowanie albo sprzed confirm nie nadpisuje kupki huba."""
    mid = str(moon_id or "").strip()
    moment = float(scan_at or 0)
    if not mid or moment <= 0:
        return False
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, cycle_state

        if continuous_fs_on():
            state = cycle_state()
            standing = str(state.get("standing_id") or "")
            landed_at = float(state.get("landed_at") or 0)
            phase = str(state.get("phase") or "")
            from backend.bot.game.account.freshness import (
                format_hms,
                log_hub_scan,
                scan_older_than_landing,
            )

            if standing == mid and scan_older_than_landing(moment, landed_at):
                log_hub_scan(
                    mid,
                    moment,
                    accepted=False,
                    reason=f"skan starszy niż lądowanie FS {format_hms(landed_at)}",
                )
                return False
            if (
                not force
                and standing == mid
                and phase == "landed"
                and not bool(state.get("ships_confirmed"))
            ):
                logger.debug("hub skan: czekam na confirm FS — nie nadpisuję %s", mid)
                return False
    except Exception as exc:
        logger.debug("hub skan czas: %s", exc)
    try:
        from backend.bot.game.account.store import load_account

        account = load_account()
        moon = account.moon(mid) if hasattr(account, "moon") else None
        prev_at = 0.0
        if moon is not None:
            prev_at = max(
                float(getattr(moon, "at", 0) or 0),
                float(getattr(moon, "scanned_at", 0) or 0),
            )
        if prev_at > 0 and moment + 0.001 < prev_at:
            logger.debug("hub skan: starszy niż poprzedni — nie nadpisuję %s", mid)
            return False
    except Exception:
        pass
    return True


def save_from_fleet_scan(
    scan: dict[str, Any] | None,
    pid: str,
    *,
    force: bool = False,
    source: str = "flota",
) -> bool:
    if not scan:
        return False
    origin = str(scan.get("originPlanetId") or "").strip() or str(pid or "").strip()
    if not origin or not pid_is_own_moon(origin):
        return False
    scan_at = float(scan.get("scanned_at") or 0) or time.time()
    if not fleet_scan_may_update_hub(origin, scan_at, force=force):
        from backend.bot.game.account.freshness import log_hub_scan

        log_hub_scan(origin, scan_at, accepted=False, reason=f"moduł {source}")
        return False
    deut = int(scan.get("deuteriumOnPlanet") or 0)
    ok = save_hub_bar(
        origin,
        int(scan.get("metalOnPlanet") or 0),
        int(scan.get("crystalOnPlanet") or 0),
        deut,
        at=scan_at,
        source=source,
    )
    from backend.bot.game.account.freshness import log_hub_scan

    log_hub_scan(
        origin,
        scan_at,
        accepted=bool(ok),
        reason=f"moduł {source}" if ok else f"zapis odrzucony ({source})",
    )
    try:
        from backend.bot.game.fleet.fuel_wait import maybe_clear_fuel_wait

        maybe_clear_fuel_wait(origin, deut)
    except Exception:
        pass
    return ok


def _hub_near(stock: dict[str, int], target: dict[str, int], cargo: dict[str, int]) -> bool:
    for key in _RES:
        add = int(cargo.get(key) or 0)
        slack = max(2000, int(add * 0.05))
        if abs(int(stock.get(key) or 0) - int(target.get(key) or 0)) > slack:
            return False
    return True


def _hold_hub_pending(
    prev: dict[str, Any],
    metal: int,
    crystal: int,
    deuterium: int,
) -> tuple[int, int, int] | None:
    """Pasek księżyca jeszcze bez dolotu — nie cofaj kupki huba."""
    pending = [dict(row) for row in (prev.get("pending_lands") or []) if isinstance(row, dict)]
    if not pending:
        return None
    bar = {"metal": int(metal), "crystal": int(crystal), "deuterium": int(deuterium)}
    stock = {
        "metal": int(prev.get("metal") or 0),
        "crystal": int(prev.get("crystal") or 0),
        "deuterium": int(prev.get("deuterium") or 0),
    }
    now = time.time()
    kept = dict(stock)
    hold = False
    left: list[dict] = []
    for row in pending:
        at = float(row.get("at") or 0)
        if at > 0 and now - at > 45:
            continue
        cargo = {key: int(row.get(key) or 0) for key in _RES}
        base = {
            "metal": int(row.get("base_metal") or 0),
            "crystal": int(row.get("base_crystal") or 0),
            "deuterium": int(row.get("base_deuterium") or 0),
        }
        with_cargo = {key: base[key] + cargo[key] for key in _RES}
        if _hub_near(bar, with_cargo, cargo) or _hub_near(bar, stock, cargo):
            continue
        if _hub_near(bar, base, cargo):
            hold = True
            left.append(row)
            for key in _RES:
                kept[key] = max(kept[key], bar[key] + cargo[key])
            continue
    prev["pending_lands"] = left[-12:]
    if not hold:
        return None
    return kept["metal"], kept["crystal"], kept["deuterium"]


def _reapply_hub_pending(row: dict[str, Any]) -> bool:
    pending = [dict(item) for item in (row.get("pending_lands") or []) if isinstance(item, dict)]
    if not pending:
        return False
    stock = {
        "metal": int(row.get("metal") or 0),
        "crystal": int(row.get("crystal") or 0),
        "deuterium": int(row.get("deuterium") or 0),
    }
    now = time.time()
    changed = False
    left: list[dict] = []
    for item in pending:
        at = float(item.get("at") or 0)
        if at > 0 and now - at > 45:
            continue
        cargo = {key: int(item.get(key) or 0) for key in _RES}
        base = {
            "metal": int(item.get("base_metal") or 0),
            "crystal": int(item.get("base_crystal") or 0),
            "deuterium": int(item.get("base_deuterium") or 0),
        }
        with_cargo = {key: base[key] + cargo[key] for key in _RES}
        if _hub_near(stock, with_cargo, cargo):
            left.append(item)
            continue
        if _hub_near(stock, base, cargo):
            for key in _RES:
                stock[key] += cargo[key]
            changed = True
            left.append(item)
            continue
    row["pending_lands"] = left[-12:]
    row["metal"] = stock["metal"]
    row["crystal"] = stock["crystal"]
    row["deuterium"] = stock["deuterium"]
    return changed


def apply_moon_landed_on(account: Account, moon_id: str, coords: str) -> bool:
    """Dolot na własny księżyc dopisz do moon_stocks[pid] — bez wchodzenia na księżyc."""
    hid = str(moon_id or "").strip()
    hub_c = str(coords or "").strip().strip("[]").replace(" ", "")
    moon = account.moon(hid) if hasattr(account, "moon") else (account.moons or {}).get(hid)
    if not hub_c and moon is not None:
        hub_c = str(moon.coords or "").strip().strip("[]").replace(" ", "")
        if not hub_c and moon.parent_planet_id:
            parent = account.planet(moon.parent_planet_id)
            if parent is not None:
                hub_c = f"{int(parent.galaxy)}:{int(parent.system)}:{int(parent.position)}"
    row = _moon_row(account, hid)
    if not hid or not hub_c:
        return False
    if row and str(row.get("id") or "") not in ("", hid):
        return False
    if not row:
        row = {"id": hid, "metal": 0, "crystal": 0, "deuterium": 0}
    keys = [str(x) for x in (row.get("landed_keys") or []) if str(x)]
    scanned_at = float(row.get("scanned_at") or 0)
    metal = int(row.get("metal") or 0)
    crystal = int(row.get("crystal") or 0)
    deuterium = int(row.get("deuterium") or 0)
    pending = [dict(item) for item in (row.get("pending_lands") or []) if isinstance(item, dict)]
    changed = _reapply_hub_pending(row)
    if changed:
        metal = int(row.get("metal") or 0)
        crystal = int(row.get("crystal") or 0)
        deuterium = int(row.get("deuterium") or 0)
        pending = [dict(item) for item in (row.get("pending_lands") or []) if isinstance(item, dict)]
    try:
        from backend.bot.game.fleet_watch.store import landed_deliveries

        drops = landed_deliveries()
    except Exception:
        drops = []
    for drop in drops:
        if not drop.get("moon"):
            continue
        dest = str(drop.get("coords") or "").strip().strip("[]").replace(" ", "")
        if dest != hub_c:
            continue
        key = str(drop.get("key") or "").strip()
        if not key or key in keys:
            continue
        keys.append(key)
        changed = True
        at = float(drop.get("at") or 0)
        cargo = {
            "metal": int(drop.get("metal") or 0),
            "crystal": int(drop.get("crystal") or 0),
            "deuterium": int(drop.get("deuterium") or 0),
        }
        stock = {"metal": metal, "crystal": crystal, "deuterium": deuterium}
        base = dict(stock)
        already = False
        if scanned_at > 0 and at <= scanned_at:
            prev_at = float(row.get("prev_scanned_at") or 0)
            if prev_at > 0 and prev_at < at:
                base = {
                    "metal": int(row.get("prev_metal") or 0),
                    "crystal": int(row.get("prev_crystal") or 0),
                    "deuterium": int(row.get("prev_deuterium") or 0),
                }
                with_cargo = {name: base[name] + cargo[name] for name in _RES}
                already = _hub_near(stock, with_cargo, cargo)
        pending.append(
            {
                "key": key,
                "at": at,
                "metal": cargo["metal"],
                "crystal": cargo["crystal"],
                "deuterium": cargo["deuterium"],
                "base_metal": base["metal"],
                "base_crystal": base["crystal"],
                "base_deuterium": base["deuterium"],
            }
        )
        if already:
            continue
        metal += cargo["metal"]
        crystal += cargo["crystal"]
        deuterium += cargo["deuterium"]
    if not changed:
        return False
    now = time.time()
    row["metal"] = max(0, metal)
    row["crystal"] = max(0, crystal)
    row["deuterium"] = max(0, deuterium)
    row["landed_keys"] = keys[-30:]
    row["pending_lands"] = pending[-12:]
    if not commit_moon_row(
        account,
        hid,
        row,
        at=now,
        source="dolot",
        what="kupka",
        touch_scanned=False,
    ):
        return False
    try:
        from backend.bot.game.account.dispatch_audit import audit

        audit(
            "land",
            planet=hid,
            name="hub",
            moon=True,
            stock={"metal": row["metal"], "crystal": row["crystal"], "deuterium": row["deuterium"]},
        )
    except Exception:
        pass
    return True


def apply_hub_landed_on(account: Account, hub: Any) -> bool:
    """Dolot na księżyc huba dopisz do ostatniego skanu — bez wchodzenia na hub."""
    if hub is None or not bool(getattr(hub, "is_moon", False)):
        return False
    hid = str(getattr(hub, "id", "") or "").strip()
    hub_c = f"{int(hub.galaxy)}:{int(hub.system)}:{int(hub.position)}"
    return apply_moon_landed_on(account, hid, hub_c)


def apply_all_moon_landed_on(account: Account) -> bool:
    """Doloty transportów na każdy własny księżyc → moon_stocks[pid]."""
    changed = False
    moons = account.moons or {}
    if moons:
        for mid, moon in moons.items():
            coords = str(getattr(moon, "coords", "") or "")
            if apply_moon_landed_on(account, str(mid), coords):
                changed = True
        return changed
    index = own_moon_index(account)
    for mid, info in index.items():
        if apply_moon_landed_on(account, mid, str(info.get("coords") or "")):
            changed = True
    return changed


def apply_hub_landed(hub: Any) -> None:
    """Osobne wywołanie (stare ścieżki) — i tak idzie przez mutate_account."""
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Account) -> bool:
        return apply_hub_landed_on(account, hub)

    mutate_account(_apply, save=True)


def moon_hub_stock(hub: Any, account: Account | None = None) -> dict[str, int] | None:
    """Kupka z ostatniego skanu, gdy hub to księżyc. None = nie księżyc."""
    if hub is None or not bool(getattr(hub, "is_moon", False)):
        return None
    hid = str(getattr(hub, "id", "") or "")
    if account is None:
        from backend.bot.game.account.store import load_account

        account = load_account()
    moon = account.moon(hid) if hasattr(account, "moon") else (account.moons or {}).get(hid)
    if moon is None:
        return {key: 0 for key in _RES}
    from backend.bot.game.account.freshness import entry_at, hub_entry_fresh

    at = entry_at(moon.to_stock_dict(), "scanned_at")
    if not hub_entry_fresh(hid, at, what="kupka"):
        return {key: 0 for key in _RES}
    return {
        "metal": int(moon.metal),
        "crystal": int(moon.crystal),
        "deuterium": int(moon.deuterium),
    }


def _coords_key(text: str) -> str:
    return str(text or "").strip().strip("[]")


def fleets_hub_status(
    fleets: list[dict[str, Any]] | None,
    trips: list[dict[str, Any]] | None,
) -> dict[str, Any] | None:
    """Stan huba na kartę Floty: kupka, doloty, ekspo (księżyc = 0/h)."""
    from backend.bot.game.account.dispatch import find_hub
    from backend.bot.game.account.hub_queue import hub_pool, hub_reserve, hub_stock
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet_watch.parser import is_moon_label
    from backend.bot.game.fleet_watch.store import (
        _cargo_delivery_coords,
        _delivery_is_moon,
        _is_pos16,
    )

    account = load_account()
    hub = find_hub(account)
    if hub is None:
        hid = hub_id()
        bar = moon_stock_row(account, hid) or _hub_row(account)
        if not hid or str(bar.get("id") or "") != hid:
            return None
        reserve = hub_reserve()
        metal = int(bar.get("metal") or 0)
        crystal = int(bar.get("crystal") or 0)
        deuterium = int(bar.get("deuterium") or 0)
        return {
            "id": hid,
            "name": "Hub (k)",
            "coords": "",
            "is_moon": True,
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
            "pool_metal": max(0, metal - int(reserve["metal"])),
            "pool_crystal": max(0, crystal - int(reserve["crystal"])),
            "pool_deuterium": max(0, deuterium - int(reserve["deuterium"])),
            "reserve_metal": int(reserve["metal"]),
            "reserve_crystal": int(reserve["crystal"]),
            "reserve_deuterium": int(reserve["deuterium"]),
            "storage_metal": int(bar.get("storage_metal") or 0),
            "storage_crystal": int(bar.get("storage_crystal") or 0),
            "storage_deuterium": int(bar.get("storage_deuterium") or 0),
            "hourly_metal": 0,
            "hourly_crystal": 0,
            "hourly_deuterium": 0,
            "scanned_at": float(bar.get("scanned_at") or 0),
            "incoming_n": 0,
            "incoming_metal": 0,
            "incoming_crystal": 0,
            "incoming_deuterium": 0,
            "incoming_next_at": 0,
            "outgoing_n": 0,
            "expo_n": 0,
            "expo_next_at": 0,
            "note": "0/h — tylko transport i ekspo · czekam na pasek planet",
        }

    stock = hub_stock(account, hub)
    reserve = hub_reserve()
    pool = hub_pool(account, hub)
    hub_c = f"{hub.galaxy}:{hub.system}:{hub.position}"
    now = int(time.time())

    scanned_at = 0.0
    storage = {key: 0 for key in _RES}
    hourly = {key: 0 for key in _RES}
    if hub.is_moon:
        bar = moon_stock_row(account, str(hub.id)) or _hub_row(account)
        if str(bar.get("id") or "") == str(hub.id):
            scanned_at = float(bar.get("scanned_at") or 0)
            for key in _RES:
                storage[key] = int(bar.get(f"storage_{key}") or 0)
    else:
        planet = account.planet(str(hub.id))
        if planet is not None:
            scanned_at = float(planet.bar_at or planet.resources_at or 0)
            seen = planet.storage_seen or planet.storage or {}
            for key in _RES:
                storage[key] = int(seen.get(key) or 0)
            prod = planet.hourly or planet.hourly_potential or {}
            for key in _RES:
                hourly[key] = int(prod.get(key) or 0)

    in_n = 0
    in_res = {key: 0 for key in _RES}
    next_in = 0
    out_n = 0
    for fleet in fleets or []:
        mission = int(fleet.get("mission_type") or 0)
        arrival = int(fleet.get("arrival_time") or 0)
        if arrival and arrival <= now:
            continue
        if mission == 15:
            continue
        if mission not in (3, 4):
            continue
        dest = _coords_key(_cargo_delivery_coords(fleet))
        dest_moon = bool(_delivery_is_moon(fleet))
        origin = _coords_key(fleet.get("origin_coords"))
        origin_moon = bool(fleet.get("origin_moon")) or is_moon_label(
            fleet.get("origin_name")
        )
        returning = bool(fleet.get("return_flight"))
        if dest == hub_c and dest_moon == bool(hub.is_moon):
            in_n += 1
            cargo = fleet.get("cargo") if isinstance(fleet.get("cargo"), dict) else {}
            for key in _RES:
                in_res[key] += max(0, int(cargo.get(key) or 0))
            if arrival and (not next_in or arrival < next_in):
                next_in = arrival
            continue
        if (
            mission == 3
            and not returning
            and origin == hub_c
            and origin_moon == bool(hub.is_moon)
        ):
            out_n += 1

    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id

    expo_home = get_active_expedition_home_id(account, settings)
    expo_on_hub = bool(expo_home) and expo_home == str(hub.id)
    expo_n = 0
    expo_next = 0
    if expo_on_hub:
        for trip in trips or []:
            if int(trip.get("mission_type") or 0) != 15:
                continue
            if str(trip.get("phase") or "") == "done":
                continue
            origin = _coords_key(trip.get("origin_coords"))
            dest = _coords_key(trip.get("dest_coords"))
            home = origin if not _is_pos16(origin) else dest
            if home != hub_c:
                continue
            expo_n += 1
            ret = trip.get("return") if isinstance(trip.get("return"), dict) else {}
            at = int(ret.get("arrival_time") or 0)
            if at and (not expo_next or at < expo_next):
                expo_next = at

    empty = all(int(stock[key]) <= 0 for key in _RES)
    note_parts: list[str] = []
    if hub.is_moon:
        note_parts.append("0/h — tylko transport i ekspo")
        if empty and in_n == 0:
            note_parts.append("stoi — pusto")
    else:
        note_parts.append(
            f"{hourly['metal']}/h · {hourly['crystal']}/h · {hourly['deuterium']}/h"
        )
    if in_n:
        note_parts.append(f"dolot {in_n} trans.")
    if expo_n:
        note_parts.append(f"{expo_n} ekspo")
    if out_n:
        note_parts.append(f"TAM {out_n}")

    return {
        "id": hub.id,
        "name": hub.name,
        "coords": hub_c,
        "is_moon": bool(hub.is_moon),
        "metal": int(stock["metal"]),
        "crystal": int(stock["crystal"]),
        "deuterium": int(stock["deuterium"]),
        "pool_metal": int(pool["metal"]),
        "pool_crystal": int(pool["crystal"]),
        "pool_deuterium": int(pool["deuterium"]),
        "reserve_metal": int(reserve["metal"]),
        "reserve_crystal": int(reserve["crystal"]),
        "reserve_deuterium": int(reserve["deuterium"]),
        "storage_metal": int(storage["metal"]),
        "storage_crystal": int(storage["crystal"]),
        "storage_deuterium": int(storage["deuterium"]),
        "hourly_metal": int(hourly["metal"]),
        "hourly_crystal": int(hourly["crystal"]),
        "hourly_deuterium": int(hourly["deuterium"]),
        "scanned_at": scanned_at,
        "incoming_n": in_n,
        "incoming_metal": int(in_res["metal"]),
        "incoming_crystal": int(in_res["crystal"]),
        "incoming_deuterium": int(in_res["deuterium"]),
        "incoming_next_at": next_in,
        "outgoing_n": out_n,
        "expo_n": expo_n,
        "expo_next_at": expo_next,
        "note": " · ".join(note_parts),
    }
