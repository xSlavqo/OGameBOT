"""Skan zakładki Badania — poziomy na koncie + bieżące badanie."""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.state.settings import settings
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.calc.data import RESEARCH
from backend.bot.game.nav.left import go_to_research
from backend.bot.log import logger

_READ_RESEARCH_JS = """() => {
    const root = document.querySelector('#researchcomponent, #research');
    if (!root) return null;
    const researches = {};
    document.querySelectorAll('#research #technologies li[data-technology]').forEach((li) => {
        const id = Number(li.getAttribute('data-technology'));
        const levelEl = li.querySelector('.level[data-value]');
        const v = levelEl ? Number(levelEl.getAttribute('data-value')) : NaN;
        if (Number.isFinite(id) && Number.isFinite(v)) researches[id] = v;
    });
    const levelFromText = (text) => {
        const m = String(text || '').match(/(\\d+)/);
        return m ? Number(m[1]) : NaN;
    };
    const rows = [];
    const seen = new Set();
    const box = document.querySelector('#productionboxresearchcomponent');
    if (box && !box.querySelector('td.idle')) {
        box.querySelectorAll('[onclick*="cancelresearch"]').forEach((el) => {
            const onclick = el.getAttribute('onclick') || '';
            const m = onclick.match(/cancelresearch\\s*\\(\\s*(\\d+)/);
            if (!m) return;
            const id = Number(m[1]);
            let to = NaN;
            const tip = el.getAttribute('data-tooltip-title') || '';
            const tm = tip.match(/poziom(?:u)?\\s+(\\d+)/i) || onclick.match(/poziom(?:u)?\\s+(\\d+)/i);
            if (tm) to = Number(tm[1]);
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
            const key = id + '>' + to;
            if (seen.has(key)) return;
            seen.add(key);
            rows.push({
                id,
                to,
                start: Number.isFinite(start) ? start : 0,
                end: Number.isFinite(end) ? end : 0,
            });
        });
    }
    if (!rows.length) {
        const activeLi = document.querySelector(
            '#research #technologies li[data-status="active"][data-technology]'
        );
        if (activeLi) {
            const id = Number(activeLi.getAttribute('data-technology'));
            const start = Number(activeLi.getAttribute('data-start'));
            const end = Number(activeLi.getAttribute('data-end'));
            let to = NaN;
            const tl = activeLi.querySelector('.targetlevel[data-value]');
            if (tl) to = Number(tl.getAttribute('data-value'));
            if (!Number.isFinite(to) && Number.isFinite(researches[id])) to = researches[id] + 1;
            if (Number.isFinite(id) && Number.isFinite(end) && end > 0 && Number.isFinite(to)) {
                rows.push({
                    id,
                    to,
                    start: Number.isFinite(start) ? start : 0,
                    end,
                });
            }
        }
    }
    const active = rows.length && rows[0].end > 0
        ? { id: rows[0].id, to: rows[0].to, start: rows[0].start, end: rows[0].end }
        : null;
    return { researches, queue: rows, active };
}"""

_last_live_at = 0.0
_retry_at = 0.0
_next_auto_at = 0.0
_LIVE_GAP_S = 30.0
# Autoskan ~6 h (losowo 5,5–6,5), żeby nie było równo co godzinę.
_AUTO_MIN_S = 5.5 * 3600
_AUTO_MAX_S = 6.5 * 3600


def _item_name(item_id: int) -> str:
    row = RESEARCH.get(item_id)
    return str(row[1]) if row else ""


def detect_research_view(page) -> bool:
    try:
        return bool(
            page.evaluate(
                """() => !!document.querySelector('#researchcomponent, #research #technologies')"""
            )
        )
    except Exception:
        return False


def read_research_page(page) -> dict[str, Any] | None:
    try:
        data = page.evaluate(_READ_RESEARCH_JS)
    except Exception:
        return None
    return data if isinstance(data, dict) else None


