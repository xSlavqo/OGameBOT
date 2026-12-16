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
from backend.bot.game.calc.production import (
    energy_ratio,
    mine_energy,
    planned_hourly,
    solar_energy,
    storage_capacity,
)
from backend.bot.game.empire.store import apply_planet_progress

_RES = ("metal", "crystal", "deuterium")
_STORAGE_KEYS = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
_STORAGE_IDS = {22: "metal", 23: "crystal", 24: "deuterium"}


def chain_queue(running: dict[str, Any] | None, waiting: list[dict[str, Any]], facilities: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """Pozycje z absolutnymi start/end. Pierwsza (już budowana) ma paid=True."""
    robotics = int(facilities.get("robotics") or 0)
    nanite = int(facilities.get("nanite") or 0)
    robotics_now = robotics
    nanite_now = nanite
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
        known = int(raw.get("seconds") or raw.get("build_seconds") or 0)
        if known > 0:
            # Czas z panelu jest dla robotów i nanitów, które już stoją.
            # Poziomy fabryki przed tym budynkiem skracają go: roboty liniowo, nanity o połowę.
            seconds = scale_game_seconds(known, robotics_now, nanite_now, robotics, nanite)
        else:
            seconds = _seconds(item_id, to_level, robotics, nanite, speed)
        start = cursor
        end = cursor + seconds
        items.append(_item(item_id, to_level, start, end, paid=False, game_seconds=known if known > 0 else None))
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
        paid = bool(item.get("paid"))
        cost = item.get("cost") if not paid else {name: 0 for name in _RES}
        if not isinstance(cost, dict):
            cost = {name: 0 for name in _RES}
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


def _transports_between(coords, start: float, end: float) -> list[dict]:
    """Transporty, które lądują w (start, end] — ładunek jeszcze nie jest w odczycie."""
    if not coords or end <= start:
        return []
    try:
        from backend.bot.game.fleet_watch.store import incoming_transports
    except Exception:
        return []
    return [row for row in incoming_transports(str(coords), after=start) if float(row["at"]) <= end]


def project_resources(record: dict[str, Any], now: float) -> dict[str, float]:
    return project_state(record, now)["resources"]


def project_state(record: dict[str, Any], now: float) -> dict[str, Any]:
    """Surowce, produkcja, magazyn i energia od odczytu do `now`, z uwzględnieniem skończonych budów."""
    resources = {name: float((record.get("resources") or {}).get(name) or 0) for name in _RES}
    levels = {str(key): int(level or 0) for key, level in (record.get("levels") or {}).items()}
    storage = {name: float((record.get("storage") or {}).get(name) or 10_000) for name in _RES}
    produced = float(record["energy_produced"]) if record.get("energy_produced") is not None else None
    used = float(record["energy_used"]) if record.get("energy_used") is not None else None
    meta = record.get("_calc") or {}
    speed = float(meta.get("speed") or 1) or 1
    tmax = int(meta.get("tmax") or 0)
    slot = int(meta.get("slot") or 0)
    plasma = int(meta.get("plasma") or 0)
    hourly = _hourly_from(levels, speed, tmax, slot, plasma, produced, used)
    cursor = float(record.get("seen_at") or now)
    points: list[tuple[float, str, dict]] = []
    for item in record.get("queue") or []:
        if not item.get("paid"):
            points.append((float(item["start"]), "pay", item))
        points.append((float(item["end"]), "done", item))
    for drop in _transports_between(record.get("coords"), cursor, now):
        points.append((float(drop["at"]), "drop", drop))
    points.sort()
    for moment, kind, item in points:
        if moment > now:
            break
        caps = [storage[name] for name in _RES]
        _accrue(resources, hourly, caps, cursor, moment)
        cursor = moment
        if kind == "drop":
            for name in _RES:
                resources[name] += float(item.get(name) or 0)
            continue
        if kind == "pay":
            for name in _RES:
                resources[name] -= float((item.get("cost") or {}).get(name) or 0)
            continue
        item_id = int(item.get("id") or 0)
        to_level = int(item.get("to") or 0)
        levels[str(item_id)] = max(levels.get(str(item_id), 0), to_level)
        if item_id in (1, 2, 3) and used is not None:
            used += mine_energy(item_id, to_level) - mine_energy(item_id, to_level - 1)
        if item_id == 4 and produced is not None:
            produced += solar_energy(to_level) - solar_energy(to_level - 1)
        if item_id in _STORAGE_IDS:
            name = _STORAGE_IDS[item_id]
            storage[name] = max(storage[name], float(storage_capacity(to_level)))
        hourly = _hourly_from(levels, speed, tmax, slot, plasma, produced, used)
    caps = [storage[name] for name in _RES]
    _accrue(resources, hourly, caps, cursor, now)
    return {
        "resources": resources,
        "hourly": [int(x) for x in hourly],
        "storage": {name: int(storage[name]) for name in _RES},
        "levels": levels,
        "energy_produced": None if produced is None else int(produced),
        "energy_used": None if used is None else int(used),
    }


def _hourly_from(levels, speed, tmax, slot, plasma, produced, used) -> list[float]:
    return [
        float(x)
        for x in planned_hourly(
            levels, speed, tmax, slot, plasma,
            energy=energy_ratio(produced, used),
        )
    ]


def _item(item_id: int, to_level: int, start: float, end: float, *, paid: bool, game_seconds: int | None = None) -> dict[str, Any]:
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
        "build_seconds": int(game_seconds) if game_seconds else None,
    }


