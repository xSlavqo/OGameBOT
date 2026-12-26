"""Projekcja surowców w czasie: produkcja + limity magazynu + piki z flot."""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.bot.game.account.locks import (
    building_blocked_until,
    research_blocked_until,
    shipyard_blocked_until,
)
from backend.bot.game.account.model import Account, Planet

_RES = ("metal", "crystal", "deuterium")
# Oś i planer: 24 h (bez limitu liczby budynków — tnie czas).
_OPEN_HORIZON_S = 24 * 3600


def _potential(planet: Planet) -> dict[str, int]:
    if planet.hourly:
        return {key: int(planet.hourly.get(key) or 0) for key in _RES}
    seen = planet.production_game or {}
    return {key: int(seen.get(key) or 0) for key in _RES}


def _effective(stock: dict[str, int], storage: dict[str, int], potential: dict[str, int]) -> dict[str, int]:
    """Pełny znany magazyn → 0/h. Cap 0 = sufit nieznany, tempo zostaje."""
    out: dict[str, int] = {}
    for key in _RES:
        cap = int(storage.get(key) or 0)
        if cap > 0 and int(stock.get(key) or 0) >= cap:
            out[key] = 0
        else:
            out[key] = int(potential.get(key) or 0)
    return out


def _still_growing(stock: dict[str, int], storage: dict[str, int], eff: dict[str, int]) -> bool:
    """Którykolwiek surowiec jeszcze ma tempo i miejsce (albo nieznany sufit)."""
    for key in _RES:
        if int(eff.get(key) or 0) <= 0:
            continue
        cap = int(storage.get(key) or 0)
        if cap <= 0 or int(stock.get(key) or 0) < cap:
            return True
    return False


def _coords(planet: Planet) -> str:
    return f"{planet.galaxy}:{planet.system}:{planet.position}"


def _point(
    now: float,
    cursor: float,
    stock: dict[str, int],
    storage: dict[str, int],
    potential: dict[str, int],
    eff: dict[str, int],
) -> dict[str, Any]:
    return {
        "t": cursor,
        "h": round((cursor - now) / 3600.0, 6),
        "metal": stock["metal"],
        "crystal": stock["crystal"],
        "deuterium": stock["deuterium"],
        "rate_metal": eff["metal"],
        "rate_crystal": eff["crystal"],
        "rate_deuterium": eff["deuterium"],
        "cap_metal": storage["metal"],
        "cap_crystal": storage["crystal"],
        "cap_deuterium": storage["deuterium"],
        "potential_metal": potential["metal"],
        "potential_crystal": potential["crystal"],
        "potential_deuterium": potential["deuterium"],
    }


def _grow(
    stock: dict[str, int],
    storage: dict[str, int],
    eff: dict[str, int],
    step: float,
) -> None:
    """Produkcja nigdy nie przebija magazynu."""
    if step <= 0:
        return
    for key in _RES:
        if eff[key] <= 0:
            continue
        cap = int(storage.get(key) or 0)
        if cap > 0 and stock[key] >= cap:
            continue
        add = eff[key] * step / 3600.0
        if cap <= 0:
            stock[key] = stock[key] + int(add)
            continue
        room = cap - stock[key]
        # Float przy time-to-cap: add bywa 0.999997 przy room=1.
        # 1e-6 było za małe → int(add)=0 i oś stała w miejscu.
        if add >= room - 1e-4:
            stock[key] = cap
        else:
            stock[key] = stock[key] + int(add)


def _apply_drop(stock: dict[str, int], drop: dict[str, Any]) -> None:
    """Transport może iść ponad magazyn — nadmiar zostaje."""
    for key in _RES:
        stock[key] = int(stock[key]) + int(drop.get(key) or 0)


def _next_fill_at(
    cursor: float,
    stock: dict[str, int],
    storage: dict[str, int],
    eff: dict[str, int],
) -> float | None:
    soon: float | None = None
    for key in _RES:
        cap = int(storage.get(key) or 0)
        if cap <= 0 or stock[key] >= cap or eff[key] <= 0:
            continue
        need = cap - stock[key]
        hit = cursor + need / eff[key] * 3600.0
        if soon is None or hit < soon:
            soon = hit
    return soon


# Zostawione puste: plan nie może dostać wirtualnego dosyłu (tylko prawdziwe floty).
_planned_drops: dict[str, list[dict[str, Any]]] = {}
# Orkiestrator ustawia scalone doloty (eventlista + pending_transports) na czas planu.
_plan_drops: list[dict[str, Any]] | None = None
_plan_drops_lock = threading.Lock()
# 1 = oś bez planned_arrivals, 2 = oś z planned_arrivals. Osobny slot cache.
_axis_pass = 1


