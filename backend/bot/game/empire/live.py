"""
Live stan planety w Imperium: produkcja potential/current, kolejki, sync bez skanu.

Imperium = serce. Ta warstwa zapisuje korekty (Surowce, koniec budowy/satelity).
"""

from __future__ import annotations

import re
import time
from typing import Any

from backend.bot.game.calc.costs import unit_time_s
from backend.bot.game.calc.production import (
    crawler_energy_used,
    energy_production_factor,
    energy_ratio,
    mine_energy,
    planned_hourly,
    planet_slot,
    satellite_energy,
    storage_capacity,
    temperature_max,
    total_energy_produced,
)
from backend.bot.game.empire.store import load_empire_data, save_empire_data

_RES = ("metal", "crystal", "deuterium")
_STORAGE_KEYS = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
_STORAGE_IDS = {22: "metal", 23: "crystal", 24: "deuterium"}
_MINES = (1, 2, 3)
_BUILDING_TEXT_KEYS = ("1", "2", "3", "4", "12", "14", "15", "21", "22", "23", "24", "212")


def recompute_production(planet: dict[str, Any], speed: float) -> dict[str, Any]:
    """Ustawia production.potential / current / hourly / paused."""
    values = dict(planet.get("values") or {})
    levels = {
        str(i): int(values.get(str(i)) or 0)
        for i in (*_MINES, 4, 12, 22, 23, 24, 14, 15, 21, 212, 113, 217)
    }
    tmax = temperature_max(planet.get("temperature"))
    slot = planet_slot(planet.get("coordinates"))
    plasma = int(values.get("122") or 0)
    produced = planet.get("energy_produced")
    used = planet.get("energy_used")
    if produced is None or used is None:
        produced, used = _energy_from_levels(levels, tmax, **_energy_boost_flags(planet))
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


def _energy_from_levels(
    levels: dict,
    tmax: int,
    *,
    collector: bool = False,
    engineer: bool = True,
    commanding_staff: bool = True,
) -> tuple[int, int]:
    """Pełny bilans: słońce + fuzyjna(tech 113) + satelity × boosty; zużycie kopalń + pełzacze."""
    factor = energy_production_factor(
        collector=collector,
        engineer=engineer,
        commanding_staff=commanding_staff,
    )
    produced = total_energy_produced(
        solar=int(levels.get("4") or 0),
        fusion=int(levels.get("12") or 0),
        energy_tech=int(levels.get("113") or 0),
        sats=int(levels.get("212") or 0),
        tmax=tmax,
        factor=factor,
    )
    used = sum(mine_energy(mine, int(levels.get(str(mine)) or 0)) for mine in _MINES)
    used += crawler_energy_used(
        int(levels.get("217") or 0),
        int(levels.get("1") or 0),
        int(levels.get("2") or 0),
        int(levels.get("3") or 0),
    )
    return int(produced), int(used)


def _energy_boost_flags(planet: dict[str, Any] | None = None) -> dict[str, bool]:
    """Klasa z Imperium; oficerów jak geolog przy kopalniach — domyślnie włączone."""
    collector = False
    data = load_empire_data()
    uni = data.get("universe") or {}
    cls = str(uni.get("player_class") or "")
    if cls in ("Kolekcjoner", "Collector", "collector"):
        collector = True
    officers = uni.get("officers") if isinstance(uni.get("officers"), dict) else {}
    return {
        "collector": collector,
        "engineer": bool(officers.get("engineer", True)),
        "commanding_staff": bool(officers.get("commanding_staff", True)),
    }


