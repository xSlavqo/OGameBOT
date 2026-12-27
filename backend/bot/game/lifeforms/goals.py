"""Ręczne cele FŻ na planecie: budynki 1–12 albo już wybrane technologie."""

from __future__ import annotations

from typing import Any

from backend.bot.data.lifeforms import (
    building_id_for_slot,
    building_name,
    building_slot,
    race_from_building_id,
    tech_slot,
    technology_name,
)

_MAX = 20
_MAX_TO = 99


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def lf_building_level(planet: Any, tech_id: int) -> int:
    raw = getattr(planet, "lf_buildings", None) or {}
    if tech_id in raw:
        return max(0, _int(raw.get(tech_id)))
    return max(0, _int(raw.get(str(tech_id))))


def lf_tech_level(planet: Any, tech_id: int) -> int:
    slots = getattr(planet, "lf_technologies", None) or {}
    for row in slots.values():
        if not isinstance(row, dict):
            continue
        if str(row.get("state") or "") != "selected":
            continue
        if _int(row.get("tech_id")) == int(tech_id):
            return max(0, _int(row.get("level")))
    return 0


def selected_tech_ids(planet: Any) -> set[int]:
    """Tylko sloty state=selected. Puste / locked pomijamy."""
    out: set[int] = set()
    slots = getattr(planet, "lf_technologies", None) or {}
    for row in slots.values():
        if not isinstance(row, dict):
            continue
        if str(row.get("state") or "") != "selected":
            continue
        tech_id = _int(row.get("tech_id"))
        if tech_id > 0:
            out.add(tech_id)
    return out


def normalize_lf_goals(raw: Any, *, race: str | None = None) -> list[dict[str, Any]]:
    """Lista celów. Budynek: slot 1–12. Technologia: tech_id już wybranej."""
    if not isinstance(raw, list):
        return []
    seen: set[tuple[str, int]] = set()
    out: list[dict[str, Any]] = []
    for row in raw[:_MAX]:
        if not isinstance(row, dict):
            continue
        kind = str(row.get("kind") or "").strip().lower()
        to_level = _int(row.get("to"))
        if to_level < 1 or to_level > _MAX_TO:
            continue
        if kind in ("building", "budynek", ""):
            slot = _int(row.get("slot") or row.get("id"))
            tech_id = _int(row.get("tech_id"))
            if slot < 1 or slot > 12:
                slot = building_slot(tech_id) or building_slot(_int(row.get("id")))
            if slot < 1 or slot > 12:
                continue
            key = ("building", slot)
            if key in seen:
                continue
            seen.add(key)
            bid = building_id_for_slot(race, slot) if race else tech_id
            name = building_name(bid) if bid else str(row.get("name") or f"Slot {slot:02d}")
            out.append(
                {
                    "kind": "building",
                    "slot": slot,
                    "tech_id": bid,
                    "to": to_level,
                    "name": name or str(row.get("name") or ""),
                }
            )
            continue
        if kind in ("tech", "technology", "badanie"):
            tech_id = _int(row.get("tech_id") or row.get("id"))
            if tech_id <= 0 or tech_slot(tech_id) < 1:
                continue
            key = ("tech", tech_id)
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    "kind": "tech",
                    "tech_id": tech_id,
                    "slot": tech_slot(tech_id),
                    "to": to_level,
                    "name": technology_name(tech_id) or str(row.get("name") or tech_id),
                }
            )
    return out


def prune_lf_goals(planet: Any) -> None:
    """Zdejmij cel, gdy poziom już doszedł."""
    kept: list[dict[str, Any]] = []
    race = getattr(planet, "lf_race", None)
    for goal in list(getattr(planet, "lf_goals", None) or []):
        kind = str(goal.get("kind") or "")
        to_level = _int(goal.get("to"))
        if kind == "building":
            slot = _int(goal.get("slot"))
            tech_id = building_id_for_slot(race, slot) or _int(goal.get("tech_id"))
            have = lf_building_level(planet, tech_id) if tech_id else 0
            if have >= to_level:
                continue
        elif kind == "tech":
            tech_id = _int(goal.get("tech_id"))
            have = lf_tech_level(planet, tech_id)
            if have >= to_level:
                continue
        kept.append(goal)
    planet.lf_goals = kept


def add_lf_goal(planet: Any, kind: str, item_id: int, to_level: int) -> dict[str, Any] | None:
    """Dodaj albo podnieś cel. Technologia musi być już wybrana."""
    kind = str(kind or "").strip().lower()
    item_id = int(item_id)
    to_level = int(to_level)
    if to_level < 1 or to_level > _MAX_TO:
        return None
    race = getattr(planet, "lf_race", None)
    prune_lf_goals(planet)
    goals = list(planet.lf_goals or [])
    if kind in ("building", "budynek"):
        slot = item_id if 1 <= item_id <= 12 else building_slot(item_id)
        if slot < 1 or slot > 12:
            return None
        tech_id = building_id_for_slot(race, slot)
        have = lf_building_level(planet, tech_id) if tech_id else 0
        if to_level <= have:
            return None
        job = {
            "kind": "building",
            "slot": slot,
            "tech_id": tech_id,
            "to": to_level,
            "name": building_name(tech_id) if tech_id else f"Slot {slot:02d}",
        }
        for i, row in enumerate(goals):
            if str(row.get("kind")) == "building" and _int(row.get("slot")) == slot:
                goals[i] = job
                planet.lf_goals = goals
                return job
        if len(goals) >= _MAX:
            return None
        planet.lf_goals = goals + [job]
        return job
    if kind in ("tech", "technology", "badanie"):
        if item_id not in selected_tech_ids(planet):
            return None
        have = lf_tech_level(planet, item_id)
        if to_level <= have:
            return None
        job = {
            "kind": "tech",
            "tech_id": item_id,
            "slot": tech_slot(item_id),
            "to": to_level,
            "name": technology_name(item_id) or str(item_id),
        }
        for i, row in enumerate(goals):
            if str(row.get("kind")) == "tech" and _int(row.get("tech_id")) == item_id:
                goals[i] = job
                planet.lf_goals = goals
                return job
        if len(goals) >= _MAX:
            return None
        planet.lf_goals = goals + [job]
        return job
    return None


def remove_lf_goal(planet: Any, index: int) -> None:
    goals = list(planet.lf_goals or [])
    if index < 0 or index >= len(goals):
        return
    goals.pop(index)
    planet.lf_goals = goals


def move_lf_goal(planet: Any, index: int, delta: int) -> None:
    goals = list(planet.lf_goals or [])
    dest = index + int(delta)
    if index < 0 or index >= len(goals) or dest < 0 or dest >= len(goals):
        return
    goals[index], goals[dest] = goals[dest], goals[index]
    planet.lf_goals = goals


def race_owns_building(planet: Any, tech_id: int) -> bool:
    race = str(getattr(planet, "lf_race", "") or "")
    return bool(race) and race_from_building_id(tech_id) == race
