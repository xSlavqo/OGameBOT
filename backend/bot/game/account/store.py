"""Konto kalkulatora w runtime/account.json. Odczyt zawsze ze świeżego pliku."""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.game.account.model import Account
from backend.bot.game.account.origin import apply_origin

ACCOUNT_PATH = PROJECT_DIR / "runtime" / "account.json"


def load_account() -> Account:
    raw = load_file(ACCOUNT_PATH) or {}
    if not raw:
        return Account()
    return Account.from_dict(raw)


def save_account(account: Account) -> None:
    save_file_atomic(ACCOUNT_PATH, account.to_dict())


def sync_build_queues(account: Account) -> Account:
    """Kolejka budynków na obiekcie = kolejka z Imperium, obcięta do 5 miejsc."""
    from backend.bot.game.empire.store import get_planet

    for planet in account.planets.values():
        live = get_planet(planet.id) or {}
        from backend.bot.game.account.model import _queue_rows

        raw = live.get("queue_buildings") or []
        rows = _queue_rows(raw if isinstance(raw, list) else [])
        # Zostaw tylko budowy, które jeszcze się nie skończyły względem ostatniego zapisu.
        # Skończone w przerwie dociąga advance(), zanim tu wejdą nowe.
        if account.resources_at > 0:
            rows = [row for row in rows if row["end"] > account.resources_at]
        planet.build_queue = rows[:5]
    return account


def correct_planet_stocks(planet_id: str, metal: int, crystal: int, deuterium: int, now: float | None = None) -> None:
    """Pasek gry nadpisuje kupkę jednej planety. Następny tick startuje od tej korekty."""
    import time

    account = load_account()
    planet = account.planet(str(planet_id or ""))
    if planet is None:
        return
    planet.metal = int(metal)
    planet.crystal = int(crystal)
    planet.deuterium = int(deuterium)
    planet.resources_at = time.time() if now is None else float(now)
    save_account(account)


def tick_account(now: float | None = None) -> Account:
    """Co obieg bota: kolejka z Imperium, potem dociąg surowców od resources_at."""
    import time

    account = load_account()
    if not account.planets:
        return account
    moment = time.time() if now is None else now
    # Najpierw dociąg z zapisaną kolejką (budowy skończone w przerwie), potem świeża kolejka z gry.
    account.advance(moment)
    sync_build_queues(account)
    save_account(account)
    return account


def import_origin_export(export: dict[str, Any]) -> Account:
    account = apply_origin(export, previous=load_account())
    save_account(account)
    return account
