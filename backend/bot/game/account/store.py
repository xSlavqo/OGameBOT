"""Konto kalkulatora: jeden Account w pamięci, plik runtime/account.json jako zapis."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any, TypeVar

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.game.account.model import (
    Account,
    Moon,
    Planet,
    copy_alarm_fs_plans,
    copy_dispatch_last,
    copy_expedition_state,
    copy_fleet_slots,
    copy_fuel_wait,
    copy_last_expo_consumption,
    copy_hub_stock,
    copy_lf_discovery_state,
    copy_pending_transports,
    migrate_hub_stock_into_moon_stocks,
    refresh_moon_views,
    sync_hub_stock_from_moons,
)
from backend.bot.game.account.origin import apply_origin
from backend.bot.log import logger

ACCOUNT_PATH = PROJECT_DIR / "runtime" / "account.json"
# Stare pliki — tylko jednorazowa migracja przy starcie, potem nikt tu nie pisze.
HUB_STOCK_LEGACY_PATH = PROJECT_DIR / "runtime" / "hub_stock.json"
PENDING_LEGACY_PATH = PROJECT_DIR / "runtime" / "pending_transports.json"
FLEET_SLOTS_LEGACY_PATH = PROJECT_DIR / "runtime" / "fleet_slots.json"
DISPATCH_LAST_LEGACY_PATH = PROJECT_DIR / "runtime" / "dispatch_last.json"
_RES = ("metal", "crystal", "deuterium")

T = TypeVar("T")

_lock = threading.RLock()
_live: Account | None = None
# Jeden świeży odczyt paska na dany hold dolotu — nie wracaj na planetę w każdym ticku.
_land_hold_scanned: set[str] = set()


def _migrate_legacy_into(account: Account, raw: dict[str, Any]) -> bool:
    """
    Gdy account.json nie ma jeszcze pól huba / TAM, a stare pliki są na dysku —
    wczytaj je do Account. Zapis robi wołający.
    """
    changed = False
    if "hub_stock" not in raw:
        old = load_file(HUB_STOCK_LEGACY_PATH)
        if isinstance(old, dict) and old:
            account.hub_stock = copy_hub_stock(old)
            changed = True
            logger.debug("Migracja: hub_stock.json → account.json")
    if "pending_transports" not in raw:
        old = load_file(PENDING_LEGACY_PATH)
        if isinstance(old, dict) and old:
            account.pending_transports = copy_pending_transports(old)
            changed = True
            logger.debug("Migracja: pending_transports.json → account.json")
    if "fleet_slots" not in raw:
        old = load_file(FLEET_SLOTS_LEGACY_PATH)
        if isinstance(old, dict) and old:
            account.fleet_slots = copy_fleet_slots(old)
            changed = True
            logger.debug("Migracja: fleet_slots.json → account.json")
    if "dispatch_last" not in raw:
        old = load_file(DISPATCH_LAST_LEGACY_PATH)
        if isinstance(old, dict) and old:
            account.dispatch_last = copy_dispatch_last(old)
            changed = True
            logger.debug("Migracja: dispatch_last.json → account.json")
    return changed


def _read_from_disk() -> Account:
    raw = load_file(ACCOUNT_PATH) or {}
    account = Account.from_dict(raw) if raw else Account()
    from backend.bot.game.lifeforms.planner import expire_lf_queues

    expired_lf = False
    for planet in account.planets.values():
        before_b = planet.lf_building_queue
        before_r = planet.lf_research_queue
        expire_lf_queues(planet)
        if planet.lf_building_queue != before_b or planet.lf_research_queue != before_r:
            expired_lf = True
    migrated = _migrate_legacy_into(account, raw)
    moons_migrated = migrate_hub_stock_into_moon_stocks(account)
    sync_hub_stock_from_moons(account)
    missing_moons = "moons" not in raw or "moon_stocks" not in raw
    missing_runtime = (
        "fleet_slots" not in raw
        or "dispatch_last" not in raw
        or "expedition_state" not in raw
        or "lf_discovery_state" not in raw
    )
    if migrated or moons_migrated or missing_moons or missing_runtime or expired_lf:
        save_file_atomic(ACCOUNT_PATH, account.to_dict())
        if moons_migrated or missing_moons:
            hid = str((account.hub_stock or {}).get("id") or "")
            if hid:
                logger.debug("Migracja: moon_stocks / hub_stock → moons[%s]", hid)
    disk_had_moons = isinstance(raw.get("moons"), dict) and bool(raw.get("moons"))
    _drop_unused_legacy_files(account, disk_had_moons=disk_had_moons)
    return account


def _drop_unused_legacy_files(account: Account, *, disk_had_moons: bool = False) -> None:
    """Stare JSON-y huba / TAM — kasuj gdy account.json na dysku ma już moons i pending."""
    del account
    live_runtime = ACCOUNT_PATH.parent.resolve() == (PROJECT_DIR / "runtime").resolve()
    # Żywy runtime: kasuj dopiero gdy moons już były na dysku przed tym odczytem.
    # Inaczej test / stary bot bez restartu mógłby zgubić pliki, a account.json wróci bez moons.
    if live_runtime and not disk_had_moons:
        return
    disk = load_file(ACCOUNT_PATH) or {}
    moons = disk.get("moons")
    if not isinstance(moons, dict) or not moons:
        return
    pending = disk.get("pending_transports")
    if not isinstance(pending, dict) or "transports" not in pending:
        return
    account_dir = ACCOUNT_PATH.parent.resolve()
    for path in (HUB_STOCK_LEGACY_PATH, PENDING_LEGACY_PATH):
        try:
            if path.parent.resolve() != account_dir:
                continue
            if path.is_file():
                path.unlink()
                logger.info("Usunięto nieużywany plik: %s", path.name)
        except OSError:
            pass


def _ensure_loaded() -> Account:
    """Wołaj tylko pod `_lock`."""
    global _live
    if _live is None:
        _live = _read_from_disk()
    return _live


def _snapshot(account: Account) -> Account:
    return Account.from_dict(account.to_dict())


def _write_live(account: Account) -> None:
    """Wołaj tylko pod `_lock`."""
    save_file_atomic(ACCOUNT_PATH, account.to_dict())


def reset_account_memory() -> None:
    """Testy: zapomnij stan w RAM, następny odczyt weźmie plik."""
    global _live
    with _lock:
        _live = None
        _land_hold_scanned.clear()


def load_account() -> Account:
    """Kopia aktualnego konta z pamięci. Mutacje tylko przez mutate_account."""
    with _lock:
        return _snapshot(_ensure_loaded())


def persist_account() -> None:
    """Zrzut aktualnego stanu z pamięci na dysk."""
    with _lock:
        _write_live(_ensure_loaded())


def mutate_account(fn: Callable[[Account], T], save: bool = True) -> T:
    """
    Pod lockiem: fn dostaje żywy Account.
    save=True → atomowy zapis runtime/account.json.
    """
    with _lock:
        account = _ensure_loaded()
        result = fn(account)
        if save:
            _write_live(account)
        return result


def apply_player_class(value: Any) -> str:
    """Zapisz klasę z gry, gdy znana i inna niż w pliku. Zwraca aktualną klasę."""
    from backend.bot.game.account.model import normalize_player_class

    want = normalize_player_class(value)
    info = {"have": "none", "changed": False}

    def _apply(account: Account) -> str:
        have = normalize_player_class(account.player_class)
        info["have"] = have
        if want == "none":
            return have if have != "none" else "none"
        if have == want:
            return have
        account.player_class = want
        info["changed"] = True
        return want

    current = mutate_account(_apply, save=False)
    if info["changed"]:
        persist_account()
        logger.info("Klasa gracza z gry: %s (było %s)", want, info["have"])
    return current


# Sync paska: aktywna planeta w grze, co 5 s.
BAR_GAP_S = 5.0
_next_bar_at = 0.0

# Gdy produkcja planety = 0, rozbieżność w Zdarzeniach dopiero powyżej tej sztuki.
_BAR_DRIFT_ZERO_PROD = 1000
# Pasek po dolocie bywa spóźniony. Hold aż zaksięguje ładunek,
# albo minie 180 s i świeży odczyt tej planety potwierdzi stan.
_LAND_HOLD_S = 180.0
_LAND_HOLD_MAX_S = 900.0
_LAND_RES = ("metal", "crystal", "deuterium")


def _bar_minute_threshold(planet: Planet, key: str) -> float:
    """Produkcja z 1 minuty; przy zerze próg 1000."""
    hourly = 0
    try:
        hourly = int((planet.potential_hourly() or {}).get(key) or 0)
    except Exception:
        hourly = 0
    if hourly <= 0:
        return float(_BAR_DRIFT_ZERO_PROD)
    return float(hourly) / 60.0


def _bar_drift_for_events(planet: Planet, d_m: int, d_c: int, d_d: int) -> bool:
    """Zdarzenia tylko gdy któryś surowiec odjechał bardziej niż 1 min produkcji."""
    return (
        abs(int(d_m)) > _bar_minute_threshold(planet, "metal")
        or abs(int(d_c)) > _bar_minute_threshold(planet, "crystal")
        or abs(int(d_d)) > _bar_minute_threshold(planet, "deuterium")
    )


def _storage_capacity_changed(
    old: dict[str, int],
    metal: int | None,
    crystal: int | None,
    deuterium: int | None,
) -> bool:
    incoming = {"metal": metal, "crystal": crystal, "deuterium": deuterium}
    for key, raw in incoming.items():
        if raw is None:
            continue
        try:
            now_cap = int(raw)
        except (TypeError, ValueError):
            continue
        if now_cap > 0 and now_cap != int(old.get(key) or 0):
            return True
    return False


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
    pid = str(planet_id or "")
    moment = time.time() if now is None else float(now)
    from backend.bot.game.fleet_watch.pending_transports import mark_planet_synced_on, planet_needs_sync_on

    def _apply(account: Account) -> bool:
        planet = account.planet(pid)
        if planet is None:
            return False
        prev_res = float(planet.resources_at or 0)
        if prev_res > 0 and moment + 0.001 < prev_res:
            return False
        force_bar = planet_needs_sync_on(account, pid)
        old_storage = {
            "metal": int((planet.storage or {}).get("metal") or 0),
            "crystal": int((planet.storage or {}).get("crystal") or 0),
            "deuterium": int((planet.storage or {}).get("deuterium") or 0),
        }
        if storage_metal or storage_crystal or storage_deuterium:
            planet.set_storage_seen(storage_metal, storage_crystal, storage_deuterium)
            planet.recalc()
        # Najpierw dociąg lokalny — porównanie fair z paskiem w tej samej chwili.
        if planet.resources_at > 0 and moment > planet.resources_at:
            planet.catch_up(planet.resources_at, moment)

        planet.prev_bar_at = float(planet.bar_at or 0)
        planet.prev_bar = {
            "metal": int(planet.metal),
            "crystal": int(planet.crystal),
            "deuterium": int(planet.deuterium),
        }

        bar_m, bar_c, bar_d = int(metal), int(crystal), int(deuterium)
        held = None if force_bar else _hold_pending_lands(planet, bar_m, bar_c, bar_d, moment)
        if held is not None:
            bar_m, bar_c, bar_d = held
        had_m, had_c, had_d = int(planet.metal), int(planet.crystal), int(planet.deuterium)
        d_m, d_c, d_d = bar_m - had_m, bar_c - had_c, bar_d - had_d
        # Spadek ≈ koszt następnego wpisu albo aktywna budowa z paid=false → paid=True
        # w tej samej mutacji, zanim dispatch zobaczy niską kupkę.
        planet.mark_paid_if_bar_spent_queue(-d_m, -d_c, -d_d, now=moment)
        name = planet.name or planet.id
        drift_msg = (
            "Pasek sync %s: rozbieżność obiekt→gra  M %+d (%s→%s)  K %+d (%s→%s)  D %+d (%s→%s)"
        )
        drift_args = (name, d_m, had_m, bar_m, d_c, had_c, bar_c, d_d, had_d, bar_d)
        if _bar_drift_for_events(planet, d_m, d_c, d_d):
            logger.info(drift_msg, *drift_args)
        elif d_m or d_c or d_d:
            logger.debug(drift_msg, *drift_args)
        else:
            logger.debug(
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
            mag_msg = "Pasek sync %s: mag. M=%s K=%s D=%s"
            mag_args = (
                name,
                storage_metal if storage_metal else "—",
                storage_crystal if storage_crystal else "—",
                storage_deuterium if storage_deuterium else "—",
            )
            if _storage_capacity_changed(
                old_storage,
                storage_metal,
                storage_crystal,
                storage_deuterium,
            ):
                logger.info(mag_msg, *mag_args)
            else:
                logger.debug(mag_msg, *mag_args)
        if energy is not None:
            try:
                planet.energy_left = int(energy)
            except (TypeError, ValueError):
                pass
        account.resources_at = moment
        account.bar_synced_at = moment
        if next_gap_s is not None and next_gap_s > 0:
            account.bar_interval_s = int(round(next_gap_s))
        if force_bar:
            mark_planet_synced_on(account, pid)
        return True

    ok = mutate_account(_apply, save=False)
    if not ok:
        return False
    persist_account()
    return True


def tick_resource_bar(context) -> dict[str, Any]:
    """
    Aktywna planeta w grze → top bar → kupka.
    Start od razu; kolejne co 5 s.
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
    next_gap = float(BAR_GAP_S)
    ok = apply_resource_bar_correction(
        data, fallback_planet_id=fallback, page=page, next_gap_s=next_gap
    )
    if not ok:
        logger.info("Pasek surowców: brak zapisu (bar=%s fallback=%s)", data, fallback or "—")
        return {"ok": False, "reason": "bar_unread_or_unknown_planet", "corrected": False, "bar": data}

    _next_bar_at = now + next_gap
    pid = str((data or {}).get("id") or fallback)
    logger.debug("Pasek sync: następny za %.0f s", next_gap)
    return {
        "ok": True,
        "reason": "corrected",
        "corrected": True,
        "planet_id": pid,
        "next_gap_s": next_gap,
    }


