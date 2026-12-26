"""
Raporty ekspo ze skrzynki wiadomości.

Deduplikacja po msg_id → runtime/expo_reports.json.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.expeditions.compose import SHIP_META

PROJECT_DIR = Path(__file__).resolve().parents[4]
REPORTS_PATH = PROJECT_DIR / "runtime" / "expo_reports.json"

_RECENT_MAX = 2000

SHIP_LABELS = {sid: meta["short"] for sid, meta in SHIP_META.items()}


def coords_position(coords: Any) -> int:
    """Pozycja z 'G:S:P' albo '[G:S:P]'. 0 gdy brak."""
    text = str(coords or "").strip().strip("[]").replace(" ", "")
    parts = text.split(":")
    if len(parts) < 3:
        return 0
    try:
        return int(parts[2])
    except (TypeError, ValueError):
        return 0


def is_expedition_coords(coords: Any) -> bool:
    """Raport ekspedycji — tylko pozycja 16."""
    return coords_position(coords) == 16


def is_lf_junk_report(report: dict[str, Any] | None) -> bool:
    """Stare odkrycia FŻ: unknown z pozycji 1–15."""
    if not isinstance(report, dict):
        return False
    result = str(report.get("result") or "").strip() or "unknown"
    pos = coords_position(report.get("coords"))
    return result == "unknown" and 1 <= pos <= 15


def keep_expedition_report(report: dict[str, Any] | None) -> bool:
    """Do statystyk / expo_reports: pozycja :16 i nie śmieć FŻ."""
    if not isinstance(report, dict):
        return False
    if is_lf_junk_report(report):
        return False
    return is_expedition_coords(report.get("coords"))

_lock = threading.RLock()
_reports: list[dict[str, Any]] = []
_by_id: set[str] = set()
_loaded = False


def add_if_new(report: dict[str, Any]) -> bool:
    """Dopisz raport jeśli msg_id nowe. Zwraca True gdy zapisano."""
    msg_id = str(report.get("msg_id") or "").strip()
    if not msg_id:
        return False
    if not keep_expedition_report(report):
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
    """Dodaj wiele; zwraca tylko nowe (do sumy łupu fali)."""
    return [r for r in reports if add_if_new(r)]


_RESULT_LABELS = {
    "ressources": "zasoby",
    "resources": "zasoby",
    "shipwrecks": "statki",
    "ships": "statki",
    "darkmatter": "DM",
    "nothing": "nic",
    "navigation": "nawigacja",
    "fleetLost": "strata",
    "combatAliens": "obcy",
    "combatPirates": "piraci",
    "trader": "handlarz",
    "items": "przedmiot",
}


def short_num(n: int) -> str:
    """1234567 → 1.2M, 64000 → 64k."""
    n = int(n or 0)
    if abs(n) >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if abs(n) >= 1_000:
        return f"{n / 1_000:.0f}k"
    return str(n)


def format_loot(stats: dict[str, Any]) -> str:
    """Wynik aggregate_stats → linie tekstu na Discord."""
    res = stats.get("resources") or {}
    lines = [
        f"M {short_num(res.get('metal', 0))} | K {short_num(res.get('crystal', 0))}"
        f" | D {short_num(res.get('deuterium', 0))} | DM {short_num(stats.get('dark_matter', 0))}"
    ]
    ships = stats.get("ships") or {}
    if ships:
        lines.append("Statki: " + ", ".join(f"{k}+{v}" for k, v in ships.items()))
    by_result = stats.get("by_result") or {}
    if by_result:
        parts = sorted(by_result.items(), key=lambda kv: -kv[1])
        lines.append(
            "Wyniki: " + ", ".join(f"{n} {_RESULT_LABELS.get(k, k)}" for k, n in parts)
        )
    return "\n".join(lines)


def get_recent_reports(limit: int = 200) -> list[dict[str, Any]]:
    with _lock:
        _ensure_loaded()
        return [dict(r) for r in _reports[: max(0, int(limit))]]


def get_all_reports() -> list[dict[str, Any]]:
    with _lock:
        _ensure_loaded()
        return [dict(r) for r in _reports]


def clear_reports() -> int:
    """Wyzeruj statystyki ekspo (nowy świat). Zwraca ile było raportów."""
    with _lock:
        _ensure_loaded()
        n = len(_reports)
        _reports.clear()
        _by_id.clear()
        _persist()
        return n


def aggregate_stats(
    reports: list[dict[str, Any]] | None = None,
    *,
    period: str = "all",
    now_ts: float | None = None,
) -> dict[str, Any]:
    """
    Podsumowanie dla okresu.
    period: today | yesterday | days2 | week | month | all
    """
    with _lock:
        _ensure_loaded()
        rows = [dict(r) for r in (reports if reports is not None else _reports)]

    now = float(now_ts if now_ts is not None else time.time())
    rows = [r for r in rows if keep_expedition_report(r)]
    filtered = filter_by_period(rows, period, now_ts=now)

    by_result: dict[str, int] = {}
    metal = crystal = deuterium = dark_matter = 0
    ships_sum: dict[str, int] = {}
    with_loot = 0
    nav_faster = 0
    nav_slower = 0

    for r in filtered:
        result = str(r.get("result") or "unknown")
        by_result[result] = by_result.get(result, 0) + 1

        res = r.get("resources") or {}
        m = int(res.get("metal") or 0)
        c = int(res.get("crystal") or 0)
        d = int(res.get("deuterium") or 0)
        dm = int(r.get("dark_matter") or 0)
        metal += m
        crystal += c
        deuterium += d
        dark_matter += dm

        ships = r.get("ships") or {}
        names = r.get("ship_names") if isinstance(r.get("ship_names"), dict) else {}
        gained = False
        if isinstance(ships, dict):
            for sid, amount in ships.items():
                n = int(amount or 0)
                if n <= 0:
                    continue
                gained = True
                try:
                    label = SHIP_LABELS.get(int(sid), "")
                except (TypeError, ValueError):
                    label = ""
                label = label or str(names.get(str(sid)) or "").strip() or str(sid)
                ships_sum[label] = ships_sum.get(label, 0) + n

        if m or c or d or dm or gained:
            with_loot += 1

        nav = r.get("navigation")
        if isinstance(nav, dict):
            mult = float(nav.get("returnTimeMultiplier") or 1)
            hours = float(nav.get("returnTimeAbsoluteIncreaseHours") or 0)
            if hours > 0 or mult > 1:
                nav_slower += 1
            elif mult < 1:
                nav_faster += 1

    return {
        "period": period,
        "reports": len(filtered),
        "with_loot": with_loot,
        "by_result": dict(sorted(by_result.items())),
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
        },
        "dark_matter": dark_matter,
        "ships": {
            k: ships_sum[k] for k in sorted(ships_sum.keys()) if ships_sum[k]
        },
        "navigation": {
            "faster": nav_faster,
            "slower": nav_slower,
        },
    }


def filter_by_period(
    reports: list[dict[str, Any]],
    period: str,
    *,
    now_ts: float | None = None,
) -> list[dict[str, Any]]:
    """Filtr listy raportów po okresie (czas lokalny)."""
    p = str(period or "all").strip().lower()
    if p in ("", "all", "wszystko"):
        return list(reports)

    now = datetime.fromtimestamp(float(now_ts if now_ts is not None else time.time()))
    start_of_today = now.replace(hour=0, minute=0, second=0, microsecond=0)

    if p in ("today", "dziś", "dzis"):
        start = start_of_today
        end = start_of_today + timedelta(days=1)
    elif p in ("yesterday", "ostatni_dzień", "ostatni_dzien", "day1"):
        start = start_of_today - timedelta(days=1)
        end = start_of_today
    elif p in ("days2", "2dni", "2_dni"):
        start = start_of_today - timedelta(days=2)
        end = start_of_today + timedelta(days=1)
    elif p in ("week", "tydzień", "tydzien", "7d"):
        start = start_of_today - timedelta(days=7)
        end = start_of_today + timedelta(days=1)
    elif p in ("month", "miesiąc", "miesiac", "30d"):
        start = start_of_today - timedelta(days=30)
        end = start_of_today + timedelta(days=1)
    else:
        return list(reports)

    start_ts = start.timestamp()
    end_ts = end.timestamp()
    out: list[dict[str, Any]] = []
    for r in reports:
        ts = float(r.get("ts") or 0)
        if start_ts <= ts < end_ts:
            out.append(r)
    return out


def _normalize(report: dict[str, Any]) -> dict[str, Any]:
    resources = report.get("resources") if isinstance(report.get("resources"), dict) else {}
    ships_raw = report.get("ships") if isinstance(report.get("ships"), dict) else {}
    ships: dict[str, int] = {}
    for k, v in ships_raw.items():
        try:
            n = int(v or 0)
        except (TypeError, ValueError):
            continue
        if n:
            ships[str(k)] = n

    nav = report.get("navigation")
    if nav is not None and not isinstance(nav, dict):
        nav = None

    return {
        "msg_id": str(report.get("msg_id") or "").strip(),
        "ts": int(report.get("ts") or 0),
        "coords": str(report.get("coords") or "").strip(),
        "result": str(report.get("result") or "unknown").strip() or "unknown",
        "resources": {
            "metal": int(resources.get("metal") or 0),
            "crystal": int(resources.get("crystal") or 0),
            "deuterium": int(resources.get("deuterium") or 0),
        },
        "dark_matter": int(report.get("dark_matter") or 0),
        "ships": ships,
        "ship_names": {
            str(k): str(v)
            for k, v in (
                report.get("ship_names") if isinstance(report.get("ship_names"), dict) else {}
            ).items()
            if v
        },
        "navigation": nav,
        "depletion": int(report.get("depletion") or 0),
        "size": int(report.get("size") or 0),
    }


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    raw = load_file(REPORTS_PATH)
    rows = raw.get("reports") if isinstance(raw, dict) else None
    cleaned: list[dict[str, Any]] = []
    seen: set[str] = set()
    dropped = 0
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, dict):
                continue
            msg_id = str(row.get("msg_id") or "").strip()
            if not msg_id or msg_id in seen:
                continue
            if not keep_expedition_report(row):
                dropped += 1
                continue
            seen.add(msg_id)
            cleaned.append(_normalize(row))
    _reports.clear()
    _reports.extend(cleaned[:_RECENT_MAX])
    _rebuild_ids()
    _loaded = True
    if dropped:
        _persist()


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