def _sync_planet_derived(planet: dict[str, Any], speed: float, *, keep_live_energy: bool = False) -> None:
    """
    Pełny łańcuch po zmianie planety: energia → produkcja → texts → bilans.
    Pasek/skan/delty = prawda. Wzór tylko gdy jeszcze nie było żadnego odczytu.
    """
    values = dict(planet.get("values") or {})
    levels = {
        str(i): int(values.get(str(i)) or 0)
        for i in (*_MINES, 4, 12, 22, 23, 24, 14, 15, 21, 212, 113, 217)
    }
    tmax = temperature_max(planet.get("temperature"))
    # keep_live_energy albo już mamy liczby z paska/skanu/delt → nie nadpisuj wzorem
    have_live = planet.get("energy_produced") is not None and planet.get("energy_used") is not None
    if keep_live_energy or have_live:
        produced = int(planet.get("energy_produced") or 0)
        used = int(planet.get("energy_used") or 0)
    else:
        flags = _energy_boost_flags(planet)
        produced, used = _energy_from_levels(levels, tmax, **flags)
        planet["energy_produced"] = produced
        planet["energy_used"] = used
    balance = int(produced) - int(used)
    planet["energy"] = f"+{balance}" if balance >= 0 else str(balance)
    planet["values"] = values
    recompute_production(planet, speed)
    _sync_texts(planet)
    refresh_incoming_energy(planet)


def _sync_texts(planet: dict[str, Any]) -> None:
    """texts pod WWW = values + nawias z aktywnej kolejki Imperium."""
    values = planet.get("values") or {}
    texts = dict(planet.get("texts") or {})
    now = time.time()
    building_to = {}
    for item in planet.get("queue_buildings") or []:
        if float(item.get("end") or 0) <= now:
            continue
        key = str(item.get("id") or "")
        if key:
            building_to[key] = int(item.get("to") or 0)
    sat_remaining = 0
    for item in planet.get("queue_shipyard") or []:
        if int(item.get("id") or 0) != 212:
            continue
        if int(item.get("remaining") or 0) <= 0:
            continue
        if float(item.get("next_end") or item.get("end") or 0) <= 0:
            continue
        sat_remaining += int(item.get("remaining") or 0)
    for key in _BUILDING_TEXT_KEYS:
        have = int(values.get(key) or 0)
        if key == "212":
            texts[key] = f"{have} ( {sat_remaining} )" if sat_remaining > 0 else str(have)
            continue
        to = building_to.get(key)
        if to is not None and to > have:
            texts[key] = f"{have} ( {to} )"
        else:
            texts[key] = str(have)
    planet["texts"] = texts


def satellite_energy_milestones(planet: dict[str, Any], now: float | None = None) -> list[dict[str, Any]]:
    """Projekcja: kiedy +1 satelita / +energia (po sztuce z queue_shipyard)."""
    now = float(now if now is not None else time.time())
    sat_one = _sat_energy_one(planet)
    have = int((planet.get("values") or {}).get("212") or 0)
    out = []
    for item in planet.get("queue_shipyard") or []:
        if int(item.get("id") or 0) != 212:
            continue
        remaining = int(item.get("remaining") or 0)
        unit_s = max(1, int(item.get("unit_s") or 1))
        next_end = float(item.get("next_end") or 0)
        if remaining <= 0 or next_end <= 0:
            continue
        for k in range(remaining):
            at = next_end + k * unit_s
            count_after = have + k + 1
            out.append({"at": at, "sats": count_after, "energy_delta": sat_one, "sats_delta": 1})
        have += remaining
    return out


_ORPHAN_TEXT = re.compile(r"^\s*(\d+)\s*\(\s*(\d+)\s*\)\s*$")


