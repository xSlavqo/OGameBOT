"""Statystyki wypraw z pełnej historii raportów. Cache, bez limitu 300."""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from typing import Any

_CACHE: dict[str, Any] = {"key": None, "payload": None}
_BATTLESHIP = 215
_PANCERNIK_IDS = {215, "215", "Pancernik", "pancernik"}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _day_key(ts: float) -> str:
    return datetime.fromtimestamp(float(ts)).strftime("%Y-%m-%d")


def _day_label(day: str) -> str:
    try:
        dt = datetime.strptime(day, "%Y-%m-%d")
    except ValueError:
        return day
    return dt.strftime("%d.%m")


def _outcome_bucket(result: str) -> str:
    key = str(result or "").strip()
    if key in ("ressources", "resources"):
        return "surowce"
    if key in ("shipwrecks", "ships"):
        return "statki"
    if key == "nothing":
        return "nic"
    if key in ("combatPirates", "combatAliens", "pirates", "aliens"):
        return "piraci/obcy"
    if key in ("fleetLost", "fleet_lost"):
        return "utrata floty"
    return "inne"


def _ship_id(raw: Any) -> int:
    try:
        return int(raw)
    except (TypeError, ValueError):
        return 0


def _is_pancernik(sid: Any, names: dict[str, Any] | None = None) -> bool:
    if sid in _PANCERNIK_IDS or _ship_id(sid) == _BATTLESHIP:
        return True
    label = str((names or {}).get(str(sid)) or "").strip().lower()
    return label == "pancernik"


def _history_start(reports: list[dict[str, Any]]) -> float | None:
    stamps = [_int(row.get("ts")) for row in reports if _int(row.get("ts")) > 0]
    if not stamps:
        return None
    return float(min(stamps))


def _gap_note(history_start: float | None, range_start: float) -> str:
    if history_start is None:
        return "brak danych"
    if history_start > range_start + 3600:
        return "brak danych przed " + datetime.fromtimestamp(history_start).strftime("%d.%m")
    return ""


