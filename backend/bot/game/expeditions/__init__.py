"""Ekspedycje — fala wysyłek po powrocie wszystkich."""

from __future__ import annotations

from typing import Any

__all__ = ["expeditions_busy", "get_expedition_timer", "tick_expeditions"]


def __getattr__(name: str) -> Any:
    if name == "tick_expeditions":
        from backend.bot.game.expeditions.tick import tick_expeditions

        return tick_expeditions
    if name == "get_expedition_timer":
        from backend.bot.game.expeditions.tick import get_expedition_timer

        return get_expedition_timer
    if name == "expeditions_busy":
        from backend.bot.game.expeditions.tick import expeditions_busy

        return expeditions_busy
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