def _stock_of_planet(planet: Planet) -> dict[str, int]:
    return {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }


def _land_slack(add: int, elapsed_s: float, hourly: int) -> int:
    grown = int(max(0, hourly) * max(0.0, elapsed_s) / 3600.0) + 500
    return max(2000, int(add * 0.05), grown)


def _near_land(stock: dict[str, int], target: dict[str, int], cargo: dict[str, int], elapsed_s: float, hourly: dict[str, int]) -> bool:
    for key in _LAND_RES:
        slack = _land_slack(int(cargo.get(key) or 0), elapsed_s, int(hourly.get(key) or 0))
        if abs(int(stock.get(key) or 0) - int(target.get(key) or 0)) > slack:
            return False
    return True


def _pending_cargo(row: dict) -> dict[str, int]:
    return {key: int(row.get(key) or 0) for key in _LAND_RES}


def _pending_base(row: dict) -> dict[str, int]:
    return {
        "metal": int(row.get("base_metal") or 0),
        "crystal": int(row.get("base_crystal") or 0),
        "deuterium": int(row.get("base_deuterium") or 0),
    }


def _planet_hourly(planet: Planet) -> dict[str, int]:
    src = planet.hourly or planet.hourly_potential or {}
    return {key: int(src.get(key) or 0) for key in _LAND_RES}


