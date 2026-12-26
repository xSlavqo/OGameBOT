"""Dzienne podsumowanie ekspo na Discord — po północy, raz na dzień."""

from __future__ import annotations

import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.expeditions.lf_reports import aggregate_lf_stats, daily_lf_line
from backend.bot.game.expeditions.reports import aggregate_stats, format_loot
from backend.bot.log import logger

PROJECT_DIR = Path(__file__).resolve().parents[4]
STATE_PATH = PROJECT_DIR / "runtime" / "daily_summary.json"

# losowe opóźnienie po północy (żeby nie strzelać co do sekundy)
_send_after: float | None = None


def tick_daily_summary() -> None:
    """Pierwszy tick nowego dnia (+1–10 min) → podsumowanie wczoraj."""
    global _send_after
    today = date.today().isoformat()
    if str(load_file(STATE_PATH).get("last_day") or "") == today:
        return

    now = time.time()
    if _send_after is None:
        _send_after = now + random.uniform(60.0, 600.0)
        return
    if now < _send_after:
        return
    _send_after = None

    stats = aggregate_stats(period="yesterday")
    lf_stats = aggregate_lf_stats(period="yesterday")
    save_file_atomic(STATE_PATH, {"last_day": today})
    text = build_daily_summary_text(stats, lf_stats)
    if not text:
        return

    logger.notify(text, kind="daily")


def build_daily_summary_text(
    stats: dict[str, Any],
    lf_stats: dict[str, Any] | None = None,
    *,
    day_label: str | None = None,
) -> str:
    """Tekst embeda dnia: ekspo + opcjonalna linijka FŻ. Pusto gdy nic nie było."""
    expo_n = int((stats or {}).get("reports") or 0)
    lf_line = daily_lf_line(lf_stats or {})
    if expo_n <= 0 and not lf_line:
        return ""
    yesterday = day_label or (datetime.now() - timedelta(days=1)).strftime("%d.%m")
    lines = [f"**Podsumowanie {yesterday}** — {expo_n} ekspedycji"]
    if expo_n > 0:
        lines.append(format_loot(stats))
    if lf_line:
        lines.append(lf_line)
    return "\n".join(lines)
