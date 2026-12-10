"""Checki przed/po akcji — hard stop + utrata sesji (nick)."""

from __future__ import annotations

import time

from backend.bot.browser.chrome import is_game_url
from backend.bot.core.control import control
from backend.bot.core.session.activity import mark_activity
from backend.bot.core.session.errors import SessionLost
from backend.bot.core.session.guard import is_session_check_suppressed


def checks_before_action(page) -> None:
    """hard stop (+ antybot później)."""
    _ = page
    control.raise_if_hard_stop()


def checks_after_action(page) -> None:
    """Po ruchu w grze: aktywność + czy nick nadal widać."""
    control.raise_if_hard_stop()
    mark_activity()

    if is_session_check_suppressed():
        return

    try:
        url = str(page.url or "")
    except Exception:
        # karta mogła paść — pętla i tak sprawdzi health
        return

    # Lobby / inne: nie ruszaj (bootstrap też klika z checks=True)
    if not is_game_url(url):
        return

    from backend.bot.core.session.lobby import verify_ingame_logged_in

    if verify_ingame_logged_in(page):
        return

    for _ in range(3):
        time.sleep(0.5)
        try:
            url = str(page.url or "")
        except Exception:
            raise SessionLost("karta padła po akcji") from None
        if not is_game_url(url):
            raise SessionLost("po akcji wypadliśmy z gry")
        if verify_ingame_logged_in(page):
            return

    raise SessionLost("brak nicka po akcji")
