"""
Uniwersalny planer bazy FŻ (4 rasy, sloty 01–04).

Kolejność automatu:
  1) Labo FŻ (Slot 03) od razu po prerequisites z JSON, aż do sufitu lab
  2) Jedzenie (Slot 02) aż lvl(02) >= lvl(01) + 1
  3) Mieszkania (Slot 01) do sufitu z presetu / ręcznego nadpisania
  4) Konwerter T2 (Slot 04) gdy prerequisites + populacja
Ręczne cele FŻ są przed automatem. Auto-badania tylko już wybranych technologii.
Sufity: lf_target_tier (off/start/tier1/tier2) albo stary zapis lf_target_*.
"""

from __future__ import annotations

import math
from typing import Any

from backend.bot.data.lifeforms import (
    building,
    building_cost,
    building_energy,
    building_id_for_slot,
    building_name,
    building_slot,
    building_time,
    population_capacity,
    population_requirement,
    race_from_building_id,
    race_from_tech_id,
    research_cost,
    research_time,
    technology,
    technology_name,
)
from backend.bot.game.lifeforms.goals import (
    lf_building_level,
    lf_tech_level,
    prune_lf_goals,
    selected_tech_ids,
)
from backend.bot.game.lifeforms.presets import effective_lf_caps, lf_auto_enabled

_RES = ("metal", "crystal", "deuterium")
_HOUSING = 1
_FOOD = 2
_LAB = 3
_T2 = 4
LF_QUEUE_BUFFER_S = 3.0


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _stock_of(planet: Any) -> dict[str, int]:
    return {
        "metal": max(0, _int(getattr(planet, "metal", 0))),
        "crystal": max(0, _int(getattr(planet, "crystal", 0))),
        "deuterium": max(0, _int(getattr(planet, "deuterium", 0))),
    }


def _covers(stock: dict[str, int], cost: dict[str, int]) -> bool:
    for key in _RES:
        if int(stock.get(key) or 0) < int(cost.get(key) or 0):
            return False
    return True


def _add_cost(total: dict[str, int], extra: dict[str, int]) -> dict[str, int]:
    return {key: int(total.get(key) or 0) + int(extra.get(key) or 0) for key in _RES}


def lf_queue_ready_at(row: Any) -> float:
    """Kiedy wolno uznać pozycję kolejki za skończoną: data-end + 3 s."""
    if not isinstance(row, dict):
        return 0.0
    ready = float(row.get("ready_at") or 0)
    if ready > 0:
        return ready
    end = float(row.get("end") or 0)
    if end <= 0:
        return 0.0
    return end + LF_QUEUE_BUFFER_S


def lf_queue_idle(queue: Any, now: float | None = None) -> bool:
    """Kolejka FŻ wolna dopiero gdy pusta i minęło data-end + 3 s."""
    import time

    moment = time.time() if now is None else float(now)
    if queue is None:
        return True
    if not isinstance(queue, list) or not queue:
        return True
    latest = 0.0
    busy = False
    for row in queue:
        if not isinstance(row, dict):
            continue
        busy = True
        ready = lf_queue_ready_at(row)
        if ready <= 0:
            # Jest wpis, ale bez data-end — kolejka nadal zajęta (brak td.idle).
            return False
        if ready > latest:
            latest = ready
        if not bool(row.get("paid")) and _int(row.get("id")) and ready > moment:
            return False
    if not busy:
        return True
    return moment >= latest


def expire_lf_queue(queue: Any, now: float | None = None) -> list[dict[str, Any]] | None:
    """Wygasła / pusta kolejka FŻ → None, żeby nie wisiała w Account."""
    if queue is None:
        return None
    if lf_queue_idle(queue, now=now):
        return None
    if not isinstance(queue, list):
        return None
    return [dict(row) for row in queue if isinstance(row, dict)]


def _best_queue_targets(queue: Any) -> dict[int, int]:
    """Najwyższe `to` per id z wygasającej kolejki."""
    best: dict[int, int] = {}
    if not isinstance(queue, list):
        return best
    for row in queue:
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        to_level = _int(row.get("to"))
        if item_id <= 0 or to_level <= 0:
            continue
        if to_level > best.get(item_id, 0):
            best[item_id] = to_level
    return best


