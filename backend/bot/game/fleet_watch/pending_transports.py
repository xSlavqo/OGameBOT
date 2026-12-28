"""
Trwałe TAM-transporty (ładunek) — pole Account.pending_transports.

Po restarcie: lot nadal na eventliście → śledź dalej;
zniknął (dolot przy wyłączonym bocie) → needs_sync, bez dopisywania ładunku.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.account.model import Account, copy_pending_transports
from backend.bot.log import logger

_startup_done = False
_SYNC_RETRY_S = 30.0
_sync_retry_at: dict[str, float] = {}


def reset_sync_retry_state() -> None:
    """Testy: zapomnij backoff nieudanego sync."""
    _sync_retry_at.clear()


def _pending(account: Account) -> dict[str, Any]:
    data = copy_pending_transports(account.pending_transports)
    account.pending_transports = data
    return data


def planet_needs_sync_on(account: Account, planet_id: str) -> bool:
    pid = str(planet_id or "").strip()
    if not pid:
        return False
    sync = (account.pending_transports or {}).get("needs_sync") or []
    return pid in {str(x) for x in sync}


def planet_needs_sync(planet_id: str) -> bool:
    from backend.bot.game.account.store import load_account

    return planet_needs_sync_on(load_account(), planet_id)


def needs_sync_ids() -> list[str]:
    from backend.bot.game.account.store import load_account

    return list((load_account().pending_transports or {}).get("needs_sync") or [])


def _planet_id_for_coords(coords: str) -> str:
    from backend.bot.game.account.store import load_account

    return _planet_id_on_account(load_account(), coords)


def _planet_id_on_account(account, coords: str) -> str:
    gsp = _coords_tuple(coords)
    if not gsp:
        return ""
    for planet in account.planets.values():
        if (int(planet.galaxy), int(planet.system), int(planet.position)) == gsp:
            return str(planet.id)
    return ""


def _coords_tuple(coords: str) -> tuple[int, int, int] | None:
    text = str(coords or "")
    parts = []
    buf = ""
    for ch in text:
        if ch.isdigit():
            buf += ch
        elif buf:
            parts.append(int(buf))
            buf = ""
    if buf:
        parts.append(int(buf))
    if len(parts) < 3:
        return None
    return (parts[0], parts[1], parts[2])


def _is_tracked(fleet: dict[str, Any]) -> bool:
    if int(fleet.get("mission_type") or 0) != 3:
        return False
    if fleet.get("return_flight"):
        return False
    if fleet.get("relation") == "hostile":
        return False
    return True


def _drop_provisional(trans: dict[str, Any], planet_id: str, coords: str) -> None:
    """Wpis `send:…` z chwili wysyłki — eventlista da prawdziwy klucz."""
    pid = str(planet_id or "").strip()
    dest = str(coords or "").strip()
    for key, row in list(trans.items()):
        if not str(key).startswith("send:"):
            continue
        same_pid = pid and str(row.get("planet_id") or "") == pid
        same_coords = dest and str(row.get("coords") or "") == dest
        if same_pid or same_coords:
            trans.pop(key, None)


def persist_from_fleets(fleets: list[dict[str, Any]]) -> None:
    """Dopisz / odśwież TAM z ładunkiem (eventlista albo skan po wysyłce)."""
    from backend.bot.game.account.store import mutate_account
    from backend.bot.game.fleet_watch.store import _resource_drop, get_fleet_key

    def _apply(account: Account) -> bool:
        data = _pending(account)
        trans = data["transports"]
        changed = False
        for fleet in fleets or []:
            if not _is_tracked(fleet):
                continue
            drop = _resource_drop(fleet)
            if drop is None or drop.get("moon"):
                continue
            key = str(get_fleet_key(fleet) or "").strip()
            if not key:
                continue
            pid = _planet_id_on_account(account, str(drop.get("coords") or ""))
            coords = str(drop.get("coords") or "")
            _drop_provisional(trans, pid, coords)
            trans[key] = {
                "key": key,
                "planet_id": pid,
                "coords": coords,
                "eta": float(drop.get("at") or 0),
                "metal": int(drop.get("metal") or 0),
                "crystal": int(drop.get("crystal") or 0),
                "deuterium": int(drop.get("deuterium") or 0),
            }
            changed = True
        if changed:
            data["transports"] = trans
            account.pending_transports = data
        return changed

    changed = bool(mutate_account(_apply, save=False))
    if changed:
        from backend.bot.game.account.store import persist_account

        persist_account()


def merge_pending_into_fleets(fleets: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gdy dymka nie ma w DOM, weź ładunek z konta — śledzenie w RAM jak przed restartem."""
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet_watch.store import get_fleet_key

    trans = (load_account().pending_transports or {}).get("transports") or {}
    if not trans:
        return list(fleets or [])
    out: list[dict[str, Any]] = []
    for fleet in fleets or []:
        row = dict(fleet)
        key = str(get_fleet_key(row) or "").strip()
        saved = trans.get(key) if key else None
        cargo = row.get("cargo") if isinstance(row.get("cargo"), dict) else {}
        has = any(int(cargo.get(k) or 0) > 0 for k in cargo)
        if saved and not has:
            row["cargo"] = {
                "Metal": int(saved.get("metal") or 0),
                "Kryształ": int(saved.get("crystal") or 0),
                "Deuter": int(saved.get("deuterium") or 0),
            }
        out.append(row)
    return out