def scale_game_seconds(known: int, robotics_now: int, nanite_now: int, robotics: int, nanite: int) -> int:
    """Czas z gry przy obecnych fabrykach, skrócony o poziomy, które skończą się wcześniej."""
    seconds = max(1, int(known))
    extra_nanite = max(0, int(nanite) - int(nanite_now))
    if extra_nanite:
        seconds = max(1, seconds // (2 ** extra_nanite))
    if int(robotics) > int(robotics_now):
        seconds = max(1, seconds * (1 + int(robotics_now)) // (1 + int(robotics)))
    return seconds


def apply_facility_times(items: list[dict[str, Any]], facilities: dict[str, Any]) -> list[dict[str, Any]]:
    """Przelicza start/koniec kolejki z Imperium. Czas z gry zostaje, fabryki przed budynkiem go skracają."""
    robotics = int(facilities.get("robotics") or 0)
    nanite = int(facilities.get("nanite") or 0)
    robotics_now, nanite_now = robotics, nanite
    out: list[dict[str, Any]] = []
    cursor: float | None = None
    for raw in items or []:
        if not isinstance(raw, dict):
            continue
        item = dict(raw)
        known = int(item.get("build_seconds") or 0)
        if item.get("paid") or known <= 0:
            cursor = float(item.get("end") or cursor or 0)
        else:
            if cursor is None:
                cursor = float(item.get("start") or 0)
            seconds = scale_game_seconds(known, robotics_now, nanite_now, robotics, nanite)
            item["start"] = cursor
            item["end"] = cursor + seconds
            cursor = item["end"]
        robotics, nanite = _after_level(int(item.get("id") or 0), int(item.get("to") or 0), robotics, nanite)
        out.append(item)
    return out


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
    """Planeta z Imperium, ale surowce / poziomy / energia / produkcja z projekcji odczytu."""
    planet = dict(raw)
    values = dict(raw.get("values") or {})
    state = project_state(record, now)
    for name, key in _STORAGE_KEYS.items():
        values[name] = int(state["resources"].get(name) or 0)
        values[key] = int(state["storage"].get(name) or values.get(key) or 10_000)
    for key, level in state["levels"].items():
        values[key] = max(int(values.get(key) or 0), int(level))
    if record.get("sats") is not None:
        values["212"] = int(record["sats"])
    planet["values"] = values
    planet["production"] = {"hourly": list(state["hourly"])}
    if state["energy_produced"] is not None and state["energy_used"] is not None:
        planet["energy_produced"] = state["energy_produced"]
        planet["energy_used"] = state["energy_used"]
    return planet


def sync_finished(record: dict[str, Any], raw: dict[str, Any], speed: float, now: float) -> bool:
    """Po skończonych budowach: nowy stan bazowy w record + zawsze dopisz postęp do Imperium."""
    state = project_state(record, now)
    collapsed = False
    if any(float(item.get("end") or 0) <= now for item in (record.get("queue") or [])) or _levels_behind(record, now):
        record["seen_at"] = now
        record["resources"] = {name: int(state["resources"][name]) for name in _RES}
        record["levels"] = {key: int(level) for key, level in state["levels"].items()}
        record["storage"] = dict(state["storage"])
        record["hourly"] = list(state["hourly"])
        if state["energy_produced"] is not None:
            record["energy_produced"] = state["energy_produced"]
        if state["energy_used"] is not None:
            record["energy_used"] = state["energy_used"]
        alive = []
        for item in record.get("queue") or []:
            if float(item.get("end") or 0) <= now:
                continue
            item = dict(item)
            if float(item.get("start") or 0) <= now:
                item["paid"] = True
                item["cost"] = {name: 0 for name in _RES}
            alive.append(item)
        record["queue"] = alive
        collapsed = True
    empire_changed = apply_planet_progress(
        raw.get("id"),
        {
            "levels": state["levels"],
            "storage": {_STORAGE_KEYS[name]: state["storage"].get(name) for name in _RES},
            "energy_produced": state["energy_produced"],
            "energy_used": state["energy_used"],
            "sats": record.get("sats"),
            "production_hourly": state["hourly"],
        },
    )
    return collapsed or empire_changed


def _levels_behind(record: dict, now: float) -> bool:
    levels = record.get("levels") or {}
    for item in record.get("queue") or []:
        if float(item.get("end") or 0) > now:
            continue
        key = str(item.get("id") or "")
        if key and int(item.get("to") or 0) > int(levels.get(key) or 0):
            return True
    return False


def hourly_paused(record: dict[str, Any]) -> list[str]:
    """Surowce, przy których pasek pokazał 0/h przy pełnym magazynie → produkcja ze wzoru, spauzowana.

    Gdy surowców jest wyraźnie więcej niż pojemność, odczyt magazynu jest zły — to nie pauza.
    """
    seen = record.get("hourly_seen") or [0, 0, 0]
    resources = record.get("resources") or {}
    storage = record.get("storage") or {}
    paused = []
    for i, name in enumerate(_RES):
        got = int(seen[i] if i < len(seen) else 0)
        have = int(resources.get(name) or 0)
        cap = int(storage.get(name) or 10_000)
        at_cap = have >= cap and have <= cap + max(100, int(cap * 0.02))
        if got == 0 and at_cap:
            paused.append(name)
    return paused


def stamp() -> float:
    return time.time()
