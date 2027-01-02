"""
ROI eko — sam schemat z poziomów (bez kupki / osi / kolejki).

Kopalnie: cel produkcji 3:2:1 (M:K:D w jednostkach /h) — największa dziura.
Roboty: cel min(10, max kopalń − 10), doganianie pod rząd.
Nanity: spłata albo twardo, gdy czas następnej kopalni > próg (minuty, konto).
hours (metal_eq) tylko w opisie i przy remisie dziury.
metal_eq: handel 3:2:1 → M + 1,5·K + 3·D (koszt / energia / fabryki).
Planeta woła best_scheme(...); fuzja pomijana.
"""

from __future__ import annotations

import math
from typing import Any

from backend.bot.game.calc.costs import level_cost, unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.production import (
    crawler_energy_used,
    crawler_rate,
    energy_production_factor,
    energy_ratio,
    mine_energy,
    planned_hourly,
    satellite_energy,
    solar_energy,
    storage_capacity,
    total_energy_produced,
)

_MINES = (1, 2, 3)
_SOLAR = 4
_ROBOTS = 14
_NANITES = 15
_SHIPYARD = 21
_STORAGE = {22: "metal", 23: "crystal", 24: "deuterium"}
_SAT = 212
_FUSION = 12  # świadomie pomijane
# Gra: stocznia wymaga fabryki robotów lvl 2.
_ROBOTS_FOR_SHIPYARD = 2
# Nanity: roboty 10 + technologia komputerowa 10.
_ROBOTS_FOR_NANITES = 10
_COMPUTER_FOR_NANITES = 10
# Cel robotów: max(kopalń) − 10, nie powyżej 10. Min. 2 daje etap stoczni.
_SCHEME_LIMIT = 10
# Nanity twardo, gdy czas następnej kopalni (s) > ten próg (min). 0 = tylko spłata.
_NANITE_ECO_MIN_DEFAULT = 300
_RES = ("metal", "crystal", "deuterium")
# Cel eko w jednostkach /h: metal : kryształ : deuter = 3 : 2 : 1.
_RATIO_SHARE = (0.5, 1.0 / 3.0, 1.0 / 6.0)
_MINE_PL = {1: "metalu", 2: "kryształu", 3: "deuteru"}
# Poniżej tego % pojemności kupka jest „bezpieczna” przy czekaniu / budowie eko.
_SAFE_FILL = 0.95
# Cap magazynu ≥ tyle godzin produkcji tej planety (potencjał /h).
_STORAGE_HOURS = 24.0
_STORAGE_NAME = {22: "metalu", 23: "kryształu", 24: "deuteru"}
_STORAGE_BY_RES = {"metal": 22, "crystal": 23, "deuterium": 24}


def metal_eq(metal: float = 0, crystal: float = 0, deuterium: float = 0) -> float:
    """Przelicznik handlu 3:2:1 na metal."""
    return float(metal) + 1.5 * float(crystal) + 3.0 * float(deuterium)


def metal_eq_cost(cost: dict[str, Any] | None) -> float:
    cost = cost or {}
    return metal_eq(cost.get("metal") or 0, cost.get("crystal") or 0, cost.get("deuterium") or 0)


def _level(levels: dict[Any, Any], item_id: int) -> int:
    return int(levels.get(item_id, levels.get(str(item_id), 0)) or 0)


def _energy_factor(
    *,
    collector: bool = False,
    engineer: bool = True,
    staff: bool = True,
    alliance_merchant: bool = False,
) -> float:
    return energy_production_factor(
        collector=collector,
        engineer=engineer,
        commanding_staff=staff,
        alliance_merchant=alliance_merchant,
    )


def _produced(
    levels: dict[Any, Any],
    sats: int,
    tmax: int,
    *,
    energy_tech: int = 0,
    factor: float = 1.0,
) -> int:
    return total_energy_produced(
        solar=_level(levels, _SOLAR),
        fusion=0,  # fuzja wyłączona z ROI
        energy_tech=energy_tech,
        sats=sats,
        tmax=tmax,
        factor=factor,
    )


def _used(levels: dict[Any, Any], crawlers: int = 0) -> int:
    used = sum(mine_energy(mine, _level(levels, mine)) for mine in _MINES)
    used += crawler_energy_used(crawlers, _level(levels, 1), _level(levels, 2), _level(levels, 3))
    return used