def _apply_expired_lf_buildings(planet: Any, queue: Any) -> None:
    """Jak catch_up dla kopalń: wpisz docelowy poziom budynku FŻ."""
    best = _best_queue_targets(queue)
    if not best:
        return
    levels = dict(getattr(planet, "lf_buildings", None) or {})
    for item_id, to_level in best.items():
        key = str(item_id)
        have = max(_int(levels.get(key)), _int(levels.get(item_id)))
        if to_level > have:
            levels[key] = to_level
            # Slot 01 po ukończeniu podnosi populację — T2 nie czeka na skan.
            if building_slot(item_id) == 1:
                cap = population_capacity(item_id, to_level)
                have_pop = max(0, _int(getattr(planet, "lf_population", 0)))
                if cap > have_pop:
                    planet.lf_population = cap
    planet.lf_buildings = levels


def _apply_expired_lf_research(planet: Any, queue: Any) -> None:
    """Wpisz docelowy poziom badania do slotu FŻ."""
    best = _best_queue_targets(queue)
    if not best:
        return
    slots = getattr(planet, "lf_technologies", None) or {}
    for row in slots.values():
        if not isinstance(row, dict):
            continue
        tech_id = _int(row.get("tech_id"))
        want = best.get(tech_id, 0)
        if want <= 0:
            continue
        have = _int(row.get("level"))
        if want > have:
            row["level"] = want


def expire_lf_queues(planet: Any, now: float | None = None) -> None:
    """Na planecie: przeterminowany data-end albo pusta kolejka → None i nowy poziom."""
    if planet is None:
        return
    building_q = getattr(planet, "lf_building_queue", None)
    research_q = getattr(planet, "lf_research_queue", None)
    expired = False
    if building_q and lf_queue_idle(building_q, now=now):
        _apply_expired_lf_buildings(planet, building_q)
        expired = True
    if research_q and lf_queue_idle(research_q, now=now):
        _apply_expired_lf_research(planet, research_q)
        expired = True
    planet.lf_building_queue = expire_lf_queue(building_q, now=now)
    planet.lf_research_queue = expire_lf_queue(research_q, now=now)
    # Poziom z kolejki to hipoteza — następny wolny skan FŻ sprawdzi DOM (anulowanie w grze).
    if expired:
        planet.lf_needs_verify = True


def slot_level(planet: Any, slot: int) -> int:
    race = getattr(planet, "lf_race", None)
    tech_id = building_id_for_slot(race, slot)
    if not tech_id:
        return 0
    return lf_building_level(planet, tech_id)


def building_levels_map(planet: Any) -> dict[int, int]:
    out: dict[int, int] = {}
    raw = getattr(planet, "lf_buildings", None) or {}
    for key, value in raw.items():
        tech_id = _int(key)
        if tech_id:
            out[tech_id] = max(0, _int(value))
    return out


def regular_level(planet: Any, item_id: int) -> int:
    if hasattr(planet, "level"):
        return max(0, _int(planet.level(item_id)))
    raw = getattr(planet, "buildings", None) or {}
    if item_id in raw:
        return max(0, _int(raw.get(item_id)))
    return max(0, _int(raw.get(str(item_id))))


def prereqs_ok(planet: Any, tech_id: int, *, research: bool = False) -> bool:
    """Wymagania z JSON: budynki FŻ / zwykłe / badania konta."""
    row = technology(tech_id) if research else building(tech_id)
    if not row:
        return False
    reqs = row.get("prerequisites") or {}
    if not isinstance(reqs, dict) or not reqs:
        return True
    lf_lvls = building_levels_map(planet)
    account = getattr(planet, "account", None)
    for key, need in reqs.items():
        req_id = _int(key)
        want = _int(need)
        if req_id <= 0 or want <= 0:
            continue
        if race_from_building_id(req_id):
            have = lf_lvls.get(req_id, 0)
        elif race_from_tech_id(req_id):
            have = lf_tech_level(planet, req_id)
        elif 1 <= req_id <= 99:
            have = regular_level(planet, req_id)
        else:
            have = 0
            if account is not None and hasattr(account, "research"):
                have = max(0, _int(account.research(req_id)))
        if have < want:
            return False
    return True


