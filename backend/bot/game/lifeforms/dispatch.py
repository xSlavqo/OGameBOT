"""Dosył pod FŻ: wspólna paczka z budową albo osobny lot z plakietką FŻ."""

from __future__ import annotations

import math
import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.calc.costs import unit_cost
from backend.bot.game.calc.production import energy_production_factor, satellite_energy
from backend.bot.game.lifeforms.planner import (
    cost_fits_budget,
    lf_budget_of,
    lf_click_allowed,
    pick_lf_batch,
    plan_lf_planet,
)

_RES = ("metal", "crystal", "deuterium")
_ARRIVE_LEAD_S = 60
_SAME_FLIGHT_S = 15 * 60
_SAT = 212


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def lf_build_on(planet: Planet) -> bool:
    if not bool(getattr(settings, "lf_build_enabled", False)):
        return False
    return bool(getattr(planet, "lf_autobuild", False))


def lf_axis_on(planet: Planet) -> bool:
    """Oś wlicza FŻ tylko gdy bot naprawdę kliknie: global + planeta + cele."""
    if not lf_build_on(planet):
        return False
    from backend.bot.game.lifeforms.presets import lf_auto_enabled

    if lf_auto_enabled(planet):
        return True
    goals = getattr(planet, "lf_goals", None) or []
    return bool(goals)


def _dispatch_on(planet_id: str) -> bool:
    paused = settings.dispatch_paused_planets or []
    return str(planet_id) not in {str(x) for x in paused}


def _lack(need: dict[str, int], local: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(need.get(key) or 0) - int(local.get(key) or 0)) for key in _RES}


