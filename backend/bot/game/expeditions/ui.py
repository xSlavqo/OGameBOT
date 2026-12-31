"""UI ekspo: pasek planet / surowce. Wysyłka floty — fleet.send."""

from __future__ import annotations

from typing import Any

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.game.fleet.send import (
    click_continue_to_fleet2,
    click_send_fleet,
    ensure_mission_expedition,
    fill_ships,
    scan_fleetdispatch,
    send_fleet,
    set_expedition_hours,
    set_speed_percent,
    set_target_coords,
)
from backend.bot.game.nav.left import go_to_fleet
from backend.bot.log import logger

__all__ = [
    "click_continue_to_fleet2",
    "click_send_fleet",
    "ensure_mission_expedition",
    "fill_ships",
    "open_fleet_page",
    "refresh_fleet_page",
    "scan_fleetdispatch",
    "send_one_expedition",
    "set_expedition_hours",
    "set_speed_percent",
    "set_target_coords",
    "switch_home_planet",
]


def open_fleet_page(page) -> None:
    """Menu Flota — klik tylko gdy nie jesteśmy już na tej zakładce."""
    if not go_to_fleet(page):
        logger.debug("ekspo: nie otwarto zakładki Flota")
    page.wait_for_selector("#fleet1, #fleet2, #fleetdispatchcomponent", timeout=15000)


def _already_on_fleet(page) -> bool:
    """True gdy karta gry jest już na fleetdispatch."""
    try:
        url = str(page.url or "")
    except Exception:
        return False
    return "component=fleetdispatch" in url


def refresh_fleet_page(page) -> None:
    """Na Flocie wejdź od nowa. Z innej zakładki zwykłe otwarcie już ładuje świeże statki."""
    from backend.bot.game.nav.left import go_to_overview

    logger.info("odświeżam Flotę")
    if _already_on_fleet(page):
        if not go_to_overview(page):
            logger.debug("flota: nie otwarto Przeglądu przed odświeżeniem")
        human_delay(0.5, 0.2)
    open_fleet_page(page)


def switch_home_planet(page, planet_id: str) -> None:
    """Klik planety albo księżyca w #planetList jeśli nieaktywny. Pasek surowców koryguje obie."""
    pid = str(planet_id or "").strip()
    if not pid:
        return
    if _planet_list_active(page, pid):
        return
    leaving = read_resource_bar(page)
    link = _planet_list_link(page, pid)
    if link is None:
        logger.debug("ekspo: brak planety/księżyca #%s w planetList", pid)
        return
    human_click(link, dismiss=False, scroll=True)
    human_delay(1.6, 0.55)
    arrived = _wait_resource_bar(page, pid)
    apply_resource_bar_correction(leaving)
    apply_resource_bar_correction(arrived, page=page)


def _planet_list_link(page, planet_id: str):
    """planetlink (#planet-id) albo moonlink (cp=id w href)."""
    pid = str(planet_id or "").strip()
    planet = page.locator(f"#planetList #planet-{pid} a.planetlink")
    if planet.count() > 0:
        return planet.first
    moon = page.locator(
        f'#planetList a.moonlink[href*="cp={pid}"], '
        f'#planetList a.moonlink[data-link*="cp={pid}"]'
    )
    if moon.count() > 0:
        return moon.first
    return None


def _planet_list_active(page, planet_id: str) -> bool:
    pid = str(planet_id or "").strip()
    planet = page.locator(f"#planetList #planet-{pid} a.planetlink.active")
    if planet.count() > 0:
        return True
    moon = page.locator(
        f'#planetList a.moonlink.active[href*="cp={pid}"], '
        f'#planetList a.moonlink.active[data-link*="cp={pid}"]'
    )
    return moon.count() > 0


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
                const cpFrom = (el) => {
                    if (!el) return '';
                    const href = el.getAttribute('href') || el.getAttribute('data-link') || '';
                    const cp = href.match(/[?&]cp=(\\d+)/);
                    return cp ? cp[1] : '';
                };
                // Księżyc ma pierwszeństwo: planeta i księżyc mają tę samą nazwę (np. 002).
                const moonLink = document.querySelector(
                    '#planetList a.moonlink.active, #planetList .moonlink.active'
                );
                let id = cpFrom(moonLink);
                if (!id) id = meta('ogame-planet-id');
                if (!id) {
                    const link = document.querySelector(
                        '#planetList a.planetlink.active, #planetList .smallplanet a.planetlink.active'
                    );
                    const box = link && (link.closest('[id^=\"planet-\"]') || link.closest('.smallplanet'));
                    const domId = box && box.id ? String(box.id) : '';
                    const m = domId.match(/planet-(\\d+)/);
                    if (m) id = m[1];
                    if (!id) id = cpFrom(link);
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
    """Zapis kupki z paska na planetę albo księżyc. True gdy zapisano."""
    if not data:
        return False
    pid = str(data.get("id") or "").strip() or str(fallback_planet_id or "").strip()
    metal, crystal, deuterium = data.get("metal"), data.get("crystal"), data.get("deuterium")
    if not pid or metal is None or crystal is None or deuterium is None:
        return False
    from backend.bot.game.account.hub_scan import save_from_bar
    from backend.bot.game.account.store import correct_planet_stocks

    hub_ok = save_from_bar(data, source="pasek")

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

    try:
        from backend.bot.game.fleet.fuel_wait import maybe_clear_fuel_wait

        maybe_clear_fuel_wait(pid, int(deuterium))
    except Exception:
        pass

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
            from backend.bot.game.account.store import mutate_account

            meta = read_universe_and_production(page)
            if meta.get("eco_speed") or meta.get("hourly") or meta.get("energy") is not None:
                def _apply_meta(account) -> None:
                    planet = account.planet(pid)
                    if planet is not None:
                        apply_eco_and_hourly(account, planet, meta)

                mutate_account(_apply_meta)
        except Exception:
            pass
    return bool(ok or hub_ok)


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


def send_one_expedition(
    page,
    *,
    composition: dict[int, int],
    galaxy: int,
    system: int,
    speed_percent: int,
    duration_h: int,
    origin_id: str | None = None,
    wave_count: int = 0,
) -> None:
    """Jedna ekspo przez send_fleet (misja 15, cel :16)."""
    from backend.bot.core.state.settings import settings

    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.account.store import load_account

    oid = str(origin_id or get_active_expedition_home_id(load_account(), settings) or "").strip() or None
    send_fleet(
        page,
        origin_id=oid,
        ships=composition,
        galaxy=galaxy,
        system=system,
        position=16,
        mission=15,
        target_type=1,
        speed_percent=speed_percent,
        expedition_hours=duration_h,
        wave_count=int(wave_count or 0),
    )
