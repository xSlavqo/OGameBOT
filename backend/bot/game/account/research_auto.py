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
    auto_max_hours,
    auto_max_levels,
    cost_321,
    job_cost,
    job_started,
    lab_id,
    lab_idle,
    msbn_auto_cap,
    next_job,
    research_click_on,
    research_reqs_ok,
)
from backend.bot.game.calc.data import RESEARCH
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.game.nav.left import go_to_research
from backend.bot.log import logger

_retry_at = 0.0
_LAB = 31
_IRN = 123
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


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _planet_coords(planet: Any) -> str:
    return f"{_int(getattr(planet, 'galaxy', 0))}:{_int(getattr(planet, 'system', 0))}:{_int(getattr(planet, 'position', 0))}"


def _lab_queue_rows(planet: Any) -> list[dict[str, Any]]:
    rows = []
    for row in getattr(planet, "build_queue", None) or []:
        if not isinstance(row, dict):
            continue
        if _int(row.get("id")) != _LAB:
            continue
        rows.append(row)
    return rows


def _lab_goal_to(planet: Any) -> int:
    have = _int(planet.level(_LAB) if hasattr(planet, "level") else 0)
    target = 0
    for goal in getattr(planet, "build_goals", None) or []:
        if not isinstance(goal, dict):
            continue
        if _int(goal.get("id")) != _LAB:
            continue
        to_level = _int(goal.get("to"))
        if have < to_level:
            target = max(target, to_level)
    return target


def _schedule_lab_done_at(planned: dict[str, Any], planet_id: str) -> float:
    row = planned.get(str(planet_id)) or planned.get(planet_id) or {}
    last = 0.0
    for order in row.get("orders") or []:
        if not isinstance(order, dict):
            continue
        if _int(order.get("item_id")) != _LAB:
            continue
        last = max(last, _float(order.get("complete_at")))
    return last


def blocking_labs_view(account: Any, now: float | None = None) -> list[dict[str, Any]]:
    """Planety, które trzymają badania przez Lab (31) w kolejce albo w celach."""
    moment = time.time() if now is None else float(now)
    hits: list[dict[str, Any]] = []
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        queue_rows = _lab_queue_rows(planet)
        goal_to = _lab_goal_to(planet)
        if not queue_rows and goal_to <= 0:
            continue
        current = _int(planet.level(_LAB) if hasattr(planet, "level") else 0)
        target = max(current, goal_to)
        queue_end = 0.0
        for row in queue_rows:
            target = max(target, _int(row.get("to")))
            queue_end = max(queue_end, _float(row.get("end")))
        hits.append(
            {
                "planet_id": str(planet.id),
                "name": str(planet.name or planet.id),
                "coords": _planet_coords(planet),
                "current_level": current,
                "target_level": target,
                "in_queue": bool(queue_rows),
                "est_done_at": queue_end if queue_end > 0 else None,
                "_queue_end": queue_end,
            }
        )
    if not hits:
        return []
    planned: dict[str, Any] = {}
    try:
        from backend.bot.game.account.orchestrator import plan_account

        planned = (plan_account(account, now=moment) or {}).get("planets") or {}
    except Exception as exc:
        logger.debug("podgląd labu — plan_account: %s", exc)
        planned = {}
    out = []
    for row in hits:
        queue_end = _float(row.pop("_queue_end"))
        sched_end = _schedule_lab_done_at(planned, str(row["planet_id"]))
        done = max(queue_end, sched_end)
        row["est_done_at"] = done if done > 0 else None
        out.append(row)
    out.sort(key=lambda item: (str(item.get("name") or ""), str(item.get("planet_id") or "")))
    return out


def _projected_research_levels(account: Any) -> dict[int, int]:
    levels = {int(item_id): int(account.research(int(item_id))) for item_id in RESEARCH}
    for row in getattr(account, "research_queue", None) or []:
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        to_level = _int(row.get("to"))
        if item_id in levels:
            levels[item_id] = max(levels[item_id], to_level)
    return levels


