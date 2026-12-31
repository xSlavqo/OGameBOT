"""Skan Form Życia: budynki, badania, populacja, żywność, kolejki.

Czytamy DOM po `data-technology`, nie po nazwach — w slocie może stać technologia innej rasy.
Ten moduł tylko czyta i zapisuje Account. Budowę FŻ klika `lifeforms.click`.
"""

from __future__ import annotations

import re
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.state.settings import settings
from backend.bot.data.lifeforms import (
    building_name,
    race_from_building_id,
    race_from_tech_id,
    tech_slot,
    technology_name,
)
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.nav.left import go_to_lifeform_buildings, go_to_lifeform_research
from backend.bot.log import logger

_retry_at = 0.0
_pending_planet_id = ""

_READ_LF_BUILDINGS_JS = """() => {
    const root = document.querySelector('#lfbuildingscomponent, #lfbuildings');
    if (!root && !document.querySelector('#technologies li[data-technology^="11"], #technologies li[data-technology^="12"], #technologies li[data-technology^="13"], #technologies li[data-technology^="14"]')) {
        return null;
    }
    const buildings = {};
    document.querySelectorAll('#technologies li[data-technology]').forEach((li) => {
        const id = Number(li.getAttribute('data-technology'));
        if (!Number.isFinite(id) || id < 11101 || id > 14112) return;
        const kind = Math.floor(id / 100);
        if (kind !== 111 && kind !== 121 && kind !== 131 && kind !== 141) return;
        const levelEl = li.querySelector('.level[data-value]');
        const v = levelEl ? Number(levelEl.getAttribute('data-value')) : NaN;
        if (Number.isFinite(v)) buildings[id] = v;
    });
    const raceFromId = (id) => {
        const kind = Math.floor(Number(id) / 100);
        if (kind === 111) return 'humans';
        if (kind === 121) return 'rocktal';
        if (kind === 131) return 'mecha';
        if (kind === 141) return 'kaelesh';
        return '';
    };
    let race = '';
    const ids = Object.keys(buildings);
    if (ids.length) race = raceFromId(ids[0]);
    const rawOf = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const raw = el.getAttribute('data-raw');
        if (raw != null && raw !== '') {
            const n = Number(String(raw).replace(/\\s/g, ''));
            return Number.isFinite(n) ? Math.floor(n) : null;
        }
        return null;
    };
    const digits = (text) => {
        const n = Number(String(text || '').replace(/[^0-9]/g, ''));
        return Number.isFinite(n) ? n : null;
    };
    let population = rawOf('#resources_population');
    if (population == null) {
        const head = document.querySelector('.populationSubHeading span, .populationSubHeading');
        if (head) population = digits(head.textContent);
    }
    const food = rawOf('#resources_food');
    const levelFromText = (text) => {
        const m = String(text || '').match(/(\\d+)/);
        return m ? Number(m[1]) : NaN;
    };
    const timeOf = (root) => {
        if (!root) return null;
        return root.querySelector(
            'time.lfbuildingCountdown[data-end], time.countdown.lfbuildingCountdown[data-end], time.countdown[data-end], time[data-end]'
        );
    };
    const readQueue = (boxSel) => {
        const box = document.querySelector(boxSel);
        if (!box) return [];
        // Brak td.idle = kolejka zajęta, nawet gdy paczka +10 ma table.queue.
        if (box.querySelector('td.idle')) return [];
        const seen = new Set();
        const rows = [];
        const pushRow = (id, to, start, end) => {
            const key = String(id) + ':' + String(to);
            if (!Number.isFinite(id) || id <= 0 || !Number.isFinite(to) || to <= 0) return;
            if (seen.has(key)) return;
            seen.add(key);
            rows.push({
                id,
                to,
                start: Number.isFinite(start) ? start : 0,
                end: Number.isFinite(end) ? end : 0,
            });
        };
        const takeCancel = (el) => {
            const onclick = el.getAttribute('onclick') || '';
            const m = onclick.match(/cancel(?:lf)?building\\s*\\(\\s*(\\d+)/);
            if (!m) return;
            const id = Number(m[1]);
            let to = NaN;
            const tip = el.getAttribute('data-tooltip-title') || '';
            const tm = tip.match(/poziom(?:u)?\\s+(\\d+)/i) || onclick.match(/poziom(?:u)?\\s+(\\d+)/i);
            if (tm) to = Number(tm[1]);
            const table = el.closest('table') || box;
            if (!Number.isFinite(to)) {
                const lvl = table.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
                to = levelFromText(lvl && lvl.textContent);
            }
            const timeEl = timeOf(table);
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            pushRow(id, to, start, end);
        };
        box.querySelectorAll('[onclick*="cancellfbuilding"], [onclick*="cancelbuilding"]').forEach(takeCancel);
        box.querySelectorAll('table.queue tr, table.queue li').forEach((row) => {
            const cancel = row.querySelector('[onclick*="cancellfbuilding"], [onclick*="cancelbuilding"]');
            if (cancel) takeCancel(cancel);
        });
        if (!rows.length) {
            const timeEl = timeOf(box);
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const lvl = box.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
            const to = levelFromText(lvl && lvl.textContent);
            const activeLi = document.querySelector('#technologies li[data-status="active"][data-technology]');
            let id = activeLi ? Number(activeLi.getAttribute('data-technology')) : NaN;
            let target = to;
            if (!Number.isFinite(target) && activeLi) {
                const tl = activeLi.querySelector('.targetlevel[data-value]');
                if (tl) target = Number(tl.getAttribute('data-value'));
            }
            if (!Number.isFinite(id) || id <= 0) id = 1;
            if (!Number.isFinite(target) || target <= 0) target = 1;
            pushRow(id, target, start, Number.isFinite(end) ? end : 0);
        }
        return rows.slice(0, 5);
    };
    const queue = readQueue('#productionboxlfbuildingcomponent');
    return {
        view: 'lfbuildings',
        race,
        population,
        food,
        buildings,
        queue,
    };
}"""

