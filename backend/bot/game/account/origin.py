"""Eksport Origin (JSON z gry) → obiekty planet. Temperatura z pliku zostaje."""

from __future__ import annotations

from typing import Any

from backend.bot.game.account.model import Account, Planet, class_name, economy_speed_from_base


def apply_origin(export: dict[str, Any], previous: Account | None = None) -> Account:
    """Nowe konto z eksportu. Znana temperatura planety nie ginie przy kolejnym wgraniu."""
    account = Account()
    account.player_id = str(export.get("playerId") or "")
    account.player_name = str(export.get("playerName") or "")
    account.player_class = class_name(export.get("characterClassId"))
    # null = brak klasy sojuszu. Inny numer to nie od razu Handlarz, więc zostawiamy wyłączone.
    account.alliance_trader = False
    officers = export.get("officers") or {}
    for name in account.officers:
        account.officers[name] = bool(officers.get(name))
    account.researches = {str(key): int(value or 0) for key, value in (export.get("researches") or {}).items()}
    account.exported_at = str(export.get("exportedAt") or "")

    kept = {}
    if previous is not None:
        kept = {
            pid: planet.temperature_max
            for pid, planet in previous.planets.items()
            if planet.temperature_max is not None
        }

    speed = 1.0
    for raw in (export.get("planets") or {}).values():
        if not isinstance(raw, dict):
            continue
        body = dict(raw)
        pid = str(body.get("id") or "")
        if pid in kept:
            body["temperature_max"] = kept[pid]
        if previous is not None:
            old = previous.planet(pid)
            if old is not None:
                body["build_goals"] = [dict(row) for row in (old.build_goals or [])]
        planet = Planet(body, account)
        account.planets[pid] = planet
        if speed == 1.0 and planet.base_production["metal"] > 0 and planet.position:
            speed = economy_speed_from_base(planet.base_production["metal"], planet.position)
    account.economy_speed = speed
    for planet in account.planets.values():
        planet.recalc()
    return account
