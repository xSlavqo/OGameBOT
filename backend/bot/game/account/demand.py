"""
Linia zapotrzebowania planety dla dosyłu.

Każda kolejka wystawia kroki na co najmniej 120 minut, jeden za drugim.
Suma kosztów minus zapas (raz) minus produkcja do startu kroków.
"""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.account.model import Planet
from backend.bot.game.account.timeline import _RES, _planet_drops, _potential
from backend.bot.game.calc.sim import Clock
from backend.bot.log import logger

_WINDOW_S = 120 * 60
_FILL_GUARD = 24
_REFRESH_S = 60.0
_READER_STALE_S = 90.0
_fallback_logged = ""


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _cost_of(row: dict[str, Any] | None) -> dict[str, int]:
    src = row or {}
    return {key: max(0, _int(src.get(key))) for key in _RES}


def _add(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {key: int(a.get(key) or 0) + int(b.get(key) or 0) for key in _RES}


_MINE_IDS = {1, 2, 3}
_SAT_ID = 212


def _is_sat_step(row: dict[str, Any] | None) -> bool:
    if not isinstance(row, dict):
        return False
    return str(row.get("kind") or "") == "ship" or _int(row.get("item_id")) == _SAT_ID


def _work_s(steps: list[dict[str, Any]]) -> int:
    """Okno 120 min liczy tylko czas budynku. Satelity nie zamykają okna."""
    total = 0
    for row in steps or []:
        if _is_sat_step(row):
            continue
        total += max(1, _int(row.get("seconds"), 1))
    return total


def _sat_belongs(building: dict[str, Any], sat: dict[str, Any]) -> bool:
    from backend.bot.game.account.eco_energy import sat_belongs_to_step

    return sat_belongs_to_step(building, sat)


def _building_label(row: dict[str, Any]) -> str:
    label = str(row.get("label") or row.get("name") or "").strip()
    level = _int(row.get("to_level") or row.get("to"))
    if label and "Satelita" in label:
        return label
    if label and level and not label.endswith(str(level)):
        return f"{label} {level}"
    if label:
        return label
    from backend.bot.game.calc.data import BUILDINGS

    item_id = _int(row.get("item_id"))
    name = str((BUILDINGS.get(item_id) or ("", ""))[1] or f"Budynek {item_id}")
    return f"{name} {level}".strip()


def _merge_sat_into(building: dict[str, Any], sats: list[dict[str, Any]]) -> dict[str, Any]:
    row = dict(building)
    qty = 0
    for sat in sats:
        qty += max(1, _int(sat.get("quantity"), 1))
        cost = _cost_of(sat)
        row["metal"] = _int(row.get("metal")) + cost["metal"]
        row["crystal"] = _int(row.get("crystal")) + cost["crystal"]
        row["deuterium"] = _int(row.get("deuterium")) + cost["deuterium"]
    if qty < 1:
        return row
    row["sat_qty"] = qty
    label = _building_label(building)
    row["label"] = f"{label} + Satelita słoneczny ×{qty}"
    row["name"] = row["label"]
    return row


def _merge_eco_sats(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Satelity z osi doklejone do kopalni po ID kroku — jeden krok w linii dosyłu."""
    from backend.bot.game.account.eco_energy import eco_step_id, stamp_eco_step

    buildings = [stamp_eco_step(dict(row)) for row in rows if not _is_sat_step(row)]
    ships = [stamp_eco_step(dict(row)) for row in rows if _is_sat_step(row)]
    unused = list(ships)
    leftover_plain = [sat for sat in unused if not eco_step_id(sat)]
    unused = [sat for sat in unused if eco_step_id(sat)]
    out: list[dict[str, Any]] = []
    for building in buildings:
        group: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for sat in unused:
            if _sat_belongs(building, sat):
                group.append(sat)
            else:
                keep.append(sat)
        unused = keep
        if not group and leftover_plain and _int(building.get("item_id")) in _MINE_IDS:
            group.append(leftover_plain.pop(0))
        out.append(_merge_sat_into(building, group) if group else building)
    out.extend(unused)
    out.extend(leftover_plain)
    return out


def window_steps(steps: list[dict[str, Any]], window_s: int = _WINDOW_S) -> list[dict[str, Any]]:
    """Kolejne kroki kolejki, aż suma czasów budynków ≥ okno. Satelity idą z budynkiem."""
    out: list[dict[str, Any]] = []
    total = 0
    need = max(1, int(window_s))
    rows = [row for row in (steps or []) if isinstance(row, dict) and not row.get("paid")]
    i = 0
    while i < len(rows):
        raw = rows[i]
        row = dict(raw)
        if _is_sat_step(row):
            out.append(row)
            i += 1
            continue
        out.append(row)
        total += max(1, _int(row.get("seconds"), 1))
        i += 1
        while i < len(rows) and _is_sat_step(rows[i]) and (
            _sat_belongs(row, rows[i])
            or (
                not str(rows[i].get("step_id") or rows[i].get("for_step") or "").strip()
                and _int(row.get("item_id")) in _MINE_IDS
            )
        ):
            out.append(dict(rows[i]))
            i += 1
        if total >= need:
            break
    return out


def _paid_eco_keys(planet: Planet) -> set[tuple[int, int]]:
    keys: set[tuple[int, int]] = set()
    now = time.time()
    for i, row in enumerate(planet.build_queue or []):
        if hasattr(planet, "row_is_paid") and not planet.row_is_paid(row, i, now):
            continue
        item_id = _int(row.get("id") or row.get("item_id"))
        to_level = _int(row.get("to") or row.get("to_level"))
        if item_id and to_level:
            keys.add((item_id, to_level))
    return keys


def _drop_started_eco(planet: Planet, steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Krok znika z zapotrzebowania po starcie w grze. Satelity kroku zostają."""
    paid = _paid_eco_keys(planet)
    if not paid:
        return steps
    started_ids = {f"eco:{item_id}:{to_level}" for item_id, to_level in paid}
    out: list[dict[str, Any]] = []
    for row in steps:
        if _is_sat_step(row):
            out.append(row)
            continue
        key = (_int(row.get("item_id")), _int(row.get("to_level")))
        if key in paid:
            continue
        out.append(row)
    return out


def _keep_unpaid_running_sats(planet: Planet, picked: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Po starcie kopalni w zapotrzebowaniu zostają tylko niedokupione satelity."""
    from backend.bot.game.account.eco_energy import eco_sats_needed, sat_cost_rows
    paid = _paid_eco_keys(planet)
    running_mine = any(item_id in _MINE_IDS for item_id, _to in paid)
    if not running_mine:
        return picked
    already = 0
    for row in picked:
        already += _int(row.get("sat_qty"))
        if _is_sat_step(row):
            already += max(1, _int(row.get("quantity"), 1))
    need = eco_sats_needed(planet, None)
    missing = max(0, need - already)
    if missing < 1:
        return picked
    sid = ""
    for item_id, to_level in paid:
        if item_id in _MINE_IDS:
            sid = f"eco:{item_id}:{to_level}"
            break
    extra = sat_cost_rows(missing, step_id=sid, why="satelity do trwającej budowy")
    if extra:
        extra[0]["label"] = f"Satelita słoneczny ×{missing}"
        extra[0]["name"] = extra[0]["label"]
        extra[0]["start_at"] = None
        extra[0]["queue"] = "shipyard"
    return list(picked) + extra


def _queue_lists(axis: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    buildings = [
        row
        for row in (axis.get("buildings") or [])
        if isinstance(row, dict) and str(row.get("kind") or "building") != "ship"
    ]
    ships = [row for row in (axis.get("shipyard") or []) if isinstance(row, dict)]
    eco = buildings + ships
    eco.sort(
        key=lambda row: (
            float(row["start_at"]) if row.get("start_at") is not None else 1e18,
            0 if str(row.get("kind") or "") != "ship" else 1,
        )
    )
    eco = _merge_eco_sats(eco)
    return {
        "eco": eco,
        "lf_buildings": [row for row in (axis.get("lf_buildings") or []) if isinstance(row, dict)],
        "lf_research": [row for row in (axis.get("lf_research") or []) if isinstance(row, dict)],
        "research": [row for row in (axis.get("research") or []) if isinstance(row, dict)],
    }


def _needs_fill(steps: list[dict[str, Any]], window_s: int) -> bool:
    """Dokładamy kolejne poziomy, gdy okno jeszcze nie jest pełne."""
    if _work_s(steps) >= max(1, int(window_s)):
        return False
    if not steps:
        return True
    first = steps[0]
    waiting = first.get("start_at") is None or str(first.get("wait_for") or "") == "czeka na dosył"
    # Pierwszy czeka i trwa < 120 min → dobierz następne z tej samej kolejki.
    if waiting and max(1, _int(first.get("seconds"), 1)) < int(window_s):
        return True
    return _work_s(steps) < int(window_s)


def _fill_eco(planet: Planet, picked: list[dict[str, Any]], window_s: int, moment: float) -> list[dict[str, Any]]:
    from backend.bot.game.account.axis import _levels_of, _live_eco_candidate

    out = [dict(row) for row in picked]
    if not _needs_fill(out, window_s):
        return out
    if hasattr(planet, "levels_after_paid_queue"):
        levels = dict(planet.levels_after_paid_queue())
    else:
        levels = _levels_of(planet)
    for row in out:
        item_id = _int(row.get("item_id"))
        to_level = _int(row.get("to_level"))
        if item_id and to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
    sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)
    pending_sats = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    caps = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    rates = _potential(planet)
    speed = float(planet.account.economy_speed) if planet.account else 1.0
    seen = {
        (_int(row.get("item_id")), _int(row.get("to_level")), str(row.get("kind") or "building"))
        for row in out
    }
    for _ in range(_FILL_GUARD):
        if _work_s(out) >= window_s:
            break
        cand, sats_rows = _live_eco_candidate(
            planet,
            levels,
            sats,
            pending_sats,
            caps,
            rates,
            [],
            0,
            speed,
            moment,
        )
        if cand is None:
            break
        key = (_int(cand.get("item_id")), _int(cand.get("to_level")), str(cand.get("kind") or "building"))
        if key in seen:
            break
        seen.add(key)
        row = dict(cand)
        row["start_at"] = None
        row["queue"] = "buildings" if str(row.get("kind") or "") != "ship" else "shipyard"
        if sats_rows:
            row = _merge_sat_into(row, [dict(sat) for sat in sats_rows])
        out.append(row)
        item_id = _int(row.get("item_id"))
        to_level = _int(row.get("to_level"))
        if item_id and to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
        sats += sum(max(1, _int(sat.get("quantity"), 1)) for sat in sats_rows)
    return out


def _sats_from_roi(planet: Planet, building: dict[str, Any], levels: dict[int, int]) -> list[dict[str, Any]]:
    """Gdy oś zaparkowała kopalnię, dolicz satelity pod energię tej kopalni."""
    item_id = _int(building.get("item_id"))
    to_level = _int(building.get("to_level"))
    if item_id not in _MINE_IDS or to_level < 1:
        return []
    from backend.bot.game.account.axis import _sat_energy_each
    from backend.bot.game.calc.costs import unit_cost
    from backend.bot.game.calc.production import (
        crawler_energy_used,
        energy_production_factor,
        mine_energy,
        total_energy_produced,
    )

    future = dict(levels)
    future[item_id] = max(int(future.get(item_id) or 0), to_level)
    sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)
    pending = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    account = planet.account
    factor = energy_production_factor(
        collector=bool(account and account.player_class == "collector"),
        engineer=bool(account and account.officer("engineer")),
        commanding_staff=bool(account and account.commanding_staff),
        alliance_merchant=bool(account and account.alliance_trader),
    )
    tmax = int(planet.temperature_max or 0)
    energy_tech = int(account.research(113) or 0) if account is not None else 0
    produced = total_energy_produced(
        solar=int(future.get(4) or 0),
        sats=sats + pending,
        tmax=tmax,
        fusion=int(future.get(12) or 0),
        energy_tech=energy_tech,
        factor=factor,
    )
    used = sum(mine_energy(mine, int(future.get(mine) or 0)) for mine in (1, 2, 3))
    used += crawler_energy_used(
        int(future.get(217) or 0),
        int(future.get(1) or 0),
        int(future.get(2) or 0),
        int(future.get(3) or 0),
    )
    hole = max(0, int(used) - int(produced))
    if hole < 1:
        return []
    per = _sat_energy_each(planet)
    qty = max(1, int((hole + per - 1) // per))
    cost = unit_cost(_SAT_ID, qty)
    return [
        {
            "item_id": _SAT_ID,
            "kind": "ship",
            "quantity": qty,
            "metal": int(cost["metal"]),
            "crystal": int(cost["crystal"]),
            "deuterium": int(cost["deuterium"]),
            "seconds": 1,
            "why": "energia pod kopalnię — satelity tańsze od słońca",
        }
    ]


def _attach_axis_sats(
    planet: Planet,
    picked: list[dict[str, Any]],
    axis: dict[str, Any],
    moment: float,
) -> list[dict[str, Any]]:
    """Nawet po pełnym oknie 120 min kopalnia zabiera swoje satelity."""
    ships = [dict(row) for row in (axis.get("shipyard") or []) if isinstance(row, dict)]
    if hasattr(planet, "levels_after_paid_queue"):
        levels = dict(planet.levels_after_paid_queue())
    else:
        from backend.bot.game.account.axis import _levels_of

        levels = _levels_of(planet)
    out: list[dict[str, Any]] = []
    for raw in picked:
        row = dict(raw)
        if _is_sat_step(row) or _int(row.get("sat_qty")) > 0:
            if not _is_sat_step(row):
                item_id = _int(row.get("item_id"))
                to_level = _int(row.get("to_level"))
                if item_id and to_level:
                    levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
            out.append(row)
            continue
        group = [sat for sat in ships if _sat_belongs(row, sat)]
        if group:
            used = {id(sat) for sat in group}
            ships = [sat for sat in ships if id(sat) not in used]
        else:
            group = _sats_from_roi(planet, row, levels)
            from backend.bot.game.account.eco_energy import eco_step_id, stamp_eco_step

            sid = eco_step_id(row)
            group = [stamp_eco_step(dict(sat), for_step=sid) for sat in group]
        if group:
            row = _merge_sat_into(row, group)
        elif not str(row.get("label") or "").strip():
            row["label"] = _building_label(row)
            row["name"] = row["label"]
        item_id = _int(row.get("item_id"))
        to_level = _int(row.get("to_level"))
        if item_id and to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
        out.append(row)
    return out


def _fill_lf(
    planet: Planet,
    picked: list[dict[str, Any]],
    window_s: int,
    *,
    research: bool,
) -> list[dict[str, Any]]:
    from backend.bot.game.account.axis import _LfView
    from backend.bot.game.lifeforms.planner import next_lf_build, next_lf_research, pick_lf_batch

    out = [dict(row) for row in picked]
    if not _needs_fill(out, window_s):
        return out
    view = _LfView(planet)
    for row in out:
        tech_id = _int(row.get("tech_id") or row.get("item_id"))
        to_level = _int(row.get("to_level"))
        if research:
            for slot in view.lf_technologies.values():
                if isinstance(slot, dict) and _int(slot.get("tech_id")) == tech_id:
                    slot["level"] = to_level
        elif tech_id and to_level:
            view.lf_buildings[str(tech_id)] = to_level
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    seen = {(_int(row.get("tech_id") or row.get("item_id")), _int(row.get("to_level"))) for row in out}
    for _ in range(_FILL_GUARD):
        if _work_s(out) >= window_s:
            break
        step = next_lf_research(view) if research else next_lf_build(view, check_energy=False)
        if step is None:
            break
        batch = pick_lf_batch(step, view, stock=stock, has_multi=True)
        if not batch:
            break
        tech_id = _int(batch.get("tech_id"))
        to_level = _int(batch.get("to_level"))
        if (tech_id, to_level) in seen:
            break
        seen.add((tech_id, to_level))
        row = dict(batch)
        row["item_id"] = tech_id
        row["kind"] = "lf_research" if research else "lf_building"
        row["queue"] = "lf_research" if research else "lf_buildings"
        row["start_at"] = None
        out.append(row)
        if research:
            for slot in view.lf_technologies.values():
                if isinstance(slot, dict) and _int(slot.get("tech_id")) == tech_id:
                    slot["level"] = to_level
        elif tech_id and to_level:
            view.lf_buildings[str(tech_id)] = to_level
    return out


def _fill_research(
    planet: Planet,
    picked: list[dict[str, Any]],
    window_s: int,
) -> list[dict[str, Any]]:
    from backend.bot.game.account.axis import _is_research_planet, _next_research_job

    out = [dict(row) for row in picked]
    if not _needs_fill(out, window_s):
        return out
    account = planet.account
    if account is None or not _is_research_planet(planet):
        return out
    levels: dict[int, int] = {}
    for key, value in (account.researches or {}).items():
        try:
            levels[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    for row in out:
        item_id = _int(row.get("item_id"))
        to_level = _int(row.get("to_level"))
        if item_id and to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
    seen = {(_int(row.get("item_id")), _int(row.get("to_level"))) for row in out}
    for _ in range(_FILL_GUARD):
        if _work_s(out) >= window_s:
            break
        job = _next_research_job(account, levels)
        if job is None:
            break
        key = (_int(job.get("item_id")), _int(job.get("to_level")))
        if key in seen:
            break
        seen.add(key)
        row = dict(job)
        row["start_at"] = None
        row["queue"] = "research"
        out.append(row)
        if key[0] and key[1]:
            levels[key[0]] = key[1]
    return out


def planet_demand_line(
    planet: Planet,
    axis: dict[str, Any],
    moment: float,
    *,
    include_build: bool = True,
    include_lf: bool = True,
    include_research: bool = False,
    window_s: int = _WINDOW_S,
) -> dict[str, Any]:
    """Jedna linia planety: koszty okna 120 min ze wszystkich włączonych kolejek."""
    queues = _queue_lists(axis)
    picked: list[dict[str, Any]] = []
    if include_build:
        eco = window_steps(queues["eco"], window_s)
        eco = _drop_started_eco(planet, eco)
        picked.extend(_fill_eco(planet, eco, window_s, moment))
        picked = _attach_axis_sats(planet, picked, axis, moment)
        picked = _keep_unpaid_running_sats(planet, picked)
    if include_lf:
        lf_b = window_steps(queues["lf_buildings"], window_s)
        picked.extend(_fill_lf(planet, lf_b, window_s, research=False))
        lf_r = window_steps(queues["lf_research"], window_s)
        picked.extend(_fill_lf(planet, lf_r, window_s, research=True))
    if include_research:
        res = window_steps(queues["research"], window_s)
        picked.extend(_fill_research(planet, res, window_s))

    cost = {key: 0 for key in _RES}
    for row in picked:
        cost = _add(cost, _cost_of(row))

    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    caps = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    if not any(caps.values()) and hasattr(planet, "storage_caps"):
        caps = planet.storage_caps()
        if not any(int(caps.get(key) or 0) for key in _RES):
            from backend.bot.game.account.planner import _levels, _rates

            _, caps = _rates(
                planet,
                _levels(planet),
                int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0),
            )
    clock = Clock(stock, _potential(planet), caps, _planet_drops(planet, moment), t=moment)

    # Zapas liczony raz: idziemy zegarem, płacimy kroki w kolejności startu.
    ordered = sorted(
        picked,
        key=lambda row: float(row["start_at"]) if row.get("start_at") is not None else moment,
    )
    send = {key: 0 for key in _RES}
    for row in ordered:
        start = row.get("start_at")
        target = float(start) if start is not None else clock.t
        if target > clock.t + 1e-9:
            clock.advance_to(target)
        need = _cost_of(row)
        lack = {key: max(0, int(need[key]) - int(clock.stock[key])) for key in _RES}
        send = _add(send, lack)
        # Dosył pokrywa brak; reszta schodzi z kupki. Nad capem wolno na ten krok.
        for key in _RES:
            have = int(clock.stock[key]) + int(lack[key])
            clock.stock[key] = max(0, have - int(need[key]))

    labels = []
    for row in picked:
        label = str(row.get("label") or row.get("name") or "").strip()
        if label:
            labels.append(label)
    work = _work_s(picked)
    return {
        "steps": picked,
        "cost": cost,
        "send": send,
        "stock": stock,
        "seconds": work,
        "n": len(picked),
        "label": " + ".join(labels[:6]),
        "window_s": int(window_s),
    }


def demand_path() -> Path:
    """runtime/planet_demand.json — obok account.json (testy mają własny katalog)."""
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "planet_demand.json"


def _json_safe(value: Any) -> Any:
    return json.loads(json.dumps(value, ensure_ascii=False, default=str))


def _queue_sig(rows: list | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        out.append(
            {
                "id": row.get("id") or row.get("item_id") or row.get("tech_id"),
                "to": row.get("to") or row.get("to_level"),
                "end": row.get("end") or row.get("complete_at") or row.get("end_at"),
            }
        )
    return out


def demand_inputs(account: Any) -> dict[str, Any]:
    """Godziny i stan wejścia, z którego liczono plan."""
    planets: dict[str, Any] = {}
    for pid, planet in (getattr(account, "planets", None) or {}).items():
        goals = []
        for goal in getattr(planet, "build_goals", None) or []:
            if isinstance(goal, dict):
                goals.append({"id": goal.get("id"), "to": goal.get("to")})
        planets[str(pid)] = {
            "supplies_at": float(getattr(planet, "supplies_at", 0) or 0),
            "lf_scanned_at": float(getattr(planet, "lf_scanned_at", 0) or 0),
            "buildings": {
                str(key): int(value or 0)
                for key, value in (getattr(planet, "buildings", None) or {}).items()
            },
            "build_goals": goals,
            "build_queue": _queue_sig(getattr(planet, "build_queue", None)),
            "ship_queue": _queue_sig(getattr(planet, "ship_queue", None)),
            "lf_building_queue": _queue_sig(getattr(planet, "lf_building_queue", None)),
            "lf_research_queue": _queue_sig(getattr(planet, "lf_research_queue", None)),
            "landed_keys": [str(key) for key in (getattr(planet, "landed_keys", None) or [])],
        }
    pending = getattr(account, "pending_transports", None) or {}
    transports = pending.get("transports") if isinstance(pending, dict) else {}
    if not isinstance(transports, dict):
        transports = {}
    research_queue = []
    for row in getattr(account, "research_queue", None) or []:
        if isinstance(row, dict):
            research_queue.append(
                {
                    "id": row.get("id") or row.get("item_id"),
                    "to": row.get("to") or row.get("to_level"),
                    "end": row.get("end") or row.get("complete_at"),
                }
            )
    return {
        "research_scanned_at": float(getattr(account, "research_scanned_at", 0) or 0),
        "researches": {
            str(key): int(value or 0)
            for key, value in (getattr(account, "researches", None) or {}).items()
        },
        "research_queue": research_queue,
        "planets": planets,
        "pending_keys": sorted(str(key) for key in transports),
        "needs_sync": [str(pid) for pid in (pending.get("needs_sync") or [])]
        if isinstance(pending, dict)
        else [],
        "fs_hub": _fs_hub_inputs(account),
    }


def hub_snapshot(account: Any) -> dict[str, Any]:
    """Hub i pula jak na karcie Dosył: w locie cel FS + ładunek, minus rezerwa."""
    empty = {
        "id": "",
        "flying": False,
        "available_at": 0.0,
    }
    try:
        from backend.bot.game.account.dispatch import plan_hub
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

        hub = plan_hub(account)
        hid = ""
        if continuous_fs_on():
            hid = current_fs_hub_id(account)
        if hub is not None:
            hid = str(getattr(hub, "id", "") or hid)
        if not hid:
            return empty
        flying = bool(getattr(hub, "flying", False)) if hub is not None else False
        land_at = float(getattr(hub, "land_at", 0) or 0) if hub is not None else 0.0
        return {
            "id": hid,
            "flying": flying,
            "available_at": land_at if flying else 0.0,
        }
    except Exception:
        return empty


def _fs_hub_inputs(account: Any) -> dict[str, Any]:
    """Stan FS i hub (w locie = cel lotu). Kupka z paska nie unieważnia planu."""
    empty = {
        "phase": "",
        "standing_id": "",
        "dest_id": "",
        "fleet_id": "",
        "ships_confirmed": False,
        "confirmed_at": 0.0,
        "landed_at": 0.0,
        "eta": 0.0,
        "hub_id": "",
        "flying": False,
        "available_at": 0.0,
    }
    try:
        from backend.bot.game.fleet.continuous_fs import (
            continuous_fs_on,
            current_fs_hub_id,
            cycle_state,
        )

        if not continuous_fs_on():
            return empty
        state = cycle_state()
    except Exception:
        return empty
    snap = hub_snapshot(account)
    flying = str(state.get("phase") or "") == "flying"
    eta = float(state.get("eta") or 0)
    return {
        "phase": str(state.get("phase") or ""),
        "standing_id": str(state.get("standing_id") or ""),
        "dest_id": str(state.get("dest_id") or state.get("sent_dest_id") or ""),
        "fleet_id": str(state.get("fleet_id") or state.get("cargo_fleet_id") or ""),
        "ships_confirmed": bool(state.get("ships_confirmed")),
        "confirmed_at": float(state.get("confirmed_at") or 0),
        "landed_at": float(state.get("landed_at") or 0),
        "eta": eta,
        "hub_id": str(snap.get("id") or current_fs_hub_id(account) or ""),
        "flying": flying,
        "available_at": eta if flying else 0.0,
    }


def _step_status(row: dict[str, Any]) -> str:
    wait = str(row.get("wait_for") or "").strip()
    status = str(row.get("status") or "").strip()
    if wait == "czeka na dosył" or status == "czeka na dosył":
        return "czeka na dosył"
    if wait in ("metal", "crystal", "deuterium", "energy"):
        return "czeka na " + wait
    if row.get("paid"):
        return "w budowie"
    if row.get("start_at") is None:
        return "czeka"
    return "w planie"


def _step_row(row: dict[str, Any]) -> dict[str, Any]:
    name = str(row.get("label") or row.get("name") or "").strip()
    sat_qty = _int(row.get("sat_qty"))
    if sat_qty > 0 and "Satelita" not in name:
        base = name or _building_label(row)
        name = f"{base} + Satelita słoneczny ×{sat_qty}"
    level = row.get("to_level")
    if level is None:
        level = row.get("to")
    end_at = row.get("complete_at")
    if end_at is None:
        end_at = row.get("end_at")
    return {
        "queue": str(row.get("queue") or ""),
        "name": name,
        "level": _int(level),
        "start_at": row.get("start_at"),
        "end_at": end_at,
        "cost": {
            "metal": max(0, _int(row.get("metal"))),
            "crystal": max(0, _int(row.get("crystal"))),
            "deuterium": max(0, _int(row.get("deuterium"))),
        },
        "status": _step_status(row),
    }


def _need_at(dispatch_row: dict[str, Any], steps: list[dict[str, Any]]) -> float:
    send_at = float(dispatch_row.get("send_at") or 0)
    eta_s = float(dispatch_row.get("eta_s") or 0)
    if send_at > 0:
        return send_at + max(0.0, eta_s)
    for row in steps:
        start = row.get("start_at")
        if start is not None:
            try:
                return float(start)
            except (TypeError, ValueError):
                continue
    return 0.0


def _planet_file_row(
    pid: str,
    plan: dict[str, Any],
    dispatch_row: dict[str, Any],
    *,
    computed_at: float,
    ver: int,
) -> dict[str, Any]:
    demand = plan.get("demand") if isinstance(plan.get("demand"), dict) else {}
    raw_steps = list(demand.get("steps") or plan.get("orders") or [])
    steps = [_step_row(row) for row in raw_steps if isinstance(row, dict)]
    queues: list[str] = []
    for row in steps:
        queue = str(row.get("queue") or "").strip()
        if queue and queue not in queues:
            queues.append(queue)
    cost = {"metal": 0, "crystal": 0, "deuterium": 0}
    for row in steps:
        step_cost = row.get("cost") if isinstance(row.get("cost"), dict) else {}
        for key in _RES:
            cost[key] += max(0, _int(step_cost.get(key)))
    return {
        "planet_id": pid,
        "name": str(plan.get("name") or dispatch_row.get("name") or pid),
        "steps": steps,
        "cost": cost,
        "need_at": _need_at(dispatch_row, steps),
        "queues": queues,
        "computed_at": computed_at,
        "ver": ver,
    }


def build_demand_file(
    account: Any,
    painted: dict[str, Any],
    *,
    now: float,
    prev_ver: Any = 0,
    limit: int = 10,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Złóż planet_demand.json z wyniku plan_account()."""
    from backend.bot.game.account.freshness import next_ver

    ver = next_ver(prev_ver)
    planets_out: dict[str, Any] = {}
    plans = painted.get("planets") or {}
    dispatch = painted.get("dispatch") or {}
    for pid, plan in plans.items():
        if not isinstance(plan, dict):
            continue
        row = dispatch.get(str(pid)) if isinstance(dispatch, dict) else {}
        if not isinstance(row, dict):
            row = {}
        planets_out[str(pid)] = _planet_file_row(
            str(pid),
            plan,
            row,
            computed_at=now,
            ver=ver,
        )
    return {
        "computed_at": now,
        "ver": ver,
        "limit": int(limit),
        "include_lf": bool(include_lf),
        "inputs": demand_inputs(account),
        "hub": hub_snapshot(account),
        "planets": planets_out,
        "painted": _json_painted(painted),
    }


def _json_painted(painted: dict[str, Any] | None) -> dict[str, Any]:
    """Kopia planu bota do pliku — panel czyta to samo, bez drugiego liczenia."""
    if not isinstance(painted, dict):
        return {}
    try:
        return json.loads(json.dumps(painted, ensure_ascii=False, default=str))
    except (TypeError, ValueError):
        return {}


def load_planet_demand() -> dict[str, Any]:
    return load_file(demand_path())


def save_planet_demand(data: dict[str, Any]) -> None:
    """Jedyny zapis pliku — atomowo (tmp + rename)."""
    save_file_atomic(demand_path(), data)


def demand_stale_reason(
    data: dict[str, Any] | None,
    account: Any,
    *,
    limit: int = 10,
    include_lf: bool = True,
) -> str:
    """Pusty napis = plik świeży. Inaczej powód fallbacku."""
    if not isinstance(data, dict) or not data:
        return "brak pliku"
    computed_at = float(data.get("computed_at") or 0)
    if computed_at <= 0 or int(data.get("ver") or 0) <= 0:
        return "brak computed_at/ver"
    if int(data.get("limit") or 0) != int(limit) or bool(data.get("include_lf")) != bool(include_lf):
        return "inny zakres planu"
    planets = data.get("planets")
    if not isinstance(planets, dict) or not planets:
        return "brak kroków w pliku"
    stored = data.get("inputs")
    current = demand_inputs(account)
    if stored != current:
        return "wejście nowsze niż plik"
    if time.time() - computed_at > _READER_STALE_S:
        return "plik starszy niż 90 s"
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, cycle_state

        if continuous_fs_on():
            state = cycle_state()
            confirmed_at = float(state.get("confirmed_at") or 0)
            if bool(state.get("ships_confirmed")) and confirmed_at > 0 and computed_at + 0.001 < confirmed_at:
                return "plan sprzed confirm"
    except Exception:
        pass
    return ""


def refresh_planet_demand(
    account: Any,
    *,
    trips: list | None = None,
    now: float | None = None,
    limit: int = 10,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Przelicz oś i zapisz plik. Woła tylko moduł planet."""
    from backend.bot.game.account.orchestrator import plan_account

    moment = time.time() if now is None else float(now)
    painted = plan_account(
        account,
        limit=limit,
        trips=trips,
        now=moment,
        include_lf=include_lf,
    )
    prev = load_planet_demand()
    data = build_demand_file(
        account,
        painted,
        now=moment,
        prev_ver=prev.get("ver"),
        limit=limit,
        include_lf=include_lf,
    )
    save_planet_demand(data)
    return data


def tick_planet_demand(account: Any | None = None, *, now: float | None = None) -> bool:
    """Przelicz od razu przy zmianie wejścia albo co 60 s."""
    from backend.bot.game.account.store import load_account

    moment = time.time() if now is None else float(now)
    live = account if account is not None else load_account()
    data = load_planet_demand()
    reason = demand_stale_reason(data, live)
    age = moment - float((data or {}).get("computed_at") or 0)
    if not reason and age < _REFRESH_S:
        return False
    refresh_planet_demand(live, now=moment)
    return True


def computing_painted() -> dict[str, Any]:
    """Brak osi bota — czytelnik nie liczy planu po swojemu."""
    return {
        "plan_computing": True,
        "planets": {},
        "dispatch": {},
        "research": {},
        "lf": {},
        "hub_id": "",
        "incoming": [],
        "planned_arrivals": {},
        "queue_max": 5,
    }


def painted_from_file_or_plan(
    account: Any,
    *,
    who: str,
    limit: int = 10,
    trips: list | None = None,
    now: float | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Dosył i panel: tylko oś z pliku bota. Brak pliku = plan się liczy."""
    del limit, trips, now, include_lf
    global _fallback_logged
    data = load_planet_demand()
    painted = data.get("painted") if isinstance(data, dict) else None
    if not isinstance(painted, dict) or not isinstance(painted.get("planets"), dict) or not painted.get("planets"):
        key = f"{who}|brak osi"
        if key != _fallback_logged:
            logger.info("planet_demand: plan się liczy (%s) — brak osi w pliku", who)
            _fallback_logged = key
        return computing_painted()
    _fallback_logged = ""
    return overlay_live_stocks(dict(painted), account, data)


def overlay_live_stocks(
    painted: dict[str, Any],
    account: Any,
    demand_file: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Kupka planety i pula huba z obiektów. Koszt kroków z pliku, gdy jest."""
    from backend.bot.game.account.hub_queue import hub_pool, hub_stock

    out = dict(painted or {})
    dispatch = dict(out.get("dispatch") or {})
    file_planets = {}
    if isinstance(demand_file, dict):
        file_planets = demand_file.get("planets") if isinstance(demand_file.get("planets"), dict) else {}
    for pid, row in list(dispatch.items()):
        if not isinstance(row, dict) or row.get("is_hub"):
            continue
        planet = account.planet(str(pid)) if hasattr(account, "planet") else None
        if planet is None:
            continue
        live_stock = {
            "metal": int(getattr(planet, "metal", 0) or 0),
            "crystal": int(getattr(planet, "crystal", 0) or 0),
            "deuterium": int(getattr(planet, "deuterium", 0) or 0),
        }
        row = dict(row)
        row["stock_metal"] = live_stock["metal"]
        row["stock_crystal"] = live_stock["crystal"]
        row["stock_deuterium"] = live_stock["deuterium"]
        file_row = file_planets.get(str(pid)) if isinstance(file_planets, dict) else None
        if isinstance(file_row, dict) and isinstance(file_row.get("cost"), dict):
            row["file_cost"] = {key: max(0, _int(file_row["cost"].get(key))) for key in _RES}
        dispatch[str(pid)] = row
    out["dispatch"] = dispatch
    hub_row = dict(out.get("hub") or {})
    try:
        from backend.bot.game.account.dispatch import plan_hub

        hub = plan_hub(account)
        if hub is not None:
            stock = hub_stock(account, hub)
            pool = hub_pool(account, hub)
            hub_row["id"] = str(getattr(hub, "id", "") or hub_row.get("id") or "")
            hub_row["metal"] = int(stock.get("metal") or 0)
            hub_row["crystal"] = int(stock.get("crystal") or 0)
            hub_row["deuterium"] = int(stock.get("deuterium") or 0)
            hub_row["pool_metal"] = int(pool.get("metal") or 0)
            hub_row["pool_crystal"] = int(pool.get("crystal") or 0)
            hub_row["pool_deuterium"] = int(pool.get("deuterium") or 0)
    except Exception as exc:
        logger.debug("dosył kupka huba na żywo: %s", exc)
    out["hub"] = hub_row
    return out
