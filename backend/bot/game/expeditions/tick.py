"""Trigger fali ekspo: powrót → eventbox → przerwa resend → planeta → Flota → wysyłki."""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url, reload_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.expeditions.compose import (
    all_own_expos_at_zero,
    composition_cargo,
    expo_split_keep_dispatch,
    occupied_expo_systems,
    own_expedition_count,
    own_expedition_trips_any,
    plan_wave_systems,
    resolve_ship_modes,
    stock_by_id,
)
from backend.bot.game.expeditions.top1 import effective_top1_points
from backend.bot.game.expeditions.ui import (
    open_fleet_page,
    refresh_fleet_page,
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
from backend.bot.game.fleet_watch.store import get_free_fleet_slots
from backend.bot.game.expeditions.daily import tick_daily_summary
from backend.bot.game.expeditions.lf_reports import aggregate_lf_stats, format_lf_loot
from backend.bot.game.expeditions.reports import aggregate_stats, format_loot
from backend.bot.log import logger

_wave_started_at = 0.0
_wake_ready_at: float | None = None
_resend_ready_at: float | None = None
_wave_busy = False
# po pełnej fali czekamy, aż eventlista znów pokaże ekspo (anti double-send)
_wait_until_seen_expo = False
# urwała się fala — dokończ wolne sloty mimo że już coś leci
_fill_remaining = False
# potwierdzenie powrotu: 0sek → eventbox → resend
_return_confirm_at: float | None = None
_return_retry_left = 0
_return_confirmed = False
# po F5 przy niezgodności slotów — blokada 5 min
_slots_blocked_until = 0.0
_FULL_SLOTS_RETRY_S = 5.0 * 60.0
# Flota pokazała 0 slotów ekspo (brak Astrofizyki) — sprawdź znów za ~30 min
_no_astro_until = 0.0
_no_astro_logged = False
_NO_ASTRO_MIN_S = 25.0 * 60.0
_NO_ASTRO_MAX_S = 35.0 * 60.0
# skan wiadomości raz na falę (gdy wszystkie ekspo już wracają)
_reports_scanned_for_wave = False
_reports_scan_busy = False
_reports_ready_at: float | None = None
_wave_state_loaded = False
_last_wave_saved: dict[str, Any] | None = None


def _blank_wave_globals() -> None:
    global _wave_started_at, _resend_ready_at, _wave_busy, _fill_remaining
    global _slots_blocked_until, _wait_until_seen_expo
    _wave_started_at = 0.0
    _resend_ready_at = None
    _wave_busy = False
    _fill_remaining = False
    _slots_blocked_until = 0.0
    _wait_until_seen_expo = False


def load_wave_state_from_account() -> None:
    """Po restarcie: wczytaj falę z Account.expedition_state."""
    global _wave_started_at, _resend_ready_at, _wave_busy, _fill_remaining
    global _slots_blocked_until, _wait_until_seen_expo, _wave_state_loaded
    from backend.bot.game.account.model import copy_expedition_state
    from backend.bot.game.account.store import load_account

    state = copy_expedition_state(load_account().expedition_state)
    _wave_started_at = float(state.get("wave_started_at") or 0)
    ready = state.get("resend_ready_at")
    _resend_ready_at = float(ready) if ready not in (None, "", 0, 0.0) else None
    _fill_remaining = bool(state.get("fill_remaining"))
    _slots_blocked_until = float(state.get("slots_blocked_until") or 0)
    _wait_until_seen_expo = bool(state.get("wait_until_seen_expo"))
    # wave_busy to blokada procesu — po restarcie dokończ falę, nie trzymaj locka.
    if bool(state.get("wave_busy")):
        _fill_remaining = True
        _wave_busy = False
    else:
        _wave_busy = False
    _wave_state_loaded = True


def _wave_snapshot() -> dict[str, Any]:
    return {
        "wave_started_at": float(_wave_started_at or 0),
        "wave_busy": bool(_wave_busy),
        "resend_ready_at": float(_resend_ready_at) if _resend_ready_at else None,
        "fill_remaining": bool(_fill_remaining),
        "slots_blocked_until": float(_slots_blocked_until or 0),
        "wait_until_seen_expo": bool(_wait_until_seen_expo),
    }


def wave_started_label() -> str:
    """Godzina startu fali; po restarcie dociąga z Account gdy RAM jest puste."""
    global _wave_started_at
    if not _wave_started_at:
        from backend.bot.game.account.model import copy_expedition_state
        from backend.bot.game.account.store import load_account

        state = copy_expedition_state(load_account().expedition_state)
        _wave_started_at = float(state.get("wave_started_at") or 0)
    if _wave_started_at:
        return time.strftime("%H:%M", time.localtime(_wave_started_at))
    return "?"


def persist_wave_state_to_account() -> None:
    """Zapisz stan fali do Account.expedition_state."""
    global _last_wave_saved
    from backend.bot.game.account.store import mutate_account

    snapshot = _wave_snapshot()
    if snapshot == _last_wave_saved:
        return

    def _apply(account) -> bool:
        account.expedition_state = dict(snapshot)
        return True

    mutate_account(_apply, save=True)
    _last_wave_saved = dict(snapshot)


def _ensure_wave_state() -> None:
    if not _wave_state_loaded:
        load_wave_state_from_account()


def get_expedition_timer() -> dict[str, Any]:
    """Dla panelu: faza cyklu ekspo + następny termin."""
    _ensure_wave_state()
    now = time.time()
    if _wave_busy:
        return {"phase": "sending", "next_at": None}
    if _slots_blocked_until > now:
        return {"phase": "slots_blocked", "next_at": _slots_blocked_until}
    if _no_astro_until > now:
        return {"phase": "no_astro", "next_at": _no_astro_until}
    if _return_confirm_at is not None and _return_confirm_at > now:
        return {"phase": "return_confirm", "next_at": _return_confirm_at}
    if _return_confirm_at is not None and _return_confirm_at <= now:
        return {"phase": "return_confirm", "next_at": now}
    if _resend_ready_at is not None:
        return {"phase": "resend_pause", "next_at": _resend_ready_at}
    if _wake_ready_at is not None:
        return {"phase": "wake", "next_at": _wake_ready_at}
    snap = get_live_snapshot()
    own = own_expedition_count(snap.get("trips") or [])
    if own > 0:
        return {"phase": "flying", "next_at": None}
    return {"phase": "idle", "next_at": None}


def expeditions_busy() -> bool:
    """Fala wysyłki albo skan raportów — nie wchodź wtedy w Badania."""
    _ensure_wave_state()
    return bool(_wave_busy or _reports_scan_busy)


def expedition_fill_remaining() -> bool:
    """True gdy fala urwała się i bot dokończy wolne sloty ekspo."""
    _ensure_wave_state()
    return bool(_fill_remaining)


def tick_expeditions(context) -> None:
    _ensure_wave_state()
    try:
        _tick_expeditions_body(context)
    finally:
        persist_wave_state_to_account()


def _tick_expeditions_body(context) -> None:
    """
    Co tick silnika:
    - gdy wszystkie ekspo na 0sek. → eventbox (3–10 s, ponowienia) → przerwa resend,
    - gdy cała fala wraca → skan wiadomości ekspo (łup),
    - gdy 0 własnych ekspo (start) → wake 3–15 s,
    - gdy now >= ready → fala,
    - gdy fala urwała się w połowie → uzupełnij pozostałe sloty,
    - gdy sloty Flota ≠ eventlista → F5 / eventbox,
    - gdy Flota pokaże 0 slotów ekspo → przerwa ~30 min (albo restart bota).
    """
    global _wake_ready_at, _resend_ready_at, _wave_busy, _wait_until_seen_expo
    global _fill_remaining, _slots_blocked_until
    global _no_astro_until, _no_astro_logged
    global _return_confirm_at, _return_retry_left, _return_confirmed
    global _reports_scanned_for_wave, _reports_scan_busy, _reports_ready_at

    tick_daily_summary()

    force_msg_scan = as_bool(settings.expedition_scan_messages_now, False)

    if not bool(settings.expedition_enabled) and not force_msg_scan:
        _wake_ready_at = None
        _resend_ready_at = None
        _fill_remaining = False
        _wait_until_seen_expo = False
        _slots_blocked_until = 0.0
        _no_astro_until = 0.0
        _no_astro_logged = False
        _return_confirm_at = None
        _return_retry_left = 0
        _return_confirmed = False
        _reports_scanned_for_wave = False
        _reports_ready_at = None
        return

    if _wave_busy or _reports_scan_busy:
        return

    # test / dogonienie: skan historii wiadomości ekspo (flaga wyłącza się po skanie)
    if force_msg_scan:
        logger.notify(
            "Ekspo msg: ręczny skan historii (expedition_scan_messages_now)",
            kind="system",
        )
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
    own_any = len(own_expedition_trips_any(trips))

    # hold/outbound znowu widać → nowa fala w locie, skan znów możliwy później
    if any(
        t.get("is_own", True)
        and int(t.get("mission_type") or 0) == 15
        and str(t.get("phase") or "") in ("outbound", "hold")
        for t in trips
    ):
        _reports_scanned_for_wave = False
        _reports_ready_at = None

    # Wszystkie ekspo na 0sek. (także wiszące) → eventbox → przerwa resend
    source = str(snap.get("source") or "")
    if (
        own_any > 0
        and source == "live"
        and all_own_expos_at_zero(trips)
        and not _fill_remaining
    ):
        _wake_ready_at = None
        _handle_return_confirm(context)
        return

    # w trakcie potwierdzania, a lista już pusta (eventbox zadziałał)
    if _return_confirm_at is not None or _return_retry_left > 0:
        if own_any == 0:
            _finish_return_confirm()
            return
        _handle_return_confirm(context)
        return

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
        _resend_ready_at = None
        _wait_until_seen_expo = False
        _return_confirmed = False
        return

    if own == 0 and own_any == 0:
        _fill_remaining = False

    # po F5 przy niezgodności — nie spamuj Flotą
    now = time.time()
    if _slots_blocked_until > now:
        return

    # 0 slotów na Flocie — nie wchodź co chwilę, aż minie przerwa
    if _no_astro_until > now:
        return

    if _wait_until_seen_expo and not _fill_remaining:
        return

    # przerwa resend (po potwierdzonym powrocie) — odliczanie w panelu
    if _resend_ready_at is not None:
        if now < _resend_ready_at:
            return
        _resend_ready_at = None
        # po przerwie od razu fala (bez dodatkowego wake)
    elif not _fill_remaining:
        # start bota / 0 ekspo bez wcześniejszego powrotu → krótki wake
        if not _return_confirmed:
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
        _wake_ready_at = None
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

    from backend.bot.game.fleet.alarm_fs import expeditions_paused_by_alarm

    if expeditions_paused_by_alarm():
        logger.debug("ekspo: pauza — aktywny atak na obiekt startu")
        return

    try:
        from backend.bot.game.fleet.continuous_fs import expeditions_must_wait_fs_confirm

        if expeditions_must_wait_fs_confirm():
            logger.debug("ekspo: czekam na flotę FS na księżycu ekspo")
            return
    except Exception as exc:
        logger.error("ekspo: stan FS — %s", exc)
        return

    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.fuel_wait import fuel_wait_blocks, origin_deuterium

    home_wait = get_active_expedition_home_id(load_account(), settings)
    if home_wait and fuel_wait_blocks(home_wait, deuterium=origin_deuterium(home_wait)):
        logger.debug("ekspo: czekam na deuter na %s", home_wait)
        return

    # Dosył dopiero gdy wszystkie ekspo lecą (tick_dispatch). Nie przed falą.

    _wave_busy = True
    _wake_ready_at = None
    _return_confirmed = False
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
                kind="warn",
            )
        else:
            _fill_remaining = False
        from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
        from backend.bot.game.account.store import load_account
        from backend.bot.game.fleet.fuel_wait import fuel_wait_blocks

        home_wait = get_active_expedition_home_id(load_account(), settings)
        if sent <= 0 and home_wait and fuel_wait_blocks(home_wait):
            logger.debug("ekspo: pusta fala — czekam na deuter")
        elif sent <= 0:
            delay = random.uniform(60.0, 90.0)
            _wake_ready_at = time.time() + delay
            logger.debug("ekspo: pusta próba — kolejna za %.0fs", delay)


