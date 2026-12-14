"""Wejście w Surowce i jedno kliknięcie budowy. Tylko human_click."""

from __future__ import annotations

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_key, press_shortcut, type_text
from backend.bot.game.autobuild.read import building_signature, read_supplies
from backend.bot.game.expeditions.ui import switch_home_planet
from backend.bot.log import logger

_SUPPLIES = "#menuTable a[href*='component=supplies']"
_BLOCK_WORDS = (
    "ostatnie miejsce",
    "ostatnie pole",
    "kolejka jest pełna",
    "nie masz wystarczającej",
    "stocznia jest rozbudowywana",
)


def open_supplies(page) -> None:
    url = ""
    try:
        url = page.url or ""
    except Exception:
        url = ""
    if "component=supplies" in url:
        return
    human_click(page.locator(_SUPPLIES).first, dismiss=False, scroll=True)
    human_delay(1.4, 0.5)
    page.wait_for_selector("#productionboxbuildingcomponent", timeout=15000)


def open_planet(page, planet_id: str, name: str) -> bool:
    switch_home_planet(page, planet_id)
    human_delay(1.2, 0.45)
    try:
        page.wait_for_function(
            """(name) => {
                const heads = Array.from(document.querySelectorAll("h2"));
                return heads.some((h) => (h.textContent || "").includes(name));
            }""",
            arg=name,
            timeout=12000,
        )
    except Exception:
        logger.info("Autobudowa: nie widzę nagłówka planety %s", name)
        return False
    return True


def enqueue(page, step: dict) -> bool:
    """Kliknij jedną pozycję. Prawda tylko wtedy, gdy widać ją w skrzynce."""
    before = read_supplies(page)
    if step.get("kind") == "satellites":
        ok = _click_satellites(page, int(step.get("count") or 1))
    else:
        ok = _click_building(page, int(step.get("id") or 0))
    human_delay(1.1, 0.4)
    blocked = _dismiss_block(page)
    if blocked:
        logger.info("Autobudowa: przerwane — %s", blocked)
        return False
    if not ok:
        return False
    after = read_supplies(page)
    if step.get("kind") == "satellites":
        appeared = "satelita" in after.get("shipyard_text", "").lower() or _has_id(after.get("shipyard_running"), 212)
        if not appeared:
            for item in after.get("shipyard_waiting") or []:
                if int(item.get("id") or 0) == 212:
                    appeared = True
        if not appeared:
            logger.info("Autobudowa: satelity nie weszły do stoczni")
        return appeared
    target = (int(step["id"]), int(step["to"]))
    old = set(building_signature(before))
    new = building_signature(after)
    if target in new and (target not in old or len(new) > len(old)):
        return True
    logger.info("Autobudowa: %s %s→%s nie widać w kolejce", step.get("name"), step.get("from"), step.get("to"))
    return False


def _click_building(page, tech_id: int) -> bool:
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
    small = page.locator(f"#producers button.upgrade[data-technology='{tech_id}']").first
    if small.count() > 0 and _button_ok(small):
        human_click(small, dismiss=False, scroll=True)
        return True
    human_click(tile, dismiss=False, scroll=True)
    human_delay(0.8, 0.3)
    button = page.locator(f"#technologydetails button.upgrade[data-technology='{tech_id}']").first
    if button.count() == 0 or not _button_ok(button):
        logger.info("Autobudowa: brak przycisku ulepszenia %s", tech_id)
        return False
    human_click(button, dismiss=False, scroll=True)
    return True


def _click_satellites(page, count: int) -> bool:
    tile = page.locator("#producers [data-technology='212']").first
    if tile.count() == 0:
        return False
    status = tile.get_attribute("data-status") or ""
    if status in ("off", "disabled"):
        logger.info("Autobudowa: satelity zablokowane (często stocznia w rozbudowie)")
        return False
    human_click(tile, dismiss=False, scroll=True)
    human_delay(0.8, 0.3)
    field = page.locator("#technologydetails #build_amount, #build_amount").first
    button = page.locator("#technologydetails button.upgrade[data-technology='212']").first
    if field.count() == 0 or button.count() == 0 or not _button_ok(button):
        logger.info("Autobudowa: formularz satelitów niedostępny")
        return False
    _fill_amount(page, field, count)
    human_click(button, dismiss=False, scroll=True)
    return True


def _fill_amount(page, loc, count: int) -> None:
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.25, 0.1)
    press_shortcut(page, "Control", "a")
    type_text(page, str(max(1, int(count))))
    loc.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")
    human_delay(0.35, 0.12)


def _button_ok(button) -> bool:
    try:
        if not button.is_enabled():
            return False
        cls = button.get_attribute("class") or ""
    except Exception:
        return False
    if "downgrade" in cls or "buildmulti" in cls:
        return False
    return True


def _dismiss_block(page) -> str:
    text = ""
    try:
        text = page.evaluate(
            """() => {
                const nodes = document.querySelectorAll(
                    "#errorBoxDecision, #errorBoxNotify, .ui-dialog"
                );
                return Array.from(nodes).map((n) => n.innerText || "").join("\\n");
            }"""
        )
    except Exception:
        return ""
    low = str(text or "").lower()
    if not any(word in low for word in _BLOCK_WORDS):
        return ""
    no = page.locator("#errorBoxDecision a, #errorBoxDecision button, .ui-dialog button").filter(has_text="Nie")
    if no.count() > 0:
        human_click(no.first, dismiss=False, scroll=False)
    else:
        press_key(page, "Escape")
    human_delay(0.6, 0.2)
    return " ".join(low.split())[:180]


def _has_id(running, tech_id: int) -> bool:
    return isinstance(running, dict) and int(running.get("id") or 0) == tech_id
