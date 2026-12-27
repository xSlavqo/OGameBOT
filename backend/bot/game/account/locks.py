"""
Wzajemne blokady silnika OGame — czyste funkcje, bez schedule / dispatch / autobuild.

1. Trwa badanie → Lab (31) stoi na wszystkich planetach.
2. Lab (31) w budowie, w kolejce albo jako nieosiągnięty cel na planecie z włączoną Budową
   → start badania stoi na koncie. Cel Lab przy wyłączonej Budowie nie trzyma badań.
3. Stocznia produkuje (całe ship_queue) → Nanity (15) i Stocznia (21) stoją na tej planecie.
4. Nanity (15) albo Stocznia (21) w budowie → produkcja w stoczni stoi na tej planecie.

Fabryka Robotów (14) nie wchodzi w blokady 3 i 4.
"""

from __future__ import annotations

from typing import Any

_LAB = 31
_NANITE = 15
_YARD = 21
_SHIPYARD_LOCK_IDS = (_NANITE, _YARD)
# Wpis stoczni bez `end`: stała zajętość, bez `now` (fingerprint planu nie tyka).
_SHIPYARD_OPEN_BUSY = 10**12


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _row_active(row: dict[str, Any], index: int, now: float) -> bool:
    """Aktywny slot: timer w przyszłości i wpis opłacony / pierwszy / ze startem."""
    end = _float(row.get("end"))
    if end <= now:
        return False
    if bool(row.get("paid")):
        return True
    start = _float(row.get("start"))
    if index == 0 or start > 0:
        return True
    return False


def research_busy_until(account: Any, now: float) -> float:
    """Koniec aktywnego badania (research_ends_at). Brak badania → 0."""
    moment = float(now)
    until = 0.0
    for row in getattr(account, "research_queue", None) or []:
        if not isinstance(row, dict):
            continue
        end = _float(row.get("end"))
        if end > moment and end > until:
            until = end
    return until


def any_lab_building_until(account: Any, now: float) -> float:
    """Koniec budowy Labu (31) na dowolnej planecie. Brak → `now`."""
    moment = float(now)
    until = moment
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        for i, row in enumerate(getattr(planet, "build_queue", None) or []):
            if not isinstance(row, dict):
                continue
            if _int(row.get("id")) != _LAB:
                continue
            if not _row_active(row, i, moment):
                continue
            end = _float(row.get("end"))
            if end > until:
                until = end
    return until


def shipyard_busy_until(planet: Any, now: float) -> float:
    """Koniec całej kolejki stoczni (nie tylko satelity 212). Pusta → 0.

    Wpis ze startem, ale bez data-end: stała zaślepka (odcisk planu nie tyka).
    Same wiersze start=0 i end=0 to stary skan — nie blokują nanitów na setki lat.
    """
    moment = float(now)
    until = 0.0
    open_busy = False
    pending: list[tuple[int, int]] = []
    for row in getattr(planet, "ship_queue", None) or []:
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        qty = _int(row.get("quantity") or row.get("qty"), 1)
        if item_id <= 0 or qty < 1:
            continue
        end = _float(row.get("end"))
        start = _float(row.get("start"))
        if end > moment:
            if end > until:
                until = end
            continue
        if end > 0:
            continue
        if start > 0:
            open_busy = True
            continue
        pending.append((item_id, qty))
    if open_busy and until <= moment:
        return float(_SHIPYARD_OPEN_BUSY)
    if until > moment and pending:
        return until + _queued_ship_seconds(planet, pending)
    return until


def _queued_ship_seconds(planet: Any, rows: list[tuple[int, int]]) -> int:
    """Czas oczekujących sztuk po żywym timerze — skończona liczba, nie zaślepka."""
    from backend.bot.game.calc.costs import unit_time_s

    yard = int(planet.level(21) or 0) if hasattr(planet, "level") else 0
    nanite = int(planet.level(15) or 0) if hasattr(planet, "level") else 0
    account = getattr(planet, "account", None)
    speed = float(getattr(account, "economy_speed", 1) or 1)
    if speed <= 0:
        speed = 1.0
    total = 0
    for item_id, qty in rows:
        total += int(unit_time_s(item_id, qty, shipyard=yard, nanite=nanite, speed=speed))
    return total