def _seen_bar(row: dict) -> dict[str, int] | None:
    if not any(key in row for key in ("seen_metal", "seen_crystal", "seen_deuterium")):
        return None
    return {
        "metal": int(row.get("seen_metal") or 0),
        "crystal": int(row.get("seen_crystal") or 0),
        "deuterium": int(row.get("seen_deuterium") or 0),
    }


def _cargo_booked(
    bar: dict[str, int],
    stock: dict[str, int],
    base: dict[str, int],
    cargo: dict[str, int],
    seen: dict[str, int] | None,
    elapsed_s: float,
    hourly: dict[str, int],
) -> bool:
    """Pasek zaksięgował dolot: kupka z ładunkiem albo skok o wielkość paczki."""
    with_cargo = {key: int(base[key]) + int(cargo[key]) for key in _LAND_RES}
    if _near_land(bar, with_cargo, cargo, elapsed_s, hourly):
        return True
    if _near_land(bar, stock, cargo, elapsed_s, hourly):
        return True
    if seen is None:
        return False
    jumped = False
    for key in _LAND_RES:
        add = int(cargo.get(key) or 0)
        if add <= 0:
            continue
        slack = _land_slack(add, elapsed_s, int(hourly.get(key) or 0))
        if int(bar.get(key) or 0) + slack < int(seen.get(key) or 0) + add:
            return False
        jumped = True
    return jumped


