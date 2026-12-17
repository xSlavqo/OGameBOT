"""browser/ — Chrome + CDP."""

from backend.bot.browser.chrome import (
    attach_cdp,
    bind_playwright,
    bounce_cdp,
    detach_cdp,
    find_game_page,
    find_lobby_page,
    get_bound_playwright,
    kill_chrome_cdp,
    reload_page,
    start_chrome,
)

__all__ = [
    "attach_cdp",
    "bind_playwright",
    "bounce_cdp",
    "detach_cdp",
    "find_game_page",
    "find_lobby_page",
    "get_bound_playwright",
    "kill_chrome_cdp",
    "reload_page",
    "start_chrome",
]
