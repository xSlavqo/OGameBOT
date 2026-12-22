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


def save_account_keep_stocks(account: Account) -> None:
    """Zapis skanu / temp / kolejki. Kupka zostaje z pliku — pasek jej nie cofamy."""
    disk = load_account()
    if disk.resources_at:
        account.resources_at = disk.resources_at
    if disk.bar_synced_at:
        account.bar_synced_at = disk.bar_synced_at
    if disk.bar_interval_s:
        account.bar_interval_s = disk.bar_interval_s
    for pid, planet in account.planets.items():
        saved = disk.planet(pid)
        if saved is None:
            continue
        at = float(saved.resources_at or 0) or time.time()
        planet.snap_stocks(saved.metal, saved.crystal, saved.deuterium, at=at)
        planet._resource_frac = {
            "metal": float(saved._resource_frac.get("metal") or 0),
            "crystal": float(saved._resource_frac.get("crystal") or 0),
            "deuterium": float(saved._resource_frac.get("deuterium") or 0),
        }
        planet.energy_left = saved.energy_left
        if saved.storage_seen:
            planet.storage_seen = dict(saved.storage_seen)
        planet.bar_at = float(saved.bar_at or 0)
        planet.landed_keys = list(saved.landed_keys or [])
        planet.recalc()
    save_account(account)


# Sync paska: pierwszy od razu, potem losowo 2–5 min (po ludzku).
BAR_GAP_MIN_S = 2 * 60.0
BAR_GAP_MAX_S = 5 * 60.0
_next_bar_at = 0.0

# Poniżej tego (szt. surowca) różnica obiekt↔pasek traktowana jako szum.
_BAR_DRIFT_MIN = 50


def _roll_bar_gap_s() -> float:
    import random

    return float(random.uniform(BAR_GAP_MIN_S, BAR_GAP_MAX_S))


def request_bar_sync_soon(delay_s: float = 2.0) -> dict[str, Any]:
    """WWW: kolejny odczyt paska za delay_s (domyślnie 2 s)."""
    global _next_bar_at
    delay = max(0.5, float(delay_s))
    now = time.time()
    _next_bar_at = now + delay
    account = load_account()
    account.bar_synced_at = now
    account.bar_interval_s = int(round(delay))
    save_account(account)
    logger.info("Pasek: sync za %.0f s (przycisk WWW)", delay)
    return {
        "ok": True,
        "in_s": delay,
        "bar_synced_at": now,
        "bar_interval_s": int(round(delay)),
    }


def correct_planet_stocks(
    planet_id: str,
    metal: int,
    crystal: int,
    deuterium: int,
    now: float | None = None,
    *,
    energy: int | None = None,
    next_gap_s: float | None = None,
    storage_metal: int | None = None,
    storage_crystal: int | None = None,
    storage_deuterium: int | None = None,
) -> bool:
    """
    Sync paska → jedyny hard overwrite kupki na obiekcie.
    Pojemność z paska wchodzi przed dociągiem, żeby lokalny przyrost nie ucinał na 10 000.
    """
    account = load_account()
    planet = account.planet(str(planet_id or ""))
    if planet is None:
        return False
    moment = time.time() if now is None else float(now)
    if storage_metal or storage_crystal or storage_deuterium:
        planet.set_storage_seen(storage_metal, storage_crystal, storage_deuterium)
        planet.recalc()
    # Najpierw dociąg lokalny — porównanie fair z paskiem w tej samej chwili.
    if planet.resources_at > 0 and moment > planet.resources_at:
        planet.catch_up(planet.resources_at, moment)

    bar_m, bar_c, bar_d = int(metal), int(crystal), int(deuterium)
    had_m, had_c, had_d = int(planet.metal), int(planet.crystal), int(planet.deuterium)
    d_m, d_c, d_d = bar_m - had_m, bar_c - had_c, bar_d - had_d
    drift = abs(d_m) >= _BAR_DRIFT_MIN or abs(d_c) >= _BAR_DRIFT_MIN or abs(d_d) >= _BAR_DRIFT_MIN
    name = planet.name or planet.id
    if drift:
        logger.info(
            "Pasek sync %s: rozbieżność obiekt→gra  M %+d (%s→%s)  K %+d (%s→%s)  D %+d (%s→%s)",
            name,
            d_m,
            had_m,
            bar_m,
            d_c,
            had_c,
            bar_c,
            d_d,
            had_d,
            bar_d,
        )
    else:
        logger.info(
            "Pasek sync %s: OK (ΔM=%+d ΔK=%+d ΔD=%+d) → M=%s K=%s D=%s",
            name,
            d_m,
            d_c,
            d_d,
            bar_m,
            bar_c,
            bar_d,
        )

    planet.snap_stocks(bar_m, bar_c, bar_d, at=moment)
    planet.bar_at = moment
    if storage_metal or storage_crystal or storage_deuterium:
        logger.info(
            "Pasek sync %s: mag. M=%s K=%s D=%s",
            name,
            storage_metal if storage_metal else "—",
            storage_crystal if storage_crystal else "—",
            storage_deuterium if storage_deuterium else "—",
        )
    if energy is not None:
        try:
            planet.energy_left = int(energy)
        except (TypeError, ValueError):
            pass
    account.resources_at = moment
    account.bar_synced_at = moment
    if next_gap_s is not None and next_gap_s > 0:
        account.bar_interval_s = int(round(next_gap_s))
    save_account(account)
    return True


