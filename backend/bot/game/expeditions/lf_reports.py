"""
Raporty odkryć Form Życia (wiadomość 61).

Deduplikacja po msg_id → runtime/lf_discovery_reports.json.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.expeditions.reports import filter_by_period, short_num

PROJECT_DIR = Path(__file__).resolve().parents[4]
REPORTS_PATH = PROJECT_DIR / "runtime" / "lf_discovery_reports.json"

_RECENT_MAX = 2000

RESULT_ARTIFACTS = "artifacts"
RESULT_LIFEFORM_XP = "lifeform_xp"
RESULT_SHIP_LOST = "ship_lost"
RESULT_NOTHING = "nothing"

KNOWN_RACES = ("Ludzie", "Rock'talowie", "Mechy", "Kaeleshowie")
ARTIFACT_SIZES = ("normal", "big", "huge")

_lock = threading.RLock()
_reports: list[dict[str, Any]] = []
_by_id: set[str] = set()
_loaded = False


def parse_raw_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """Surowy wiersz DOM (messagetype 61) → raport FŻ."""
    if not isinstance(item, dict):
        return None
    msg_id = str(item.get("msg_id") or "").strip()
    if not msg_id:
        return None

    ts = _parse_ts(item)
    coords = str(item.get("coords") or "").strip()
    dtype = str(item.get("discoverytype") or "").strip().lower()
    already = str(item.get("lifeformalreadyowned") or "").strip()

    result = RESULT_NOTHING
    artifacts_found = 0
    artifacts_size = ""
    lifeform_id = ""
    lifeform_name = ""
    xp_gained = 0
    ships_lost = 0

    if dtype == "artifacts":
        result = RESULT_ARTIFACTS
        artifacts_found = _as_int(item.get("artifactsfound"))
        artifacts_size = _norm_size(item.get("artifactssize"))
    elif dtype == "ship-lost":
        result = RESULT_SHIP_LOST
        ships_lost = 1
    elif dtype == "lifeform-xp" or already == "0":
        result = RESULT_LIFEFORM_XP
        lifeform_id = str(item.get("lifeform") or "").strip()
        lifeform_name = str(item.get("lifeformdiscovered") or "").strip()
        xp_gained = _as_int(item.get("lifeformgainedexperience"))
    elif not dtype:
        result = RESULT_NOTHING
    else:
        result = RESULT_NOTHING

    return {
        "msg_id": msg_id,
        "ts": ts,
        "coords": coords,
        "result": result,
        "discoverytype": dtype,
        "artifacts_found": artifacts_found,
        "artifacts_size": artifacts_size,
        "lifeform_id": lifeform_id,
        "lifeform_name": lifeform_name,
        "xp_gained": xp_gained,
        "ships_lost": ships_lost,
        "lifeform_already_owned": already,
    }


def add_if_new(report: dict[str, Any]) -> bool:
    """Dopisz raport jeśli msg_id nowe. Zwraca True gdy zapisano."""
    msg_id = str(report.get("msg_id") or "").strip()
    if not msg_id:
        return False
    with _lock:
        _ensure_loaded()
        if msg_id in _by_id:
            return False
        row = _normalize(report)
        _reports.insert(0, row)
        _by_id.add(msg_id)
        del _reports[_RECENT_MAX:]
        _rebuild_ids()
        _persist()
        return True


def add_many(reports: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Dodaj wiele; zwraca tylko nowe."""
    return [r for r in reports if add_if_new(r)]


def get_recent_reports(limit: int = 200) -> list[dict[str, Any]]:
    with _lock:
        _ensure_loaded()
        return [dict(r) for r in _reports[: max(0, int(limit))]]


def get_all_reports() -> list[dict[str, Any]]:
    with _lock:
        _ensure_loaded()
        return [dict(r) for r in _reports]


def clear_reports() -> int:
    """Wyzeruj raporty FŻ. Zwraca ile było."""
    with _lock:
        _ensure_loaded()
        n = len(_reports)
        _reports.clear()
        _by_id.clear()
        _persist()
        return n


