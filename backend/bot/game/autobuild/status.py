"""Podgląd z ostatniego wejścia na planetę: co stoi w kolejce i co bot dołoży."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.autobuild.planner import autobuild_settings, plan_fill, plan_report, planet_on
from backend.bot.game.autobuild.queue import (
    apply_facility_times,
    hourly_paused,
    occupied_at,
    patch_planet,
    project_resources,
    project_state,
    seed_steps,
    sync_finished,
)
from backend.bot.game.autobuild.schedule import _label, _sats_blocked, next_visit, prepare_record
from backend.bot.game.autobuild.store import load_stan, save_stan
from backend.bot.game.empire.store import get_empire_snapshot, get_planet

_RES = ("metal", "crystal", "deuterium")
_STORAGE_KEYS = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
# Lista: 5 budów. Oś czasu: 10 budów do przodu.
_PLAN_AHEAD = 5
_TIMELINE_AHEAD = 10
_MAX_REFILL_MARKS = 24


def _record_from_empire(raw: dict, meta) -> dict | None:
    """Stan gry z Imperium + meta z stan.json (facilities / hourly_seen)."""
    if raw.get("queue_buildings") is None and not isinstance(meta, dict):
        return meta if isinstance(meta, dict) else None
    values = raw.get("values") or {}
    record = {
        "seen_at": raw.get("seen_at") or (meta or {}).get("seen_at"),
        "resources": {name: int(values.get(name) or 0) for name in _RES},
        "storage": {name: int(values.get(key) or 10_000) for name, key in _STORAGE_KEYS.items()},
        "hourly_seen": list((meta or {}).get("hourly_seen") or [0, 0, 0]),
        "hourly_paused": list((raw.get("production") or {}).get("paused") or (meta or {}).get("hourly_paused") or []),
        "energy_produced": raw.get("energy_produced"),
        "energy_used": raw.get("energy_used"),
        "levels": {str(k): int(values.get(str(k)) or 0) for k in ("1", "2", "3", "4", "12", "14", "15", "21", "22", "23", "24")},
        "sats": int(values.get("212") or 0),
        "queue": apply_facility_times(
            list(raw.get("queue_buildings") or (meta or {}).get("queue") or []),
            {"robotics": int(values.get("14") or 0), "nanite": int(values.get("15") or 0)},
        ),
        "facilities": dict((meta or {}).get("facilities") or {}),
    }
    if not record["seen_at"] and not record["queue"]:
        return meta if isinstance(meta, dict) else None
    return record


_migrated = False


def build_status() -> dict[str, Any]:
    global _migrated
    now = time.time()
    if not _migrated:
        try:
            from backend.bot.game.empire.live import migrate_stan_queues_into_empire

            migrate_stan_queues_into_empire()
        except Exception:
            pass
        _migrated = True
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
        pid = str(raw.get("id") or "")
        record = _record_from_empire(raw, records.get(pid))
        if isinstance(record, dict):
            record = prepare_record(record, raw, speed)
            if sync_finished(record, raw, speed, now):
                # meta w stan; kolejka już w Imperium przez mózg / upsert
                meta = {k: record.get(k) for k in ("facilities", "hourly_seen", "hourly_paused", "seen_at") if k in record}
                records[pid] = meta
                changed = True
            else:
                records[pid] = {k: record.get(k) for k in ("facilities", "hourly_seen", "hourly_paused", "seen_at") if k in record} or record
        planets.append(_planet(raw, record, now, speed, cfg, refill_at, slots_max))
    if changed:
        stan["planets"] = records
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


def _planet(raw, record, now, speed, cfg, refill_at, slots_max) -> dict[str, Any]:
    name = raw.get("name")
    coords = raw.get("coordinates")
    on = planet_on(cfg, raw.get("id"))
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
    if "_calc" not in record:
        record = prepare_record(record, raw, speed)
    items = [item for item in (record.get("queue") or []) if float(item.get("end") or 0) > now]
    slots = occupied_at(record.get("queue") or [], now)
    state = project_state(record, now)
    resources = state["resources"]
    levels = state["levels"]
    queue_rows = [_queue_row(item, now) for item in items]
    produced = state["energy_produced"]
    used = state["energy_used"]
    balance = int(produced) - int(used) if produced is not None and used is not None else None
    if not on:
        return _planet_view(
            raw, record, resources, levels, balance, produced, used, slots,
            queue_rows, [], None, "Wyłączona.", False, state["hourly"],
        )
    planet = get_planet(str(raw.get("id") or "")) or raw
    visit = next_visit(planet, record, now, speed, cfg)
    moment = float(visit["at"]) if visit["at"] else now
    active = [item for item in items if float(item.get("end") or 0) > moment]
    block = any(int(item.get("id") or 0) == 21 for item in active)
    report = plan_report(
        patch_planet(planet, record, moment),
        speed,
        cfg,
        seed=seed_steps(active, moment),
        slot_limit=_PLAN_AHEAD,
        block_sats=block,
        preview=True,
        moment=moment,
    )
    plan_rows = [_plan_row(step, moment, resources) for step in report["steps"]]
    timeline = plan_report(
        patch_planet(planet, record, moment),
        speed,
        cfg,
        seed=seed_steps(active, moment),
        slot_limit=_TIMELINE_AHEAD,
        block_sats=block,
        preview=True,
        moment=moment,
    )
    timeline_rows = [_plan_row(step, moment, resources) for step in timeline["steps"]]
    horizon = max((float(row.get("end") or now) for row in timeline_rows), default=now + 48 * 3600)
    refill_marks = build_refill_marks(raw, record, speed, cfg, now, horizon=horizon)
    return_at = visit["at"] if visit["at"] and float(visit["at"]) > now + 1 else None
    status = _status_line(visit, slots, refill_at, now)
    if visit["kind"] == "resources" and visit.get("step"):
        status = " ".join(part for part in (status, _shortage(record, visit)) if part)
    return _planet_view(
        raw, record, resources, levels, balance, produced, used, slots,
        queue_rows, plan_rows, return_at, status, True, state["hourly"], timeline_rows,
        refill_marks,
    )


def _planet_view(
    raw,
    record,
    resources,
    levels,
    balance,
    produced,
    used,
    slots,
    queue_rows,
    plan_rows,
    return_at,
    status,
    enabled,
    hourly,
    timeline_rows=None,
    refill_marks=None,
):
    paused = hourly_paused(record)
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
        "hourly": hourly,
        "hourly_potential": list((raw.get("production") or {}).get("potential") or hourly),
        "hourly_current": list((raw.get("production") or {}).get("current") or hourly),
        "hourly_seen": record.get("hourly_seen"),
        "hourly_paused": paused or list((raw.get("production") or {}).get("paused") or []),
        "hourly_from": "wzór",
        "energy_produced": None if produced is None else int(produced),
        "energy_used": None if used is None else int(used),
        "energy_balance": balance,
        "incoming_energy": int(raw.get("incoming_energy") or 0),
        "slots": slots,
        "queue": queue_rows,
        "shipyard": _shipyard_rows(raw),
        "plan": plan_rows,
        "timeline": list(timeline_rows or plan_rows),
        "refill_marks": list(refill_marks or []),
        "return_at": return_at,
        "status": status,
        "incoming": _incoming(raw),
    }


def build_refill_marks(
    raw: dict,
    record: dict,
    speed: float,
    cfg: dict,
    now: float,
    *,
    horizon: float,
) -> list[dict[str, Any]]:
    """
    Kiedy kolejka zejdzie do progu uzupełnienia — co bot realnie dołoży (preview=False).
    Kolejka gry w chwili wizyty jest w polu queue (najlepiej na hover w panelu).
    """
    refill_at = int(cfg["refill_at"])
    slots_max = int(cfg["queue_slots"])
    planet = get_planet(str(raw.get("id") or "")) or raw
    items = [dict(row) for row in (record.get("queue") or []) if float(row.get("end") or 0) > now]
    marks: list[dict[str, Any]] = []
    cursor = now
    armed = occupied_at(items, now) <= refill_at
    end = max(float(horizon), now + 3600)

    while len(marks) < _MAX_REFILL_MARKS and cursor < end:
        if not armed:
            jump = _first_moment(items, cursor, end, refill_at, above=True)
            if jump is None:
                break
            armed = True
            cursor = jump
        moment = _first_moment(items, cursor, end, refill_at, above=False)
        if moment is None:
            break
        active = [row for row in items if float(row.get("end") or 0) > moment]
        sim = prepare_record({**record, "queue": active}, raw, speed)
        block = _sats_blocked(sim, moment)
        free = max(0, slots_max - occupied_at(active, moment))
        patched = patch_planet(planet, sim, moment)
        steps = (
            plan_fill(
                patched,
                speed,
                cfg,
                seed=seed_steps(active, moment),
                slot_limit=free,
                block_sats=block,
                moment=moment,
            )
            if free > 0
            else []
        )
        why = ""
        if not steps and free > 0:
            why = (
                plan_report(
                    patched,
                    speed,
                    cfg,
                    seed=seed_steps(active, moment),
                    slot_limit=free,
                    block_sats=block,
                    preview=False,
                    moment=moment,
                ).get("skipped")
                or ""
            )
        span = _running_span(items, moment)
        same_build = bool(marks and span and span[0] <= float(marks[-1]["at"]) < span[1])
        if not same_build:
            marks.append(
                {
                    "at": moment,
                    "add": [_label(step) for step in steps],
                    "queue": [_queue_building_label(row) for row in active],
                    "why": why,
                }
            )
        if steps:
            items = _append_simulated_steps(items, steps, moment)
        # Następna pinezka dopiero, gdy kolejka znów urośnie powyżej progu i z niego spadnie.
        cursor = moment + 0.01
        if occupied_at(items, cursor) <= refill_at:
            break
        armed = False

    return marks


def _queue_building_label(item: dict[str, Any]) -> str:
    name = str(item.get("name") or "Budynek")
    to_level = item.get("to")
    if to_level:
        return f"{name} → {to_level}"
    return name


def _first_moment(
    items: list[dict[str, Any]],
    start: float,
    horizon: float,
    refill_at: int,
    *,
    above: bool,
) -> float | None:
    """Pierwszy moment >= start, gdy zajęte sloty są > refill_at (above) albo <= refill_at."""
    points = {float(start)}
    for row in items:
        end = float(row.get("end") or 0)
        if end > start:
            points.add(end + 0.01)
    for t in sorted(points):
        if t > horizon:
            return None
        busy = occupied_at(items, t)
        if above and busy > refill_at:
            return t
        if not above and busy <= refill_at:
            return t
    return None


def _running_span(items: list[dict[str, Any]], moment: float) -> tuple[float, float] | None:
    """Budynek, który w tej chwili faktycznie stoi (nie cała kolejka)."""
    for row in items:
        start = float(row.get("start") or 0)
        end = float(row.get("end") or 0)
        if start <= moment < end:
            return start, end
    return None


def _append_simulated_steps(
    items: list[dict[str, Any]],
    steps: list[dict[str, Any]],
    moment: float,
) -> list[dict[str, Any]]:
    """Dokleja nowe budynki za ostatnim końcem. Nie przelicza czasów, które już stoją w kolejce."""
    alive = [dict(row) for row in items if float(row.get("end") or 0) > moment]
    cursor = max([moment] + [float(row.get("end") or moment) for row in alive])
    for step in steps:
        if step.get("kind") != "building" or not step.get("slot"):
            continue
        seconds = max(1, float(step.get("seconds") or 60))
        alive.append(
            {
                "id": int(step.get("id") or 0),
                "to": int(step.get("to") or 0),
                "name": step.get("name") or "Budynek",
                "start": cursor,
                "end": cursor + seconds,
                "paid": False,
                "cost": {
                    name: int((step.get("cost") or {}).get(name) or 0)
                    for name in ("metal", "crystal", "deuterium")
                },
            }
        )
        cursor += seconds
    return alive


def _incoming(raw) -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import incoming_transports
    except Exception:
        return []
    rows = []
    for row in incoming_transports(raw.get("coordinates") or "", after=time.time()):
        rows.append(
            {
                "at": row["at"],
                "metal": int(row.get("metal") or 0),
                "crystal": int(row.get("crystal") or 0),
                "deuterium": int(row.get("deuterium") or 0),
                "label": row.get("label") or "Dolot",
            }
        )
    return rows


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


def _shortage(record: dict, visit: dict) -> str:
    """Czemu czeka: ile surowców będzie w chwili startu pozycji (gra pobiera dopiero wtedy) i ile brakuje."""
    step = visit["step"]
    slot_at = float(visit["slot_at"])
    start = slot_at
    if step.get("kind") != "satellites":
        ends = [
            float(item.get("end") or 0)
            for item in record.get("queue") or []
            if float(item.get("end") or 0) > slot_at
        ]
        start = max([slot_at, *ends])
    stock = project_resources(record, start)
    cost = step.get("cost") or {}
    names = {"metal": "metalu", "crystal": "kryształu", "deuterium": "deuteru"}
    missing = []
    for res in _RES:
        need = int(cost.get(res) or 0)
        have = int(stock.get(res) or 0)
        if need > have:
            missing.append(f"{names[res]}: koszt {_num(need)}, będzie {_num(have)}, brakuje {_num(need - have)}")
    if not missing:
        return ""
    text = f"Ruszyłaby o {_clock(start)} (wtedy gra pobiera koszt) — " + "; ".join(missing) + "."
    at = float(visit["at"])
    if step.get("kind") != "satellites" and at > start + 60:
        text += f" Kolejka budynków pusta od {_clock(start)} do {_clock(at)}."
    return text


def _num(value: int) -> str:
    return f"{int(value):,}".replace(",", " ")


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


def _shipyard_rows(raw: dict[str, Any]) -> list[dict[str, Any]]:
    """Paczka satelit już w stoczni: od startu do końca ostatniej sztuki."""
    now = time.time()
    rows = []
    for item in raw.get("queue_shipyard") or []:
        remaining = int(item.get("remaining") or 0)
        if remaining <= 0:
            continue
        unit = max(1, int(item.get("unit_s") or 1))
        start = float(item.get("start") or now)
        end = float(item.get("next_end") or (now + unit)) + max(0, remaining - 1) * unit
        if end <= now and start <= now:
            continue
        rows.append(
            {
                "name": f"{remaining}× {item.get('name') or 'Satelita słoneczny'}",
                "start": start,
                "end": max(end, start + 1),
                "lane": "shipyard",
            }
        )
    return rows


def _funds(cost: dict[str, Any], resources: dict[str, Any]) -> str:
    for name in _RES:
        if int((cost or {}).get(name) or 0) > int((resources or {}).get(name) or 0):
            return "short"
    return "ready"


def _plan_row(step: dict[str, Any], now: float, resources: dict[str, Any] | None = None) -> dict[str, Any]:
    start = now + float(step.get("start_s") or 0)
    seconds = float(step.get("seconds") or 0)
    shipyard = step.get("kind") == "satellites"
    if shipyard:
        label = f"{step.get('count')}× {step.get('name')}"
    else:
        label = f"{step.get('name')} {step.get('from')}→{step.get('to')}"
    cost = step.get("cost") or {}
    return {
        "label": label,
        "start": start,
        "end": start + seconds,
        "reason": step.get("reason") or "",
        "cost": cost,
        "lane": "shipyard" if shipyard else "building",
        "funds": _funds(cost, resources or {}),
    }
