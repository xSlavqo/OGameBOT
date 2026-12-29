"""Odczyt Surowców / Stacji z bieżącego widoku gry → obiekt planety."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.game.account.model import Planet
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.calc.data import BUILDINGS, UNITS

_SHIP_QUEUE_MAX = 40
from backend.bot.log import logger

# Surowce: kopalnie, energia, magazyny.
_SUPPLY_LEVEL_IDS = {1, 2, 3, 4, 12, 22, 23, 24}
# Stacja: roboty, stocznia, lab, nanity, …
_FACILITY_LEVEL_IDS = {14, 15, 21, 31, 33, 34, 36, 44, 45}
_LEVEL_IDS = _SUPPLY_LEVEL_IDS | _FACILITY_LEVEL_IDS
_SHIP_IDS = {202, 203, 212, 217}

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

    const levelFromText = (text) => {
        const m = String(text || '').match(/(\\d+)/);
        return m ? Number(m[1]) : NaN;
    };

    const readBuildingQueue = () => {
        const box = document.querySelector('#productionboxbuildingcomponent');
        if (!box || box.querySelector('td.idle')) return [];
        const seen = new Set();
        const rows = [];
        box.querySelectorAll('[onclick*="cancelbuilding"]').forEach((el) => {
            const onclick = el.getAttribute('onclick') || '';
            const m = onclick.match(/cancelbuilding\\s*\\(\\s*(\\d+)\\s*,\\s*(\\d+)/);
            if (!m) return;
            const id = Number(m[1]);
            const listId = String(m[2]);
            const key = id + ':' + listId;
            if (seen.has(key)) return;
            seen.add(key);
            let to = NaN;
            const tip = el.getAttribute('data-tooltip-title') || '';
            const tm = tip.match(/poziomu\\s+(\\d+)/i) || onclick.match(/poziomu\\s+(\\d+)/i);
            if (tm) to = Number(tm[1]);
            if (!Number.isFinite(to)) {
                const cell = el.closest('td, tr') || el.parentElement;
                const lvl = cell && cell.querySelector
                    ? cell.querySelector('.level, .ausbau .level, span.level')
                    : null;
                to = levelFromText(lvl && lvl.textContent);
            }
            if (!Number.isFinite(to)) {
                const table = el.closest('table') || box;
                const lvl = table.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
                to = levelFromText(lvl && lvl.textContent);
            }
            const table = el.closest('table') || box;
            const timeEl = table.querySelector('time.countdown[data-end], time[data-end]');
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            if (!Number.isFinite(id) || !Number.isFinite(to)) return;
            rows.push({
                id,
                to,
                start: Number.isFinite(start) ? start : 0,
                end: Number.isFinite(end) ? end : 0,
                listId,
            });
        });
        // Bez cancel (rzadki DOM) — jeden aktywny z timera.
        if (!rows.length) {
            const timeEl = box.querySelector('time.countdown[data-end], time[data-end]');
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const lvl = box.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
            const to = levelFromText(lvl && lvl.textContent);
            const th = box.querySelector('th');
            let id = NaN;
            // fallback: aktywna ikona na liście technologii
            const activeLi = document.querySelector(
                '#producers li[data-status="active"][data-technology], #technologies li[data-status="active"][data-technology]'
            );
            if (activeLi) id = Number(activeLi.getAttribute('data-technology'));
            if (Number.isFinite(id) && Number.isFinite(to) && Number.isFinite(end) && end > 0) {
                rows.push({
                    id,
                    to,
                    start: Number.isFinite(start) ? start : 0,
                    end,
                    listId: '',
                });
            }
        }
        // Pierwszy wiersz z end > 0 = aktywny (opłacony); reszta w kolejce gry.
        rows.sort((a, b) => {
            const ae = a.end > 0 ? 0 : 1;
            const be = b.end > 0 ? 0 : 1;
            if (ae !== be) return ae - be;
            return 0;
        });
        return rows.slice(0, 5);
    };

    const readShipQueue = () => {
        const box = document.querySelector('#productionboxshipyardcomponent');
        if (!box || box.querySelector('td.idle')) return [];
        const rows = [];
        const qtyFromTextNodes = (el) => {
            let qty = NaN;
            const walk = (node) => {
                if (!node) return;
                if (node.nodeType === 3) {
                    const m = String(node.textContent || '').match(/\\d+/);
                    if (m) qty = Number(m[0]);
                } else if (node.nodeType === 1) {
                    const tag = String(node.tagName || '');
                    if (tag === 'IMG' || tag === 'TIME' || tag === 'SCRIPT') return;
                    node.childNodes.forEach(walk);
                }
            };
            walk(el);
            return qty;
        };
        const qtyFromEl = (el) => {
            const sum = el.querySelector('.shipSumCount');
            if (sum) {
                const v = Number(String(sum.textContent || '').replace(/[^0-9]/g, ''));
                if (Number.isFinite(v) && v > 0) return v;
            }
            return qtyFromTextNodes(el);
        };
        const idFromHref = (root) => {
            const a = root.querySelector('a[href*="openTech="]');
            if (!a) return NaN;
            const m = String(a.getAttribute('href') || '').match(/openTech=(\\d+)/);
            return m ? Number(m[1]) : NaN;
        };
        const nameFrom = (root) => {
            const img = root.querySelector('img.queuePic[alt], img[alt]');
            const alt = img && (img.getAttribute('alt') || img.getAttribute('title'));
            if (alt) return String(alt).trim();
            const th = root.querySelector('th');
            return th ? String(th.textContent || '').trim() : '';
        };
        const unixSec = (raw) => {
            const n = Number(raw);
            if (!Number.isFinite(n) || n <= 0) return 0;
            return n > 1e12 ? n / 1000 : n;
        };
        const isoDurSec = (iso) => {
            const m = String(iso || '').match(/PT(?:(\\d+)H)?(?:(\\d+)M)?(?:(\\d+(?:\\.\\d+)?)S)?/i);
            if (!m) return 0;
            return (Number(m[1] || 0) * 3600) + (Number(m[2] || 0) * 60) + Number(m[3] || 0);
        };
        const timesFrom = (root) => {
            // Gra często nie daje data-end — tylko datetime="PT17H9M29S".
            const timeEl = root.querySelector('time.shipyardCountdown')
                || root.querySelector('time.countdown[data-end], time[data-end], time.countdown');
            let start = timeEl ? unixSec(timeEl.getAttribute('data-start')) : 0;
            let end = timeEl ? unixSec(timeEl.getAttribute('data-end')) : 0;
            if (end <= 0 && timeEl) {
                const sec = isoDurSec(timeEl.getAttribute('datetime'));
                if (sec > 0) {
                    const now = Date.now() / 1000;
                    end = now + sec;
                    if (start <= 0) start = now;
                }
            }
            return { start, end };
        };
        const push = (id, name, qty, start, end) => {
            if (!Number.isFinite(qty) || qty < 1) return;
            rows.push({
                id: Number.isFinite(id) ? id : 0,
                name: String(name || ''),
                quantity: qty,
                start: Number.isFinite(start) ? start : 0,
                end: Number.isFinite(end) ? end : 0,
            });
        };
        const active = box.querySelector('table.construction');
        if (active && !active.querySelector('td.idle')) {
            const t = timesFrom(active);
            push(idFromHref(active), nameFrom(active), qtyFromEl(active), t.start, t.end);
        }
        box.querySelectorAll('table.queue td').forEach((td) => {
            push(NaN, nameFrom(td), qtyFromEl(td), 0, 0);
        });
        return rows;
    };

    let active = null;
    const queue = readBuildingQueue();
    if (queue.length && queue[0].end > 0) {
        active = {
            id: queue[0].id,
            to: queue[0].to,
            start: queue[0].start,
            end: queue[0].end,
        };
    }
    if (!active) {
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
    }

    const ship_queue = readShipQueue();
    const view = document.querySelector('#facilitiescomponent, #facilities')
        ? 'facilities'
        : (document.querySelector('#suppliescomponent, #supplies, #producers') ? 'supplies' : '');
    return { buildings, ships, active, queue, ship_queue, view };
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


def _unit_id_from_name(name: str) -> int:
    label = str(name or "").strip().lower()
    if not label:
        return 0
    for tid, (_key, unit_name, _cost) in UNITS.items():
        if str(unit_name).lower() == label:
            return int(tid)
    for tid, (_key, unit_name, _cost) in UNITS.items():
        unit = str(unit_name).lower()
        if unit and unit in label:
            return int(tid)
    return 0


def _item_name(item_id: int) -> str:
    if item_id in BUILDINGS:
        return str(BUILDINGS[item_id][1])
    if item_id in UNITS:
        return str(UNITS[item_id][1])
    return ""


def apply_buildings_scan(
    planet: Planet,
    data: dict[str, Any],
    *,
    now: float | None = None,
    account=None,
    meta: dict[str, Any] | None = None,
    allowed_ids: set[int] | None = None,
) -> None:
    """Dopisz poziomy z widoku; kolejka budynków + stoczni z boxów. Nie kasuj poziomów spoza tej zakładki."""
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

        queue_raw = data.get("queue")
        if not isinstance(queue_raw, list):
            queue_raw = []
            active = data.get("active")
            if isinstance(active, dict):
                queue_raw = [active]

        paid_or_queued: list[dict[str, Any]] = []
        for i, row in enumerate(queue_raw[:5]):
            if not isinstance(row, dict):
                continue
            try:
                item_id = int(row.get("id") or 0)
                to_level = int(row.get("to") or 0)
            except (TypeError, ValueError):
                continue
            if not item_id or not to_level:
                continue
            start = float(row.get("start") or 0)
            end = float(row.get("end") or 0)
            # Aktywny budynek (slot 0 / timer) jest w OGame zawsze opłacony.
            paid = bool(end > 0 and (i == 0 or start > 0))
            if i == 0 and end > 0:
                paid = True
            elif start > 0 and end > moment:
                paid = True
            elif end <= 0:
                paid = False
            paid_or_queued.append(
                {
                    "id": item_id,
                    "name": _item_name(item_id),
                    "to": to_level,
                    "start": start,
                    "end": end,
                    "paid": paid,
                }
            )

        view = str(data.get("view") or "")
        if view in ("supplies", "facilities") or queue_raw or data.get("active") is not None:
            planet.build_queue = paid_or_queued[:5]
            planet.ensure_running_paid(moment)
        if view == "supplies":
            planet.supplies_scanned = True
        elif view == "facilities":
            planet.facilities_scanned = True

        ship_raw = data.get("ship_queue")
        if isinstance(ship_raw, list):
            ships_q: list[dict[str, Any]] = []
            for row in ship_raw[:_SHIP_QUEUE_MAX]:
                if not isinstance(row, dict):
                    continue
                try:
                    item_id = int(row.get("id") or 0)
                    qty = int(row.get("quantity") or row.get("qty") or 0)
                except (TypeError, ValueError):
                    continue
                if not item_id:
                    item_id = _unit_id_from_name(str(row.get("name") or ""))
                if not item_id or qty < 1:
                    continue
                ships_q.append(
                    {
                        "id": item_id,
                        "name": _item_name(item_id) or str(row.get("name") or ""),
                        "quantity": qty,
                        "start": float(row.get("start") or 0),
                        "end": float(row.get("end") or 0),
                        "paid": True,
                    }
                )
            # Box stoczni widać głównie na Surowcach; pusta = brak w grze.
            if view == "supplies" or ships_q or view == "facilities":
                if view == "supplies" or ships_q:
                    planet.ship_queue = ships_q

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

    from backend.bot.game.account.game_meta import apply_eco_and_hourly, read_universe_and_production
    from backend.bot.game.expeditions.ui import read_resource_bar

    # Kupkę nadpisuje tylko tick_resource_bar — tu bierzemy id planety + ewentualnie budynki.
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

    # Tempo/h z paska (bez ruszania kupki — to robi sync bara).
    if meta.get("eco_speed") or meta.get("hourly") or meta.get("energy") is not None:
        def _apply_meta(account_live) -> None:
            target_meta = account_live.planet(pid)
            if target_meta is not None:
                apply_eco_and_hourly(account_live, target_meta, meta)

        mutate_account(_apply_meta)

    buildings_ok = False
    active = None
    summary: dict[str, Any] = {}
    if view in ("supplies", "facilities"):
        data = read_buildings_page(page) or {}
        data["view"] = view
        active = data.get("active")
        allow = _SUPPLY_LEVEL_IDS if view == "supplies" else _FACILITY_LEVEL_IDS

        def _apply_scan(account_live) -> bool:
            target = account_live.planet(pid)
            if target is None:
                return False
            apply_buildings_scan(target, data, now=now, allowed_ids=allow)
            return True

        buildings_ok = bool(mutate_account(_apply_scan))
        if buildings_ok:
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
    logger.debug(
        "Live → %s view=%s budynki=%s active=%s eco=×%s hourly=%s",
        pid,
        view or "—",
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
        "buildings": buildings_ok,
        "active": active,
        "eco_speed": account_after.economy_speed,
    }
