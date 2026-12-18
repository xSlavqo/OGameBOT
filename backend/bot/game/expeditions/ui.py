"""UI wysyłki ekspo — tylko human_click / type_text."""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_shortcut, type_text
from backend.bot.core.control import control
from backend.bot.game.expeditions.compose import SHIP_META
from backend.bot.game.nav.left import go_to_fleet
from backend.bot.log import logger


def scan_fleetdispatch(page) -> dict[str, Any]:
    """Odczyt zmiennych JS ze strony Flota."""
    raw = page.evaluate(
        """() => {
            const ships = (typeof shipsOnPlanet !== 'undefined' && Array.isArray(shipsOnPlanet))
                ? shipsOnPlanet : [];
            const cur = (typeof currentPlanet !== 'undefined' && currentPlanet)
                ? currentPlanet : null;
            return {
                shipsOnPlanet: ships,
                currentPlanet: cur,
                expeditionCount: typeof expeditionCount !== 'undefined' ? expeditionCount : 0,
                maxExpeditionCount: typeof maxExpeditionCount !== 'undefined' ? maxExpeditionCount : 0,
                fleetCount: typeof fleetCount !== 'undefined' ? fleetCount : 0,
                maxFleetCount: typeof maxFleetCount !== 'undefined' ? maxFleetCount : 0,
                maxSystem: typeof MAX_SYSTEM !== 'undefined' ? MAX_SYSTEM : 499,
            };
        }"""
    )
    if not isinstance(raw, dict):
        return {
            "shipsOnPlanet": [],
            "currentPlanet": None,
            "expeditionCount": 0,
            "maxExpeditionCount": 0,
            "fleetCount": 0,
            "maxFleetCount": 0,
            "maxSystem": 499,
        }
    return raw


def open_fleet_page(page) -> None:
    """Menu Flota — klik tylko gdy nie jesteśmy już na tej zakładce."""
    if go_to_fleet(page):
        return
    logger.debug("ekspo: nie otwarto zakładki Flota")
    page.wait_for_selector("#fleet1, #fleetdispatchcomponent", timeout=15000)


def switch_home_planet(page, planet_id: str) -> None:
    """Klik planety w #planetList jeśli nieaktywna. Pasek surowców koryguje obie planety."""
    pid = str(planet_id or "").strip()
    if not pid:
        return
    active = page.locator(f"#planetList #planet-{pid} a.planetlink.active")
    if active.count() > 0:
        return
    leaving = read_resource_bar(page)
    link = page.locator(f"#planetList #planet-{pid} a.planetlink").first
    if link.count() == 0:
        logger.debug("ekspo: brak planety #%s w planetList", pid)
        return
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.6, 0.55)
    arrived = _wait_resource_bar(page, pid)
    apply_resource_bar_correction(leaving)
    apply_resource_bar_correction(arrived, page=page)


def read_resource_bar(page) -> dict | None:
    """Kupka M/K/D + id aktywnej planety. Preferuj resourcesBar (źródło gry), potem data-raw."""
    try:
        data = page.evaluate(
            """() => {
                const fromDom = (sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return null;
                    const n = el.getAttribute('data-raw');
                    if (n != null && n !== '') {
                        const v = Number(String(n).replace(/\\s/g, '').replace(/\\./g, '').replace(',', '.'));
                        return Number.isFinite(v) ? Math.floor(v) : null;
                    }
                    const t = (el.textContent || '').replace(/\\s/g, '').replace(/\\./g, '').replace(',', '.');
                    const v = Number(t);
                    return Number.isFinite(v) ? Math.floor(v) : null;
                };
                const meta = (name) => {
                    const el = document.querySelector('head meta[name=\"' + name + '\"]');
                    return el ? String(el.getAttribute('content') || '').trim() : '';
                };
                let id = meta('ogame-planet-id');
                if (!id) {
                    const link = document.querySelector(
                        '#planetList a.planetlink.active, #planetList .smallplanet a.planetlink.active'
                    );
                    const box = link && (link.closest('[id^=\"planet-\"]') || link.closest('.smallplanet'));
                    const domId = box && box.id ? String(box.id) : '';
                    const m = domId.match(/planet-(\\d+)/);
                    if (m) id = m[1];
                    if (!id && link) {
                        const href = link.getAttribute('href') || link.getAttribute('data-link') || '';
                        const cp = href.match(/[?&]cp=(\\d+)/);
                        if (cp) id = cp[1];
                    }
                }
                let metal = null;
                let crystal = null;
                let deuterium = null;
                let energy = null;
                let storage_metal = null;
                let storage_crystal = null;
                let storage_deuterium = null;
                try {
                    const bar = (typeof resourcesBar !== 'undefined' && resourcesBar)
                        ? resourcesBar
                        : (window.resourcesBar || null);
                    const res = bar && bar.resources ? bar.resources : null;
                    const take = (row) => {
                        if (!row || row.amount == null) return null;
                        const v = Number(row.amount);
                        return Number.isFinite(v) ? Math.floor(v) : null;
                    };
                    const takeStorage = (row) => {
                        if (!row) return null;
                        const raw = row.storage != null ? row.storage : (row.max != null ? row.max : row.capacity);
                        if (raw == null) return null;
                        const v = Number(raw);
                        return Number.isFinite(v) && v > 0 ? Math.floor(v) : null;
                    };
                    if (res) {
                        metal = take(res.metal);
                        crystal = take(res.crystal);
                        deuterium = take(res.deuterium);
                        energy = take(res.energy);
                        storage_metal = takeStorage(res.metal);
                        storage_crystal = takeStorage(res.crystal);
                        storage_deuterium = takeStorage(res.deuterium);
                    }
                } catch (e) {}
                if (metal == null) metal = fromDom('#resources_metal');
                if (crystal == null) crystal = fromDom('#resources_crystal');
                if (deuterium == null) deuterium = fromDom('#resources_deuterium');
                if (energy == null) energy = fromDom('#resources_energy');
                return {
                    id, metal, crystal, deuterium, energy,
                    storage_metal, storage_crystal, storage_deuterium,
                };
            }"""
        )
    except Exception as exc:
        from backend.bot.log import logger

        logger.debug("read_resource_bar evaluate — %s", exc)
        return None
    return data if isinstance(data, dict) else None


