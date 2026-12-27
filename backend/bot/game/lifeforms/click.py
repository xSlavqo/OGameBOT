"""Klik FŻ w grze: tylko human_click, kolejki lfbuildings / lfresearch są osobne."""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.core.state.settings import settings
from backend.bot.game.account.lifeforms import (
    _apply_buildings_from_page,
    _apply_research_from_page,
    _expo_busy,
    _planets_need_onboard,
    _url_is_lfsettings,
    detect_lf_buildings_view,
)
from backend.bot.game.account.store import load_account
from backend.bot.game.lifeforms.dispatch import lf_axis_on, lf_build_on, lf_energia_fz_cost, lf_energia_fz_qty
from backend.bot.game.lifeforms.planner import (
    LF_QUEUE_BUFFER_S,
    energy_amount_ok,
    lf_click_allowed,
    pick_lf_batch,
    plan_lf_planet,
)
from backend.bot.game.nav.left import go_to_lifeform_buildings, go_to_lifeform_research
from backend.bot.log import logger

_retry_at = 0.0
_BACKOFF_MIN_S = 60.0
_BACKOFF_MAX_S = 90.0
_MULTI_WAIT_MIN_S = 5.0
_MULTI_WAIT_MAX_S = 10.0
_queue_backoff: dict[tuple[str, str], float] = {}
_last_lf_served = ""
_BUILD_BOX = "#productionboxlfbuildingcomponent"
_RESEARCH_BOX = "#productionboxlfresearchcomponent"
_QUEUE_BUILD = "lf_building"
_QUEUE_RESEARCH = "lf_research"

_QUEUE_IDLE_JS = """(sel) => {
    const box = document.querySelector(sel);
    if (!box) return false;
    return !!box.querySelector('td.idle');
}"""

_QUEUE_END_JS = """(sel) => {
    const box = document.querySelector(sel);
    if (!box || box.querySelector('td.idle')) return 0;
    const timeEl = box.querySelector(
        'time.lfbuildingCountdown[data-end], time.lfresearchCountdown[data-end], time.countdown[data-end], time[data-end]'
    );
    if (!timeEl) return 0;
    const end = Number(timeEl.getAttribute('data-end') || 0);
    return Number.isFinite(end) ? end : 0;
}"""


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def clear_lf_backoff() -> None:
    """Czyści backoff — testy i restart procesu."""
    global _last_lf_served
    _queue_backoff.clear()
    _last_lf_served = ""


def note_lf_planet_served(planet_id: str) -> None:
    """Ostatnia planeta z ticku FŻ — następny pick idzie round-robin."""
    global _last_lf_served
    _last_lf_served = str(planet_id or "")


def lf_queue_in_backoff(planet_id: str, queue: str, *, now: float | None = None) -> bool:
    moment = time.time() if now is None else float(now)
    until = float(_queue_backoff.get((str(planet_id), str(queue)), 0) or 0)
    return moment < until


def mark_lf_queue_backoff(
    planet_id: str,
    queue: str,
    *,
    now: float | None = None,
    reason: str = "",
    wait_s: float | None = None,
) -> float:
    """Nieudany klik: przerwa na tej kolejce FŻ, bez ping-ponga zakładek."""
    moment = time.time() if now is None else float(now)
    if wait_s is None:
        wait = random.uniform(_BACKOFF_MIN_S, _BACKOFF_MAX_S)
    else:
        wait = max(0.0, float(wait_s))
    until = moment + wait
    _queue_backoff[(str(planet_id), str(queue))] = until
    logger.info(
        "FŻ backoff %s %s na %.0fs (%s)",
        planet_id,
        queue,
        wait,
        reason or "klik nie ruszył kolejki",
    )
    return until


def lf_queue_box_idle(page, *, research: bool = False) -> bool:
    """Kolejka FŻ pusta tylko gdy w productionbox jest td.idle."""
    sel = _RESEARCH_BOX if research else _BUILD_BOX
    try:
        return bool(page.evaluate(_QUEUE_IDLE_JS, sel))
    except Exception:
        return False


def lf_queue_box_end(page, *, research: bool = False) -> float:
    """Unix data-end z licznika kolejki FŻ. 0 gdy brak albo td.idle."""
    sel = _RESEARCH_BOX if research else _BUILD_BOX
    try:
        return float(page.evaluate(_QUEUE_END_JS, sel) or 0)
    except Exception:
        return 0.0


