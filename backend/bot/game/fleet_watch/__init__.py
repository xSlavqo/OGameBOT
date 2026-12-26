"""Podgląd flot na żywo (eventlista → pamięć → panel WWW)."""

from backend.bot.game.fleet_watch.eventbox import get_eventbox_timer, tick_eventbox
from backend.bot.game.fleet_watch.store import (
    get_fleet_key,
    get_free_fleet_slots,
    get_live_snapshot,
    get_surplus_discovery_slots,
    count_own_fleet_used,
    count_own_mission,
    get_slots,
    get_snapshot,
    incoming_cargo_by_coords,
    incoming_transports,
    landed_deliveries,
    save_fleet_slots,
)
from backend.bot.game.fleet_watch.trip_memory import sync_from_fleets
from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now, tick_fleet_watch

__all__ = [
    "get_eventbox_timer",
    "get_fleet_key",
    "get_free_fleet_slots",
    "get_live_snapshot",
    "get_surplus_discovery_slots",
    "count_own_fleet_used",
    "count_own_mission",
    "get_slots",
    "get_snapshot",
    "incoming_cargo_by_coords",
    "incoming_transports",
    "landed_deliveries",
    "refresh_eventlist_now",
    "save_fleet_slots",
    "sync_from_fleets",
    "tick_eventbox",
    "tick_fleet_watch",
]
