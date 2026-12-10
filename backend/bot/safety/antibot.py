"""Ochrona / captcha — haczyki. Na razie tylko bind Playwright."""

from __future__ import annotations

_playwright = None


class BotProtectionDetected(Exception):
    """Wykryto ochronę — cykl ma odpalić handle_bot_protection."""


class BotProtectionFatal(Exception):
    """Po wznowieniu coś poszło nie tak — bot ma się wyłączyć."""


def bind_playwright(playwright) -> None:
    """Zapamiętaj instancję Playwright (reconnect CDP)."""
    global _playwright
    _playwright = playwright


def get_bound_playwright():
    """Instancja z bind_playwright() albo None."""
    return _playwright


def require_no_bot_protection(page) -> None:
    """Później: selektory OGame. Na razie nic."""
    _ = page


def handle_bot_protection(page):
    raise NotImplementedError