def save_lf_queue_ready(
    planet_id: str,
    *,
    research: bool,
    end_ts: float,
    tech_id: int = 0,
    to_level: int = 0,
) -> None:
    """Zapisz kolejkę FŻ tylko po data-end z żywego DOM. Bez wymyślonego id=1/to=1."""
    from backend.bot.game.account.store import mutate_account

    end = float(end_ts or 0)
    if end <= 0:
        return
    ready = end + LF_QUEUE_BUFFER_S
    key = "lf_research_queue" if research else "lf_building_queue"
    item_id = _int(tech_id)
    want_to = _int(to_level)

    def _apply(account) -> bool:
        planet = account.planet(planet_id)
        if planet is None:
            return False
        rows = list(getattr(planet, key, None) or [])
        if not rows:
            if item_id <= 0 or want_to <= 0:
                return False
            rows = [
                {
                    "id": item_id,
                    "name": "",
                    "to": want_to,
                    "start": 0.0,
                    "end": end,
                    "ready_at": ready,
                    "paid": True,
                }
            ]
        else:
            last = dict(rows[-1])
            last_end = float(last.get("end") or 0)
            if last_end <= 0 or end > last_end:
                last["end"] = end
            last["ready_at"] = float(last.get("end") or end) + LF_QUEUE_BUFFER_S
            rows[-1] = last
            for row in rows:
                row_end = float(row.get("end") or 0)
                if row_end > 0:
                    row["ready_at"] = row_end + LF_QUEUE_BUFFER_S
        setattr(planet, key, rows)
        return True

    mutate_account(_apply)


def lf_tech_status(page, tech_id: int, *, research: bool = False) -> str:
    root = "#lfresearch" if research else "#lfbuildings"
    sel = f'{root} li[data-technology="{int(tech_id)}"]'
    loc = page.locator(sel).first
    try:
        if loc.count() < 1:
            return ""
        return str(loc.get_attribute("data-status") or "")
    except Exception:
        return ""


def lf_tech_is_on(page, tech_id: int, *, research: bool = False) -> bool:
    return lf_tech_status(page, tech_id, research=research).lower() == "on"


def lf_has_multi(page, tech_id: int, *, research: bool = False) -> bool:
    root = "#lfresearch" if research else "#lfbuildings"
    sel = f'{root} button.buildmulti[data-technology="{int(tech_id)}"]'
    loc = page.locator(sel).first
    try:
        return loc.count() > 0 and loc.is_visible()
    except Exception:
        return False


def click_lf_upgrade(page, tech_id: int, *, plus: int, research: bool = False) -> bool:
    """Klik +10 / +5 / +1. Tylko gdy li ma data-status=on."""
    if not lf_tech_is_on(page, tech_id, research=research):
        return False
    root = "#lfresearch" if research else "#lfbuildings"
    kind = "buildmulti" if int(plus) > 1 else "upgrade"
    sel = f'{root} button.{kind}[data-technology="{int(tech_id)}"]'
    loc = page.locator(sel).first
    try:
        if loc.count() < 1 or not loc.is_visible():
            return False
        human_click(loc, dismiss=False, scroll=True)
        human_delay(0.85, 0.3)
        return True
    except Exception as exc:
        logger.debug("FŻ klik %s — %s", tech_id, exc)
        return False


def _covers_planet(planet, step: dict[str, Any]) -> bool:
    if hasattr(planet, "stock_free_of_queue"):
        free = planet.stock_free_of_queue()
    else:
        free = {
            "metal": int(getattr(planet, "metal", 0) or 0),
            "crystal": int(getattr(planet, "crystal", 0) or 0),
            "deuterium": int(getattr(planet, "deuterium", 0) or 0),
        }
    if int(free.get("metal") or 0) < int(step.get("metal") or 0):
        return False
    if int(free.get("crystal") or 0) < int(step.get("crystal") or 0):
        return False
    if int(free.get("deuterium") or 0) < int(step.get("deuterium") or 0):
        return False
    if str(step.get("kind") or "") != "research":
        if not energy_amount_ok(planet, int(step.get("energy") or 0)):
            return False
    return True


def _refresh_bar(page) -> None:
    try:
        from backend.bot.game.expeditions.ui import apply_resource_bar_correction, read_resource_bar

        bar = read_resource_bar(page)
        if bar and bar.get("metal") is not None:
            apply_resource_bar_correction(bar, page=page)
    except Exception as exc:
        logger.debug("FŻ pasek — %s", exc)


