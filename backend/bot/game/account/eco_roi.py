"""Sufit zwrotu kopalń: ocena, log przy zmianie, chip MAX."""

from __future__ import annotations

from typing import Any

from backend.bot.game.calc.data import BUILDINGS
from backend.bot.game.calc.roi import (
    clamp_eco_roi_max_days,
    mine_over_roi_cap,
    roi_days,
    upgrade_roi,
)

_MINES = (1, 2, 3)
_MINE_KEY = {1: "metal", 2: "kryształ", 3: "deuter"}

# Testy: stan w RAM, bez zapisu do runtime/.
_RAM: dict[str, Any] = {"planets": {}}
_DISK_LOADED = False


def eco_roi_max_days() -> int:
    from backend.bot.core.state.settings import settings

    return clamp_eco_roi_max_days(getattr(settings, "eco_roi_max_days", 60))


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _roi_kw(planet: Any) -> dict[str, Any]:
    account = planet.account
    return dict(
        sats=int(planet.effective_sats()) + int(planet.pending_sats() if hasattr(planet, "pending_sats") else 0),
        speed=float(account.economy_speed),
        tmax=int(planet.temperature_max or 0),
        slot=int(planet.position),
        plasma=account.research(122),
        energy_tech=account.research(113),
        crawlers=int(planet.ships.get("217") or planet.ships.get(217) or 0),
        geologist=account.officer("geologist"),
        staff=account.commanding_staff,
        collector=account.player_class == "collector",
        engineer=account.officer("engineer"),
        alliance_merchant=account.alliance_trader,
        item_boosts=(
            float(planet.item_boost.get("metal") or 0),
            float(planet.item_boost.get("crystal") or 0),
            float(planet.item_boost.get("deuterium") or 0),
        ),
        lifeform=(
            float(planet.lifeform.get("metal") or 0),
            float(planet.lifeform.get("crystal") or 0),
            float(planet.lifeform.get("deuterium") or 0),
        ),
    )


def mine_level(planet: Any, item_id: int) -> int:
    buildings = getattr(planet, "buildings", None) or {}
    return _int(buildings.get(item_id, buildings.get(str(item_id), 0)))


def mine_next_roi(planet: Any, item_id: int, *, levels: dict[Any, Any] | None = None) -> dict[str, Any] | None:
    """ROI następnego poziomu kopalni — ta sama funkcja co tabela zwrotu."""
    src = levels if levels is not None else planet.buildings
    return upgrade_roi(src, int(item_id), **_roi_kw(planet))


def mine_payback_days(planet: Any, item_id: int, *, levels: dict[Any, Any] | None = None) -> float:
    row = mine_next_roi(planet, item_id, levels=levels)
    if row is None:
        return float("inf")
    return roi_days(float(row.get("hours") or float("inf")))


def mine_name(item_id: int) -> str:
    row = BUILDINGS.get(int(item_id))
    return str(row[1]) if row else f"Kopalnia {item_id}"


def days_label(days: float) -> str:
    if days == float("inf"):
        return "?"
    return str(int(round(float(days))))


def planet_mine_rows(planet: Any) -> list[dict[str, Any]]:
    """Trzy kopalnie: poziom teraz, zwrot następnego, czy ponad sufitem."""
    cap = eco_roi_max_days()
    out: list[dict[str, Any]] = []
    for item_id in _MINES:
        now = mine_level(planet, item_id)
        row = mine_next_roi(planet, item_id)
        hours = float((row or {}).get("hours") or float("inf"))
        days = roi_days(hours)
        over = mine_over_roi_cap(hours, cap)
        out.append(
            {
                "item_id": item_id,
                "key": _MINE_KEY[item_id],
                "name": mine_name(item_id),
                "level": now,
                "to_level": now + 1,
                "days": days,
                "over": over,
                "hours": hours,
            }
        )
    return out


def _queue_mine_ids(planet: Any) -> set[int]:
    ids: set[int] = set()
    for row in getattr(planet, "build_queue", None) or []:
        item_id = _int((row or {}).get("id") or (row or {}).get("item_id"))
        if item_id in _MINES:
            ids.add(item_id)
    return ids


def _plan_mine_ids(orders: list[dict[str, Any]] | None) -> set[int]:
    ids: set[int] = set()
    for row in orders or []:
        item_id = _int((row or {}).get("item_id") or (row or {}).get("id"))
        if item_id in _MINES:
            ids.add(item_id)
    return ids


def planet_mines_max(planet: Any, orders: list[dict[str, Any]] | None = None) -> bool:
    """Wszystkie 3 kopalnie ponad sufitem i żadna nie jest w budowie ani w planie."""
    rows = planet_mine_rows(planet)
    if not rows or not all(bool(row.get("over")) for row in rows):
        return False
    busy = _queue_mine_ids(planet) | _plan_mine_ids(orders)
    return not busy


def planet_allows_storage(planet: Any, orders: list[dict[str, Any]] | None = None) -> bool:
    """Magazyn tylko gdy jakaś kopalnia mieści się pod sufitem albo już jest w kolejce/planie."""
    if _queue_mine_ids(planet) or _plan_mine_ids(orders):
        return True
    return any(not bool(row.get("over")) for row in planet_mine_rows(planet))


