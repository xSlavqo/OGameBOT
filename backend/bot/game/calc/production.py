"""
Produkcja kopalń i energia: wzory OGame (współczynniki jak w grze).

Wzór kopalni (na godzinę, przed prędkością świata i premiami):
  metal  floor(30 · L · 1,1^L)
  kryształ floor(20 · L · 1,1^L)
  deuter floor(10 · L · 1,1^L · (1,28 − 0,002 · Tmax))
Zużycie energii: ceil(10 · L · 1,1^L) dla metalu i kryształu, ceil(20 · …) dla deuteru.
Elektrownia: floor(20 · L · 1,1^L). Fuzyjna: floor(30 · L · (1,05+0,01·E)^L).
Satelita: floor((Tmax + 140) / 6). Boost energii: kolekcjoner +10%, inżynier +10%, sztab +2%.

Godzinę kopalni liczy ten sam układ co kalkulator ProxyForGame:
  baza pozycji + floor(wzór · pozycja · prędkość) · (1 + plazma + geolog).
Deuter: 1,44 − 0,004 · Tmax. Geolog +10%. Plazma: 1% / 0,66% / 0,33% za poziom.
"""

from __future__ import annotations

import math
import re

_EPS = 1e-9
_TEMP_RE = re.compile(r"-?\d+")
_MINES = (1, 2, 3)
_BASE_PER_HOUR = {1: 30, 2: 15, 3: 0}


def _floor(x: float) -> int:
    return math.floor(x + _EPS)


def _ceil(x: float) -> int:
    return math.ceil(x - _EPS)


def temperature_max(text: str | None) -> int:
    numbers = [int(n) for n in _TEMP_RE.findall(text or "")]
    return max(numbers) if numbers else 0


def planet_slot(coordinates: str | None) -> int:
    """Ostatnia liczba ze współrzędnych, np. 3:122:12 → 12."""
    parts = [part for part in str(coordinates or "").replace("[", "").replace("]", "").split(":") if part.strip()]
    if len(parts) < 3:
        return 0
    try:
        return int(parts[-1])
    except ValueError:
        return 0


def position_factor(mine_id: int, slot: int) -> float:
    """Premia pozycji w układzie. Pozycje poza listą mają 1."""
    if mine_id == 1:
        return {6: 1.17, 10: 1.17, 7: 1.23, 9: 1.23, 8: 1.35}.get(slot, 1.0)
    if mine_id == 2:
        return {1: 1.4, 2: 1.296, 3: 1.2}.get(slot, 1.0)
    return 1.0


def deut_temp_factor(tmax: int) -> float:
    return 1.44 - 0.004 * tmax


def mine_formula_per_hour(mine_id: int, level: int, tmax: int = 0) -> int:
    if level <= 0 or mine_id not in _MINES:
        return 0
    growth = level * (1.1 ** level)
    if mine_id == 1:
        return _floor(30 * growth)
    if mine_id == 2:
        return _floor(20 * growth)
    return _floor(10 * growth * deut_temp_factor(tmax))


def mine_energy(mine_id: int, level: int) -> int:
    if level <= 0 or mine_id not in _MINES:
        return 0
    growth = level * (1.1 ** level)
    if mine_id == 3:
        return _ceil(20 * growth)
    return _ceil(10 * growth)


def solar_energy(level: int) -> int:
    if level <= 0:
        return 0
    return _floor(20 * level * (1.1 ** level))


def fusion_energy(level: int, energy_tech: int = 0) -> int:
    """Elektrownia fuzyjna: 30 · L · (1,05 + 0,01 · tech_energii)^L."""
    if level <= 0:
        return 0
    factor = 1.05 + 0.01 * max(0, int(energy_tech))
    return _floor(30 * level * (factor ** level))


def satellite_energy(tmax: int) -> int:
    return _floor((tmax + 140) / 6)


def energy_production_factor(
    *,
    collector: bool = False,
    engineer: bool = True,
    commanding_staff: bool = True,
    alliance_merchant: bool = False,
) -> float:
    """Mnożnik produkcji energii: klasa + oficerzy (+ sojusz kupiecki)."""
    bonus = 0.0
    if collector:
        bonus += 0.10
    if engineer:
        bonus += 0.10
    if commanding_staff:
        bonus += 0.02
    if alliance_merchant:
        bonus += 0.05
    return 1.0 + bonus


def crawler_energy_used(crawlers: int, metal: int, crystal: int, deut: int) -> int:
    """Zużycie energii aktywnych pełzaczy (max (M+K+D)·8 szt., 50 energii / szt.)."""
    cap = max(0, (int(metal) + int(crystal) + int(deut)) * 8)
    active = min(max(0, int(crawlers)), cap)
    return active * 50


def total_energy_produced(
    *,
    solar: int,
    fusion: int,
    energy_tech: int,
    sats: int,
    tmax: int,
    factor: float = 1.0,
) -> int:
    """Słońce + fuzyjna + satelity, potem mnożnik boostów (floor per źródło)."""
    sat_one = satellite_energy(tmax)
    parts = (
        solar_energy(solar),
        fusion_energy(fusion, energy_tech),
        max(0, int(sats)) * sat_one,
    )
    if factor <= 0:
        return 0
    if abs(factor - 1.0) < 1e-12:
        return int(sum(parts))
    return int(sum(_floor(part * factor) for part in parts))


