"""
input/ — ludzka mysz i kliknięcia (Playwright / CDP).

Jedyna dozwolona ścieżka kliknięcia w grze: human_click.
"""

from backend.bot.browser.input.click import human_click, human_hover
from backend.bot.browser.input.keyboard import press_key, press_shortcut, type_text
from backend.bot.browser.input.popups import dismiss_chats, dismiss_popups
from backend.bot.browser.input.scroll import scroll_in_container, scroll_into_view

__all__ = [
    "dismiss_chats",
    "dismiss_popups",
    "human_click",
    "human_hover",
    "press_key",
    "press_shortcut",
    "scroll_in_container",
    "scroll_into_view",
    "type_text",
]