def aggregate_lf_stats(
    reports: list[dict[str, Any]] | None = None,
    *,
    period: str = "all",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """
    Podsumowanie odkryć FŻ dla okresu.
    period: today | yesterday | days2 | week | month | all
    """
    with _lock:
        _ensure_loaded()
        rows = [dict(r) for r in (reports if reports is not None else _reports)]

    now = float(now_ts if now_ts is not None else time.time())
    filtered = filter_by_period(rows, period, now_ts=now)

    by_result = {
        RESULT_ARTIFACTS: 0,
        RESULT_LIFEFORM_XP: 0,
        RESULT_SHIP_LOST: 0,
        RESULT_NOTHING: 0,
    }
    artifacts_total = 0
    artifacts_by_size = {size: 0 for size in ARTIFACT_SIZES}
    xp_total = 0
    xp_by_race: dict[str, dict[str, int]] = {}
    ships_lost = 0

    for r in filtered:
        result = str(r.get("result") or RESULT_NOTHING).strip() or RESULT_NOTHING
        if result not in by_result:
            by_result[result] = 0
        by_result[result] = by_result.get(result, 0) + 1

        found = _as_int(r.get("artifacts_found"))
        if found > 0 or result == RESULT_ARTIFACTS:
            artifacts_total += found
            size = _norm_size(r.get("artifacts_size")) or "normal"
            if size not in artifacts_by_size:
                artifacts_by_size[size] = 0
            artifacts_by_size[size] += found

        xp = _as_int(r.get("xp_gained"))
        race = str(r.get("lifeform_name") or "").strip()
        if result == RESULT_LIFEFORM_XP or xp > 0 or race:
            xp_total += xp
            key = race or "?"
            slot = xp_by_race.get(key)
            if slot is None:
                slot = {"xp": 0, "hits": 0}
                xp_by_race[key] = slot
            slot["xp"] += xp
            slot["hits"] += 1

        ships_lost += _as_int(r.get("ships_lost"))

    return {
        "period": period,
        "total_runs": len(filtered),
        "by_result": by_result,
        "artifacts_total": artifacts_total,
        "artifacts_by_size": artifacts_by_size,
        "xp_total": xp_total,
        "xp_by_race": xp_by_race,
        "ships_lost": ships_lost,
    }


def format_lf_loot(stats: dict[str, Any]) -> str:
    """Wynik aggregate_lf_stats → krótki tekst na Discord."""
    runs = int(stats.get("total_runs") or 0)
    artifacts = int(stats.get("artifacts_total") or 0)
    xp = int(stats.get("xp_total") or 0)
    lost = int(stats.get("ships_lost") or 0)
    parts = [f"{runs} lotów", f"+{short_num(artifacts)} artefaktów", f"+{short_num(xp)} XP"]

    by_size = stats.get("artifacts_by_size") or {}
    size_bits = [
        f"{size} {int(by_size.get(size) or 0)}"
        for size in ARTIFACT_SIZES
        if int(by_size.get(size) or 0) > 0
    ]
    if size_bits:
        parts.append("(" + ", ".join(size_bits) + ")")

    race_bits = _race_xp_bits(stats.get("xp_by_race") or {})
    if race_bits:
        parts.append("XP: " + ", ".join(race_bits))
    if lost:
        parts.append(f"strata {lost} Pionier" + ("ów" if lost != 1 else "a"))
    return ", ".join(parts)


def daily_lf_line(stats: dict[str, Any]) -> str:
    """Jedna linijka do podsumowania dnia. Pusto gdy nie było lotów 61."""
    if int(stats.get("total_runs") or 0) <= 0:
        return ""
    return "Odkrycia FŻ: " + format_lf_loot(stats)


def _race_xp_bits(xp_by_race: dict[str, Any]) -> list[str]:
    ordered: list[str] = []
    seen: set[str] = set()
    for name in KNOWN_RACES:
        slot = xp_by_race.get(name)
        if not isinstance(slot, dict):
            continue
        xp = int(slot.get("xp") or 0)
        hits = int(slot.get("hits") or 0)
        if xp or hits:
            ordered.append(f"{name} +{short_num(xp)}")
            seen.add(name)
    for name, slot in xp_by_race.items():
        if name in seen or not isinstance(slot, dict):
            continue
        xp = int(slot.get("xp") or 0)
        hits = int(slot.get("hits") or 0)
        if xp or hits:
            ordered.append(f"{name} +{short_num(xp)}")
    return ordered


def _normalize(report: dict[str, Any]) -> dict[str, Any]:
    result = str(report.get("result") or RESULT_NOTHING).strip() or RESULT_NOTHING
    return {
        "msg_id": str(report.get("msg_id") or "").strip(),
        "ts": int(report.get("ts") or 0),
        "coords": str(report.get("coords") or "").strip(),
        "result": result,
        "discoverytype": str(report.get("discoverytype") or "").strip(),
        "artifacts_found": _as_int(report.get("artifacts_found")),
        "artifacts_size": _norm_size(report.get("artifacts_size")),
        "lifeform_id": str(report.get("lifeform_id") or "").strip(),
        "lifeform_name": str(report.get("lifeform_name") or "").strip(),
        "xp_gained": _as_int(report.get("xp_gained")),
        "ships_lost": _as_int(report.get("ships_lost")),
        "lifeform_already_owned": str(report.get("lifeform_already_owned") or "").strip(),
    }


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    raw = load_file(REPORTS_PATH)
    rows = raw.get("reports") if isinstance(raw, dict) else None
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            msg_id = str(row.get("msg_id") or "").strip()
            if not msg_id or msg_id in seen:
                continue
            seen.add(msg_id)
            cleaned.append(_normalize(row))
    _reports.clear()
    _reports.extend(cleaned[:_RECENT_MAX])
    _rebuild_ids()
    _loaded = True


def _rebuild_ids() -> None:
    _by_id.clear()
    for r in _reports:
        mid = str(r.get("msg_id") or "")
        if mid:
            _by_id.add(mid)


def _persist() -> None:
    save_file_atomic(
        REPORTS_PATH,
        {"reports": [dict(r) for r in _reports]},
    )


def _parse_ts(item: dict[str, Any]) -> int:
    ts = 0
    try:
        ts = int(float(item.get("timestamp") or 0))
    except (TypeError, ValueError):
        ts = 0
    if ts > 0:
        return ts
    date_s = str(item.get("date") or "").strip()
    if date_s:
        try:
            from datetime import datetime

            dt = datetime.fromisoformat(date_s.replace("Z", "+00:00"))
            return int(dt.timestamp())
        except Exception:
            pass
    return int(time.time())


def _as_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except (TypeError, ValueError):
        return 0


def _norm_size(value: Any) -> str:
    size = str(value or "").strip().lower()
    if size in ARTIFACT_SIZES:
        return size
    return size
