"""Siła wykonawcza autobudowy — skan, ROI, zielone strzałki, paczka satelit."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url, reload_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_shortcut, type_text
from backend.bot.core.state import settings
from backend.bot.game.account.constants import FACILITY_IDS, SUPPLY_IDS
from backend.bot.game.account.locks import building_blocked_until, shipyard_blocked_until
from backend.bot.game.account.model import Planet
from backend.bot.game.account.queue_flags import planet_queue_enabled
from backend.bot.game.account.schedule import pick_visit_batch, request_and_schedule
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.account.supplies import (
    apply_buildings_scan,
    detect_buildings_view,
    read_buildings_page,
)
from backend.bot.game.nav.left import go_to_facilities, go_to_overview, go_to_supplies
from backend.bot.log import logger

_SUPPLY_IDS = SUPPLY_IDS
_FACILITY_IDS = FACILITY_IDS
_MIN_FREE = 3
# Jedna wizyta onboardingu na raz — bez skakania co pół sekundy.
_onboard_until = 0.0
# Kolejka w bocie, a na pasku brak kluczyka — dwa live odczyty z rzędu.
_WRENCH_MISS_NEED = 2
_wrench_miss: dict[str, int] = {}
_wrench_watch_at = 0.0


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
    pid = str(planet.id)

    def _apply(account) -> None:
        target = account.planet(pid)
        if target is not None:
            apply_buildings_scan(target, data, allowed_ids=allow)

    mutate_account(_apply)
    _pull_scan_into(planet)
    return data


def _pull_scan_into(planet: Planet) -> None:
    """Po skanie na żywym koncie odśwież kopię używaną w wizycie (kolejka, poziomy)."""
    fresh = load_account().planet(planet.id)
    if fresh is None:
        return
    planet.buildings._mute = True
    try:
        planet.buildings.clear()
        for key, value in fresh.buildings.items():
            planet.buildings[str(key)] = int(value or 0)
    finally:
        planet.buildings._mute = False
    planet.ships = dict(fresh.ships)
    planet.build_queue = [dict(row) for row in (fresh.build_queue or [])]
    planet.ship_queue = [dict(row) for row in (fresh.ship_queue or [])]
    planet.supplies_scanned = bool(fresh.supplies_scanned)
    planet.facilities_scanned = bool(fresh.facilities_scanned)
    planet.supplies_at = float(fresh.supplies_at or 0)
    planet.lf_race = fresh.lf_race
    planet.lf_population = int(fresh.lf_population or 0)
    planet.lf_food = int(fresh.lf_food or 0)
    planet.lf_buildings = dict(fresh.lf_buildings or {})
    planet.lf_building_queue = (
        None
        if fresh.lf_building_queue is None
        else [dict(row) for row in fresh.lf_building_queue]
    )
    planet.lf_technologies = {
        slot: dict(row) for slot, row in (fresh.lf_technologies or {}).items()
    }
    planet.lf_research_queue = (
        None
        if fresh.lf_research_queue is None
        else [dict(row) for row in fresh.lf_research_queue]
    )
    planet.lf_tier_populations = dict(fresh.lf_tier_populations or {})
    planet.lf_scanned_at = float(fresh.lf_scanned_at or 0)
    if fresh.temperature_max is not None:
        planet.temperature_max = int(fresh.temperature_max)
    planet.recalc()


def _refresh_bar(page) -> None:
    try:
        from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

        bar = read_resource_bar(page)
        if bar and bar.get("metal") is not None:
            apply_resource_bar_correction(bar, page=page)
    except Exception as exc:
        logger.debug("autobuild pasek — %s", exc)


def _fresh_energy_view(page, planet: Planet) -> None:
    """Przed liczeniem dziury energii: F5, kolejka stoczni, świeży pasek."""
    try:
        reload_page(page)
    except Exception as exc:
        logger.debug("autobuild F5 przed energią — %s", exc)
    if not go_to_supplies(page):
        return
    human_delay(0.8, 0.25)
    _scan_page(page, planet, view="supplies")
    _refresh_bar(page)
    fresh = load_account().planet(planet.id)
    if fresh is None:
        return
    planet.energy_left = fresh.energy_left
    planet.bar_at = float(fresh.bar_at or 0)
    planet.ship_queue = [dict(row) for row in (fresh.ship_queue or [])]
    planet.sat_hold_qty = int(getattr(fresh, "sat_hold_qty", 0) or 0)
    planet.sat_hold_until = float(getattr(fresh, "sat_hold_until", 0) or 0)
    planet.metal = int(fresh.metal)
    planet.crystal = int(fresh.crystal)
    planet.deuterium = int(fresh.deuterium)


def _note_sat_order(planet: Planet, qty: int) -> None:
    """Zapisz paczkę satelitów: w bilansie do świeżego paska po końcu budowy."""
    if qty < 1:
        return
    from backend.bot.game.calc.costs import unit_time_s

    now = time.time()
    until = now
    for row in planet.ship_queue or []:
        if int(row.get("id") or 0) != 212:
            continue
        end = float(row.get("end") or 0)
        if end > until:
            until = end
    if until <= now:
        speed = 1.0
        if planet.account is not None:
            speed = float(planet.account.economy_speed or 1.0)
        until = now + unit_time_s(
            212,
            qty,
            shipyard=int(planet.level(21) or 0),
            nanite=int(planet.level(15) or 0),
            speed=speed,
        )
    pid = str(planet.id)

    def _apply(account) -> None:
        target = account.planet(pid)
        if target is not None:
            target.note_sat_order(qty, until)

    mutate_account(_apply)
    planet.note_sat_order(qty, until)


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


def _sats_requirements_ok(page) -> bool:
    """Na Surowcach: satelita da się zbudować (stocznia / wymagania gry)."""
    icon = page.locator('li[data-technology="212"]').first
    try:
        if icon.count() < 1:
            return False
        status = str(icon.get_attribute("data-status") or "").lower()
        title = str(icon.get_attribute("data-tooltip-title") or "")
        if status == "off":
            return False
        if "nie są osiągnięte" in title or "Wymagania" in title:
            return False
        return True
    except Exception:
        return False


def _sync_facilities(page, planet: Planet) -> bool:
    """Stacja: roboty + stocznia — gdy satelity w grze są zablokowane."""
    if not go_to_facilities(page):
        return False
    human_delay(0.8, 0.25)
    _scan_page(page, planet, view="facilities")
    _refresh_bar(page)
    logger.info(
        "autobuild: satelity niedostępne → skan stacji (roboty %s, stocznia %s)",
        planet.level(14),
        planet.level(21),
    )
    return True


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


def _queue_has_step(planet: Planet, item_id: int, to_level: int) -> bool:
    for row in planet.build_queue or []:
        if int(row.get("id") or 0) == int(item_id) and int(row.get("to") or 0) == int(to_level):
            return True
    return False


def _paid_build_running(planet: Planet) -> bool:
    now = time.time()
    for i, row in enumerate(planet.build_queue or []):
        paid = planet.row_is_paid(row, i, now) if hasattr(planet, "row_is_paid") else bool(row.get("paid"))
        if paid and float(row.get("end") or 0) > now:
            return True
    return False


def _try_start_unpaid_queue(page, planet: Planet, tab: str) -> list[dict[str, Any]]:
    """Odpal pierwszy wiszący slot: gra sama, albo klik gdy nie ma go w kolejce."""
    from backend.bot.game.account.schedule import unpaid_queue_can_start

    if _paid_build_running(planet):
        return []
    steps = planet.unpaid_build_steps() if hasattr(planet, "unpaid_build_steps") else []
    if not steps:
        return []
    first = steps[0]
    item_id = int(first.get("item_id") or 0)
    to_level = int(first.get("to_level") or 0)
    if not item_id or not to_level:
        return []
    now = time.time()
    until, reason = building_blocked_until(planet.account, planet, item_id, now)
    if until > now + 1e-6:
        logger.info(
            "autobuild: wisząca kolejka %s zablokowana (%s) do %.0f",
            item_id,
            reason,
            until,
        )
        return []

    if _queue_has_step(planet, item_id, to_level):
        # Już stoi w kolejce gry — nie klikamy drugi raz (to dodałoby kolejny poziom).
        human_delay(0.55, 0.2)
        _scan_page(page, planet, view=tab)
        _refresh_bar(page)
        if _paid_build_running(planet):
            return [{"item_id": item_id, "to_level": to_level}]
        return []

    if not unpaid_queue_can_start(planet):
        return []
    need_tab = "facilities" if item_id in _FACILITY_IDS else "supplies"
    if need_tab != tab:
        if need_tab == "facilities":
            go_to_facilities(page)
        else:
            go_to_supplies(page)
        human_delay(0.8, 0.25)
        _scan_page(page, planet, view=need_tab)
        tab = need_tab
        if _queue_has_step(planet, item_id, to_level):
            return []
    if not _click_upgrade(page, item_id):
        if not _reload_for_arrow(page, planet, tab, item_id):
            logger.info("autobuild: wisząca kolejka — brak strzałki %s", item_id)
            return []
    human_delay(0.55, 0.2)
    return [{"item_id": item_id, "to_level": to_level}]


def _log_eco_energy(
    planet: Planet,
    batch: dict[str, Any],
    clicking: list[dict[str, Any]],
    sat_qty: int,
) -> None:
    from backend.bot.game.account.eco_energy import (
        MINE_IDS,
        eco_sats_needed,
        energy_after_builds,
        energy_log_line,
    )
    from backend.bot.game.account.place_names import planet_label

    mines = [row for row in clicking if int(row.get("item_id") or 0) in MINE_IDS]
    reason = str(batch.get("reason") or "")
    if not mines and reason != "energy_patch" and sat_qty < 1:
        return
    logger.info(energy_log_line(planet, clicking=mines or None, sat_qty=sat_qty))
    after = energy_after_builds(planet, mines or None)
    if mines and sat_qty < 1 and after < 0:
        logger.warning(
            "Energia %s: klik kopalni bez satelitów, po budowach bilans na minusie",
            planet_label(planet) or planet.id,
        )
    if reason == "energy_patch" and sat_qty > 0:
        need = eco_sats_needed(planet, None)
        logger.info(
            "Dokładam satelity %s: budowa w toku bez pokrycia, +%s (plan %s)",
            planet_label(planet) or planet.id,
            sat_qty,
            need,
        )


def run_visit(
    planet: Planet,
    orders: list[dict[str, Any]],
    *,
    page=None,
    now: float | None = None,
) -> dict[str, Any]:
    """Jedna wizyta: przy satelitach najpierw wymagania, potem saty i budynek."""
    if not planet_queue_enabled(planet.id):
        return {"ok": True, "reason": "planet_paused", "built": [], "sats": 0}
    moment = time.time() if now is None else float(now)
    if page is None:
        return {"ok": False, "reason": "no_page", "built": [], "sats": 0}

    _fresh_energy_view(page, planet)
    painted = request_and_schedule(planet, now=moment)
    orders = list(painted.get("orders") or orders)
    batch = pick_visit_batch(planet, orders, now=moment)
    if not batch.get("ok"):
        return {"ok": False, "reason": batch.get("reason") or "none", "built": [], "sats": 0}

    sats = int(batch.get("sat_qty") or 0)
    tab = str(batch.get("tab") or "supplies")
    clicking = [dict(row) for row in (batch.get("buildings") or []) if isinstance(row, dict)]
    _log_eco_energy(planet, batch, clicking, sats)

    # Fala z satelitami: zawsze najpierw Surowce i sprawdzenie wymagań.
    if sats > 0:
        if not go_to_supplies(page):
            return {"ok": False, "reason": "nav", "built": [], "sats": 0}
        human_delay(0.9, 0.3)
        tab = "supplies"
        _scan_page(page, planet, view=tab)
        _refresh_bar(page)
        # Box stoczni: transporter w toku + saty w queue → nie dokładaj drugiej paczki.
        painted = request_and_schedule(planet, now=moment)
        fresh = pick_visit_batch(planet, list(painted.get("orders") or []), now=moment)
        if fresh.get("ok"):
            batch = fresh
            sats = int(batch.get("sat_qty") or 0)
        logger.info(
            "autobuild: stocznia saty_w_kolejce=%s plan_dolewka=%s",
            planet.pending_sats(),
            sats,
        )
        yard_until, yard_why = shipyard_blocked_until(planet, moment)
        if yard_until > moment + 1e-6:
            logger.info(
                "autobuild: satelity zablokowane (%s) do %.0f",
                yard_why,
                yard_until,
            )
            sats = 0
            sats_ok = False
        elif sats < 1:
            sats_ok = False
        elif not _sats_requirements_ok(page):
            # Stocznia jeszcze nie stoi — skan Stacji i klik budynków (stocznia), bez satelit.
            _sync_facilities(page, planet)
            sats = 0
            sats_ok = False
            tab = "facilities"
        elif not _build_satellites(page, sats):
            _scan_page(page, planet, view="supplies")
            return {
                "ok": False,
                "reason": "sats_click",
                "built": [],
                "sats": 0,
                "sat_attempt": sats,
            }
        else:
            sats_ok = True
            _scan_page(page, planet, view="supplies")
            _note_sat_order(planet, sats)
        if not sats_ok:
            mines = [row for row in (batch.get("buildings") or []) if int(row.get("item_id") or 0) in (1, 2, 3)]
            if mines:
                logger.warning(
                    "Energia %s: kopalnia nie rusza — satelitów nie da się zbudować w tej wizycie",
                    planet.name or planet.id,
                )
                batch["buildings"] = [
                    row for row in (batch.get("buildings") or []) if int(row.get("item_id") or 0) not in (1, 2, 3)
                ]
    else:
        sats_ok = False
        mines = [row for row in (batch.get("buildings") or []) if int(row.get("item_id") or 0) in (1, 2, 3)]
        if mines:
            from backend.bot.game.account.eco_energy import energy_after_builds, pending_sat_count, sat_energy_each

            after = energy_after_builds(planet, mines)
            cover = pending_sat_count(planet) * sat_energy_each(planet)
            if after + cover < 0:
                logger.warning(
                    "Energia %s: kopalnia nie rusza — brak satelitów w tej wizycie",
                    planet.name or planet.id,
                )
                batch["buildings"] = [
                    row for row in (batch.get("buildings") or []) if int(row.get("item_id") or 0) not in (1, 2, 3)
                ]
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
    if str(batch.get("reason") or "") == "queue_start":
        started = _try_start_unpaid_queue(page, planet, tab)
        _scan_page(page, planet, view=tab)
        _refresh_bar(page)
        return {
            "ok": True,
            "reason": "queue_start" if started else "queue_wait",
            "built": started,
            "sats": 0,
            "sat_attempt": 0,
        }

    for row in batch.get("buildings") or []:
        item_id = int(row.get("item_id") or 0)
        if not item_id:
            continue
        until, reason = building_blocked_until(planet.account, planet, item_id, moment)
        if until > moment + 1e-6:
            logger.info(
                "autobuild: budynek %s zablokowany (%s) — pomijam klik",
                item_id,
                reason,
            )
            if item_id == 31:
                continue
            break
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

    # FŻ tylko przy włączonej budowie — inaczej bot sam nie wchodzi w Formy Życia.
    if bool(getattr(settings, "lf_build_enabled", False)):
        try:
            from backend.bot.game.account.lifeforms import scan_planet_lifeforms

            scan_planet_lifeforms(page, str(planet.id))
        except Exception as exc:
            logger.debug("Onboarding FŻ %s — %s", planet.name or planet.id, exc)

    if temp is not None:
        planet.temperature_max = temp
        pid = str(planet.id)

        def _apply_temp(account) -> None:
            target = account.planet(pid)
            if target is not None:
                target.temperature_max = temp

        mutate_account(_apply_temp)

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


def _note_wrench_mismatch() -> None:
    """Live pasek: kolejka budynków w bocie, a kluczyka nie ma — licz kolejne trafienia."""
    global _wrench_watch_at
    from backend.bot.game.planet_watch.store import get_planets_snapshot

    snap = get_planets_snapshot()
    if str(snap.get("source") or "") != "live":
        return
    updated = float(snap.get("updated_at") or 0)
    if updated <= 0 or updated <= _wrench_watch_at:
        return
    _wrench_watch_at = updated

    account = load_account()
    seen: set[str] = set()
    for row in snap.get("planets") or []:
        pid = str(row.get("planet_id") or "").strip()
        if not pid:
            continue
        seen.add(pid)
        planet = account.planet(pid)
        if planet is None:
            _wrench_miss.pop(pid, None)
            continue
        has_queue = bool(planet.build_queue)
        has_wrench = bool(row.get("building"))
        if has_queue and not has_wrench:
            _wrench_miss[pid] = int(_wrench_miss.get(pid) or 0) + 1
            logger.info(
                "Pasek %s: kolejka w bocie bez kluczyka (%s/%s)",
                planet.name or pid,
                _wrench_miss[pid],
                _WRENCH_MISS_NEED,
            )
        else:
            _wrench_miss[pid] = 0

    for pid in list(_wrench_miss):
        if pid not in seen:
            del _wrench_miss[pid]


def _planet_needs_queue_resync(planet: Planet) -> bool:
    return int(_wrench_miss.get(str(planet.id)) or 0) >= _WRENCH_MISS_NEED


def resync_planet_queues(page, planet: Planet) -> dict[str, Any]:
    """
    Rozjazd kolejki: Surowce (budynki + stocznia + kupka) → Stacja.
    Skan nadpisuje kolejkę z gry. Nie buduje.
    """
    from backend.bot.game.expeditions.ui import switch_home_planet

    switch_home_planet(page, planet.id)
    human_delay(0.6, 0.2)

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

    logger.info(
        "Sync kolejki %s: budynki=%s stocznia=%s",
        planet.name or planet.id,
        len(planet.build_queue or []),
        len(planet.ship_queue or []),
    )
    return {
        "ok": True,
        "reason": "queue_resync",
        "planet_id": planet.id,
        "queue": len(planet.build_queue or []),
        "ships": len(planet.ship_queue or []),
    }


def tick_planet_sim(context) -> dict[str, Any]:
    """
    Planety z paska: nowa / bez skanu → onboard.
    Kolejka bez kluczyka (2×) → sync Surowce+Stacja.
    Pełne planety liczą plan w pamięci (request_and_schedule).
    """
    global _onboard_until
    _note_wrench_mismatch()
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
    if missing is not None:
        result = onboard_planet(page, missing)
        _wrench_miss[str(missing.id)] = 0
        # Po wejściu chwila przerwy — nie skacz od razu na następną.
        _onboard_until = time.time() + 8.0
        return result

    stale = next(
        (
            row
            for row in planets
            if not planet_needs_onboard(row) and _planet_needs_queue_resync(row)
        ),
        None,
    )
    if stale is not None:
        result = resync_planet_queues(page, stale)
        if result.get("ok"):
            _wrench_miss[str(stale.id)] = 0
            fresh = load_account()
            planet = fresh.planet(str(stale.id))
            if planet is not None:
                request_and_schedule(planet)
        _onboard_until = time.time() + 8.0
        return result

    # Oś + dosył: jeden przebieg orkiestratora.
    from backend.bot.game.account.orchestrator import plan_account

    painted = plan_account(account)
    n = sum(1 for row in (painted.get("planets") or {}).values() if row.get("ok") is not False)
    return {"ok": True, "reason": "simulated", "n": n}


def tick_autobuild(context) -> dict[str, Any]:
    """Tick silnika: pierwsza pełna planeta z gotowym batchem (≥3 wolne sloty)."""
    if not bool(settings.autobuild_enabled):
        return {"ok": True, "reason": "disabled"}
    from backend.bot.game.fleet.alarm_fs import alarm_fs_busy
    from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

    if alarm_fs_busy():
        return {"ok": True, "reason": "alarm_fs"}
    if fs_landing_quiet():
        return {"ok": True, "reason": "fs_landing"}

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

    from backend.bot.game.account.orchestrator import plan_account

    painted_all = plan_account(account)
    chosen = None
    orders: list[dict[str, Any]] = []
    for planet in account.planets.values():
        if not planet_queue_enabled(planet.id):
            continue
        if planet_needs_onboard(planet):
            continue
        painted = (painted_all.get("planets") or {}).get(str(planet.id)) or {}
        batch = pick_visit_batch(planet, list(painted.get("orders") or []))
        reason = str(batch.get("reason") or "")
        if planet.free_build_slots() < _MIN_FREE and reason not in (
            "energy_patch",
            "queue_start",
            "energia_fz",
        ):
            from backend.bot.game.account.dispatch_audit import audit_every, stock_of

            audit_every(
                f"slots_{planet.id}",
                30.0,
                "build",
                reason="slots",
                planet=str(planet.id),
                name=str(planet.name or planet.id),
                free=int(planet.free_build_slots()),
                stock=stock_of(planet),
            )
            continue
        if batch.get("ok"):
            chosen = planet
            orders = list(painted.get("orders") or [])
            break
        from backend.bot.game.account.dispatch_audit import audit_every, stock_of

        audit_every(
            f"batch_{planet.id}",
            30.0,
            "build",
            reason=reason or "none",
            planet=str(planet.id),
            name=str(planet.name or planet.id),
            free=int(planet.free_build_slots()),
            stock=stock_of(planet),
        )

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

    logger.info(
        "Autobudowa %s: budynki=%s sat=%s (%s)",
        pid,
        [int(r.get("item_id") or 0) for r in result.get("built") or []],
        result.get("sats"),
        result.get("reason"),
    )
    from backend.bot.game.account.dispatch_audit import audit, caps_of, queue_of, stock_of

    fresh = load_account()
    now_planet = fresh.planet(pid) or planet
    audit(
        "build",
        reason=str(result.get("reason") or "done"),
        planet=pid,
        name=str(now_planet.name or pid),
        built=[int(r.get("item_id") or 0) for r in result.get("built") or []],
        sats=int(result.get("sats") or 0),
        stock=stock_of(now_planet),
        cap=caps_of(now_planet),
        queue=queue_of(now_planet),
        free=int(now_planet.free_build_slots()) if hasattr(now_planet, "free_build_slots") else 0,
    )
    result["planet_id"] = pid
    return result


def execute_orders(
    planet: Planet,
    orders: list[dict[str, Any]],
    *,
    page=None,
    now: float | None = None,
) -> dict[str, Any]:
    """Jedna wizyta autobudowy: zielone strzałki + ewentualnie paczka satelit."""
    return run_visit(planet, orders, page=page, now=now)