def apply_resource_bar_correction(
    data: dict | None,
    *,
    fallback_planet_id: str = "",
    page=None,
    next_gap_s: float | None = None,
) -> bool:
    """Zapis kupki z paska na obiekt planety. True gdy zapisano."""
    if not data:
        return False
    pid = str(data.get("id") or "").strip() or str(fallback_planet_id or "").strip()
    metal, crystal, deuterium = data.get("metal"), data.get("crystal"), data.get("deuterium")
    if not pid or metal is None or crystal is None or deuterium is None:
        return False
    from backend.bot.game.account.store import correct_planet_stocks

    energy = data.get("energy")
    try:
        energy_i = int(energy) if energy is not None else None
    except (TypeError, ValueError):
        energy_i = None

    def _cap(key: str) -> int | None:
        raw = data.get(key)
        if raw is None:
            return None
        try:
            amount = int(raw)
        except (TypeError, ValueError):
            return None
        return amount if amount > 0 else None

    ok = bool(
        correct_planet_stocks(
            pid,
            int(metal),
            int(crystal),
            int(deuterium),
            energy=energy_i,
            next_gap_s=next_gap_s,
            storage_metal=_cap("storage_metal"),
            storage_crystal=_cap("storage_crystal"),
            storage_deuterium=_cap("storage_deuterium"),
        )
    )
    if ok and page is not None:
        try:
            from backend.bot.game.account.game_meta import apply_eco_and_hourly, read_universe_and_production
            from backend.bot.game.account.store import load_account, save_account

            meta = read_universe_and_production(page)
            if meta.get("eco_speed") or meta.get("hourly") or meta.get("energy") is not None:
                account = load_account()
                planet = account.planet(pid)
                if planet is not None:
                    apply_eco_and_hourly(account, planet, meta)
                    save_account(account)
        except Exception:
            pass
    return ok


def correct_resource_bar_now(page) -> bool:
    """Jednorazowy odczyt paska → correct_planet_stocks."""
    return apply_resource_bar_correction(read_resource_bar(page), page=page)


def _wait_resource_bar(page, planet_id: str) -> dict | None:
    """Czeka, aż pasek przełączy się na nową planetę."""
    last = None
    for _ in range(8):
        last = read_resource_bar(page)
        if last and str(last.get("id") or "") == str(planet_id):
            return last
        human_delay(0.35, 0.1)
    return last


def _fill_input(page, selector: str, value: str) -> None:
    loc = page.locator(selector).first
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.25, 0.1)
    press_shortcut(page, "Control", "a")
    time.sleep(random.uniform(0.05, 0.12))
    type_text(page, str(value))
    # blur — OGame przelicza
    loc.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")
    human_delay(0.35, 0.12)


def fill_ships(page, composition: dict[int, int]) -> None:
    """Wpisz ilości na fleet1."""
    for ship_id, amount in composition.items():
        meta = SHIP_META.get(int(ship_id))
        if not meta or amount <= 0:
            continue
        name = meta["input"]
        sel = f"#shipsChosen input[name='{name}'], input[name='{name}']"
        _fill_input(page, sel, str(int(amount)))


def click_continue_to_fleet2(page) -> None:
    btn = page.locator("#continueToFleet2.on, #continueToFleet2").first
    human_click(btn, dismiss=False, scroll=True)
    human_delay(1.2, 0.4)
    page.wait_for_selector("#fleet2", timeout=12000)


def _input_value(page, selector: str) -> str:
    loc = page.locator(selector).first
    if loc.count() == 0:
        return ""
    try:
        return str(loc.input_value() or "").strip()
    except Exception:
        return ""