def refresh_lf_truth(page, planet_id: str, *, research: bool = False) -> Any:
    """Prawda z załadowanej strony FŻ: kolejka, poziomy, surowce, energia."""
    _refresh_bar(page)
    if research:
        _apply_research_from_page(page, planet_id)
    else:
        _apply_buildings_from_page(page, planet_id)
    account = load_account()
    return account.planet(planet_id)


def _log_skip(
    planet,
    *,
    tech_id: int,
    status: str,
    queue_idle: bool,
    reason: str,
    research: bool,
) -> None:
    logger.info(
        "FŻ pominięte planeta=%s tech=%s status=%s kolejka=%s M=%s K=%s D=%s E=%s powód=%s strona=%s",
        getattr(planet, "id", ""),
        tech_id,
        status or "brak",
        "wolna" if queue_idle else "zajęta",
        getattr(planet, "metal", 0),
        getattr(planet, "crystal", 0),
        getattr(planet, "deuterium", 0),
        getattr(planet, "energy_left", None),
        reason,
        "lfresearch" if research else "lfbuildings",
    )


def _queue_name(*, research: bool) -> str:
    return _QUEUE_RESEARCH if research else _QUEUE_BUILD


def _planets_round_robin(account) -> list[Any]:
    planets = list(account.planets.values())
    if not _last_lf_served or not planets:
        return planets
    ids = [str(p.id) for p in planets]
    if _last_lf_served not in ids:
        return planets
    idx = ids.index(_last_lf_served)
    return planets[idx + 1 :] + planets[: idx + 1]


def _stock_covers(planet, cost: dict[str, Any]) -> bool:
    if hasattr(planet, "stock_free_of_queue"):
        free = planet.stock_free_of_queue()
    else:
        free = {
            "metal": int(getattr(planet, "metal", 0) or 0),
            "crystal": int(getattr(planet, "crystal", 0) or 0),
            "deuterium": int(getattr(planet, "deuterium", 0) or 0),
        }
    for key in ("metal", "crystal", "deuterium"):
        if int(free.get(key) or 0) < int(cost.get(key) or 0):
            return False
    return True


def _planet_needs_lf_sats(planet, *, now: float | None = None) -> bool:
    qty = lf_energia_fz_qty(planet, now=now)
    if qty < 1:
        return False
    return _stock_covers(planet, lf_energia_fz_cost(planet, now=now))


def _pick_planet(account, *, now: float | None = None) -> Any:
    moment = time.time() if now is None else float(now)
    for planet in _planets_round_robin(account):
        if not lf_build_on(planet):
            continue
        if not planet.lf_race:
            continue
        if not lf_axis_on(planet):
            continue
        if _planet_needs_lf_sats(planet, now=moment):
            return planet
        planned = plan_lf_planet(planet, now=moment)
        build = planned.get("build")
        research = planned.get("research")
        pid = str(planet.id)
        if (
            build
            and lf_click_allowed(build, planet)
            and _covers_planet(planet, build)
            and not lf_queue_in_backoff(pid, _QUEUE_BUILD, now=moment)
        ):
            return planet
        if (
            research
            and lf_click_allowed(research, planet)
            and _covers_planet(planet, research)
            and not lf_queue_in_backoff(pid, _QUEUE_RESEARCH, now=moment)
        ):
            return planet
    return None


