"""Wysyłka flot — scan strony Flota + human_click."""

from __future__ import annotations

from typing import Any

__all__ = ["pack_transports", "scan_fleetdispatch", "send_fleet", "tick_dispatch"]


def __getattr__(name: str) -> Any:
    if name in ("pack_transports", "scan_fleetdispatch", "send_fleet"):
        from backend.bot.game.fleet import send as send_mod

        return getattr(send_mod, name)
    if name == "tick_dispatch":
        from backend.bot.game.fleet.tick import tick_dispatch

        return tick_dispatch
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