def pop_ok(planet: Any, tech_id: int, to_level: int) -> bool:
    need = population_requirement(tech_id, to_level)
    if need <= 0:
        return True
    have = max(0, _int(getattr(planet, "lf_population", 0)))
    return have >= need


def energy_need(tech_id: int, to_level: int) -> int:
    """Dodatkowa energia na ten poziom (stan po budowie minus stan teraz)."""
    now_e = building_energy(tech_id, max(0, to_level - 1))
    next_e = building_energy(tech_id, to_level)
    return max(0, next_e - now_e)


def energy_amount_ok(planet: Any, need: int) -> bool:
    """Jedna reguła energii: 0 nic nie wymaga; energy_left is None = brak."""
    if int(need or 0) <= 0:
        return True
    left = getattr(planet, "energy_left", None)
    if left is None:
        return False
    return _int(left) >= int(need)


def energy_ok(planet: Any, tech_id: int, to_level: int) -> bool:
    return energy_amount_ok(planet, energy_need(tech_id, to_level))


def upgrade_cost(tech_id: int, from_level: int, count: int, *, research: bool = False) -> dict[str, int]:
    total = {key: 0 for key in _RES}
    start = max(0, int(from_level))
    n = max(1, int(count))
    fn = research_cost if research else building_cost
    for step in range(1, n + 1):
        total = _add_cost(total, fn(tech_id, start + step))
    return total


def _speed(planet: Any, *, research: bool = False) -> float:
    account = getattr(planet, "account", None)
    if account is None:
        return 1.0
    if research:
        uni = getattr(account, "universe", None) or {}
        speed = float(uni.get("research_speed") or getattr(account, "economy_speed", 1) or 1)
        return speed if speed > 0 else 1.0
    speed = float(getattr(account, "economy_speed", 1) or 1)
    return speed if speed > 0 else 1.0


def _step(
    *,
    kind: str,
    tech_id: int,
    from_level: int,
    to_level: int,
    why: str,
    planet: Any,
) -> dict[str, Any]:
    research = kind == "research"
    cost = upgrade_cost(tech_id, from_level, 1, research=research)
    if research:
        seconds = research_time(
            tech_id,
            to_level,
            lab_level=slot_level(planet, _LAB),
            speed=_speed(planet, research=True),
        )
        name = technology_name(tech_id) or str(tech_id)
    else:
        seconds = building_time(
            tech_id,
            to_level,
            robotics=regular_level(planet, 14),
            nanite=regular_level(planet, 15),
            speed=_speed(planet),
        )
        name = building_name(tech_id) or str(tech_id)
    return {
        "kind": kind,
        "tech_id": tech_id,
        "slot": building_slot(tech_id) if not research else 0,
        "from_level": from_level,
        "to_level": to_level,
        "name": name,
        "why": why,
        "metal": cost["metal"],
        "crystal": cost["crystal"],
        "deuterium": cost["deuterium"],
        "seconds": seconds,
        "energy": 0 if research else energy_need(tech_id, to_level),
        "energy_needed": 0 if research else energy_need(tech_id, to_level),
        "label": f"{name} {to_level}",
    }


def _can_upgrade_building(
    planet: Any,
    tech_id: int,
    to_level: int,
    *,
    check_energy: bool = True,
) -> bool:
    if not prereqs_ok(planet, tech_id, research=False):
        return False
    if not pop_ok(planet, tech_id, to_level):
        return False
    if check_energy and not energy_ok(planet, tech_id, to_level):
        return False
    return True