def _land_spent_after(
    bar: dict[str, int],
    stock: dict[str, int],
    base: dict[str, int],
    cargo: dict[str, int],
    seen: dict[str, int] | None,
    elapsed_s: float,
    hourly: dict[str, int],
) -> bool:
    """Wydatek po dolocie: ładunek już był na pasku, potem kupka spadła."""
    if seen is None:
        return False
    if not _near_land(seen, stock, cargo, elapsed_s, hourly) and not _cargo_booked(
        seen, stock, base, cargo, None, elapsed_s, hourly
    ):
        return False
    if _near_land(bar, base, cargo, elapsed_s, hourly):
        return False
    dropped = False
    for key in _LAND_RES:
        slack = _land_slack(int(cargo.get(key) or 0), elapsed_s, int(hourly.get(key) or 0))
        if int(bar.get(key) or 0) + slack < int(stock.get(key) or 0):
            dropped = True
            break
    return dropped


def _hold_pending_lands(
    planet: Planet,
    bar_m: int,
    bar_c: int,
    bar_d: int,
    moment: float,
) -> tuple[int, int, int] | None:
    """Gdy pasek jeszcze nie ma dolotu, nie cofaj kupki i nie puszczaj dopłaty."""
    pending = [dict(row) for row in (planet.pending_lands or []) if isinstance(row, dict)]
    if not pending:
        return None
    bar = {"metal": int(bar_m), "crystal": int(bar_c), "deuterium": int(bar_d)}
    stock = _stock_of_planet(planet)
    hourly = _planet_hourly(planet)
    kept = dict(stock)
    hold = False
    left: list[dict] = []
    for row in pending:
        at = float(row.get("at") or 0)
        elapsed = max(0.0, moment - at) if at > 0 else 0.0
        cargo = _pending_cargo(row)
        base = _pending_base(row)
        seen = _seen_bar(row)
        if _cargo_booked(bar, stock, base, cargo, seen, elapsed, hourly):
            continue
        # Po 180 s świeży pasek tej planety może potwierdzić wydatek po dolocie.
        if elapsed >= _LAND_HOLD_S and _land_spent_after(bar, stock, base, cargo, seen, elapsed, hourly):
            continue
        if elapsed >= _LAND_HOLD_MAX_S:
            continue
        hold = True
        row["seen_metal"] = int(bar["metal"])
        row["seen_crystal"] = int(bar["crystal"])
        row["seen_deuterium"] = int(bar["deuterium"])
        left.append(row)
        for key in _LAND_RES:
            kept[key] = max(int(kept[key]), int(stock[key]))
    planet.pending_lands = left[-12:]
    if not hold:
        return None
    logger.info(
        "Pasek sync %s: dolot jeszcze nie na pasku — zostawiam kupkę M=%s K=%s D=%s",
        planet.name or planet.id,
        kept["metal"],
        kept["crystal"],
        kept["deuterium"],
    )
    return kept["metal"], kept["crystal"], kept["deuterium"]


