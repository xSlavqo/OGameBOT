"""Podgląd flot na żywo (eventlista → pamięć → panel WWW)."""

from backend.bot.game.fleet_watch.store import (
    get_live_snapshot,
    incoming_cargo_by_coords,
    save_fleet_slots,
)
from backend.bot.game.fleet_watch.trip_memory import sync_from_fleets
from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now, tick_fleet_watch

__all__ = [
    "get_live_snapshot",
    "incoming_cargo_by_coords",
    "refresh_eventlist_now",
    "save_fleet_slots",
    "sync_from_fleets",
    "tick_fleet_watch",
]
