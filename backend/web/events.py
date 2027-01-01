"""Jedna lista najbliższych zdarzeń dla /api/events i paska Nadchodzące."""

from __future__ import annotations

import time
from typing import Any

_KIND_LABEL = {
    "fs": "FS",
    "zbiórka": "Zbiórka",
    "dosył": "Dosył",
    "ekspedycja": "Ekspedycja",
    "budowa": "Budowa",
    "fż": "FŻ",
    "badanie": "Badanie",
    "magazyn": "Magazyn",
}


def _pos(planet: Any) -> str:
    try:
        pos = int(getattr(planet, "position", 0) or 0)
    except (TypeError, ValueError):
        pos = 0
    if pos > 0:
        return f"{pos:03d}"
    return str(getattr(planet, "name", "") or "")


def _place_name(account: Any, body_id: str) -> str:
    bid = str(body_id or "")
    if not bid or account is None:
        return bid
    planet = account.planet(bid) if hasattr(account, "planet") else None
    if planet is not None:
        return f"{_pos(planet)}"
    moon = account.moon(bid) if hasattr(account, "moon") else None
    if moon is not None:
        parent = None
        pid = str(getattr(moon, "parent_planet_id", "") or "")
        if pid and hasattr(account, "planet"):
            parent = account.planet(pid)
        label = _pos(parent) if parent is not None else str(getattr(moon, "name", "") or bid)
        return f"{label} (k)"
    return bid


def _event(at: float, kind: str, place: str, what: str, goal: str) -> dict[str, Any]:
    return {
        "at": float(at),
        "kind": kind,
        "place": str(place or ""),
        "what": str(what or ""),
        "goal": str(goal or ""),
    }


def _step_label(row: dict[str, Any] | None) -> str:
    item = row if isinstance(row, dict) else {}
    text = str(item.get("label") or item.get("name") or "").strip()
    level = int(item.get("to_level") or item.get("to") or item.get("level") or 0)
    if text and level and str(level) not in text:
        return f"{text} {level}".strip()
    return text


def _next_plan_goal(planet_row: dict[str, Any] | None, *, after: float) -> str:
    row = planet_row if isinstance(planet_row, dict) else {}
    plan = row.get("plan_list") if isinstance(row.get("plan_list"), dict) else {}
    for item in plan.get("rows") or []:
        if not isinstance(item, dict):
            continue
        kind = str(item.get("kind") or "")
        start = float(item.get("start_at") or 0)
        if kind == "gap" and start + 1 >= after:
            reason = str(item.get("gap_reason") or item.get("what") or "przerwa")
            return f"przerwa: {reason}"
        if kind in ("plan", "merged") and (start <= 0 or start + 1 >= after):
            label = str(item.get("what") or "").strip()
            if label:
                return f"start {label}"
    orders = []
    for key in ("orders", "lf_buildings", "lf_research", "research", "steps"):
        orders.extend([item for item in (row.get(key) or []) if isinstance(item, dict)])
    future = []
    for item in orders:
        if item.get("paid"):
            continue
        start = item.get("start_at")
        wait = str(item.get("wait_for") or "")
        future.append((float(start) if start else 10**12, item, wait))
    future.sort(key=lambda pack: pack[0])
    for start, item, wait in future:
        if start + 1 < after and start < 10**12:
            continue
        if wait:
            reason = {
                "metal": "brak metalu",
                "crystal": "brak kryształu",
                "deuterium": "brak deuteru",
                "czeka na dosył": "czeka na dosył",
            }.get(wait, wait)
            if start > after + 30 or start >= 10**12:
                return f"przerwa: {reason}"
        label = _step_label(item)
        if label:
            return f"start {label}"
    return ""


def _queue_end_events(
    rows: list,
    *,
    kind: str,
    place: str,
    now: float,
    horizon: float,
    planet_row: dict[str, Any] | None = None,
    next_research: str = "",
) -> list[dict[str, Any]]:
    from backend.bot.game.account.times import queue_times

    items: list[dict[str, Any]] = []
    live = [row for row in (rows or []) if isinstance(row, dict)]
    for i, row in enumerate(live):
        _start, end_at = queue_times(row)
        if end_at is None or end_at <= now or end_at > horizon:
            continue
        name = str(row.get("name") or "").strip()
        level = int(row.get("to") or 0)
        label = f"{name} {level}".strip() if level else name
        nxt = live[i + 1] if i + 1 < len(live) else None
        goal = ""
        if isinstance(nxt, dict):
            n2 = str(nxt.get("name") or "").strip()
            l2 = int(nxt.get("to") or 0)
            goal = f"start {n2} {l2}".strip() if l2 else (f"start {n2}" if n2 else "")
        elif kind == "badanie" and next_research:
            goal = f"start {next_research}"
        else:
            goal = _next_plan_goal(planet_row, after=end_at)
        what = f"{place}: koniec {label}".strip()
        items.append(_event(end_at, kind, place, what, goal))
    return items