def _add(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {key: int(a.get(key) or 0) + int(b.get(key) or 0) for key in _RES}


def _has(cost: dict[str, int]) -> bool:
    return any(int(cost.get(key) or 0) > 0 for key in _RES)


def _fits_storage(
    local: dict[str, int],
    send: dict[str, int],
    caps: dict[str, int],
    pct: int,
) -> bool:
    for key in _RES:
        cap = int(caps.get(key) or 0)
        if cap <= 0:
            continue
        after = int(local.get(key) or 0) + int(send.get(key) or 0)
        if after > int(cap * pct / 100.0):
            return False
    return True


def _sat_energy_each(planet: Planet) -> int:
    tmax = int(getattr(planet, "temperature_max", 0) or 0)
    account = getattr(planet, "account", None)
    factor = 1.0
    if account is not None:
        factor = energy_production_factor(
            collector=account.player_class == "collector",
            engineer=account.officer("engineer"),
            commanding_staff=account.commanding_staff,
            alliance_merchant=account.alliance_trader,
        )
    raw = satellite_energy(tmax)
    per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else int(raw)
    return max(1, int(per))


def _pending_sats(planet: Planet, now: float | None = None) -> int:
    """Satelity w stoczni: aktywne i te, które czekają w kolejce za inną produkcją."""
    if hasattr(planet, "pending_sats"):
        return int(planet.pending_sats())
    moment = time.time() if now is None else float(now)
    total = 0
    live = False
    rows = list(getattr(planet, "ship_queue", None) or [])
    for row in rows:
        if float(row.get("end") or 0) > moment or float(row.get("start") or 0) > 0:
            live = True
            break
    if not live:
        return 0
    for row in rows:
        if _int(row.get("id")) != _SAT:
            continue
        total += max(0, _int(row.get("quantity") or row.get("qty"), 1))
    return total


def lf_energia_fz_qty(planet: Planet, *, now: float | None = None) -> int:
    """Ile satelit energia_fz brakuje pod następny krok FŻ."""
    if not lf_axis_on(planet):
        return 0
    yard = int(planet.level(21) if hasattr(planet, "level") else 0)
    if yard < 1:
        return 0
    planned = plan_lf_planet(planet, now=now)
    build = planned.get("build") if planned.get("build_idle") else None
    if not build:
        return 0
    need = int(build.get("energy") or build.get("energy_needed") or 0)
    if need <= 0:
        return 0
    left = getattr(planet, "energy_left", None)
    have = 0 if left is None else int(left)
    per = _sat_energy_each(planet)
    have += _pending_sats(planet, now) * per
    hole = need - have
    if hole <= 0:
        return 0
    return int(math.ceil(hole / float(per)))


def lf_energia_fz_cost(planet: Planet, *, now: float | None = None) -> dict[str, int]:
    qty = lf_energia_fz_qty(planet, now=now)
    if qty < 1:
        return {key: 0 for key in _RES}
    cost = unit_cost(_SAT, qty)
    return {key: int(cost.get(key) or 0) for key in _RES}


def _lf_need(planet: Planet, local: dict[str, int], budget: dict[str, int]) -> dict[str, Any]:
    """Koszt następnego kliku FŻ (paczka albo +1), tylko gdy kolejka wolna."""
    planned = plan_lf_planet(planet)
    empty = {
        "need": {key: 0 for key in _RES},
        "label": "",
        "build": None,
        "research": None,
        "idle": True,
        "sat_qty": 0,
        "hold": "",
    }
    if not planned.get("ok"):
        if str(planned.get("reason") or "") == "no_race":
            empty["hold"] = "no_race"
        return empty
    parts: list[str] = []
    need = {key: 0 for key in _RES}
    hold = ""
    build = planned.get("build") if planned.get("build_idle") else None
    research = planned.get("research") if planned.get("research_idle") else None
    if build and lf_click_allowed(build, planet):
        batch = pick_lf_batch(build, planet, stock=local, has_multi=True) or build
        cost = {key: int(batch.get(key) or 0) for key in _RES}
        lack = _lack(cost, local)
        label = str(batch.get("label") or batch.get("name") or "budowa")
        if cost_fits_budget(lack, budget) or not _has(lack):
            need = _add(need, cost)
            parts.append(label)
            empty["build"] = batch
        elif _has(lack):
            hold = "limit_fz"
            parts.append(label)
            empty["build"] = batch
    leftover_local = {
        key: max(0, int(local.get(key) or 0) - int(need.get(key) or 0)) for key in _RES
    }
    leftover_budget = {
        key: max(0, int(budget.get(key) or 0) - max(0, int(need.get(key) or 0) - int(local.get(key) or 0)))
        for key in _RES
    }
    if research and lf_click_allowed(research, planet):
        batch = pick_lf_batch(research, planet, stock=leftover_local, has_multi=True) or research
        cost = {key: int(batch.get(key) or 0) for key in _RES}
        lack = _lack(cost, leftover_local)
        if _has(lack) and not cost_fits_budget(lack, leftover_budget):
            one = pick_lf_batch(research, planet, stock=leftover_local, has_multi=False) or research
            cost = {key: int(one.get(key) or 0) for key in _RES}
            lack = _lack(cost, leftover_local)
            batch = one
        label = str(batch.get("label") or batch.get("name") or "badanie")
        if cost_fits_budget(lack, leftover_budget) or not _has(lack):
            need = _add(need, cost)
            parts.append(label)
            empty["research"] = batch
        elif _has(lack) and not hold:
            hold = "limit_fz"
            parts.append(label)
            empty["research"] = batch
    sat_qty = lf_energia_fz_qty(planet)
    if sat_qty > 0:
        sat_cost = unit_cost(_SAT, sat_qty)
        need = _add(need, {key: int(sat_cost.get(key) or 0) for key in _RES})
        parts.append(f"sat. ×{sat_qty}")
        empty["sat_qty"] = sat_qty
        if not hold:
            hold = "energia"
    empty["need"] = need
    empty["label"] = " · ".join(parts)
    empty["idle"] = bool(planned.get("build_idle") or planned.get("research_idle"))
    empty["hold"] = hold
    return empty


def _fill_lf_fields(row: dict[str, Any], info: dict[str, Any]) -> None:
    need = info.get("need") or {}
    row["lf_label"] = str(info.get("label") or "")
    row["lf_metal"] = int(need.get("metal") or 0)
    row["lf_crystal"] = int(need.get("crystal") or 0)
    row["lf_deuterium"] = int(need.get("deuterium") or 0)
    row["lf_sat_qty"] = int(info.get("sat_qty") or 0)
    row["lf_hold"] = str(info.get("hold") or "")


def apply_lf_dispatch(
    account: Account,
    row: dict[str, Any],
    planet: Planet,
    hub: Any | None,
    now: float | None = None,
) -> None:
    """
    FŻ poniżej energii / rezerw / labu / celów zwykłej budowy.
    Wspólna paczka z budową w tym samym oknie; inaczej osobny wiersz FŻ.
    """
    del account
    row.setdefault("lf_label", "")
    row.setdefault("lf_hold", "")
    row.setdefault("lf_sat_qty", 0)
    if row.get("is_hub"):
        return
    if str(row.get("skip_code") or "") in ("needs_sync", "dolot_hold"):
        return
    if not _dispatch_on(planet.id):
        return
    if not lf_axis_on(planet):
        return
    if not planet.lf_race:
        row["lf_hold"] = "no_race"
        return

    moment = time.time() if now is None else float(now)
    from backend.bot.game.account.dispatch import pack_storage_pct
    from backend.bot.game.account.hub_queue import hub_pool

    pool = hub_pool(planet.account, hub) if hub is not None else {key: 0 for key in _RES}
    budget = lf_budget_of(pool)
    local = {key: int(row.get(f"local_{key}") or 0) for key in _RES}
    caps = {key: int(row.get(f"cap_{key}") or 0) for key in _RES}
    info = _lf_need(planet, local, budget)
    _fill_lf_fields(row, info)
    need = info.get("need") or {key: 0 for key in _RES}
    lack = _lack(need, local)
    if not _has(lack):
        return

    kind = str(row.get("pack_kind") or "build")
    # Osobne badanie labu zostaje pilne — FŻ nie wchodzi w ten wiersz.
    if kind == "research":
        follow = row.get("followup")
        if isinstance(follow, dict):
            apply_lf_dispatch_row(follow, planet, info, lack, local, caps, budget, moment)
            row["followup"] = follow
            return
        lf_row = _lf_only_row(row, planet, info, lack, local, caps, moment)
        if lf_row is not None:
            row["followup"] = lf_row
        return

    apply_lf_dispatch_row(row, planet, info, lack, local, caps, budget, moment)


def apply_lf_dispatch_row(
    row: dict[str, Any],
    planet: Planet,
    info: dict[str, Any],
    lack: dict[str, int],
    local: dict[str, int],
    caps: dict[str, int],
    budget: dict[str, int],
    moment: float,
) -> None:
    del planet, budget
    from backend.bot.game.account.dispatch import pack_storage_pct
    from backend.bot.game.account.dispatch_sources import build_dispatch_on

    _fill_lf_fields(row, info)
    pct = pack_storage_pct()
    build_on = build_dispatch_on(str(row.get("planet_id") or ""))
    build_send = {key: int(row.get(key) or 0) for key in _RES}
    combined = _add(build_send, lack)
    skip = str(row.get("skip_code") or "")
    send_at = float(row.get("send_at") or 0)
    eta_s = float(row.get("eta_s") or 0)
    idle_build = skip in ("brak_paczki", "brak_zadan", "autobudowa") or not _has(build_send)
    build_wants = build_on and skip not in ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold") and (
        _has(build_send) or skip in ("", "za_wczesnie")
    )
    same_window = False
    if skip in ("", "za_wczesnie") and send_at > 0:
        same_window = True
    elif idle_build:
        same_window = False
    elif skip == "" and send_at <= moment + 1.0:
        same_window = True

    if same_window and build_wants and _fits_storage(local, combined, caps, pct):
        row["metal"] = int(combined["metal"])
        row["crystal"] = int(combined["crystal"])
        row["deuterium"] = int(combined["deuterium"])
        if str(row.get("pack_kind") or "") == "both":
            row["pack_kind"] = "both"
        elif str(row.get("pack_kind") or "") == "research":
            row["pack_kind"] = "research"
        else:
            row["pack_kind"] = "build"
        row["lf_combined"] = True
        if skip in ("brak_paczki", "brak_zadan", "autobudowa", "za_wczesnie") and send_at <= moment + 1.0:
            row["skip_code"] = ""
            row["skip"] = ""
            row["can_send"] = True
            row["send_at"] = moment
        elif skip == "za_wczesnie":
            row["can_send"] = False
        else:
            row["skip_code"] = ""
            row["skip"] = ""
            row["can_send"] = True
            if float(row.get("send_at") or 0) <= 0:
                row["send_at"] = moment
        return

    # Zwykła budowa nie wymaga dosyłu w najbliższym czasie → osobna paczka FŻ.
    if skip in ("za_wczesnie",) and send_at > moment + max(eta_s, float(_SAME_FLIGHT_S)):
        lf_row = _lf_only_row(row, None, info, lack, local, caps, moment)
        if lf_row is not None and not row.get("followup"):
            row["followup"] = lf_row
        return
    if idle_build or skip in ("",) or not _has(build_send) or not build_on:
        lf_row = _lf_only_row(row, None, info, lack, local, caps, moment)
        if lf_row is None:
            return
        if idle_build or not build_on or not row.get("can_send"):
            keep_follow = row.get("followup")
            row.update(lf_row)
            if keep_follow:
                row["followup"] = keep_follow
            return
        if not row.get("followup"):
            row["followup"] = lf_row