def _handle_return_confirm(context) -> None:
    """
    Ostatnia ekspo na 0sek. → czekaj 3–10 s → eventbox → ponowienia → F5.
    Po sukcesie (0 ekspo) → przerwa resend.
    """
    global _return_confirm_at, _return_retry_left

    now = time.time()
    if _return_confirm_at is None and _return_retry_left <= 0:
        delay = random.uniform(3.0, 10.0)
        _return_confirm_at = now + delay
        _return_retry_left = 3
        logger.debug("ekspo: powrót — eventbox za %.1fs", delay)
        return

    if _return_confirm_at is not None and now < _return_confirm_at:
        return

    page = find_game_page(context)
    if page is None:
        _return_confirm_at = now + random.uniform(5.0, 12.0)
        return
    try:
        url = page.url or ""
    except Exception:
        _return_confirm_at = now + random.uniform(5.0, 12.0)
        return
    if not is_game_url(url):
        _return_confirm_at = now + random.uniform(5.0, 12.0)
        return

    control.set_state(STATE_RUNNING, "ekspo powrót — eventbox")
    try:
        info = refresh_eventlist_now(page)
    except Exception as exc:
        logger.debug("ekspo return eventbox: %s", exc)
        info = {"ok": False, "own_expo_count": -1}

    # snapshot z wiszącymi 0sek. (nie tylko „jeszcze lecą”)
    snap = get_live_snapshot()
    own_snap = len(own_expedition_trips_any(snap.get("trips") or []))
    own_after = int(info.get("own_expo_count") or -1)
    if own_after < 0:
        own_after = own_snap

    if own_after <= 0 and own_snap <= 0:
        _finish_return_confirm()
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
        return

    _return_retry_left -= 1
    if _return_retry_left > 0:
        wait = random.uniform(20.0, 40.0)
        _return_confirm_at = time.time() + wait
        logger.debug(
            "ekspo: nadal %s ekspo po eventbox — ponów za %.0fs (zostało %s)",
            max(own_after, own_snap),
            wait,
            _return_retry_left,
        )
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
        return

    # 3 próby nie pomogły → F5
    logger.notify("Ekspo: powrót nie zniknął po eventbox — F5", kind="warn")
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("ekspo return F5: %s", exc)
    _finish_return_confirm()
    control.set_state(STATE_RUNNING, "w grze — podgląd flot")


