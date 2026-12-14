"""
Live stan planety w Imperium: produkcja potential/current, kolejki, sync bez skanu.

Imperium = serce. Ta warstwa zapisuje korekty (Surowce, koniec budowy/satelity).
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.calc.costs import unit_time_s
from backend.bot.game.calc.production import (
    energy_ratio,
    mine_energy,
    planned_hourly,
    planet_slot,
    satellite_energy,
    solar_energy,
    storage_capacity,
    temperature_max,
)
from backend.bot.game.empire.store import load_empire_data, save_empire_data

_RES = ("metal", "crystal", "deuterium")
_STORAGE_KEYS = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
_STORAGE_IDS = {22: "metal", 23: "crystal", 24: "deuterium"}
_MINES = (1, 2, 3)


def recompute_production(planet: dict[str, Any], speed: float) -> dict[str, Any]:
    """Ustawia production.potential / current / hourly / paused."""
    values = dict(planet.get("values") or {})
    levels = {str(i): int(values.get(str(i)) or 0) for i in (*_MINES, 4, 12, 22, 23, 24, 14, 15, 21, 212)}
    tmax = temperature_max(planet.get("temperature"))
    slot = planet_slot(planet.get("coordinates"))
    plasma = int(values.get("122") or 0)
    produced = planet.get("energy_produced")
    used = planet.get("energy_used")
    if produced is None or used is None:
        produced, used = _energy_from_levels(levels, tmax)
        planet["energy_produced"] = produced
        planet["energy_used"] = used
    ratio = energy_ratio(produced, used)
    potential = planned_hourly(levels, speed, tmax, slot, plasma, energy=1.0)
    with_energy = planned_hourly(levels, speed, tmax, slot, plasma, energy=ratio)
    resources = {name: int(values.get(name) or 0) for name in _RES}
    storage = {name: max(10_000, int(values.get(key) or 0)) for name, key in _STORAGE_KEYS.items()}
    paused = []
    current = []
    for i, name in enumerate(_RES):
        have = resources[name]
        cap = storage[name]
        at_cap = have >= cap and have <= cap + max(100, int(cap * 0.02))
        if at_cap:
            current.append(0)
            paused.append(name)
        else:
            current.append(int(with_energy[i]))
    prod = dict(planet.get("production") or {})
    prod["potential"] = [int(x) for x in potential]
    prod["current"] = current
    prod["paused"] = paused
    prod["hourly"] = list(current)
    prod["daily"] = [x * 24 for x in current]
    prod["weekly"] = [x * 168 for x in current]
    planet["production"] = prod
    planet["values"] = values
    return prod


def _energy_from_levels(levels: dict, tmax: int) -> tuple[int, int]:
    produced = solar_energy(int(levels.get("4") or 0)) + int(levels.get("212") or 0) * satellite_energy(tmax)
    used = sum(mine_energy(mine, int(levels.get(str(mine)) or 0)) for mine in _MINES)
    return int(produced), int(used)


def merge_scan_planets(scanned: list[dict], previous: list[dict]) -> list[dict]:
    """Skan nadpisuje planetę, ale zachowuje kolejki / seen_at / sources.supplies_at."""
    old_by_id = {str(p.get("id") or ""): p for p in previous if isinstance(p, dict)}
    out = []
    for planet in scanned:
        if not isinstance(planet, dict):
            continue
        pid = str(planet.get("id") or "")
        old = old_by_id.get(pid) or {}
        for key in ("queue_buildings", "queue_shipyard", "seen_at"):
            if old.get(key) is not None and planet.get(key) is None:
                planet[key] = old[key]
        sources = dict(old.get("sources") or {})
        sources["empire_scan_at"] = time.time()
        if (old.get("sources") or {}).get("supplies_at"):
            sources["supplies_at"] = old["sources"]["supplies_at"]
        planet["sources"] = sources
        out.append(planet)
    return out


def upsert_planet_live(planet_id: str, patch: dict[str, Any], *, speed: float | None = None) -> bool:
    """Nadpisuje wybrane pola planety w Imperium i przelicza produkcję."""
    pid = str(planet_id or "")
    if not pid or not patch:
        return False
    data = load_empire_data()
    planet = next((row for row in (data.get("planets") or []) if str(row.get("id") or "") == pid), None)
    if not isinstance(planet, dict):
        return False
    if speed is None:
        speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    _apply_patch(planet, patch)
    recompute_production(planet, speed)
    save_empire_data(data)
    return True


def _apply_patch(planet: dict, patch: dict) -> None:
    values = dict(planet.get("values") or {})
    for key, level in (patch.get("levels") or {}).items():
        values[str(key)] = int(level or 0)
    for key, amount in (patch.get("storage_caps") or patch.get("storage") or {}).items():
        values[str(key)] = int(amount or 0)
    for name in _RES:
        if name in (patch.get("resources") or {}):
            values[name] = int(patch["resources"][name] or 0)
    if patch.get("sats") is not None:
        values["212"] = int(patch["sats"])
    planet["values"] = values
    for key in ("energy_produced", "energy_used", "seen_at", "queue_buildings", "queue_shipyard"):
        if key in patch:
            planet[key] = patch[key]
    if patch.get("sources"):
        sources = dict(planet.get("sources") or {})
        sources.update(patch["sources"])
        planet["sources"] = sources


def shipyard_item_from_order(count: int, shipyard: int, nanite: int, speed: float, now: float) -> dict[str, Any]:
    """Zamówienie Z satelit → pozycja z remaining i next_end na pierwszą sztukę."""
    count = max(1, int(count))
    unit_s = max(1, int(unit_time_s(212, 1, shipyard=shipyard, nanite=nanite, speed=speed)))
    return {
        "id": 212,
        "name": "Satelita słoneczny",
        "remaining": count,
        "unit_s": unit_s,
        "next_end": now + unit_s,
        "start": now,
    }


def apply_finished(planet: dict[str, Any], speed: float, now: float) -> bool:
    """Końce budynków + każda ukończona satelita. True = coś się zmieniło."""
    changed = False
    values = dict(planet.get("values") or {})
    tmax = temperature_max(planet.get("temperature"))
    sat_one = satellite_energy(tmax)

    buildings = list(planet.get("queue_buildings") or [])
    alive_b = []
    for item in buildings:
        end = float(item.get("end") or 0)
        if end > now:
            alive_b.append(item)
            continue
        changed = True
        item_id = int(item.get("id") or 0)
        to_level = int(item.get("to") or 0)
        values[str(item_id)] = max(int(values.get(str(item_id)) or 0), to_level)
        if item_id in _STORAGE_IDS:
            name = _STORAGE_IDS[item_id]
            values[_STORAGE_KEYS[name]] = max(
                int(values.get(_STORAGE_KEYS[name]) or 0), storage_capacity(to_level)
            )
        if item_id in _MINES:
            used = int(planet.get("energy_used") or 0)
            used += mine_energy(item_id, to_level) - mine_energy(item_id, to_level - 1)
            planet["energy_used"] = used
        if item_id == 4:
            produced = int(planet.get("energy_produced") or 0)
            produced += solar_energy(to_level) - solar_energy(to_level - 1)
            planet["energy_produced"] = produced
    planet["queue_buildings"] = alive_b

    shipyard = list(planet.get("queue_shipyard") or [])
    alive_s = []
    for item in shipyard:
        item = dict(item)
        if int(item.get("id") or 0) != 212:
            if float(item.get("end") or item.get("next_end") or 0) > now:
                alive_s.append(item)
            else:
                changed = True
            continue
        remaining = int(item.get("remaining") or 0)
        unit_s = max(1, int(item.get("unit_s") or 1))
        next_end = float(item.get("next_end") or 0)
        if remaining <= 0:
            changed = True
            continue
        if next_end > now:
            alive_s.append(item)
            continue
        done = int((now - next_end) // unit_s) + 1
        done = max(1, min(remaining, done))
        values["212"] = int(values.get("212") or 0) + done
        planet["energy_produced"] = int(planet.get("energy_produced") or 0) + done * sat_one
        remaining -= done
        changed = True
        if remaining > 0:
            item["remaining"] = remaining
            item["next_end"] = next_end + done * unit_s
            alive_s.append(item)
    planet["queue_shipyard"] = alive_s
    planet["values"] = values
    if changed:
        for item in planet["queue_buildings"]:
            if float(item.get("start") or 0) <= now and not item.get("paid"):
                item["paid"] = True
                item["cost"] = {name: 0 for name in _RES}
        _accrue_resources(planet, now, speed)
        recompute_production(planet, speed)
    return changed


def _accrue_resources(planet: dict, now: float, speed: float) -> None:
    """Dokłada surowce od seen_at według current (z pauzą magazynu)."""
    seen = float(planet.get("seen_at") or now)
    if now <= seen:
        planet["seen_at"] = now
        return
    # najpierw current z chwili seen_at (przed końcem budów już policzone w production)
    values = dict(planet.get("values") or {})
    prod = planet.get("production") or {}
    current = [float(x or 0) for x in (prod.get("current") or prod.get("hourly") or [0, 0, 0])]
    while len(current) < 3:
        current.append(0.0)
    hours = (now - seen) / 3600
    for i, name in enumerate(_RES):
        cap = float(values.get(_STORAGE_KEYS[name]) or 10_000)
        have = float(values.get(name) or 0)
        if have >= cap:
            continue
        values[name] = int(min(cap, have + current[i] * hours))
    planet["values"] = values
    planet["seen_at"] = now


def tick_empire_brain() -> bool:
    """Co obrót pętli: końce budów/satelit na wszystkich planetach. Bez przeglądarki."""
    data = load_empire_data()
    speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    now = time.time()
    changed = False
    for planet in data.get("planets") or []:
        if not isinstance(planet, dict) or int(planet.get("type") or 1) != 1:
            continue
        if apply_finished(planet, speed, now):
            changed = True
        elif "potential" not in (planet.get("production") or {}):
            recompute_production(planet, speed)
            changed = True
    if changed:
        save_empire_data(data)
    return changed


def migrate_stan_queues_into_empire() -> int:
    """Jednorazowo: kolejki / seen_at z stan.json → Imperium, jeśli brak queue_buildings."""
    from backend.bot.game.autobuild.store import load_stan

    data = load_empire_data()
    speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    stan = load_stan()
    records = stan.get("planets") if isinstance(stan.get("planets"), dict) else {}
    moved = 0
    now = time.time()
    for planet in data.get("planets") or []:
        if not isinstance(planet, dict):
            continue
        pid = str(planet.get("id") or "")
        record = records.get(pid)
        if not isinstance(record, dict):
            continue
        if planet.get("queue_buildings") is not None:
            continue
        planet["queue_buildings"] = list(record.get("queue") or [])
        planet["seen_at"] = float(record.get("seen_at") or now)
        if record.get("energy_produced") is not None:
            planet["energy_produced"] = int(record["energy_produced"])
        if record.get("energy_used") is not None:
            planet["energy_used"] = int(record["energy_used"])
        values = dict(planet.get("values") or {})
        for name in _RES:
            if (record.get("resources") or {}).get(name) is not None:
                values[name] = int(record["resources"][name])
            cap = (record.get("storage") or {}).get(name)
            if cap:
                values[_STORAGE_KEYS[name]] = max(int(values.get(_STORAGE_KEYS[name]) or 0), int(cap))
        for key, level in (record.get("levels") or {}).items():
            values[str(key)] = max(int(values.get(str(key)) or 0), int(level or 0))
        if record.get("sats") is not None:
            values["212"] = max(int(values.get("212") or 0), int(record["sats"]))
        planet["values"] = values
        planet["queue_shipyard"] = list(planet.get("queue_shipyard") or [])
        planet["sources"] = {"supplies_at": planet["seen_at"], "migrated_from_stan": True}
        recompute_production(planet, speed)
        moved += 1
    if moved:
        save_empire_data(data)
    return moved
