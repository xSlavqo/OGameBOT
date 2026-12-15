"""Kiedy wejść na planetę: kolejka zejdzie do 2 i surowce już starczą na następną budowę."""

from __future__ import annotations

from typing import Any

from backend.bot.game.autobuild.planner import plan_fill, plan_report
from backend.bot.game.autobuild.queue import occupied_at, patch_planet, seed_steps, wake_at
from backend.bot.game.calc.production import energy_ratio, mine_hourly, planet_slot, planned_hourly, temperature_max

_HORIZON_S = 48 * 3600


def unlock_ready_at(record: dict | None, now: float) -> float | None:
    """Koniec pierwszego odblokowania stoczni (14/21 w kolejce przy stoczni 0). Potem ROI."""
    if not isinstance(record, dict):
        return None
    levels = record.get("levels") or {}
    fac = record.get("facilities") or {}
    if max(int(levels.get("21") or 0), int(fac.get("21") or 0)) >= 1:
        return None
    ends = [
        float(item.get("end") or 0)
        for item in record.get("queue") or []
        if int(item.get("id") or 0) in (14, 21) and float(item.get("end") or 0) > now
    ]
    return max(ends) if ends else None


def next_visit(raw: dict[str, Any], record, now: float, speed: float, cfg: dict[str, Any]) -> dict[str, Any]:
    """at = kiedy wejść. `raw` = planeta z Imperium (jedyne źródło). None = nic w 2 dni."""
    if not isinstance(record, dict) or _needs_read(record):
        return {"at": now, "slot_at": now, "label": "", "kind": "read", "why": ""}
    record = prepare_record(record, raw, speed)
    unlock_at = unlock_ready_at(record, now)
    if unlock_at is not None:
        return {"at": unlock_at, "slot_at": unlock_at, "label": "po stoczni", "kind": "ready", "why": ""}
    items = list(record.get("queue") or [])
    refill_at = int(cfg["refill_at"])
    slots = occupied_at(items, now)
    slot_at = now if slots <= refill_at else wake_at(items, now, refill_at)
    steps = _steps_at(raw, record, slot_at, speed, cfg)
    if steps:
        return {"at": slot_at, "slot_at": slot_at, "label": _label(steps[0]), "kind": "ready", "why": ""}
    horizon = slot_at + _HORIZON_S
    if not _steps_at(raw, record, horizon, speed, cfg):
        why = plan_report(
            patch_planet(raw, record, slot_at),
            speed,
            cfg,
            seed=seed_steps(_active(record, slot_at), slot_at),
            slot_limit=_free(record, slot_at, cfg),
            block_sats=_sats_blocked(record, slot_at),
            moment=slot_at,
        ).get("skipped") or ""
        return {"at": None, "slot_at": slot_at, "label": "", "kind": "none", "why": why}
    lo = slot_at
    hi = horizon
    for _ in range(16):
        mid = (lo + hi) / 2
        if _steps_at(raw, record, mid, speed, cfg):
            hi = mid
        else:
            lo = mid
    found = _steps_at(raw, record, hi, speed, cfg)
    return {
        "at": hi,
        "slot_at": slot_at,
        "label": _label(found[0]) if found else "",
        "step": found[0] if found else None,
        "kind": "resources",
        "why": "",
    }


def _steps_at(raw, record, moment, speed, cfg) -> list[dict[str, Any]]:
    free = _free(record, moment, cfg)
    if free <= 0:
        return []
    return plan_fill(
        patch_planet(raw, record, moment),
        speed,
        cfg,
        seed=seed_steps(_active(record, moment), moment),
        slot_limit=free,
        block_sats=_sats_blocked(record, moment),
        moment=moment,
    )


def _active(record, moment) -> list[dict[str, Any]]:
    return [item for item in (record.get("queue") or []) if float(item.get("end") or 0) > moment]


def _free(record, moment, cfg) -> int:
    return max(0, int(cfg["queue_slots"]) - occupied_at(record.get("queue") or [], moment))


def _sats_blocked(record, moment) -> bool:
    return any(
        int(item.get("id") or 0) == 21 and float(item.get("end") or 0) > moment
        for item in (record.get("queue") or [])
    )


def _needs_read(record: dict) -> bool:
    resources = record.get("resources") or {}
    total = int(resources.get("metal") or 0) + int(resources.get("crystal") or 0) + int(resources.get("deuterium") or 0)
    return total == 0 and not record.get("levels")


def prepare_record(record: dict, raw: dict, speed: float) -> dict:
    """Produkcja ze wzoru + meta. `raw` = planeta z Imperium (temperatura, coords, values)."""
    copy = dict(record)
    values = raw.get("values") or {}
    tmax = temperature_max(raw.get("temperature"))
    slot = planet_slot(raw.get("coordinates"))
    plasma = int(values.get("122") or 0)
    energy = energy_ratio(copy.get("energy_produced"), copy.get("energy_used"))
    levels = {str(key): int(level or 0) for key, level in (copy.get("levels") or {}).items()}
    copy["_calc"] = {"speed": speed, "tmax": tmax, "slot": slot, "plasma": plasma}
    copy["hourly"] = planned_hourly(levels, speed, tmax, slot, plasma, energy=energy)
    queue = []
    for item in copy.get("queue") or []:
        item = dict(item)
        mine = int(item.get("id") or 0)
        if mine in (1, 2, 3):
            to = int(item.get("to") or 0)
            delta = [0, 0, 0]
            delta[mine - 1] = (
                mine_hourly(mine, to, speed, tmax, slot, plasma, energy=energy)
                - mine_hourly(mine, to - 1, speed, tmax, slot, plasma, energy=energy)
            )
            item["hourly_delta"] = delta
        queue.append(item)
    copy["queue"] = queue
    keys = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
    storage = dict(copy.get("storage") or {})
    for name, key in keys.items():
        empire_cap = int(values.get(key) or 0)
        if empire_cap > int(storage.get(name) or 0):
            storage[name] = empire_cap
    copy["storage"] = storage
    copy["coords"] = str(raw.get("coordinates") or "")
    return copy


def _label(step: dict) -> str:
    if step.get("kind") == "satellites":
        return f"{step.get('count')}× {step.get('name')}"
    return f"{step.get('name')} {step.get('from')}→{step.get('to')}"
