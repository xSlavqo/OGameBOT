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

    if previous is not None:
        account.lf_artifacts = int(previous.lf_artifacts or 0)
        account.lf_artifacts_cap = int(previous.lf_artifacts_cap or 0)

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
                # Flota stojąca pochodzi z odczytu Floty, nie z eksportu Origin.
                if float(getattr(old, "ships_at", 0) or 0) > 0:
                    body["ships"] = dict(old.ships or {})
                    body["ships_at"] = float(old.ships_at or 0)
                    body["ships_ver"] = int(getattr(old, "ships_ver", 0) or 0)
                body["build_goals"] = [dict(row) for row in (old.build_goals or [])]
                # Origin nie niesie skanu FŻ — zostaw ostatni odczyt z gry.
                body["lf_race"] = old.lf_race
                body["lf_population"] = old.lf_population
                body["lf_food"] = old.lf_food
                body["lf_buildings"] = dict(old.lf_buildings)
                body["lf_building_queue"] = (
                    None
                    if old.lf_building_queue is None
                    else [dict(row) for row in old.lf_building_queue]
                )
                body["lf_technologies"] = {
                    slot: dict(row) for slot, row in old.lf_technologies.items()
                }
                body["lf_research_queue"] = (
                    None
                    if old.lf_research_queue is None
                    else [dict(row) for row in old.lf_research_queue]
                )
                body["lf_tier_populations"] = dict(old.lf_tier_populations)
                body["lf_scanned_at"] = old.lf_scanned_at
                body["lf_autobuild"] = bool(old.lf_autobuild)
                body["lf_target_housing"] = int(old.lf_target_housing)
                body["lf_target_lab"] = int(old.lf_target_lab)
                body["lf_target_t2"] = int(old.lf_target_t2)
                body["lf_target_tier"] = str(old.lf_target_tier or "")
                body["lf_caps_override"] = bool(old.lf_caps_override)
                body["lf_auto_research_target"] = int(old.lf_auto_research_target)
                body["lf_goals"] = [dict(row) for row in (old.lf_goals or [])]
        planet = Planet(body, account)
        account.planets[pid] = planet
        if speed == 1.0 and planet.base_production["metal"] > 0 and planet.position:
            speed = economy_speed_from_base(planet.base_production["metal"], planet.position)
    account.economy_speed = speed
    for planet in account.planets.values():
        planet.recalc()
    return account
