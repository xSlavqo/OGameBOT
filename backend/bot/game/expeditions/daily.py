"""Dzienne podsumowanie ekspo na Discord — po północy, raz na dzień."""

from __future__ import annotations

import random
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from backend.bot.core.state.json_io import load_file, save_file_atomic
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
    save_file_atomic(STATE_PATH, {"last_day": today})
    if int(stats.get("reports") or 0) <= 0:
        return

    yesterday = (datetime.now() - timedelta(days=1)).strftime("%d.%m")
    logger.notify(
        "**Podsumowanie %s** — %s ekspedycji\n%s",
        yesterday,
        stats["reports"],
        format_loot(stats),
        kind="daily",
    )
