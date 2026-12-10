"""Trigger fali ekspo: wake delay → planeta → Flota → pętla wysyłek."""

from __future__ import annotations

import random
import time

from backend.bot.browser.chrome import find_game_page, is_game_url, reload_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.expeditions.compose import (
    all_own_expos_at_zero,
    divide_fleets,
    nearest_free_system,
    occupied_expo_systems,
    own_expedition_count,
    resolve_ship_modes,
    stock_by_id,
)
from backend.bot.game.expeditions.ui import (
    open_fleet_page,
    scan_fleetdispatch,
    send_one_expedition,
    switch_home_planet,
)
from backend.bot.game.expeditions.flights import register_sent
from backend.bot.game.expeditions.messages import (
    all_own_expos_returning,
    scan_expedition_reports,
)
from backend.bot.game.fleet_watch import (
    get_live_snapshot,
    refresh_eventlist_now,
    save_fleet_slots,
)
from backend.bot.log import logger

_wake_ready_at: float | None = None
_wave_busy = False
# po pełnej fali czekamy, aż eventlista znów pokaże ekspo (anti double-send)
_wait_until_seen_expo = False
# urwała się fala — dokończ wolne sloty mimo że już coś leci
_fill_remaining = False
_last_zero_reload_at = 0.0
_ZERO_RELOAD_GAP_S = 40.0
# OGame bywa dokłada losowe opóźnienie po ETA=0 — nie odświeżaj od razu
_zero_since: float | None = None
_zero_grace_s: float = 0.0
_zero_reload_streak = 0
# po powrocie ekspo gra dalej pokazuje 5/5 → reload + pauza 5 min przed kolejną próbą
_slots_blocked_until = 0.0
_FULL_SLOTS_RETRY_S = 5.0 * 60.0
# skan wiadomości raz na falę (gdy wszystkie ekspo już wracają)
_reports_scanned_for_wave = False
_reports_scan_busy = False
_reports_ready_at: float | None = None