def set_target_coords(page, galaxy: int, system: int, position: int = 16) -> None:
    """Wpisz tylko te pola G/S/pos, które nie mają już dobrej wartości."""
    want = {
        "#galaxy": str(int(galaxy)),
        "#system": str(int(system)),
        "#position": str(int(position)),
    }
    changed = False
    for sel, value in want.items():
        current = _input_value(page, sel)
        if current == value:
            continue
        _fill_input(page, sel, value)
        changed = True
    if changed:
        human_delay(1.0, 0.35)
    else:
        human_delay(0.35, 0.12)


def ensure_mission_expedition(page) -> None:
    """Upewnij się, że misja 15 jest selected."""
    deadline = time.time() + 12.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        btn15 = page.locator("#button15")
        if btn15.count() and "on" in (btn15.first.get_attribute("class") or ""):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError("misja ekspo niedostępna (#button15)")

    mission = page.locator("#missionButton15").first
    cls = mission.get_attribute("class") or ""
    if "selected" not in cls:
        human_click(mission, dismiss=False, scroll=True)
        human_delay(0.7, 0.25)


def set_speed_percent(page, percent: int) -> None:
    """Klik paska prędkości (10…100 → data-step 1…10)."""
    pct = max(10, min(100, (int(percent) // 10) * 10))
    step = pct // 10
    current = page.evaluate(
        """() => {
            const el = document.querySelector('#speedPercentage');
            if (!el) return null;
            const v = el.getAttribute('value');
            return v == null ? null : Number(v);
        }"""
    )
    if current is not None and int(current) == step:
        return
    loc = page.locator(f"#speedPercentage .step[data-step='{step}']").first
    if loc.count() == 0:
        logger.debug("ekspo: brak stepu prędkości %s", step)
        return
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.55, 0.2)


def set_expedition_hours(page, hours: int) -> None:
    """Dropdown długości ekspo (1–4 h) — custom OGame dropdown."""
    h = max(1, min(4, int(hours)))
    # native select (ukryty) + custom
    page.evaluate(
        """(hours) => {
            const sel = document.querySelector('#expeditiontime');
            if (sel) {
                sel.value = String(hours);
                sel.dispatchEvent(new Event('change', {bubbles: true}));
            }
        }""",
        h,
    )
    # klik w widoczny dropdown przy timeline ekspo
    drop = page.locator(
        "#expeditiontimeline .dropdown.currentlySelected a, "
        "#expeditiontimeline span.dropdown.currentlySelected"
    ).first
    if drop.count() == 0:
        human_delay(0.3, 0.1)
        return
    current_txt = (drop.inner_text() or "").strip()
    if current_txt == str(h):
        return
    human_click(drop, dismiss=False, scroll=True)
    human_delay(0.45, 0.15)
    opt = page.locator(
        f".dropdownList a[data-value='{h}'], "
        f"ul.dropdownList a[data-value='{h}'], "
        f"a[rel][data-value='{h}']"
    ).first
    # OGame często pokazuje listę jako sibling
    if opt.count() == 0:
        opt = page.locator(f"a[data-value='{h}']").filter(has_text=str(h)).first
    if opt.count() == 0:
        logger.debug("ekspo: nie znalazłem opcji długości %sh", h)
        return
    human_click(opt, dismiss=False, scroll=False)
    human_delay(0.5, 0.18)


def click_send_fleet(page) -> None:
    btn = page.locator("#sendFleet.on, #sendFleet").first
    cls = btn.get_attribute("class") or ""
    if "on" not in cls:
        raise RuntimeError("#sendFleet nie jest aktywny")
    human_click(btn, dismiss=False, scroll=True)
    human_delay(1.5, 0.5)


def send_one_expedition(
    page,
    *,
    composition: dict[int, int],
    galaxy: int,
    system: int,
    speed_percent: int,
    duration_h: int,
) -> None:
    """Jedna flota: fleet1 → fleet2 → Wyślij (strona Flota już otwarta)."""
    fleet1 = page.locator("#fleet1")
    if fleet1.count() == 0 or not fleet1.first.is_visible():
        back = page.locator("#backToFleet1")
        if back.count() and back.first.is_visible():
            human_click(back.first, dismiss=False, scroll=True)
            human_delay(1.0, 0.35)
        else:
            open_fleet_page(page)

    reset = page.locator("#resetall")
    if reset.count() and reset.first.is_visible():
        human_click(reset.first, dismiss=False, scroll=True)
        human_delay(0.45, 0.15)

    fill_ships(page, composition)
    human_delay(0.6, 0.2)
    click_continue_to_fleet2(page)
    set_target_coords(page, galaxy, system, 16)
    ensure_mission_expedition(page)
    set_speed_percent(page, speed_percent)
    set_expedition_hours(page, duration_h)
    click_send_fleet(page)