_READ_LF_RESEARCH_JS = """() => {
    const root = document.querySelector('#lfresearchcomponent, #lfresearch, .tier1Container');
    if (!root) return null;
    const raceFromId = (id) => {
        const kind = Math.floor(Number(id) / 100);
        if (kind === 112) return 'humans';
        if (kind === 122) return 'rocktal';
        if (kind === 132) return 'mecha';
        if (kind === 142) return 'kaelesh';
        return '';
    };
    const digits = (text) => {
        const n = Number(String(text || '').replace(/[^0-9]/g, ''));
        return Number.isFinite(n) ? n : null;
    };
    const technologies = {};
    const slots = {};
    const tierPops = {};
    const readTier = (tier) => {
        const box = document.querySelector('.tier' + tier + 'Container');
        if (!box) return;
        const popEl = box.querySelector('.populationSubHeading span, .populationSubHeading');
        const pop = popEl ? digits(popEl.textContent) : null;
        if (pop != null) tierPops[String(tier)] = pop;
        const items = box.querySelectorAll('ul.icons > li');
        items.forEach((li, idx) => {
            if (idx >= 6) return;
            const slot = String((tier - 1) * 6 + idx + 1);
            const locked = !!li.querySelector('.research-locked, span.icon.medium.research-locked');
            const rawId = li.getAttribute('data-technology');
            const techId = Number(rawId);
            if (locked || rawId == null) {
                slots[slot] = {slot: Number(slot), state: locked ? 'locked' : 'empty'};
                return;
            }
            if (!Number.isFinite(techId) || techId <= 0) {
                slots[slot] = {slot: Number(slot), state: 'empty'};
                return;
            }
            const kind = Math.floor(techId / 100);
            if (kind !== 112 && kind !== 122 && kind !== 132 && kind !== 142) {
                slots[slot] = {slot: Number(slot), state: 'empty'};
                return;
            }
            const levelEl = li.querySelector('.level[data-value]');
            const level = levelEl ? Number(levelEl.getAttribute('data-value')) : 0;
            const status = String(li.getAttribute('data-status') || '');
            const race = raceFromId(techId);
            slots[slot] = {
                slot: Number(slot),
                state: 'selected',
                tech_id: techId,
                race,
                level: Number.isFinite(level) ? level : 0,
                status,
            };
            technologies[techId] = Number.isFinite(level) ? level : 0;
        });
    };
    readTier(1);
    readTier(2);
    readTier(3);
    if (!Object.keys(slots).length) {
        document.querySelectorAll('#technologies li[data-technology]').forEach((li) => {
            const id = Number(li.getAttribute('data-technology'));
            if (!Number.isFinite(id) || id <= 0) return;
            const kind = Math.floor(id / 100);
            if (kind !== 112 && kind !== 122 && kind !== 132 && kind !== 142) return;
            const levelEl = li.querySelector('.level[data-value]');
            const v = levelEl ? Number(levelEl.getAttribute('data-value')) : 0;
            technologies[id] = Number.isFinite(v) ? v : 0;
        });
    }
    const rawOf = (sel) => {
        const el = document.querySelector(sel);
        if (!el) return null;
        const raw = el.getAttribute('data-raw');
        if (raw != null && raw !== '') {
            const n = Number(String(raw).replace(/\\s/g, ''));
            return Number.isFinite(n) ? Math.floor(n) : null;
        }
        return null;
    };
    let population = tierPops['1'];
    if (population == null) population = rawOf('#resources_population');
    const food = rawOf('#resources_food');
    let race = '';
    const header = document.querySelector('header[style*="headerCache/lfresearch/"]');
    const headerStyle = header ? String(header.getAttribute('style') || '') : '';
    const raceMatch = headerStyle.match(/lfresearch\\/(humans|rocktal|mecha|kaelesh)/i);
    if (raceMatch) race = String(raceMatch[1] || '').toLowerCase();
    let artifacts = null;
    let artifactsCap = null;
    const slot01 = document.querySelector('#slot01');
    const artText = slot01 ? String(slot01.textContent || '') : '';
    const artMatch = artText.match(/([0-9][0-9.\\s]*)\\s*\\/\\s*([0-9][0-9.\\s]*)/);
    if (artMatch) {
        artifacts = digits(artMatch[1]);
        artifactsCap = digits(artMatch[2]);
    }
    const levelFromText = (text) => {
        const m = String(text || '').match(/(\\d+)/);
        return m ? Number(m[1]) : NaN;
    };
    const timeOf = (root) => {
        if (!root) return null;
        return root.querySelector(
            'time.lfresearchCountdown[data-end], time.countdown.lfresearchCountdown[data-end], time.countdown[data-end], time[data-end]'
        );
    };
    const readQueue = () => {
        const box = document.querySelector('#productionboxlfresearchcomponent');
        if (!box) return [];
        if (box.querySelector('td.idle')) return [];
        const seen = new Set();
        const rows = [];
        const pushRow = (id, to, start, end) => {
            const key = String(id) + ':' + String(to);
            if (!Number.isFinite(id) || id <= 0 || !Number.isFinite(to) || to <= 0) return;
            if (seen.has(key)) return;
            seen.add(key);
            rows.push({
                id,
                to,
                start: Number.isFinite(start) ? start : 0,
                end: Number.isFinite(end) ? end : 0,
            });
        };
        box.querySelectorAll('[onclick*="cancellfresearch"], [onclick*="cancelresearch"]').forEach((el) => {
            const onclick = el.getAttribute('onclick') || '';
            const m = onclick.match(/cancel(?:lf)?research\\s*\\(\\s*(\\d+)/);
            if (!m) return;
            const id = Number(m[1]);
            let to = NaN;
            const tip = el.getAttribute('data-tooltip-title') || '';
            const tm = tip.match(/poziom(?:u)?\\s+(\\d+)/i) || onclick.match(/poziom(?:u)?\\s+(\\d+)/i);
            if (tm) to = Number(tm[1]);
            const table = el.closest('table') || box;
            if (!Number.isFinite(to)) {
                const lvl = table.querySelector('.ausbau .level, td.desc.ausbau .level, span.level');
                to = levelFromText(lvl && lvl.textContent);
            }
            const timeEl = timeOf(table);
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            pushRow(id, to, start, end);
        });
        box.querySelectorAll('table.queue tr, table.queue li').forEach((row) => {
            const cancel = row.querySelector('[onclick*="cancellfresearch"], [onclick*="cancelresearch"]');
            if (!cancel) return;
            const onclick = cancel.getAttribute('onclick') || '';
            const m = onclick.match(/cancel(?:lf)?research\\s*\\(\\s*(\\d+)/);
            if (!m) return;
            const id = Number(m[1]);
            const tip = cancel.getAttribute('data-tooltip-title') || '';
            const tm = tip.match(/poziom(?:u)?\\s+(\\d+)/i);
            const to = tm ? Number(tm[1]) : NaN;
            pushRow(id, to, 0, 0);
        });
        if (!rows.length) {
            const timeEl = timeOf(box);
            const end = timeEl ? Number(timeEl.getAttribute('data-end')) : NaN;
            const start = timeEl ? Number(timeEl.getAttribute('data-start')) : NaN;
            const activeLi = document.querySelector(
                '#lfresearch li[data-status="active"][data-technology], #technologies li[data-status="active"][data-technology]'
            );
            let id = activeLi ? Number(activeLi.getAttribute('data-technology')) : NaN;
            let to = NaN;
            if (activeLi) {
                const tl = activeLi.querySelector('.targetlevel[data-value]');
                if (tl) to = Number(tl.getAttribute('data-value'));
                const cur = technologies[id];
                if (!Number.isFinite(to) && Number.isFinite(cur)) to = cur + 1;
            }
            if (!Number.isFinite(id) || id <= 0) id = 1;
            if (!Number.isFinite(to) || to <= 0) to = 1;
            pushRow(id, to, start, Number.isFinite(end) ? end : 0);
        }
        return rows.slice(0, 5);
    };
    return {
        view: 'lfresearch',
        race,
        population,
        food,
        artifacts,
        artifacts_cap: artifactsCap,
        tier_populations: tierPops,
        slots,
        technologies,
        queue: readQueue(),
    };
}"""


