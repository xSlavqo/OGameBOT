"""
Kolejka budowy odczytana ze strony.

Gra pobiera surowce i pokazuje czas dopiero, gdy dana pozycja ruszy.
Czekające pozycje: koszt i czas liczy bot (koniec poprzedniej + czas poziomu).
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.calc.costs import building_time_s, level_cost
from backend.bot.game.calc.data import BUILDINGS

_RES = ("metal", "crystal", "deuterium")
_STORAGE_KEYS = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}


def chain_queue(running: dict[str, Any] | None, waiting: list[dict[str, Any]], facilities: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """Pozycje z absolutnymi start/end. Pierwsza (już budowana) ma paid=True."""
    robotics = int(facilities.get("robotics") or 0)
    nanite = int(facilities.get("nanite") or 0)
    speed = float(facilities.get("speed") or 1) or 1
    items: list[dict[str, Any]] = []
    cursor = now

    if running and int(running.get("end") or 0) > now:
        to_level = int(running.get("to") or 0)
        end = float(running["end"])
        item_id = int(running.get("id") or 0)
        items.append(_item(item_id, to_level, now, end, paid=True))
        cursor = end
        robotics, nanite = _after_level(item_id, to_level, robotics, nanite)

    for raw in waiting:
        item_id = int(raw.get("id") or 0)
        to_level = int(raw.get("to") or 0)
        if item_id <= 0 or to_level <= 0:
            continue
        seconds = _seconds(item_id, to_level, robotics, nanite, speed)
        start = cursor
        end = cursor + seconds
        items.append(_item(item_id, to_level, start, end, paid=False))
        cursor = end
        robotics, nanite = _after_level(item_id, to_level, robotics, nanite)
    return items


def seed_steps(items: list[dict[str, Any]], now: float) -> list[dict[str, Any]]:
    """Kroki do wstawienia w planer: koszt czekających schodzi dopiero w chwili ich startu."""
    steps = []
    for item in items:
        if item["end"] <= now:
            continue
        remaining = item["end"] - max(now, item["start"])
        if item["start"] > now:
            remaining = item["end"] - item["start"]
        cost = item["cost"] if not item["paid"] else {name: 0 for name in _RES}
        steps.append(
            {
                "kind": "building",
                "slot": True,
                "id": item["id"],
                "name": item["name"],
                "from": max(0, item["to"] - 1),
                "to": item["to"],
                "count": 1,
                "cost": {name: int(cost.get(name) or 0) for name in _RES},
                "seconds": max(1, int(round(remaining))),
                "reason": "już w kolejce",
                "roi_h": None,
                "start_s": 0,
            }
        )
    return steps


def occupied_at(items: list[dict[str, Any]], now: float) -> int:
    return sum(1 for item in items if float(item.get("end") or 0) > now)


def wake_at(items: list[dict[str, Any]], now: float, refill_at: int) -> float:
    """Kiedy liczba budów spadnie do progu uzupełnienia."""
    ends = sorted(float(item["end"]) for item in items if float(item.get("end") or 0) > now)
    if len(ends) <= refill_at:
        return now
    return ends[len(ends) - refill_at - 1]


def project_resources(record: dict[str, Any], now: float) -> dict[str, float]:
    """Surowce z chwili odczytu + produkcja − koszty pozycji, które zdążyły ruszyć."""
    resources = {name: float((record.get("resources") or {}).get(name) or 0) for name in _RES}
    hourly = [float(x) for x in (record.get("hourly") or [0, 0, 0])]
    while len(hourly) < 3:
        hourly.append(0.0)
    storage = record.get("storage") or {}
    caps = [float(storage.get(name) or 10_000) for name in _RES]
    cursor = float(record.get("seen_at") or now)
    points: list[tuple[float, str, dict]] = []
    for item in record.get("queue") or []:
        if not item.get("paid"):
            points.append((float(item["start"]), "pay", item))
        points.append((float(item["end"]), "done", item))
    points.sort()
    for moment, kind, item in points:
        if moment > now:
            break
        _accrue(resources, hourly, caps, cursor, moment)
        cursor = moment
        if kind == "pay":
            for i, name in enumerate(_RES):
                resources[name] -= float((item.get("cost") or {}).get(name) or 0)
        else:
            delta = item.get("hourly_delta") or [0, 0, 0]
            for i in range(3):
                hourly[i] += float(delta[i] if i < len(delta) else 0)
    _accrue(resources, hourly, caps, cursor, now)
    return resources


def _item(item_id: int, to_level: int, start: float, end: float, *, paid: bool) -> dict[str, Any]:
    cost = {name: 0 for name in _RES}
    name = ""
    if item_id in BUILDINGS and to_level > 0:
        name = BUILDINGS[item_id][1]
        if not paid:
            priced = level_cost(item_id, to_level)
            cost = {res: int(priced[res]) for res in _RES}
    return {
        "id": item_id,
        "name": name,
        "to": to_level,
        "start": start,
        "end": end,
        "paid": paid,
        "cost": cost,
        "hourly_delta": [0, 0, 0],
    }


def _seconds(item_id: int, to_level: int, robotics: int, nanite: int, speed: float) -> int:
    if item_id not in BUILDINGS or to_level <= 0:
        return 60
    return building_time_s(item_id, to_level - 1, to_level, robotics=robotics, nanite=nanite, speed=speed)


def _after_level(item_id: int, to_level: int, robotics: int, nanite: int) -> tuple[int, int]:
    if item_id == 14:
        robotics = max(robotics, to_level)
    if item_id == 15:
        nanite = max(nanite, to_level)
    return robotics, nanite


def _accrue(resources: dict[str, float], hourly: list[float], caps: list[float], start: float, end: float) -> None:
    hours = (end - start) / 3600
    if hours <= 0:
        return
    for i, name in enumerate(_RES):
        if resources[name] >= caps[i]:
            continue
        resources[name] = min(caps[i], resources[name] + hourly[i] * hours)


def finished_levels(record: dict[str, Any], now: float) -> dict[str, int]:
    """Poziom z kafelka, a jeśli budowa już się skończyła — poziom docelowy."""
    levels: dict[str, int] = {}
    for key, level in (record.get("levels") or {}).items():
        levels[str(key)] = int(level or 0)
    for item in record.get("queue") or []:
        if float(item.get("end") or 0) > now:
            continue
        key = str(item.get("id") or "")
        if not key:
            continue
        levels[key] = max(levels.get(key, 0), int(item.get("to") or 0))
    return levels


def patch_planet(raw: dict[str, Any], record: dict[str, Any], now: float) -> dict[str, Any]:
    """Planeta z Imperium, ale surowce, poziomy i energia z ostatniego odczytu."""
    planet = dict(raw)
    values = dict(raw.get("values") or {})
    resources = project_resources(record, now)
    storage = record.get("storage") or {}
    for name, key in _STORAGE_KEYS.items():
        values[name] = int(resources.get(name) or 0)
        if storage.get(name):
            values[key] = int(storage[name])
    for key, level in finished_levels(record, now).items():
        values[key] = int(level)
    if record.get("sats") is not None:
        values["212"] = int(record["sats"])
    planet["values"] = values
    planet["production"] = {"hourly": list(record.get("hourly") or [0, 0, 0])}
    produced = record.get("energy_produced")
    used = record.get("energy_used")
    if produced is not None and used is not None:
        planet["energy_produced"] = int(produced)
        planet["energy_used"] = int(used)
    return planet


def stamp() -> float:
    return time.time()
