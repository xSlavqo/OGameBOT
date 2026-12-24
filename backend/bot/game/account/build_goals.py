"""Cele budowy na planecie: lista (kolejność = priorytet), przed ROI."""

from __future__ import annotations

from typing import Any

from backend.bot.game.calc.data import BUILDINGS

_MAX = 20
_MAX_TO = 60


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_goals(raw: Any) -> list[dict[str, Any]]:
    """Lista: id budynku + poziom docelowy. Jedno id = jeden wiersz."""
    if not isinstance(raw, list):
        return []
    seen: set[int] = set()
    out: list[dict[str, Any]] = []
    for row in raw[:_MAX]:
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        if item_id not in BUILDINGS or item_id in seen:
            continue
        to_level = _int(row.get("to"))
        if to_level < 1 or to_level > _MAX_TO:
            continue
        seen.add(item_id)
        out.append(
            {
                "id": item_id,
                "to": to_level,
                "name": str(BUILDINGS[item_id][1]),
            }
        )
    return out


def prune_done(planet: Any) -> None:
    """Zdejmij cel, gdy poziom na planecie już doszedł."""
    kept: list[dict[str, Any]] = []
    for goal in list(getattr(planet, "build_goals", None) or []):
        item_id = _int(goal.get("id"))
        to_level = _int(goal.get("to"))
        have = int(planet.level(item_id) if hasattr(planet, "level") else 0)
        if have >= to_level:
            continue
        kept.append(goal)
    planet.build_goals = kept


def add_goal(planet: Any, item_id: int, to_level: int) -> dict[str, Any] | None:
    """Dodaj albo podnieś `to` tego budynku. Kolejność zostaje."""
    item_id = int(item_id)
    to_level = int(to_level)
    if item_id not in BUILDINGS:
        return None
    if to_level < 1 or to_level > _MAX_TO:
        return None
    have = int(planet.level(item_id) if hasattr(planet, "level") else 0)
    if to_level <= have:
        return None
    prune_done(planet)
    goals = list(planet.build_goals or [])
    job = {"id": item_id, "to": to_level, "name": str(BUILDINGS[item_id][1])}
    for i, row in enumerate(goals):
        if _int(row.get("id")) == item_id:
            goals[i] = job
            planet.build_goals = goals
            return job
    if len(goals) >= _MAX:
        return None
    planet.build_goals = goals + [job]
    return job


def remove_goal(planet: Any, index: int) -> bool:
    goals = list(planet.build_goals or [])
    if index < 0 or index >= len(goals):
        return False
    del goals[index]
    planet.build_goals = goals
    return True


def move_goal(planet: Any, index: int, delta: int) -> bool:
    goals = list(planet.build_goals or [])
    dest = index + int(delta)
    if index < 0 or index >= len(goals) or dest < 0 or dest >= len(goals):
        return False
    goals[index], goals[dest] = goals[dest], goals[index]
    planet.build_goals = goals
    return True


def next_item_id(planet: Any) -> int:
    """Pierwszy niedokończony cel — 0 gdy lista pusta."""
    prune_done(planet)
    for goal in planet.build_goals or []:
        item_id = _int(goal.get("id"))
        if planet.level(item_id) < _int(goal.get("to")):
            return item_id
    return 0


def fingerprint(planet: Any) -> str:
    rows = []
    for goal in getattr(planet, "build_goals", None) or []:
        rows.append((_int(goal.get("id")), _int(goal.get("to"))))
    return str(rows)