def _store_events(planet: Any, *, now: float, horizon: float) -> list[dict[str, Any]]:
    from backend.bot.game.account.times import planet_time_fields

    fields = planet_time_fields(planet, now=now)
    full = fields.get("store_full_at") or {}
    place = _pos(planet)
    names = {"metal": "M", "crystal": "K", "deuterium": "D"}
    items: list[dict[str, Any]] = []
    for key, label in names.items():
        at = full.get(key)
        if at is None:
            continue
        moment = float(at)
        if moment <= 0:
            continue
        if moment <= now or moment > horizon:
            continue
        items.append(
            _event(moment, "magazyn", place, f"{place}: magazyn {label} pełny", "")
        )
    return items


def _fs_events(account: Any, *, now: float, horizon: float) -> list[dict[str, Any]]:
    state = getattr(account, "continuous_fs_state", None) or {}
    if str(state.get("phase") or "") != "flying":
        return []
    eta = float(state.get("eta") or 0)
    if eta <= now or eta > horizon:
        return []
    dest = _place_name(account, str(state.get("dest_id") or state.get("sent_dest_id") or ""))
    origin = _place_name(account, str(state.get("standing_id") or ""))
    what = f"FS ląduje na {dest}"
    if origin:
        what = f"FS z {origin} ląduje na {dest}"
    return [_event(eta, "fs", dest, what, "otwiera dosył")]


def _gather_events(account: Any, *, now: float, horizon: float) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    try:
        from backend.bot.game.fleet.fs_registry import load_registry

        registry = load_registry()
    except Exception:
        registry = {}
    dest_fallback = ""
    try:
        state = getattr(account, "continuous_fs_state", None) or {}
        dest_fallback = _place_name(account, str(state.get("dest_id") or state.get("standing_id") or ""))
    except Exception:
        dest_fallback = ""
    for flight in registry.get("flights") or []:
        if not isinstance(flight, dict):
            continue
        if str(flight.get("status") or "") != "flying":
            continue
        eta = float(flight.get("eta") or 0)
        if eta <= now or eta > horizon:
            continue
        origin = str(flight.get("origin_name") or "") or _place_name(account, str(flight.get("origin_id") or ""))
        dest = str(flight.get("dest_name") or "") or _place_name(account, str(flight.get("dest_id") or "")) or dest_fallback
        items.append(
            _event(
                eta,
                "zbiórka",
                dest,
                f"Zbiórka z {origin} ląduje na {dest}",
                "dołącza do FS",
            )
        )
    flying_origins = {
        str(row.get("origin_id") or "")
        for row in (registry.get("flights") or [])
        if isinstance(row, dict) and str(row.get("status") or "") == "flying"
    }
    try:
        from backend.bot.game.fleet.fs_gather import load_plan

        plan = load_plan()
    except Exception:
        plan = {}
    for row in plan.get("rows") or []:
        if not isinstance(row, dict):
            continue
        place_id = str(row.get("place_id") or "")
        if place_id and place_id in flying_origins:
            continue
        land_at = float(row.get("land_at") or 0)
        if land_at <= now or land_at > horizon:
            continue
        origin = str(row.get("place_name") or place_id or "")
        dest = dest_fallback or "FS"
        items.append(
            _event(
                land_at,
                "zbiórka",
                dest,
                f"Zbiórka z {origin} ląduje na {dest}",
                "dołącza do FS",
            )
        )
    return items


def _dispatch_packs(account: Any) -> list[dict[str, Any]]:
    from backend.bot.game.account.times import build_dispatch_packs

    return build_dispatch_packs(account)


def _dispatch_events(account: Any, *, now: float, horizon: float) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    for pack in _dispatch_packs(account):
        dep = float(pack.get("dep_at") or 0)
        arr = float(pack.get("arr_at") or 0)
        place = str(pack.get("place") or "")
        step = str(pack.get("step") or "").strip()
        goal = step if step and step != "paczka" else ""
        if dep > now and dep <= horizon:
            items.append(
                _event(dep, "dosył", place, f"Dosył na {place} wylot", goal)
            )
        elif arr > now and arr <= horizon:
            items.append(
                _event(arr, "dosył", place, f"Dosył ląduje na {place}", goal)
            )
    return items


def _expo_events(
    trips: list | None,
    account: Any,
    *,
    now: float,
    horizon: float,
) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = []
    last_ret = 0.0
    flying = 0
    first_ret = 0.0
    for trip in trips or []:
        if not isinstance(trip, dict):
            continue
        if not trip.get("is_own", True):
            continue
        if int(trip.get("mission_type") or 0) != 15:
            continue
        ret = trip.get("return") if isinstance(trip.get("return"), dict) else {}
        ret_at = float((ret or {}).get("arrival_time") or trip.get("ret_at") or 0)
        if ret_at <= now:
            continue
        flying += 1
        last_ret = max(last_ret, ret_at)
        if first_ret <= 0 or ret_at < first_ret:
            first_ret = ret_at
    state = getattr(account, "expedition_state", None) or {}
    returned = int(state.get("returned") or 0)
    sent = int(state.get("sent") or 0)
    total = sent if sent > 0 else returned + flying
    if flying and last_ret > now and first_ret <= horizon:
        from datetime import datetime

        clock = datetime.fromtimestamp(last_ret).strftime("%H:%M")
        what = f"Ekspedycje wracają ({returned}/{total}) · ostatnia {clock} · potem start fali"
        items.append(_event(first_ret, "ekspedycja", "", what, "powrót"))
    next_wave = float(state.get("next_wave_at") or state.get("resend_ready_at") or 0)
    if next_wave > now and next_wave <= horizon and (last_ret <= 0 or next_wave > last_ret + 1):
        items.append(_event(next_wave, "ekspedycja", "", "Następna fala ekspo", "start fali"))
    return items