def skip_plan_rows(planet: Any) -> list[dict[str, Any]]:
    """Szare wiersze planu: kopalnie ponad sufitem."""
    cap = eco_roi_max_days()
    queued = _queue_mine_ids(planet)
    rows: list[dict[str, Any]] = []
    for mine in planet_mine_rows(planet):
        if not mine.get("over"):
            continue
        if int(mine["item_id"]) in queued:
            continue
        days = days_label(float(mine["days"]))
        rows.append(
            {
                "kind": "skip",
                "state": "POMIJAM",
                "what": f"{mine['name']} {mine['to_level']}",
                "start_at": None,
                "end_at": None,
                "cost": {"metal": 0, "crystal": 0, "deuterium": 0},
                "source": None,
                "progress": None,
                "gap_reason": "",
                "dispatch": None,
                "impact": None,
                "remain_s": None,
                "remain_kind": "none",
                "remain_why": f"ponad sufitem zwrotu ({days} dni)",
                "queue": "eco",
                "why": f"ponad sufitem zwrotu ({days} dni)",
                "item_id": int(mine["item_id"]),
                "to_level": int(mine["to_level"]),
                "roi_days": float(mine["days"]),
                "roi_cap": cap,
            }
        )
    return rows


def _state_path():
    from pathlib import Path

    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "eco_roi_state.json"


def _use_ram() -> bool:
    from backend.bot.core.state.settings import test_settings_active

    return bool(test_settings_active())


def _load_state() -> dict[str, Any]:
    global _DISK_LOADED
    if _use_ram():
        return _RAM
    if _DISK_LOADED:
        return _RAM
    from backend.bot.core.state.json_io import load_file

    raw = load_file(_state_path()) or {}
    planets = raw.get("planets") if isinstance(raw.get("planets"), dict) else {}
    _RAM["planets"] = {str(k): dict(v) for k, v in planets.items() if isinstance(v, dict)}
    _DISK_LOADED = True
    return _RAM


def _save_state() -> None:
    if _use_ram():
        return
    from backend.bot.core.state.json_io import save_file_atomic

    save_file_atomic(_state_path(), {"planets": _RAM.get("planets") or {}})


def reset_eco_roi_state() -> None:
    """Testy: wyczyść pamięć pominięć / MAX."""
    global _DISK_LOADED
    _RAM["planets"] = {}
    _DISK_LOADED = False


def note_planet_eco_roi(planet: Any, orders: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Log przy zmianie pominięcia / MAX. Discord raz przy wejściu w MAX."""
    from backend.bot.log import logger

    cap = eco_roi_max_days()
    pid = str(getattr(planet, "id", "") or "")
    name = str(getattr(planet, "name", "") or pid)
    mines = planet_mine_rows(planet)
    skipped = {
        str(row["item_id"]): days_label(float(row["days"]))
        for row in mines
        if row.get("over") and int(row["item_id"]) not in _queue_mine_ids(planet)
    }
    is_max = planet_mines_max(planet, orders)
    state = _load_state()
    planets = state.setdefault("planets", {})
    prev = dict(planets.get(pid) or {})
    prev_skipped = dict(prev.get("skipped") or {})
    prev_max = bool(prev.get("max"))

    for row in mines:
        key = str(row["item_id"])
        if key not in skipped:
            continue
        if prev_skipped.get(key) == skipped[key] and int(prev.get("cap") or 0) == cap:
            continue
        logger.info(
            "%s %s %s: zwrot %s dni > %s, pomijam",
            name,
            row["name"],
            row["to_level"],
            skipped[key],
            cap,
        )

    if is_max and not prev_max:
        bits = []
        for row in mines:
            bits.append(f"{row['key']} {row['level']} → {days_label(float(row['days']))} dni")
        line = f"{name}: wszystkie kopalnie na max wg sufitu {cap} dni ({', '.join(bits)})"
        logger.info("%s", line)
        try:
            logger.notify("%s", line, kind="system")
        except Exception:
            pass
    elif prev_max and not is_max:
        logger.info("%s: kopalnie znów pod sufitem %s dni", name, cap)

    planets[pid] = {"skipped": skipped, "max": is_max, "cap": cap}
    _save_state()
    return {"mines_max": is_max, "skipped": skipped, "mines": mines, "cap": cap}


def attach_mines_max(data: dict[str, Any], account: Any) -> None:
    """Dopisz chip MAX do obiektów planet w payloadzie panelu."""
    planets = data.get("planets") if isinstance(data.get("planets"), dict) else {}
    for pid, body in planets.items():
        if not isinstance(body, dict):
            continue
        planet = account.planet(str(pid)) if hasattr(account, "planet") else None
        if planet is None:
            body["mines_max"] = False
            continue
        body["mines_max"] = planet_mines_max(planet)
        body["eco_roi"] = [
            {
                "item_id": row["item_id"],
                "level": row["level"],
                "to_level": row["to_level"],
                "days": None if row["days"] == float("inf") else round(float(row["days"]), 1),
                "over": bool(row["over"]),
            }
            for row in planet_mine_rows(planet)
        ]
