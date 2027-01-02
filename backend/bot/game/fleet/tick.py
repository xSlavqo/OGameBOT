"""Runda dosyłu: ranking paczek (okno lotu), 1 lot TAM na planetę, stop bez pełnego zapasu.

Gdy ekspo włączone: dosył dopiero gdy wszystkie sloty ekspo są w locie.
Transportery: N ekspo (compose.expo_split_keep_dispatch), także gdy dosył off.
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
    remember_dispatch_pack,
)
from backend.bot.game.account.hub_resolve import (
    get_active_expedition_home_id,
    get_active_hub_id,
    hub_in_flight,
)
from backend.bot.game.expeditions.ui import open_fleet_page, refresh_fleet_page, switch_home_planet
from backend.bot.game.fleet.send import NoDeuteriumError, pack_transports, scan_fleetdispatch, send_fleet
from backend.bot.game.fleet_watch import (
    get_live_snapshot,
    refresh_eventlist_now,
    save_fleet_slots,
)
from backend.bot.game.fleet_watch.store import get_free_fleet_slots, get_slots
from backend.bot.log import logger

_RES = ("metal", "crystal", "deuterium")
_next_at = 0.0
_busy = False
_skip_log_at = 0.0


def dispatch_busy() -> bool:
    return bool(_busy)


def _dispatch_empty_reason(rows: list) -> str:
    """Krótki powód, czemu w tej rundzie nie ma paczki."""
    skips: list[str] = []
    for row in rows or []:
        if not isinstance(row, dict) or row.get("is_hub"):
            continue
        skip = str(row.get("skip_code") or row.get("skip") or "").strip()
        if skip and skip not in skips:
            skips.append(skip)
    if not skips:
        return "brak zapotrzebowania"
    return ", ".join(skips[:4])


def _log_skip(reason: str, *args: object) -> None:
    global _skip_log_at
    now = time.time()
    if now < _skip_log_at:
        return
    _skip_log_at = now + 20.0
    logger.debug("dosył: " + reason, *args)


def same_dispatch_expo_hub() -> bool:
    """Hub dosyłu i start ekspo to ten sam obiekt."""
    if not bool(settings.dispatch_enabled) or not bool(settings.expedition_enabled):
        return False
    from backend.bot.game.account.store import load_account

    account = load_account()
    hub = get_active_hub_id(account, settings)
    home = get_active_expedition_home_id(account, settings)
    return bool(hub) and hub == home


def _eventlist_expo_used(trips: list | None) -> int:
    """Własne ekspo z eventlisty (slot zajęty, bez phase=done)."""
    n = 0
    for trip in trips or []:
        if not trip.get("is_own", True):
            continue
        if int(trip.get("mission_type") or 0) != 15:
            continue
        if str(trip.get("phase") or "") == "done":
            continue
        n += 1
    return n


def _all_expos_in_flight() -> tuple[bool, str]:
    """Pełna fala: ekspo na eventliście >= max slotów z gry."""
    try:
        from backend.bot.game.expeditions import expeditions_busy
        from backend.bot.game.expeditions.tick import expedition_fill_remaining

        if expeditions_busy() or expedition_fill_remaining():
            return False, "ekspo jeszcze wysyła falę"
        snap = get_live_snapshot()
        expo_max = int((snap.get("counts") or {}).get("expedition_max") or 0)
        used = _eventlist_expo_used(snap.get("trips") or [])
        if expo_max <= 0:
            return False, "brak max slotów ekspo"
        if used < expo_max:
            return False, f"ekspo eventlista {used}/{expo_max}"
        return True, ""
    except Exception as exc:
        return False, f"ekspo warunek: {exc}"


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
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.continuous_fs import (
        continuous_fs_on,
        dispatch_origin_id,
        dispatch_window_open,
        expeditions_ready_now,
        mark_dispatch_idle,
    )

    continuous = continuous_fs_on()
    account_now = load_account()
    if continuous:
        if not dispatch_window_open():
            _log_skip("ciągły FS w locie — dosył tylko po lądowaniu")
            return
        origin_id = dispatch_origin_id()
        if not origin_id:
            return
        from backend.bot.game.fleet.continuous_fs import expo_moon_id

        if origin_id == expo_moon_id(settings, account_now) and expeditions_ready_now():
            _log_skip("ciągły FS: najpierw ekspo")
            return
        hub_id = origin_id
    else:
        hub_id = get_active_hub_id(account_now, settings)
        if not hub_id:
            return
        if hub_in_flight(account_now):
            _log_skip("hub w locie FS — czekam na lądowanie")
            return
    if _busy:
        return
    now = time.time()
    if now < _next_at:
        return

    if bool(settings.expedition_enabled) and not continuous:
        full, why = _all_expos_in_flight()
        if not full:
            _log_skip(why)
            from backend.bot.game.account.dispatch_audit import audit_every

            audit_every("expo_wait", 20.0, "delay", why=why, wait="ekspo")
            return

    from backend.bot.game.account.store import apply_landed_cargo

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = page.url or ""
    except Exception:
        return
    if not is_game_url(url):
        return

    account = apply_landed_cargo()
    from backend.bot.game.account.dispatch import find_dispatch_origin

    hub = find_dispatch_origin(account) if continuous else find_hub(account)
    if hub is None:
        _log_skip("brak huba (księżyc nie w pasku)")
        from backend.bot.game.account.dispatch_audit import audit_every

        audit_every("no_hub", 30.0, "delay", why="brak_huba")
        if continuous:
            mark_dispatch_idle()
        return
    from backend.bot.game.fleet.alarm_fs import dispatch_dest_blocked, dispatch_paused_by_alarm

    if dispatch_paused_by_alarm(str(hub.id)):
        _log_skip("pauza — atak na hub")
        return
    from backend.bot.game.fleet.fuel_wait import fuel_wait_blocks, origin_deuterium

    if fuel_wait_blocks(str(hub.id), deuterium=origin_deuterium(str(hub.id))):
        _log_skip("czekam na deuter na hubie")
        return
    if hub.is_moon:
        from backend.bot.game.account.hub_scan import save_from_bar
        from backend.bot.game.expeditions.ui import read_resource_bar

        # Pasek księżyca tylko gdy już tu jesteśmy — bez ściągania widoku na hub.
        bar = read_resource_bar(page)
        if str((bar or {}).get("id") or "") == str(hub.id):
            save_from_bar(bar, source="dosył")
            account = apply_landed_cargo()

    snap = get_live_snapshot()
    flying = outbound_transport_dests(snap.get("trips") or [])
    from backend.bot.game.account.incoming import flying_dests_from_pending

    flying |= flying_dests_from_pending(account)
    from backend.bot.game.account.demand import (
        demand_stale_reason,
        load_planet_demand,
        refresh_planet_demand,
    )
    from backend.bot.game.account.orchestrator import plan_for_readers

    demand = load_planet_demand()
    stale = demand_stale_reason(demand, account)
    if stale:
        refresh_planet_demand(account)
        if stale == "plan sprzed confirm":
            logger.info("plan przeliczony po confirm")
    preview = (plan_for_readers(account, who="dosył") or {}).get("dispatch") or {}
    todo = []
    flat_rows = []
    for row in preview.values():
        if not isinstance(row, dict):
            continue
        flat_rows.append(row)
        follow = row.get("followup")
        if isinstance(follow, dict):
            flat_rows.append(follow)
    for row in flat_rows:
        if not row.get("can_send"):
            continue
        dest = f"{int(row.get('galaxy') or 0)}:{int(row.get('system') or 0)}:{int(row.get('position') or 0)}"
        if dest in flying:
            continue
        if dispatch_dest_blocked(str(row.get("planet_id") or "")):
            continue
        from backend.bot.game.fleet_watch.pending_transports import planet_needs_sync

        if planet_needs_sync(str(row.get("planet_id") or "")):
            continue
        from backend.bot.game.account.dispatch import planet_land_hold
        from backend.bot.game.account.store import load_account as _load_acc

        dest_planet = _load_acc().planet(str(row.get("planet_id") or ""))
        if planet_land_hold(dest_planet):
            continue
        todo.append(row)
    from backend.bot.game.account.dispatch_audit import audit, dispatch_row_audit
    from backend.bot.game.account.hub_queue import hub_pool, hub_stock

    audit(
        "tick",
        hub={
            "id": hub.id,
            "name": hub.name,
            "stock": hub_stock(account, hub),
            "pool": hub_pool(account, hub),
        },
        flying=sorted(flying),
        rows=[
            dispatch_row_audit(row, flying=flying)
            for row in flat_rows
            if not row.get("is_hub")
        ],
    )
    from backend.bot.game.account.hub_queue import line_sort_key

    now_send = time.time()
    todo = [
        row
        for row in todo
        if float(row.get("send_at") or 0) <= now_send + 45
    ]
    todo.sort(key=line_sort_key)
    todo = _merge_same_dest_lines(todo)
    if not todo:
        _log_skip("brak paczki do wysłania")
        ready = [
            dispatch_row_audit(row, flying=flying)
            for row in flat_rows
            if row.get("can_send")
        ]
        if ready:
            audit("delay", why="can_send ale send_at jeszcze nie", rows=ready)
        why = _dispatch_empty_reason(flat_rows)
        if continuous:
            from backend.bot.game.fleet.continuous_fs import (
                hub_dispatch_data_fresh,
                retry_hub_scan_for_dispatch,
            )

            fresh, fresh_why = hub_dispatch_data_fresh()
            if not fresh:
                logger.info("dosył: brak paczek (%s)", fresh_why or why)
                retry_hub_scan_for_dispatch(page, hub)
                _next_at = now + random.uniform(4.0, 8.0)
                return
        logger.info("dosył: brak paczek (%s)", why)
        _next_at = now + random.uniform(18.0, 28.0)
        if continuous:
            mark_dispatch_idle()
        return

    fleet_max = int(get_slots().get("fleet_max") or 0)
    if fleet_max > 0 and get_free_fleet_slots(reserve_fs=1) <= 0:
        _log_skip("brak wolnego slotu floty (rezerwa FS)")
        _next_at = now + random.uniform(60.0, 90.0)
        return

    _busy = True
    sent = 0
    try:
        control.set_state(STATE_RUNNING, "dosył surowców")
        sent = _run_round(page, hub, todo)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("dosył: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False
        if sent > 0:
            _next_at = time.time() + random.uniform(12.0, 22.0)
        else:
            _next_at = time.time() + random.uniform(60.0, 90.0)
        if sent:
            logger.info("dosył: wysłano %s paczek", sent)
            logger.notify(
                "Dosył: wysłano %s paczek z %s",
                sent,
                hub.name,
                kind="dispatch",
                fields={"Paczki": str(sent), "Hub": str(hub.name or hub.id)},
            )
        else:
            logger.info("dosył: brak paczek (wysyłka nieudana)")


def _refresh_dest_if_stale(page, hub, row: dict[str, Any], cargo: dict[str, int]) -> bool:
    """
    Duża paczka + stary pasek celu → wejdź na planetę, odczytaj kupkę, wróć na hub Flotą.
    True = można słać w tej rundzie. False = pasek nadal stary.
    """
    from backend.bot.game.account.dispatch import large_send_allowed, large_send_needs_refresh
    from backend.bot.game.account.store import load_account
    from backend.bot.game.expeditions.ui import (
        apply_resource_bar_correction,
        read_resource_bar,
        switch_home_planet,
    )

    pid = str(row.get("planet_id") or "")
    planet = load_account().planet(pid)
    if planet is None:
        return False
    if not large_send_needs_refresh(planet, cargo):
        return True
    age_min = (time.time() - float(planet.bar_at or 0)) / 60.0 if float(planet.bar_at or 0) > 0 else 999.0
    logger.info(
        "Dosył %s: stary pasek (%.0f min) i paczka %s — odświeżam zasoby przed wysyłką",
        row.get("name") or pid,
        age_min,
        cargo_preview_label(cargo),
    )
    switch_home_planet(page, pid)
    apply_resource_bar_correction(read_resource_bar(page), page=page)
    origin_id = str(getattr(hub, "id", "") or "")
    if origin_id:
        switch_home_planet(page, origin_id)
        refresh_fleet_page(page)
    planet = load_account().planet(pid)
    if not large_send_allowed(planet, cargo, refreshed=True):
        from backend.bot.game.account.dispatch_audit import audit

        audit("delay", why="stary_skan", dest=row.get("name"), need=cargo)
        logger.info("Dosył %s: brak świeżego paska — wstrzymuję dużą paczkę", row.get("name") or pid)
        return False
    return True


def cargo_preview_label(cargo: dict[str, int]) -> str:
    return f"M{int(cargo.get('metal') or 0)} K{int(cargo.get('crystal') or 0)} D{int(cargo.get('deuterium') or 0)}"


def _refresh_hub_after_send(page, origin_id: str) -> None:
    """Po udanym TAM: pasek magazynu huba + wymuszona eventlista (doloty)."""
    from backend.bot.game.account.hub_scan import save_from_bar, save_from_fleet_scan
    from backend.bot.game.account.store import apply_landed_cargo
    from backend.bot.game.expeditions.ui import read_resource_bar

    human_delay(0.45, 0.15)
    try:
        refresh_eventlist_now(page)
    except Exception as exc:
        logger.debug("dosył eventlist: %s", exc)
    bar = read_resource_bar(page)
    if not save_from_bar(bar, source="dosył"):
        try:
            scan_after = scan_fleetdispatch(page)
            scan_after["scanned_at"] = time.time()
            save_from_fleet_scan(scan_after, origin_id, source="dosył")
        except Exception as exc:
            logger.debug("dosył skan huba: %s", exc)
    try:
        apply_landed_cargo()
    except Exception as exc:
        logger.debug("dosył doloty: %s", exc)


def _round_time_label(seconds: float) -> str:
    total = max(0, int(round(float(seconds or 0))))
    mins, secs = divmod(total, 60)
    if mins <= 0:
        return f"{secs} s"
    return f"{mins} min {secs} s"


def _merge_same_dest_lines(todo: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Gdy badania i budowa tej samej planety są pokryte — jedna flota."""
    by_dest: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for row in todo:
        dest = f"{int(row.get('galaxy') or 0)}:{int(row.get('system') or 0)}:{int(row.get('position') or 0)}"
        if dest not in by_dest:
            packed = dict(row)
            packed["orders"] = [dict(step) for step in (row.get("orders") or []) if isinstance(step, dict)]
            by_dest[dest] = packed
            order.append(dest)
            continue
        base = by_dest[dest]
        for key in _RES:
            base[key] = int(base.get(key) or 0) + int(row.get(key) or 0)
        extra = [dict(step) for step in (row.get("orders") or []) if isinstance(step, dict)]
        base["orders"] = list(base.get("orders") or []) + extra
        kinds = {str(base.get("pack_kind") or ""), str(row.get("pack_kind") or "")}
        if "research" in kinds or str(base.get("purpose") or "") == "research" or str(row.get("purpose") or "") == "research":
            base["pack_kind"] = "both"
            base["purpose"] = "research"
            if not str(base.get("research_label") or "").strip():
                base["research_label"] = str(row.get("research_label") or row.get("next_label") or "")
    return [by_dest[dest] for dest in order]


