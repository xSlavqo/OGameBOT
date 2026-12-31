"""Lewy bar OGame — go_to_* (już tu → True; inaczej klik → weryfikacja → True/False)."""

from __future__ import annotations

import re
import time

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click

_COMPONENT_RE = re.compile(r"[?&]component=([^&#]+)")


def _page_url(page) -> str:
    try:
        return str(page.url or "")
    except Exception:
        return ""


def _url_component(url: str) -> str:
    match = _COMPONENT_RE.search(url or "")
    return match.group(1) if match else ""


def _menu_selected(page, href_part: str) -> bool:
    sel = (
        f"#menuTable a[href*=\"{href_part}\"].selected, "
        f"#menuTable a[href*=\"{href_part}\"].active, "
        f"#menuTable li.active a[href*=\"{href_part}\"]"
    )
    try:
        return page.locator(sel).count() > 0
    except Exception:
        return False


def _any_visible(page, selectors: tuple[str, ...]) -> bool:
    for sel in selectors:
        loc = page.locator(sel).first
        try:
            if loc.count() > 0 and loc.is_visible():
                return True
        except Exception:
            continue
    return False


def _already_here(
    page,
    *,
    component: str,
    href_part: str,
    url_extra: str = "",
    markers: tuple[str, ...] = (),
) -> bool:
    url = _page_url(page)
    url_comp = _url_component(url)
    extra_ok = (not url_extra) or (url_extra in url)
    if url_comp == component and extra_ok:
        return True
    # Inna zakładka w URL: .selected w menu bywa rodzicem (Flota zostaje przy Ruchu floty).
    if url_comp and url_comp != component:
        if markers and extra_ok and _any_visible(page, markers):
            return True
        return False
    if extra_ok and _menu_selected(page, href_part):
        return True
    if markers and _any_visible(page, markers):
        return True
    return False


def _click_menu(page, link_selector: str) -> bool:
    link = page.locator(link_selector).first
    try:
        if link.count() == 0:
            return False
    except Exception:
        return False
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.3, 0.45)
    return True


def _verify_here(
    page,
    *,
    component: str,
    href_part: str,
    url_extra: str = "",
    markers: tuple[str, ...] = (),
    timeout_s: float = 12.0,
) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        if _already_here(
            page,
            component=component,
            href_part=href_part,
            url_extra=url_extra,
            markers=markers,
        ):
            return True
        time.sleep(0.25)
    return False


def _go_left(
    page,
    *,
    component: str,
    link_selector: str,
    href_part: str | None = None,
    url_extra: str = "",
    markers: tuple[str, ...] = (),
    new_tab: bool = False,
) -> bool:
    """Wspólna ścieżka: sprawdź → klik menubutton/ikony → weryfikacja."""
    href = href_part or f"component={component}"
    if _already_here(
        page,
        component=component,
        href_part=href,
        url_extra=url_extra,
        markers=markers,
    ):
        return True
    if not _click_menu(page, link_selector):
        return False
    if new_tab:
        # empire / combatsim / overlay — strona bazowa zwykle zostaje
        return True
    return _verify_here(
        page,
        component=component,
        href_part=href,
        url_extra=url_extra,
        markers=markers,
    )


# --- duże przyciski (a.menubutton) ---


def go_to_highscore(page) -> bool:
    """Ranking gracza — punkty TOP1 do celu ładowni ekspo."""
    return _go_left(
        page,
        component="highscore",
        link_selector="#menuTable a[href*='component=highscore']",
        markers=("#highscoreContent", "#ranks", "table.list"),
    )


def go_to_overview(page) -> bool:
    return _go_left(
        page,
        component="overview",
        link_selector="#menuTable a.menubutton[href*='component=overview']",
        markers=("#overviewcomponent", "#planetdata", "#temperatureContentField"),
    )


def go_to_supplies(page) -> bool:
    return _go_left(
        page,
        component="supplies",
        link_selector="#menuTable a.menubutton[href*='component=supplies']",
        markers=("#suppliescomponent", "#supplies", "#producers"),
    )


def _lf_buildings_or_settings_here(page) -> bool:
    """True gdy jesteśmy na budynkach FŻ albo gra przekierowała na wybór rasy."""
    if _already_here(
        page,
        component="lfbuildings",
        href_part="component=lfbuildings",
        markers=("#lfbuildingscomponent",),
    ):
        return True
    url_comp = _url_component(_page_url(page))
    if url_comp == "lfsettings":
        return True
    return _any_visible(page, ("#lfsettingscomponent", "#lfsettings"))


def go_to_lifeform_buildings(page) -> bool:
    """Wejście w Forma życia. Bez wybranej rasy gra ląduje na lfsettings — to też sukces nawigacji."""
    if _already_here(
        page,
        component="lfbuildings",
        href_part="component=lfbuildings",
        markers=("#lfbuildingscomponent",),
    ):
        return True
    if not _click_menu(page, "#menuTable a.menubutton[href*='component=lfbuildings']"):
        return False
    deadline = time.time() + 12.0
    while time.time() < deadline:
        if _lf_buildings_or_settings_here(page):
            return True
        time.sleep(0.25)
    return False


def go_to_facilities(page) -> bool:
    return _go_left(
        page,
        component="facilities",
        link_selector="#menuTable a.menubutton[href*='component=facilities']",
        markers=("#facilitiescomponent", "#station"),
    )