def run_lf_sat_visit(page, planet) -> dict[str, Any]:
    """Stocznia: satelity energia_fz pod FŻ, bez zwykłej Autobudowy."""
    from backend.bot.game.account.autobuild import (
        _build_satellites,
        _sats_requirements_ok,
        _scan_page,
    )
    from backend.bot.game.account.locks import shipyard_blocked_until
    from backend.bot.game.expeditions.ui import switch_home_planet
    from backend.bot.game.nav.left import go_to_supplies

    pid = str(planet.id)
    now = time.time()
    qty = lf_energia_fz_qty(planet, now=now)
    if qty < 1:
        return {"ok": True, "reason": "no_sats", "clicked": [], "planet_id": pid, "sats": 0}
    yard_until, yard_why = shipyard_blocked_until(planet, now)
    if yard_until > now + 1e-6:
        logger.info("FŻ satelity %s zablokowane (%s)", planet.name or pid, yard_why)
        return {"ok": True, "reason": "yard_locked", "clicked": [], "planet_id": pid, "sats": 0}
    if not _stock_covers(planet, lf_energia_fz_cost(planet, now=now)):
        return {"ok": True, "reason": "sats_stock", "clicked": [], "planet_id": pid, "sats": 0}

    switch_home_planet(page, pid)
    human_delay(0.55, 0.2)
    if not go_to_supplies(page):
        return {"ok": False, "reason": "supplies_nav", "clicked": [], "planet_id": pid, "sats": 0}
    human_delay(0.8, 0.25)
    _scan_page(page, planet, view="supplies")
    _refresh_bar(page)
    if not _sats_requirements_ok(page):
        logger.info("FŻ satelity %s: wymagania stoczni jeszcze niegotowe", planet.name or pid)
        return {"ok": True, "reason": "sats_req", "clicked": [], "planet_id": pid, "sats": 0}
    if not _build_satellites(page, qty):
        return {"ok": False, "reason": "sats_click", "clicked": [], "planet_id": pid, "sats": 0}
    logger.info("FŻ %s: satelity energia_fz ×%s", planet.name or pid, qty)
    return {
        "ok": True,
        "reason": "energia_fz",
        "clicked": [f"sat. ×{qty}"],
        "planet_id": pid,
        "sats": qty,
    }


def _try_lf_click(page, planet, step: dict[str, Any], *, research: bool) -> str:
    """
    Jedna próba na już otwartej stronie.
    started / skip / busy — skip i busy dostają backoff u wołającego.
    """
    pid = str(planet.id)
    tech_id = _int(step.get("tech_id"))
    queue_idle = lf_queue_box_idle(page, research=research)
    status = lf_tech_status(page, tech_id, research=research)
    if not queue_idle:
        _log_skip(
            planet,
            tech_id=tech_id,
            status=status,
            queue_idle=False,
            reason="kolejka_zajeta",
            research=research,
        )
        return "busy"
    has_multi = lf_has_multi(page, tech_id, research=research)
    batch = pick_lf_batch(step, planet, has_multi=has_multi) or step
    plus = _int(batch.get("batch"), 1)
    need_plus10 = (not research) and plus >= 10
    if need_plus10:
        if not has_multi:
            _log_skip(
                planet,
                tech_id=tech_id,
                status=status,
                queue_idle=True,
                reason="brak_przycisku_plus10",
                research=research,
            )
            return "no_multi"
        if not _covers_planet(planet, batch):
            energy = int(batch.get("energy") or 0)
            reason = (
                "brak_energii_plus10"
                if energy > 0 and not energy_amount_ok(planet, energy)
                else "brak_surowcow_plus10"
            )
            _log_skip(
                planet,
                tech_id=tech_id,
                status=status,
                queue_idle=True,
                reason=reason,
                research=research,
            )
            return "skip"
    elif not _covers_planet(planet, batch):
        energy = int(batch.get("energy") or 0)
        reason = "brak_energii" if energy > 0 and not energy_amount_ok(planet, energy) else "brak_surowcow"
        _log_skip(
            planet,
            tech_id=tech_id,
            status=status,
            queue_idle=True,
            reason=reason,
            research=research,
        )
        return "skip"
    if status.lower() != "on":
        _log_skip(
            planet,
            tech_id=tech_id,
            status=status,
            queue_idle=True,
            reason="status_nie_on",
            research=research,
        )
        return "skip"
    if not click_lf_upgrade(page, tech_id, plus=plus, research=research):
        _log_skip(
            planet,
            tech_id=tech_id,
            status=status,
            queue_idle=True,
            reason="brak_przycisku_lub_klik",
            research=research,
        )
        return "no_multi" if need_plus10 else "skip"
    human_delay(0.6, 0.2)
    fresh = refresh_lf_truth(page, pid, research=research) or planet
    still_idle = lf_queue_box_idle(page, research=research)
    end_ts = lf_queue_box_end(page, research=research)
    # Kolejka w Account tylko gdy DOM potwierdził zajęty slot i nowe data-end.
    if (not still_idle) and end_ts > 0:
        save_lf_queue_ready(
            pid,
            research=research,
            end_ts=end_ts,
            tech_id=_int(batch.get("tech_id")),
            to_level=_int(batch.get("to_level")),
        )
        fresh = load_account().planet(pid) or fresh
    if still_idle:
        _log_skip(
            fresh,
            tech_id=tech_id,
            status=lf_tech_status(page, tech_id, research=research),
            queue_idle=True,
            reason="klik_nie_zmienil_kolejki",
            research=research,
        )
        return "skip"
    label = str(batch.get("label") or tech_id)
    logger.info("FŻ %s: klik %s data-end=%s ready=%s", fresh.name or pid, label, int(end_ts), int(end_ts + LF_QUEUE_BUFFER_S) if end_ts else 0)
    return "started"


