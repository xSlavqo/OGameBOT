"""
Produkcja kopalń i energia: wzory OGame, potem współczynnik z Imperium.

Wzór kopalni (na godzinę, przed prędkością świata i premiami):
  metal  floor(30 · L · 1,1^L)
  kryształ floor(20 · L · 1,1^L)
  deuter floor(10 · L · 1,1^L · (1,28 − 0,002 · Tmax))
Zużycie energii: ceil(10 · L · 1,1^L) dla metalu i kryształu, ceil(20 · …) dla deuteru.
Elektrownia: floor(20 · L · 1,1^L). Satelita: floor((Tmax + 140) / 6).

Premie konta (Geolog, plazma, formy życia) siedzą w k:
  k = (produkcja z Imperium − baza) / (wzór · prędkość ekonomii).
"""

from __future__ import annotations

import math
import re

_EPS = 1e-9
_TEMP_RE = re.compile(r"-?\d+")

# id kopalni → (współczynnik produkcji, współczynnik energii)
_MINES = {1: (30, 10), 2: (20, 10), 3: (10, 20)}
_BASE_PER_HOUR = {1: 30, 2: 15, 3: 0}  # prędkość 1, bez premii


def _floor(x: float) -> int:
    return math.floor(x + _EPS)


def _ceil(x: float) -> int:
    return math.ceil(x - _EPS)


def temperature_max(text: str) -> int:
    """„od -16 °C do 24 °C” → 24. Brak liczb → 0."""
    numbers = [int(n) for n in _TEMP_RE.findall(str(text or ""))]
    return max(numbers) if numbers else 0


def deut_temp_factor(tmax: int) -> float:
    return 1.28 - 0.002 * tmax


def mine_formula_per_hour(mine_id: int, level: int, tmax: int = 0) -> int:
    """Wzór kopalni bez prędkości świata i bez premii."""
    if level <= 0 or mine_id not in _MINES:
        return 0
    factor, _energy = _MINES[mine_id]
    raw = factor * level * 1.1**level
    if mine_id == 3:
        raw *= deut_temp_factor(tmax)
    return max(0, _floor(raw))


def mine_energy(mine_id: int, level: int) -> int:
    """Zużycie energii kopalni na tym poziomie."""
    if level <= 0 or mine_id not in _MINES:
        return 0
    _factor, energy = _MINES[mine_id]
    return _ceil(energy * level * 1.1**level)


def solar_energy(level: int) -> int:
    if level <= 0:
        return 0
    return _floor(20 * level * 1.1**level)


def satellite_energy(tmax: int) -> int:
    return _floor((tmax + 140) / 6)


def base_per_hour(mine_id: int, speed: float) -> float:
    return _BASE_PER_HOUR.get(mine_id, 0) * speed


def storage_capacity(level: int) -> int:
    """Pojemność magazynu na poziomie (wzór gry, bez premii). Poziom 0 → 10 000."""
    if level <= 0:
        return 10_000
    return _floor(2.5 * math.exp(20 * level / 33)) * 5000


def production_factor(mine_id: int, level: int, hourly: float, speed: float, tmax: int = 0) -> float:
    """k: ile razy wzór jest większy na tym koncie. Poziom 0 → 1."""
    formula = mine_formula_per_hour(mine_id, level, tmax) * speed
    if formula <= 0:
        return 1.0
    return max(0.0, (hourly - base_per_hour(mine_id, speed)) / formula)