def _hourly(
    levels: dict[Any, Any],
    sats: int,
    *,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int = 0,
    energy_tech: int = 0,
    crawlers: int = 0,
    geologist: bool = True,
    staff: bool = False,
    collector: bool = False,
    engineer: bool = True,
    alliance_merchant: bool = False,
    item_boosts: tuple[float, float, float] = (0.0, 0.0, 0.0),
    lifeform: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> list[int]:
    factor = _energy_factor(
        collector=collector, engineer=engineer, staff=staff, alliance_merchant=alliance_merchant
    )
    ratio = energy_ratio(_produced(levels, sats, tmax, energy_tech=energy_tech, factor=factor), _used(levels, crawlers))
    crawler = crawler_rate(crawlers, _level(levels, 1), _level(levels, 2), _level(levels, 3), geologist=geologist)
    return planned_hourly(
        levels,
        speed,
        tmax,
        slot,
        plasma,
        energy=ratio,
        geologist=geologist,
        staff=staff,
        collector=collector,
        crawler=crawler,
        item_boosts=item_boosts,
        lifeform=lifeform,
    )


def _hourly_eq(parts: list[int]) -> float:
    return metal_eq(parts[0], parts[1], parts[2])


def _ratio_deficits(parts: list[int]) -> tuple[float, float, float]:
    """Cel 3:2:1 minus bieżąca produkcja (dodatnie = dziura)."""
    metal = float(parts[0])
    crystal = float(parts[1])
    deuterium = float(parts[2])
    total = metal + crystal + deuterium
    if total <= 0:
        return (0.5, 1.0 / 3.0, 1.0 / 6.0)
    return (
        _RATIO_SHARE[0] * total - metal,
        _RATIO_SHARE[1] * total - crystal,
        _RATIO_SHARE[2] * total - deuterium,
    )


def energy_unit_cost_solar(levels: dict[Any, Any], *, factor: float = 1.0) -> float | None:
    """metal_eq następnego słońca / Δ energii. Brak przyrostu → None."""
    solar = _level(levels, _SOLAR)
    before = solar_energy(solar)
    after = solar_energy(solar + 1)
    raw = after - before
    if factor > 0 and abs(factor - 1.0) >= 1e-12:
        delta = math.floor(after * factor + 1e-9) - math.floor(before * factor + 1e-9)
    else:
        delta = raw
    if delta <= 0:
        return None
    cost = level_cost(_SOLAR, solar + 1)
    return metal_eq_cost(cost) / delta


def energy_unit_cost_sat(tmax: int, *, factor: float = 1.0) -> float | None:
    """metal_eq jednego satelity / energia satelity."""
    raw = satellite_energy(tmax)
    if factor > 0 and abs(factor - 1.0) >= 1e-12:
        per = math.floor(raw * factor + 1e-9)
    else:
        per = raw
    if per <= 0:
        return None
    return metal_eq_cost(unit_cost(_SAT, 1)) / per


def sats_beat_solar(
    levels: dict[Any, Any],
    tmax: int,
    *,
    collector: bool = False,
    engineer: bool = True,
    staff: bool = True,
    alliance_merchant: bool = False,
) -> bool:
    """True gdy 1 energia z satelity jest tańsza niż z następnego lvl słońca."""
    factor = _energy_factor(
        collector=collector, engineer=engineer, staff=staff, alliance_merchant=alliance_merchant
    )
    solar = energy_unit_cost_solar(levels, factor=factor)
    sat = energy_unit_cost_sat(tmax, factor=factor)
    if sat is None:
        return False
    if solar is None:
        return True
    return sat < solar


def _pending_costs_deut(pending: list[dict[str, Any]]) -> bool:
    return any(int(step.get("deuterium") or 0) > 0 for step in pending)


def eco_stage(
    levels: dict[Any, Any],
    sats: int,
    tmax: int,
    **energy_opts: Any,
) -> int:
    """1 słońce / 2 odblokowanie stoczni (roboty 2 + stocznia 1) / 3 deuter / 4 eko+sat."""
    if not sats_beat_solar(levels, tmax, **energy_opts):
        return 1
    if _level(levels, _ROBOTS) < _ROBOTS_FOR_SHIPYARD or _level(levels, _SHIPYARD) < 1:
        return 2
    if _level(levels, 3) < 1:
        return 3
    return 4


def _copy_levels(levels: dict[Any, Any]) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in levels.items():
        try:
            out[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    return out


def _building_step(
    item_id: int,
    from_level: int,
    to_level: int,
    *,
    robotics: int,
    nanite: int,
    speed: float,
) -> dict[str, Any]:
    info = upgrade(item_id, from_level, to_level, robotics=robotics, nanite=nanite, speed=speed)
    return {
        "item_id": item_id,
        "kind": "building",
        "from_level": from_level,
        "to_level": to_level,
        "quantity": 1,
        "metal": int(info["metal"]),
        "crystal": int(info["crystal"]),
        "deuterium": int(info["deuterium"]),
        "seconds": int(info["seconds"]),
        "cost_eq": metal_eq_cost(info),
    }


def _sat_step(quantity: int, *, shipyard: int, nanite: int, speed: float) -> dict[str, Any]:
    qty = max(1, int(quantity))
    cost = unit_cost(_SAT, qty)
    return {
        "item_id": _SAT,
        "kind": "ship",
        "from_level": 0,
        "to_level": 0,
        "quantity": qty,
        "metal": int(cost["metal"]),
        "crystal": int(cost["crystal"]),
        "deuterium": int(cost["deuterium"]),
        "seconds": unit_time_s(_SAT, qty, shipyard=shipyard, nanite=nanite, speed=speed),
        "cost_eq": metal_eq_cost(cost),
    }


def _energy_cover_steps(
    levels: dict[int, int],
    sats: int,
    need_used: int,
    tmax: int,
    *,
    prefer_sats: bool,
    energy_tech: int,
    factor: float,
    robotics: int,
    nanite: int,
    shipyard: int,
    speed: float,
) -> tuple[list[dict[str, Any]], dict[int, int], int]:
    """Dokłada słońce albo satelity, aż produced >= need_used. Zwraca steps, levels, sats."""
    steps: list[dict[str, Any]] = []
    levels = dict(levels)
    sats = int(sats)
    produced = _produced(levels, sats, tmax, energy_tech=energy_tech, factor=factor)
    while produced < need_used:
        if prefer_sats and shipyard >= 1:
            raw = satellite_energy(tmax)
            per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else raw
            per = max(1, int(per))
            deficit = need_used - produced
            qty = max(1, math.ceil(deficit / per))
            step = _sat_step(qty, shipyard=shipyard, nanite=nanite, speed=speed)
            step["why"] = "energia pod kopalnię — satelity tańsze od słońca"
            steps.append(step)
            sats += qty
        else:
            solar = levels.get(_SOLAR, 0)
            step = _building_step(_SOLAR, solar, solar + 1, robotics=robotics, nanite=nanite, speed=speed)
            step["why"] = "energia pod kopalnię — elektrownia słoneczna"
            steps.append(step)
            levels[_SOLAR] = solar + 1
        produced = _produced(levels, sats, tmax, energy_tech=energy_tech, factor=factor)
        if len(steps) > 40:
            break
    return steps, levels, sats


def upgrade_roi(
    levels: dict[Any, Any],
    item_id: int,
    *,
    sats: int = 0,
    speed: float = 1.0,
    tmax: int = 0,
    slot: int = 8,
    plasma: int = 0,
    energy_tech: int = 0,
    crawlers: int = 0,
    geologist: bool = True,
    staff: bool = False,
    collector: bool = False,
    engineer: bool = True,
    alliance_merchant: bool = False,
    item_boosts: tuple[float, float, float] = (0.0, 0.0, 0.0),
    lifeform: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> dict[str, Any] | None:
    """
    ROI jednego upgrade'u (z domknięciem energii przed kopalnią).

    steps: najpierw źródła energii, potem właściwy budynek.
    hours = cost_eq / gain_eq_per_h (niższy = lepszy). Brak przyrostu → None.
    """
    if item_id == _FUSION:
        return None
    levels0 = _copy_levels(levels)
    sats0 = int(sats)
    factor = _energy_factor(
        collector=collector, engineer=engineer, staff=staff, alliance_merchant=alliance_merchant
    )
    robotics = levels0.get(_ROBOTS, 0)
    nanite = levels0.get(_NANITES, 0)
    shipyard = levels0.get(_SHIPYARD, 0)
    prefer_sats = sats_beat_solar(
        levels0,
        tmax,
        collector=collector,
        engineer=engineer,
        staff=staff,
        alliance_merchant=alliance_merchant,
    ) and shipyard >= 1

    before = _hourly(
        levels0,
        sats0,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
    )
    before_eq = _hourly_eq(before)

    levels1 = dict(levels0)
    sats1 = sats0
    steps: list[dict[str, Any]] = []

    if item_id in _MINES:
        # Najpierw energia na zużycie po +1 kopalni, potem kopalnia.
        trial = dict(levels0)
        trial[item_id] = trial.get(item_id, 0) + 1
        need_used = _used(trial, crawlers)
        energy_steps, levels1, sats1 = _energy_cover_steps(
            levels1,
            sats1,
            need_used,
            tmax,
            prefer_sats=prefer_sats,
            energy_tech=energy_tech,
            factor=factor,
            robotics=robotics,
            nanite=nanite,
            shipyard=shipyard,
            speed=speed,
        )
        steps.extend(energy_steps)
        from_level = levels1.get(item_id, 0)
        # poziomy mogły nie ruszyć item_id w energy_steps
        from_level = levels0.get(item_id, 0)
        mine_step = _building_step(
            item_id, from_level, from_level + 1, robotics=robotics, nanite=nanite, speed=speed
        )
        mine_step["why"] = "kopalnia — cel 3:2:1"
        steps.append(mine_step)
        levels1[item_id] = from_level + 1
    elif item_id == _SAT:
        step = _sat_step(1, shipyard=max(1, shipyard), nanite=nanite, speed=speed)
        step["why"] = "najlepsze ROI energii (satelita)"
        steps.append(step)
        sats1 += 1
    else:
        from_level = levels0.get(item_id, 0)
        step = _building_step(
            item_id, from_level, from_level + 1, robotics=robotics, nanite=nanite, speed=speed
        )
        if item_id == _SOLAR:
            step["why"] = "najlepsze ROI energii (słońce)"
        else:
            step["why"] = "najlepsze ROI eko"
        steps.append(step)
        levels1[item_id] = from_level + 1

    after = _hourly(
        levels1,
        sats1,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
    )
    after_eq = _hourly_eq(after)
    gain = after_eq - before_eq
    cost_eq = sum(float(step["cost_eq"]) for step in steps)
    if gain <= 1e-9:
        # odblokowania (roboty/stocznia) albo magazyn — bez przyrostu eko; hours = inf, ale stage 2 i tak bierze je osobno
        hours = float("inf")
    else:
        hours = cost_eq / gain

    return {
        "item_id": item_id,
        "cost_eq": cost_eq,
        "gain_eq_per_h": gain,
        "hours": hours,
        "steps": steps,
        "levels_after": levels1,
        "sats_after": sats1,
    }


def _caps_from_levels(levels: dict[int, int]) -> dict[str, int]:
    return {
        "metal": storage_capacity(levels.get(22, 0)),
        "crystal": storage_capacity(levels.get(23, 0)),
        "deuterium": storage_capacity(levels.get(24, 0)),
    }


def storage_hours_short(
    caps: dict[str, int],
    potential: dict[str, int],
    *,
    hours: float = _STORAGE_HOURS,
) -> list[int]:
    """Id magazynów, których cap < `hours` produkcji /h tej planety."""
    need: list[int] = []
    span = max(0.0, float(hours))
    for item_id, key in _STORAGE.items():
        rate = float(potential.get(key) or 0)
        if rate <= 1e-9:
            continue
        cap = float(caps.get(key) or 0)
        if cap + 1e-6 < rate * span:
            need.append(item_id)
    return need


def _wait_to_afford_s(
    stock: dict[str, int],
    potential: dict[str, int],
    cost: dict[str, int],
) -> float:
    """Sekundy do zebrania kosztu przy stałej produkcji /h (bez dolotów)."""
    wait = 0.0
    for key in _RES:
        need = int(cost.get(key) or 0)
        have = int(stock.get(key) or 0)
        if have >= need:
            continue
        rate = float(potential.get(key) or 0)
        if rate <= 1e-9:
            return float("inf")
        wait = max(wait, (need - have) / rate * 3600.0)
    return wait


def _overflow_res_in_window(
    stock: dict[str, int],
    potential: dict[str, int],
    caps: dict[str, int],
    cost: dict[str, int],
    wait_s: float,
    build_s: float,
    *,
    fill: float = _SAFE_FILL,
) -> str | None:
    """
    Który surowiec przekroczy fill*cap w oknie: czekanie na koszt + budowa.
    None = w tym oknie bezpiecznie.
    Samo „kupka już ≥ 95%” nie wystarczy: przy wait=0 najpierw spada koszt.
    Czekanie > 0 przy kupce już ≥ 95% = overflow (siedzimy przy capie).
    """
    sim = {key: float(stock.get(key) or 0) for key in _RES}
    if wait_s == float("inf"):
        return None
    wait_s = max(0.0, float(wait_s))
    build_s = max(0.0, float(build_s))

    def _crosses(during_s: float) -> str | None:
        if during_s <= 1e-9:
            return None
        for key in _RES:
            cap = float(caps.get(key) or 0)
            if cap <= 0:
                continue
            safe = fill * cap
            rate_s = float(potential.get(key) or 0) / 3600.0
            now = sim[key]
            if now >= safe - 1e-6:
                return key
            if rate_s > 0 and now + rate_s * during_s > safe + 1e-6:
                return key
        return None

    hit = _crosses(wait_s)
    if hit:
        return hit
    for key in _RES:
        cap = float(caps.get(key) or 0)
        rate_s = float(potential.get(key) or 0) / 3600.0
        sim[key] = sim[key] + rate_s * wait_s
        if cap > 0:
            sim[key] = min(sim[key], cap)
    for key in _RES:
        sim[key] = max(0.0, sim[key] - int(cost.get(key) or 0))
    return _crosses(build_s)


# Kopalnie / elektrownie — po complete tempo na osi (następne eko widzi stromiej).
_PROD_LEVEL_IDS = {1, 2, 3, 4, 12}


def _storage_step(
    item_id: int,
    state: dict[int, int],
    *,
    robotics: int,
    nanite: int,
    speed: float,
    why: str,
) -> dict[str, Any]:
    from_level = int(state.get(item_id, 0))
    info = upgrade(item_id, from_level, from_level + 1, robotics=robotics, nanite=nanite, speed=speed)
    row = {
        "item_id": item_id,
        "kind": "building",
        "from_level": from_level,
        "to_level": from_level + 1,
        "quantity": 1,
        "metal": int(info["metal"]),
        "crystal": int(info["crystal"]),
        "deuterium": int(info["deuterium"]),
        "seconds": int(info["seconds"]),
        "cost_eq": metal_eq_cost(info),
        "_storage_inject": True,
        "why": why,
    }
    if "capacity_from" in info:
        row["capacity_from"] = int(info["capacity_from"])
        row["capacity_to"] = int(info["capacity_to"])
    return row


def _apply_step_to_stock(
    stock: dict[str, int],
    potential: dict[str, int],
    caps: dict[str, int],
    cost: dict[str, int],
    duration_s: float,
) -> None:
    """Po decyzji: czekanie → drop kosztu → wzrost w trakcie budowy.
    `caps` = pojemność aż do complete (nowy mag dopiero po tej funkcji)."""
    wait = _wait_to_afford_s(stock, potential, cost)
    if wait == float("inf"):
        wait = 0.0
    for key in _RES:
        rate_s = float(potential.get(key) or 0) / 3600.0
        cap = int(caps.get(key) or 0)
        grown = int(stock.get(key) or 0) + rate_s * wait
        stock[key] = int(min(cap, grown)) if cap > 0 else int(grown)
    for key in _RES:
        stock[key] = max(0, int(stock[key]) - int(cost.get(key) or 0))
    for key in _RES:
        rate_s = float(potential.get(key) or 0) / 3600.0
        cap = int(caps.get(key) or 0)
        grown = int(stock.get(key) or 0) + rate_s * max(0.0, duration_s)
        stock[key] = int(min(cap, grown)) if cap > 0 else int(grown)


def enrich_scheme_storage(
    steps: list[dict[str, Any]],
    levels: dict[Any, Any],
    *,
    robotics: int = 0,
    nanite: int = 0,
    speed: float = 1.0,
    stock: dict[str, int] | None = None,
    potential: dict[str, int] | None = None,
    safe_fill: float = _SAFE_FILL,
    caps_of=None,
    potential_of=None,
) -> list[dict[str, Any]]:
    """
    Na każdy slot: ROI eko → mag gdy cap < 24 h produkcji
    albo okno wait+budowa przepełni cap.

    Mag: sim do complete przy STARYM capie, potem większy cap i znowu to eko.
    """
    state = _copy_levels(levels)
    sim_stock = (
        {key: int(stock.get(key) or 0) for key in _RES} if stock is not None else None
    )
    pot = {
        "metal": int((potential or {}).get("metal") or 0),
        "crystal": int((potential or {}).get("crystal") or 0),
        "deuterium": int((potential or {}).get("deuterium") or 0),
    }
    out: list[dict[str, Any]] = []
    pct = int(round(safe_fill * 100))

    def caps(state_levels: dict[Any, Any]) -> dict[str, int]:
        if caps_of is not None:
            return caps_of(state_levels)
        return _caps_from_levels(state_levels)

    def refresh_pot() -> None:
        nonlocal pot
        if potential_of is None:
            return
        fresh = potential_of(state) or {}
        pot = {
            "metal": int(fresh.get("metal") or 0),
            "crystal": int(fresh.get("crystal") or 0),
            "deuterium": int(fresh.get("deuterium") or 0),
        }

    def append_storage(item_id: int, why: str) -> None:
        inj = _storage_step(
            item_id,
            state,
            robotics=int(state.get(_ROBOTS, robotics)),
            nanite=int(state.get(_NANITES, nanite)),
            speed=speed,
            why=why,
        )
        out.append(inj)
        cap_during = caps(state)
        if sim_stock is not None:
            inj_cost = {
                "metal": int(inj["metal"]),
                "crystal": int(inj["crystal"]),
                "deuterium": int(inj["deuterium"]),
            }
            _apply_step_to_stock(
                sim_stock, pot, cap_during, inj_cost, float(inj["seconds"])
            )
        state[item_id] = int(inj["to_level"])

    for step in steps:
        if step.get("_storage_inject"):
            # już wstawiony — przepisz i zaktualizuj stan
            row = dict(step)
            out.append(row)
            tid = int(row["item_id"])
            cap_during = caps(state)
            if sim_stock is not None:
                cost_s = {
                    "metal": int(row.get("metal") or 0),
                    "crystal": int(row.get("crystal") or 0),
                    "deuterium": int(row.get("deuterium") or 0),
                }
                _apply_step_to_stock(
                    sim_stock, pot, cap_during, cost_s, float(row.get("seconds") or 1)
                )
            state[tid] = int(row.get("to_level") or state.get(tid, 0) + 1)
            continue

        cost = {
            "metal": int(step.get("metal") or 0),
            "crystal": int(step.get("crystal") or 0),
            "deuterium": int(step.get("deuterium") or 0),
        }
        duration = max(1.0, float(step.get("seconds") or 1))

        # Pętla bez limitu produktowego — tylko bezpiecznik anty-hang.
        guard = 0
        while guard < 200:
            guard += 1
            cap_now = caps(state)

            # (0) cap ≥ 24 h produkcji tej planety
            hours_short = storage_hours_short(cap_now, pot)
            if hours_short:
                item_id = hours_short[0]
                append_storage(
                    item_id,
                    f"magazyn {_STORAGE_NAME[item_id]} — cap < {int(_STORAGE_HOURS)} h produkcji",
                )
                continue

            # (1) overflow w oknie eko / energii
            if sim_stock is not None:
                wait = _wait_to_afford_s(sim_stock, pot, cost)
                hit = _overflow_res_in_window(
                    sim_stock, pot, cap_now, cost, wait, duration, fill=safe_fill
                )
                if hit is not None:
                    item_id = _STORAGE_BY_RES[hit]
                    append_storage(
                        item_id,
                        f"magazyn {_STORAGE_NAME[item_id]} — "
                        f"bez niego przepełnienie (>{pct}%) przy eko/energii",
                    )
                    continue

            break

        # Przelicz czas kroku z robotów/nanitów już w schemacie (state).
        row = dict(step)
        if str(row.get("kind") or "building") != "ship":
            tid = int(row.get("item_id") or 0)
            from_level = int(row.get("from_level") or state.get(tid, 0))
            to_level = int(row.get("to_level") or from_level + 1)
            fresh = _building_step(
                tid,
                from_level,
                to_level,
                robotics=int(state.get(_ROBOTS, robotics)),
                nanite=int(state.get(_NANITES, nanite)),
                speed=speed,
            )
            row["seconds"] = int(fresh["seconds"])
            duration = max(1.0, float(row["seconds"]))
        out.append(row)
        if sim_stock is not None:
            _apply_step_to_stock(sim_stock, pot, caps(state), cost, duration)
        if step.get("kind") == "ship":
            continue
        item_id = int(step["item_id"])
        state[item_id] = int(step.get("to_level") or state.get(item_id, 0) + 1)
        # Po kopalni / elektrowni tempo jak na wykresie (stromiej).
        if item_id in _PROD_LEVEL_IDS:
            refresh_pot()

    guard = 0
    while guard < 200:
        guard += 1
        short = storage_hours_short(caps(state), pot)
        if not short:
            break
        item_id = short[0]
        append_storage(
            item_id,
            f"magazyn {_STORAGE_NAME[item_id]} — cap < {int(_STORAGE_HOURS)} h produkcji",
        )
    return out


def _stage_candidates(stage: int, levels: dict[int, int]) -> list[int]:
    if stage == 1:
        return [1, 2, _SOLAR]
    if stage == 2:
        # Najpierw roboty do 2 (wymóg gry), dopiero potem stocznia 1.
        if levels.get(_ROBOTS, 0) < _ROBOTS_FOR_SHIPYARD:
            return [_ROBOTS]
        if levels.get(_SHIPYARD, 0) < 1:
            return [_SHIPYARD]
        return []
    # 3 i 4: trzy kopalnie; energia domykana w upgrade_roi satelitami
    return [1, 2, 3]


def _pack_seconds(row: dict[str, Any] | None) -> float:
    if not row:
        return 0.0
    return float(sum(int(step.get("seconds") or 0) for step in (row.get("steps") or [])))


def clamp_nanite_eco_min_m(value: Any, default: int = _NANITE_ECO_MIN_DEFAULT) -> int:
    """Próg w minutach: 0…7 dni. 0 = wyłącz twardą regułę."""
    try:
        minutes = int(float(value))
    except (TypeError, ValueError):
        minutes = int(default)
    return max(0, min(7 * 24 * 60, minutes))


def clamp_eco_roi_max_days(value: Any, default: int = 60) -> int:
    """Sufit zwrotu kopalń w dniach: 0…3650."""
    try:
        days = int(float(value))
    except (TypeError, ValueError):
        days = int(default)
    return max(0, min(3650, days))


def roi_days(hours: float) -> float:
    """Godziny ROI → dni zwrotu."""
    if hours == float("inf"):
        return float("inf")
    return float(hours) / 24.0


def mine_over_roi_cap(hours: float, max_days: int | None) -> bool:
    """True gdy zwrot następnego poziomu przekracza sufit. None = bez sufitu."""
    if max_days is None:
        return False
    return roi_days(hours) > float(max_days) + 1e-12


def _eco_building_seconds(mine: dict[str, Any] | None) -> int:
    """Czas samej kopalni w pakiecie (bez satelit)."""
    if not mine:
        return 0
    for step in mine.get("steps") or []:
        if int(step.get("item_id") or 0) in _MINES:
            return int(step.get("seconds") or 0)
    return int(_pack_seconds(mine))


def _best_mine_roi(
    levels: dict[int, int],
    *,
    sats: int,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int,
    energy_tech: int,
    crawlers: int,
    geologist: bool,
    staff: bool,
    collector: bool,
    engineer: bool,
    alliance_merchant: bool,
    item_boosts: tuple[float, float, float],
    lifeform: tuple[float, float, float],
    item_id: int | None = None,
    eco_roi_max_days: int | None = None,
) -> dict[str, Any] | None:
    """Kopalnia z największą dziurą 3:2:1 (albo wskazana) — do schematu i fabryk."""
    hourly_kw = dict(
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
    )
    parts = _hourly(levels, sats, **hourly_kw)
    deficits = _ratio_deficits(parts)
    ids = [int(item_id)] if item_id is not None else list(_MINES)
    rows: list[dict[str, Any]] = []
    for mid in ids:
        row = upgrade_roi(
            levels,
            mid,
            sats=sats,
            **hourly_kw,
        )
        if row is None or row["hours"] == float("inf"):
            continue
        if mine_over_roi_cap(float(row["hours"]), eco_roi_max_days):
            continue
        row = dict(row)
        row["deficit"] = float(deficits[int(mid) - 1])
        rows.append(row)
    if not rows:
        return None
    max_def = max(float(row["deficit"]) for row in rows)
    # Remis dziury (~1 /h) → niższe hours, potem niższe item_id.
    tied = [row for row in rows if float(row["deficit"]) >= max_def - 1.0]
    tied.sort(key=lambda row: (float(row["hours"]), int(row["item_id"])))
    return tied[0]


def _facility_speed_candidate(
    levels: dict[int, int],
    item_id: int,
    *,
    mine: dict[str, Any],
    sats: int,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int,
    energy_tech: int,
    crawlers: int,
    geologist: bool,
    staff: bool,
    collector: bool,
    engineer: bool,
    alliance_merchant: bool,
    item_boosts: tuple[float, float, float],
    lifeform: tuple[float, float, float],
    eco_roi_max_days: int | None = None,
) -> dict[str, Any] | None:
    """
    +1 robotów / nanitów opłaca się, gdy:
      lead_h = (T0 - T_f - T1) / 3600 > 0
      value = lead_h * G >= C_f
    (jedna najbliższa kopalnia startuje wcześniej i pokrywa koszt fabryki).
    """
    robotics = int(levels.get(_ROBOTS, 0))
    nanite = int(levels.get(_NANITES, 0))
    from_level = int(levels.get(item_id, 0))
    fac = _building_step(
        item_id,
        from_level,
        from_level + 1,
        robotics=robotics,
        nanite=nanite,
        speed=speed,
    )
    t_f = float(fac["seconds"])
    c_f = float(fac["cost_eq"])
    if c_f <= 0:
        return None

    trial = dict(levels)
    trial[item_id] = from_level + 1
    after = _best_mine_roi(
        trial,
        sats=sats,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
        item_id=int(mine["item_id"]),
        eco_roi_max_days=eco_roi_max_days,
    )
    if after is None:
        return None

    t0 = _pack_seconds(mine)
    t1 = _pack_seconds(after)
    lead_h = (t0 - t_f - t1) / 3600.0
    if lead_h <= 0:
        return None
    gain = float(mine.get("gain_eq_per_h") or 0)
    if gain <= 1e-9:
        return None
    value = lead_h * gain
    if value + 1e-9 < c_f:
        return None

    if item_id == _ROBOTS:
        fac["why"] = (
            f"fabryka robotów {from_level + 1} — skraca kolejną budowę "
            f"(~{lead_h:.1f} h · {gain:.0f} eq ≥ {c_f:.0f})"
        )
    else:
        fac["why"] = (
            f"fabryka nanitów {from_level + 1} — ×2 tempo budowy "
            f"(~{lead_h:.1f} h · {gain:.0f} eq ≥ {c_f:.0f})"
        )
    return {
        "item_id": item_id,
        "cost_eq": c_f,
        "gain_eq_per_h": 0.0,
        "hours": float("inf"),
        "lead_h": lead_h,
        "value": value,
        "net": value - c_f,
        "steps": [fac],
    }


def _robots_target(levels: dict[int, int]) -> int:
    """min(10, max(0, najwyższa kopalnia − 10))."""
    top = 0
    for mid in _MINES:
        lvl = int(levels.get(mid, 0) or 0)
        if lvl > top:
            top = lvl
    return min(_ROBOTS_FOR_NANITES, max(0, top - 10))


def _robots_catchup(
    levels: dict[int, int],
    *,
    speed: float,
) -> dict[str, Any] | None:
    """+1 robotów, gdy poziom < cel (doganianie pod rząd)."""
    current = int(levels.get(_ROBOTS, 0) or 0)
    target = _robots_target(levels)
    if current >= target:
        return None
    from_level = current
    step = _building_step(
        _ROBOTS,
        from_level,
        from_level + 1,
        robotics=from_level,
        nanite=int(levels.get(_NANITES, 0) or 0),
        speed=speed,
    )
    step["why"] = f"roboty {from_level + 1} — cel {target} (max eko − 10)"
    return {
        "item_id": _ROBOTS,
        "cost_eq": step["cost_eq"],
        "gain_eq_per_h": 0.0,
        "hours": float("inf"),
        "steps": [step],
    }


def _nanite_hard_candidate(
    levels: dict[int, int],
    *,
    speed: float,
    minutes: int,
    eco_s: int,
) -> dict[str, Any] | None:
    """+1 nanitów bez testu spłaty (próg czasu eko)."""
    from_level = int(levels.get(_NANITES, 0) or 0)
    fac = _building_step(
        _NANITES,
        from_level,
        from_level + 1,
        robotics=int(levels.get(_ROBOTS, 0) or 0),
        nanite=from_level,
        speed=speed,
    )
    eco_min = max(1, int(eco_s) // 60)
    fac["why"] = (
        f"fabryka nanitów {from_level + 1} — eko {eco_min} min > {int(minutes)} min"
    )
    return {
        "item_id": _NANITES,
        "cost_eq": fac["cost_eq"],
        "gain_eq_per_h": 0.0,
        "hours": float("inf"),
        "steps": [fac],
    }


def _pick_speed_facility(
    levels: dict[int, int],
    *,
    computer_tech: int,
    nanite_eco_min_m: int = _NANITE_ECO_MIN_DEFAULT,
    sats: int,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int,
    energy_tech: int,
    crawlers: int,
    geologist: bool,
    staff: bool,
    collector: bool,
    engineer: bool,
    alliance_merchant: bool,
    item_boosts: tuple[float, float, float],
    lifeform: tuple[float, float, float],
    eco_roi_max_days: int | None = None,
) -> dict[str, Any] | None:
    """+1 nanitów: twardo gdy eko > próg min, inaczej test spłaty."""
    robots_lvl = int(levels.get(_ROBOTS, 0))
    if robots_lvl < _ROBOTS_FOR_NANITES or int(computer_tech) < _COMPUTER_FOR_NANITES:
        return None
    mine = _best_mine_roi(
        levels,
        sats=sats,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
        eco_roi_max_days=eco_roi_max_days,
    )
    if mine is None:
        return None
    threshold_m = clamp_nanite_eco_min_m(nanite_eco_min_m)
    eco_s = _eco_building_seconds(mine)
    if threshold_m > 0 and eco_s > threshold_m * 60:
        return _nanite_hard_candidate(
            levels, speed=speed, minutes=threshold_m, eco_s=eco_s
        )
    return _facility_speed_candidate(
        levels,
        _NANITES,
        mine=mine,
        sats=sats,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
        eco_roi_max_days=eco_roi_max_days,
    )


def best_scheme(
    levels: dict[Any, Any],
    *,
    sats: int = 0,
    speed: float = 1.0,
    tmax: int = 0,
    slot: int = 8,
    plasma: int = 0,
    energy_tech: int = 0,
    crawlers: int = 0,
    geologist: bool = True,
    staff: bool = False,
    collector: bool = False,
    engineer: bool = True,
    alliance_merchant: bool = False,
    item_boosts: tuple[float, float, float] = (0.0, 0.0, 0.0),
    lifeform: tuple[float, float, float] = (0.0, 0.0, 0.0),
    computer_tech: int = 0,
    nanite_eco_min_m: int = _NANITE_ECO_MIN_DEFAULT,
    eco_roi_max_days: int | None = None,
    limit: int = _SCHEME_LIMIT,
) -> dict[str, Any]:
    """
    Schemat z poziomów eko.

    Kopalnie: największa dziura vs 3:2:1 /h. Energia przed kopalnią.
    Zwraca `steps` oraz `upgrades` (paczki).
    """
    state = _copy_levels(levels)
    sats_n = int(sats)
    energy_opts = dict(
        collector=collector, engineer=engineer, staff=staff, alliance_merchant=alliance_merchant
    )
    upgrades: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    limit = max(1, int(limit))
    roi_kw = dict(
        sats=sats_n,
        speed=speed,
        tmax=tmax,
        slot=slot,
        plasma=plasma,
        energy_tech=energy_tech,
        crawlers=crawlers,
        geologist=geologist,
        staff=staff,
        collector=collector,
        engineer=engineer,
        alliance_merchant=alliance_merchant,
        item_boosts=item_boosts,
        lifeform=lifeform,
    )

    def ensure_deut(pending: list[dict[str, Any]]) -> bool:
        """Przed krokiem z kosztem D: odblokuj ekstraktor (energia + deut 1)."""
        nonlocal sats_n
        if _level(state, 3) >= 1:
            return True
        if not _pending_costs_deut(pending):
            return True
        deut_roi = upgrade_roi(state, 3, **{**roi_kw, "sats": sats_n})
        if deut_roi is not None and mine_over_roi_cap(float(deut_roi["hours"]), eco_roi_max_days):
            return True
        room = limit - len(steps)
        if room < 1:
            return False
        row = upgrade_roi(state, 3, **{**roi_kw, "sats": sats_n})
        pack = list((row or {}).get("steps") or [])[:room]
        if not pack:
            from_l = _level(state, 3)
            pack = [
                _building_step(
                    3,
                    from_l,
                    from_l + 1,
                    robotics=state.get(_ROBOTS, 0),
                    nanite=state.get(_NANITES, 0),
                    speed=speed,
                )
            ]
        for step in pack:
            tid = int(step.get("item_id") or 0)
            if tid == 3:
                step["why"] = "ekstraktor deuteru — odblokowanie (koszt D)"
            elif not step.get("why"):
                step["why"] = "energia pod ekstraktor deuteru"
        upgrades.append({
            "item_id": 3,
            "stage": stage,
            "cost_eq": metal_eq_cost(pack[0]) if pack else 0,
            "gain_eq_per_h": 0.0,
            "hours": float("inf"),
            "steps": pack,
        })
        for step in pack:
            steps.append(step)
            if str(step.get("kind") or "") == "ship":
                sats_n += int(step.get("quantity") or 1)
            else:
                state[int(step["item_id"])] = int(
                    step.get("to_level") or state.get(int(step["item_id"]), 0) + 1
                )
        return True

    while len(steps) < limit:
        stage = eco_stage(state, sats_n, tmax, **energy_opts)
        candidates = _stage_candidates(stage, state)
        if not candidates:
            break

        if stage == 2:
            # Bramka satelitów: roboty → 2, potem stocznia 1 (bez rankingu godzin).
            item_id = candidates[0]
            from_level = state.get(item_id, 0)
            step = _building_step(
                item_id,
                from_level,
                from_level + 1,
                robotics=state.get(_ROBOTS, 0),
                nanite=state.get(_NANITES, 0),
                speed=speed,
            )
            if item_id == _ROBOTS:
                step["why"] = f"roboty {from_level + 1} — wymóg stoczni"
            elif item_id == _SHIPYARD:
                step["why"] = "stocznia 1 — satelity"
            else:
                step["why"] = "etap 2 — odblokowanie"
            if not ensure_deut([step]):
                break
            if len(steps) >= limit:
                break
            pack = {
                "item_id": item_id,
                "stage": stage,
                "cost_eq": step["cost_eq"],
                "gain_eq_per_h": 0.0,
                "hours": float("inf"),
                "steps": [step],
            }
            upgrades.append(pack)
            steps.append(step)
            state[item_id] = from_level + 1
            continue

        # Przed kopalnią: dogoń roboty (max eko − 10), potem nanity (próg / spłata).
        if stage >= 3:
            catch = _robots_catchup(state, speed=speed)
            if catch is not None:
                step = catch["steps"][0]
                if not ensure_deut([step]):
                    break
                if len(steps) >= limit:
                    break
                upgrades.append({
                    "item_id": catch["item_id"],
                    "stage": stage,
                    "cost_eq": catch["cost_eq"],
                    "gain_eq_per_h": 0.0,
                    "hours": float("inf"),
                    "steps": [step],
                })
                steps.append(step)
                state[int(step["item_id"])] = int(step["to_level"])
                continue
            fac = _pick_speed_facility(
                state,
                computer_tech=computer_tech,
                nanite_eco_min_m=nanite_eco_min_m,
                sats=sats_n,
                speed=speed,
                tmax=tmax,
                slot=slot,
                plasma=plasma,
                energy_tech=energy_tech,
                crawlers=crawlers,
                geologist=geologist,
                staff=staff,
                collector=collector,
                engineer=engineer,
                alliance_merchant=alliance_merchant,
                item_boosts=item_boosts,
                lifeform=lifeform,
                eco_roi_max_days=eco_roi_max_days,
            )
            if fac is not None:
                step = fac["steps"][0]
                if not ensure_deut([step]):
                    break
                if len(steps) >= limit:
                    break
                upgrades.append({
                    "item_id": fac["item_id"],
                    "stage": stage,
                    "cost_eq": fac["cost_eq"],
                    "gain_eq_per_h": 0.0,
                    "hours": float("inf"),
                    "lead_h": fac.get("lead_h"),
                    "value": fac.get("value"),
                    "steps": [step],
                })
                steps.append(step)
                state[int(step["item_id"])] = int(step["to_level"])
                continue

        best: dict[str, Any] | None = None
        if stage >= 3:
            # Etap eko: kopalnia z największą dziurą 3:2:1 (energia w pakiecie).
            best = _best_mine_roi(
                state,
                sats=sats_n,
                speed=speed,
                tmax=tmax,
                slot=slot,
                plasma=plasma,
                energy_tech=energy_tech,
                crawlers=crawlers,
                geologist=geologist,
                staff=staff,
                collector=collector,
                engineer=engineer,
                alliance_merchant=alliance_merchant,
                item_boosts=item_boosts,
                lifeform=lifeform,
                eco_roi_max_days=eco_roi_max_days,
            )
        else:
            for item_id in candidates:
                if item_id == _SOLAR and stage >= 3:
                    continue
                row = upgrade_roi(state, item_id, **{**roi_kw, "sats": sats_n})
                if row is None or row["hours"] == float("inf"):
                    continue
                if item_id in _MINES and mine_over_roi_cap(float(row["hours"]), eco_roi_max_days):
                    continue
                if best is None or row["hours"] < best["hours"] - 1e-9 or (
                    abs(row["hours"] - best["hours"]) <= 1e-9 and row["item_id"] < best["item_id"]
                ):
                    best = row
        if best is None:
            break

        room = limit - len(steps)
        pack_steps = best["steps"][:room]
        if not pack_steps:
            break
        if not ensure_deut(pack_steps):
            break
        if len(steps) >= limit:
            break
        room = limit - len(steps)
        pack_steps = best["steps"][:room]
        if not pack_steps:
            break
        upgrades.append({
            "item_id": best["item_id"],
            "stage": stage,
            "cost_eq": best["cost_eq"],
            "gain_eq_per_h": best["gain_eq_per_h"],
            "hours": best["hours"],
            "steps": pack_steps,
        })
        hours = float(best["hours"])
        hours_txt = f"{hours:.0f}" if hours < 1e9 else "?"
        for step in pack_steps:
            # dopisek ROI tylko na docelowym upgrade (energia ma własne why)
            if int(step["item_id"]) == int(best["item_id"]) and not step.get("why", "").startswith(
                "energia"
            ):
                if stage >= 3:
                    name = _MINE_PL.get(int(best["item_id"]), "eko")
                    step["why"] = f"cel 3:2:1 ({name}) — ~{hours_txt} h zwrotu"
                else:
                    step["why"] = f"najlepsze ROI eko (~{hours_txt} h zwrotu metal_eq)"
            elif not step.get("why"):
                step["why"] = f"pakiet ROI (~{hours_txt} h)"
            steps.append(step)
            if step["kind"] == "ship":
                sats_n += int(step["quantity"])
            else:
                state[int(step["item_id"])] = int(step["to_level"])
        if len(pack_steps) < len(best["steps"]):
            break

    # Magazyny (24 h produkcji / overflow) dokłada planer i scheme_from_planet.
    steps = steps[:limit]

    return {
        "stage": eco_stage(state, sats_n, tmax, **energy_opts),
        "steps": steps,
        "upgrades": upgrades,
        "levels_after": state,
        "sats_after": sats_n,
        "sats_beat_solar": sats_beat_solar(state, tmax, **energy_opts),
    }


def scheme_from_planet(
    planet: Any,
    *,
    limit: int = _SCHEME_LIMIT,
    enrich_storage: bool = True,
) -> dict[str, Any]:
    """Planeta → best_scheme; ROI dokłada magazyny (24 h produkcji / overflow)."""
    account = planet.account
    tmax = int(planet.temperature_max or 0)
    owned_sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or planet.ships.get(212) or 0)
    pending = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    from backend.bot.core.state.settings import settings as bot_settings

    scheme = best_scheme(
        planet.buildings,
        # Satelity w stoczni = już zamówione → ROI nie dokłada drugi raz.
        sats=owned_sats + pending,
        speed=float(account.economy_speed),
        tmax=tmax,
        slot=int(planet.position),
        plasma=account.research(122),
        energy_tech=account.research(113),
        crawlers=int(planet.ships.get("217") or planet.ships.get(217) or 0),
        geologist=account.officer("geologist"),
        staff=account.commanding_staff,
        collector=account.player_class == "collector",
        engineer=account.officer("engineer"),
        alliance_merchant=account.alliance_trader,
        item_boosts=(
            float(planet.item_boost.get("metal") or 0),
            float(planet.item_boost.get("crystal") or 0),
            float(planet.item_boost.get("deuterium") or 0),
        ),
        lifeform=(
            float(planet.lifeform.get("metal") or 0),
            float(planet.lifeform.get("crystal") or 0),
            float(planet.lifeform.get("deuterium") or 0),
        ),
        computer_tech=account.research(108),
        nanite_eco_min_m=clamp_nanite_eco_min_m(bot_settings.roi_nanite_eco_min_m),
        eco_roi_max_days=clamp_eco_roi_max_days(bot_settings.eco_roi_max_days),
        limit=limit,
    )
    # Oś buduje planer (zegar). Magazyny z ROI nie sterują schedule.
    if not enrich_storage:
        return scheme

    hourly = getattr(planet, "hourly", None) or {}
    stock = {
        "metal": int(getattr(planet, "metal", 0) or 0),
        "crystal": int(getattr(planet, "crystal", 0) or 0),
        "deuterium": int(getattr(planet, "deuterium", 0) or 0),
    }
    potential = {
        "metal": int(hourly.get("metal") or 0),
        "crystal": int(hourly.get("crystal") or 0),
        "deuterium": int(hourly.get("deuterium") or 0),
    }
    levels = _copy_levels(planet.buildings)
    # Tempo po kopalni: schedule._cached_scheme podaje potential_of (bez cyklu importu).
    steps = enrich_scheme_storage(
        list(scheme.get("steps") or []),
        levels,
        robotics=_level(levels, _ROBOTS),
        nanite=_level(levels, _NANITES),
        speed=float(account.economy_speed),
        stock=stock,
        potential=potential,
        caps_of=lambda state: planet.storage_caps(state),
    )
    # wstawki magazynu ponad limit eko — nie ucinamy (magazyn przed eko).
    out = dict(scheme)
    out["steps"] = steps
    return out