def set_plan_drops(rows: list[dict[str, Any]] | None) -> None:
    """Ustaw listę dolotów na czas jednej symulacji. None = z powrotem fallback."""
    global _plan_drops
    with _plan_drops_lock:
        _plan_drops = None if rows is None else [dict(row) for row in rows]


def clear_plan_drops() -> None:
    set_plan_drops(None)


def set_planned_drops(mapping: dict[str, list[dict[str, Any]]] | None) -> None:
    global _planned_drops
    _planned_drops = {str(key): list(rows) for key, rows in (mapping or {}).items()}


def clear_planned_drops() -> None:
    _planned_drops.clear()


def set_axis_pass(n: int) -> None:
    """1 = przebieg bez planned_arrivals, 2 = z planned_arrivals."""
    global _axis_pass
    _axis_pass = 2 if int(n) == 2 else 1


def plan_axis_pass() -> int:
    return 2 if int(_axis_pass) == 2 else 1


def planned_drop_sig(planet_id: str) -> str:
    """
    Stabilny klucz planned_arrivals.
    Lot „wyślij teraz”: (planet_id, now, eta_s, cargo) — bez bieżącego time.time().
    Lot zaplanowany: stałe send_at / arrive_at.
    """
    pid = str(planet_id or "")
    rows = _planned_drops.get(pid, [])
    parts = []
    for row in rows:
        cargo = (
            f"{int(row.get('metal') or 0)}:"
            f"{int(row.get('crystal') or 0)}:"
            f"{int(row.get('deuterium') or 0)}"
        )
        when = str(row.get("when") or "")
        eta_s = int(float(row.get("eta_s") or 0))
        if when == "now":
            parts.append(f"{pid}:now:{eta_s}:{cargo}")
            continue
        send_at = int(float(row.get("send_at") or 0))
        arrive = int(float(row.get("arrive_at") or row.get("at") or 0))
        parts.append(f"{pid}:at:{send_at}:{arrive}:{cargo}")
    return ",".join(parts)


def _planned_for_planet(planet: Planet, now: float) -> list[dict[str, Any]]:
    """Zaplanowane (jeszcze nie wysłane) paczki — tylko przebieg 2 osi."""
    pid = str(getattr(planet, "id", "") or "")
    out: list[dict[str, Any]] = []
    for row in _planned_drops.get(pid) or []:
        at = float(row.get("at") or 0)
        if at <= float(now):
            continue
        out.append(
            {
                "at": at,
                "metal": int(row.get("metal") or 0),
                "crystal": int(row.get("crystal") or 0),
                "deuterium": int(row.get("deuterium") or 0),
                "label": str(row.get("label") or "Dosył"),
            }
        )
    return out


def _planet_drops(planet: Planet, now: float) -> list[dict[str, Any]]:
    """Doloty planety: lista z orkiestratora albo eventlista + pending_transports."""
    from backend.bot.game.account.incoming import drops_for_planet, merge_incoming

    with _plan_drops_lock:
        injected = None if _plan_drops is None else list(_plan_drops)
    if injected is not None:
        rows = drops_for_planet(injected, planet, now)
    else:
        account = getattr(planet, "account", None)
        if account is None:
            rows = []
        else:
            rows = drops_for_planet(merge_incoming(account, after=now), planet, now)
    extra = _planned_for_planet(planet, now)
    if extra:
        rows = list(rows) + extra
        rows.sort(key=lambda row: float(row.get("at") or 0))
    return rows


def axis_lock_until(planet: Planet, now: float) -> dict[str, Any]:
    """Blokady silnika na chwilę osi: Lab / Nanity / Stocznia / start badania."""
    account = getattr(planet, "account", None)
    lab_until, lab_why = building_blocked_until(account, planet, 31, now)
    nanite_until, nanite_why = building_blocked_until(account, planet, 15, now)
    yard_until, yard_why = building_blocked_until(account, planet, 21, now)
    ship_until, ship_why = shipyard_blocked_until(planet, now)
    research_until, research_why = research_blocked_until(account, now)
    return {
        "lab": (lab_until, lab_why),
        "nanite": (nanite_until, nanite_why),
        "shipyard_build": (yard_until, yard_why),
        "ships": (ship_until, ship_why),
        "research": (research_until, research_why),
    }