def tick_resource_bar(context) -> dict[str, Any]:
    """
    Aktywna planeta → top bar → kupka.
    Start od razu; kolejne co losowe 2–5 min.
    """
    global _next_bar_at
    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

    now = time.time()
    if _next_bar_at > 0 and now < _next_bar_at:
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
    account = load_account()
    fallback = ""
    if len(account.planets) == 1:
        fallback = str(next(iter(account.planets.values())).id)
    next_gap = _roll_bar_gap_s()
    ok = apply_resource_bar_correction(
        data, fallback_planet_id=fallback, page=page, next_gap_s=next_gap
    )
    if not ok:
        logger.info("Pasek surowców: brak zapisu (bar=%s fallback=%s)", data, fallback or "—")
        return {"ok": False, "reason": "bar_unread_or_unknown_planet", "corrected": False, "bar": data}

    _next_bar_at = now + next_gap
    pid = str((data or {}).get("id") or fallback)
    logger.info("Pasek sync: następny za ~%.0f min", next_gap / 60.0)
    return {
        "ok": True,
        "reason": "corrected",
        "corrected": True,
        "planet_id": pid,
        "next_gap_s": next_gap,
    }


def tick_solo_resource_bar(context) -> dict[str, Any]:
    """Alias — stara nazwa; teraz zawsze aktywna planeta."""
    return tick_resource_bar(context)


def _planet_by_coords(account: Account, coords: str) -> Planet | None:
    g, s, p = _coords_parts(coords)
    if not (g and s and p):
        return None
    for planet in account.planets.values():
        if (int(planet.galaxy), int(planet.system), int(planet.position)) == (g, s, p):
            return planet
    return None


def apply_landed_cargo(account: Account | None = None, now: float | None = None) -> Account:
    """Po dolocie dopisz ładunek do kupki. Pasek po dolocie już go ma — wtedy tylko zapamiętaj klucz."""
    from backend.bot.game.fleet_watch.store import get_live_snapshot, landed_deliveries

    get_live_snapshot()
    own = account is None
    if own:
        account = load_account()
    moment = time.time() if now is None else float(now)
    changed = False
    for drop in landed_deliveries():
        at = float(drop.get("at") or 0)
        if at <= 0 or at > moment:
            continue
        planet = _planet_by_coords(account, str(drop.get("coords") or ""))
        if planet is None:
            continue
        key = str(drop.get("key") or "").strip()
        if not key or key in planet.landed_keys:
            continue
        planet.landed_keys.append(key)
        planet.landed_keys = planet.landed_keys[-30:]
        changed = True
        if float(planet.bar_at or 0) >= at:
            continue
        if planet.resources_at > 0 and moment > planet.resources_at:
            planet.catch_up(planet.resources_at, moment)
        add_m = int(drop.get("metal") or 0)
        add_c = int(drop.get("crystal") or 0)
        add_d = int(drop.get("deuterium") or 0)
        planet.metal = int(planet.metal) + add_m
        planet.crystal = int(planet.crystal) + add_c
        planet.deuterium = int(planet.deuterium) + add_d
        logger.info(
            "Dolot %s: +M %s +K %s +D %s → M=%s K=%s D=%s",
            planet.name or planet.id,
            add_m,
            add_c,
            add_d,
            planet.metal,
            planet.crystal,
            planet.deuterium,
        )
    if changed:
        save_account(account)
    return account


def tick_account(now: float | None = None) -> Account:
    """Co obieg: dociąg surowców/kolejki lokalnie z obiektów konta."""
    account = load_account()
    if not account.planets:
        return account
    moment = time.time() if now is None else now
    account.advance(moment)
    save_account(account)
    return apply_landed_cargo(account, moment)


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
    imported_at = time.time()
    for planet in account.planets.values():
        planet.bar_at = imported_at
        planet.landed_keys = []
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
        # Księżyc jest na pasku (ekspo), nie jako obiekt konta — bez budowy.
        if row.get("is_moon"):
            continue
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
