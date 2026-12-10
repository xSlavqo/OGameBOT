"""
Human-like delays i cooldowny (Gauss).

human_delay śpi w kawałkach i reaguje na hard stop
(awaryjne zatrzymanie w trakcie „ludzkiej” pauzy).
"""

from __future__ import annotations

import random
import time

# Max kawałek snu — hard stop widoczny co najwyżej po tylu sekundach.
_HARD_STOP_CHUNK_S = 0.35


def human_delay(center_s: float = 2.75, plus_minus_s: float = 1.25) -> None:
    """Losowa pauza: Gauss wokół center_s, w przedziale ± plus_minus_s."""
    pm = abs(plus_minus_s)
    _sleep_interruptible(_gauss_between(center_s - pm, center_s + pm))


def human_cooldown_s(min_m: float, max_m: float) -> float:
    """
    CD w sekundach z zakresu minut — Gauss (częściej środek niż skraje).
    """
    return _gauss_between(min_m * 60.0, max_m * 60.0)


def jitter_seconds(base_s: float, *, pct: float = 0.12) -> float:
    """
    Lekki szum ±pct wokół bazy (np. timer gry + zapas).
    Wynik zawsze > 1 s.
    """
    if base_s <= 0:
        return 1.0
    factor = random.gauss(1.0, pct / 2.0)
    factor = max(1.0 - pct, min(1.0 + pct, factor))
    return max(1.0, float(base_s) * factor)


def _sleep_interruptible(total_s: float) -> None:
    """Sen w kawałkach — hard stop przerywa; soft nie (domyka rundę)."""
    from backend.bot.core.control import control

    deadline = time.time() + max(0.0, float(total_s))
    while True:
        control.raise_if_hard_stop()
        left = deadline - time.time()
        if left <= 0:
            return
        time.sleep(min(left, _HARD_STOP_CHUNK_S))


def _gauss_between(lo: float, hi: float) -> float:
    if hi < lo:
        lo, hi = hi, lo
    mean = (lo + hi) / 2.0
    std = (hi - lo) / 4.0
    value = random.gauss(mean, std)
    return max(lo, min(hi, value))
