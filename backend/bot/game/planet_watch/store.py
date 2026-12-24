"""Pamięć listy planet."""

from __future__ import annotations

import threading
import time
from typing import Any

_lock = threading.RLock()
_snapshot: dict[str, Any] = {
    "updated_at": 0.0,
    "source": "empty",
    "used": 0,
    "max": 0,
    "planets": [],
}


def save_planets(data: dict[str, Any], *, source: str = "live") -> None:
    with _lock:
        _snapshot["updated_at"] = time.time()
        _snapshot["source"] = source
        _snapshot["used"] = int(data.get("used") or 0)
        _snapshot["max"] = int(data.get("max") or 0)
        _snapshot["planets"] = list(data.get("planets") or [])


def mark_memory() -> None:
    with _lock:
        if _snapshot["planets"]:
            _snapshot["source"] = "memory"


def get_planets_snapshot(*, incoming: bool = True) -> dict[str, Any]:
    with _lock:
        updated_at = float(_snapshot.get("updated_at") or 0)
        planets = [dict(p) for p in (_snapshot.get("planets") or [])]
        out = {
            "updated_at": updated_at,
            "age_s": max(0.0, time.time() - updated_at) if updated_at else None,
            "source": str(_snapshot.get("source") or "empty"),
            "used": int(_snapshot.get("used") or 0),
            "max": int(_snapshot.get("max") or 0),
            "planets": planets,
        }

    if not incoming:
        return out

    try:
        from backend.bot.game.fleet_watch.store import incoming_cargo_by_coords

        cargo_by = incoming_cargo_by_coords()
    except Exception:
        cargo_by = {}

    for p in out["planets"]:
        coords = str(p.get("coords") or "").strip()
        cargo = dict(cargo_by.get(coords) or {})
        p["incoming"] = cargo

    return out