def build_stats(days: int = 7, *, now: float | None = None) -> dict[str, Any]:
    """Łup, statki, wyniki i wartość FS za 7 albo 30 dni."""
    from backend.bot.game.expeditions.compose import SHIP_META
    from backend.bot.game.expeditions.reports import get_all_reports, keep_expedition_report
    from backend.bot.game.fleet.fs_value_history import load_history

    span = 30 if int(days or 7) >= 30 else 7
    moment = time.time() if now is None else float(now)
    reports = [row for row in get_all_reports() if keep_expedition_report(row)]
    history = load_history()
    last_ts = max((_int(row.get("ts")) for row in reports), default=0)
    cache_key = (
        span,
        len(reports),
        last_ts,
        len(history.get("points") or []),
        _int((history.get("points") or [{}])[-1].get("arr_at") if history.get("points") else 0),
        int(moment) // 30,
    )
    if _CACHE.get("key") == cache_key and isinstance(_CACHE.get("payload"), dict):
        return dict(_CACHE["payload"])

    today = datetime.fromtimestamp(moment).replace(hour=0, minute=0, second=0, microsecond=0)
    range_start_dt = today - timedelta(days=span - 1)
    range_start = range_start_dt.timestamp()
    range_end = (today + timedelta(days=1)).timestamp()
    days_list = [(range_start_dt + timedelta(days=i)).strftime("%Y-%m-%d") for i in range(span)]

    loot = {day: {"metal": 0, "crystal": 0, "deuterium": 0} for day in days_list}
    ships_day = {day: {"pancernik": 0, "other": 0, "other_by": {}} for day in days_list}
    outcomes = {
        "surowce": 0,
        "statki": 0,
        "nic": 0,
        "piraci/obcy": 0,
        "utrata floty": 0,
        "inne": 0,
    }
    used = 0
    pancernik_sum = 0
    for row in reports:
        ts = _int(row.get("ts"))
        if ts < range_start or ts >= range_end:
            continue
        used += 1
        day = _day_key(ts)
        if day not in loot:
            continue
        res = row.get("resources") if isinstance(row.get("resources"), dict) else {}
        loot[day]["metal"] += max(0, _int(res.get("metal")))
        loot[day]["crystal"] += max(0, _int(res.get("crystal")))
        loot[day]["deuterium"] += max(0, _int(res.get("deuterium")))
        names = row.get("ship_names") if isinstance(row.get("ship_names"), dict) else {}
        bag = row.get("ships") if isinstance(row.get("ships"), dict) else {}
        for sid, amount in bag.items():
            n = max(0, _int(amount))
            if n <= 0:
                continue
            if _is_pancernik(sid, names):
                ships_day[day]["pancernik"] += n
                pancernik_sum += n
                continue
            ships_day[day]["other"] += n
            try:
                label = str((SHIP_META.get(int(sid)) or {}).get("short") or "")
            except (TypeError, ValueError):
                label = ""
            label = label or str(names.get(str(sid)) or sid)
            other_by = ships_day[day]["other_by"]
            other_by[label] = int(other_by.get(label) or 0) + n
        outcomes[_outcome_bucket(str(row.get("result") or ""))] += 1

    loot_sum = {
        "metal": sum(loot[day]["metal"] for day in days_list),
        "crystal": sum(loot[day]["crystal"] for day in days_list),
        "deuterium": sum(loot[day]["deuterium"] for day in days_list),
    }
    loot_avg = {key: (loot_sum[key] / span) for key in loot_sum}
    total_out = sum(outcomes.values()) or 0
    outcome_rows = []
    for name, count in outcomes.items():
        pct = (100.0 * count / total_out) if total_out else 0.0
        outcome_rows.append({"name": name, "count": count, "pct": round(pct, 1)})

    history_start = _history_start(reports)
    gap = _gap_note(history_start, range_start)
    fs_points = []
    for row in history.get("points") or []:
        arr = float(row.get("arr_at") or 0)
        if arr < range_start or arr >= range_end:
            continue
        fs_points.append(
            {
                "arr_at": arr,
                "metal_eq": float(row.get("metal_eq") or 0),
                "fleet_id": str(row.get("fleet_id") or ""),
            }
        )
    started = history.get("started_at")
    fs_note = ""
    if not (history.get("points") or []):
        fs_note = "zbieram dane od " + datetime.fromtimestamp(moment).strftime("%d.%m %H:%M")
    elif started:
        fs_note = "zbieram dane od " + datetime.fromtimestamp(float(started)).strftime("%d.%m %H:%M")

    payload = {
        "ok": True,
        "days": span,
        "from": range_start,
        "to": range_end,
        "reports": used,
        "history_from": history_start,
        "history_from_label": datetime.fromtimestamp(history_start).strftime("%d.%m") if history_start else "",
        "gap_note": gap,
        "loot_days": [
            {
                "day": day,
                "label": _day_label(day),
                "metal": loot[day]["metal"],
                "crystal": loot[day]["crystal"],
                "deuterium": loot[day]["deuterium"],
            }
            for day in days_list
        ],
        "loot_sum": loot_sum,
        "loot_avg": loot_avg,
        "ships_days": [
            {
                "day": day,
                "label": _day_label(day),
                "pancernik": ships_day[day]["pancernik"],
                "other": ships_day[day]["other"],
                "other_by": ships_day[day]["other_by"],
            }
            for day in days_list
        ],
        "pancernik_sum": pancernik_sum,
        "outcomes": outcome_rows,
        "fs_points": fs_points,
        "fs_note": fs_note,
        "fs_started_at": started,
    }
    _CACHE["key"] = cache_key
    _CACHE["payload"] = dict(payload)
    return payload


def clear_stats_cache() -> None:
    _CACHE["key"] = None
    _CACHE["payload"] = None
