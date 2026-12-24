"""
Osobny plik kontroli dosyłu: logs/dispatch_audit.log (JSON w linii).

Tick, wysyłka, dolot, klik badania i budowy — żeby potem sprawdzić
zalegające surowce i spóźnione paczki.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime
from typing import Any

from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.log.logger import RetentionFileHandler

_PATH = PROJECT_DIR / "logs" / "dispatch_audit.log"
_RES = ("metal", "crystal", "deuterium")
_handler: RetentionFileHandler | None = None
_last_idle: dict[str, float] = {}


def _writer() -> RetentionFileHandler:
    global _handler
    if _handler is None:
        handler = RetentionFileHandler(_PATH, level=logging.DEBUG)
        handler.setFormatter(logging.Formatter("%(message)s"))
        _handler = handler
    return _handler


def audit(event: str, **fields: Any) -> None:
    """Jedna linia JSON. Błąd zapisu nie rusza bota."""
    try:
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        row = {
            "t": stamp,
            "unix": round(time.time(), 3),
            "ev": str(event),
        }
        row.update(fields)
        rec = logging.LogRecord(
            name="dispatch_audit",
            level=logging.INFO,
            pathname="",
            lineno=0,
            msg=f"[{stamp}] {json.dumps(row, ensure_ascii=False, default=str)}",
            args=(),
            exc_info=None,
        )
        _writer().emit(rec)
    except Exception:
        pass


def audit_every(key: str, gap_s: float, event: str, **fields: Any) -> None:
    """Ten sam powód nie częściej niż co gap_s."""
    now = time.time()
    last = float(_last_idle.get(key) or 0)
    if now - last < float(gap_s):
        return
    _last_idle[key] = now
    audit(event, **fields)


def stock_of(planet: Any) -> dict[str, int]:
    return {
        "metal": int(getattr(planet, "metal", 0) or 0),
        "crystal": int(getattr(planet, "crystal", 0) or 0),
        "deuterium": int(getattr(planet, "deuterium", 0) or 0),
    }


def caps_of(planet: Any) -> dict[str, int]:
    storage = getattr(planet, "storage", None) or {}
    seen = getattr(planet, "storage_seen", None) or {}
    out = {}
    for key in _RES:
        out[key] = int(seen.get(key) or storage.get(key) or 0)
    return out


def queue_of(planet: Any) -> list[dict[str, Any]]:
    rows = []
    for row in getattr(planet, "build_queue", None) or []:
        rows.append(
            {
                "id": int(row.get("id") or 0),
                "to": int(row.get("to") or 0),
                "paid": bool(row.get("paid")),
                "end": float(row.get("end") or 0),
            }
        )
    return rows


def dispatch_row_audit(row: dict[str, Any], *, flying: set[str] | None = None) -> dict[str, Any]:
    now = time.time()
    send_at = float(row.get("send_at") or 0)
    dest = (
        f"{int(row.get('galaxy') or 0)}:"
        f"{int(row.get('system') or 0)}:"
        f"{int(row.get('position') or 0)}"
    )
    delay_s = 0.0
    if send_at > 0:
        delay_s = round(now - send_at, 1)
    skip = str(row.get("skip_code") or row.get("skip") or "")
    if flying and dest in flying and not skip:
        skip = "tam_w_locie"
    return {
        "id": str(row.get("planet_id") or ""),
        "name": str(row.get("name") or ""),
        "skip": skip,
        "can_send": bool(row.get("can_send")),
        "send": {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
        },
        "stock": {
            "metal": int(row.get("stock_metal") or 0),
            "crystal": int(row.get("stock_crystal") or 0),
            "deuterium": int(row.get("stock_deuterium") or 0),
        },
        "cap": {
            "metal": int(row.get("cap_metal") or 0),
            "crystal": int(row.get("cap_crystal") or 0),
            "deuterium": int(row.get("cap_deuterium") or 0),
        },
        "cost": {
            "metal": int(row.get("cost_metal") or 0),
            "crystal": int(row.get("cost_crystal") or 0),
            "deuterium": int(row.get("cost_deuterium") or 0),
        },
        "research": str(row.get("research_label") or ""),
        "research_need": {
            "metal": int(row.get("research_metal") or 0),
            "crystal": int(row.get("research_crystal") or 0),
            "deuterium": int(row.get("research_deuterium") or 0),
        },
        "build_need": {
            "metal": int(row.get("build_need_metal") or row.get("cost_metal") or 0),
            "crystal": int(row.get("build_need_crystal") or row.get("cost_crystal") or 0),
            "deuterium": int(row.get("build_need_deuterium") or row.get("cost_deuterium") or 0),
        },
        "remain_s": round(float(row.get("remain_s") or 0), 1),
        "eta_s": int(row.get("eta_s") or 0),
        "send_at": send_at,
        "delay_s": delay_s,
        "dest": dest,
        "priority": str(row.get("priority") or ""),
    }