def _manual_build(planet: Any, *, check_energy: bool = True) -> dict[str, Any] | None:
    race = getattr(planet, "lf_race", None)
    for goal in list(getattr(planet, "lf_goals", None) or []):
        if str(goal.get("kind") or "") != "building":
            continue
        slot = _int(goal.get("slot"))
        tech_id = building_id_for_slot(race, slot)
        if not tech_id:
            continue
        have = lf_building_level(planet, tech_id)
        want = _int(goal.get("to"))
        if have >= want:
            continue
        nxt = have + 1
        # Brak energii nie chowa kroku — satelity energia_fz muszą widzieć dziurę.
        if not _can_upgrade_building(planet, tech_id, nxt, check_energy=False):
            continue
        return _step(
            kind="building",
            tech_id=tech_id,
            from_level=have,
            to_level=nxt,
            why="goal",
            planet=planet,
        )
    return None


def _auto_base(planet: Any, *, check_energy: bool = True) -> dict[str, Any] | None:
    if not lf_auto_enabled(planet):
        return None
    race = getattr(planet, "lf_race", None)
    housing_id = building_id_for_slot(race, _HOUSING)
    food_id = building_id_for_slot(race, _FOOD)
    lab_id = building_id_for_slot(race, _LAB)
    t2_id = building_id_for_slot(race, _T2)
    if not housing_id or not food_id:
        return None
    caps = effective_lf_caps(planet)
    housing = lf_building_level(planet, housing_id)
    food = lf_building_level(planet, food_id)
    target_h = max(0, _int(caps.get("housing"), 0))
    food_cap = max(0, _int(caps.get("food"), target_h + 1))
    target_lab = max(0, _int(caps.get("lab"), 0))
    lab = lf_building_level(planet, lab_id) if lab_id else 0

    # Labo od razu po odblokowaniu z JSON — drzewko badań nie czeka na sufit 01/02.
    if lab_id and lab < target_lab and prereqs_ok(planet, lab_id, research=False):
        nxt = lab + 1
        # Brak energii nie chowa kroku: satelity energia_fz muszą widzieć dziurę.
        if _can_upgrade_building(planet, lab_id, nxt, check_energy=False):
            return _step(
                kind="building",
                tech_id=lab_id,
                from_level=lab,
                to_level=nxt,
                why="lab",
                planet=planet,
            )
        return None

    # W fazie 01/02 najpierw Jedzenie, aż będzie o 1 wyżej od Mieszkań.
    if food <= housing and food < food_cap:
        nxt = food + 1
        if _can_upgrade_building(planet, food_id, nxt, check_energy=False):
            return _step(
                kind="building",
                tech_id=food_id,
                from_level=food,
                to_level=nxt,
                why="food",
                planet=planet,
            )
        return None
    if housing < target_h:
        nxt = housing + 1
        if _can_upgrade_building(planet, housing_id, nxt, check_energy=False):
            return _step(
                kind="building",
                tech_id=housing_id,
                from_level=housing,
                to_level=nxt,
                why="housing",
                planet=planet,
            )
        return None

    target_t2 = max(0, _int(caps.get("t2"), 0))
    t2 = lf_building_level(planet, t2_id) if t2_id else 0
    if t2_id and t2 < target_t2:
        nxt = t2 + 1
        if _can_upgrade_building(planet, t2_id, nxt, check_energy=False):
            return _step(
                kind="building",
                tech_id=t2_id,
                from_level=t2,
                to_level=nxt,
                why="t2",
                planet=planet,
            )
    return None


def next_lf_build(planet: Any, *, check_energy: bool = True) -> dict[str, Any] | None:
    """Następny budynek FŻ. Planeta bez rasy → nic. Energia nie chowa kroku."""
    del check_energy
    if not getattr(planet, "lf_race", None):
        return None
    prune_lf_goals(planet)
    manual = _manual_build(planet, check_energy=False)
    if manual is not None:
        return manual
    return _auto_base(planet, check_energy=False)


def _tech_cost_key(tech_id: int, to_level: int) -> tuple[int, int, int, int]:
    cost = research_cost(tech_id, to_level)
    total = int(cost["metal"]) + int(cost["crystal"]) + int(cost["deuterium"])
    return (total, int(cost["metal"]), int(cost["crystal"]), tech_id)