_DETECT_LF_NO_RACE_JS = """() => {
    const buildings = document.querySelector('#lfbuildingscomponent, #lfbuildings');
    if (buildings) return false;
    const settingsRoot = document.querySelector('#lfsettingscomponent, #lfsettings');
    if (!settingsRoot) return false;
    // Tekst z widocznego ostrzeżenia, nie z JS loca w <script>.
    const info = settingsRoot.querySelector('.informationalContent, .lfsettingsContentWrapper.informationalContent');
    const infoText = (info && info.innerText) || '';
    if (/Nie wybrano żadnej formy życia/i.test(infoText)) return true;
    if (settingsRoot.querySelector('.lifeformSelectedIcon')) return false;
    const enabledSelect = settingsRoot.querySelector(
        'a.selectLifeform:not(.disabled), #selectLifeform1:not(.disabled), #selectLifeform2:not(.disabled), #selectLifeform3:not(.disabled), #selectLifeform4:not(.disabled)'
    );
    return !!enabledSelect;
}"""


def detect_lf_buildings_view(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => !!document.querySelector('#lfbuildingscomponent, #lfbuildings')"""
            )
        )
    except Exception:
        return False


def detect_lf_no_race(page) -> bool:
    """True gdy planeta nie ma wybranej formy życia (lfsettings / komunikat / wybór rasy)."""
    try:
        return bool(page.evaluate(_DETECT_LF_NO_RACE_JS))
    except Exception:
        return False


def _url_is_lfsettings(page) -> bool:
    try:
        url = str(page.url or "")
    except Exception:
        return False
    return "component=lfsettings" in url


_CP_RE = re.compile(r"[?&]cp=(\d+)")


def _page_url_cp(page) -> str:
    try:
        url = str(page.url or "")
    except Exception:
        return ""
    match = _CP_RE.search(url or "")
    return match.group(1) if match else ""


def lf_page_matches_planet(page, planet_id: str) -> bool:
    """Czy otwarta strona to ta planeta: najpierw cp z URL, potem pasek zasobów."""
    want = str(planet_id or "").strip()
    if not want:
        return False
    cp = _page_url_cp(page)
    if cp:
        mapped = lf_planet_id(cp) or cp
        if mapped != want and cp != want:
            return False
        here = _planet_id_from_page(page)
        if here:
            here_mapped = lf_planet_id(here) or here
            if here_mapped != want and here != want:
                return False
        return mapped == want or cp == want
    here = _planet_id_from_page(page)
    if not here:
        return False
    mapped = lf_planet_id(here) or here
    return mapped == want or here == want


def detect_lf_research_view(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => !!document.querySelector('#lfresearch .tier1Container, #lfresearchcomponent .tier1Container, .tier1Container')"""
            )
        )
    except Exception:
        return False


