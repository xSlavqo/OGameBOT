"""Podgląd z ostatniego wejścia na planetę: co stoi w kolejce i co bot dołoży."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.calc.production import planned_hourly, planet_slot, temperature_max
from backend.bot.game.autobuild.planner import autobuild_settings, plan_report, planet_on
from backend.bot.game.autobuild.queue import (
    finished_levels,
    occupied_at,
    patch_planet,
    project_resources,
    seed_steps,
)
from backend.bot.game.autobuild.schedule import next_visit, prepare_record
from backend.bot.game.autobuild.store import load_stan, save_stan
from backend.bot.game.empire.store import get_empire_snapshot

_RES = ("metal", "crystal", "deuterium")


def build_status() -> dict[str, Any]:
    now = time.time()
    cfg = autobuild_settings()
    empire = get_empire_snapshot()
    speed = float((empire.get("universe") or {}).get("speed_economy") or 1) or 1
    stan = load_stan()
    records = stan.get("planets") if isinstance(stan.get("planets"), dict) else {}
    refill_at = int(cfg["refill_at"])
    slots_max = int(cfg["queue_slots"])
    planets = []
    changed = False
    for raw in empire.get("planets") or []:
        if not isinstance(raw, dict) or int(raw.get("type") or 1) != 1:
            continue
        record = records.get(str(raw.get("id") or ""))
        if isinstance(record, dict) and _remember_hourly(record, raw, speed, now):
            changed = True
        planets.append(_planet(raw, record, now, speed, cfg, refill_at, slots_max))
    if changed:
        save_stan(stan)
    return {
        "ok": True,
        "live": bool(cfg.get("enabled")),
        "now": now,
        "computed_at": now,
        "speed_economy": speed,
        "refill_at": refill_at,
        "queue_slots": slots_max,
        "note": (
            "Odczyt z ostatniego wejścia bota. "
            "Czas pozycji, która jeszcze nie ruszyła, jest policzony — gra pokaże licznik dopiero w chwili startu."
        ),
        "planets": planets,
    }


def _remember_hourly(record: dict, raw: dict, speed: float, now: float) -> bool:
    """Zapisuje policzoną produkcję. Odczyt z gry zostaje w polu hourly."""
    levels = finished_levels(record, now)
    values = raw.get("values") or {}
    try:
        plasma = int(values.get("122") or 0)
    except (TypeError, ValueError):
        plasma = 0
    calc = planned_hourly(
        record.get("hourly") or [0, 0, 0],
        levels,
        speed,
        temperature_max(raw.get("temperature")),
        planet_slot(raw.get("coordinates")),
        plasma,
    )
    if list(record.get("hourly_calc") or []) == calc:
        return False
    record["hourly_calc"] = calc
    return True


def _planet(raw, record, now, speed, cfg, refill_at, slots_max) -> dict[str, Any]:
    name = raw.get("name")
    coords = raw.get("coordinates")
    on = planet_on(cfg, raw.get("id"))
    record = prepare_record(record, raw) if isinstance(record, dict) else record
    if not isinstance(record, dict):
        return {
            "id": raw.get("id"),
            "name": name,
            "coords": coords,
            "enabled": on,
            "seen_at": None,
            "queue": [],
            "plan": [],
            "slots": None,
            "return_at": None,
            "status": "Wyłączona." if not on else "Jeszcze nieodczytane.",
        }
    items = [item for item in (record.get("queue") or []) if float(item.get("end") or 0) > now]
    slots = occupied_at(record.get("queue") or [], now)
    resources = project_resources(record, now)
    levels = finished_levels(record, now)
    queue_rows = [_queue_row(item, now) for item in items]
    produced = record.get("energy_produced")
    used = record.get("energy_used")
    balance = int(produced) - int(used) if produced is not None and used is not None else None
    if not on:
        return _planet_view(
            raw, record, resources, levels, balance, produced, used, slots,
            queue_rows, [], None, "Wyłączona.", False,
        )
    visit = next_visit(raw, record, now, speed, cfg)
    moment = float(visit["at"]) if visit["at"] else now
    active = [item for item in items if float(item.get("end") or 0) > moment]
    free = max(0, slots_max - occupied_at(record.get("queue") or [], moment))
    block = any(int(item.get("id") or 0) == 21 for item in active)
    report = plan_report(
        patch_planet(raw, record, moment),
        speed,
        cfg,
        seed=seed_steps(active, moment),
        slot_limit=free,
        block_sats=block,
    ) if free else {"steps": [], "skipped": ""}
    plan_rows = [_plan_row(step, moment) for step in report["steps"]]
    return_at = visit["at"] if visit["at"] and float(visit["at"]) > now + 1 else None
    status = _status_line(visit, slots, refill_at, now)
    return _planet_view(
        raw, record, resources, levels, balance, produced, used, slots,
        queue_rows, plan_rows, return_at, status, True,
    )


def _planet_view(raw, record, resources, levels, balance, produced, used, slots, queue_rows, plan_rows, return_at, status, enabled):
    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "coords": raw.get("coordinates"),
        "enabled": enabled,
        "seen_at": record.get("seen_at"),
        "resources": {key: int(resources.get(key) or 0) for key in _RES},
        "levels": {
            "1": int(levels.get("1") or 0),
            "2": int(levels.get("2") or 0),
            "3": int(levels.get("3") or 0),
            "4": int(levels.get("4") or 0),
        },
        "satellites": record.get("sats"),
        "hourly": [int(x or 0) for x in (record.get("hourly_calc") or record.get("hourly") or [0, 0, 0])],
        "hourly_from": _hourly_source(record),
        "energy_produced": None if produced is None else int(produced),
        "energy_used": None if used is None else int(used),
        "energy_balance": balance,
        "slots": slots,
        "queue": queue_rows,
        "plan": plan_rows,
        "return_at": return_at,
        "status": status,
    }


def _hourly_source(record: dict) -> str:
    calc = record.get("hourly_calc")
    seen = [int(x or 0) for x in (record.get("hourly") or [0, 0, 0])]
    if calc and [int(x or 0) for x in calc] != seen:
        return "wzór"
    return record.get("hourly_from") or "pasek"


def _status_line(visit: dict, slots: int, refill_at: int, now: float) -> str:
    kind = visit["kind"]
    label = visit.get("label") or "następną budowę"
    if kind == "read":
        return "Trzeba odczytać planetę."
    if kind == "none":
        return visit.get("why") or "Nic nie wchodzi w ciągu 2 dni."
    if kind == "resources":
        return (
            f"Kolejka spadnie do {refill_at} o {_clock(visit['slot_at'])}. "
            f"Surowce na {label} starczą o {_clock(visit['at'])}."
        )
    if float(visit["at"]) <= now + 1:
        return f"W kolejce {slots}. Surowce starczą — wejdzie od razu: {label}."
    return f"W kolejce {slots}. Zejdzie do {refill_at} o {_clock(visit['at'])} i wejdzie: {label}."


def _clock(ts: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(float(ts)))


def _queue_row(item: dict[str, Any], now: float) -> dict[str, Any]:
    start = float(item.get("start") or now)
    end = float(item.get("end") or now)
    running = start <= now < end
    return {
        "name": item.get("name") or "Budynek",
        "to": item.get("to"),
        "state": "buduje się" if running else "czeka",
        "start": start,
        "end": end,
        "paid": bool(item.get("paid")),
        "cost": item.get("cost") or {},
    }


def _plan_row(step: dict[str, Any], now: float) -> dict[str, Any]:
    start = now + float(step.get("start_s") or 0)
    seconds = float(step.get("seconds") or 0)
    if step.get("kind") == "satellites":
        label = f"{step.get('count')}× {step.get('name')}"
    else:
        label = f"{step.get('name')} {step.get('from')}→{step.get('to')}"
    return {
        "label": label,
        "start": start,
        "end": start + seconds,
        "reason": step.get("reason") or "",
        "cost": step.get("cost") or {},
    }