def _run_round(page, hub, todo: list[dict[str, Any]]) -> int:
    origin_id = str(getattr(hub, "id", "") or "")
    started = time.time()
    refresh_n = [0]
    sent = 0
    switch_home_planet(page, origin_id)
    human_delay(0.7, 0.25)
    refresh_fleet_page(page)
    refresh_n[0] += 1
    reserve = 1

    try:
        sent = _run_round_packs(page, hub, todo, origin_id, reserve, refresh_n)
        return sent
    finally:
        logger.info(
            "Dosył %s: odświeżenie Floty %s×, paczki %s, czas %s",
            getattr(hub, "name", None) or origin_id,
            refresh_n[0],
            sent,
            _round_time_label(time.time() - started),
        )


def _run_round_packs(
    page,
    hub,
    todo: list[dict[str, Any]],
    origin_id: str,
    reserve: int,
    refresh_n: list[int],
) -> int:
    sent = 0
    for i, row in enumerate(todo):
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()
        from backend.bot.game.fleet.alarm_fs import (
            poll_alarm_from_page,
            tick_alarm_fs_on_page,
        )

        if poll_alarm_from_page(page):
            logger.info("dosył: przerwany — alarm FS")
            tick_alarm_fs_on_page(page)
            break

        scan = scan_fleetdispatch(page)
        scan["scanned_at"] = time.time()
        save_fleet_slots(
            fleet_max=int(scan.get("maxFleetCount") or 0),
            expedition_max=int(scan.get("maxExpeditionCount") or 0),
        )
        from backend.bot.game.account.fleet_stock import fleet_scan_saved, ships_rows_from_body

        if not fleet_scan_saved(scan):
            logger.info("dosył: nie zapisałem stanu huba — wysyłka wstrzymana")
            break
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
                from backend.bot.game.account.dispatch_audit import audit

                audit("delay", why="malo_slotow", free=free, reserve=reserve, dest=row.get("name"))
                break

        dest = f"{int(row.get('galaxy') or 0)}:{int(row.get('system') or 0)}:{int(row.get('position') or 0)}"
        from backend.bot.game.fleet.alarm_fs import dispatch_dest_blocked

        if dispatch_dest_blocked(str(row.get("planet_id") or "")):
            continue
        cargo_preview = {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
        }
        from backend.bot.game.account.dispatch import large_send_needs_refresh
        from backend.bot.game.account.store import load_account

        dest_planet = load_account().planet(str(row.get("planet_id") or ""))
        dest_was_stale = bool(dest_planet) and large_send_needs_refresh(dest_planet, cargo_preview)
        if not _refresh_dest_if_stale(page, hub, row, cargo_preview):
            continue
        if dest_was_stale:
            refresh_n[0] += 1
            scan = scan_fleetdispatch(page)
            scan["scanned_at"] = time.time()
            if not fleet_scan_saved(scan):
                logger.info("dosył: nie zapisałem stanu huba — wysyłka wstrzymana")
                break
        live_flying = _scan_outbound_dests(scan)
        snap_flying = outbound_transport_dests(get_live_snapshot().get("trips") or [])
        if dest in live_flying or dest in snap_flying:
            from backend.bot.game.account.dispatch_audit import audit

            audit("delay", why="tam_w_locie", dest=dest, name=row.get("name"))
            continue

        cargo = {
            "metal": int(row.get("metal") or 0),
            "crystal": int(row.get("crystal") or 0),
            "deuterium": int(row.get("deuterium") or 0),
        }
        before_ids = _ids_on_eventlist()
        if cargo["metal"] + cargo["crystal"] + cargo["deuterium"] <= 0:
            continue
        if not _hub_has_pack(origin_id, cargo):
            logger.debug("dosył: hub bez pełnej paczki — stop")
            from backend.bot.game.account.dispatch_audit import audit
            from backend.bot.game.account.fleet_stock import resources_on_body

            hub_stock_now = resources_on_body(origin_id)
            audit(
                "delay",
                why="hub_bez_paczki",
                name=row.get("name"),
                need=cargo,
                hub=hub_stock_now,
            )
            break

        ships = pack_transports(
            cargo,
            ships_rows_from_body(origin_id),
            scan.get("shipsData"),
        )
        if not ships:
            logger.debug("dosył: za mało transporterów na całą paczkę — czekam")
            from backend.bot.game.account.dispatch_audit import audit

            audit("delay", why="malo_statkow", name=row.get("name"), need=cargo)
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
        except NoDeuteriumError as exc:
            from backend.bot.game.fleet.fuel_wait import set_fuel_wait

            set_fuel_wait(
                origin_id,
                need_deut=int(exc.need or exc.consumption),
                have=int(exc.have or 0),
            )
            break
        except Exception as exc:
            logger.error("dosył → %s: %s", row.get("name"), exc)
            break

        sent += 1
        sent_at = time.time()
        build_orders = [
            step
            for step in (row.get("orders") or [])
            if isinstance(step, dict) and str(step.get("queue") or "") != "research"
        ]
        remember_dispatch_pack(str(row.get("planet_id") or ""), build_orders)
        try:
            from backend.bot.game.account.fleet_stock import note_own_depart
            from backend.bot.game.fleet.send import last_form_fuel

            # Ładunek M/K/D zdejmie record_sent_delivery — tu statki i paliwo.
            note_own_depart(
                origin_id,
                ships,
                fuel=last_form_fuel(),
                cargo_already_taken=True,
            )
        except Exception as exc:
            logger.debug("dosył: odjęcie floty z obiektu — %s", exc)
        from backend.bot.game.account.store import record_sent_delivery

        record_sent_delivery(
            hub_id=origin_id,
            hub_is_moon=bool(getattr(hub, "is_moon", False)),
            dest_planet_id=str(row.get("planet_id") or ""),
            dest_coords=dest,
            cargo=cargo,
            eta=time.time() + float(row.get("eta_s") or 0),
        )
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
        from backend.bot.game.account.dispatch_audit import audit, dispatch_row_audit

        audit(
            "send",
            origin=origin_id,
            dest=dest,
            cargo=cargo,
            ships=ships,
            row=dispatch_row_audit(row),
        )
        _refresh_hub_after_send(page, origin_id)
        _log_dispatch_send_line(
            hub=hub,
            row=row,
            ships=ships,
            cargo=cargo,
            dest_coords=dest,
            sent_at=sent_at,
            before_ids=before_ids,
        )

        if i + 1 < len(todo):
            lo, hi = 2.0, 4.0
            deadline = time.time() + random.uniform(lo, hi)
            while time.time() < deadline:
                control.raise_if_hard_stop()
                time.sleep(0.3)

    return sent


