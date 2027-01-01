"""
Silnik bota — Discord → Chrome → lobby → uniwersum → floty + ekspo.
"""

from __future__ import annotations

import sys
import time
import traceback

from playwright.sync_api import sync_playwright

from backend.bot.browser import bind_playwright, start_chrome
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_ERROR, STATE_IDLE, STATE_RUNNING, STATE_STOPPED
from backend.bot.core.session import bootstrap_game_session
from backend.bot.core.session.errors import SessionLost
from backend.bot.core.session.recover import recover_lost_session
from backend.bot.game.expeditions import tick_expeditions
from backend.bot.game.fleet_watch import tick_eventbox, tick_fleet_watch
from backend.bot.game.planet_watch import tick_planet_watch
from backend.bot.log import logger

try:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except OSError:
    pass


def run_bot() -> None:
    """Start → sesja gry → pętla (fleet/planet watch + ekspo)."""
    control.set_state(STATE_RUNNING, "bot uruchomiony")

    try:
        from backend.integrations.discord import start_discord_bot

        start_discord_bot()
    except Exception as exc:
        logger.debug("Discord start pominięty: %s", exc)

    try:
        with sync_playwright() as p:
            bind_playwright(p)
            try:
                _browser, context = start_chrome(p)
            except Exception as exc:
                logger.error("nie udało się uruchomić / podłączyć Chrome: %s", exc)
                control.set_state(STATE_ERROR, f"Chrome: {exc}")
                return

            control.set_state(STATE_RUNNING, "wejście do lobby / uniwersum")
            context, ok = bootstrap_game_session(context)
            if not ok:
                control.set_state(STATE_ERROR, "brak sesji gry")
                return

            control.set_state(STATE_RUNNING, "w grze — podgląd flot")
            logger.notify("W grze — podgląd flot aktywny", kind="system")
            try:
                from backend.bot.game.fleet.fs_registry import boot_fs_registry

                boot_fs_registry()
            except Exception as exc:
                logger.debug("fs_registry start — %s", exc)
            try:
                from backend.bot.game.account.officers import tick_officers

                tick_officers(context, force=True)
            except Exception as exc:
                logger.debug("officers start — %s", exc)
            _loop_until_stop(context)
    except StopRequested as exc:
        logger.notify("Bot zatrzymany: %s", exc.reason, kind="system")
        control.set_state(STATE_STOPPED, exc.reason)
    except Exception as exc:
        logger.error("bot padł: %s", exc, ping=True)
        logger.error("bot padł traceback:\n%s", traceback.format_exc())
        control.set_state(STATE_ERROR, str(exc))
    finally:
        control.clear_stops()
        snap = control.get_snapshot()
        if snap.get("state") == STATE_RUNNING:
            control.set_state(STATE_IDLE, "idle")


