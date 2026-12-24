"""
Warunki przed kliknięciem celu ROI. Kolejność = numer.
Każdy: stan + koszt celu → nic | surowiec magazynu do +1.
"""

from __future__ import annotations

from typing import Any

from backend.bot.game.calc.roi import (
    _STORAGE_HOURS,
    storage_hours_short,
    storage_needed,
)
from backend.bot.game.calc.sim import Clock

_RES = ("metal", "crystal", "deuterium")
_STORAGE = {"metal": 22, "crystal": 23, "deuterium": 24}
_STORAGE_NAME = {22: "metalu", 23: "kryształu", 24: "deuteru"}


def over_cap_key(clock: Clock, cost: dict[str, int]) -> str | None:
    """2: koszt > cap."""
    for key in _RES:
        cap = int(clock.caps.get(key) or 0)
        need = int(cost.get(key) or 0)
        if cap > 0 and need > cap:
            return key
    return None


def half_cap_key(clock: Clock, cost: dict[str, int]) -> str | None:
    """3: koszt > 50% cap."""
    ids = storage_needed(
        {},
        cost,
        caps={key: int(clock.caps.get(key) or 0) for key in _RES},
    )
    if not ids:
        return None
    item_id = int(ids[0])
    for key, iid in _STORAGE.items():
        if iid == item_id:
            return key
    return None


def hours_short_key(clock: Clock) -> str | None:
    """5: cap < 24 h produkcji."""
    ids = storage_hours_short(clock.caps, clock.rates)
    if not ids:
        return None
    item_id = int(ids[0])
    for key, iid in _STORAGE.items():
        if iid == item_id:
            return key
    return None


def seconds_to_fill_cap(clock: Clock, key: str) -> float | None:
    cap = int(clock.caps.get(key) or 0)
    rate = int(clock.rates.get(key) or 0)
    have = int(clock.stock.get(key) or 0)
    if cap <= 0 or rate <= 0:
        return None
    if have >= cap:
        return 0.0
    return (cap - have) / float(rate) * 3600.0


def fill_soon_key(clock: Clock, hours: float = _STORAGE_HOURS) -> str | None:
    """Który surowiec najszybciej dobije cap w `hours`."""
    return fill_before_key(clock, max(0.0, float(hours)) * 3600.0)


def fill_before_key(
    clock: Clock,
    deadline_s: float,
    *,
    skip: set[str] | None = None,
) -> str | None:
    """Surowiec, który dobije cap najwcześniej, nie później niż `deadline_s`."""
    skip = skip or set()
    span = max(0.0, float(deadline_s))
    best: str | None = None
    best_s: float | None = None
    for key in _RES:
        if key in skip:
            continue
        need_s = seconds_to_fill_cap(clock, key)
        if need_s is None or need_s > span + 1e-6:
            continue
        if best_s is None or need_s < best_s - 1e-9:
            best = key
            best_s = need_s
    return best


def mag_why(key: str, kind: str) -> str:
    name = _STORAGE_NAME[_STORAGE[key]]
    if kind == "over":
        return f"magazyn {name} — koszt > cap"
    if kind == "half":
        return f"magazyn {name} — koszt > 50% cap"
    if kind == "hours":
        return f"magazyn {name} — cap < {int(_STORAGE_HOURS)} h produkcji"
    if kind == "overflow":
        return f"magazyn {name} — ≥95% w oknie budowy"
    if kind == "fill":
        return f"magazyn {name} — kupka dobije cap w 24 h"
    return f"magazyn {name}"


def first_insert(
    clock: Clock,
    cost: dict[str, int],
    *,
    overflow_key: str | None = None,
) -> tuple[str | None, str]:
    """Pierwszy warunek mag. Energia jest w pakiecie ROI (saty/słońce)."""
    key = over_cap_key(clock, cost)
    if key:
        return key, mag_why(key, "over")
    key = half_cap_key(clock, cost)
    if key:
        return key, mag_why(key, "half")
    if overflow_key:
        return overflow_key, mag_why(overflow_key, "overflow")
    key = fill_soon_key(clock)
    if key:
        return key, mag_why(key, "fill")
    key = hours_short_key(clock)
    if key:
        return key, mag_why(key, "hours")
    return None, ""