def _hub_has_pack(origin_id: str, cargo: dict[str, int]) -> bool:
    from backend.bot.game.account.fleet_stock import resources_on_body
    from backend.bot.game.account.hub_queue import hub_reserve

    stock = resources_on_body(origin_id)
    reserve = hub_reserve()
    for key in _RES:
        avail = max(0, int(stock.get(key) or 0) - int(reserve.get(key) or 0))
        if avail < int(cargo.get(key) or 0):
            return False
    return True


def _ids_on_eventlist() -> set[str]:
    ids: set[str] = set()
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        for fleet in get_snapshot().get("fleets") or []:
            fid = str((fleet or {}).get("fleet_id") or "").strip()
            if fid:
                ids.add(fid)
    except Exception:
        pass
    return ids


def _fleet_ships_total(fleet: dict[str, Any]) -> int:
    total = int(fleet.get("ships_total") or 0)
    if total > 0:
        return total
    ships = fleet.get("ships") if isinstance(fleet.get("ships"), dict) else {}
    n = 0
    for value in ships.values():
        try:
            n += int(value or 0)
        except (TypeError, ValueError):
            continue
    return n


def _ships_total(ships: dict | None) -> int:
    n = 0
    for value in (ships or {}).values():
        try:
            n += int(value or 0)
        except (TypeError, ValueError):
            continue
    return n