def project_planet(planet: Planet, now: float | None = None) -> dict[str, Any]:
    """Oś jednej planety: każdy surowiec do swojego capu (albo 24 h, gdy sufit nieznany)."""
    moment = time.time() if now is None else float(now)
    potential = _potential(planet)
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    drops = _planet_drops(planet, moment)
    events: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []

    cursor = moment
    eff = _effective(stock, storage, potential)
    points.append(_point(moment, cursor, stock, storage, potential, eff))
    horizon = moment + _OPEN_HORIZON_S

    if not _still_growing(stock, storage, eff) and not drops:
        # nic już nie rośnie — krótka płaska kreska, żeby wykres miał oś
        cursor = moment + 6 * 3600
        points.append(_point(moment, cursor, stock, storage, potential, eff))
        return _planet_payload(planet, moment, points, events, potential, storage)

    for _ in range(20_000):
        future = [row for row in drops if row["at"] > cursor + 1e-6]
        if not _still_growing(stock, storage, eff) or cursor >= horizon - 1e-6:
            break

        fill_at = _next_fill_at(cursor, stock, storage, eff)
        drop_at = future[0]["at"] if future else None

        if fill_at is None and drop_at is None:
            next_t = horizon
        elif fill_at is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = fill_at
        else:
            next_t = min(fill_at, drop_at)
        if next_t is None or next_t <= cursor + 1e-9:
            break
        if next_t > horizon:
            next_t = horizon

        _grow(stock, storage, eff, next_t - cursor)
        cursor = next_t
        prev_eff = dict(eff)
        eff = _effective(stock, storage, potential)
        # Punkt po samym przyroście — bez cargo. Pik floty = osobny punkt w tej samej chwili.
        points.append(_point(moment, cursor, stock, storage, potential, eff))

        landed = [row for row in drops if abs(row["at"] - cursor) <= 0.51]
        for row in landed:
            _apply_drop(stock, row)
            events.append({
                "t": cursor,
                "h": round((cursor - moment) / 3600.0, 6),
                "kind": "fleet",
                "metal": row["metal"],
                "crystal": row["crystal"],
                "deuterium": row["deuterium"],
                "label": row["label"],
            })
        if landed:
            eff = _effective(stock, storage, potential)
            # +1 ms → pionowa kreska na osi czasu (przed → po dolocie)
            points.append(_point(moment, cursor + 0.001, stock, storage, potential, eff))

        for key in _RES:
            if prev_eff[key] > 0 and eff[key] == 0 and int(storage.get(key) or 0) > 0 and stock[key] >= storage[key]:
                events.append({
                    "t": cursor,
                    "h": round((cursor - moment) / 3600.0, 6),
                    "kind": "cap",
                    "resource": key,
                })

        if not _still_growing(stock, storage, eff) or cursor >= horizon - 1e-6:
            break

    return _planet_payload(planet, moment, points, events, potential, storage)


def _planet_payload(
    planet: Planet,
    moment: float,
    points: list[dict[str, Any]],
    events: list[dict[str, Any]],
    potential: dict[str, int],
    storage: dict[str, int],
) -> dict[str, Any]:
    start = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    return {
        "planet_id": planet.id,
        "name": planet.name,
        "coords": _coords(planet),
        "from": moment,
        "temperature_max": planet.temperature_max,
        "hourly": potential,
        "effective": _effective(start, storage, potential),
        "storage": storage,
        "points": points,
        "events": events,
        "locks": axis_lock_until(planet, moment),
    }


def project_account(account: Account, now: float | None = None) -> dict[str, Any]:
    """Wszystkie planety + suma globalna (effective 0 na pełnych planetach)."""
    moment = time.time() if now is None else float(now)
    account.advance(moment)

    planets: dict[str, dict[str, Any]] = {}
    for planet in account.planets.values():
        planets[planet.id] = project_planet(planet, moment)

    global_points = _project_global(account, moment)
    return {
        "from": moment,
        "planets": planets,
        "global": global_points,
    }


