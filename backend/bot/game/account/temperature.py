"""Brak temperatury na planecie → jeden odczyt Podglądu. Maksimum z „od … do …”."""

from __future__ import annotations

import re
import time

from backend.bot.browser.chrome import find_game_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.game.account.store import load_account, save_account
from backend.bot.game.expeditions.ui import switch_home_planet
from backend.bot.log import logger

_TEMP_RE = re.compile(r"do\s+(-?\d+)\s*°\s*C", re.IGNORECASE)
_retry_at = 0.0


def tick_missing_temperature(context) -> None:
    """Jedna planeta bez temperatury na obieg. Po błędzie chwila przerwy, bez klikania co sekundę."""
    global _retry_at
    now = time.time()
    if now < _retry_at:
        return
    account = load_account()
    planet = next((row for row in account.planets.values() if row.temperature_max is None), None)
    if planet is None:
        return
    page = find_game_page(context)
    if page is None:
        return
    if not _open_overview(page):
        _retry_at = now + 30
        return
    switch_home_planet(page, planet.id)
    human_delay(0.8, 0.25)
    text = _temperature_text(page)
    match = _TEMP_RE.search(text or "")
    if not match:
        logger.info("Temperatura: planeta %s bez odczytu", planet.name)
        _retry_at = now + 45
        return
    fresh = load_account()
    target = fresh.planet(planet.id)
    if target is None:
        return
    target.temperature_max = int(match.group(1))
    save_account(fresh)
    logger.info("Temperatura: %s max %s°C", target.name, target.temperature_max)


def _open_overview(page) -> bool:
    url = ""
    try:
        url = page.url or ""
    except Exception:
        url = ""
    if "component=overview" in url:
        return True
    link = page.locator("#menuTable a[href*='component=overview']").first
    if link.count() == 0:
        return False
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.2, 0.4)
    return True


def _temperature_text(page) -> str:
    try:
        return str(
            page.evaluate(
                """() => {
                    const el = document.querySelector('#temperatureContentField');
                    return el ? (el.textContent || '') : '';
                }"""
            )
            or ""
        )
    except Exception:
        return ""