def _close_orphan_texts(planet: dict[str, Any]) -> bool:
    """Gdy texts ma N ( M ) a kolejka pusta — uznaj ukończone (naprawa skanu)."""
    values = dict(planet.get("values") or {})
    texts = planet.get("texts") or {}
    now = time.time()
    changed = False
    has_building_q = any(float(item.get("end") or 0) > now for item in (planet.get("queue_buildings") or []))
    has_ship_q = any(
        int(item.get("id") or 0) == 212 and int(item.get("remaining") or 0) > 0
        for item in (planet.get("queue_shipyard") or [])
    )
    for key in _BUILDING_TEXT_KEYS:
        m = _ORPHAN_TEXT.match(str(texts.get(key) or ""))
        if not m:
            continue
        shown = int(m.group(1))
        pending = int(m.group(2))
        have = int(values.get(key) or 0)
        if key == "212":
            if has_ship_q:
                continue
            # "6 ( 1 )" → +1 sztuka gdy values jeszcze = 6
            if have == shown and pending > 0:
                values["212"] = have + pending
                convert_incoming_energy(planet, _sat_energy_one(planet) * pending)
                changed = True
            continue
        if has_building_q:
            continue
        # budynek: "6 ( 7 )" → poziom docelowy 7
        to = pending
        if to > have:
            values[key] = to
            sid = int(key)
            if sid in _STORAGE_IDS:
                name = _STORAGE_IDS[sid]
                values[_STORAGE_KEYS[name]] = max(
                    int(values.get(_STORAGE_KEYS[name]) or 0), storage_capacity(to)
                )
            changed = True
    if changed:
        planet["values"] = values
    return changed


def merge_scan_planets(scanned: list[dict], previous: list[dict]) -> list[dict]:
    """Skan nadpisuje planetę, ale zachowuje kolejki (z deltami) / sat_energy / seen_at."""
    old_by_id = {str(p.get("id") or ""): p for p in previous if isinstance(p, dict)}
    out = []
    for planet in scanned:
        if not isinstance(planet, dict):
            continue
        pid = str(planet.get("id") or "")
        old = old_by_id.get(pid) or {}
        # kolejki z energy_delta zostają — skan nie zna niedokończonych delt
        for key in ("queue_buildings", "queue_shipyard", "seen_at", "sat_energy"):
            if old.get(key) is not None and planet.get(key) is None:
                planet[key] = old[key]
        sources = dict(old.get("sources") or {})
        sources["empire_scan_at"] = time.time()
        if (old.get("sources") or {}).get("supplies_at"):
            sources["supplies_at"] = old["sources"]["supplies_at"]
        planet["sources"] = sources
        out.append(planet)
    return out


def upsert_planet_live(planet_id: str, patch: dict[str, Any], *, speed: float | None = None) -> dict[str, Any] | None:
    """Nadpisuje wybrane pola planety w Imperium i pełny łańcuch reakcji. Zwraca świeżą kopię."""
    pid = str(planet_id or "")
    if not pid or not patch:
        return None
    data = load_empire_data()
    planet = next((row for row in (data.get("planets") or []) if str(row.get("id") or "") == pid), None)
    if not isinstance(planet, dict):
        return None
    if speed is None:
        speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    keep_energy = _apply_patch(planet, patch)
    _sync_planet_derived(planet, speed, keep_live_energy=keep_energy)
    save_empire_data(data)
    return dict(planet)


def _apply_patch(planet: dict, patch: dict) -> bool:
    """Nakłada patch. True = zostaw energię z paska (świeży supplies)."""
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
    for key in ("energy_produced", "energy_used", "seen_at", "queue_buildings", "queue_shipyard", "sat_energy"):
        if key in patch:
            planet[key] = patch[key]
    keep_energy = False
    if patch.get("sources"):
        sources = dict(planet.get("sources") or {})
        sources.update(patch["sources"])
        planet["sources"] = sources
        if patch["sources"].get("supplies_at") and (
            "energy_produced" in patch or "energy_used" in patch
        ):
            keep_energy = True
    # pasek podał liczby → zostaw; wzór tylko gdy energii jeszcze nie było
    if "energy_produced" in patch or "energy_used" in patch:
        if planet.get("energy_produced") is not None and planet.get("energy_used") is not None:
            keep_energy = True
    return keep_energy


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


