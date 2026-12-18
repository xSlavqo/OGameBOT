"""
Planeta układa schemat ROI na osi czasu (kolejka budynków ≤5).

Przepływ: planeta prosi ROI → dostaje schemat → when_afford / drop przy starcie /
zmiana produkcji po complete → zlecenia (execute_orders = TODO stub).

Stabilność osi: po pierwszej dłuższej przerwie (czekanie na surowce) czasy
absolutne ogona są zamrożone — przy odświeżeniu rusza się tylko prefix przed luką.
"""

from __future__ import annotations

import copy
import time
from typing import Any

from backend.bot.game.account.model import Planet
from backend.bot.game.account.timeline import (
    _RES,
    _any_capped,
    _apply_drop,
    _effective,
    _grow,
    _next_fill_at,
    _planet_drops,
    _point,
    _potential,
)
from backend.bot.game.calc.data import BUILDINGS, UNITS
from backend.bot.game.calc.production import storage_capacity
from backend.bot.game.calc.roi import enrich_scheme_storage, scheme_from_planet

_QUEUE_MAX = 5
_SCHEME_LIMIT = 10
# Przerwa ≥ to (s) — do wykrywania grup na osi (info); dryf i tak jedzie całą formacją.
_GAP_SEC = 20 * 60
# Wersja logiki kolejki — zmiana unieważnia cache dryfu (budynki sekwencyjnie).
_SCHED_LOGIC = "build_seq_v2_10_waitgap"

# Cache schematu ROI per planeta — ten sam fingerprint → ta sama lista budynków.
_scheme_cache: dict[str, tuple[str, dict[str, Any]]] = {}
# Plan bez execute: (fingerprint, anchor_now, szablon z rel_start/duration).
# Z każdą sekundą bez budowy cała formacja dryfuje w prawo (rel + delay).
_plan_drift: dict[str, tuple[str, float, list[dict[str, Any]]]] = {}


def when_afford(
    stock: dict[str, int],
    storage: dict[str, int],
    potential: dict[str, int],
    cost: dict[str, Any],
    cursor: float,
    drops: list[dict[str, Any]],
) -> tuple[float | None, str | None]:
    """Najwcześniejszy czas ≥ cursor na koszt + surowiec, który najbardziej blokował."""
    need = {key: int(cost.get(key) or 0) for key in _RES}
    sim = {key: int(stock[key]) for key in _RES}
    t = float(cursor)
    pending = [row for row in drops if float(row["at"]) >= cursor - 1e-6]
    # surowiec z najdłuższym brakiem przy starcie czekania (albo ostatni „hit”)
    short0 = [key for key in _RES if sim[key] < need[key]]
    blocker: str | None = None
    if short0:
        # brak produkcji → i tak wskaż najdroższy brak
        blocker = max(short0, key=lambda key: need[key] - sim[key])

    for _ in range(50_000):
        if all(sim[key] >= need[key] for key in _RES):
            return t, blocker if t > cursor + 1e-6 else None

        eff = _effective(sim, storage, potential)
        future = [row for row in pending if row["at"] > t + 1e-6]
        hit: float | None = None
        hit_key: str | None = None
        for key in _RES:
            if sim[key] >= need[key] or eff[key] <= 0:
                continue
            lack = need[key] - sim[key]
            cand = t + lack / eff[key] * 3600.0
            if hit is None or cand < hit:
                hit = cand
                hit_key = key

        drop_at = future[0]["at"] if future else None
        if hit is None and drop_at is None:
            return None, blocker
        if hit is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = hit
            if hit_key:
                blocker = hit_key
        else:
            next_t = min(hit, drop_at)
            if hit is not None and next_t == hit and hit_key:
                blocker = hit_key
        if next_t is None or next_t <= t + 1e-9:
            return None, blocker

        _grow(sim, storage, eff, next_t - t)
        t = next_t
        landed = [row for row in pending if abs(row["at"] - t) <= 0.51]
        for row in landed:
            _apply_drop(sim, row)
        if landed:
            pending = [row for row in pending if abs(row["at"] - t) > 0.51]

    return None, blocker