def _reapply_pending_lands(planet: Planet, moment: float) -> bool:
    """Po cofnięciu paska dopisz dolot z powrotem, aż pasek go potwierdzi."""
    pending = [dict(row) for row in (planet.pending_lands or []) if isinstance(row, dict)]
    if not pending:
        return False
    if planet.resources_at > 0 and moment > planet.resources_at:
        planet.catch_up(planet.resources_at, moment)
    stock = _stock_of_planet(planet)
    hourly = _planet_hourly(planet)
    changed = False
    left: list[dict] = []
    for row in pending:
        at = float(row.get("at") or 0)
        elapsed = max(0.0, moment - at) if at > 0 else 0.0
        cargo = _pending_cargo(row)
        base = _pending_base(row)
        if elapsed >= _LAND_HOLD_MAX_S:
            continue
        with_cargo = {key: int(base[key]) + int(cargo[key]) for key in _LAND_RES}
        if _near_land(stock, with_cargo, cargo, elapsed, hourly):
            left.append(row)
            continue
        if _near_land(stock, base, cargo, elapsed, hourly):
            planet.metal = int(planet.metal) + int(cargo["metal"])
            planet.crystal = int(planet.crystal) + int(cargo["crystal"])
            planet.deuterium = int(planet.deuterium) + int(cargo["deuterium"])
            stock = _stock_of_planet(planet)
            changed = True
            left.append(row)
            logger.info(
                "Dolot %s: pasek cofnął kupkę, dopisuję ponownie +M %s +K %s +D %s → M=%s K=%s D=%s",
                planet.name or planet.id,
                cargo["metal"],
                cargo["crystal"],
                cargo["deuterium"],
                planet.metal,
                planet.crystal,
                planet.deuterium,
            )
            continue
        left.append(row)
    planet.pending_lands = left[-12:]
    return changed


