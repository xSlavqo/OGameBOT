"""Dosył pod FŻ: wspólna paczka z budową albo osobny lot z plakietką FŻ."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.model import Account, Planet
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


def _lf_need(planet: Planet, local: dict[str, int], budget: dict[str, int]) -> dict[str, Any]:
    """Koszt następnego kliku FŻ (paczka albo +1), tylko gdy kolejka wolna."""
    planned = plan_lf_planet(planet)
    empty = {
        "need": {key: 0 for key in _RES},
        "label": "",
        "build": None,
        "research": None,
        "idle": True,
    }
    if not planned.get("ok"):
        return empty
    parts: list[str] = []
    need = {key: 0 for key in _RES}
    build = planned.get("build") if planned.get("build_idle") else None
    research = planned.get("research") if planned.get("research_idle") else None
    if build and lf_click_allowed(build, planet):
        batch = pick_lf_batch(build, planet, stock=local, has_multi=True) or build
        cost = {key: int(batch.get(key) or 0) for key in _RES}
        lack = _lack(cost, local)
        if cost_fits_budget(lack, budget) or not _has(lack):
            need = _add(need, cost)
            parts.append(str(batch.get("label") or batch.get("name") or "budowa"))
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
        if cost_fits_budget(lack, leftover_budget) or not _has(lack):
            need = _add(need, cost)
            parts.append(str(batch.get("label") or batch.get("name") or "badanie"))
            empty["research"] = batch
    empty["need"] = need
    empty["label"] = " · ".join(parts)
    empty["idle"] = bool(planned.get("build_idle") or planned.get("research_idle"))
    return empty


def _fill_lf_fields(row: dict[str, Any], info: dict[str, Any]) -> None:
    need = info.get("need") or {}
    row["lf_label"] = str(info.get("label") or "")
    row["lf_metal"] = int(need.get("metal") or 0)
    row["lf_crystal"] = int(need.get("crystal") or 0)
    row["lf_deuterium"] = int(need.get("deuterium") or 0)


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
    if row.get("is_hub"):
        return
    if str(row.get("skip_code") or "") in ("needs_sync", "dolot_hold"):
        return
    if not _dispatch_on(planet.id):
        return
    if not lf_build_on(planet):
        return
    if not planet.lf_race:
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
    if not cost_fits_budget(lack, budget):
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

    _fill_lf_fields(row, info)
    pct = pack_storage_pct()
    build_send = {key: int(row.get(key) or 0) for key in _RES}
    combined = _add(build_send, lack)
    skip = str(row.get("skip_code") or "")
    send_at = float(row.get("send_at") or 0)
    eta_s = float(row.get("eta_s") or 0)
    build_wants = skip not in ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold") and (
        _has(build_send) or skip in ("", "za_wczesnie", "brak_paczki", "autobudowa")
    )
    same_window = False
    if skip in ("", "za_wczesnie") and send_at > 0:
        same_window = True
    elif skip in ("brak_paczki", "autobudowa") or not _has(build_send):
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
        if skip in ("brak_paczki", "autobudowa", "za_wczesnie") and send_at <= moment + 1.0:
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
    if skip in ("brak_paczki", "autobudowa", "") or not _has(build_send):
        lf_row = _lf_only_row(row, None, info, lack, local, caps, moment)
        if lf_row is None:
            return
        if skip in ("brak_paczki", "autobudowa") or not row.get("can_send"):
            # Podmień pusty wiersz budowy na paczkę FŻ.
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
    out["priority"] = "niski"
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
