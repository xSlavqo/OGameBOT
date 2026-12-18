"""Konto kalkulatora w runtime/account.json. Odczyt zawsze ze świeżego pliku."""

from __future__ import annotations

import time
from datetime import datetime, timezone
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.account.origin import apply_origin
from backend.bot.log import logger

ACCOUNT_PATH = PROJECT_DIR / "runtime" / "account.json"


def load_account() -> Account:
    raw = load_file(ACCOUNT_PATH) or {}
    if not raw:
        return Account()
    return Account.from_dict(raw)


def save_account(account: Account) -> None:
    save_file_atomic(ACCOUNT_PATH, account.to_dict())


# Solo planeta: pasek po syncu obiektów (nie przed — inaczej brak planety w account).
SOLO_BAR_GAP_S = 30.0
_MIN_SOLO_BAR_GAP_S = SOLO_BAR_GAP_S
_last_solo_bar_at = 0.0


def correct_planet_stocks(
    planet_id: str, metal: int, crystal: int, deuterium: int, now: float | None = None
) -> bool:
    """Pasek gry → kupka na obiekcie planety (+ zapis pliku). True gdy zapisano."""
    account = load_account()
    planet = account.planet(str(planet_id or ""))
    if planet is None:
        return False
    moment = time.time() if now is None else float(now)
    planet.metal = int(metal)
    planet.crystal = int(crystal)
    planet.deuterium = int(deuterium)
    planet.resources_at = moment
    account.bar_synced_at = moment
    save_account(account)
    return True


def tick_solo_resource_bar(context) -> dict[str, Any]:
    """
    Jedna planeta na pasku → odczyt górnego paska surowców co 30 s
    (albo od razu, gdy kupka w obiekcie jest zerowa).
    Wiele planet: kupka przy swapie w switch_home_planet.
    """
    global _last_solo_bar_at
    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.game.expeditions.ui import read_resource_bar, apply_resource_bar_correction
    from backend.bot.game.planet_watch.store import get_planets_snapshot

    snap = get_planets_snapshot()
    rows = list(snap.get("planets") or [])
    if len(rows) != 1:
        return {"ok": True, "reason": "multi_or_empty", "corrected": False}

    account = load_account()
    if len(account.planets) != 1:
        return {"ok": True, "reason": "account_not_solo", "corrected": False}

    planet = next(iter(account.planets.values()))
    stocks_empty = int(planet.metal or 0) + int(planet.crystal or 0) + int(planet.deuterium or 0) <= 0
    now = time.time()
    if not stocks_empty and now - _last_solo_bar_at < SOLO_BAR_GAP_S:
        return {"ok": True, "reason": "throttle", "corrected": False}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page", "corrected": False}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game", "corrected": False}

    data = read_resource_bar(page)
    # Solo: jak id z DOM nie wstanie, i tak zapisz na jedyną planetę w account.
    ok = apply_resource_bar_correction(data, fallback_planet_id=str(planet.id), page=page)
    if not ok:
        logger.debug(
            "pasek surowców: nie zapisano (bar=%s account=%s)",
            data,
            planet.id,
        )
        return {"ok": False, "reason": "bar_unread_or_unknown_planet", "corrected": False, "bar": data}
    _last_solo_bar_at = now
    pid = str((data or {}).get("id") or planet.id)
    account_after = load_account()
    planet_after = account_after.planet(pid)
    logger.info(
        "Pasek surowców → %s: M=%s K=%s D=%s eco=×%s hourly=%s",
        pid,
        (data or {}).get("metal"),
        (data or {}).get("crystal"),
        (data or {}).get("deuterium"),
        account_after.economy_speed,
        planet_after.hourly if planet_after else None,
    )
    return {"ok": True, "reason": "corrected", "corrected": True, "planet_id": pid}


def tick_account(now: float | None = None) -> Account:
    """Co obieg: dociąg surowców/kolejki lokalnie z obiektów konta."""
    account = load_account()
    if not account.planets:
        return account
    moment = time.time() if now is None else now
    account.advance(moment)
    save_account(account)
    return account


def import_origin_export(export: dict[str, Any]) -> Account:
    previous = load_account()
    account = apply_origin(export, previous=previous)
    account.archived_planets = {
        pid: dict(row) for pid, row in previous.archived_planets.items()
    }
    # Aktywne z Origin nie siedzą w archiwum.
    for pid in list(account.archived_planets):
        if pid in account.planets:
            del account.archived_planets[pid]
    account.imported_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not account.exported_at:
        account.exported_at = account.imported_at
    save_account(account)
    return account


def _coords_parts(coords: str) -> tuple[int, int, int]:
    text = str(coords or "").strip().strip("[]")
    parts = text.split(":")
    if len(parts) != 3:
        return 0, 0, 0
    try:
        return int(parts[0]), int(parts[1]), int(parts[2])
    except ValueError:
        return 0, 0, 0


def _archive_planet(account: Account, pid: str) -> None:
    planet = account.planets.pop(pid, None)
    if planet is None:
        return
    row = planet.to_dict()
    row["archived_at"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    account.archived_planets[pid] = row
    logger.info("Planeta zarchiwizowana (znikła z paska): %s [%s]", planet.name, pid)


def _restore_or_create(
    account: Account, pid: str, name: str, g: int, s: int, p: int
) -> Planet:
    archived = account.archived_planets.pop(pid, None)
    if archived is not None:
        body = dict(archived)
        body.pop("archived_at", None)
        body["id"] = pid
        if name:
            body["name"] = name
        if g:
            body["galaxy"], body["system"], body["position"] = g, s, p
        planet = Planet(body, account)
        account.planets[pid] = planet
        logger.info("Planeta przywrócona z archiwum: %s [%s]", planet.name, pid)
        return planet
    body = {"id": pid, "name": name, "galaxy": g, "system": s, "position": p}
    planet = Planet(body, account)
    account.planets[pid] = planet
    return planet


def sync_planets_from_watch() -> Account:
    """Pasek → aktywne obiekty. Zniknięte → archiwum; powrót → przywrócenie. Bez surowców."""
    from backend.bot.game.planet_watch.store import get_planets_snapshot

    snap = get_planets_snapshot()
    rows = list(snap.get("planets") or [])
    # Pusty live nie archiwizuje wszystkiego (throttle / brak karty).
    if not rows:
        return load_account()
    if str(snap.get("source") or "") not in ("live", "memory"):
        return load_account()

    account = load_account()
    changed = False
    seen: set[str] = set()

    for row in rows:
        pid = str(row.get("planet_id") or "").strip()
        if not pid:
            continue
        seen.add(pid)
        name = str(row.get("name") or "").strip() or "?"
        coords = str(row.get("coords") or "").strip()
        g, s, p = _coords_parts(coords)
        planet = account.planet(pid)
        if planet is None:
            _restore_or_create(account, pid, name, g, s, p)
            changed = True
            continue
        if name and planet.name != name:
            planet.name = name
            changed = True
        if g and (planet.galaxy, planet.system, planet.position) != (g, s, p):
            planet.galaxy = g
            planet.system = s
            planet.position = p
            changed = True

    # Tylko przy świeżym live — pamięć też ma pełną listę z ostatniego odczytu.
    for pid in list(account.planets):
        if pid not in seen:
            _archive_planet(account, pid)
            changed = True

    if changed:
        save_account(account)
    return account
