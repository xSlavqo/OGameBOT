"""Projekcja surowców w czasie: produkcja + limity magazynu + piki z flot."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.account.model import Account, Planet

_RES = ("metal", "crystal", "deuterium")


def _potential(planet: Planet) -> dict[str, int]:
    if planet.hourly:
        return {key: int(planet.hourly.get(key) or 0) for key in _RES}
    seen = planet.production_game or {}
    return {key: int(seen.get(key) or 0) for key in _RES}


def _effective(stock: dict[str, int], storage: dict[str, int], potential: dict[str, int]) -> dict[str, int]:
    """Pełny magazyn (albo nadmiar z transportu) → 0/h; potencjał zostaje osobno."""
    return {
        key: 0 if stock[key] >= storage[key] else int(potential[key] or 0)
        for key in _RES
    }


def _filled(stock: dict[str, int], storage: dict[str, int]) -> bool:
    return all(stock[key] >= storage[key] for key in _RES)


def _any_capped(stock: dict[str, int], storage: dict[str, int]) -> bool:
    """Pierwszy pełny magazyn — tu kończymy oś surowców planety."""
    return any(
        int(storage.get(key) or 0) > 0 and stock[key] >= storage[key]
        for key in _RES
    )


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
        if eff[key] <= 0 or stock[key] >= storage[key]:
            continue
        room = storage[key] - stock[key]
        add = eff[key] * step / 3600.0
        # Epsilon: float przy dokładnym „time-to-cap” zostawia 19999.999 → pętla w miejscu.
        if add >= room - 1e-6:
            stock[key] = storage[key]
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
        if stock[key] >= storage[key] or eff[key] <= 0:
            continue
        need = storage[key] - stock[key]
        hit = cursor + need / eff[key] * 3600.0
        if soon is None or hit < soon:
            soon = hit
    return soon


def _planet_drops(planet: Planet, now: float) -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import incoming_transports
    except Exception:
        return []
    rows = incoming_transports(_coords(planet), after=now)
    out: list[dict[str, Any]] = []
    for row in rows:
        out.append({
            "at": float(row["at"]),
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
            "label": str(row.get("label") or "Flota"),
        })
    return out


def project_planet(planet: Planet, now: float | None = None) -> dict[str, Any]:
    """Oś jednej planety od `now` do pierwszego pełnego magazynu (+ piki flot po drodze)."""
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

    if _any_capped(stock, storage) and not drops:
        # już coś pełne — krótka płaska kreska, żeby wykres miał oś
        cursor = moment + 6 * 3600
        points.append(_point(moment, cursor, stock, storage, potential, eff))
        return _planet_payload(planet, moment, points, events, potential, storage)

    for _ in range(20_000):
        future = [row for row in drops if row["at"] > cursor + 1e-6]
        if _any_capped(stock, storage):
            break

        fill_at = _next_fill_at(cursor, stock, storage, eff)
        drop_at = future[0]["at"] if future else None

        if fill_at is None and drop_at is None:
            break
        if fill_at is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = fill_at
        else:
            next_t = min(fill_at, drop_at)
        if next_t is None or next_t <= cursor + 1e-9:
            break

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
            if prev_eff[key] > 0 and eff[key] == 0 and stock[key] >= storage[key]:
                events.append({
                    "t": cursor,
                    "h": round((cursor - moment) / 3600.0, 6),
                    "kind": "cap",
                    "resource": key,
                })

        if _any_capped(stock, storage):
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

    def any_capped() -> bool:
        return any(_any_capped(state["stock"], state["storage"]) for state in states)

    cursor = now
    stock_sum = sum_stock()
    eff_sum = sum_eff()
    cap_sum = sum_cap()
    pot_sum = sum_potential()
    points.append(_point(now, cursor, stock_sum, cap_sum, pot_sum, eff_sum))

    if any_capped() and not all_drops:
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

        if any_capped():
            break

        fill_at: float | None = None
        for state in states:
            if _any_capped(state["stock"], state["storage"]):
                continue
            hit = _next_fill_at(cursor, state["stock"], state["storage"], state["eff"])
            if hit is None:
                continue
            if fill_at is None or hit < fill_at:
                fill_at = hit

        drop_at = future_drop[0] if future_drop is not None else None
        if fill_at is None and drop_at is None:
            break
        if fill_at is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = fill_at
        else:
            next_t = min(fill_at, drop_at)
        if next_t is None or next_t <= cursor + 1e-9:
            break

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

        if any_capped():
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