def base_per_hour(mine_id: int, speed: float) -> float:
    return _BASE_PER_HOUR.get(mine_id, 0) * speed


# Magazyn metalu / kryształu / zbiornik deuteru — ten sam wzór pojemności.
STORAGE_BUILDING_IDS = (22, 23, 24)


def storage_capacity(level: int) -> int:
    """Pojemność magazynu na poziomie (wzór gry, bez premii). Poziom 0 → 10 000."""
    if level <= 0:
        return 10_000
    return _floor(2.5 * math.exp(20 * level / 33)) * 5000


def storage_upgrade_caps(item_id: int, from_level: int, to_level: int) -> dict[str, int] | None:
    """Pojemność przed i po rozbudowie magazynu; inny budynek → None."""
    if int(item_id) not in STORAGE_BUILDING_IDS:
        return None
    return {
        "capacity_from": storage_capacity(from_level),
        "capacity_to": storage_capacity(to_level),
    }


_PLASMA_PER_LEVEL = {1: 0.01, 2: 0.0066, 3: 0.0033}
_GEOLOGIST = 0.10
_STAFF = 0.02
_COLLECTOR_MINES = 0.25
_CRAWLER_EACH = 0.0002


def crawler_rate(count: int, metal: int, crystal: int, deut: int, *, geologist: bool) -> float:
    """Ułamek produkcji z pełzaczy. Limit: 8 × suma kopalń, z geologiem 8,8."""
    cap_factor = 8.8 if geologist else 8.0
    cap = _floor(cap_factor * (max(0, metal) + max(0, crystal) + max(0, deut)))
    active = min(max(0, int(count)), cap)
    return active * _CRAWLER_EACH


def mine_hourly(
    mine_id: int,
    level: int,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int,
    *,
    geologist: bool = True,
    energy: float = 1.0,
    staff: bool = False,
    collector: bool = False,
    crawler: float = 0.0,
    item_boost: float = 0.0,
    lifeform: float = 0.0,
) -> int:
    """Produkcja tej kopalni na godzinę, razem z bazą pozycji. Poziom 0 → sama baza.

    energy: wytwarzana / zużywana (max 1). Przy niedoborze gra tnie kopalnię, bazy nie.
    Premie (plazma, geolog, sztab, klasa, pełzacz, forma życia) idą od samej kopalni.
    Dopalacz przedmiotu mnoży wzór kopalni, zanim dojdą pozostałe premie.
    """
    if mine_id not in _MINES:
        return 0
    placed = position_factor(mine_id, slot)
    if mine_id == 1:
        natural = _floor(30 * speed * placed)
        base = 30.0 * level * (1.1 ** level) * placed
    elif mine_id == 2:
        natural = _floor(15 * speed * placed)
        base = 20.0 * level * (1.1 ** level) * placed
    else:
        natural = 0
        base = 10.0 * level * (1.1 ** level) * deut_temp_factor(tmax)
    bonus = _PLASMA_PER_LEVEL[mine_id] * max(0, plasma)
    if geologist:
        bonus += _GEOLOGIST
    if staff:
        bonus += _STAFF
    if collector:
        bonus += _COLLECTOR_MINES
    bonus += max(0.0, crawler) + max(0.0, lifeform)
    boosted = base * (1.0 + max(0.0, item_boost))
    scaled = _floor(boosted * speed * min(1.0, max(0.0, energy))) if level > 0 else 0
    return _floor(natural + scaled * (1 + bonus))


def energy_ratio(produced, used) -> float:
    """Wytwarzana / zużywana energia, max 1. Brak odczytu → 1."""
    try:
        produced = float(produced)
        used = float(used)
    except (TypeError, ValueError):
        return 1.0
    if used <= 0:
        return 1.0
    return min(1.0, max(0.0, produced / used))


def planned_hourly(
    levels: dict,
    speed: float,
    tmax: int,
    slot: int,
    plasma: int,
    *,
    energy: float = 1.0,
    geologist: bool = True,
    staff: bool = False,
    collector: bool = False,
    crawler: float = 0.0,
    item_boosts: tuple[float, float, float] = (0.0, 0.0, 0.0),
    lifeform: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> list[int]:
    """Produkcja ze wzoru — to ona rozstrzyga. Odczyt z gry tylko ją sprawdza."""
    out = []
    for index, mine_id in enumerate(_MINES):
        level = levels.get(mine_id, levels.get(str(mine_id), 0))
        out.append(
            mine_hourly(
                mine_id,
                int(level or 0),
                speed,
                tmax,
                slot,
                plasma,
                geologist=geologist,
                energy=energy,
                staff=staff,
                collector=collector,
                crawler=crawler,
                item_boost=item_boosts[index],
                lifeform=lifeform[index],
            )
        )
    return out