def _lf_only_row(
    base: dict[str, Any],
    planet: Planet | None,
    info: dict[str, Any],
    lack: dict[str, int],
    local: dict[str, int],
    caps: dict[str, int],
    moment: float,
) -> dict[str, Any] | None:
    del planet
    from backend.bot.game.account.dispatch import pack_storage_pct

    if not _fits_storage(local, lack, caps, pack_storage_pct()):
        return None
    out = dict(base)
    out.pop("followup", None)
    out["orders"] = []
    out["n"] = 0
    out["seconds"] = 0
    out["cost_metal"] = int(info.get("need", {}).get("metal") or 0)
    out["cost_crystal"] = int(info.get("need", {}).get("crystal") or 0)
    out["cost_deuterium"] = int(info.get("need", {}).get("deuterium") or 0)
    out["metal"] = int(lack["metal"])
    out["crystal"] = int(lack["crystal"])
    out["deuterium"] = int(lack["deuterium"])
    out["pack_kind"] = "lf"
    out["purpose"] = "lf"
    out["priority"] = str(base.get("priority") or "sredni")
    out["next_label"] = str(info.get("label") or "FŻ")
    _fill_lf_fields(out, info)
    send_n = int(lack["metal"]) + int(lack["crystal"]) + int(lack["deuterium"])
    skip = ""
    if send_n <= 0:
        skip = "brak_paczki"
    out["skip_code"] = skip
    out["skip"] = skip
    out["can_send"] = skip == ""
    out["send_at"] = 0.0 if skip else moment
    out["lf_combined"] = False
    return out
