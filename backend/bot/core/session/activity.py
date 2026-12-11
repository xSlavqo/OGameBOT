"""
Aktywność bota (ostatni ludzki ruch).

Używane przez input / reload — bez keepalive F5 (zastąpione eventboxem).
"""

from __future__ import annotations

import time

_last_activity_at = 0.0


def mark_activity() -> None:
    """Zapisz ruch (klik / eventbox / reload)."""
    global _last_activity_at
    _last_activity_at = time.time()


def last_activity_at() -> float:
    return float(_last_activity_at or 0.0)