def wait_lf_research_tier1(page, timeout_ms: int = 8000) -> bool:
    """Poczekaj na sloty Tier 1, zanim czytamy technologie."""
    try:
        page.wait_for_selector("#lfresearch .tier1Container", timeout=timeout_ms)
        return True
    except Exception:
        return detect_lf_research_view(page)


def read_lf_buildings_page(page) -> dict[str, Any] | None:
    try:
        data = page.evaluate(_READ_LF_BUILDINGS_JS)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def read_lf_research_page(page) -> dict[str, Any] | None:
    try:
        data = page.evaluate(_READ_LF_RESEARCH_JS)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def _queue_from_scan(raw: Any, *, research: bool) -> list[dict[str, Any]] | None:
    rows: list[dict[str, Any]] = []
    if not isinstance(raw, list):
        return None
    now = time.time()
    for i, item in enumerate(raw[:5]):
        if not isinstance(item, dict):
            continue
        try:
            item_id = int(item.get("id") or 0)
            to_level = int(item.get("to") or 0)
        except (TypeError, ValueError):
            continue
        if item_id <= 0 or to_level <= 0:
            continue
        start = float(item.get("start") or 0)
        end = float(item.get("end") or 0)
        paid = bool(end > 0 and (i == 0 or start > 0 or end > now))
        name = technology_name(item_id) if research else building_name(item_id)
        ready_at = float(item.get("ready_at") or 0)
        if ready_at <= 0 and end > 0:
            from backend.bot.game.lifeforms.planner import LF_QUEUE_BUFFER_S

            ready_at = end + LF_QUEUE_BUFFER_S
        rows.append(
            {
                "id": item_id,
                "name": name,
                "to": to_level,
                "start": start,
                "end": end,
                "ready_at": ready_at,
                "paid": paid,
            }
        )
    # td.idle / pusta kolejka ze skanu → None, nie wisząca pusta lista.
    return rows or None