def _match_new_transport(
    fleets: list | None,
    *,
    origin_coords: str,
    dest_coords: str,
    before_ids: set[str],
    ships: dict | None = None,
    land_at: float = 0.0,
    land_slack_s: float = 8.0,
) -> dict[str, Any] | None:
    """Nowa flota dosyłu: misja 3, start, cel, liczba statków, lądowanie ± kilka s."""
    from backend.bot.game.account.fleet_stock import _norm_coords

    want_o = _norm_coords(origin_coords)
    want_d = _norm_coords(dest_coords)
    want_ships = _ships_total(ships)
    want_land = float(land_at or 0)
    found = []
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True) and str(fleet.get("relation") or "") != "own":
            continue
        if int(fleet.get("mission_type") or 0) != 3:
            continue
        if bool(fleet.get("return_flight")):
            continue
        if _norm_coords(str(fleet.get("origin_coords") or "")) != want_o:
            continue
        if _norm_coords(str(fleet.get("dest_coords") or "")) != want_d:
            continue
        fid = str(fleet.get("fleet_id") or "").strip()
        if fid and fid in before_ids:
            continue
        if want_ships > 0 and _fleet_ships_total(fleet) != want_ships:
            continue
        if want_land > 0:
            got_land = float(fleet.get("arrival_time") or fleet.get("arr_at") or 0)
            if got_land <= 0 or abs(got_land - want_land) > float(land_slack_s):
                continue
        found.append(fleet)
    if not found:
        return None
    if want_land > 0:
        found.sort(key=lambda row: abs(float(row.get("arrival_time") or row.get("arr_at") or 0) - want_land))
    return found[0]