def append_building(
    planet_id: str,
    item_id: int,
    to_level: int,
    *,
    name: str = "",
    paid: bool = True,
    now: float | None = None,
    speed: float | None = None,
) -> dict[str, Any] | None:
    """
    Zdarzenie: dodano budowę. Czas z kalkulatora na danych Imperium → zapis kolejki.
    start = max(now, koniec ostatniej w kolejce); end = start + building_time_s.
    """
    from backend.bot.game.calc.costs import building_time_s, level_cost
    from backend.bot.game.calc.data import BUILDINGS

    pid = str(planet_id or "")
    item_id = int(item_id or 0)
    to_level = int(to_level or 0)
    if not pid or item_id <= 0 or to_level <= 0:
        return None
    data = load_empire_data()
    planet = next((row for row in (data.get("planets") or []) if str(row.get("id") or "") == pid), None)
    if not isinstance(planet, dict):
        return None
    if speed is None:
        speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    now = float(now if now is not None else time.time())
    values = planet.get("values") or {}
    robotics = int(values.get("14") or 0)
    nanite = int(values.get("15") or 0)
    queue = [dict(item) for item in (planet.get("queue_buildings") or []) if float(item.get("end") or 0) > now]
    for item in queue:
        bid = int(item.get("id") or 0)
        to = int(item.get("to") or 0)
        if bid == 14:
            robotics = max(robotics, to)
        if bid == 15:
            nanite = max(nanite, to)
    cursor = now
    if queue:
        cursor = max(cursor, max(float(item.get("end") or 0) for item in queue))
    from_level = max(int(values.get(str(item_id)) or 0), to_level - 1)
    for item in queue:
        if int(item.get("id") or 0) == item_id:
            from_level = max(from_level, int(item.get("to") or 0))
    seconds = max(
        1,
        int(building_time_s(item_id, from_level, to_level, robotics=robotics, nanite=nanite, speed=speed)),
    )
    meta = BUILDINGS.get(item_id)
    label = name or (meta[1] if meta else f"#{item_id}")
    cost = level_cost(item_id, to_level) if not paid else {"metal": 0, "crystal": 0, "deuterium": 0}
    entry = {
        "id": item_id,
        "name": label,
        "to": to_level,
        "start": cursor,
        "end": cursor + seconds,
        "paid": bool(paid),
        "cost": {k: int(cost.get(k) or 0) for k in _RES},
    }
    queue.append(entry)
    return upsert_planet_live(pid, {"queue_buildings": queue, "seen_at": now}, speed=speed)


_ENERGY_PRODUCERS = {4, 12}  # słońce / fuzyjna → +produced; kopalnie 1/2/3 → +used


def pending_satellite_energy(planet: dict[str, Any]) -> int:
    """Energia satelitów, które jeszcze stoją w kolejce stoczni."""
    one = _sat_energy_one(planet)
    total = 0
    for item in planet.get("queue_shipyard") or []:
        if int(item.get("id") or 0) != 212:
            continue
        total += max(0, int(item.get("remaining") or 0)) * one
    return total


def refresh_incoming_energy(planet: dict[str, Any]) -> int:
    """Przelicza incoming_energy z kolejek Imperium (elektrownia, fuzyjna, satelity)."""
    total = 0
    for item in planet.get("queue_buildings") or []:
        if int(item.get("id") or 0) not in _ENERGY_PRODUCERS:
            continue
        if item.get("energy_delta") is None:
            continue
        delta = int(item["energy_delta"])
        if delta > 0:
            total += delta
    total += pending_satellite_energy(planet)
    planet["incoming_energy"] = total
    return total


def convert_incoming_energy(planet: dict[str, Any], amount: int) -> int:
    """Jedyna ścieżka: incoming → energy_produced. Zwraca ile doliczono do produkcji."""
    amount = int(amount or 0)
    if amount <= 0 or planet.get("energy_produced") is None:
        return 0
    planet["energy_produced"] = int(planet["energy_produced"]) + amount
    have = max(0, int(planet.get("incoming_energy") or 0))
    planet["incoming_energy"] = max(0, have - amount)
    return amount