def reconcile_startup(fleets: list[dict[str, Any]]) -> None:
    """
    Pierwszy udany odczyt eventlisty po starcie procesu.
    Brak wiersza = dolot przy wyłączonym bocie → needs_sync, bez doliczania.
    """
    global _startup_done
    from backend.bot.game.account.store import load_account, mutate_account
    from backend.bot.game.fleet_watch.store import get_fleet_key

    if _startup_done:
        return

    stale_box: dict[str, Any] = {"rows": []}

    def _apply(account: Account) -> bool:
        global _startup_done
        data = _pending(account)
        trans = data["transports"]
        if not trans:
            _startup_done = True
            return False
        now = time.time()
        live_rows = list(fleets or [])
        if not live_rows:
            still_flying = any(float(row.get("eta") or 0) > now + 30 for row in trans.values())
            if still_flying:
                return False
        _startup_done = True
        live = {str(get_fleet_key(f) or "") for f in live_rows}
        live.discard("")
        sync = list(data.get("needs_sync") or [])
        stale: list[dict[str, Any]] = []
        for key, row in list(trans.items()):
            if key in live:
                continue
            pid = str(row.get("planet_id") or "").strip() or _planet_id_on_account(
                account, str(row.get("coords") or "")
            )
            planet = account.planet(pid) if pid else None
            if planet is not None and key in (planet.landed_keys or []):
                trans.pop(key, None)
                continue
            if pid:
                row["planet_id"] = pid
                trans[key] = row
                if pid not in sync:
                    sync.append(pid)
            stale.append(row)
        data["transports"] = trans
        data["needs_sync"] = sync
        account.pending_transports = data
        stale_box["rows"] = stale
        return True

    wrote = bool(mutate_account(_apply, save=False))
    if wrote:
        from backend.bot.game.account.store import persist_account

        persist_account()
    stale = list(stale_box.get("rows") or [])
    if not stale:
        return
    names: list[str] = []
    account = load_account()
    seen: set[str] = set()
    for row in stale:
        pid = str(row.get("planet_id") or "")
        if pid in seen:
            continue
        seen.add(pid)
        planet = account.planet(pid) if pid else None
        label = str((planet.name if planet is not None else "") or pid or row.get("coords") or "?")
        names.append(label)
        logger.notify(
            "Dolot offline: %s — wymuszam sync paska (nie dopisuję ładunku)",
            label,
            kind="dispatch",
        )
    logger.notify(
        "Start: zaległy dolot, sync planet: %s",
        ", ".join(names),
        kind="dispatch",
    )


def remove_transport_on(account: Account, key: str) -> bool:
    k = str(key or "").strip()
    if not k:
        return False
    data = _pending(account)
    if k not in (data.get("transports") or {}):
        return False
    data["transports"].pop(k, None)
    account.pending_transports = data
    return True


def remove_transport(key: str) -> None:
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Account) -> None:
        remove_transport_on(account, key)

    mutate_account(_apply, save=True)


def mark_planet_synced_on(account: Account, planet_id: str) -> bool:
    """Po odczycie paska: zdejmij needs_sync i wpisy TAM na tę planetę."""
    pid = str(planet_id or "").strip()
    if not pid:
        return False
    data = _pending(account)
    sync = [x for x in (data.get("needs_sync") or []) if str(x) != pid]
    trans = {
        k: v
        for k, v in (data.get("transports") or {}).items()
        if str(v.get("planet_id") or "") != pid
    }
    if sync == list(data.get("needs_sync") or []) and trans == data.get("transports"):
        return False
    data["needs_sync"] = sync
    data["transports"] = trans
    account.pending_transports = data
    logger.info("Sync po dolocie offline: %s — pasek zapisany, needs_sync zdjęte", pid)
    return True


def mark_planet_synced(planet_id: str) -> None:
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Account) -> None:
        mark_planet_synced_on(account, planet_id)

    mutate_account(_apply, save=True)


def _due_sync_ids(now: float | None = None) -> list[str]:
    ts = time.time() if now is None else float(now)
    out: list[str] = []
    for raw in needs_sync_ids():
        pid = str(raw or "").strip()
        if not pid:
            continue
        if float(_sync_retry_at.get(pid) or 0) > ts:
            continue
        out.append(pid)
    return out


def tick_stale_landing_sync(context) -> dict[str, Any]:
    """Wejdź na planetę z needs_sync i odczytaj pasek. Jedna planeta na tick."""
    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.game.expeditions.ui import switch_home_planet

    waiting = needs_sync_ids()
    if not waiting:
        return {"ok": True, "reason": "idle"}
    pids = _due_sync_ids()
    if not pids:
        return {"ok": True, "reason": "backoff"}
    try:
        from backend.bot.game.expeditions import expeditions_busy

        if expeditions_busy():
            return {"ok": True, "reason": "expo_busy"}
    except Exception:
        pass
    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        return {"ok": False, "reason": "no_url"}
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}
    pid = pids[0]
    logger.info("Sync po dolocie offline: wchodzę na planetę %s", pid)
    switch_home_planet(page, pid)
    from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

    bar = None
    if planet_needs_sync(pid):
        bar = read_resource_bar(page)
        apply_resource_bar_correction(bar, page=page)
        bar_id = str((bar or {}).get("id") or "").strip()
        if bar_id == pid and planet_needs_sync(pid):
            mark_planet_synced(pid)
    if planet_needs_sync(pid):
        _sync_retry_at[pid] = time.time() + _SYNC_RETRY_S
        logger.info(
            "Sync po dolocie offline: %s — pasek niezdjęty, ponowię za %.0fs",
            pid,
            _SYNC_RETRY_S,
        )
        return {"ok": False, "reason": "sync_retry", "planet_id": pid}
    _sync_retry_at.pop(pid, None)
    return {"ok": True, "reason": "visited", "planet_id": pid}


def startup_reconciled() -> bool:
    return _startup_done