def _planet_has_saved_lf(planet) -> bool:
    """Zapisana rasa, populacja albo budynki FŻ — klik nie może tego ruszać."""
    if str(getattr(planet, "lf_race", "") or "").strip():
        return True
    if _int(getattr(planet, "lf_population", 0)) > 0:
        return True
    buildings = getattr(planet, "lf_buildings", None) or {}
    if isinstance(buildings, dict):
        for value in buildings.values():
            if _int(value) > 0:
                return True
    techs = getattr(planet, "lf_technologies", None) or {}
    return bool(techs)


def _lf_click_view_unreliable(page, *, research: bool = False) -> bool:
    """lfsettings albo brak widoku budynków FŻ — to błąd nawigacji/DOM, nie skan rasy."""
    if _url_is_lfsettings(page):
        return True
    if research:
        return False
    return not detect_lf_buildings_view(page)


def _lf_click_nav_backoff(planet, queue: str, clicked: list[str]) -> dict[str, Any]:
    """Klik FŻ nigdy nie kasuje rasy ani budynków — tylko ostrzeżenie i backoff."""
    pid = str(planet.id)
    if _planet_has_saved_lf(planet):
        logger.warning(
            "FŻ %s: lfsettings albo brak budynków FŻ przy zapisanej rasie/populacji — backoff, konto bez zmian",
            getattr(planet, "name", None) or pid,
        )
    else:
        logger.warning(
            "FŻ %s: lfsettings albo brak budynków FŻ — backoff, bez kasowania rasy",
            getattr(planet, "name", None) or pid,
        )
    mark_lf_queue_backoff(pid, queue, reason="lf_nav_dom")
    return {"ok": False, "reason": "lf_nav_dom", "clicked": list(clicked), "planet_id": pid}