def _loop_until_stop(context) -> None:
    """Eventlista + pasek planet + ekspo."""
    while True:
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()

        # Najpierw pasek gry (prawda), potem lokalne dociąganie od resources_at.
        try:
            from backend.bot.game.account.store import tick_resource_bar

            tick_resource_bar(context)
        except Exception as exc:
            logger.debug("resource bar — %s", exc)
        try:
            from backend.bot.game.account.store import tick_account

            tick_account()
        except Exception as exc:
            logger.debug("account — %s", exc)
        try:
            from backend.bot.game.account.temperature import tick_missing_temperature

            tick_missing_temperature(context)
        except Exception as exc:
            logger.debug("temperatura — %s", exc)
        context = _safe_tick(context, "fleet_watch", tick_fleet_watch)
        try:
            from backend.bot.core.state.settings import settings
            from backend.bot.game.account.hub_resolve import reconcile_active_hub

            reconcile_active_hub(settings)
        except Exception as exc:
            logger.debug("reconcile hub — %s", exc)
        try:
            from backend.bot.game.fleet_watch.pending_transports import tick_stale_landing_sync

            tick_stale_landing_sync(context)
        except Exception as exc:
            logger.debug("sync dolotu offline — %s", exc)
        try:
            from backend.bot.game.account.store import tick_land_hold_scan

            tick_land_hold_scan(context)
        except Exception as exc:
            logger.debug("hold dolotu — %s", exc)
        context = _safe_tick(context, "eventbox", tick_eventbox)
        try:
            from backend.bot.game.account.store import apply_landed_cargo

            apply_landed_cargo()
        except Exception as exc:
            logger.debug("dolot cargo — %s", exc)
        context = _safe_tick(context, "planet_watch", tick_planet_watch)
        try:
            from backend.bot.game.account.store import sync_planets_from_watch

            sync_planets_from_watch()
        except Exception as exc:
            logger.debug("sync planet — %s", exc)
        try:
            from backend.bot.game.account.officers import tick_officers

            tick_officers(context)
        except Exception as exc:
            logger.debug("officers — %s", exc)
        # Co 30 s: zakładka Surowce/Stacja → poziomy budynków (bez klikania).
        try:
            from backend.bot.game.account.supplies import tick_live_page

            tick_live_page(context)
        except Exception as exc:
            logger.debug("live page — %s", exc)
        # Alarm/FS przed każdym klikającym tickiem — ucieczka nie czeka na budowę / FŻ / ekspo.
        try:
            from backend.bot.game.fleet.alarm_fs import tick_alarm_fs

            context = _safe_tick(context, "alarm_fs", tick_alarm_fs)
        except Exception as exc:
            logger.debug("alarm fs — %s", exc)
        # Brak temp / skanu → overview, surowce, stacja. Pełne planety: orkiestrator planu.
        fs_quiet = False
        try:
            from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

            fs_quiet = bool(fs_landing_quiet())
        except Exception as exc:
            logger.debug("cisza FS — %s", exc)
        if not fs_quiet:
            try:
                from backend.bot.game.account.autobuild import tick_planet_sim

                tick_planet_sim(context)
            except Exception as exc:
                logger.debug("planet sim — %s", exc)
            try:
                from backend.bot.game.account.research import tick_research_scan

                tick_research_scan(context)
            except Exception as exc:
                logger.debug("skan badań — %s", exc)
            try:
                from backend.bot.game.account.lifeforms import tick_lf_scan

                tick_lf_scan(context)
            except Exception as exc:
                logger.debug("skan FŻ — %s", exc)
            try:
                from backend.bot.game.account.research_auto import tick_autoresearch

                tick_autoresearch(context)
            except Exception as exc:
                logger.debug("autobadanie — %s", exc)
            try:
                from backend.bot.game.account.autobuild import tick_autobuild

                tick_autobuild(context)
            except Exception as exc:
                logger.debug("autobuild — %s", exc)
            try:
                from backend.bot.game.account.universe import tick_universe_scan

                tick_universe_scan(context)
            except Exception as exc:
                logger.debug("skan serwera — %s", exc)
            try:
                from backend.bot.game.expeditions.top1 import tick_top1_scan

                tick_top1_scan(context)
            except Exception as exc:
                logger.debug("skan TOP1 — %s", exc)
            try:
                from backend.bot.game.expeditions.need import tick_expo_need

                tick_expo_need()
            except Exception as exc:
                logger.debug("expo need — %s", exc)
            try:
                from backend.bot.game.fleet.hub_sweep import tick_hub_sweep

                context = _safe_tick(context, "hub_sweep", tick_hub_sweep)
            except Exception as exc:
                logger.debug("zwózka hub — %s", exc)
        try:
            from backend.bot.game.fleet.continuous_fs import tick_fs_before_actions

            context = _safe_tick(context, "fs_confirm", tick_fs_before_actions)
        except Exception as exc:
            logger.debug("confirm FS — %s", exc)
        context = _safe_tick(context, "expeditions", tick_expeditions)
        try:
            from backend.bot.game.account.demand import tick_planet_demand

            tick_planet_demand()
        except Exception as exc:
            logger.debug("planet demand — %s", exc)
        from backend.bot.game.fleet.tick import tick_dispatch

        context = _safe_tick(context, "dispatch", tick_dispatch)
        try:
            from backend.bot.game.fleet.continuous_fs import tick_continuous_fs

            context = _safe_tick(context, "continuous_fs", tick_continuous_fs)
        except Exception as exc:
            logger.debug("ciągły FS — %s", exc)
        try:
            from backend.bot.game.fleet.fs_gather_send import tick_fs_gather

            context = _safe_tick(context, "fs_gather", tick_fs_gather)
        except Exception as exc:
            logger.debug("zbiórka FS — %s", exc)
        if not fs_quiet:
            try:
                from backend.bot.game.fleet.fleet_scan import tick_fleet_scan

                context = _safe_tick(context, "fleet_scan", tick_fleet_scan)
            except Exception as exc:
                logger.debug("skan flot — %s", exc)
            try:
                from backend.bot.game.fleet.lf_discovery import tick_lf_discovery

                context = _safe_tick(context, "lf_discovery", tick_lf_discovery)
            except Exception as exc:
                logger.debug("odkrycia FŻ — %s", exc)
            try:
                from backend.bot.game.lifeforms.click import lf_build_tick_allowed, tick_lf_build

                # Backoff kolejki FŻ: nie skacz od razu z powrotem na lfbuildings / lfresearch.
                if lf_build_tick_allowed():
                    tick_lf_build(context)
            except Exception as exc:
                logger.debug("budowa FŻ — %s", exc)

        try:
            context = _tick_session_health(context)
        except StopRequested:
            raise
        except SessionLost as exc:
            context = _handle_session_lost(context, exc.reason)

        time.sleep(0.5)


def _safe_tick(context, name: str, fn):
    try:
        fn(context)
        return context
    except StopRequested:
        raise
    except SessionLost as exc:
        return _handle_session_lost(context, exc.reason)
    except Exception as exc:
        logger.debug("%s tick — %s", name, exc)
        return context


def _tick_session_health(context):
    """Gdy nie ma karty gry / nicka — SessionLost (także przy idle timeout)."""
    from backend.bot.browser.chrome import find_game_page, find_lobby_page, is_game_url
    from backend.bot.core.session.guard import is_session_check_suppressed
    from backend.bot.core.session.lobby import verify_ingame_logged_in
    from backend.bot.core.session.recover import confirm_session_lost

    if is_session_check_suppressed():
        return context

    if find_lobby_page(context) is not None and find_game_page(context) is None:
        raise SessionLost("wylogowanie — jesteśmy na lobby")

    page = find_game_page(context)
    if page is None:
        raise SessionLost("brak karty gry")

    try:
        url = str(page.url or "")
    except Exception:
        raise SessionLost("karta gry niedostępna") from None

    if not is_game_url(url):
        raise SessionLost("karta nie jest już grą")

    if verify_ingame_logged_in(page):
        return context

    if confirm_session_lost(page):
        raise SessionLost("brak nicka w grze")
    return context


def _handle_session_lost(context, reason: str):
    context, ok = recover_lost_session(context, reason=reason)
    if not ok:
        control.set_state(STATE_ERROR, f"sesja: {reason}")
        raise StopRequested(hard=True, reason=f"nie odzyskano sesji ({reason})")
    control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    return context
