"""Kliki w Surowcach: mała strzałka, a jak jej nie ma — szczegóły. Bez +5 i bez wyburzania."""

from __future__ import annotations

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_key, press_shortcut, type_text
from backend.bot.game.autobuild.read import building_signature, read_supplies, read_technology_energy
from backend.bot.game.expeditions.ui import switch_home_planet
from backend.bot.log import logger


def open_supplies(page) -> bool:
    """Lewe menu: a.menubutton.selected z component=supplies. Już selected → bez kliku."""
    if _menu_selected(page, "supplies"):
        return True
    link = page.locator("#menuTable a.menubutton[href*='component=supplies']").first
    if link.count() == 0:
        link = page.locator("a.menubutton[href*='component=supplies']").first
    if link.count() == 0:
        logger.info("Autobudowa: nie widzę Surowców w lewym menu")
        return False
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.2, 0.4)
    for _ in range(8):
        if _menu_selected(page, "supplies"):
            return True
        human_delay(0.35, 0.12)
    logger.info("Autobudowa: Surowce nie dostały selected w menu")
    return False


def open_facilities(page) -> bool:
    if _menu_selected(page, "facilities"):
        return True
    link = page.locator("#menuTable a.menubutton[href*='component=facilities']").first
    if link.count() == 0:
        link = page.locator("a.menubutton[href*='component=facilities']").first
    if link.count() == 0:
        logger.info("Autobudowa: nie widzę linku do Budynków")
        return False
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.2, 0.4)
    for _ in range(8):
        if _menu_selected(page, "facilities"):
            return True
        human_delay(0.35, 0.12)
    logger.info("Autobudowa: Stacja nie dostała selected w menu")
    return False


def open_planet(page, planet_id: str, name: str = "") -> bool:
    """Prawa lista: #planet-{id} a.planetlink.active. Już active → bez kliku."""
    del name  # nazwa nie jest źródłem prawdy — tylko id na liście
    pid = str(planet_id or "").strip()
    if not pid:
        return False
    listed = page.locator(f"#planetList #planet-{pid}")
    if listed.count() == 0:
        logger.info("Autobudowa: brak planety #%s na liście", pid)
        return False
    if _planet_active(page, pid):
        return True
    switch_home_planet(page, pid)
    human_delay(0.6, 0.2)
    for _ in range(8):
        if _planet_active(page, pid):
            return True
        human_delay(0.45, 0.15)
    logger.info("Autobudowa: planeta #%s nie dostała active na liście", pid)
    return False


def _planet_active(page, planet_id: str) -> bool:
    return page.locator(f"#planetList #planet-{planet_id} a.planetlink.active").count() > 0


def _menu_selected(page, component: str) -> bool:
    selected = page.locator("#menuTable a.menubutton.selected").first
    if selected.count() == 0:
        selected = page.locator("a.menubutton.selected").first
    if selected.count() == 0:
        return False
    href = selected.get_attribute("href") or ""
    return f"component={component}" in href


_STATION_IDS = {14, 15, 21}


def is_station_step(step: dict) -> bool:
    return step.get("kind") != "satellites" and int(step.get("id") or 0) in _STATION_IDS


def enqueue_station(page, steps: list[dict]) -> bool:
    """Jedna wizyta na Stacji: roboty, nanity albo stocznia, potem powrót na Surowce."""
    if not steps:
        return True
    if not open_facilities(page):
        return False
    for step in steps:
        if not _enqueue_on_page(page, step, station=True):
            open_supplies(page)
            return False
        human_delay(0.9, 0.35)
    open_supplies(page)
    return True


def enqueue(page, step: dict) -> bool:
    if is_station_step(step):
        return enqueue_station(page, [step])
    return _enqueue_on_page(page, step, station=False)


def _enqueue_on_page(page, step: dict, *, station: bool) -> bool:
    tech_id = int(step.get("id") or 0)
    before = building_signature(read_supplies(page))
    _dismiss_block(page)
    if step.get("kind") == "satellites":
        ok = _click_satellites(page, step)
    elif station:
        ok = _click_station(page, step)
    else:
        ok = _click_building(page, step)
    if not ok:
        return False
    human_delay(0.7, 0.25)
    _dismiss_block(page)
    after = read_supplies(page)
    if step.get("kind") == "satellites":
        text = (after.get("shipyard_text") or "").lower()
        appeared = "satelita" in text or _has_id(after.get("shipyard_running"), 212)
        if not appeared:
            for item in after.get("shipyard_waiting") or []:
                if int(item.get("id") or 0) == 212:
                    appeared = True
        if not appeared:
            logger.info("Autobudowa: satelitów nie widać w kolejce stoczni")
            return False
        return True
    target = (tech_id, int(step.get("to") or 0))
    if target not in building_signature(after) and target not in before:
        logger.info("Autobudowa: %s %s→%s nie widać w kolejce", step.get("name"), step.get("from"), step.get("to"))
        return False
    if target in before and target not in building_signature(after):
        logger.info("Autobudowa: %s %s→%s nie widać w kolejce", step.get("name"), step.get("from"), step.get("to"))
        return False
    return True


