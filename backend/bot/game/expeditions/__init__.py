"""Ekspedycje — fala wysyłek po powrocie wszystkich."""

from __future__ import annotations

from typing import Any

__all__ = ["tick_expeditions"]


def __getattr__(name: str) -> Any:
    if name == "tick_expeditions":
        from backend.bot.game.expeditions.tick import tick_expeditions

        return tick_expeditions
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