def _sat_energy_one(planet: dict[str, Any]) -> int:
    """Stała z panelu satelity, inaczej szacunek ze wzoru × boosty."""
    if planet.get("sat_energy") is not None:
        return max(0, int(planet["sat_energy"]))
    tmax = temperature_max(planet.get("temperature"))
    flags = _energy_boost_flags(planet)
    factor = energy_production_factor(**flags)
    return int(satellite_energy(tmax) * factor)


def _apply_building_energy_delta(planet: dict[str, Any], item: dict[str, Any]) -> None:
    """Koniec budynku: dolicz deltę z panelu (bez przeliczania całego bilansu)."""
    if item.get("energy_delta") is None:
        return
    if planet.get("energy_produced") is None or planet.get("energy_used") is None:
        return  # bez paska/skanu — zostaje wzór przy sync
    delta = int(item["energy_delta"])
    if delta == 0:
        return
    item_id = int(item.get("id") or 0)
    if item_id in _ENERGY_PRODUCERS and delta > 0:
        convert_incoming_energy(planet, delta)
    elif item_id in _ENERGY_PRODUCERS:
        planet["energy_produced"] = int(planet["energy_produced"]) + delta
    else:
        planet["energy_used"] = int(planet["energy_used"]) + delta


def apply_finished(planet: dict[str, Any], speed: float, now: float) -> bool:
    """Końce budynków + każda ukończona satelita (po sztuce). True = coś się zmieniło."""
    changed = False
    values = dict(planet.get("values") or {})
    energy_touched = False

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
        # energia dopiero przy końcu — nie w chwili kliknięcia
        planet["values"] = values
        before_p, before_u = planet.get("energy_produced"), planet.get("energy_used")
        _apply_building_energy_delta(planet, item)
        if planet.get("energy_produced") != before_p or planet.get("energy_used") != before_u:
            energy_touched = True
    planet["queue_buildings"] = alive_b

    shipyard = list(planet.get("queue_shipyard") or [])
    alive_s = []
    sat_one = _sat_energy_one(planet)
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
        # Jedna lub kilka zaległych sztuk; reszta zostaje w kolejce.
        done = int((now - next_end) // unit_s) + 1
        done = max(1, min(remaining, done))
        values["212"] = int(values.get("212") or 0) + done
        remaining -= done
        changed = True
        if convert_incoming_energy(planet, sat_one * done):
            energy_touched = True
        if remaining > 0:
            item["remaining"] = remaining
            item["next_end"] = next_end + done * unit_s
            alive_s.append(item)
    planet["queue_shipyard"] = alive_s
    planet["values"] = values
    if _close_orphan_texts(planet):
        changed = True
    if changed:
        for item in planet["queue_buildings"]:
            if float(item.get("start") or 0) <= now and not item.get("paid"):
                item["paid"] = True
                item["cost"] = {name: 0 for name in _RES}
        _accrue_resources(planet, now, speed)
        # delty już doliczone — nie licz bilansu od zera wzorem
        _sync_planet_derived(planet, speed, keep_live_energy=energy_touched or (
            planet.get("energy_produced") is not None and planet.get("energy_used") is not None
        ))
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
    """Co obrót pętli: końce budów/satelit + orphan texts na wszystkich planetach."""
    data = load_empire_data()
    speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
    now = time.time()
    changed = False
    for planet in data.get("planets") or []:
        if not isinstance(planet, dict) or int(planet.get("type") or 1) != 1:
            continue
        prev_incoming = planet.get("incoming_energy")
        if apply_finished(planet, speed, now):
            changed = True
            continue
        refresh_incoming_energy(planet)
        if planet.get("incoming_energy") != prev_incoming:
            changed = True
        if _close_orphan_texts(planet):
            _sync_planet_derived(planet, speed, keep_live_energy=False)
            changed = True
        elif "potential" not in (planet.get("production") or {}):
            _sync_planet_derived(planet, speed, keep_live_energy=False)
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
        _sync_planet_derived(planet, speed, keep_live_energy=False)
        moved += 1
    if moved:
        save_empire_data(data)
    return moved