def apply_research_scan(account, data: dict[str, Any], *, now: float | None = None) -> None:
    """Nadpisz poziomy z DOM i kolejkę badań (konto, nie planeta)."""
    moment = time.time() if now is None else float(now)
    raw = data.get("researches") or {}
    n = 0
    for key, value in raw.items():
        try:
            tid = int(key)
        except (TypeError, ValueError):
            continue
        if tid not in RESEARCH:
            continue
        account.set_research(tid, int(value or 0))
        n += 1

    queue_raw = data.get("queue")
    if not isinstance(queue_raw, list):
        queue_raw = []
        active = data.get("active")
        if isinstance(active, dict):
            queue_raw = [active]

    rows: list[dict[str, Any]] = []
    for i, row in enumerate(queue_raw[:5]):
        if not isinstance(row, dict):
            continue
        try:
            item_id = int(row.get("id") or 0)
            to_level = int(row.get("to") or 0)
        except (TypeError, ValueError):
            continue
        if item_id not in RESEARCH or not to_level:
            continue
        start = float(row.get("start") or 0)
        end = float(row.get("end") or 0)
        paid = bool(end > 0 and (i == 0 or start > 0))
        rows.append(
            {
                "id": item_id,
                "name": _item_name(item_id),
                "to": to_level,
                "start": start,
                "end": end,
                "paid": paid,
            }
        )
    from backend.bot.game.account.model import unique_research_queue

    account.research_queue = unique_research_queue(rows)
    account.research_scanned_at = moment
    from backend.bot.game.account.research_plan import prune_done

    prune_done(account)
    if n:
        for planet in account.planets.values():
            planet.recalc()


def _apply_from_page(page, *, now: float | None = None) -> dict[str, Any]:
    data = read_research_page(page)
    if not data:
        return {"ok": False, "reason": "unread"}
    def _apply(account) -> int:
        apply_research_scan(account, data, now=now)
        return len(account.research_queue)

    queue_n = mutate_account(_apply)
    active = (data.get("active") or None)
    logger.info(
        "Skan badań: %s tech, kolejka=%s",
        len(data.get("researches") or {}),
        active,
    )
    return {
        "ok": True,
        "reason": "scanned",
        "n": len(data.get("researches") or {}),
        "active": active,
        "queue": queue_n,
    }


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


def request_research_scan() -> dict[str, Any]:
    """WWW: w następnej wolnej chwili wejdź w Badania i zeskanuj."""
    settings.research_scan_now = True
    logger.info("Skan badań: w kolejce (przycisk WWW)")
    return {"ok": True, "queued": True}


def _schedule_next_auto(now: float) -> None:
    global _next_auto_at
    _next_auto_at = float(now) + random.uniform(_AUTO_MIN_S, _AUTO_MAX_S)


def _auto_scan_due(now: float) -> bool:
    """True gdy minęło ~6 h od ostatniego skanu (albo nigdy nie było)."""
    global _next_auto_at
    if _next_auto_at <= 0:
        scanned = 0.0
        try:
            scanned = float(load_account().research_scanned_at or 0)
        except Exception:
            scanned = 0.0
        if scanned > 0:
            _next_auto_at = scanned + random.uniform(_AUTO_MIN_S, _AUTO_MAX_S)
        else:
            _next_auto_at = now + random.uniform(90.0, 180.0)
    return now >= _next_auto_at


def tick_research_scan(context) -> dict[str, Any]:
    """
    Jeśli już jesteśmy w Badaniach — odczyt co 30 s.
    Flaga research_scan_now albo autoskan ~6 h → wejście w zakładkę,
    gdy ekspo i onboarding nie klikają.
    """
    global _last_live_at, _retry_at
    now = time.time()
    from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

    if fs_landing_quiet():
        return {"ok": True, "reason": "fs_landing"}
    forced = bool(settings.research_scan_now) or _auto_scan_due(now)

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    here = detect_research_view(page)
    if here and (forced or now - _last_live_at >= _LIVE_GAP_S):
        result = _apply_from_page(page, now=now)
        _last_live_at = now
        if result.get("ok") and forced:
            settings.research_scan_now = False
            _schedule_next_auto(now)
        return result

    if not forced:
        return {"ok": True, "reason": "idle"}
    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}
    if _expo_busy() or _planets_need_onboard():
        return {"ok": True, "reason": "busy"}

    if not go_to_research(page):
        _retry_at = now + 20
        logger.info("Skan badań: nie weszło w zakładkę — ponowie")
        return {"ok": False, "reason": "nav"}
    human_delay(0.8, 0.25)
    if not detect_research_view(page):
        _retry_at = now + 20
        return {"ok": False, "reason": "view"}
    result = _apply_from_page(page, now=now)
    _last_live_at = time.time()
    if result.get("ok"):
        settings.research_scan_now = False
        _schedule_next_auto(time.time())
    else:
        _retry_at = time.time() + 20
    return result
