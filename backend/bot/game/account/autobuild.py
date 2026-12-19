"""Siła wykonawcza autobudowy — skan, ROI, zielone strzałki, paczka satelit."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url, reload_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_shortcut, type_text
from backend.bot.core.state import settings
from backend.bot.game.account.model import Planet
from backend.bot.game.account.schedule import pick_visit_batch, request_and_schedule
from backend.bot.game.account.store import load_account, save_account_keep_stocks
from backend.bot.game.account.supplies import (
    apply_buildings_scan,
    detect_buildings_view,
    read_buildings_page,
)
from backend.bot.game.nav.left import go_to_facilities, go_to_overview, go_to_supplies
from backend.bot.log import logger

_SUPPLY_IDS = {1, 2, 3, 4, 12, 22, 23, 24}
_FACILITY_IDS = {14, 15, 21, 31, 33, 34, 36, 44, 45}
_MIN_FREE = 3
# Jedna wizyta onboardingu na raz — bez skakania co pół sekundy.
_onboard_until = 0.0


def _scan_page(page, planet: Planet, *, view: str = "") -> dict[str, Any]:
    data = read_buildings_page(page) or {}
    seen = detect_buildings_view(page) or str(data.get("view") or "")
    if view:
        # Zapis tylko gdy ta zakładka naprawdę jest na ekranie.
        if seen != view:
            logger.info("Skan: oczekiwano %s, jest %s — bez zapisu", view, seen or "—")
            return data
        data["view"] = view
    elif seen:
        data["view"] = seen
    else:
        return data
    allow = _SUPPLY_IDS if data["view"] == "supplies" else _FACILITY_IDS
    if data["view"] not in ("supplies", "facilities"):
        allow = _SUPPLY_IDS | _FACILITY_IDS
    apply_buildings_scan(planet, data, allowed_ids=allow)
    return data


def _refresh_bar(page) -> None:
    try:
        from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

        bar = read_resource_bar(page)
        if bar and bar.get("metal") is not None:
            apply_resource_bar_correction(bar, page=page)
    except Exception as exc:
        logger.debug("autobuild pasek — %s", exc)


def _upgrade_arrow(page, item_id: int):
    """Locator zielonej strzałki (albo None)."""
    sel = (
        f'li[data-technology="{int(item_id)}"] button.upgrade, '
        f'button.upgrade[data-technology="{int(item_id)}"]'
    )
    loc = page.locator(sel).first
    try:
        if loc.count() < 1:
            return None
        if not loc.is_visible():
            return None
        return loc
    except Exception:
        return None


def _click_upgrade(page, item_id: int) -> bool:
    """Zielona strzałka na liście technologii."""
    loc = _upgrade_arrow(page, item_id)
    if loc is None:
        return False
    try:
        human_click(loc, dismiss=False, scroll=True)
        human_delay(0.85, 0.3)
        return True
    except Exception as exc:
        logger.debug("upgrade %s — %s", item_id, exc)
        return False


def _reload_for_arrow(page, planet: Planet, tab: str, item_id: int) -> bool:
    """Surowce są, strzałki nie widać — F5 i druga próba."""
    logger.info("autobuild: brak strzałki %s na %s — F5", item_id, tab)
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("autobuild F5 — %s", exc)
        return False
    human_delay(0.7, 0.25)
    _scan_page(page, planet, view=tab)
    _refresh_bar(page)
    return _click_upgrade(page, item_id)


def _build_satellites(page, qty: int) -> bool:
    """Panel satelit: ilość + buduj."""
    if qty < 1:
        return True
    icon = page.locator('li[data-technology="212"]').first
    try:
        if icon.count() < 1:
            logger.info("autobuild: brak ikony satelit")
            return False
        human_click(icon, dismiss=False, scroll=True)
        human_delay(0.7, 0.25)
    except Exception as exc:
        logger.debug("sat icon — %s", exc)
        return False

    details = page.locator('#technologydetails[data-technology-id="212"]')
    try:
        details.wait_for(state="visible", timeout=8000)
    except Exception:
        logger.info("autobuild: panel satelit nie otworzył się")
        return False

    amount = page.locator("#build_amount").first
    try:
        human_click(amount, dismiss=False, scroll=True)
        human_delay(0.25, 0.1)
        press_shortcut(page, "Control", "a")
        human_delay(0.08, 0.03)
        type_text(page, str(int(qty)))
        amount.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")
        human_delay(0.4, 0.15)
    except Exception as exc:
        logger.debug("sat amount — %s", exc)
        return False

    btn = page.locator('#technologydetails button.upgrade[data-technology="212"]').first
    try:
        if btn.count() < 1:
            btn = page.locator("#technologydetails button.upgrade").first
        human_click(btn, dismiss=False, scroll=True)
        human_delay(1.0, 0.35)
    except Exception as exc:
        logger.debug("sat buduj — %s", exc)
        return False

    close = page.locator("#technologydetails button.close").first
    try:
        if close.count() > 0:
            human_click(close, dismiss=False, scroll=False)
            human_delay(0.35, 0.12)
    except Exception:
        pass
    return True


def run_visit(
    planet: Planet,
    orders: list[dict[str, Any]],
    *,
    page=None,
    now: float | None = None,
) -> dict[str, Any]:
    """Jedna wizyta: budynki z batcha, potem jedna paczka satelit, skan na końcu."""
    moment = time.time() if now is None else float(now)
    batch = pick_visit_batch(planet, orders, now=moment)
    if not batch.get("ok"):
        return {"ok": False, "reason": batch.get("reason") or "none", "built": [], "sats": 0}

    if page is None:
        return {"ok": False, "reason": "no_page", "built": [], "sats": 0}

    tab = str(batch.get("tab") or "supplies")
    if tab == "facilities":
        ok_nav = go_to_facilities(page)
    else:
        ok_nav = go_to_supplies(page)
    if not ok_nav:
        return {"ok": False, "reason": "nav", "built": [], "sats": 0}
    human_delay(0.9, 0.3)

    _scan_page(page, planet, view=tab)
    _refresh_bar(page)

    built: list[dict[str, Any]] = []
    for row in batch.get("buildings") or []:
        item_id = int(row.get("item_id") or 0)
        if not item_id:
            continue
        need_tab = "facilities" if item_id in _FACILITY_IDS else "supplies"
        if need_tab != tab:
            tab = need_tab
            if tab == "facilities":
                go_to_facilities(page)
            else:
                go_to_supplies(page)
            human_delay(0.8, 0.25)
            _scan_page(page, planet, view=tab)

        if not _click_upgrade(page, item_id):
            if not _reload_for_arrow(page, planet, tab, item_id):
                logger.info(
                    "autobuild: brak strzałki %s po F5 → stop wizyty",
                    item_id,
                )
                break
        built.append(row)
        human_delay(0.55, 0.2)

    sats = int(batch.get("sat_qty") or 0)
    sats_ok = False
    if sats > 0 and built:
        if tab != "supplies":
            go_to_supplies(page)
            human_delay(0.8, 0.25)
            tab = "supplies"
        sats_ok = _build_satellites(page, sats)

    _scan_page(page, planet, view=tab)
    _refresh_bar(page)
    human_delay(0.4, 0.15)

    return {
        "ok": True,
        "reason": "done",
        "built": built,
        "sats": sats if sats_ok else 0,
        "sat_attempt": sats,
    }


def _has_supply_levels(planet: Planet) -> bool:
    """Prawdziwy skan Surowców dopisuje kopalnie / magazyny, nawet na poziomie 0."""
    return any(str(item_id) in planet.buildings for item_id in _SUPPLY_IDS)


def planet_needs_onboard(planet: Planet) -> bool:
    """Brak temp albo brak pierwszego skanu Surowców / Stacji."""
    if planet.temperature_max is None:
        return True
    if not getattr(planet, "supplies_scanned", False):
        return True
    if not _has_supply_levels(planet):
        return True
    if not getattr(planet, "facilities_scanned", False):
        return True
    return False


def _read_temperature(page) -> int | None:
    from backend.bot.game.account.temperature import _temperature_text
    import re

    match = re.search(r"do\s+(-?\d+)\s*°\s*C", _temperature_text(page) or "", re.IGNORECASE)
    if not match:
        return None
    return int(match.group(1))


def onboard_planet(page, planet: Planet) -> dict[str, Any]:
    """
    Jedna planeta: overview (temp) → Surowce (skan) → Stacja (skan).
    Potem da się liczyć ROI. Nie buduje.
    """
    from backend.bot.game.expeditions.ui import switch_home_planet

    switch_home_planet(page, planet.id)
    human_delay(0.6, 0.2)

    if not go_to_overview(page):
        return {"ok": False, "reason": "overview", "planet_id": planet.id}
    human_delay(0.7, 0.25)
    temp = _read_temperature(page)

    if not go_to_supplies(page):
        return {"ok": False, "reason": "supplies", "planet_id": planet.id}
    human_delay(0.8, 0.25)
    if detect_buildings_view(page) != "supplies":
        return {"ok": False, "reason": "supplies_view", "planet_id": planet.id}
    _scan_page(page, planet, view="supplies")
    _refresh_bar(page)

    if not go_to_facilities(page):
        return {"ok": False, "reason": "facilities", "planet_id": planet.id}
    human_delay(0.8, 0.25)
    if detect_buildings_view(page) != "facilities":
        return {"ok": False, "reason": "facilities_view", "planet_id": planet.id}
    _scan_page(page, planet, view="facilities")

    if temp is not None:
        planet.temperature_max = temp

    logger.info(
        "Onboarding %s: temp=%s surowce=%s stacja=%s",
        planet.name or planet.id,
        planet.temperature_max,
        planet.supplies_scanned,
        planet.facilities_scanned,
    )
    return {
        "ok": True,
        "reason": "onboard",
        "planet_id": planet.id,
        "temp": planet.temperature_max,
    }


def tick_planet_sim(context) -> dict[str, Any]:
    """
    Planety z paska: jak brakuje temp albo skanu — wejdź i uzupełnij (jedna na tick).
    Pełne planety tylko liczą plan w pamięci (request_and_schedule).
    """
    global _onboard_until
    now = time.time()
    if now < _onboard_until:
        return {"ok": True, "reason": "cooldown"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    account = load_account()
    planets = list(account.planets.values())
    missing = next((row for row in planets if planet_needs_onboard(row)), None)
    if missing is None:
        # Symulacja w pamięci — oś/ROI dla każdej pełnej planety (cache w schedule).
        n = 0
        for row in planets:
            if row.temperature_max is None:
                continue
            request_and_schedule(row)
            n += 1
        return {"ok": True, "reason": "simulated", "n": n}

    result = onboard_planet(page, missing)
    save_account_keep_stocks(account)
    # Po wejściu chwila przerwy — nie skacz od razu na następną.
    _onboard_until = time.time() + 8.0
    return result


def tick_autobuild(context) -> dict[str, Any]:
    """Tick silnika: pierwsza pełna planeta z gotowym batchem (≥3 wolne sloty)."""
    if not bool(settings.autobuild_enabled):
        return {"ok": True, "reason": "disabled"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    from backend.bot.game.expeditions.ui import read_resource_bar, switch_home_planet

    account = load_account()
    bar = read_resource_bar(page)
    active_id = str((bar or {}).get("id") or "").strip()

    chosen = None
    orders: list[dict[str, Any]] = []
    for planet in account.planets.values():
        if planet_needs_onboard(planet):
            continue
        if planet.free_build_slots() < _MIN_FREE:
            continue
        painted = request_and_schedule(planet)
        batch = pick_visit_batch(planet, list(painted.get("orders") or []))
        if batch.get("ok"):
            chosen = planet
            orders = list(painted.get("orders") or [])
            break

    if chosen is None:
        return {"ok": True, "reason": "idle"}

    pid = str(chosen.id)
    if active_id != pid:
        switch_home_planet(page, pid)
        human_delay(0.5, 0.15)

    account = load_account()
    planet = account.planet(pid)
    if planet is None:
        return {"ok": False, "reason": "unknown_planet"}

    result = run_visit(planet, orders, page=page)
    save_account_keep_stocks(account)

    logger.info(
        "Autobudowa %s: budynki=%s sat=%s (%s)",
        pid,
        [int(r.get("item_id") or 0) for r in result.get("built") or []],
        result.get("sats"),
        result.get("reason"),
    )
    result["planet_id"] = pid
    return result