def _dispatch_step_label(row: dict[str, Any]) -> str:
    orders = row.get("orders") or []
    labels = []
    for item in orders:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label") or "").strip()
        if label:
            labels.append(label)
    if labels:
        return " + ".join(labels[:3])
    for key in ("next_label", "slot1_label", "pack_anchor"):
        text = str(row.get(key) or "").strip()
        if text:
            return text
    return "—"


def _log_dispatch_send_line(
    *,
    hub: Any,
    row: dict[str, Any],
    ships: dict,
    cargo: dict[str, int],
    dest_coords: str,
    sent_at: float,
    before_ids: set[str],
) -> None:
    from backend.bot.game.account.place_names import planet_label
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.fleet_send_log import log_dispatch_send
    from backend.bot.game.fleet_watch.store import get_snapshot

    origin_coords = (
        f"{int(getattr(hub, 'galaxy', 0) or 0)}:"
        f"{int(getattr(hub, 'system', 0) or 0)}:"
        f"{int(getattr(hub, 'position', 0) or 0)}"
    )
    eta_s = float(row.get("eta_s") or 0)
    want_land = float(sent_at) + eta_s if eta_s > 0 else 0.0
    found = _match_new_transport(
        list(get_snapshot().get("fleets") or []),
        origin_coords=origin_coords,
        dest_coords=dest_coords,
        before_ids=before_ids,
        ships=ships,
        land_at=want_land,
    )
    fleet_id = str((found or {}).get("fleet_id") or "")
    miss = ""
    if not fleet_id:
        miss = "nie pojawiła się na liście ruchów"
    elif fleet_id:
        try:
            from backend.bot.game.account.store import mutate_account

            pid = str(row.get("planet_id") or "")

            def _stamp(account) -> bool:
                pending = dict(account.pending_transports or {})
                trans = dict(pending.get("transports") or {})
                changed = False
                for key, item in list(trans.items()):
                    if not isinstance(item, dict):
                        continue
                    same_pid = pid and str(item.get("planet_id") or "") == pid
                    same_coords = dest_coords and str(item.get("coords") or "") == dest_coords
                    if same_pid or same_coords:
                        item = dict(item)
                        item["fleet_id"] = fleet_id
                        trans[key] = item
                        changed = True
                if changed:
                    pending["transports"] = trans
                    account.pending_transports = pending
                return changed

            mutate_account(_stamp, save=True)
        except Exception as exc:
            logger.debug("dosył zapis ID floty: %s", exc)
    land_at = float((found or {}).get("arrival_time") or 0)
    if land_at <= 0:
        land_at = float(sent_at) + float(row.get("eta_s") or 0)
    account = load_account()
    dest_planet = str(row.get("name") or "")
    pid = str(row.get("planet_id") or "")
    planet = account.planet(pid) if pid else None
    if planet is not None:
        dest_planet = planet_label(planet) or dest_planet
    remain_s = float(row.get("remain_s") or 0)
    eta_s = float(row.get("eta_s") or 0)
    before_queue_min = 0.0
    if remain_s > 0:
        before_queue_min = max(0.0, (remain_s - eta_s) / 60.0)
    from_name = str(getattr(hub, "name", "") or getattr(hub, "id", "") or "")
    log_dispatch_send(
        fleet_id=fleet_id,
        fleet_id_reason=miss,
        from_name=from_name,
        to_name=dest_planet,
        ships=ships,
        cargo=cargo,
        speed=100,
        depart_at=sent_at,
        land_at=land_at,
        dest_planet=dest_planet,
        step=_dispatch_step_label(row),
        before_queue_min=before_queue_min,
    )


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
