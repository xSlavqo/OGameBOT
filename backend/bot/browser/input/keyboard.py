"""Klawiatura Playwright (CDP) — ludzkie wpisywanie."""

from __future__ import annotations

import random
import time

from backend.bot.browser.input.checks import checks_after_action, checks_before_action


def press_key(page, key: str, *, dismiss: bool = True) -> None:
    """Pojedynczy klawisz (np. Control+a przez press_shortcut)."""
    del dismiss  # popupy nie przy klawiszach w inputach
    checks_before_action(page)
    page.keyboard.press(key)
    time.sleep(random.uniform(0.04, 0.12))
    checks_after_action(page)


def press_shortcut(page, *keys: str, dismiss: bool = True) -> None:
    """Skrót, np. press_shortcut(page, 'Control', 'a')."""
    del dismiss
    if not keys:
        return
    checks_before_action(page)
    combo = "+".join(keys)
    page.keyboard.press(combo)
    time.sleep(random.uniform(0.05, 0.14))
    checks_after_action(page)


def type_text(page, text: str, *, dismiss: bool = True) -> None:
    """Wpisuje tekst znak po znaku z lekkim jitterem (jak człowiek)."""
    del dismiss
    checks_before_action(page)
    for ch in str(text):
        page.keyboard.type(ch, delay=0)
        time.sleep(max(0.04, random.gauss(0.09, 0.03)))
    checks_after_action(page)
