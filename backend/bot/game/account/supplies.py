"""Odczyt Surowców / Stacji z bieżącego widoku gry → obiekt planety."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.game.account.model import Planet
from backend.bot.game.account.store import load_account, save_account
from backend.bot.game.calc.data import BUILDINGS, UNITS
from backend.bot.log import logger

# Surowce: kopalnie, energia, magazyny.
_SUPPLY_LEVEL_IDS = {1, 2, 3, 4, 12, 22, 23, 24}
# Stacja: roboty, stocznia, lab, nanity, …
_FACILITY_LEVEL_IDS = {14, 15, 21, 31, 33, 34, 36, 44, 45}
_LEVEL_IDS = _SUPPLY_LEVEL_IDS | _FACILITY_LEVEL_IDS
_SHIP_IDS = {212, 217}

# Co 30 s: sprawdź planetę + zakładkę — aktualizuj tylko to, co widać.
_LIVE_GAP_S = 30.0
_last_live_at = 0.0

_READ_TECH_JS = """() => {
    const buildings = {};
    const ships = {};
    const nodes = document.querySelectorAll(
        '#producers li[data-technology], #facilities #technologies li[data-technology], #technologies li[data-technology]'
    );
    nodes.forEach((li) => {
        const id = Number(li.getAttribute('data-technology'));
        if (!Number.isFinite(id)) return;
        const levelEl = li.querySelector('.level[data-value]');
        const amountEl = li.querySelector('.amount[data-value]');
        if (levelEl) {
            const v = Number(levelEl.getAttribute('data-value'));
            if (Number.isFinite(v)) buildings[id] = v;
        }
        if (amountEl) {
            const v = Number(amountEl.getAttribute('data-value'));
            if (Number.isFinite(v)) ships[id] = v;
        }
    });

    let active = null;
    const activeLi = document.querySelector(
        '#producers li[data-status="active"][data-technology], #technologies li[data-status="active"][data-technology]'
    );
    if (activeLi) {
        const id = Number(activeLi.getAttribute('data-technology'));
        const start = Number(activeLi.getAttribute('data-start'));
        const end = Number(activeLi.getAttribute('data-end'));
        let to = null;
        const tl = activeLi.querySelector('.targetlevel[data-value]');
        if (tl) to = Number(tl.getAttribute('data-value'));
        if (!Number.isFinite(to) && Number.isFinite(buildings[id])) to = buildings[id] + 1;
        if (Number.isFinite(id) && Number.isFinite(end) && end > 0 && Number.isFinite(to)) {
            active = { id, to, start: Number.isFinite(start) ? start : 0, end };
        }
    }
    if (!active) {
        const box = document.querySelector('#productionboxbuildingcomponent');
        if (box) {
            const abort = box.querySelector('[onclick*="cancelbuilding"]');
            const onclick = abort ? (abort.getAttribute('onclick') || '') : '';
            const idMatch = onclick.match(/cancelbuilding\\s*\\(\\s*(\\d+)/);
            const timeEl = box.querySelector('time.countdown[data-end], time[data-end]');
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            let to = null;
            const lvl = box.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
            const t = (lvl && lvl.textContent) || '';
            const m = t.match(/(\\d+)/);
            if (m) to = Number(m[1]);
            const id = idMatch ? Number(idMatch[1]) : NaN;
            if (Number.isFinite(id) && Number.isFinite(end) && end > 0 && Number.isFinite(to)) {
                active = { id, to, start: Number.isFinite(start) ? start : 0, end };
            }
        }
    }
    const view = document.querySelector('#facilitiescomponent, #facilities')
        ? 'facilities'
        : (document.querySelector('#suppliescomponent, #supplies, #producers') ? 'supplies' : '');
    return { buildings, ships, active, view };
}"""


def detect_buildings_view(page) -> str:
    """'supplies' | 'facilities' | ''."""
    try:
        return str(
            page.evaluate(
                """() => {
                    if (document.querySelector('#facilitiescomponent, #facilities')) return 'facilities';
                    if (document.querySelector('#suppliescomponent, #supplies, #producers')) return 'supplies';
                    return '';
                }"""
            )
            or ""
        )
    except Exception:
        return ""


def read_buildings_page(page) -> dict[str, Any] | None:
    """Odczyt DOM bieżącej zakładki Surowce/Stacja."""
    try:
        data = page.evaluate(_READ_TECH_JS)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def read_supplies_page(page) -> dict[str, Any] | None:
    return read_buildings_page(page)


def apply_buildings_scan(
    planet: Planet,
    data: dict[str, Any],
    *,
    now: float | None = None,
    account=None,
    meta: dict[str, Any] | None = None,
    allowed_ids: set[int] | None = None,
) -> None:
    """Dopisz poziomy z widoku; slot paid z DOM. Nie kasuj poziomów spoza tej zakładki."""
    moment = time.time() if now is None else float(now)
    allow = allowed_ids if allowed_ids is not None else _LEVEL_IDS
    planet.buildings._mute = True
    try:
        raw_buildings = data.get("buildings") or {}
        for key, value in raw_buildings.items():
            try:
                tid = int(key)
            except (TypeError, ValueError):
                continue
            if tid not in allow:
                continue
            planet.buildings[str(tid)] = int(value or 0)

        raw_ships = data.get("ships") or {}
        for key, value in raw_ships.items():
            try:
                tid = int(key)
            except (TypeError, ValueError):
                continue
            if tid not in _SHIP_IDS:
                continue
            planet.ships[str(tid)] = int(value or 0)

        unpaid = [dict(row) for row in (planet.build_queue or []) if not row.get("paid")]
        paid: list[dict[str, Any]] = []
        active = data.get("active")
        if isinstance(active, dict):
            item_id = int(active.get("id") or 0)
            to_level = int(active.get("to") or 0)
            end = float(active.get("end") or 0)
            start = float(active.get("start") or 0)
            if item_id and to_level and end > 0:
                name = ""
                if item_id in BUILDINGS:
                    name = str(BUILDINGS[item_id][1])
                elif item_id in UNITS:
                    name = str(UNITS[item_id][1])
                paid = [
                    {
                        "id": item_id,
                        "name": name,
                        "to": to_level,
                        "start": start,
                        "end": end,
                        "paid": True,
                    }
                ]
                unpaid = [
                    row
                    for row in unpaid
                    if not (int(row.get("id") or 0) == item_id and int(row.get("to") or 0) == to_level)
                ]

        # Widok z kolejką budynków → zsynchronizuj paid (brak = pusto w grze).
        view = str(data.get("view") or "")
        if view in ("supplies", "facilities") or active is not None or paid:
            planet.build_queue = (paid + unpaid)[:5]
        planet.supplies_at = moment
    finally:
        planet.buildings._mute = False
        planet.recalc()
    if account is not None and meta:
        from backend.bot.game.account.game_meta import apply_eco_and_hourly

        apply_eco_and_hourly(account, planet, meta)


def apply_supplies_scan(
    planet: Planet,
    data: dict[str, Any],
    *,
    now: float | None = None,
    account=None,
    meta: dict[str, Any] | None = None,
) -> None:
    apply_buildings_scan(
        planet,
        data,
        now=now,
        account=account,
        meta=meta,
        allowed_ids=_LEVEL_IDS,
    )


def tick_supplies_scan(context) -> dict[str, Any]:
    """Alias — ten sam live tick."""
    return tick_live_page(context)


def tick_live_page(context) -> dict[str, Any]:
    """
    Co 30 s: bez przełączania zakładek.
    1) która planeta (pasek / active)
    2) jaki przegląd (Surowce / Stacja / inny)
    3) aktualizuj obiekt tym, co da się odczytać (pasek zawsze; budynki tylko na Surowcach/Stacji)
    """
    global _last_live_at
    now = time.time()
    if now - _last_live_at < _LIVE_GAP_S:
        return {"ok": True, "reason": "throttle"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    from backend.bot.game.account.game_meta import read_universe_and_production
    from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

    bar = read_resource_bar(page)
    view = detect_buildings_view(page)
    meta = read_universe_and_production(page)

    account = load_account()
    pid = str((bar or {}).get("id") or "").strip()
    if not pid and len(account.planets) == 1:
        pid = str(next(iter(account.planets.values())).id)
    planet = account.planet(pid) if pid else None
    if planet is None:
        _last_live_at = now
        return {"ok": False, "reason": "unknown_planet", "bar": bar, "view": view}

    # Pasek: kupka + eco/hourly — na każdej zakładce gry.
    bar_ok = False
    if bar and bar.get("metal") is not None:
        bar_ok = bool(
            apply_resource_bar_correction(bar, fallback_planet_id=pid, page=page)
        )

    buildings_ok = False
    active = None
    summary: dict[str, Any] = {}
    if view in ("supplies", "facilities"):
        data = read_buildings_page(page) or {}
        data["view"] = view
        active = data.get("active")
        allow = _SUPPLY_LEVEL_IDS if view == "supplies" else _FACILITY_LEVEL_IDS
        fresh = load_account()
        target = fresh.planet(pid)
        if target is not None:
            # meta już w bar correction; tu tylko poziomy z tej zakładki
            apply_buildings_scan(target, data, now=now, allowed_ids=allow)
            save_account(fresh)
            buildings_ok = True
            buildings = data.get("buildings") or {}
            keys = (1, 2, 3, 4, 22, 23, 24) if view == "supplies" else (14, 15, 21, 31, 33, 34, 36, 44, 45)
            summary = {
                str(k): buildings.get(k, buildings.get(str(k)))
                for k in keys
                if k in buildings or str(k) in buildings
            }

    _last_live_at = now
    account_after = load_account()
    planet_after = account_after.planet(pid)
    logger.info(
        "Live → %s view=%s bar=%s budynki=%s active=%s eco=×%s hourly=%s",
        pid,
        view or "—",
        "ok" if bar_ok else "—",
        summary or ("ok" if buildings_ok else "—"),
        active,
        account_after.economy_speed,
        planet_after.hourly if planet_after else None,
    )
    return {
        "ok": True,
        "reason": "live",
        "planet_id": pid,
        "view": view,
        "bar": bar_ok,
        "buildings": buildings_ok,
        "active": active,
        "eco_speed": account_after.economy_speed,
    }
