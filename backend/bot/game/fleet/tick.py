"""Runda dosyłu: ranking paczek (okno lotu), 1 lot TAM na planetę, stop bez pełnego zapasu.

Gdy ekspo włączone: dosył dopiero gdy wszystkie sloty ekspo są w locie.
Transportery na wspólnym hubie: N ekspo + 1 część na dosył (compose.split_expo_keep_dispatch).
Ekspo off → dosył bez czekania na falę.
"""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import settings
from backend.bot.game.account.dispatch import (
    find_hub,
    outbound_transport_dests,
    preview_all,
    remember_dispatch_pack,
)
from backend.bot.game.expeditions.ui import open_fleet_page, switch_home_planet
from backend.bot.game.fleet.send import pack_transports, scan_fleetdispatch, send_fleet
from backend.bot.game.fleet_watch import get_live_snapshot, refresh_eventlist_now
from backend.bot.log import logger

_RES = ("metal", "crystal", "deuterium")
_next_at = 0.0
_busy = False


def same_dispatch_expo_hub() -> bool:
    """Hub dosyłu i start ekspo to ten sam obiekt."""
    if not bool(settings.dispatch_enabled) or not bool(settings.expedition_enabled):
        return False
    hub = str(settings.dispatch_hub_id or "").strip()
    home = str(settings.expedition_home_planet_id or "").strip()
    return bool(hub) and hub == home


def _all_expos_in_flight() -> bool:
    """True gdy max slotów ekspo zajętych i jeszcze lecą (eta > 0)."""
    try:
        from backend.bot.game.expeditions import expeditions_busy
        from backend.bot.game.expeditions.compose import own_expedition_count
        from backend.bot.game.expeditions.tick import expedition_fill_remaining

        if expeditions_busy() or expedition_fill_remaining():
            return False
        snap = get_live_snapshot()
        expo_max = int((snap.get("counts") or {}).get("expedition_max") or 0)
        if expo_max <= 0:
            return False
        own = own_expedition_count(snap.get("trips") or [])
        return own >= expo_max
    except Exception:
        return False


def tick_dispatch(context) -> None:
    """Paczki z huba. Przy włączonym ekspo — tylko pełna fala w locie."""
    _run_dispatch(context)


def dispatch_before_wave(context) -> None:
    """Dawniej dosył przed falą. Zostawione puste — dosył po pełnym ekspo."""
    return


def _run_dispatch(context) -> None:
    global _next_at, _busy

    if not bool(settings.dispatch_enabled):
        return
    hub_id = str(settings.dispatch_hub_id or "").strip()
    if not hub_id:
        return
    if _busy:
        return
    now = time.time()
    if now < _next_at:
        return

    if bool(settings.expedition_enabled) and not _all_expos_in_flight():
        return

    from backend.bot.game.account.store import apply_landed_cargo

    account = apply_landed_cargo()
    hub = find_hub(account)
    if hub is None:
        return

    snap = get_live_snapshot()
    flying = outbound_transport_dests(snap.get("trips") or [])
    preview = preview_all(account)
    todo = []
    for row in preview.values():
        if not row.get("can_send"):
            continue
        dest = f"{int(row.get('galaxy') or 0)}:{int(row.get('system') or 0)}:{int(row.get('position') or 0)}"
        if dest in flying:
            continue
        todo.append(row)
    todo.sort(key=lambda r: int(r.get("rank") or 99))
    if not todo:
        _next_at = now + random.uniform(18.0, 28.0)
        return

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = page.url or ""
    except Exception:
        return
    if not is_game_url(url):
        return

    _busy = True
    sent = 0
    try:
        control.set_state(STATE_RUNNING, "dosył surowców")
        sent = _run_round(page, hub.id, todo)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("dosył: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False
        _next_at = time.time() + random.uniform(12.0, 22.0)
        if sent:
            logger.notify("Dosył: wysłano %s paczek z %s", sent, hub.name)


def _run_round(page, origin_id: str, todo: list[dict[str, Any]]) -> int:
    switch_home_planet(page, origin_id)
    human_delay(0.7, 0.25)
    open_fleet_page(page)
    sent = 0
    reserve = 1

    for i, row in enumerate(todo):
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()

        scan = scan_fleetdispatch(page)
        used = int(scan.get("fleetCount") or 0)
        maximum = int(scan.get("maxFleetCount") or 0)
        if maximum > 0:
            free = maximum - used
            if free <= reserve:
                logger.debug(
                    "dosył: wolne sloty %s, rezerwa %s — stop",
                    free,
                    reserve,
                )
                break

        dest = f"{int(row.get('galaxy') or 0)}:{int(row.get('system') or 0)}:{int(row.get('position') or 0)}"
        live_flying = _scan_outbound_dests(scan)
        snap_flying = outbound_transport_dests(get_live_snapshot().get("trips") or [])
        if dest in live_flying or dest in snap_flying:
            continue

        cargo = {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
        }
        if cargo["metal"] + cargo["crystal"] + cargo["deuterium"] <= 0:
            continue
        if not _hub_has_pack(scan, cargo):
            logger.debug("dosył: hub bez pełnej paczki — stop")
            break

        ships = pack_transports(
            cargo,
            scan.get("shipsOnPlanet"),
            scan.get("shipsData"),
        )
        if not ships:
            logger.debug("dosył: za mało transporterów na całą paczkę — czekam")
            break

        try:
            send_fleet(
                page,
                origin_id=origin_id,
                ships=ships,
                galaxy=int(row.get("galaxy") or 0),
                system=int(row.get("system") or 0),
                position=int(row.get("position") or 0),
                mission=3,
                target_type=1,
                speed_percent=100,
                cargo=cargo,
            )
        except Exception as exc:
            logger.error("dosył → %s: %s", row.get("name"), exc)
            break

        sent += 1
        remember_dispatch_pack(str(row.get("planet_id") or ""), row.get("orders"))
        logger.debug(
            "dosył %s → %s [%s] M%s K%s D%s ships=%s",
            origin_id,
            row.get("name"),
            dest,
            cargo["metal"],
            cargo["crystal"],
            cargo["deuterium"],
            ships,
        )
        try:
            refresh_eventlist_now(page)
        except Exception as exc:
            logger.debug("dosył eventlist: %s", exc)

        if i + 1 < len(todo):
            lo, hi = 2.0, 4.0
            deadline = time.time() + random.uniform(lo, hi)
            while time.time() < deadline:
                control.raise_if_hard_stop()
                time.sleep(0.3)

    return sent


def _hub_has_pack(scan: dict[str, Any], cargo: dict[str, int]) -> bool:
    stock = {
        "metal": int(scan.get("metalOnPlanet") or 0),
        "crystal": int(scan.get("crystalOnPlanet") or 0),
        "deuterium": int(scan.get("deuteriumOnPlanet") or 0),
    }
    for key in _RES:
        if stock[key] < int(cargo.get(key) or 0):
            return False
    return True


def _scan_outbound_dests(scan: dict[str, Any]) -> set[str]:
    out: set[str] = set()
    for ev in scan.get("events") or []:
        if int(ev.get("mission_type") or 0) != 3:
            continue
        if ev.get("return_flight"):
            continue
        dest = str(ev.get("dest_coords") or "").strip()
        dest = dest.replace("[", "").replace("]", "").replace(" ", "")
        if dest:
            out.add(dest)
    return out