def _finish_return_confirm() -> None:
    """Eventbox potwierdził 0 ekspo (albo F5) → start przerwy resend."""
    global _return_confirm_at, _return_retry_left, _return_confirmed
    global _resend_ready_at, _wake_ready_at

    _return_confirm_at = None
    _return_retry_left = 0
    _return_confirmed = True
    _wake_ready_at = None

    from backend.bot.game.fleet.continuous_fs import continuous_fs_on

    if continuous_fs_on():
        _resend_ready_at = time.time()
        logger.debug("ekspo: powrót potwierdzony — ciągły FS, kolejna fala od razu")
        return

    lo = float(settings.expedition_resend_min_m or 1.0)
    hi = float(settings.expedition_resend_max_m or 2.0)
    if hi < lo:
        lo, hi = hi, lo
    delay_m = random.uniform(lo, hi)
    _resend_ready_at = time.time() + delay_m * 60.0
    logger.debug(
        "ekspo: powrót potwierdzony — przerwa %.1f min przed kolejną falą",
        delay_m,
    )


def _block_no_astro() -> None:
    """Flota: 0 slotów ekspo → przerwa ~30 min, potem znów sprawdź."""
    global _no_astro_until, _no_astro_logged, _wake_ready_at

    delay = random.uniform(_NO_ASTRO_MIN_S, _NO_ASTRO_MAX_S)
    _no_astro_until = time.time() + delay
    _wake_ready_at = None
    mins = delay / 60.0
    if not _no_astro_logged:
        logger.notify(
            "Ekspo: brak slotów na Flocie — sprawdzę za %.0f min",
            mins,
            kind="warn",
        )
        _no_astro_logged = True
    else:
        logger.debug("ekspo: nadal 0 slotów — kolejna próba za %.0f min", mins)