def _manual_research(planet: Any) -> dict[str, Any] | None:
    chosen = selected_tech_ids(planet)
    for goal in list(getattr(planet, "lf_goals", None) or []):
        if str(goal.get("kind") or "") != "tech":
            continue
        tech_id = _int(goal.get("tech_id"))
        if tech_id not in chosen:
            continue
        have = lf_tech_level(planet, tech_id)
        want = _int(goal.get("to"))
        if have >= want:
            continue
        nxt = have + 1
        if not prereqs_ok(planet, tech_id, research=True):
            continue
        return _step(
            kind="research",
            tech_id=tech_id,
            from_level=have,
            to_level=nxt,
            why="goal",
            planet=planet,
        )
    return None


def _auto_research(planet: Any) -> dict[str, Any] | None:
    target = max(0, _int(getattr(planet, "lf_auto_research_target", 0)))
    if target <= 0:
        return None
    chosen = selected_tech_ids(planet)
    best: tuple[tuple[int, int, int, int], int, int] | None = None
    slots = getattr(planet, "lf_technologies", None) or {}
    for row in slots.values():
        if not isinstance(row, dict):
            continue
        if str(row.get("state") or "") != "selected":
            continue
        tech_id = _int(row.get("tech_id"))
        if tech_id not in chosen:
            continue
        have = max(0, _int(row.get("level")))
        if have >= target:
            continue
        nxt = have + 1
        if not prereqs_ok(planet, tech_id, research=True):
            continue
        key = _tech_cost_key(tech_id, nxt)
        if best is None or key < best[0]:
            best = (key, tech_id, have)
    if best is None:
        return None
    _key, tech_id, have = best
    return _step(
        kind="research",
        tech_id=tech_id,
        from_level=have,
        to_level=have + 1,
        why="auto_research",
        planet=planet,
    )


def next_lf_research(planet: Any) -> dict[str, Any] | None:
    """Następne badanie FŻ. Nigdy nie wybiera pustego slotu."""
    if not getattr(planet, "lf_race", None):
        return None
    prune_lf_goals(planet)
    manual = _manual_research(planet)
    if manual is not None:
        return manual
    return _auto_research(planet)


def remaining_to_goal(planet: Any, step: dict[str, Any]) -> int:
    """Ile poziomów brakuje do celu / progu (pod +10 / +5)."""
    kind = str(step.get("kind") or "")
    tech_id = _int(step.get("tech_id"))
    have = _int(step.get("from_level"))
    if kind == "research":
        target = max(0, _int(getattr(planet, "lf_auto_research_target", 0)))
        for goal in list(getattr(planet, "lf_goals", None) or []):
            if str(goal.get("kind") or "") == "tech" and _int(goal.get("tech_id")) == tech_id:
                target = max(target, _int(goal.get("to")))
        if target <= have:
            return 1
        return max(1, target - have)
    slot = building_slot(tech_id)
    target = have + 1
    caps = effective_lf_caps(planet)
    if str(step.get("why") or "") == "goal":
        for goal in list(getattr(planet, "lf_goals", None) or []):
            if str(goal.get("kind") or "") == "building" and _int(goal.get("slot")) == slot:
                target = max(target, _int(goal.get("to")))
    elif slot == _HOUSING:
        target = max(target, _int(caps.get("housing"), 0))
    elif slot == _FOOD:
        target = max(target, _int(caps.get("food"), 0))
    elif slot == _LAB:
        target = max(target, _int(caps.get("lab"), 0))
    elif slot == _T2:
        target = max(target, _int(caps.get("t2"), 0))
    return max(1, target - have)