def run_lf_visit(page, planet) -> dict[str, Any]:
    """Jedna planeta: tylko potrzebna zakładka, odczyt DOM, klik albo backoff."""
    from backend.bot.game.expeditions.ui import switch_home_planet

    pid = str(planet.id)
    now = time.time()
    switch_home_planet(page, pid)
    human_delay(0.55, 0.2)
    fresh = load_account().planet(pid) or planet
    planned = plan_lf_planet(fresh, now=now)
    clicked: list[str] = []

    build = planned.get("build")
    if (
        build
        and lf_click_allowed(build, fresh)
        and planned.get("build_idle")
        and not lf_queue_in_backoff(pid, _QUEUE_BUILD, now=now)
    ):
        if not go_to_lifeform_buildings(page):
            if _lf_click_view_unreliable(page):
                return _lf_click_nav_backoff(fresh, _QUEUE_BUILD, clicked)
            mark_lf_queue_backoff(pid, _QUEUE_BUILD, now=now, reason="lfbuildings_nav")
            return {"ok": False, "reason": "lfbuildings_nav", "clicked": clicked, "planet_id": pid}
        human_delay(0.7, 0.25)
        if _lf_click_view_unreliable(page):
            return _lf_click_nav_backoff(fresh, _QUEUE_BUILD, clicked)
        fresh = refresh_lf_truth(page, pid, research=False) or fresh
        planned = plan_lf_planet(fresh, now=time.time())
        build = planned.get("build")
        if build and lf_click_allowed(build, fresh) and planned.get("build_idle"):
            outcome = _try_lf_click(page, fresh, build, research=False)
            fresh = refresh_lf_truth(page, pid, research=False) or fresh
            if outcome == "started":
                clicked.append(str(build.get("label") or build.get("tech_id")))
            elif outcome == "no_multi":
                mark_lf_queue_backoff(
                    pid,
                    _QUEUE_BUILD,
                    reason=outcome,
                    wait_s=random.uniform(_MULTI_WAIT_MIN_S, _MULTI_WAIT_MAX_S),
                )
            else:
                mark_lf_queue_backoff(pid, _QUEUE_BUILD, reason=outcome)
        elif not planned.get("build_idle"):
            end_ts = lf_queue_box_end(page, research=False)
            if end_ts > 0 and not lf_queue_box_idle(page, research=False):
                save_lf_queue_ready(pid, research=False, end_ts=end_ts)
        else:
            _log_skip(
                fresh,
                tech_id=_int((build or {}).get("tech_id")),
                status="",
                queue_idle=True,
                reason="brak_kroku_po_odczycie",
                research=False,
            )
            mark_lf_queue_backoff(pid, _QUEUE_BUILD, reason="brak_kroku_po_odczycie")

    research = planned.get("research")
    # Po odczycie budynków plan badań bierzemy ze świeżego konta.
    planned = plan_lf_planet(fresh, now=time.time())
    research = planned.get("research")
    if (
        research
        and lf_click_allowed(research, fresh)
        and planned.get("research_idle")
        and not lf_queue_in_backoff(pid, _QUEUE_RESEARCH, now=time.time())
    ):
        if not go_to_lifeform_research(page):
            if _lf_click_view_unreliable(page, research=True):
                return _lf_click_nav_backoff(fresh, _QUEUE_RESEARCH, clicked)
            mark_lf_queue_backoff(pid, _QUEUE_RESEARCH, reason="lfresearch_nav")
            return {"ok": bool(clicked), "reason": "lfresearch_nav", "clicked": clicked, "planet_id": pid}
        human_delay(0.7, 0.25)
        if _lf_click_view_unreliable(page, research=True):
            return _lf_click_nav_backoff(fresh, _QUEUE_RESEARCH, clicked)
        fresh = refresh_lf_truth(page, pid, research=True) or fresh
        planned = plan_lf_planet(fresh, now=time.time())
        research = planned.get("research")
        if research and lf_click_allowed(research, fresh) and planned.get("research_idle"):
            outcome = _try_lf_click(page, fresh, research, research=True)
            fresh = refresh_lf_truth(page, pid, research=True) or fresh
            if outcome == "started":
                clicked.append(str(research.get("label") or research.get("tech_id")))
            else:
                mark_lf_queue_backoff(pid, _QUEUE_RESEARCH, reason=outcome)
        elif not planned.get("research_idle"):
            end_ts = lf_queue_box_end(page, research=True)
            if end_ts > 0 and not lf_queue_box_idle(page, research=True):
                save_lf_queue_ready(pid, research=True, end_ts=end_ts)
        else:
            _log_skip(
                fresh,
                tech_id=_int((research or {}).get("tech_id")),
                status="",
                queue_idle=True,
                reason="brak_kroku_po_odczycie",
                research=True,
            )
            mark_lf_queue_backoff(pid, _QUEUE_RESEARCH, reason="brak_kroku_po_odczycie")

    return {
        "ok": True,
        "reason": "done" if clicked else "idle",
        "clicked": clicked,
        "planet_id": pid,
    }


def lf_build_tick_allowed(*, now: float | None = None) -> bool:
    """Silnik: False gdy nie ma planety z wolną kolejką FŻ poza backoffem."""
    if not bool(getattr(settings, "lf_build_enabled", False)):
        return False
    moment = time.time() if now is None else float(now)
    if moment < _retry_at:
        return False
    try:
        account = load_account()
    except Exception:
        return False
    return _pick_planet(account, now=moment) is not None


def tick_lf_build(context) -> dict[str, Any]:
    """Tick: jedna planeta z włączoną Autobudową FŻ i stać na następny krok."""
    global _retry_at
    now = time.time()
    if not bool(getattr(settings, "lf_build_enabled", False)):
        return {"ok": True, "reason": "disabled"}
    from backend.bot.game.fleet.alarm_fs import alarm_fs_busy

    if alarm_fs_busy():
        return {"ok": True, "reason": "alarm_fs"}
    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}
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

    account = load_account()
    planet = _pick_planet(account, now=now)
    if planet is None:
        return {"ok": True, "reason": "idle"}
    note_lf_planet_served(str(planet.id))
    if _planet_needs_lf_sats(planet, now=now):
        result = run_lf_sat_visit(page, planet)
    else:
        result = run_lf_visit(page, planet)
    if not result.get("ok"):
        _retry_at = now + 20
    return result
