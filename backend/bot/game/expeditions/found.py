"""Licznik statków znalezionych przez ekspo od ostatniego odlotu FS z księżyca ekspo."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.expeditions.compose import SHIP_META

SHIP_LABELS = {sid: meta["short"] for sid, meta in SHIP_META.items()}


def found_path() -> Path:
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "expo_found.json"


def _blank() -> dict[str, Any]:
    return {
        "period_started_at": 0.0,
        "ships": {},
        "seen": [],
        "prev": {},
        "last_fs_depart_at": 0.0,
        "last_fs_took": {},
    }


def load_found() -> dict[str, Any]:
    data = load_file(found_path())
    if not isinstance(data, dict) or not data:
        return _blank()
    out = _blank()
    out.update(data)
    if not isinstance(out.get("ships"), dict):
        out["ships"] = {}
    if not isinstance(out.get("seen"), list):
        out["seen"] = []
    if not isinstance(out.get("prev"), dict):
        out["prev"] = {}
    if not isinstance(out.get("last_fs_took"), dict):
        out["last_fs_took"] = {}
    return out


def save_found(data: dict[str, Any]) -> None:
    save_file_atomic(found_path(), data)


def _add_ships(dst: dict[str, int], ships: dict[Any, Any] | None) -> dict[str, int]:
    out = {str(k): int(v or 0) for k, v in (dst or {}).items() if int(v or 0) > 0}
    for key, val in (ships or {}).items():
        try:
            sid = int(key)
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[str(sid)] = int(out.get(str(sid)) or 0) + n
    return out


def add_found_ships(
    ships: dict[Any, Any] | None,
    *,
    seen_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Dopisz znalezione statki. seen_id chroni przed podwójnym liczeniem."""
    data = load_found()
    sid = str(seen_id or "").strip()
    seen = [str(x) for x in (data.get("seen") or [])]
    if sid and sid in seen:
        return data
    gained = {}
    for key, val in (ships or {}).items():
        try:
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            gained[key] = n
    if not gained:
        return data
    moment = time.time() if now is None else float(now)
    if float(data.get("period_started_at") or 0) <= 0:
        data["period_started_at"] = moment
    data["ships"] = _add_ships(data.get("ships") or {}, gained)
    if sid:
        seen.append(sid)
        data["seen"] = seen[-200:]
    save_found(data)
    return data


def on_fs_depart(
    origin_id: str,
    expo_id: str,
    took_ships: dict[Any, Any] | None,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Odlot FS z księżyca ekspo zeruje licznik. Inny księżyc — bez zmian."""
    if str(origin_id or "") != str(expo_id or ""):
        return load_found()
    moment = time.time() if now is None else float(now)
    data = load_found()
    took = {}
    for key, val in (took_ships or {}).items():
        try:
            sid = int(key)
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            took[str(sid)] = n
    data["prev"] = {
        "ships": dict(data.get("ships") or {}),
        "from": float(data.get("period_started_at") or 0),
        "to": moment,
        "fs_took": took,
        "fs_depart_at": moment,
    }
    data["ships"] = {}
    data["seen"] = []
    data["period_started_at"] = moment
    data["last_fs_depart_at"] = moment
    data["last_fs_took"] = took
    save_found(data)
    return data


def ships_with_labels(raw: dict[Any, Any] | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for key, val in (raw or {}).items():
        try:
            sid = int(key)
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if n <= 0:
            continue
        out[SHIP_LABELS.get(sid, str(sid))] = n
    return out
