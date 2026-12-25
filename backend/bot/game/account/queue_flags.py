"""Flagi planet z ustawień — liść, bez schedule / dispatch / autobuild."""

from __future__ import annotations

from backend.bot.core.state.settings import settings


def planet_queue_enabled(planet_id: str) -> bool:
    """False = plan się liczy, bot nie klika kolejki na tej planecie."""
    paused = settings.autobuild_paused_planets
    if not isinstance(paused, (list, tuple)):
        return True
    pid = str(planet_id or "")
    return pid not in {str(item) for item in paused}
