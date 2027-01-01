"""Historia wartości floty FS przy każdym lądowaniu. Zapis atomowy z .bak."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic

PROJECT_DIR = Path(__file__).resolve().parents[4]
HISTORY_PATH = PROJECT_DIR / "runtime" / "fs_value_history.json"

_lock = threading.RLock()


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _ships_of(state: dict[str, Any], prev: dict[str, Any]) -> dict[str, int]:
    for row in (state, prev):
        raw = row.get("sent_ships") or row.get("ships")
        if isinstance(raw, dict) and raw:
            out: dict[str, int] = {}
            for key, value in raw.items():
                try:
                    n = int(value or 0)
                except (TypeError, ValueError):
                    continue
                if n > 0:
                    out[str(key)] = n
            if out:
                return out
    standing = str(state.get("standing_id") or "")
    if not standing:
        return {}
    try:
        from backend.bot.game.account.store import load_account

        account = load_account()
        moon = account.moon(standing) if hasattr(account, "moon") else None
        raw = getattr(moon, "ships", None) if moon is not None else None
        if isinstance(raw, dict):
            return {str(k): int(v or 0) for k, v in raw.items() if int(v or 0) > 0}
    except Exception:
        return {}
    return {}


def landing_value(state: dict[str, Any], prev: dict[str, Any] | None = None) -> dict[str, Any]:
    """Ta sama wartość co karta wiodącego: statki + ładunek, metal_eq 3:2:1."""
    from backend.bot.game.fleet.fs_registry import cargo_metal_eq, ships_metal_eq

    body = state if isinstance(state, dict) else {}
    old = prev if isinstance(prev, dict) else {}
    ships = _ships_of(body, old)
    metal = max(0, int(body.get("cargo_metal") or old.get("cargo_metal") or 0))
    crystal = max(0, int(body.get("cargo_crystal") or old.get("cargo_crystal") or 0))
    deuterium = max(0, int(body.get("cargo_deuterium") or old.get("cargo_deuterium") or 0))
    value_ships = ships_metal_eq(ships)
    value_cargo = cargo_metal_eq(metal, crystal, deuterium)
    return {
        "ships": ships,
        "cargo_metal": metal,
        "cargo_crystal": crystal,
        "cargo_deuterium": deuterium,
        "value_ships": value_ships,
        "value_cargo": value_cargo,
        "metal_eq": value_ships + value_cargo,
    }


def history_path() -> Path:
    """Testy piszą obok katalogu logów tymczasowych, nie do żywego runtime/."""
    try:
        import sys

        log_module = sys.modules.get("backend.bot.log.logger")
        test_dir = getattr(log_module, "_TEST_LOG_DIR", None) if log_module is not None else None
        if test_dir is not None:
            return Path(test_dir) / "fs_value_history.json"
    except Exception:
        pass
    return HISTORY_PATH


def load_history() -> dict[str, Any]:
    raw = load_file(history_path()) or {}
    if not isinstance(raw, dict):
        raw = {}
    points = [row for row in (raw.get("points") or []) if isinstance(row, dict)]
    started = _float(raw.get("started_at"))
    return {"started_at": started or None, "points": points}


def record_landing(state: dict[str, Any], prev: dict[str, Any] | None = None) -> None:
    """Dopisz punkt przy lądowaniu. Ten sam fleet_id + arr_at zostaje raz."""
    body = state if isinstance(state, dict) else {}
    old = prev if isinstance(prev, dict) else {}
    arr_at = _float(body.get("landed_at"))
    if arr_at <= 0:
        return
    fleet_id = str(body.get("fleet_id") or body.get("cargo_fleet_id") or "")
    with _lock:
        data = load_history()
        points = list(data.get("points") or [])
        for row in points:
            if str(row.get("fleet_id") or "") == fleet_id and abs(_float(row.get("arr_at")) - arr_at) < 1.0:
                return
        value = landing_value(body, old)
        started = _float(data.get("started_at")) or time.time()
        points.append(
            {
                "fleet_id": fleet_id,
                "arr_at": arr_at,
                "metal_eq": float(value["metal_eq"]),
                "value_ships": float(value["value_ships"]),
                "value_cargo": float(value["value_cargo"]),
                "cargo_metal": int(value["cargo_metal"]),
                "cargo_crystal": int(value["cargo_crystal"]),
                "cargo_deuterium": int(value["cargo_deuterium"]),
            }
        )
        save_file_atomic(
            history_path(),
            {"started_at": started, "points": points},
        )