def shipyard_locked_by_building_until(planet: Any, now: float) -> float:
    """Koniec budowy Nanitów (15) albo Stoczni (21) na tej planecie."""
    moment = float(now)
    until = moment
    for i, row in enumerate(getattr(planet, "build_queue", None) or []):
        if not isinstance(row, dict):
            continue
        if _int(row.get("id")) not in _SHIPYARD_LOCK_IDS:
            continue
        if not _row_active(row, i, moment):
            continue
        end = _float(row.get("end"))
        if end > until:
            until = end
    return until


def building_blocked_until(
    account: Any,
    planet: Any,
    building_id: int,
    now: float,
) -> tuple[float, str]:
    """
    Do kiedy budynek jest zablokowany.
    Wolny → (now, "").
    """
    moment = float(now)
    item_id = int(building_id)
    if item_id == _LAB:
        until = research_busy_until(account, moment)
        if until > moment:
            return until, "trwa badanie"
        return moment, ""
    if item_id in _SHIPYARD_LOCK_IDS:
        until = shipyard_busy_until(planet, moment)
        if until > moment:
            return until, "stocznia produkuje"
        return moment, ""
    return moment, ""


def shipyard_blocked_until(planet: Any, now: float) -> tuple[float, str]:
    """Do kiedy stocznia nie może produkować (Nanity 15 albo Stocznia 21)."""
    moment = float(now)
    until = moment
    reason = ""
    for i, row in enumerate(getattr(planet, "build_queue", None) or []):
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        if item_id not in _SHIPYARD_LOCK_IDS:
            continue
        if not _row_active(row, i, moment):
            continue
        end = _float(row.get("end"))
        if end > until:
            until = end
            reason = "budowa nanitów" if item_id == _NANITE else "budowa stoczni"
    if until > moment:
        return until, reason
    return 0.0, ""


def lab_in_build_queue(account: Any) -> bool:
    """Lab (31) jest w build_queue na którejkolwiek planecie."""
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        for row in getattr(planet, "build_queue", None) or []:
            if not isinstance(row, dict):
                continue
            if _int(row.get("id")) == _LAB:
                return True
    return False


def _planet_build_clicks_on(planet: Any) -> bool:
    """Cel Lab 31 trzyma badania tylko gdy ta planeta naprawdę buduje."""
    from backend.bot.core.state.settings import settings
    from backend.bot.game.account.queue_flags import planet_queue_enabled

    if not bool(getattr(settings, "autobuild_enabled", False)):
        return False
    return planet_queue_enabled(str(getattr(planet, "id", "") or ""))


def lab_goal_unreached(account: Any) -> bool:
    """Lab (31) jest celem i poziom nie doszedł — tylko na planetach z włączoną Budową."""
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        if not _planet_build_clicks_on(planet):
            continue
        have = 0
        if hasattr(planet, "level"):
            have = int(planet.level(_LAB) or 0)
        for goal in getattr(planet, "build_goals", None) or []:
            if not isinstance(goal, dict):
                continue
            if _int(goal.get("id")) != _LAB:
                continue
            if have < _int(goal.get("to")):
                return True
    return False


def labs_hold_research(account: Any) -> bool:
    """Lab w kolejce gry albo cel Lab na planecie, która nadal buduje."""
    return lab_in_build_queue(account) or lab_goal_unreached(account)


def research_blocked_until(account: Any, now: float) -> tuple[float, str]:
    """Do kiedy nie wolno startować badania (Lab 31 w budowie / w planie)."""
    moment = float(now)
    until = any_lab_building_until(account, moment)
    if until > moment:
        return until, "budowa labu"
    if labs_hold_research(account):
        # Cel labu nie ma godziny końca — trzymaj, dopóki plan nie zniknie.
        return moment + 365 * 86400, "laby_w_planie"
    return moment, ""