def _land_hold_token(planet_id: str, row: dict) -> str:
    key = str(row.get("key") or "").strip()
    at = int(float(row.get("at") or 0))
    return f"{planet_id}:{key}:{at}"


def _overdue_land_rows(planet: Planet, moment: float) -> list[dict]:
    rows: list[dict] = []
    for row in planet.pending_lands or []:
        if not isinstance(row, dict):
            continue
        at = float(row.get("at") or 0)
        if at > 0 and moment - at >= _LAND_HOLD_S:
            rows.append(row)
    return rows


def planets_waiting_land_scan(now: float | None = None) -> list[str]:
    """Planety z holdiem dolotu dłuższym niż 180 s — trzeba wejść i odczytać pasek."""
    moment = time.time() if now is None else float(now)
    account = load_account()
    out: list[str] = []
    for planet in account.planets.values():
        pid = str(planet.id)
        pending = False
        for row in _overdue_land_rows(planet, moment):
            if _land_hold_token(pid, row) not in _land_hold_scanned:
                pending = True
                break
        if pending:
            out.append(pid)
    return out


def mark_land_hold_scanned(planet_id: str, now: float | None = None) -> None:
    """Po jednym świeżym pasku nie wracaj na tę planetę, dopóki ten hold nie zejdzie."""
    pid = str(planet_id or "").strip()
    if not pid:
        return
    moment = time.time() if now is None else float(now)
    planet = load_account().planet(pid)
    if planet is None:
        return
    for row in _overdue_land_rows(planet, moment):
        _land_hold_scanned.add(_land_hold_token(pid, row))


def tick_land_hold_scan(context) -> dict[str, Any]:
    """Po 180 s holda: wejdź na planetę i odczytaj pasek. Jedna planeta na tick."""
    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.game.expeditions.ui import (
        apply_resource_bar_correction,
        read_resource_bar,
        switch_home_planet,
    )

    pids = planets_waiting_land_scan()
    if not pids:
        return {"ok": True, "reason": "idle"}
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
    logger.info("Dolot hold: świeży pasek planety %s po 180 s", pid)
    switch_home_planet(page, pid)
    bar = read_resource_bar(page)
    apply_resource_bar_correction(bar, page=page)
    bar_id = str((bar or {}).get("id") or "")
    if bar_id == pid:
        mark_land_hold_scanned(pid)
    return {"ok": True, "reason": "visited", "planet_id": pid}


def _planet_by_coords(account: Account, coords: str) -> Planet | None:
    g, s, p = _coords_parts(coords)
    if not (g and s and p):
        return None
    for planet in account.planets.values():
        if (int(planet.galaxy), int(planet.system), int(planet.position)) == (g, s, p):
            return planet
    return None