def _project_global(account: Account, now: float) -> dict[str, Any]:
    """Wspólna oś: suma kupek i suma effective; piki flot z wszystkich planet."""
    states: list[dict[str, Any]] = []
    all_drops: list[tuple[float, int, dict[str, Any]]] = []

    for index, planet in enumerate(account.planets.values()):
        potential = _potential(planet)
        storage = {
            "metal": int(planet.storage.get("metal") or 0),
            "crystal": int(planet.storage.get("crystal") or 0),
            "deuterium": int(planet.storage.get("deuterium") or 0),
        }
        stock = {
            "metal": int(planet.metal),
            "crystal": int(planet.crystal),
            "deuterium": int(planet.deuterium),
        }
        states.append({
            "planet_id": planet.id,
            "name": planet.name,
            "potential": potential,
            "storage": storage,
            "stock": stock,
            "eff": _effective(stock, storage, potential),
        })
        for row in _planet_drops(planet, now):
            all_drops.append((float(row["at"]), index, row))

    all_drops.sort(key=lambda item: item[0])
    events: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []

    def sum_stock() -> dict[str, int]:
        out = {key: 0 for key in _RES}
        for state in states:
            for key in _RES:
                out[key] += state["stock"][key]
        return out

    def sum_eff() -> dict[str, int]:
        out = {key: 0 for key in _RES}
        for state in states:
            for key in _RES:
                out[key] += state["eff"][key]
        return out

    def sum_cap() -> dict[str, int]:
        out = {key: 0 for key in _RES}
        for state in states:
            for key in _RES:
                out[key] += state["storage"][key]
        return out

    def sum_potential() -> dict[str, int]:
        out = {key: 0 for key in _RES}
        for state in states:
            for key in _RES:
                out[key] += state["potential"][key]
        return out

    def any_growing() -> bool:
        return any(_still_growing(state["stock"], state["storage"], state["eff"]) for state in states)

    cursor = now
    stock_sum = sum_stock()
    eff_sum = sum_eff()
    cap_sum = sum_cap()
    pot_sum = sum_potential()
    points.append(_point(now, cursor, stock_sum, cap_sum, pot_sum, eff_sum))
    horizon = now + _OPEN_HORIZON_S

    if not any_growing() and not all_drops:
        cursor = now + 6 * 3600
        points.append(_point(now, cursor, stock_sum, cap_sum, pot_sum, eff_sum))
        return {
            "planet_id": "__all__",
            "name": "Razem",
            "coords": "",
            "from": now,
            "temperature_max": None,
            "hourly": pot_sum,
            "effective": eff_sum,
            "storage": cap_sum,
            "points": points,
            "events": events,
        }

    drop_i = 0
    for _ in range(50_000):
        future_drop = all_drops[drop_i] if drop_i < len(all_drops) else None
        while future_drop is not None and future_drop[0] <= cursor + 1e-6:
            drop_i += 1
            future_drop = all_drops[drop_i] if drop_i < len(all_drops) else None

        if not any_growing() or cursor >= horizon - 1e-6:
            break

        fill_at: float | None = None
        for state in states:
            hit = _next_fill_at(cursor, state["stock"], state["storage"], state["eff"])
            if hit is None:
                continue
            if fill_at is None or hit < fill_at:
                fill_at = hit

        drop_at = future_drop[0] if future_drop is not None else None
        if fill_at is None and drop_at is None:
            next_t = horizon
        elif fill_at is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = fill_at
        else:
            next_t = min(fill_at, drop_at)
        if next_t is None or next_t <= cursor + 1e-9:
            break
        if next_t > horizon:
            next_t = horizon

        step = next_t - cursor
        for state in states:
            _grow(state["stock"], state["storage"], state["eff"], step)
            state["eff"] = _effective(state["stock"], state["storage"], state["potential"])
        cursor = next_t
        # Najpierw sam przyrost produkcji w tej chwili.
        points.append(_point(now, cursor, sum_stock(), cap_sum, pot_sum, sum_eff()))

        landed = False
        while drop_i < len(all_drops) and abs(all_drops[drop_i][0] - cursor) <= 0.51:
            _, index, row = all_drops[drop_i]
            _apply_drop(states[index]["stock"], row)
            states[index]["eff"] = _effective(
                states[index]["stock"],
                states[index]["storage"],
                states[index]["potential"],
            )
            events.append({
                "t": cursor,
                "h": round((cursor - now) / 3600.0, 6),
                "kind": "fleet",
                "metal": row["metal"],
                "crystal": row["crystal"],
                "deuterium": row["deuterium"],
                "label": row["label"],
                "planet_id": states[index]["planet_id"],
                "name": states[index]["name"],
            })
            drop_i += 1
            landed = True

        if landed:
            # Drugi punkt = pionowy pik cargo (ta sama chwila + 1 ms).
            points.append(_point(now, cursor + 0.001, sum_stock(), cap_sum, pot_sum, sum_eff()))

        if not any_growing() or cursor >= horizon - 1e-6:
            break

    return {
        "planet_id": "__all__",
        "name": "Razem",
        "coords": "",
        "from": now,
        "temperature_max": None,
        "hourly": pot_sum,
        "effective": sum_eff(),
        "storage": cap_sum,
        "points": points,
        "events": events,
    }
