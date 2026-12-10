"""
Aktywność bota + losowe F5 przy bezczynności (20–40 min).

Każdy ludzki ruch (klik / klawisz) odsuwa deadline.
"""

from __future__ import annotations

import random
import time

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.log import logger

_F5_MIN_S = 20.0 * 60.0
_F5_MAX_S = 40.0 * 60.0

_last_activity_at = 0.0
_f5_deadline_at = 0.0


def mark_activity() -> None:
    """Zapisz ruch i przesuń kolejne F5 o 20–40 min."""
    global _last_activity_at
    _last_activity_at = time.time()
    _roll_f5_deadline()


def reset_keepalive() -> None:
    """Po udanym wejściu do gry — nowy losowy termin F5."""
    global _last_activity_at
    _last_activity_at = time.time()
    _roll_f5_deadline()


def last_activity_at() -> float:
    return float(_last_activity_at or 0.0)


def _roll_f5_deadline() -> None:
    global _f5_deadline_at
    gap = random.uniform(_F5_MIN_S, _F5_MAX_S)
    _f5_deadline_at = time.time() + gap
    logger.debug("keepalive: następne F5 za ~%.0f min", gap / 60.0)


def tick_keepalive_f5(context) -> None:
    """
    Gdy minął deadline bez ruchów → F5 na karcie gry.
    (mark_activity przy klikach samo odsuwa deadline.)
    """
    if _f5_deadline_at <= 0:
        _roll_f5_deadline()
        return
    if time.time() < _f5_deadline_at:
        return

    page = find_game_page(context)
    if page is None:
        _roll_f5_deadline()
        return
    try:
        url = str(page.url or "")
    except Exception:
        _roll_f5_deadline()
        return
    if not is_game_url(url):
        _roll_f5_deadline()
        return

    from backend.bot.browser.input.mouse import clear_position
    from backend.bot.core.session.guard import session_check_suppressed
    from backend.bot.core.session.lobby import verify_ingame_logged_in

    if not verify_ingame_logged_in(page):
        _roll_f5_deadline()
        return

    logger.info("keepalive: F5 (bezczynność 20–40 min)")
    with session_check_suppressed():
        try:
            page.bring_to_front()
        except Exception:
            pass
        try:
            page.keyboard.press("F5")
            page.wait_for_load_state("domcontentloaded", timeout=30000)
        except Exception as exc:
            logger.warning("keepalive: F5 nieudane — %s", exc)
            _roll_f5_deadline()
            return
        clear_position(page)
        human_delay(3.0, 1.0)

    mark_activity()