def apply_landed_cargo(account: Account | None = None, now: float | None = None) -> Account:
    """Po dolocie dopisz ładunek do kupki. Pasek trzyma prawdę dopiero gdy pokaże ten ładunek."""
    # `account` zostaje w sygnaturze — zawsze ruszamy żywy stan w pamięci.
    from backend.bot.game.fleet_watch.store import get_live_snapshot, landed_deliveries

    get_live_snapshot()
    drops = list(landed_deliveries() or [])
    moment = time.time() if now is None else float(now)
    remove_keys: list[str] = []
    hub_box: dict[str, Any] = {"hub": None}

    def _apply(live: Account) -> bool:
        changed = False
        for planet in live.planets.values():
            if _reapply_pending_lands(planet, moment):
                changed = True
        for drop in drops:
            at = float(drop.get("at") or 0)
            if at <= 0 or at > moment:
                continue
            planet = _planet_by_coords(live, str(drop.get("coords") or ""))
            if planet is None:
                continue
            key = str(drop.get("key") or "").strip()
            if not key or key in planet.landed_keys:
                if key:
                    remove_keys.append(key)
                continue
            planet.landed_keys.append(key)
            planet.landed_keys = planet.landed_keys[-30:]
            changed = True
            remove_keys.append(key)
            if drop.get("moon"):
                continue
            if planet.resources_at > 0 and moment > planet.resources_at:
                planet.catch_up(planet.resources_at, moment)
            add_m = int(drop.get("metal") or 0)
            add_c = int(drop.get("crystal") or 0)
            add_d = int(drop.get("deuterium") or 0)
            cargo = {"metal": add_m, "crystal": add_c, "deuterium": add_d}
            stock = _stock_of_planet(planet)
            base = dict(stock)
            already = False
            if float(planet.bar_at or 0) >= at:
                prev_at = float(planet.prev_bar_at or 0)
                prev = dict(planet.prev_bar or {})
                if prev_at > 0 and prev_at < at:
                    base = {
                        "metal": int(prev.get("metal") or 0),
                        "crystal": int(prev.get("crystal") or 0),
                        "deuterium": int(prev.get("deuterium") or 0),
                    }
                    hourly = _planet_hourly(planet)
                    with_cargo = {res: int(base[res]) + int(cargo[res]) for res in _LAND_RES}
                    already = _near_land(stock, with_cargo, cargo, max(0.0, moment - at), hourly)
            planet.pending_lands.append(
                {
                    "key": key,
                    "at": at,
                    "metal": add_m,
                    "crystal": add_c,
                    "deuterium": add_d,
                    "base_metal": int(base["metal"]),
                    "base_crystal": int(base["crystal"]),
                    "base_deuterium": int(base["deuterium"]),
                }
            )
            planet.pending_lands = planet.pending_lands[-12:]
            if already:
                continue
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
            try:
                from backend.bot.game.account.dispatch_audit import audit, caps_of, queue_of, stock_of

                frozen = planet.frozen_queue_cost() if hasattr(planet, "frozen_queue_cost") else {}
                audit(
                    "land",
                    planet=str(planet.id),
                    name=str(planet.name or planet.id),
                    add={"metal": add_m, "crystal": add_c, "deuterium": add_d},
                    stock=stock_of(planet),
                    cap=caps_of(planet),
                    frozen=frozen,
                    queue=queue_of(planet),
                    over_cap={
                        res: max(0, int(stock_of(planet)[res]) - int(caps_of(planet)[res] or 0))
                        for res in ("metal", "crystal", "deuterium")
                        if int(caps_of(planet)[res] or 0) > 0
                    },
                )
            except Exception:
                pass
        try:
            from backend.bot.game.account.dispatch import find_hub

            hub_box["hub"] = find_hub(live)
        except Exception:
            hub_box["hub"] = None
        # Dolot: zdejmij TAM z pending w tej samej mutacji co doliczenie kupki.
        from backend.bot.game.fleet_watch.pending_transports import remove_transport_on

        for key in remove_keys:
            if remove_transport_on(live, key):
                changed = True
        try:
            from backend.bot.game.account.hub_scan import apply_all_moon_landed_on, apply_hub_landed_on

            if apply_hub_landed_on(live, hub_box.get("hub")):
                changed = True
            if apply_all_moon_landed_on(live):
                changed = True
        except Exception:
            pass
        return changed

    changed = mutate_account(_apply, save=False)
    if changed:
        persist_account()
    try:
        from backend.bot.game.account.fleet_stock import apply_landed_ships

        apply_landed_ships(now=moment)
    except Exception as exc:
        logger.debug("dolot statków: %s", exc)
    return load_account()


def tick_account(now: float | None = None) -> Account:
    """Co obieg: dociąg surowców/kolejki tylko w pamięci. Dysk przy dolocie / skanie."""
    moment = time.time() if now is None else now

    def _advance(account: Account) -> None:
        if not account.planets:
            return
        account.advance(moment)

    mutate_account(_advance, save=False)
    return apply_landed_cargo(now=moment)