def _clear_no_astro() -> None:
    """Są sloty ekspo — zdejmij przerwę po Astro 0."""
    global _no_astro_until, _no_astro_logged
    _no_astro_until = 0.0
    _no_astro_logged = False


def _check_slots_vs_eventlist(page, scan: dict[str, Any]) -> bool:
    """
    Porównaj expeditionCount ze strony Flota z unikalnymi ekspo na eventliście.
    True = można wysyłać; False = odświeżono / zablokowano.
    """
    global _slots_blocked_until, _wake_ready_at

    slots_used = int(scan.get("expeditionCount") or 0)
    snap = get_live_snapshot()
    list_used = own_expedition_count(snap.get("trips") or [])

    if slots_used > 0 and list_used <= 0:
        _wake_ready_at = None
        _slots_blocked_until = time.time() + _FULL_SLOTS_RETRY_S
        logger.notify(
            "Ekspo: sloty %s, eventlista 0 — F5, kolejna próba za 5 min",
            slots_used,
            kind="warn",
        )
        control.set_state(STATE_RUNNING, "ekspo sloty ≠ lista — F5")
        try:
            reload_page(page)
        except Exception as exc:
            logger.debug("ekspo slots F5: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
        return False

    if list_used > 0 and slots_used <= 0:
        logger.debug(
            "ekspo: eventlista %s, sloty 0 — eventbox",
            list_used,
        )
        try:
            refresh_eventlist_now(page)
        except Exception as exc:
            logger.debug("ekspo slots eventbox: %s", exc)
        return False

    return True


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
        added, added_lf = scan_expedition_reports(page)
        _reports_scanned_for_wave = True
        if added:
            label = wave_started_label()
            stats = aggregate_stats(added)
            logger.notify(
                "**Łup fali %s** (%s raportów)\n%s",
                label,
                len(added),
                format_loot(stats),
                kind="loot",
            )
        if added_lf:
            lf_stats = aggregate_lf_stats(added_lf, period="all")
            logger.notify(
                "**Odkrycia FŻ** (%s raportów)\n%s",
                len(added_lf),
                format_lf_loot(lf_stats),
                kind="discovery",
                fields={
                    "Loty": str(lf_stats.get("total_runs") or 0),
                    "Artefakty": str(lf_stats.get("artifacts_total") or 0),
                    "XP": str(lf_stats.get("xp_total") or 0),
                    "Pioniery": str(lf_stats.get("ships_lost") or 0),
                },
            )
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("ekspo msg skan: %s", exc)
        _reports_scanned_for_wave = True
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _reports_scan_busy = False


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
    global _reports_scanned_for_wave, _reports_ready_at, _wave_started_at
    from backend.bot.game.fleet_watch.store import get_slots

    fleet_max = int(get_slots().get("fleet_max") or 0)
    if fleet_max > 0 and get_free_fleet_slots(reserve_fs=1) <= 0:
        logger.debug("ekspo: brak wolnego slotu floty (rezerwa FS) — nie otwieram Floty")
        return 0, 0

    if not _fill_remaining or not _wave_started_at:
        _wave_started_at = time.time()
        persist_wave_state_to_account()
    _reports_scanned_for_wave = False
    _reports_ready_at = None

    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.account.store import load_account

    home_id = get_active_expedition_home_id(load_account(), settings)
    if home_id:
        switch_home_planet(page, home_id)
        human_delay(0.8, 0.3)

    refresh_fleet_page(page)
    scan = scan_fleetdispatch(page)
    scan["scanned_at"] = time.time()
    save_fleet_slots(
        fleet_max=int(scan.get("maxFleetCount") or 0),
        expedition_max=int(scan.get("maxExpeditionCount") or 0),
    )
    try:
        from backend.bot.game.account.hub_resolve import pid_is_own_moon
        from backend.bot.game.account.hub_scan import fleet_scan_may_update_hub, save_from_fleet_scan
        from backend.bot.game.account.hub_queue import remember_hub_ships
        from backend.bot.game.account.dispatch import HubPlace

        origin = str(scan.get("originPlanetId") or home_id or "").strip()
        if origin:
            save_from_fleet_scan(scan, origin, source="ekspedycje")
            if pid_is_own_moon(origin) and fleet_scan_may_update_hub(
                origin, float(scan.get("scanned_at") or 0)
            ):
                remember_hub_ships(
                    HubPlace(
                        id=origin,
                        name=origin,
                        galaxy=0,
                        system=0,
                        position=0,
                        is_moon=True,
                        planet_id="",
                    ),
                    scan.get("shipsOnPlanet"),
                    scan_at=float(scan.get("scanned_at") or 0) or None,
                    source="ekspedycje",
                )
    except Exception as exc:
        logger.error("ekspo: zapis skanu Floty — %s", exc)

    try:
        from backend.bot.game.expeditions.need import tick_expo_need

        tick_expo_need()
    except Exception as exc:
        logger.debug("ekspo need po skanie — %s", exc)

    if not _check_slots_vs_eventlist(page, scan):
        return 0, 0

    used = int(scan.get("expeditionCount") or 0)
    maximum = int(scan.get("maxExpeditionCount") or 0)
    fleet_max = int(scan.get("maxFleetCount") or 0)
    if maximum <= 0:
        # Pusty skan (brak max floty) ≠ pewne 0 slotów — nie blokuj na 30 min.
        if fleet_max <= 0:
            logger.debug("ekspo: skan Floty bez limitu slotów — spróbuję później")
            return 0, 0
        _block_no_astro()
        return 0, 0
    _clear_no_astro()

    expo_free = max(0, maximum - used)
    if expo_free <= 0:
        logger.notify("Ekspo: brak wolnych slotów %s/%s", used, maximum, kind="warn")
        return 0, 0

    fleet_used = int(scan.get("fleetCount") or 0)
    fleet_max = int(scan.get("maxFleetCount") or 0)
    if fleet_max > 0:
        fleet_free = get_free_fleet_slots(
            fleet_max=fleet_max,
            fleet_used=fleet_used,
            reserve_fs=1,
        )
        if fleet_free <= 0:
            logger.notify(
                "Ekspo: flota pełna %s/%s — nie wysyłam",
                fleet_used,
                fleet_max,
                kind="warn",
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
        logger.notify("Ekspo: włącz MT lub DT (×1 albo równo)", kind="warn")
        return 0, 0
    from backend.bot.game.account.store import apply_player_class, load_account

    account = load_account()
    pclass = apply_player_class(
        scan.get("playerClassId") or scan.get("playerClassName") or account.player_class
    )
    if pclass == "none":
        pclass = str(account.player_class or "none")
    hs = account.research(114)
    eco = float(account.economy_speed or 0) or float(
        (account.universe or {}).get("economy_speed") or 0
    ) or 1.0
    use_cap = as_bool(settings.expedition_use_cargo_cap, True)
    fleets, leftover = expo_split_keep_dispatch(
        expo_slots=free,
        stock=stock,
        ship_modes=ship_modes,
        use_cargo_cap=use_cap,
        hyperspace_tech=hs,
        player_class=pclass,
        economy_speed=eco,
        top1_points=effective_top1_points(),
        lf_bonus_pct=float(settings.expedition_lf_resource_bonus_pct or 0.0),
        ships_data=scan.get("shipsData"),
    )
    if use_cap and fleets:
        first = fleets[0]
        logger.debug(
            "Ekspo cap: %s DT + %s MT na flotę (klasa=%s eco=%s)",
            int(first.get(203) or 0),
            int(first.get(202) or 0),
            pclass,
            eco,
        )
    logger.debug(
        "ekspo N: free=%s expo=%s zapas MT/DT=%s/%s",
        free,
        len(fleets),
        leftover.get(202) or 0,
        leftover.get(203) or 0,
    )
    if not fleets:
        logger.notify("Ekspo: za mało dozwolonych transporterów na planecie", kind="warn")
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
    systems = plan_wave_systems(
        home_system,
        occupied,
        planned,
        max_system=max_system,
        max_per_system=per_system,
    )

    logger.debug(
        "ekspo: wysyłam %s flot (wolne %s), układy od najdalszego: %s",
        planned,
        free,
        systems,
    )

    from backend.bot.game.fleet.fuel_wait import (
        estimate_expo_wave_deut,
        origin_deuterium,
        remember_expo_consumption,
        set_fuel_wait,
    )
    from backend.bot.game.fleet.send import NoDeuteriumError

    origin_id = str(scan.get("originPlanetId") or home_id or "").strip()
    have_d = int(scan.get("deuteriumOnPlanet") or 0)
    if have_d <= 0 and origin_id:
        have_d = origin_deuterium(origin_id)
    wave_need = estimate_expo_wave_deut(
        fleets,
        systems,
        galaxy=galaxy,
        home_system=home_system,
        home_pos=home_pos,
        speed_percent=speed,
        origin_id=origin_id,
    )
    if wave_need > 0 and have_d < wave_need:
        set_fuel_wait(
            origin_id,
            need_deut=wave_need,
            have=have_d,
            wave_n=planned,
        )
        return 0, 0

    sent = 0

    for i, (composition, system) in enumerate(zip(fleets, systems)):
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()

        from backend.bot.game.fleet.alarm_fs import (
            poll_alarm_from_page,
            tick_alarm_fs_on_page,
        )

        if poll_alarm_from_page(page):
            logger.info("ekspo: przerwana fala — alarm FS")
            tick_alarm_fs_on_page(page)
            break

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
        wave_n = planned if i == 0 else 0
        try:
            send_one_expedition(
                page,
                composition=composition,
                galaxy=galaxy,
                system=system,
                speed_percent=speed,
                duration_h=hours,
                wave_count=wave_n,
            )
            ok_send = True
        except NoDeuteriumError as exc:
            have_now = int(exc.have or have_d)
            need_now = int(exc.need or wave_need or exc.consumption)
            if i == 0 and planned > 1 and int(exc.consumption or 0) > 0:
                remember_expo_consumption(origin_id, int(exc.consumption))
                need_now = max(need_now, planned * int(exc.consumption))
            set_fuel_wait(
                origin_id,
                need_deut=need_now,
                have=have_now,
                wave_n=planned if i == 0 else 0,
            )
            break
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
                    wave_count=wave_n,
                )
                ok_send = True
                logger.debug("ekspo: retry [%s] OK", i + 1)
            except NoDeuteriumError as exc2:
                have_now = int(exc2.have or have_d)
                need_now = int(exc2.need or wave_need or exc2.consumption)
                set_fuel_wait(
                    origin_id,
                    need_deut=need_now,
                    have=have_now,
                    wave_n=planned if i == 0 else 0,
                )
                break
            except Exception as exc2:
                logger.error("ekspo retry [%s] fail: %s", i + 1, exc2)
                break

        if ok_send:
            sent += 1
            try:
                from backend.bot.game.account.fleet_stock import note_own_depart
                from backend.bot.game.fleet.send import last_form_fuel

                note_own_depart(
                    origin_id,
                    composition,
                    fuel=last_form_fuel(),
                )
            except Exception as exc:
                logger.debug("ekspo: odjęcie floty z obiektu — %s", exc)
            flight_id = register_sent(
                composition=composition,
                galaxy=galaxy,
                system=system,
                origin_coords=origin_coords,
            )
            logger.debug(
                "ekspo %s → %s:%s:16 %s",
                flight_id,
                galaxy,
                system,
                composition,
            )
            try:
                info = refresh_eventlist_now(page)
                logger.debug("ekspo: ruch flot odświeżony (%s)", info.get("count"))
            except Exception as exc:
                logger.debug("ekspo refresh eventlist: %s", exc)
            if poll_alarm_from_page(page):
                logger.info("ekspo: przerwana fala — alarm FS")
                tick_alarm_fs_on_page(page)
                break

        if i + 1 >= planned:
            break
        _between_fleets_pause()

    if sent > 0:
        logger.notify(
            "**Fala %s** — wysłano %s/%s ekspedycji%s",
            wave_started_label(),
            sent,
            planned,
            _return_window_text(),
            kind="wave",
        )
        try:
            from backend.bot.game.expeditions.need import refresh_expo_need, save_last_wave_cargo

            last_cargo = 0
            for fleet in fleets[:sent]:
                last_cargo += composition_cargo(
                    fleet,
                    ships_data=scan.get("shipsData"),
                    hyperspace_tech=hs,
                    player_class=pclass,
                )
            save_last_wave_cargo(last_cargo)
            refresh_expo_need()
        except Exception as exc:
            logger.debug("ekspo need po fali — %s", exc)
    return sent, planned


def _return_window_text() -> str:
    """„. Powrót ok. 19:12–19:20” z eventlisty; pusto gdy brak czasów."""
    ends: list[int] = []
    for t in get_live_snapshot().get("trips") or []:
        if not t.get("is_own", True) or int(t.get("mission_type") or 0) != 15:
            continue
        ret = t.get("return") or {}
        end = int(ret.get("arrival_time") or 0)
        if end <= 0:
            hold = t.get("hold") or {}
            out = t.get("outbound") or {}
            hold_end = int(hold.get("arrival_time") or 0)
            flight = int(out.get("duration_s") or 0)
            if hold_end > 0 and flight > 0:
                end = hold_end + flight
        if end > time.time():
            ends.append(end)
    if not ends:
        return ""
    first = time.strftime("%H:%M", time.localtime(min(ends)))
    last = time.strftime("%H:%M", time.localtime(max(ends)))
    return f". Powrót ok. {first}" if first == last else f". Powrót ok. {first}–{last}"