def pick_lf_batch(
    step: dict[str, Any] | None,
    planet: Any,
    *,
    stock: dict[str, int] | None = None,
    has_multi: bool = True,
) -> dict[str, Any] | None:
    """
    +10 dla Mieszkań/Jedzenia, +5 dla badań FŻ, inaczej +1.
    has_multi=False gdy w DOM nie ma przycisku paczki.
    """
    if not step:
        return None
    kind = str(step.get("kind") or "")
    tech_id = _int(step.get("tech_id"))
    have = _int(step.get("from_level"))
    remain = remaining_to_goal(planet, step)
    purse = stock if stock is not None else _stock_of(planet)
    want = 1
    slot = building_slot(tech_id)
    # Mieszkania / Jedzenie: przy ≥10 brakujących poziomach zawsze +10, bez spadku do +1.
    if kind == "building" and slot in (_HOUSING, _FOOD) and remain >= 10:
        want = 10
    elif kind == "research" and remain >= 5 and has_multi:
        pack = upgrade_cost(tech_id, have, 5, research=True)
        if _covers(purse, pack):
            want = 5
    cost = upgrade_cost(tech_id, have, want, research=(kind == "research"))
    out = dict(step)
    out["batch"] = want
    out["to_level"] = have + want
    out["metal"] = cost["metal"]
    out["crystal"] = cost["crystal"]
    out["deuterium"] = cost["deuterium"]
    out["plus"] = f"+{want}"
    out["label"] = f"{step.get('name') or tech_id} {have + want} +{want}"
    if kind == "building":
        energy = 0
        for lvl in range(have + 1, have + want + 1):
            energy += energy_need(tech_id, lvl)
        out["energy"] = energy
        out["energy_needed"] = energy
    return out


def plan_lf_planet(planet: Any, *, now: float | None = None) -> dict[str, Any]:
    """Plan jednej planety: budynek + badanie, z paczką +10/+5/+1."""
    empty = {
        "ok": False,
        "planet_id": str(getattr(planet, "id", "") or ""),
        "build": None,
        "research": None,
        "build_idle": True,
        "research_idle": True,
    }
    if planet is None or not getattr(planet, "lf_race", None):
        empty["reason"] = "no_race"
        return empty
    expire_lf_queues(planet, now=now)
    build_idle = lf_queue_idle(getattr(planet, "lf_building_queue", None), now=now)
    research_idle = lf_queue_idle(getattr(planet, "lf_research_queue", None), now=now)
    build = next_lf_build(planet) if build_idle else None
    research = next_lf_research(planet) if research_idle else None
    stock = _stock_of(planet)
    if build is not None:
        # Brak energii zostawia krok w planie (satelity energia_fz); klik sprawdza energy_ok.
        build = pick_lf_batch(build, planet, stock=stock, has_multi=True)
    if research is not None:
        research = pick_lf_batch(research, planet, stock=stock, has_multi=True)
    return {
        "ok": True,
        "planet_id": str(getattr(planet, "id", "") or ""),
        "build": build,
        "research": research,
        "build_idle": build_idle,
        "research_idle": research_idle,
        "reason": "",
    }


def lf_budget_pct() -> int:
    from backend.bot.core.state.settings import settings

    pct = _int(getattr(settings, "lf_budget_pct", 20), 20)
    return max(0, min(100, pct))


def lf_budget_of(pool: dict[str, int] | None) -> dict[str, int]:
    """20% (albo ustawione %) dostępnej puli huba — FŻ nie głodzą kopalni."""
    src = pool or {}
    pct = lf_budget_pct()
    out = {}
    for key in _RES:
        have = max(0, _int(src.get(key)))
        out[key] = int(math.floor(have * pct / 100.0))
    return out


def metal_eq_cost(cost: dict[str, int]) -> int:
    return int(cost.get("metal") or 0) + int(cost.get("crystal") or 0) * 2 + int(cost.get("deuterium") or 0) * 3


def cost_fits_budget(cost: dict[str, int], budget: dict[str, int]) -> bool:
    for key in _RES:
        if int(cost.get(key) or 0) > int(budget.get(key) or 0):
            return False
    return True


def lf_click_allowed(step: dict[str, Any] | None, planet: Any) -> bool:
    """Twarde bezpieczniki: rasa, wybrana tech, bez pustych slotów / artefaktów."""
    if not step or planet is None:
        return False
    if not getattr(planet, "lf_race", None):
        return False
    tech_id = _int(step.get("tech_id"))
    if tech_id <= 0:
        return False
    kind = str(step.get("kind") or "")
    if kind == "research":
        return tech_id in selected_tech_ids(planet)
    if kind == "building":
        slot = building_slot(tech_id)
        return 1 <= slot <= 12
    return False