def go_to_trader(page) -> bool:
    return _go_left(
        page,
        component="trader",
        link_selector="#menuTable a.menubutton[href*='component=trader']",
        markers=("#tradercomponent",),
    )


def go_to_research(page) -> bool:
    return _go_left(
        page,
        component="research",
        link_selector="#menuTable a.menubutton[href*='component=research']",
        markers=("#researchcomponent",),
    )


def go_to_shipyard(page) -> bool:
    return _go_left(
        page,
        component="shipyard",
        link_selector="#menuTable a.menubutton[href*='component=shipyard']",
        markers=("#shipyardcomponent",),
    )


def go_to_defenses(page) -> bool:
    return _go_left(
        page,
        component="defenses",
        link_selector="#menuTable a.menubutton[href*='component=defenses']",
        markers=("#defensescomponent",),
    )


def go_to_fleet(page) -> bool:
    return _go_left(
        page,
        component="fleetdispatch",
        link_selector="#menuTable a.menubutton[href*='component=fleetdispatch']",
        markers=("#fleet1", "#fleet2", "#fleetdispatchcomponent", "#sendFleet"),
    )


def go_to_galaxy(page) -> bool:
    return _go_left(
        page,
        component="galaxy",
        link_selector="#menuTable a.menubutton[href*='component=galaxy']",
        markers=("#galaxycomponent", "#galaxytable"),
    )


def go_to_empire(page) -> bool:
    return _go_left(
        page,
        component="empire",
        link_selector="#menuTable a.menubutton[href*='component=empire']",
        new_tab=True,
    )


def go_to_alliance(page) -> bool:
    return _go_left(
        page,
        component="alliance",
        link_selector="#menuTable a.menubutton[href*='component=alliance']",
        markers=("#alliancecomponent",),
    )


def go_to_combat_sim(page) -> bool:
    return _go_left(
        page,
        component="combatsim",
        link_selector="#menuTable a.menubutton[href*='component=combatsim']",
        new_tab=True,
    )


def go_to_officers(page) -> bool:
    return _go_left(
        page,
        component="officersmess",
        link_selector="#menuTable a.menubutton[href*='component=officersmess']",
        markers=("#officersmesscomponent",),
    )


def go_to_shop(page) -> bool:
    return _go_left(
        page,
        component="shop",
        link_selector="#menuTable a.menubutton[href*='component=shop']",
        markers=("#shopcomponent",),
    )


def go_to_artifact_shop(page) -> bool:
    return _go_left(
        page,
        component="artifactshop",
        link_selector="#menuTable a.menubutton[href*='component=artifactshop']",
        markers=("#artifactshopcomponent",),
    )


# --- małe ikony (.menu_icon a) ---


def go_to_production_queue(page) -> bool:
    return _go_left(
        page,
        component="productionqueue",
        link_selector="#menuTable .menu_icon a[href*='component=productionqueue']",
        markers=("#productionqueuecomponent",),
    )


def go_to_resource_settings(page) -> bool:
    return _go_left(
        page,
        component="resourcesettings",
        link_selector="#menuTable .menu_icon a[href*='component=resourcesettings']",
        markers=("#resourcesettingscomponent",),
    )


def go_to_lifeform_research(page) -> bool:
    return _go_left(
        page,
        component="lfresearch",
        link_selector="#menuTable .menu_icon a[href*='component=lfresearch']",
        markers=("#lfresearchcomponent", "#lfresearch .tier1Container", ".tier1Container"),
    )


def go_to_resource_market(page) -> bool:
    return _go_left(
        page,
        component="trader",
        href_part="component=trader&action=resources",
        link_selector="#menuTable .menu_icon a[href*='action=resources']",
        url_extra="action=resources",
        markers=("#tradercomponent",),
    )


def go_to_technology_tree(page) -> bool:
    return _go_left(
        page,
        component="technologytree",
        link_selector="#menuTable .menu_icon a[href*='component=technologytree']",
        new_tab=True,
    )


def go_to_fleet_movement(page) -> bool:
    return _go_left(
        page,
        component="movement",
        link_selector="#menuTable .menu_icon a[href*='component=movement']",
        markers=("#movementcomponent", "#fleetMovement"),
    )


def go_to_alliance_broadcast(page) -> bool:
    return _go_left(
        page,
        component="alliance",
        href_part="tab=broadcast",
        link_selector="#menuTable .menu_icon a[href*='tab=broadcast']",
        url_extra="tab=broadcast",
        markers=("#alliancecomponent",),
    )


def go_to_inventory(page) -> bool:
    return _go_left(
        page,
        component="shop",
        href_part="page=inventory",
        link_selector="#menuTable .menu_icon a[href*='page=inventory']",
        url_extra="page=inventory",
        markers=("#shopcomponent",),
    )


# --- górny widget IPI ---


def go_to_ipi(page) -> bool:
    """Overlay „Następna misja” nad lewym barem."""
    if _any_visible(page, ("#ipimenucontent .overlay", "#ajaxMenu")):
        # już coś z IPI / overlay — nie klikamy drugi raz na ślepo
        holder = page.locator("#ipiInnerMenuContentHolder").first
        try:
            if holder.count() > 0:
                return True
        except Exception:
            pass
    link = page.locator("#ipiInnerMenuContentHolder, #ipimenucontent a.overlay").first
    try:
        if link.count() == 0:
            return False
    except Exception:
        return False
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.0, 0.35)
    return True
