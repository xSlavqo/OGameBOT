"""
Wzory Form Życia. L = poziom docelowy (ulepszenie 34 → 35 liczy L = 35).

Koszt:     floor((1 - redukcja) * base * factor^(L-1) * L)
Energia:   L == 1 → base; L >= 2 → floor(base * L * factor^L); L == 0 → 0
Czas bud.: t0 = floor(L * duration_base * duration_factor^L / ((1+roboty)*2^nanity))
Czas bad.: t0 = floor(L * duration_base * duration_factor^L)
Populacja / żywność: floor(base * factor^L * (L+1))
"""

from __future__ import annotations

import math
from typing import Any

from backend.bot.data.lifeforms.catalog import building, effect_params, technology

_EPS = 1e-9


def _floor(value: float) -> int:
    return math.floor(float(value) + _EPS)


def _level(level: int) -> int:
    try:
        return int(level)
    except (TypeError, ValueError):
        return 0


def cost_for_level(
    base: float,
    factor: float | None,
    level: int,
    reduction: float = 0.0,
) -> int:
    """Jeden surowiec na poziom L. factor None / deuter 0 → 0."""
    lvl = _level(level)
    if lvl < 1:
        return 0
    amount = float(base or 0)
    if amount <= 0:
        return 0
    grow = 1.0 if factor is None else float(factor)
    if grow <= 0:
        grow = 1.0
    red = min(0.99, max(0.0, float(reduction or 0)))
    return _floor((1.0 - red) * amount * (grow ** (lvl - 1)) * lvl)


def _costs_of(row: dict[str, Any] | None, level: int, reduction: float) -> dict[str, int]:
    empty = {"metal": 0, "crystal": 0, "deuterium": 0}
    if not row:
        return empty
    base = row.get("base_cost") or {}
    factors = row.get("cost_increase_factor") or {}
    out = {}
    for key in ("metal", "crystal", "deuterium"):
        out[key] = cost_for_level(
            float(base.get(key) or 0),
            factors.get(key),
            level,
            reduction,
        )
    return out


def building_cost(tech_id: int, level: int, reduction: float = 0.0) -> dict[str, int]:
    return _costs_of(building(tech_id), level, reduction)


def research_cost(tech_id: int, level: int, reduction: float = 0.0) -> dict[str, int]:
    return _costs_of(technology(tech_id), level, reduction)


def building_energy(tech_id: int, level: int) -> int:
    """Zużycie energii budynku FŻ na poziomie L (stan po wybudowaniu)."""
    lvl = _level(level)
    if lvl <= 0:
        return 0
    row = building(tech_id)
    if not row:
        return 0
    energy = row.get("energy") or {}
    base = float(energy.get("base") or 0)
    if base <= 0:
        return 0
    if lvl == 1:
        return int(base)
    factor = energy.get("increase_factor")
    grow = 1.0 if factor is None else float(factor)
    return _floor(base * lvl * (grow ** lvl))


def _duration_of(row: dict[str, Any] | None) -> tuple[float, float]:
    if not row:
        return 0.0, 1.0
    time_row = row.get("time") or {}
    base = float(time_row.get("duration_base") or 0)
    factor = float(time_row.get("duration_factor") or 1)
    return base, factor


def building_time(
    tech_id: int,
    level: int,
    *,
    robotics: int = 0,
    nanite: int = 0,
    megalith_reduction: float = 0.0,
    speed: float = 1.0,
) -> int:
    """Czas budowy budynku FŻ w sekundach."""
    lvl = _level(level)
    if lvl < 1:
        return 0
    base, factor = _duration_of(building(tech_id))
    if base <= 0:
        return 0
    robots = max(0, int(robotics or 0))
    nani = max(0, int(nanite or 0))
    denom = (1.0 + robots) * (2 ** nani)
    t0 = _floor(lvl * base * (factor ** lvl) / denom)
    red = min(0.99, max(0.0, float(megalith_reduction or 0)))
    sped = float(speed) if float(speed or 0) > 0 else 1.0
    seconds = _floor(_floor(t0 * (1.0 - red)) / sped)
    return max(1, seconds)


def research_time(
    tech_id: int,
    level: int,
    *,
    lab_level: int = 0,
    global_reduction: float = 0.0,
    speed: float = 1.0,
) -> int:
    """Czas badania FŻ w sekundach. Lab FŻ: +2% na poziom."""
    lvl = _level(level)
    if lvl < 1:
        return 0
    base, factor = _duration_of(technology(tech_id))
    if base <= 0:
        return 0
    t0 = _floor(lvl * base * (factor ** lvl))
    lab = max(0, int(lab_level or 0))
    red = min(0.99, max(0.0, float(global_reduction or 0) + 0.02 * lab))
    sped = float(speed) if float(speed or 0) > 0 else 1.0
    seconds = _floor(_floor(t0 * (1.0 - red)) / sped)
    return max(1, seconds)


def _capacity(tech_id: int, level: int, effect_type: str) -> int:
    lvl = _level(level)
    if lvl <= 0:
        return 0
    base, factor = effect_params(building(tech_id), effect_type)
    if base <= 0 or factor <= 0:
        return 0
    return _floor(base * (factor ** lvl) * (lvl + 1))


def population_capacity(tech_id: int, level: int) -> int:
    return _capacity(tech_id, level, "population_capacity")


def food_capacity(tech_id: int, level: int) -> int:
    return _capacity(tech_id, level, "food_storage")


def food_production(tech_id: int, level: int) -> float:
    """Produkcja żywności: base * factor^L * (L+1). Bez floor — gra pokazuje zaokrąglenie."""
    lvl = _level(level)
    if lvl <= 0:
        return 0.0
    base, factor = effect_params(building(tech_id), "food_production")
    if base <= 0 or factor <= 0:
        return 0.0
    return float(base) * (factor ** lvl) * (lvl + 1)


def population_requirement(tech_id: int, level: int) -> int:
    """Wymagana populacja na poziom L. Brak wpisu w JSON → 0."""
    lvl = _level(level)
    if lvl < 1:
        return 0
    row = building(tech_id)
    if not row:
        return 0
    req = row.get("population_requirement")
    if not isinstance(req, dict):
        return 0
    try:
        base = float(req.get("base") or 0)
        factor = float(req.get("factor") or 1)
    except (TypeError, ValueError):
        return 0
    if base <= 0:
        return 0
    grow = factor if factor > 0 else 1.0
    return _floor(base * (grow ** (lvl - 1)))