def _levels_from_planet(planet: Planet) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in planet.buildings.items():
        try:
            out[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    return out


def _rates(planet: Planet, levels: dict[int, int], sats: int) -> tuple[dict[str, int], dict[str, int]]:
    """Policz hourly + storage dla wirtualnych poziomów (bez trwałej zmiany planety)."""
    saved_buildings = dict(planet.buildings)
    saved_ships = dict(planet.ships)
    planet.buildings._mute = True
    try:
        planet.buildings.clear()
        for key, value in levels.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = {**saved_ships, "212": int(sats)}
        planet.buildings._mute = False
        planet.recalc()
        pot = {
            "metal": int((planet.hourly or {}).get("metal") or 0),
            "crystal": int((planet.hourly or {}).get("crystal") or 0),
            "deuterium": int((planet.hourly or {}).get("deuterium") or 0),
        }
        storage = {
            "metal": int(planet.storage.get("metal") or storage_capacity(levels.get(22, 0))),
            "crystal": int(planet.storage.get("crystal") or storage_capacity(levels.get(23, 0))),
            "deuterium": int(planet.storage.get("deuterium") or storage_capacity(levels.get(24, 0))),
        }
    finally:
        planet.buildings._mute = True
        planet.buildings.clear()
        for key, value in saved_buildings.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = saved_ships
        planet.buildings._mute = False
        planet.recalc()
    return pot, storage


def _scheme_fingerprint(planet: Planet, limit: int) -> str:
    """Klucz stabilności: poziomy + parametry wzoru (bez kupki surowców)."""
    levels = sorted((int(k), int(v or 0)) for k, v in planet.buildings.items())
    account = planet.account
    return "|".join(
        [
            str(levels),
            str(int(planet.ships.get("212") or 0)),
            str(int(planet.ships.get("217") or 0)),
            str(float(account.economy_speed)),
            str(int(planet.temperature_max or 0)),
            str(int(planet.position)),
            str(account.research(122)),
            str(account.research(113)),
            str(account.officer("geologist")),
            str(account.commanding_staff),
            str(account.player_class),
            str(account.officer("engineer")),
            str(account.alliance_trader),
            str(int(limit)),
            _SCHED_LOGIC,
        ]
    )


def _cached_scheme(planet: Planet, limit: int) -> dict[str, Any]:
    """Cache samego eko ROI; magazyny (95% / 50% cap) zawsze ze świeżej kupki."""
    key = str(planet.id)
    finger = _scheme_fingerprint(planet, limit)
    hit = _scheme_cache.get(key)
    if hit and hit[0] == finger:
        bare = hit[1]
    else:
        bare = scheme_from_planet(planet, limit=limit, enrich_storage=False)
        _scheme_cache[key] = (finger, bare)

    levels = _levels_from_planet(planet)
    hourly = planet.hourly or {}
    steps = enrich_scheme_storage(
        [dict(s) for s in (bare.get("steps") or [])],
        levels,
        robotics=int(levels.get(14, 0)),
        nanite=int(levels.get(15, 0)),
        speed=float(planet.account.economy_speed),
        stock={
            "metal": int(planet.metal),
            "crystal": int(planet.crystal),
            "deuterium": int(planet.deuterium),
        },
        potential={
            "metal": int(hourly.get("metal") or 0),
            "crystal": int(hourly.get("crystal") or 0),
            "deuterium": int(hourly.get("deuterium") or 0),
        },
    )
    out = dict(bare)
    out["steps"] = steps
    return out


def _order_key(order: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(order.get("item_id") or 0),
        int(order.get("to_level") or 0),
        int(order.get("quantity") or 1),
        str(order.get("kind") or "building"),
    )


def _first_gap_index(orders: list[dict[str, Any]], moment: float) -> int | None:
    """Indeks pierwszej budowy po dłuższej przerwie (czekanie na surowce / lukę w czasie)."""
    if not orders:
        return None
    for i, order in enumerate(orders):
        start = float(order["start_at"])
        if i == 0:
            wait = start - moment
        else:
            prev = orders[i - 1]
            # luka względem końca poprzedniej albo jej startu (równoległa kolejka)
            wait = start - max(float(prev["complete_at"]), float(prev["start_at"]))
            if wait < 0:
                wait = start - float(prev["start_at"])
        if wait >= _GAP_SEC:
            return i
    return None


def _stamp_relative(orders: list[dict[str, Any]], moment: float) -> list[dict[str, Any]]:
    out = []
    for order in orders:
        row = dict(order)
        row["start_h"] = round((float(row["start_at"]) - moment) / 3600.0, 6)
        row["complete_h"] = round((float(row["complete_at"]) - moment) / 3600.0, 6)
        out.append(row)
    return out


def _template_from_fresh(fresh: list[dict[str, Any]], anchor: float) -> list[dict[str, Any]]:
    """Zapisz odstępy względem chwili pierwszego wyliczenia (bez kupki przy odświeżeniu)."""
    out = []
    for order in fresh:
        start = float(order["start_at"])
        complete = float(order["complete_at"])
        row = dict(order)
        row["rel_start"] = start - anchor
        row["duration"] = max(1.0, complete - start)
        if order.get("idle_from") is not None and order.get("idle_to") is not None:
            row["rel_idle_from"] = float(order["idle_from"]) - anchor
            row["rel_idle_to"] = float(order["idle_to"]) - anchor
        out.append(row)
    return out


def _apply_drift(
    planet_id: str,
    finger: str,
    moment: float,
    fresh: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Bez execute: plan nie przelicza czasów od żywej kupki.

    start = now + rel_start
    → 1 s prawdziwego życia = +1 s na osi (wcześniej było +2 przez podwójny delay).
    Zmiana poziomów (fingerprint) → nowy szablon.
    """
    hit = _plan_drift.get(planet_id)
    fresh_keys = [_order_key(o) for o in fresh]
    if hit is None or hit[0] != finger:
        _plan_drift[planet_id] = (finger, moment, _template_from_fresh(fresh, moment))
        return _stamp_relative(fresh, moment)

    _finger, _anchor, template = hit
    # Magazyny od kupki (95%) mogą dojść / zniknąć — wtedy nowy szablon, bez starego dryfu.
    if [_order_key(o) for o in template] != fresh_keys:
        _plan_drift[planet_id] = (finger, moment, _template_from_fresh(fresh, moment))
        return _stamp_relative(fresh, moment)

    orders: list[dict[str, Any]] = []
    for row in template:
        # rel_start liczone przy anchor; moment już zawiera upływ czasu — bez +delay.
        start_at = moment + float(row["rel_start"])
        duration = float(row["duration"])
        order = {
            key: value
            for key, value in row.items()
            if key not in (
                "rel_start",
                "duration",
                "start_h",
                "complete_h",
                "rel_idle_from",
                "rel_idle_to",
                "idle_from",
                "idle_to",
            )
        }
        order["start_at"] = start_at
        order["complete_at"] = start_at + duration
        order["seconds"] = int(row.get("seconds") or max(1, round(duration)))
        if row.get("rel_idle_from") is not None and row.get("rel_idle_to") is not None:
            order["idle_from"] = moment + float(row["rel_idle_from"])
            order["idle_to"] = moment + float(row["rel_idle_to"])
        orders.append(order)
    return _stamp_relative(orders, moment)


def _advance(
    moment: float,
    t0: float,
    t1: float,
    stock: dict[str, int],
    storage: dict[str, int],
    potential: dict[str, int],
    drops: list[dict[str, Any]],
    active: list[dict[str, Any]],
    levels: dict[int, int],
    sats: int,
    planet: Planet,
    points: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[float, dict[str, int], dict[str, int], int, list[dict[str, Any]]]:
    """Przesuń symulację z t0 do t1 (produkcja, floty, complete)."""
    t = t0
    while t < t1 - 1e-9:
        eff = _effective(stock, storage, potential)
        future_drop = min((row["at"] for row in drops if row["at"] > t + 1e-6), default=None)
        future_done = min((row["complete_at"] for row in active if row["complete_at"] > t + 1e-6), default=None)
        fill_at = _next_fill_at(t, stock, storage, eff)

        next_t = t1
        for cand in (future_drop, future_done, fill_at):
            if cand is not None and t < cand < next_t:
                next_t = cand

        _grow(stock, storage, eff, next_t - t)
        t = next_t
        points.append(_point(moment, t, stock, storage, potential, _effective(stock, storage, potential)))

        for row in drops:
            if row.get("_used"):
                continue
            if abs(row["at"] - t) > 0.51:
                continue
            row["_used"] = True
            _apply_drop(stock, row)
            events.append({
                "t": t,
                "h": round((t - moment) / 3600.0, 6),
                "kind": "fleet",
                "metal": row["metal"],
                "crystal": row["crystal"],
                "deuterium": row["deuterium"],
                "label": row.get("label") or "Flota",
            })
            points.append(
                _point(moment, t + 0.001, stock, storage, potential, _effective(stock, storage, potential))
            )

        finished = [row for row in active if row["complete_at"] <= t + 1e-6]
        if finished:
            still = [row for row in active if row["complete_at"] > t + 1e-6]
            for row in finished:
                if row["kind"] == "ship":
                    sats += int(row.get("quantity") or 1)
                else:
                    levels[int(row["item_id"])] = int(row["to_level"])
                events.append({
                    "t": row["complete_at"],
                    "h": round((row["complete_at"] - moment) / 3600.0, 6),
                    "kind": "build_complete",
                    "item_id": row["item_id"],
                    "label": f"done {row['item_id']}",
                })
            active = still
            potential, storage = _rates(planet, levels, sats)
            points.append(
                _point(moment, t + 0.002, stock, storage, potential, _effective(stock, storage, potential))
            )

    return t, potential, storage, sats, active


def _simulate_orders(
    planet: Planet,
    moment: float,
    orders: list[dict[str, Any]],
) -> dict[str, Any]:
    """Narysuj oś dla gotowej listy zleceń (czasy absolutne już ustalone)."""
    levels = _levels_from_planet(planet)
    sats = int(planet.ships.get("212") or 0)
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    potential = _potential(planet)
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    drops = _planet_drops(planet, moment)
    for row in drops:
        row["_used"] = False

    active: list[dict[str, Any]] = []
    for row in planet.build_queue or []:
        active.append({
            "item_id": int(row["id"]),
            "kind": "building",
            "to_level": int(row["to"]),
            "quantity": 1,
            "start_at": float(row.get("start") or moment),
            "complete_at": float(row["end"]),
        })

    events: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    cursor = moment
    points.append(_point(moment, cursor, stock, storage, potential, _effective(stock, storage, potential)))

    # posortuj starty; drop w start_at (paczka w tej samej chwili = jeden skok na osi)
    pending = sorted(orders, key=lambda o: float(o["start_at"]))
    idx = 0
    while idx < len(pending):
        order0 = pending[idx]
        start_at = float(order0["start_at"])
        if start_at < moment - 1e-6:
            start_at = moment
        if start_at > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, start_at, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )
        elif not points or abs(float(points[-1]["t"]) - start_at) > 0.5:
            # jesteśmy w start_at bez punktu „przed” — dopisz stan przed dropem
            points.append(
                _point(moment, start_at, stock, storage, potential, _effective(stock, storage, potential))
            )

        # wszystkie zlecenia z tym samym startem → jeden drop, jedna pionowa kreska
        batch: list[dict[str, Any]] = []
        while idx < len(pending):
            nxt = pending[idx]
            nxt_start = float(nxt["start_at"])
            if nxt_start < moment - 1e-6:
                nxt_start = moment
            if abs(nxt_start - start_at) > 0.51:
                break
            batch.append(nxt)
            idx += 1

        for order in batch:
            cost = {
                "metal": int(order["metal"]),
                "crystal": int(order["crystal"]),
                "deuterium": int(order["deuterium"]),
            }
            for key in _RES:
                stock[key] = max(0, int(stock[key]) - cost[key])
            complete_at = float(order["complete_at"])
            if complete_at < start_at:
                complete_at = start_at + max(1, int(order.get("seconds") or 1))
            enriched = _enrich_order({
                **order,
                "start_at": start_at,
                "complete_at": complete_at,
            })
            events.append({
                "t": start_at,
                "h": round((start_at - moment) / 3600.0, 6),
                "kind": "build_start",
                "item_id": int(enriched["item_id"]),
                "to_level": int(enriched.get("to_level") or 0),
                "quantity": int(enriched.get("quantity") or 1),
                "name": enriched["name"],
                "label": enriched["label"],
                "seconds": int(enriched.get("seconds") or 0),
                "complete_at": complete_at,
                "complete_h": round((complete_at - moment) / 3600.0, 6),
                "metal": int(order["metal"]),
                "crystal": int(order["crystal"]),
                "deuterium": int(order["deuterium"]),
                "cost_metal": int(order["metal"]),
                "cost_crystal": int(order["crystal"]),
                "cost_deuterium": int(order["deuterium"]),
            })
            active.append({
                "item_id": int(order["item_id"]),
                "kind": order.get("kind") or "building",
                "to_level": int(order.get("to_level") or 0),
                "quantity": int(order.get("quantity") or 1),
                "start_at": start_at,
                "complete_at": complete_at,
            })

        # po dropie: jeden punkt (+1 ms) = pionowy skok; bez duplikatu w tej samej chwili
        points.append(
            _point(
                moment,
                start_at + 0.001,
                stock,
                storage,
                potential,
                _effective(stock, storage, potential),
            )
        )
        cursor = start_at

    if orders:
        end_t = max(float(o["complete_at"]) for o in orders)
        if end_t > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, end_t, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )

    # Po kolejce: produkcja do pierwszego pełnego magazynu — tu oś staje.
    if not _any_capped(stock, storage):
        eff = _effective(stock, storage, potential)
        fill_at = _next_fill_at(cursor, stock, storage, eff)
        future_drop = min(
            (row["at"] for row in drops if not row.get("_used") and row["at"] > cursor + 1e-6),
            default=None,
        )
        # doloty przed capem — dojść co najwyżej do capu (albo pierwszego dolotu, potem dalej)
        guard = 0
        while not _any_capped(stock, storage) and guard < 5000:
            guard += 1
            eff = _effective(stock, storage, potential)
            fill_at = _next_fill_at(cursor, stock, storage, eff)
            future_drop = min(
                (row["at"] for row in drops if not row.get("_used") and row["at"] > cursor + 1e-6),
                default=None,
            )
            if fill_at is None and future_drop is None:
                break
            if fill_at is None:
                next_t = future_drop
            elif future_drop is None:
                next_t = fill_at
            else:
                next_t = min(fill_at, future_drop)
            if next_t is None or next_t <= cursor + 1e-9:
                break
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, next_t, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )
            if _any_capped(stock, storage):
                break

    # ujednolić h + nazwy na orders
    out_orders = []
    for order in orders:
        row = _enrich_order(order)
        row["start_h"] = round((float(row["start_at"]) - moment) / 3600.0, 6)
        row["complete_h"] = round((float(row["complete_at"]) - moment) / 3600.0, 6)
        out_orders.append(row)

    return {
        "orders": out_orders,
        "points": points,
        "events": events,
        "levels_after": levels,
        "sats_after": sats,
        "stock_after": stock,
        "storage": storage,
        "hourly": potential,
        "effective": _effective(stock, storage, potential),
    }


def _schedule_fresh(
    planet: Planet,
    scheme: dict[str, Any],
    moment: float,
) -> list[dict[str, Any]]:
    """Jednorazowa symulacja czasów startu (bez locka) — tylko lista orders."""
    levels = _levels_from_planet(planet)
    sats = int(planet.ships.get("212") or 0)
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    potential = _potential(planet)
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    drops = _planet_drops(planet, moment)
    for row in drops:
        row["_used"] = False

    active: list[dict[str, Any]] = []
    for row in planet.build_queue or []:
        active.append({
            "item_id": int(row["id"]),
            "kind": "building",
            "to_level": int(row["to"]),
            "quantity": 1,
            "start_at": float(row.get("start") or moment),
            "complete_at": float(row["end"]),
        })

    pending = [dict(step) for step in (scheme.get("steps") or [])]
    orders: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    cursor = moment
    ship_free_at = moment
    # Budynki: 1 naraz (kolejka gry jest sekwencyjna). Satelity = stocznia, mogą równolegle.
    building_free_at = moment
    for row in active:
        if row.get("kind") == "building":
            building_free_at = max(building_free_at, float(row["complete_at"]))
    energy_ready_at = moment
    guard = 0

    while pending and guard < 300:
        guard += 1
        active = [row for row in active if row["complete_at"] > cursor + 1e-6]

        step = pending[0]
        kind = step.get("kind") or "building"
        item_id = int(step["item_id"])
        cost = {
            "metal": int(step["metal"]),
            "crystal": int(step["crystal"]),
            "deuterium": int(step["deuterium"]),
        }
        duration = max(1, int(step.get("seconds") or 1))

        earliest = cursor
        if kind == "ship":
            earliest = max(earliest, ship_free_at)
        else:
            # następny budynek dopiero po zakończeniu poprzedniego
            earliest = max(earliest, building_free_at)
        if item_id in (1, 2, 3):
            earliest = max(earliest, energy_ready_at)
        # ten sam budynek: kolejny poziom po complete (także gdy w active z gry)
        same = [
            row
            for row in active
            if int(row["item_id"]) == item_id and row.get("kind") == kind
        ]
        if same:
            earliest = max(earliest, max(float(row["complete_at"]) for row in same))

        afford_at, wait_for = when_afford(stock, storage, potential, cost, earliest, drops)
        if afford_at is None:
            break

        start_at = max(earliest, afford_at)
        if start_at > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, start_at, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )
            if any(stock[key] < cost[key] for key in _RES):
                continue

        for key in _RES:
            stock[key] = int(stock[key]) - cost[key]
        complete_at = start_at + duration
        to_level = int(step.get("to_level") or 0)
        order = {
            "item_id": item_id,
            "kind": kind,
            "from_level": int(step.get("from_level") or 0),
            "to_level": to_level,
            "quantity": int(step.get("quantity") or 1),
            "metal": cost["metal"],
            "crystal": cost["crystal"],
            "deuterium": cost["deuterium"],
            "seconds": duration,
            "start_at": start_at,
            "complete_at": complete_at,
            "start_h": round((start_at - moment) / 3600.0, 6),
            "complete_h": round((complete_at - moment) / 3600.0, 6),
            "why": str(step.get("why") or ""),
            # przerwa przed startem: od earliest (slot wolny) do start_at
            "idle_from": float(earliest),
            "idle_to": float(start_at),
            "wait_for": wait_for if start_at > earliest + 30 else None,
        }
        orders.append(order)
        active.append({
            "item_id": item_id,
            "kind": kind,
            "to_level": to_level,
            "quantity": int(step.get("quantity") or 1),
            "start_at": start_at,
            "complete_at": complete_at,
        })
        if kind == "ship" or item_id == 4:
            energy_ready_at = max(energy_ready_at, complete_at)
        if kind == "ship":
            ship_free_at = complete_at
        else:
            building_free_at = complete_at
        pending.pop(0)
        cursor = start_at

    return orders


def schedule_scheme(
    planet: Planet,
    scheme: dict[str, Any] | None = None,
    *,
    now: float | None = None,
    limit: int = _SCHEME_LIMIT,
) -> dict[str, Any]:
    """Układ zaleceń ROI na osi: kolejka ≤5, lock ogona po przerwie ≥ _GAP_SEC."""
    moment = time.time() if now is None else float(now)
    finger = _scheme_fingerprint(planet, limit)
    if scheme is None:
        scheme = _cached_scheme(planet, limit)

    fresh = _schedule_fresh(planet, scheme, moment)
    orders = _apply_drift(str(planet.id), finger, moment, fresh)
    painted = _simulate_orders(planet, moment, orders)

    return {
        "planet_id": planet.id,
        "name": planet.name,
        "coords": f"{planet.galaxy}:{planet.system}:{planet.position}",
        "from": moment,
        "scheme": scheme,
        "orders": painted["orders"],
        "points": painted["points"],
        "events": painted["events"],
        "queue_max": _QUEUE_MAX,
        "gap_sec": _GAP_SEC,
        "levels_after": painted["levels_after"],
        "sats_after": painted["sats_after"],
        "stock_after": painted["stock_after"],
        "storage": painted["storage"],
        "hourly": painted["hourly"],
        "effective": painted["effective"],
    }


def _item_name(item_id: int, kind: str = "building") -> str:
    if kind == "ship" or item_id in UNITS:
        row = UNITS.get(item_id)
        return str(row[1]) if row else f"Statek {item_id}"
    row = BUILDINGS.get(item_id)
    return str(row[1]) if row else f"Budynek {item_id}"


def _enrich_order(order: dict[str, Any]) -> dict[str, Any]:
    """Dokłada name + label (nazwa i poziom) do zlecenia / eventu."""
    row = dict(order)
    item_id = int(row.get("item_id") or 0)
    kind = str(row.get("kind") or "building")
    to_level = int(row.get("to_level") or 0)
    qty = int(row.get("quantity") or 1)
    name = _item_name(item_id, kind)
    row["name"] = name
    if item_id == 212 or kind == "ship":
        row["label"] = f"{name} ×{qty}"
    elif to_level:
        row["label"] = f"{name} {to_level}"
    else:
        row["label"] = name
    return row


def _order_label(order: dict[str, Any]) -> str:
    """Etykieta na oś: pełna nazwa + poziom (albo ×szt. dla satelitów)."""
    return str(_enrich_order(order).get("label") or "budowa")


def request_and_schedule(
    planet: Planet,
    *,
    now: float | None = None,
    limit: int = _SCHEME_LIMIT,
) -> dict[str, Any]:
    """Planeta prosi ROI o schemat (cache); bez budów czasy dryfują w prawo."""
    scheme = _cached_scheme(planet, limit)
    return schedule_scheme(planet, scheme, now=now, limit=limit)


def execute_orders(planet: Planet, orders: list[dict[str, Any]]) -> None:
    """
    TODO: realizacja zleceń planety w grze (human_click / tick autobudowy).

    Warstwa 3 — na razie stub. Nie mieszać z ROI ani z czystą osią.
    """
    raise NotImplementedError(
        "execute_orders: TODO — planeta zleca budowę według orders "
        f"(planet={getattr(planet, 'id', '?')}, n={len(orders)})"
    )