def import_origin_export(export: dict[str, Any]) -> Account:
    global _live

    def _apply(previous: Account) -> Account:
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
            planet.pending_lands = []
            planet.prev_bar_at = 0.0
        # Origin nie rusza księżyców ani TAM w locie — to osobny stan konta.
        account.moons = {
            mid: Moon(moon.to_dict()) for mid, moon in (previous.moons or {}).items()
        }
        account.active_hub_id = previous.active_hub_id
        account.hub_fs_target_id = previous.hub_fs_target_id
        account.hub_fs_eta_ts = previous.hub_fs_eta_ts
        refresh_moon_views(account)
        account.pending_transports = copy_pending_transports(previous.pending_transports)
        account.alarm_fs_plans = copy_alarm_fs_plans(previous.alarm_fs_plans)
        account.fleet_slots = copy_fleet_slots(previous.fleet_slots)
        account.dispatch_last = copy_dispatch_last(previous.dispatch_last)
        account.expedition_state = copy_expedition_state(previous.expedition_state)
        account.fuel_wait = copy_fuel_wait(previous.fuel_wait)
        account.last_expo_consumption = copy_last_expo_consumption(previous.last_expo_consumption)
        account.lf_discovery_state = copy_lf_discovery_state(previous.lf_discovery_state)
        return account

    with _lock:
        previous = _ensure_loaded()
        account = _apply(previous)
        _live = account
        _write_live(account)
        return _snapshot(account)


def record_sent_delivery(
    *,
    hub_id: str,
    hub_is_moon: bool,
    dest_planet_id: str,
    dest_coords: str,
    cargo: dict[str, int],
    eta: float = 0.0,
    key: str = "",
) -> str:
    """
    Po udanym TAM: zdejmij ładunek z huba i dopisz pending — jeden zapis.
    Zwraca klucz wpisu (prowizoryczny, aż eventlista nada e:ID).
    """
    hid = str(hub_id or "").strip()
    pid = str(dest_planet_id or "").strip()
    coords = str(dest_coords or "").strip()
    send_key = str(key or "").strip() or f"send:{pid}:{int(time.time() * 1000)}"
    add = {name: max(0, int((cargo or {}).get(name) or 0)) for name in _RES}

    def _apply(account: Account) -> str:
        if hub_is_moon:
            moon = account.moons.get(hid) if hid else None
            if moon is None and hid:
                moon = Moon({"planet_id": hid, "id": hid})
                account.moons[hid] = moon
            if moon is not None:
                from backend.bot.game.account.hub_scan import subtract_moon_cargo_on

                subtract_moon_cargo_on(
                    account,
                    hid,
                    add,
                    at=time.time(),
                    source="dosył",
                )
        else:
            planet = account.planet(hid) if hid else None
            if planet is not None:
                planet.metal = max(0, int(planet.metal) - int(add["metal"]))
                planet.crystal = max(0, int(planet.crystal) - int(add["crystal"]))
                planet.deuterium = max(0, int(planet.deuterium) - int(add["deuterium"]))
        pending = copy_pending_transports(account.pending_transports)
        pending["transports"][send_key] = {
            "key": send_key,
            "planet_id": pid,
            "coords": coords,
            "eta": float(eta or 0),
            "metal": int(add["metal"]),
            "crystal": int(add["crystal"]),
            "deuterium": int(add["deuterium"]),
        }
        account.pending_transports = pending
        return send_key

    return mutate_account(_apply, save=True)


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

    def _apply(account: Account) -> bool:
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
            else:
                if name and planet.name != name:
                    planet.name = name
                    changed = True
                if g and (planet.galaxy, planet.system, planet.position) != (g, s, p):
                    planet.galaxy = g
                    planet.system = s
                    planet.position = p
                    changed = True
            moon_raw = row.get("moon") if isinstance(row, dict) else None
            if isinstance(moon_raw, dict):
                mid = str(moon_raw.get("planet_id") or "").strip()
                if mid:
                    moon_name = str(moon_raw.get("name") or name or "").strip()
                    moon_coords = str(moon_raw.get("coords") or coords or "").strip()
                    parent_id = str(moon_raw.get("parent_id") or pid).strip()
                    moon = account.moons.get(mid)
                    if moon is None:
                        account.moons[mid] = Moon(
                            {
                                "planet_id": mid,
                                "name": moon_name,
                                "coords": moon_coords,
                                "parent_planet_id": parent_id,
                            }
                        )
                        changed = True
                    elif moon.apply_meta(
                        name=moon_name,
                        coords=moon_coords,
                        parent_planet_id=parent_id,
                    ):
                        changed = True

        # Tylko przy świeżym live — pamięć też ma pełną listę z ostatniego odczytu.
        for pid in list(account.planets):
            if pid not in seen:
                _archive_planet(account, pid)
                changed = True
        if changed:
            refresh_moon_views(account)
        return changed

    changed = mutate_account(_apply, save=False)
    if changed:
        persist_account()
    return load_account()