def preview_auto_candidates(account: Any, limit: int = 5) -> list[dict[str, Any]]:
    """
    Top N kolejnych +1 z doboru 3:2:1 — zawsze jako podgląd.
    Nie sprawdza blokady Labów i nie wymaga włączonego autobadania.
    """
    caps = auto_max_levels()
    hours_cap = auto_max_hours()
    msbn_cap = msbn_auto_cap(account)
    levels = _projected_research_levels(account)
    out: list[dict[str, Any]] = []
    for _ in range(max(0, int(limit))):
        best: tuple[float, int, int, dict[str, Any], dict[str, int]] | None = None
        for item_id in RESEARCH:
            cap = int(caps.get(int(item_id), 0) or 0)
            current = int(levels.get(int(item_id), 0) or 0)
            if cap <= 0 or current >= cap:
                continue
            if int(item_id) == _IRN and current >= msbn_cap:
                continue
            if not research_reqs_ok(account, int(item_id), levels=levels):
                continue
            job = {
                "id": int(item_id),
                "kind": "one",
                "from": current,
                "to": current + 1,
                "name": str(RESEARCH[item_id][1]),
            }
            cost = job_cost(account, job)
            seconds = int(cost.get("seconds") or 0)
            if hours_cap > 0 and seconds > hours_cap * 3600 + 1e-6:
                continue
            key = (cost_321(cost), seconds, int(item_id), job, cost)
            if best is None or key[:3] < best[:3]:
                best = key
        if best is None:
            break
        job = dict(best[3])
        cost = best[4]
        levels[int(job["id"])] = int(job["to"])
        out.append(
            {
                "id": int(job["id"]),
                "name": str(job["name"]),
                "from_level": int(job["from"]),
                "to_level": int(job["to"]),
                "metal": int(cost.get("metal") or 0),
                "crystal": int(cost.get("crystal") or 0),
                "deuterium": int(cost.get("deuterium") or 0),
                "cost_321": float(best[0]),
                "seconds": int(cost.get("seconds") or 0),
            }
        )
    return out


def _research_queue_end(account: Any) -> float:
    last = 0.0
    for row in getattr(account, "research_queue", None) or []:
        if not isinstance(row, dict):
            continue
        last = max(last, _float(row.get("end")))
    return last


def _queue_times_for_job(account: Any, job: dict[str, Any]) -> tuple[float, float]:
    item_id = _int(job.get("id"))
    to_level = _int(job.get("to"))
    start = 0.0
    end = 0.0
    for row in getattr(account, "research_queue", None) or []:
        if not isinstance(row, dict):
            continue
        if _int(row.get("id")) != item_id:
            continue
        row_to = _int(row.get("to"))
        if row_to < _int(job.get("from")) + 1:
            continue
        if row_to > to_level:
            continue
        row_start = _float(row.get("start"))
        row_end = _float(row.get("end"))
        if row_start > 0 and (start <= 0 or row_start < start):
            start = row_start
        if row_end > end:
            end = row_end
    return start, end


def enrich_research_preview(
    account: Any,
    view: dict[str, Any],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Dopisz blocking_labs, candidates i łańcuch est_start / est_end."""
    moment = time.time() if now is None else float(now)
    blocking = blocking_labs_view(account, moment)
    done_times = [
        _float(row.get("est_done_at"))
        for row in blocking
        if row.get("est_done_at")
    ]
    labs_done_at = max(done_times) if blocking and done_times else None
    start_base = max(moment, _research_queue_end(account), labs_done_at or 0.0)
    cursor = start_base
    plan_rows = list(view.get("plan") or [])
    for row in plan_rows:
        seconds = int(row.get("seconds") or 0)
        if job_started(account, row):
            q_start, q_end = _queue_times_for_job(account, row)
            row["est_start"] = q_start if q_start > 0 else moment
            row["est_end"] = q_end if q_end > 0 else max(moment, start_base)
            continue
        row["est_start"] = cursor
        row["est_end"] = cursor + seconds
        cursor = float(row["est_end"])
    candidates = preview_auto_candidates(account, 5)
    for row in candidates:
        seconds = int(row.get("seconds") or 0)
        row["est_start"] = cursor
        row["est_end"] = cursor + seconds
        cursor = float(row["est_end"])
    auto = dict(view.get("auto") or {})
    auto["blocking_labs"] = blocking
    auto["labs_done_at"] = labs_done_at
    auto["candidates"] = candidates
    view["plan"] = plan_rows
    view["auto"] = auto
    return view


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
    from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

    if fs_landing_quiet():
        return {"ok": True, "reason": "fs_landing"}

    account = load_account()
    if not research_click_on(account):
        if not bool(settings.autoresearch_enabled) and not bool(
            getattr(settings, "auto_research_enabled", False)
        ):
            return {"ok": True, "reason": "disabled"}
        if account.research_plan:
            return {"ok": True, "reason": "disabled"}
        return {"ok": True, "reason": "empty_plan"}

    from backend.bot.game.account.research_plan import lab_status

    # Klik bierze następne badanie z prawdziwego poziomu w grze, nie z osi.
    research = lab_status(account)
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