def tick_expeditions(context) -> None:
    """
    Co tick silnika:
    - gdy wszystkie ekspo na 0sek. → poczekaj na opóźnienie gry, potem odśwież,
    - gdy cała fala wraca → skan wiadomości ekspo (łup),
    - gdy 0 własnych ekspo → zaplanuj ready_at (3–15 s),
    - gdy now >= ready_at → fala aż wolne sloty = 0,
    - gdy fala urwała się w połowie → uzupełnij pozostałe sloty,
    - gdy po powrocie nadal 5/5 → odśwież i czekaj 5 min.
    """
    global _wake_ready_at, _wave_busy, _wait_until_seen_expo, _fill_remaining
    global _zero_since, _zero_grace_s, _zero_reload_streak, _slots_blocked_until
    global _reports_scanned_for_wave, _reports_scan_busy, _reports_ready_at

    force_msg_scan = as_bool(settings.expedition_scan_messages_now, False)

    if not bool(settings.expedition_enabled) and not force_msg_scan:
        _wake_ready_at = None
        _fill_remaining = False
        _wait_until_seen_expo = False
        _slots_blocked_until = 0.0
        _reports_scanned_for_wave = False
        _reports_ready_at = None
        return

    if _wave_busy or _reports_scan_busy:
        return

    # test / dogonienie: skan historii wiadomości ekspo (flaga wyłącza się po skanie)
    if force_msg_scan:
        logger.notify("Ekspo msg: ręczny skan historii (expedition_scan_messages_now)")
        try:
            _scan_wave_reports(context)
        finally:
            settings.expedition_scan_messages_now = False
        return

    if not bool(settings.expedition_enabled):
        return

    snap = get_live_snapshot()
    trips = snap.get("trips") or []
    own = own_expedition_count(trips)

    # hold/outbound znowu widać → nowa fala w locie, skan znów możliwy później
    if any(
        t.get("is_own", True)
        and int(t.get("mission_type") or 0) == 15
        and str(t.get("phase") or "") in ("outbound", "hold")
        for t in trips
    ):
        _reports_scanned_for_wave = False
        _reports_ready_at = None

    # Wszystkie ekspo na 0sek. (tylko live) → czekaj na opóźnienie gry, potem odśwież
    source = str(snap.get("source") or "")
    if (
        own > 0
        and source == "live"
        and all_own_expos_at_zero(trips)
        and not _fill_remaining
    ):
        _wake_ready_at = None
        now = time.time()
        if _zero_since is None:
            # pierwsze trafienie w 0sek — dłuższa pauza przy kolejnych reloadach
            lo, hi = (35.0, 75.0) if _zero_reload_streak == 0 else (50.0, 110.0)
            _zero_grace_s = random.uniform(lo, hi)
            _zero_since = now
            logger.debug(
                "ekspo: 0sek. — czekam %.0fs (opóźnienie powrotu, streak=%s)",
                _zero_grace_s,
                _zero_reload_streak,
            )
            return
        if now < _zero_since + _zero_grace_s:
            return
        _zero_since = None
        _confirm_zero_reload(context)
        return

    # coś jeszcze leci z ETA > 0 — reset czekania na 0sek
    _zero_since = None
    _zero_grace_s = 0.0
    if own > 0:
        _zero_reload_streak = 0
        _slots_blocked_until = 0.0

    # cała fala wraca → skan raportów ekspo (raz)
    if (
        own > 0
        and source == "live"
        and all_own_expos_returning(trips)
        and not _reports_scanned_for_wave
        and not _fill_remaining
    ):
        now = time.time()
        if _reports_ready_at is None:
            delay = random.uniform(3.0, 8.0)
            _reports_ready_at = now + delay
            logger.debug("ekspo msg: fala wraca — skan za %.1fs", delay)
            return
        if now < _reports_ready_at:
            return
        _scan_wave_reports(context)
        return

    if own > 0 and not _fill_remaining:
        _wake_ready_at = None
        _wait_until_seen_expo = False
        return

    if own == 0:
        _fill_remaining = False
        _zero_reload_streak = 0
        _zero_since = None

    # po „powrocie” nadal 5/5 — nie spamuj Flotą, czekaj na kolejny reload
    now = time.time()
    if _slots_blocked_until > now:
        return

    if _wait_until_seen_expo and not _fill_remaining:
        return

    if not _fill_remaining:
        if _wake_ready_at is None:
            lo = float(settings.expedition_wake_min_s or 3.0)
            hi = float(settings.expedition_wake_max_s or 15.0)
            if hi < lo:
                lo, hi = hi, lo
            delay = random.uniform(lo, hi)
            _wake_ready_at = now + delay
            logger.debug("ekspo: wszystkie w domu — wake za %.1fs", delay)
            return

        if now < _wake_ready_at:
            return
    elif _wake_ready_at is not None and now < _wake_ready_at:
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

    _wave_busy = True
    _wake_ready_at = None
    sent = 0
    planned = 0
    try:
        control.set_state(STATE_RUNNING, "wysyłka ekspedycji")
        sent, planned = _run_wave(page)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("ekspo fala: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _wave_busy = False
        if planned <= 0:
            _fill_remaining = False
        elif sent >= planned:
            _fill_remaining = False
            _wait_until_seen_expo = True
        elif sent > 0:
            # urwana / niepełna — dokończ za chwilę
            _fill_remaining = True
            _wait_until_seen_expo = False
            lo = float(settings.expedition_between_min_s or 2.0)
            hi = float(settings.expedition_between_max_s or 2.0)
            _wake_ready_at = time.time() + random.uniform(min(lo, hi), max(lo, hi))
            logger.notify(
                "Ekspo: %s/%s — uzupełnię wolne sloty za chwilę",
                sent,
                planned,
            )
        else:
            _fill_remaining = False


def _handle_slots_still_full(page, *, used: int, maximum: int) -> None:
    """
    Ekspo czasowo wróciły, a gra dalej ma 5/5.
    Odśwież stronę i zablokuj kolejną falę na 5 min.
    """
    global _slots_blocked_until, _wake_ready_at
    _wake_ready_at = None
    _slots_blocked_until = time.time() + _FULL_SLOTS_RETRY_S
    logger.notify(
        "Ekspo: po powrocie nadal %s/%s — odświeżam, kolejna próba za 5 min",
        used,
        maximum,
    )
    control.set_state(STATE_RUNNING, "ekspo 5/5 po powrocie — odświeżenie")
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("ekspo stuck-slots reload: %s", exc)
    control.set_state(STATE_RUNNING, "w grze — podgląd flot")


def _scan_wave_reports(context) -> None:
    """Po starcie powrotów fali: Wiadomości → Floty → Ekspedycje → parse."""
    global _reports_scanned_for_wave, _reports_scan_busy, _reports_ready_at
    page = find_game_page(context)
    if page is None:
        return
    try:
        url = page.url or ""
    except Exception:
        return
    if not is_game_url(url):
        return

    _reports_scan_busy = True
    _reports_ready_at = None
    try:
        control.set_state(STATE_RUNNING, "odczyt raportów ekspo")
        scan_expedition_reports(page)
        _reports_scanned_for_wave = True
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("ekspo msg skan: %s", exc)
        # nie spamuj — oznacz jako zrobione w tej fali
        _reports_scanned_for_wave = True
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _reports_scan_busy = False


def _confirm_zero_reload(context) -> None:
    """Odśwież grę po 0sek. + grace — potwierdzenie czy floty zniknęły."""
    global _last_zero_reload_at, _zero_reload_streak, _zero_since, _zero_grace_s
    now = time.time()
    if now - _last_zero_reload_at < _ZERO_RELOAD_GAP_S:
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
    _last_zero_reload_at = now
    _zero_reload_streak += 1
    # po reloadzie znowu wymagaj grace, gdyby flota dalej wisiała na 0sek
    _zero_since = None
    _zero_grace_s = 0.0
    logger.notify(
        "Ekspo: 0sek. + opóźnienie — odświeżam (próba %s)",
        _zero_reload_streak,
    )
    control.set_state(STATE_RUNNING, "ekspo 0sek. — odświeżenie")
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("ekspo reload: %s", exc)
    control.set_state(STATE_RUNNING, "w grze — podgląd flot")


def _between_fleets_pause() -> None:
    """Krótka pauza między flotami w fali (sekundy)."""
    lo = float(settings.expedition_between_min_s or 2.0)
    hi = float(settings.expedition_between_max_s or 2.0)
    if hi < lo:
        lo, hi = hi, lo
    delay = random.uniform(lo, hi)
    logger.debug("ekspo: pauza między flotami %.1fs", delay)
    deadline = time.time() + delay
    while time.time() < deadline:
        control.raise_if_hard_stop()
        left = deadline - time.time()
        if left <= 0:
            break
        time.sleep(min(left, 0.35))


def _run_wave(page) -> tuple[int, int]:
    """Wysyła falę; zwraca (wysłane, zaplanowane)."""
    global _reports_scanned_for_wave, _reports_ready_at
    # nowa fala — pozwól na skan po kolejnym hold→return
    _reports_scanned_for_wave = False
    _reports_ready_at = None

    home_id = str(settings.expedition_home_planet_id or "").strip()
    if home_id:
        switch_home_planet(page, home_id)
        human_delay(0.8, 0.3)

    open_fleet_page(page)
    scan = scan_fleetdispatch(page)
    save_fleet_slots(
        fleet_max=int(scan.get("maxFleetCount") or 0),
        expedition_max=int(scan.get("maxExpeditionCount") or 0),
    )
    used = int(scan.get("expeditionCount") or 0)
    maximum = int(scan.get("maxExpeditionCount") or 0)
    expo_free = max(0, maximum - used)
    if expo_free <= 0:
        # ekspo „wróciły”, a UI dalej 5/5 — reload + 5 min przerwy
        _handle_slots_still_full(page, used=used, maximum=maximum)
        return 0, 0

    # ekspo zajmuje też slot floty — bez wolnej floty nie wysyłaj
    fleet_used = int(scan.get("fleetCount") or 0)
    fleet_max = int(scan.get("maxFleetCount") or 0)
    if fleet_max > 0:
        fleet_free = max(0, fleet_max - fleet_used)
        if fleet_free <= 0:
            logger.notify(
                "Ekspo: flota pełna %s/%s — nie wysyłam",
                fleet_used,
                fleet_max,
            )
            return 0, 0
        free = min(expo_free, fleet_free)
    else:
        free = expo_free

    cur = scan.get("currentPlanet") or {}
    galaxy = int(cur.get("galaxy") or 1)
    home_system = int(cur.get("system") or 1)
    home_pos = int(cur.get("position") or cur.get("planet") or 0)
    origin_coords = (
        f"{galaxy}:{home_system}:{home_pos}" if home_pos > 0 else ""
    )
    max_system = int(scan.get("maxSystem") or 499)

    stock = stock_by_id(scan.get("shipsOnPlanet"))
    ship_modes = resolve_ship_modes(
        expedition_ships=settings.expedition_ships,
        allow_ships=settings.expedition_allow_ships,
        send_probe=bool(settings.expedition_send_probe),
        send_explorer=bool(settings.expedition_send_explorer),
    )
    if ship_modes.get("transporterSmall") == "off" and ship_modes.get("transporterLarge") == "off":
        logger.notify("Ekspo: włącz MT lub DT (×1 albo równo)")
        return 0, 0
    fleets = divide_fleets(
        free_slots=free,
        stock=stock,
        ship_modes=ship_modes,
    )
    if not fleets:
        logger.notify("Ekspo: za mało dozwolonych transporterów na planecie")
        return 0, 0
    logger.debug(
        "ekspo podział: modes=%s free=%s → pierwsza=%s ostatnia=%s",
        {k: v for k, v in ship_modes.items() if v != "off"},
        free,
        fleets[0],
        fleets[-1],
    )

    occupied = occupied_expo_systems(get_live_snapshot().get("fleets") or [])
    speed = int(settings.expedition_speed_percent or 100)
    hours = int(settings.expedition_duration_h or 1)
    per_system = max(1, int(settings.expedition_per_system or 2))
    planned = len(fleets)

    logger.notify("Ekspo: wysyłam %s flot (wolne %s)", planned, free)
    sent = 0

    for i, composition in enumerate(fleets):
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()

        system = nearest_free_system(
            home_system, occupied, max_system=max_system, max_per_system=per_system
        )
        occupied[system] = int(occupied.get(system) or 0) + 1

        if i > 0:
            open_fleet_page(page)
            human_delay(0.9, 0.3)

        logger.debug(
            "ekspo [%s/%s] → %s:%s:16 ships=%s",
            i + 1,
            planned,
            galaxy,
            system,
            composition,
        )
        ok_send = False
        try:
            send_one_expedition(
                page,
                composition=composition,
                galaxy=galaxy,
                system=system,
                speed_percent=speed,
                duration_h=hours,
            )
            ok_send = True
        except Exception as exc:
            logger.error("ekspo wysyłka [%s]: %s", i + 1, exc)
            try:
                open_fleet_page(page)
                human_delay(1.0, 0.35)
                send_one_expedition(
                    page,
                    composition=composition,
                    galaxy=galaxy,
                    system=system,
                    speed_percent=speed,
                    duration_h=hours,
                )
                ok_send = True
                logger.notify("Ekspo: retry [%s] OK", i + 1)
            except Exception as exc2:
                logger.error("ekspo retry [%s] fail: %s", i + 1, exc2)
                break

        if ok_send:
            sent += 1
            flight_id = register_sent(
                composition=composition,
                galaxy=galaxy,
                system=system,
                origin_coords=origin_coords,
            )
            logger.notify(
                "Ekspo %s → %s:%s:16 %s",
                flight_id,
                galaxy,
                system,
                composition,
            )
            # wczytaj nową flotę do panelu / zajętych układów
            try:
                info = refresh_eventlist_now(page)
                logger.debug("ekspo: ruch flot odświeżony (%s)", info.get("count"))
                # eventlista może jeszcze nie pokazać świeżej floty — nie zaniżaj
                fresh = occupied_expo_systems(get_live_snapshot().get("fleets") or [])
                for sys_no, n in fresh.items():
                    occupied[sys_no] = max(int(occupied.get(sys_no) or 0), n)
            except Exception as exc:
                logger.debug("ekspo refresh eventlist: %s", exc)

        if i + 1 >= planned:
            break
        _between_fleets_pause()

    logger.notify("Ekspo: fala zakończona (%s/%s)", sent, planned)
    return sent, planned
