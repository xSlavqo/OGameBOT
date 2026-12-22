"""
Koszty i czasy: budynki, badania, statki, obrona.

Koszt poziomu L:   baza · mnożnik^(L−1), w dół.
Budynek (s):       (M + K) · 3600 / (2500 · max(4 − L/2, 1) · (1 + robotyka) · 2^nanity)
                   → każdy poziom w dół, suma ÷ ekonomia, zaokrąglenie.
Badanie (s):       (M + K) · 3600 / (1000 · (1 + laboratorium) · prędkość badań) · 0,75 Odkrywca · 0,75 Technokrata
                   → suma poziomów, zaokrąglenie.
Statek/obrona (s): (M + K) · 3600 / (2500 · (1 + stocznia) · 2^nanity · ekonomia) → w dół, min 1, × ilość.
Minimum 1 s na całą budowę.
Budynki księżycowe: bez nanitów i bez max(4 − L/2, 1).
Energia (terraformer, dok, grawiton) = wymóg docelowego poziomu, nie suma.

Zgodne z kalkulatorem ProxyForGame (sprawdzone na losowych przypadkach).
"""

from __future__ import annotations

import math

from backend.bot.game.calc.data import BUILDINGS, RESEARCH, UNITS
from backend.bot.game.calc.production import storage_upgrade_caps

_RESOURCES = ("metal", "crystal", "deuterium")
_MOON_ONLY = {41, 42, 43}  # na księżycu nie ma nanitów
_NO_LOW_LEVEL_BONUS = {15} | _MOON_ONLY  # bez max(4 − L/2, 1)
_ENERGY_FACTOR = {36: 2.5}  # dok kosmiczny: energia rośnie wolniej niż koszt
_EPS = 1e-9  # 202.49999… z dzielenia floatów ma liczyć się jak 202.5


def _floor(x: float) -> int:
    return math.floor(x + _EPS)


def _round(x: float) -> int:
    return math.floor(x + 0.5 + _EPS)


def level_cost(item_id: int, level: int) -> dict[str, int]:
    """Koszt jednego poziomu budynku lub badania (+ energia potrzebna na tym poziomie)."""
    _key, _name, base, factor = BUILDINGS.get(item_id) or RESEARCH[item_id]
    cost = {name: int(value * factor ** (level - 1)) for name, value in zip(_RESOURCES, base)}
    cost["energy"] = int(base[3] * _ENERGY_FACTOR.get(item_id, factor) ** (level - 1))
    return cost


def building_time_s(
    item_id: int, from_level: int, to_level: int, *, robotics: int = 0, nanite: int = 0, speed: float = 1
) -> int:
    """Czas budowy poziomów from_level+1 … to_level."""
    if item_id in _MOON_ONLY:
        nanite = 0
    base_s = 0
    for level in range(from_level + 1, to_level + 1):
        cost = level_cost(item_id, level)
        low_level = 1 if item_id in _NO_LOW_LEVEL_BONUS else max(4 - level / 2, 1)
        base_s += _floor((cost["metal"] + cost["crystal"]) * 3600 / (2500 * low_level * (1 + robotics) * 2**nanite))
    return max(1, _round(base_s / speed))


def research_time_s(
    item_id: int,
    from_level: int,
    to_level: int,
    *,
    lab: int = 0,
    research_speed: float = 1,
    discoverer: bool = False,
    technocrat: bool = False,
) -> int:
    """Czas badań poziomów from_level+1 … to_level; `lab` = laboratorium (z siecią badań: suma labów)."""
    metal_crystal = 0
    for level in range(from_level + 1, to_level + 1):
        cost = level_cost(item_id, level)
        metal_crystal += cost["metal"] + cost["crystal"]
    seconds = metal_crystal * 3600 / (1000 * (1 + lab) * research_speed)
    if discoverer:
        seconds *= 0.75
    if technocrat:
        seconds *= 0.75
    return max(1, _round(seconds))


def upgrade(item_id: int, from_level: int, to_level: int, **facilities) -> dict[str, int]:
    """
    Suma kosztów i czas poziomów from_level+1 … to_level; `energy` = wymóg poziomu to_level.

    facilities: budynki → robotics, nanite, speed; badania → lab, research_speed, discoverer, technocrat.
    """
    total = dict.fromkeys(_RESOURCES, 0)
    for level in range(from_level + 1, to_level + 1):
        cost = level_cost(item_id, level)
        for name in _RESOURCES:
            total[name] += cost[name]
    if to_level <= from_level:
        return {**total, "energy": 0, "seconds": 0}
    time_fn = research_time_s if item_id in RESEARCH else building_time_s
    out = {
        **total,
        "energy": level_cost(item_id, to_level)["energy"],
        "seconds": time_fn(item_id, from_level, to_level, **facilities),
    }
    caps = storage_upgrade_caps(item_id, from_level, to_level)
    if caps:
        out.update(caps)
    return out


def unit_cost(item_id: int, quantity: int = 1) -> dict[str, int]:
    metal, crystal, deuterium = UNITS[item_id][2]
    return {"metal": metal * quantity, "crystal": crystal * quantity, "deuterium": deuterium * quantity}


def unit_time_s(item_id: int, quantity: int = 1, *, shipyard: int = 0, nanite: int = 0, speed: float = 1) -> int:
    """Czas budowy `quantity` sztuk statku/obrony (czas jednej sztuki, potem × ilość)."""
    metal, crystal, _deut = UNITS[item_id][2]
    per_unit = (metal + crystal) * 3600 / (2500 * (1 + shipyard) * 2**nanite * speed)
    return max(1, _floor(per_unit)) * quantity
