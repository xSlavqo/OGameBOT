"""
Odzysk sesji po wylogowaniu / wygaśnięciu.

1) Już lobby → logowanie + Graj (bootstrap)
2) Nie lobby → nowa karta lobby, stare karty zamknij → bootstrap
3) Wszystko pada → zabij Chrome, odpal od zera → bootstrap
"""

from __future__ import annotations

import time

from backend.bot.browser.chrome import (
    detach_cdp,
    find_game_page,
    find_lobby_page,
    is_lobby_url,
    iter_all_pages,
    kill_chrome_cdp,
    start_chrome,
)
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.session.activity import reset_keepalive
from backend.bot.core.session.guard import is_recovering, set_recovering, session_check_suppressed
from backend.bot.core.session.lobby import bootstrap_game_session
from backend.bot.core.state.settings import settings
from backend.bot.log import logger


def recover_lost_session(context, *, reason: str = "") -> tuple[object, bool]:
    """Próbuj wrócić do gry. Zwraca (context, ok)."""
    if is_recovering():
        logger.warning("Sesja: recover już trwa — pomijam")
        return context, False

    set_recovering(True)
    control.set_state(STATE_RUNNING, "odzyskiwanie sesji")
    if reason:
        logger.notify("Sesja utracona (%s) — odzyskuję", reason)
    else:
        logger.notify("Sesja utracona — odzyskuję")

    with session_check_suppressed():
        try:
            # 1) Jesteśmy / wróciliśmy na lobby
            if find_lobby_page(context) is not None:
                logger.info("Sesja: widzę lobby — loguję ponownie")
                ctx, ok = bootstrap_game_session(context)
                if ok:
                    _close_all_other_tabs(ctx)
                    reset_keepalive()
                    control.clear_notice()
                    logger.notify("Sesja: wróciłem przez lobby")
                    return ctx, True

            # 2) Nowa karta lobby, stare zamknij
            logger.info("Sesja: brak lobby — otwieram nową kartę, zamykam stare")
            try:
                context = _open_fresh_lobby(context)
                ctx, ok = bootstrap_game_session(context)
                if ok:
                    _close_all_other_tabs(ctx)
                    reset_keepalive()
                    control.clear_notice()
                    logger.notify("Sesja: wróciłem przez nową kartę lobby")
                    return ctx, True
            except Exception as exc:
                logger.warning("Sesja: świeże lobby nie wyszło — %s", exc)

            # 3) Full restart Chrome
            logger.notify("Sesja: restartuję Chrome od zera")
            ctx, ok = _full_chrome_restart(old_context=context)
            if ok:
                reset_keepalive()
                control.clear_notice()
                logger.notify("Sesja: wróciłem po restarcie Chrome")
                return ctx, True

            logger.error("Sesja: odzysk nieudany")
            control.set_notice("Nie udało się odzyskać sesji")
            return context, False
        finally:
            set_recovering(False)


def _open_fresh_lobby(context):
    """Nowa karta z lobby; zamknij wszystkie poprzednie."""
    old_pages = list(iter_all_pages(context))
    page = context.new_page()
    page.goto(str(settings.lobby_url), wait_until="domcontentloaded")
    human_delay(2.0, 0.7)
    for old in old_pages:
        try:
            if old is page:
                continue
            old.close()
        except Exception:
            pass
    try:
        page.bring_to_front()
    except Exception:
        pass
    return context


def _close_all_other_tabs(context) -> None:
    """Zostaw tylko kartę gry (jedną)."""
    game = find_game_page(context)
    if game is None:
        return
    for page in list(iter_all_pages(context)):
        if page is game:
            continue
        try:
            page.close()
        except Exception:
            pass
    try:
        game.bring_to_front()
    except Exception:
        pass


def _full_chrome_restart(*, old_context=None) -> tuple[object, bool]:
    browser = None
    if old_context is not None:
        try:
            browser = old_context.browser
        except Exception:
            browser = None
    try:
        detach_cdp(browser=browser, context=old_context)
    except Exception as exc:
        logger.debug("Sesja: detach przed killem — %s", exc)

    kill_chrome_cdp()
    time.sleep(2.5)

    from backend.bot.safety.antibot import get_bound_playwright

    pw = get_bound_playwright()
    if pw is None:
        logger.error("Sesja: brak Playwright — nie odpalę Chrome")
        return old_context, False

    try:
        _browser, context = start_chrome(pw)
    except Exception as exc:
        logger.error("Sesja: start Chrome po kill — %s", exc)
        return old_context, False

    return bootstrap_game_session(context)


def page_looks_logged_out(page) -> bool:
    """True gdy nicku nie ma albo URL to lobby."""
    from backend.bot.core.session.lobby import verify_ingame_logged_in

    try:
        url = str(page.url or "")
    except Exception:
        return True
    if is_lobby_url(url):
        return True
    return not verify_ingame_logged_in(page)


def confirm_session_lost(page, *, tries: int = 4, gap_s: float = 0.55) -> bool:
    """Kilka sprawdzeń — unikamy fałszywki przy krótkim przeładowaniu DOM."""
    for _ in range(max(1, tries)):
        if not page_looks_logged_out(page):
            return False
        try:
            if is_lobby_url(str(page.url or "")):
                return True
        except Exception:
            return True
        time.sleep(gap_s)
    return True
