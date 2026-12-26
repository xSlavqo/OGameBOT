"""Autobadania: jeden klik przy wolnym labie (+1 albo +5). Bez dokładania kolejki."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.core.state.settings import settings
from backend.bot.game.account.research import (
    _expo_busy,
    _planets_need_onboard,
    apply_research_scan,
    detect_research_view,
    read_research_page,
)
from backend.bot.game.account.locks import research_blocked_until
from backend.bot.game.account.research_plan import (
    job_cost,
    lab_id,
    lab_idle,
    next_job,
    research_click_on,
)
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.nav.left import go_to_research
from backend.bot.log import logger

_retry_at = 0.0
_block_log_why = ""
_block_log_until = 0.0
_block_log_at = 0.0
_BLOCK_LOG_GAP_S = 5.0 * 60.0


def _log_research_blocked(why: str, until: float, now: float) -> None:
    """DEBUG, tylko przy zmianie powodu/czasu albo max raz na 5 min."""
    global _block_log_why, _block_log_until, _block_log_at
    same = str(why or "") == _block_log_why and abs(float(until) - _block_log_until) < 1.0
    if same and (now - _block_log_at) < _BLOCK_LOG_GAP_S:
        return
    _block_log_why = str(why or "")
    _block_log_until = float(until)
    _block_log_at = float(now)
    logger.debug(
        "Autobadanie: start wstrzymany (%s) do %.0f",
        why,
        until,
    )


def _covers_cost(planet, cost: dict[str, int]) -> bool:
    if int(planet.metal) < int(cost.get("metal") or 0):
        return False
    if int(planet.crystal) < int(cost.get("crystal") or 0):
        return False
    if int(planet.deuterium) < int(cost.get("deuterium") or 0):
        return False
    energy = int(cost.get("energy") or 0)
    if energy > 0 and planet.energy_left is not None:
        if int(planet.energy_left) < energy:
            return False
    return True


def _tech_status(page, item_id: int) -> tuple[str, str]:
    loc = page.locator(f'#research li[data-technology="{int(item_id)}"]').first
    try:
        if loc.count() < 1:
            return "", ""
        status = str(loc.get_attribute("data-status") or "").lower()
        title = str(loc.get_attribute("data-tooltip-title") or "")
        return status, title
    except Exception:
        return "", ""


def _click_btn(page, item_id: int, *, plus5: bool) -> bool:
    kind = "buildmulti" if plus5 else "upgrade"
    sel = (
        f'#research li[data-technology="{int(item_id)}"] button.{kind}, '
        f'button.{kind}[data-technology="{int(item_id)}"]'
    )
    loc = page.locator(sel).first
    try:
        if loc.count() < 1 or not loc.is_visible():
            return False
        human_click(loc, dismiss=False, scroll=True)
        human_delay(0.85, 0.3)
        return True
    except Exception as exc:
        logger.debug("autobadanie klik %s — %s", item_id, exc)
        return False


_CONFIRM_BOX_JS = """() => {
    const box = document.querySelector('#productionboxresearchcomponent');
    if (!box || box.querySelector('td.idle')) return null;
    const table = box.querySelector('table.construction.active') || box.querySelector('table.construction') || box;
    const cancel = box.querySelector('[onclick*="cancelresearch"]');
    if (!cancel) return null;
    const onclick = cancel.getAttribute('onclick') || '';
    const m = onclick.match(/cancelresearch\\s*\\(\\s*(\\d+)/);
    if (!m) return null;
    const lvlEl = table.querySelector('span.level, .ausbau .level, td.desc.ausbau .level');
    const timeEl = table.querySelector('time.countdown[data-end], time[data-end]');
    const levelText = lvlEl ? String(lvlEl.textContent || '') : '';
    const lm = levelText.match(/(\\d+)/);
    return {
        id: Number(m[1]),
        level: lm ? Number(lm[1]) : 0,
        end: timeEl ? Number(timeEl.getAttribute('data-end')) : 0,
        idle: false,
    };
}"""


def confirm_research_box(page, item_id: int, to_level: int, *, plus5: bool = False) -> bool:
    """Skrzynka badań: ten tech, poziom, timer. Nie z ikony techu i nie AM."""
    try:
        box = page.evaluate(_CONFIRM_BOX_JS)
    except Exception:
        return False
    if not isinstance(box, dict):
        return False
    if int(box.get("id") or 0) != int(item_id):
        return False
    end = float(box.get("end") or 0)
    if end <= time.time():
        return False
    level = int(box.get("level") or 0)
    if plus5:
        # +5: span.level to pierwszy z piątki (job.to-4 … job.to).
        return level > 0 and level <= int(to_level) and int(to_level) - level <= 4
    return level == int(to_level)


def tick_autoresearch(context) -> dict[str, Any]:
    """Wolny lab + plan albo automat 3:2:1 → klik. Zajęty lab → nic."""
    global _retry_at
    now = time.time()
    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}

    account = load_account()
    if not research_click_on(account):
        if not bool(settings.autoresearch_enabled) and not bool(
            getattr(settings, "auto_research_enabled", False)
        ):
            return {"ok": True, "reason": "disabled"}
        if account.research_plan:
            return {"ok": True, "reason": "disabled"}
        return {"ok": True, "reason": "empty_plan"}

    from backend.bot.game.account.orchestrator import plan_account

    planned = plan_account(account)
    research = planned.get("research") or {}
    blocked_until, blocked_why = research_blocked_until(account, now)
    if blocked_until > now + 1e-6:
        _log_research_blocked(blocked_why, blocked_until, now)
        if blocked_why == "laby_w_planie":
            return {"ok": True, "reason": "laby_w_planie"}
        return {"ok": True, "reason": "lab_building"}
    if not research.get("idle"):
        return {"ok": True, "reason": "busy_lab"}
    job = research.get("job")
    if job is None:
        return {"ok": True, "reason": "done"}

    lid = str(research.get("lab_id") or lab_id(account))
    planet = account.planet(lid)
    if planet is None:
        return {"ok": False, "reason": "no_lab"}

    cost = research.get("cost") or job_cost(account, job)
    if not _covers_cost(planet, cost):
        from backend.bot.game.account.dispatch_audit import audit_every, stock_of

        audit_every(
            "research_wait",
            20.0,
            "research",
            reason="wait_stock",
            job=str(job.get("name") or job.get("id")),
            kind=str(job.get("kind") or ""),
            to=int(job.get("to") or 0),
            stock=stock_of(planet),
            need={
                "metal": int(cost.get("metal") or 0),
                "crystal": int(cost.get("crystal") or 0),
                "deuterium": int(cost.get("deuterium") or 0),
            },
        )
        return {"ok": True, "reason": "wait_stock"}

    if _expo_busy() or _planets_need_onboard():
        return {"ok": True, "reason": "busy"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    from backend.bot.game.expeditions.ui import switch_home_planet

    switch_home_planet(page, lid)
    human_delay(0.55, 0.2)
    if not detect_research_view(page):
        if not go_to_research(page):
            _retry_at = now + 20
            return {"ok": False, "reason": "nav"}
        human_delay(0.8, 0.25)
    if not detect_research_view(page):
        _retry_at = now + 20
        return {"ok": False, "reason": "view"}

    data = read_research_page(page) or {}

    def _scan_now(account_live) -> None:
        apply_research_scan(account_live, data, now=time.time())

    mutate_account(_scan_now)
    account = load_account()
    blocked_until, blocked_why = research_blocked_until(account, time.time())
    if blocked_until > time.time() + 1e-6:
        if blocked_why == "laby_w_planie":
            return {"ok": True, "reason": "laby_w_planie"}
        return {"ok": True, "reason": "lab_building"}
    if not lab_idle(account):
        return {"ok": True, "reason": "busy_lab"}
    job = next_job(account)
    if job is None:
        return {"ok": True, "reason": "done"}
    planet = account.planet(lid)
    if planet is None:
        return {"ok": False, "reason": "no_lab"}
    cost = job_cost(account, job)
    if not _covers_cost(planet, cost):
        return {"ok": True, "reason": "wait_stock"}

    item_id = int(job.get("id") or 0)
    plus5 = str(job.get("kind")) == "plus5"
    status, title = _tech_status(page, item_id)
    if status == "off" or "nie są osiągnięte" in title or "Wymagania" in title:
        logger.info("Autobadanie: %s wymagania — pomijam ten tick", job.get("name"))
        _retry_at = time.time() + 60
        return {"ok": True, "reason": "locked"}

    if not _click_btn(page, item_id, plus5=plus5):
        _retry_at = time.time() + 20
        return {"ok": False, "reason": "no_button"}

    human_delay(0.7, 0.25)
    if not confirm_research_box(page, item_id, int(job.get("to") or 0), plus5=plus5):
        logger.info("Autobadanie: skrzynka nie potwierdziła %s → %s", job.get("name"), job.get("to"))
        _retry_at = time.time() + 15
        data = read_research_page(page) or {}

        def _scan_fail(account_live) -> None:
            apply_research_scan(account_live, data, now=time.time())

        mutate_account(_scan_fail)
        return {"ok": False, "reason": "unconfirmed"}

    data = read_research_page(page) or {}

    def _scan_ok(account_live) -> None:
        apply_research_scan(account_live, data, now=time.time())

    mutate_account(_scan_ok)
    try:
        from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

        bar = read_resource_bar(page)
        if bar:
            apply_resource_bar_correction(bar, page=page, fallback_planet_id=lid)
    except Exception as exc:
        logger.debug("autobadanie pasek — %s", exc)
    logger.info(
        "Autobadanie: %s %s → %s",
        job.get("name"),
        "plus5" if plus5 else "+1",
        job.get("to"),
    )
    from backend.bot.game.account.dispatch_audit import audit, stock_of

    fresh = load_account()
    planet = fresh.planet(lid) or planet
    audit(
        "research",
        reason="started",
        job=str(job.get("name") or item_id),
        kind="plus5" if plus5 else "one",
        to=int(job.get("to") or 0),
        stock=stock_of(planet) if planet is not None else {},
        paid={
            "metal": int(cost.get("metal") or 0),
            "crystal": int(cost.get("crystal") or 0),
            "deuterium": int(cost.get("deuterium") or 0),
        },
    )
    return {"ok": True, "reason": "started", "id": item_id, "to": job.get("to")}