def apply_lf_buildings_scan(planet, data: dict[str, Any], *, now: float | None = None) -> None:
    """Nadpisz rasę, poziomy budynków FŻ i kolejkę budowy. Populacja/żywność gdy są w odczycie."""
    moment = time.time() if now is None else float(now)
    raw_buildings = data.get("buildings") or {}
    levels: dict[str, int] = {}
    race = str(data.get("race") or "").strip() or None
    for key, value in raw_buildings.items():
        try:
            tech_id = int(key)
        except (TypeError, ValueError):
            continue
        guessed = race_from_building_id(tech_id)
        if not guessed:
            continue
        if not race:
            race = guessed
        try:
            levels[str(tech_id)] = max(0, int(value or 0))
        except (TypeError, ValueError):
            continue
    if levels:
        planet.lf_buildings = levels
    if race:
        planet.lf_race = race
    if data.get("population") is not None:
        try:
            planet.lf_population = max(0, int(data.get("population") or 0))
        except (TypeError, ValueError):
            pass
    if data.get("food") is not None:
        try:
            planet.lf_food = max(0, int(data.get("food") or 0))
        except (TypeError, ValueError):
            pass
    if "queue" in data:
        planet.lf_building_queue = _queue_from_scan(data.get("queue"), research=False)
        from backend.bot.game.lifeforms.planner import expire_lf_queues

        expire_lf_queues(planet, now=moment)
    planet.lf_scanned_at = moment


def apply_lf_no_race_scan(planet, *, now: float | None = None) -> None:
    """Planeta bez wybranej rasy: czyścimy FŻ i zapisujemy skan, żeby nie wracać w kółko."""
    moment = time.time() if now is None else float(now)
    planet.lf_race = None
    planet.lf_buildings = {}
    planet.lf_building_queue = None
    planet.lf_technologies = {}
    planet.lf_research_queue = None
    planet.lf_tier_populations = {}
    planet.lf_scanned_at = moment