def build_events(
    account: Any,
    *,
    trips: list | None = None,
    now: float | None = None,
    limit: int = 30,
    horizon_h: float = 48.0,
) -> list[dict[str, Any]]:
    moment = time.time() if now is None else float(now)
    horizon = moment + max(1.0, float(horizon_h)) * 3600.0
    items: list[dict[str, Any]] = []
    planets = getattr(account, "planets", None) or {}
    painted_planets: dict[str, Any] = {}
    try:
        from backend.bot.game.account.demand import load_planet_demand

        demand = load_planet_demand()
        painted_planets = demand.get("planets") if isinstance(demand, dict) else {}
        if not isinstance(painted_planets, dict):
            painted_planets = {}
    except Exception:
        painted_planets = {}
    next_research = ""
    try:
        from backend.bot.game.account.research_plan import next_job

        job = next_job(account)
        if isinstance(job, dict):
            name = str(job.get("name") or "").strip()
            level = int(job.get("to") or 0)
            current = list(getattr(account, "research_queue", None) or [])
            cur_to = int((current[0] or {}).get("to") or 0) if current else 0
            if name and (not current or level != cur_to or str((current[0] or {}).get("name") or "") != name):
                next_research = f"{name} {level}".strip() if level else name
            elif name and current:
                nxt = int(cur_to) + 1
                plan_to = int((account.research_plan or [{}])[0].get("to") or 0) if getattr(account, "research_plan", None) else 0
                if plan_to > cur_to:
                    next_research = f"{name} {nxt}"
    except Exception:
        next_research = ""
    for planet in planets.values():
        place = _pos(planet)
        prow = painted_planets.get(str(getattr(planet, "id", "") or "")) or {}
        items.extend(
            _queue_end_events(
                list(getattr(planet, "build_queue", None) or []),
                kind="budowa",
                place=place,
                now=moment,
                horizon=horizon,
                planet_row=prow if isinstance(prow, dict) else {},
            )
        )
        items.extend(
            _queue_end_events(
                list(getattr(planet, "lf_building_queue", None) or []),
                kind="fż",
                place=place,
                now=moment,
                horizon=horizon,
                planet_row=prow if isinstance(prow, dict) else {},
            )
        )
        items.extend(
            _queue_end_events(
                list(getattr(planet, "lf_research_queue", None) or []),
                kind="fż",
                place=place,
                now=moment,
                horizon=horizon,
                planet_row=prow if isinstance(prow, dict) else {},
            )
        )
        items.extend(_store_events(planet, now=moment, horizon=horizon))
    items.extend(
        _queue_end_events(
            list(getattr(account, "research_queue", None) or []),
            kind="badanie",
            place="lab",
            now=moment,
            horizon=horizon,
            next_research=next_research,
        )
    )
    items.extend(_fs_events(account, now=moment, horizon=horizon))
    items.extend(_gather_events(account, now=moment, horizon=horizon))
    items.extend(_dispatch_events(account, now=moment, horizon=horizon))
    items.extend(_expo_events(trips, account, now=moment, horizon=horizon))
    items.sort(key=lambda row: (float(row.get("at") or 0), str(row.get("kind") or "")))
    cap = max(1, int(limit or 30))
    return items[:cap]


def events_payload(
    *,
    limit: int = 30,
    trips: list | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    from backend.bot.game.account.store import load_account

    account = load_account()
    live_trips = trips
    if live_trips is None:
        try:
            from backend.bot.game.fleet_watch import get_live_snapshot

            live_trips = list((get_live_snapshot() or {}).get("trips") or [])
        except Exception:
            live_trips = []
    rows = build_events(account, trips=live_trips, now=now, limit=limit)
    return {"ok": True, "now": time.time() if now is None else float(now), "events": rows}


def upcoming_from_events(rows: list[dict[str, Any]], *, now: float, limit: int = 4) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows[: max(1, int(limit or 4))]:
        at = float(row.get("at") or 0)
        kind = str(row.get("kind") or "")
        out.append(
            {
                "kind": kind,
                "label": _KIND_LABEL.get(kind, kind),
                "detail": str(row.get("what") or ""),
                "place": str(row.get("place") or ""),
                "what": str(row.get("what") or ""),
                "goal": str(row.get("goal") or ""),
                "at": at,
                "eta_s": max(0, int(round(at - now))),
            }
        )
    return out
