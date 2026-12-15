"""Zlecenie skanu z panelu + ostatni wynik w runtime/empire.json."""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR

EMPIRE_PATH = PROJECT_DIR / "runtime" / "empire.json"
EMPIRE_RAW_PATH = PROJECT_DIR / "runtime" / "empire_raw.json"

_lock = threading.RLock()
_request = threading.Event()
_status: dict[str, Any] = {"state": "idle", "message": "", "changed_at": 0.0}


def request_empire_scan() -> tuple[bool, str]:
    """Panel → bot: otwórz Imperium przy najbliższym obrocie pętli."""
    with _lock:
        if _status["state"] == "scanning":
            return False, "skan już trwa"
        _request.set()
        _set_status("queued", "czekam na wolną chwilę bota")
        return True, "zlecono skan imperium"


def consume_request() -> bool:
    """True = było zlecenie (czyści je)."""
    with _lock:
        if not _request.is_set():
            return False
        _request.clear()
        return True


def set_status(state: str, message: str = "") -> None:
    with _lock:
        _set_status(state, message)


def load_empire_data() -> dict[str, Any]:
    """Surowy plik Imperium (do zapisu live / mózgu)."""
    with _lock:
        data = load_file(EMPIRE_PATH)
        return data if isinstance(data, dict) else {}


def save_empire_data(data: dict[str, Any]) -> None:
    with _lock:
        save_file_atomic(EMPIRE_PATH, data)


def save_empire(data: dict[str, Any], raw: dict[str, Any]) -> None:
    with _lock:
        previous = load_file(EMPIRE_PATH)
        prev_planets = previous.get("planets") if isinstance(previous, dict) else []
        try:
            from backend.bot.game.empire.live import _close_orphan_texts, _sync_planet_derived, merge_scan_planets

            data["planets"] = merge_scan_planets(list(data.get("planets") or []), list(prev_planets or []))
            speed = float((data.get("universe") or {}).get("speed_economy") or 1) or 1
            for planet in data.get("planets") or []:
                if isinstance(planet, dict) and int(planet.get("type") or 1) == 1:
                    _close_orphan_texts(planet)
                    # skan nadpisuje produced/used; kolejki z deltami już zachowane w merge
                    _sync_planet_derived(
                        planet,
                        speed,
                        keep_live_energy=(
                            planet.get("energy_produced") is not None
                            and planet.get("energy_used") is not None
                        ),
                    )
        except Exception:
            pass
        save_file_atomic(EMPIRE_PATH, data)
        save_file_atomic(EMPIRE_RAW_PATH, raw)


def get_empire_snapshot() -> dict[str, Any]:
    data = load_file(EMPIRE_PATH)
    updated_at = float(data.get("updated_at") or 0)
    with _lock:
        status = dict(_status)
    return {
        "status": status,
        "updated_at": updated_at,
        "age_s": max(0.0, time.time() - updated_at) if updated_at else None,
        "universe": dict(data.get("universe") or {}),
        "groups": list(data.get("groups") or []),
        "planets": list(data.get("planets") or []),
        "moon_groups": list(data.get("moon_groups") or []),
        "moons": list(data.get("moons") or []),
    }


def get_planet(planet_id: str) -> dict[str, Any] | None:
    """Świeża planeta z pliku Imperium. Jedyny odczyt stanu planety dla reszty bota."""
    pid = str(planet_id or "")
    if not pid:
        return None
    data = load_empire_data()
    for row in data.get("planets") or []:
        if isinstance(row, dict) and str(row.get("id") or "") == pid:
            return dict(row)
    return None


def apply_planet_progress(planet_id: str, patch: dict[str, Any]) -> bool:
    """Podnosi w Imperium poziomy / magazyn / energię / produkcję po skończonych budowach. Bez skanu."""
    pid = str(planet_id or "")
    if not pid or not patch:
        return False
    with _lock:
        data = load_file(EMPIRE_PATH)
        planet = next((row for row in (data.get("planets") or []) if str(row.get("id") or "") == pid), None)
        if not isinstance(planet, dict):
            return False
        values = dict(planet.get("values") or {})
        changed = False
        for key, level in (patch.get("levels") or {}).items():
            key = str(key)
            new = int(level or 0)
            if new > int(values.get(key) or 0):
                values[key] = new
                changed = True
        for key, amount in (patch.get("storage") or {}).items():
            new = int(amount or 0)
            if new > int(values.get(key) or 0):
                values[key] = new
                changed = True
        if patch.get("sats") is not None:
            new = int(patch["sats"])
            if new > int(values.get("212") or 0):
                values["212"] = new
                changed = True
        planet["values"] = values
        if patch.get("energy_produced") is not None:
            new = int(patch["energy_produced"])
            if new != int(planet.get("energy_produced") or 0):
                planet["energy_produced"] = new
                changed = True
        if patch.get("energy_used") is not None:
            new = int(patch["energy_used"])
            if new != int(planet.get("energy_used") or 0):
                planet["energy_used"] = new
                changed = True
        hourly = patch.get("production_hourly")
        if isinstance(hourly, list) and len(hourly) >= 3:
            prod = dict(planet.get("production") or {})
            old = [int(x or 0) for x in (prod.get("hourly") or [0, 0, 0])[:3]]
            new = [int(hourly[i] or 0) for i in range(3)]
            if old != new:
                prod["hourly"] = new
                prod["daily"] = [x * 24 for x in new]
                prod["weekly"] = [x * 168 for x in new]
                planet["production"] = prod
                changed = True
        if not changed:
            return False
        save_file_atomic(EMPIRE_PATH, data)
        return True


def _set_status(state: str, message: str) -> None:
    _status["state"] = state
    _status["message"] = message
    _status["changed_at"] = time.time()