def _slot_row_from_scan(slot: int, raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    state = str(raw.get("state") or "").strip().lower()
    if state in ("locked", "empty"):
        return {"slot": slot, "state": state}
    try:
        tech_id = int(raw.get("tech_id") or raw.get("id") or 0)
        level = int(raw.get("level") or 0)
    except (TypeError, ValueError):
        return None
    if tech_id <= 0:
        return {"slot": slot, "state": "empty"}
    race = str(raw.get("race") or "").strip() or (race_from_tech_id(tech_id) or "")
    status = str(raw.get("status") or "")
    return {
        "slot": slot,
        "state": "selected",
        "tech_id": tech_id,
        "race": race,
        "level": max(0, level),
        "status": status,
    }


def apply_lf_research_scan(planet, data: dict[str, Any], *, now: float | None = None) -> None:
    """Nadpisz sloty 1–18 z tierów: selected / empty / locked, także tech innej rasy."""
    moment = time.time() if now is None else float(now)
    slots: dict[str, dict[str, Any]] = {}
    raw_slots = data.get("slots")
    if isinstance(raw_slots, dict) and raw_slots:
        for key, value in raw_slots.items():
            try:
                slot = int(key)
            except (TypeError, ValueError):
                continue
            if slot < 1 or slot > 18:
                continue
            row = _slot_row_from_scan(slot, value)
            if row:
                slots[str(slot)] = row
    else:
        raw = data.get("technologies") or {}
        for key, value in raw.items():
            try:
                tech_id = int(key)
                level = int(value or 0)
            except (TypeError, ValueError):
                continue
            slot = tech_slot(tech_id)
            if slot < 1:
                continue
            slots[str(slot)] = {
                "slot": slot,
                "state": "selected",
                "tech_id": tech_id,
                "race": race_from_tech_id(tech_id) or "",
                "level": max(0, level),
                "status": "",
            }
    planet.lf_technologies = slots
    race = str(data.get("race") or "").strip().lower()
    if race in ("humans", "rocktal", "mecha", "kaelesh"):
        planet.lf_race = race
    tier_raw = data.get("tier_populations") or {}
    tiers: dict[str, int] = {}
    if isinstance(tier_raw, dict):
        for key, value in tier_raw.items():
            try:
                tier = int(key)
                pop = int(value or 0)
            except (TypeError, ValueError):
                continue
            if 1 <= tier <= 3:
                tiers[str(tier)] = max(0, pop)
    if tiers:
        planet.lf_tier_populations = tiers
        if "1" in tiers:
            planet.lf_population = tiers["1"]
    if data.get("population") is not None:
        try:
            planet.lf_population = max(0, int(data.get("population") or 0))
        except (TypeError, ValueError):
            pass
    if data.get("food") is not None:
        try:
            planet.lf_food = max(0, int(data.get("food") or 0))
        except (TypeError, ValueError):
            pass
    if planet.account is not None:
        if data.get("artifacts") is not None:
            try:
                planet.account.lf_artifacts = max(0, int(data.get("artifacts") or 0))
            except (TypeError, ValueError):
                pass
        if data.get("artifacts_cap") is not None:
            try:
                planet.account.lf_artifacts_cap = max(0, int(data.get("artifacts_cap") or 0))
            except (TypeError, ValueError):
                pass
    if "queue" in data:
        planet.lf_research_queue = _queue_from_scan(data.get("queue"), research=True)
        from backend.bot.game.lifeforms.planner import expire_lf_queues

        expire_lf_queues(planet, now=moment)
    planet.lf_scanned_at = moment


def _planet_id_from_page(page) -> str:
    from backend.bot.game.expeditions.ui import read_resource_bar

    bar = read_resource_bar(page) or {}
    pid = str(bar.get("id") or "").strip()
    if pid:
        return pid
    account = load_account()
    if len(account.planets) == 1:
        return str(next(iter(account.planets.values())).id)
    return ""


def _apply_buildings_from_page(page, planet_id: str, *, now: float | None = None) -> bool:
    data = read_lf_buildings_page(page)
    if not data:
        return False

    def _apply(account) -> bool:
        planet = account.planet(planet_id)
        if planet is None:
            return False
        apply_lf_buildings_scan(planet, data, now=now)
        return True

    return bool(mutate_account(_apply))


def _apply_no_race_from_page(page, planet_id: str, *, now: float | None = None) -> bool:
    """Kasowanie rasy tylko ze skanu FŻ, na właściwym cp i przy jawnym braku rasy."""
    if not lf_page_matches_planet(page, planet_id):
        logger.warning("Skan FŻ %s: złe cp — nie kasuję rasy ani budynków", planet_id)
        return False
    if not detect_lf_no_race(page):
        logger.warning("Skan FŻ %s: brak potwierdzenia braku rasy — nie kasuję", planet_id)
        return False

    def _apply(account) -> bool:
        planet = account.planet(planet_id)
        if planet is None:
            return False
        apply_lf_no_race_scan(planet, now=now)
        return True

    return bool(mutate_account(_apply))


def _apply_research_from_page(page, planet_id: str, *, now: float | None = None) -> bool:
    data = read_lf_research_page(page)
    if not data:
        return False

    def _apply(account) -> bool:
        planet = account.planet(planet_id)
        if planet is None:
            return False
        apply_lf_research_scan(planet, data, now=now)
        return True

    return bool(mutate_account(_apply))


def lf_planet_id(raw_id: str) -> str:
    """Tylko planeta z Account.planets. Księżyc → planeta-matka, nigdy id księżyca."""
    pid = str(raw_id or "").strip()
    if not pid:
        return ""
    try:
        account = load_account()
    except Exception:
        return ""
    if account.planet(pid) is not None:
        return pid
    moon = account.moon(pid) if hasattr(account, "moon") else None
    if moon is None:
        return ""
    parent = str(getattr(moon, "parent_planet_id", "") or "").strip()
    if parent and account.planet(parent) is not None:
        return parent
    return ""


def _unscanned_planet_id() -> str:
    """Pierwsza planeta bez odczytu FŻ (`lf_scanned_at` puste / 0)."""
    try:
        account = load_account()
    except Exception:
        return ""
    for planet in account.planets.values():
        if float(getattr(planet, "lf_scanned_at", 0) or 0) <= 0:
            return str(planet.id)
    return ""


def scan_planet_lifeforms(page, planet_id: str) -> dict[str, Any]:
    """Wejdź w budynki FŻ i badania FŻ tej planety i zapisz odczyt. Nic nie buduje."""
    from backend.bot.game.expeditions.ui import switch_home_planet

    pid = lf_planet_id(planet_id)
    if not pid:
        return {"ok": False, "reason": "not_planet", "planet_id": str(planet_id or "")}
    switch_home_planet(page, pid)
    human_delay(0.6, 0.2)
    here = _planet_id_from_page(page)
    if here and lf_planet_id(here) != pid:
        return {"ok": False, "reason": "wrong_body", "planet_id": pid}
    if _page_url_cp(page) and not lf_page_matches_planet(page, pid):
        return {"ok": False, "reason": "wrong_body", "planet_id": pid}

    # Przed kliknięciem: tylko DOM. Sam URL lfsettings może być stroną zarządzania rasy.
    if detect_lf_no_race(page):
        none_ok = _apply_no_race_from_page(page, pid)
        logger.info("Skan FŻ %s: brak wybranej formy życia", pid)
        return {
            "ok": none_ok,
            "reason": "no_race",
            "planet_id": pid,
            "buildings": none_ok,
            "research": False,
        }

    if not go_to_lifeform_buildings(page):
        # Sam URL lfsettings nie znaczy braku rasy — tylko jawny odczyt DOM.
        if detect_lf_no_race(page):
            none_ok = _apply_no_race_from_page(page, pid)
            logger.info("Skan FŻ %s: brak wybranej formy życia", pid)
            return {
                "ok": none_ok,
                "reason": "no_race",
                "planet_id": pid,
                "buildings": none_ok,
                "research": False,
            }
        return {"ok": False, "reason": "lfbuildings_nav", "planet_id": pid}
    human_delay(0.8, 0.25)
    if detect_lf_no_race(page):
        none_ok = _apply_no_race_from_page(page, pid)
        logger.info("Skan FŻ %s: brak wybranej formy życia", pid)
        return {
            "ok": none_ok,
            "reason": "no_race",
            "planet_id": pid,
            "buildings": none_ok,
            "research": False,
        }
    if not detect_lf_buildings_view(page):
        return {"ok": False, "reason": "lfbuildings_view", "planet_id": pid}
    buildings_ok = _apply_buildings_from_page(page, pid)

    if not go_to_lifeform_research(page):
        return {
            "ok": buildings_ok,
            "reason": "lfresearch_nav",
            "planet_id": pid,
            "buildings": buildings_ok,
        }
    human_delay(0.8, 0.25)
    if not wait_lf_research_tier1(page):
        return {
            "ok": buildings_ok,
            "reason": "lfresearch_view",
            "planet_id": pid,
            "buildings": buildings_ok,
        }
    research_ok = _apply_research_from_page(page, pid)
    logger.info(
        "Skan FŻ %s: budynki=%s badania=%s",
        pid,
        buildings_ok,
        research_ok,
    )
    return {
        "ok": bool(buildings_ok or research_ok),
        "reason": "scanned",
        "planet_id": pid,
        "buildings": buildings_ok,
        "research": research_ok,
    }


def request_lf_scan(planet_id: str = "") -> dict[str, Any]:
    """WWW: w następnej wolnej chwili zeskanuj FŻ wybranej planety."""
    global _pending_planet_id
    raw = str(planet_id or "").strip()
    pid = lf_planet_id(raw) if raw else ""
    if raw and not pid:
        return {"ok": False, "queued": False, "reason": "not_planet", "planet_id": raw}
    _pending_planet_id = pid
    settings.lf_scan_now = True
    logger.info("Skan FŻ: w kolejce (przycisk WWW) planeta=%s", _pending_planet_id or "planeta")
    return {"ok": True, "queued": True, "planet_id": _pending_planet_id}


def _expo_busy() -> bool:
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy

        return bool(expeditions_busy())
    except Exception:
        return False


def _planets_need_onboard() -> bool:
    try:
        from backend.bot.game.account.autobuild import planet_needs_onboard
    except Exception:
        return False
    account = load_account()
    return any(planet_needs_onboard(row) for row in account.planets.values())


def _other_scan_pending() -> bool:
    return bool(settings.research_scan_now) or bool(settings.universe_scan_now)


def _pick_lf_scan_planet(*, www: bool, unknown_id: str, page) -> str:
    """Cel skanu: przycisk WWW, potem planeta bez odczytu. Nigdy księżyc z paska."""
    pending = lf_planet_id(_pending_planet_id)
    if pending:
        return pending
    if www:
        here = lf_planet_id(_planet_id_from_page(page))
        if here:
            return here
        try:
            account = load_account()
        except Exception:
            return ""
        for planet in account.planets.values():
            return str(planet.id)
        return ""
    return lf_planet_id(unknown_id)


def tick_lf_scan(context) -> dict[str, Any]:
    """
    Wejście w Formy Życia tylko gdy:
    - użytkownik kliknął Skan FŻ (`lf_scan_now`), albo
    - budowa FŻ włączona i planeta nie ma jeszcze `lf_scanned_at`.
    """
    global _retry_at, _pending_planet_id
    from backend.bot.game.fleet.alarm_fs import alarm_fs_busy

    if alarm_fs_busy():
        return {"ok": True, "reason": "alarm_fs"}
    from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

    if fs_landing_quiet():
        return {"ok": True, "reason": "fs_landing"}
    now = time.time()
    www = bool(settings.lf_scan_now)
    unknown_id = ""
    if bool(getattr(settings, "lf_build_enabled", False)):
        unknown_id = _unscanned_planet_id()
    if not www and not unknown_id:
        return {"ok": True, "reason": "idle"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}
    if _expo_busy() or _planets_need_onboard() or _other_scan_pending():
        return {"ok": True, "reason": "busy"}

    want = _pick_lf_scan_planet(www=www, unknown_id=unknown_id, page=page)
    if not want:
        if www:
            settings.lf_scan_now = False
            _pending_planet_id = ""
        return {"ok": False, "reason": "no_planet"}

    result = scan_planet_lifeforms(page, want)
    if result.get("ok"):
        settings.lf_scan_now = False
        _pending_planet_id = ""
    else:
        _retry_at = time.time() + 20
    return result
