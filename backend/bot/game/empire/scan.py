"""
Skan Imperium „po ludzku”: klik w menu → nowa karta → odczyt → zamknięcie.

Danych nie pobieramy sami — łapiemy HTML, który gra wysyła po kliknięciu.
Księżyce: zakładka #moonsTab przeładowuje kartę z &planetType=1.
"""

from __future__ import annotations

import random
from typing import Any

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click, human_hover
from backend.bot.game.empire.parser import (
    decode_html,
    extract_empire_data,
    normalize_empire,
    normalize_universe,
)

MENU_LINK = 'a.menubutton[href*="component=empire"]'
MOONS_TAB = "#moonsTab"
_TIMEOUT_MS = 30_000


def scan_empire(page) -> dict[str, Any]:
    """Zwraca {"universe", "planets", "moons", "groups", "raw"}; karta Imperium zawsze zamknięta."""
    context = page.context
    meta = page.evaluate(
        """() => Object.fromEntries(Array.from(document.querySelectorAll('meta[name^="ogame-"]'))
            .map(m => [m.getAttribute('name'), m.getAttribute('content')]))"""
    )

    with context.expect_page(timeout=_TIMEOUT_MS) as tab_info:
        with context.expect_event(
            "response", lambda r: _is_empire_document(r, moons=False), timeout=_TIMEOUT_MS
        ) as planets_info:
            human_click(page.locator(MENU_LINK).first)
    tab = tab_info.value

    try:
        raw_planets = extract_empire_data(decode_html(planets_info.value.body()))
        if not raw_planets:
            raise RuntimeError("brak danych imperium w HTML")
        tab.wait_for_load_state("domcontentloaded", timeout=_TIMEOUT_MS)
        _look_around(tab)

        raw_moons: dict[str, Any] = {}
        if _has_moons(tab):
            with tab.expect_response(
                lambda r: _is_empire_document(r, moons=True), timeout=_TIMEOUT_MS
            ) as moons_info:
                human_click(tab.locator(MOONS_TAB), checks_after=False)
            raw_moons = extract_empire_data(decode_html(moons_info.value.body()))
            tab.wait_for_load_state("domcontentloaded", timeout=_TIMEOUT_MS)
            _look_around(tab)
    finally:
        try:
            tab.close()
        except Exception:
            pass
    human_delay(1.5, 0.7)

    planets = normalize_empire(raw_planets)
    moons = normalize_empire(raw_moons) if raw_moons else {"groups": [], "planets": []}
    return {
        "universe": normalize_universe(meta if isinstance(meta, dict) else {}),
        "groups": planets["groups"],
        "planets": planets["planets"],
        "moon_groups": moons["groups"],
        "moons": moons["planets"],
        "raw": {"planets": raw_planets, "moons": raw_moons},
    }


def _is_empire_document(response, *, moons: bool) -> bool:
    url = response.url
    if "page=standalone" not in url or "component=empire" not in url:
        return False
    if response.request.resource_type != "document":
        return False
    return ("planetType=1" in url) == moons


def _has_moons(tab) -> bool:
    tab_link = tab.locator(MOONS_TAB)
    if tab_link.count() == 0:
        return False
    return "nomoons" not in str(tab_link.get_attribute("class") or "")


def _look_around(tab) -> None:
    """Chwila „czytania” tabeli; czasem najazd myszą na którąś planetę."""
    human_delay(4.0, 2.0)
    names = tab.locator("#mainWrapper .planet:not(.summary) .planetname")
    count = names.count()
    if count and random.random() < 0.6:
        human_hover(names.nth(random.randrange(count)), checks=False)
        human_delay(1.5, 0.8)