def _click_building(page, step: dict) -> bool:
    tech_id = int(step.get("id") or 0)
    if tech_id <= 0:
        return False
    tile = page.locator(f"#producers [data-technology='{tech_id}']").first
    if tile.count() == 0:
        logger.info("Autobudowa: brak kafelka %s", tech_id)
        return False
    status = tile.get_attribute("data-status") or ""
    if status in ("off", "disabled"):
        logger.info("Autobudowa: kafelek %s jest zablokowany", tech_id)
        return False
    # Panel najpierw — stąd energia_delta; mała strzałka omija szczegóły.
    human_click(tile, dismiss=False, scroll=True)
    human_delay(0.8, 0.3)
    _attach_panel_energy(page, step)
    button = page.locator(f"#technologydetails button.upgrade[data-technology='{tech_id}']").first
    if button.count() == 0 or not _button_ok(button):
        logger.info("Autobudowa: brak przycisku ulepszenia %s", tech_id)
        return False
    human_click(button, dismiss=False, scroll=True)
    return True


def _click_station(page, step: dict) -> bool:
    """Stacja: roboty (14), nanity (15) i stocznia (21) w #technologies."""
    tech_id = int(step.get("id") or 0)
    if tech_id <= 0:
        return False
    tile = page.locator(f"#technologies [data-technology='{tech_id}']").first
    if tile.count() == 0:
        logger.info("Autobudowa: brak kafelka %s na Stacji", tech_id)
        return False
    status = tile.get_attribute("data-status") or ""
    if status in ("off", "disabled"):
        logger.info("Autobudowa: kafelek %s na Stacji jest zablokowany", tech_id)
        return False
    human_click(tile, dismiss=False, scroll=True)
    human_delay(0.8, 0.3)
    _attach_panel_energy(page, step)
    button = page.locator(f"#technologydetails button.upgrade[data-technology='{tech_id}']").first
    if button.count() == 0 or not _button_ok(button):
        logger.info("Autobudowa: brak przycisku ulepszenia %s na Stacji", tech_id)
        return False
    human_click(button, dismiss=False, scroll=True)
    return True


def _click_satellites(page, step: dict) -> bool:
    count = int(step.get("count") or 1)
    tile = page.locator("#producers [data-technology='212']").first
    if tile.count() == 0:
        return False
    status = tile.get_attribute("data-status") or ""
    if status in ("off", "disabled"):
        logger.info("Autobudowa: satelity zablokowane (często stocznia w rozbudowie)")
        return False
    human_click(tile, dismiss=False, scroll=True)
    human_delay(0.8, 0.3)
    _attach_panel_energy(page, step)
    field = page.locator("#technologydetails #build_amount, #build_amount").first
    button = page.locator("#technologydetails button.upgrade[data-technology='212']").first
    if field.count() == 0 or button.count() == 0 or not _button_ok(button):
        logger.info("Autobudowa: formularz satelitów niedostępny")
        return False
    _fill_amount(page, field, count)
    human_click(button, dismiss=False, scroll=True)
    return True


def _attach_panel_energy(page, step: dict) -> None:
    """Z otwartego panelu: energia oraz długość produkcji (dokładniejsza niż wzór)."""
    info = read_technology_energy(page)
    if info.get("energy_delta") is not None:
        step["energy_delta"] = int(info["energy_delta"])
    if info.get("sat_energy") is not None:
        step["sat_energy"] = int(info["sat_energy"])
    same = int(info.get("id") or 0) == int(step.get("id") or 0)
    if same and info.get("build_seconds"):
        step["build_seconds"] = int(info["build_seconds"])
        step["seconds"] = int(info["build_seconds"])


def _fill_amount(page, loc, count: int) -> None:
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.2, 0.08)
    press_shortcut(page, "Control", "a")
    type_text(page, str(max(1, int(count))))
    loc.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")


def _button_ok(button) -> bool:
    if button.count() == 0:
        return False
    cls = button.get_attribute("class") or ""
    if "downgrade" in cls or "buildmulti" in cls:
        return False
    if button.get_attribute("disabled") is not None:
        return False
    return True


def _dismiss_block(page) -> None:
    boxes = page.locator("#errorBoxDecision, #errorBoxNotify, .ui-dialog")
    if boxes.count() == 0:
        return
    text = (boxes.first.inner_text() or "").lower()
    words = ("ostatnie miejsce", "ostatnie pole", "kolejka jest pełna", "nie masz wystarczającej", "stocznia jest rozbudowywana")
    if not any(word in text for word in words):
        return
    no = page.locator("a.btn_no, button.btn_no, .ui-dialog button").filter(has_text="Nie").first
    if no.count() > 0:
        human_click(no, dismiss=False, scroll=False)
    else:
        press_key(page, "Escape")
    human_delay(0.4, 0.15)


def _has_id(running, tech_id: int) -> bool:
    return isinstance(running, dict) and int(running.get("id") or 0) == tech_id
