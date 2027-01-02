"""
Jedna oś surowców na planetę.

Kolejki: budowa (eko), budynki FŻ, badania FŻ, badania zwykłe (tylko planeta badań).
Każda kolejka wystawia następnego kandydata. Startuje ten, kto pierwszy uzbiera surowce.
Remis: tańszy krok; gdy stać na sumę — równolegle (osobne sloty).
Magazyn tylko gdy cap < 24 h produkcji.
Krok „czeka na dosył”, gdy planeta sama nie uzbiera w axis_wait_dosyl_h (domyślnie 48).
Parkuje się tylko ta kolejka; pozostałe dalej liczą na tej samej kupce.
"""

from __future__ import annotations

import math
from typing import Any

from backend.bot.game.account.model import Planet
from backend.bot.game.account.timeline import _RES, _planet_drops, _potential
from backend.bot.game.calc.costs import unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.data import BUILDINGS
from backend.bot.game.calc.production import energy_production_factor, satellite_energy
from backend.bot.game.calc.roi import storage_hours_short
from backend.bot.game.calc.sim import Clock
from backend.bot.data.lifeforms import (
    building_id_for_slot,
    building_slot,
    population_capacity,
    research_time,
)
from backend.bot.game.lifeforms.planner import (
    energy_need,
    lf_queue_idle,
    lf_queue_ready_at,
    next_lf_build,
    next_lf_research,
    pick_lf_batch,
)

_GUARD = 4000
_SAT = 212
_STORAGE = {"metal": 22, "crystal": 23, "deuterium": 24}
_STORAGE_NAME = {22: "metalu", 23: "kryształu", 24: "deuteru"}
# Wykres ~8 dni; oś liczy trochę dalej, żeby było widać start poza oknem.
_AXIS_HORIZON_S = 9 * 24 * 3600
_AFFORD_LIMIT_S = 400 * 24 * 3600
_WAIT_DOSYL = "czeka na dosył"


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _cost_of(row: dict[str, Any] | None) -> dict[str, int]:
    src = row or {}
    return {key: max(0, _int(src.get(key))) for key in _RES}


def _add_cost(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {key: int(a.get(key) or 0) + int(b.get(key) or 0) for key in _RES}


def _afford(clock: Clock, cost: dict[str, int]) -> bool:
    return all(int(clock.stock[key]) >= int(cost.get(key) or 0) for key in _RES)


def _cost_321(cost: dict[str, int]) -> float:
    return float(cost.get("metal") or 0) + 1.5 * float(cost.get("crystal") or 0) + 3.0 * float(
        cost.get("deuterium") or 0
    )


def _is_ship(row: dict[str, Any]) -> bool:
    kind = str(row.get("kind") or "")
    return kind == "ship" or _int(row.get("item_id")) == _SAT


def _over_cap(clock: Clock, cost: dict[str, int]) -> bool:
    for key in _RES:
        cap = int(clock.caps.get(key) or 0)
        need = int(cost.get(key) or 0)
        if cap > 0 and need > cap:
            return True
    return False


class _LfView:
    """Kopia stanu FŻ na czas symulacji — nie ruszamy żywej planety."""

    def __init__(self, planet: Planet) -> None:
        self.id = planet.id
        self.account = planet.account
        self.buildings = dict(planet.buildings or {})
        self.lf_race = planet.lf_race
        self.lf_buildings = dict(planet.lf_buildings or {})
        self.lf_population = int(planet.lf_population or 0)
        self.lf_technologies = {
            str(key): dict(row) if isinstance(row, dict) else row
            for key, row in (planet.lf_technologies or {}).items()
        }
        self.lf_goals = [dict(row) for row in (planet.lf_goals or [])]
        self.lf_target_housing = int(planet.lf_target_housing)
        self.lf_target_lab = int(planet.lf_target_lab)
        self.lf_target_t2 = int(planet.lf_target_t2)
        self.lf_target_tier = str(getattr(planet, "lf_target_tier", "") or "")
        self.lf_caps_override = bool(getattr(planet, "lf_caps_override", False))
        self.lf_auto_research_target = int(planet.lf_auto_research_target or 0)
        self.energy_left = planet.energy_left
        self.metal = int(planet.metal)
        self.crystal = int(planet.crystal)
        self.deuterium = int(planet.deuterium)
        self.temperature_max = planet.temperature_max

    def level(self, item_id: int) -> int:
        raw = self.buildings.get(str(item_id), self.buildings.get(item_id, 0))
        return max(0, _int(raw))


def _sat_energy_each(planet: Planet) -> int:
    tmax = int(planet.temperature_max or 0)
    account = planet.account
    factor = energy_production_factor(
        collector=account.player_class == "collector",
        engineer=account.officer("engineer"),
        commanding_staff=account.commanding_staff,
        alliance_merchant=account.alliance_trader,
    )
    raw = satellite_energy(tmax)
    per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else int(raw)
    return max(1, int(per))


def _sats_for_hole(hole: int, per: int) -> int:
    if hole <= 0:
        return 0
    return int(math.ceil(hole / float(max(1, per))))


def _lf_batch_seconds(view: _LfView, batch: dict[str, Any]) -> int:
    from backend.bot.data.lifeforms import building_time

    tech_id = _int(batch.get("tech_id"))
    have = _int(batch.get("from_level"))
    n = max(1, _int(batch.get("batch"), 1))
    speed = 1.0
    if view.account is not None:
        speed = float(getattr(view.account, "economy_speed", 1) or 1) or 1.0
    robotics = view.level(14)
    nanite = view.level(15)
    total = 0
    for step in range(1, n + 1):
        total += max(
            1,
            int(
                building_time(
                    tech_id,
                    have + step,
                    robotics=robotics,
                    nanite=nanite,
                    speed=speed,
                )
            ),
        )
    return max(1, total)


def _lf_research_seconds(view: _LfView, batch: dict[str, Any]) -> int:
    tech_id = _int(batch.get("tech_id"))
    have = _int(batch.get("from_level"))
    n = max(1, _int(batch.get("batch"), 1))
    speed = 1.0
    if view.account is not None:
        uni = view.account.universe if isinstance(view.account.universe, dict) else {}
        speed = float(uni.get("research_speed") or view.account.economy_speed or 1) or 1.0
    lab_id = building_id_for_slot(view.lf_race, 3)
    lab_lvl = 0
    if lab_id:
        lab_lvl = max(0, _int((view.lf_buildings or {}).get(str(lab_id), 0)))
    total = 0
    for step in range(1, n + 1):
        total += max(1, int(research_time(tech_id, have + step, lab_level=lab_lvl, speed=speed)))
    return max(1, total)


def _lf_batch_energy(batch: dict[str, Any]) -> int:
    tech_id = _int(batch.get("tech_id"))
    have = _int(batch.get("from_level"))
    n = max(1, _int(batch.get("batch"), 1))
    total = 0
    for lvl in range(have + 1, have + n + 1):
        total += energy_need(tech_id, lvl)
    return total


def _wait_dosyl_s() -> float:
    """Limit zbierania z ustawień (godziny → sekundy)."""
    from backend.bot.core.state.settings import settings

    try:
        hours = float(settings.axis_wait_dosyl_h)
    except (TypeError, ValueError):
        hours = 48.0
    if hours <= 0:
        hours = 48.0
    return hours * 3600.0


def _order_row(
    step: dict[str, Any],
    start_at: float | None,
    duration: int,
    moment: float,
    *,
    queue: str,
    wait_for: str | None = None,
    lack: dict[str, int] | None = None,
) -> dict[str, Any]:
    from backend.bot.game.account.eco_energy import stamp_eco_step

    row = stamp_eco_step(dict(step))
    row["seconds"] = int(duration)
    row["queue"] = queue
    row["wait_for"] = wait_for
    if wait_for == _WAIT_DOSYL:
        row["status"] = _WAIT_DOSYL
        miss = lack or {}
        row["lack_metal"] = max(0, _int(miss.get("metal")))
        row["lack_crystal"] = max(0, _int(miss.get("crystal")))
        row["lack_deuterium"] = max(0, _int(miss.get("deuterium")))
    if start_at is None:
        row["start_at"] = None
        row["complete_at"] = None
        row["start_h"] = None
        row["complete_h"] = None
        return row
    complete_at = float(start_at) + duration
    row["start_at"] = float(start_at)
    row["complete_at"] = float(complete_at)
    row["start_h"] = round((float(start_at) - moment) / 3600.0, 6)
    row["complete_h"] = round((complete_at - moment) / 3600.0, 6)
    return row


def _pair_sats(
    buildings: list[dict[str, Any]],
    ships: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Satelity należą do ID kroku kopalni, nie do godziny startu."""
    from backend.bot.game.account.eco_energy import eco_step_id, sat_belongs_to_step, stamp_eco_step

    unused = [stamp_eco_step(dict(sat)) for sat in ships]
    paired: list[list[dict[str, Any]]] = []
    leftover_plain: list[dict[str, Any]] = []
    for sat in unused:
        if not eco_step_id(sat):
            leftover_plain.append(sat)
    unused = [sat for sat in unused if eco_step_id(sat)]
    for building in buildings:
        building = stamp_eco_step(dict(building))
        group: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for sat in unused:
            if sat_belongs_to_step(building, sat):
                group.append(sat)
            else:
                keep.append(sat)
        unused = keep
        if not group and leftover_plain and _int(building.get("item_id")) in (1, 2, 3):
            group.append(leftover_plain.pop(0))
        paired.append(group)
    return paired


def _next_lf_batch(view: _LfView, clock: Clock) -> dict[str, Any] | None:
    view.metal = int(clock.stock["metal"])
    view.crystal = int(clock.stock["crystal"])
    view.deuterium = int(clock.stock["deuterium"])
    step = next_lf_build(view, check_energy=False)
    if step is None:
        return None
    stock = {key: int(clock.stock[key]) for key in _RES}
    return pick_lf_batch(step, view, stock=stock, has_multi=True)


def _next_lf_research_batch(view: _LfView, clock: Clock) -> dict[str, Any] | None:
    view.metal = int(clock.stock["metal"])
    view.crystal = int(clock.stock["crystal"])
    view.deuterium = int(clock.stock["deuterium"])
    step = next_lf_research(view)
    if step is None:
        return None
    stock = {key: int(clock.stock[key]) for key in _RES}
    return pick_lf_batch(step, view, stock=stock, has_multi=True)


def _is_research_planet(planet: Planet) -> bool:
    from backend.bot.core.state.settings import settings
    from backend.bot.game.account.research_plan import research_click_on

    account = planet.account
    if account is None or not research_click_on(account):
        return False
    hid = str(getattr(settings, "research_lab_planet_id", "") or "").strip()
    if not hid:
        return False
    return str(planet.id) == hid


def _next_research_job(account: Any, levels: dict[int, int]) -> dict[str, Any] | None:
    from backend.bot.game.account.research_plan import job_cost, next_job_at_levels

    # Symulacja czyta osobną mapę poziomów. Konto zostaje przy stanie z gry.
    job = next_job_at_levels(account, levels)
    if job is None:
        return None
    cost = job_cost(account, job)
    row = dict(job)
    row["item_id"] = _int(job.get("id"))
    row["kind"] = "research"
    row["from_level"] = _int(job.get("from"))
    row["to_level"] = _int(job.get("to"))
    row["quantity"] = 1
    row["metal"] = int(cost["metal"])
    row["crystal"] = int(cost["crystal"])
    row["deuterium"] = int(cost["deuterium"])
    row["seconds"] = max(1, int(cost.get("seconds") or 1))
    row["name"] = str(job.get("name") or "")
    row["label"] = f"{row['name']} {row['to_level']}".strip()
    row["why"] = "research"
    return row


def _levels_of(planet: Planet) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in (planet.buildings or {}).items():
        try:
            out[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    return out


def _refresh_rates(planet: Planet, levels: dict[int, int], sats: int) -> tuple[dict[str, int], dict[str, int]]:
    from backend.bot.game.account.planner import _rates
    from backend.bot.game.calc.production import storage_capacity

    pot, caps = _rates(planet, levels, sats)
    if not any(int(caps.get(key) or 0) for key in _RES):
        caps = {
            "metal": int(storage_capacity(int(levels.get(22, 0)))),
            "crystal": int(storage_capacity(int(levels.get(23, 0)))),
            "deuterium": int(storage_capacity(int(levels.get(24, 0)))),
        }
    return pot, caps


def _mag_candidate(levels: dict[int, int], item_id: int, speed: float) -> dict[str, Any]:
    from_level = int(levels.get(item_id, 0))
    info = upgrade(
        item_id,
        from_level,
        from_level + 1,
        robotics=int(levels.get(14, 0)),
        nanite=int(levels.get(15, 0)),
        speed=float(speed) or 1.0,
    )
    name = str(BUILDINGS.get(item_id, ("", f"Magazyn {item_id}"))[1])
    return {
        "item_id": item_id,
        "kind": "building",
        "from_level": from_level,
        "to_level": from_level + 1,
        "quantity": 1,
        "metal": int(info["metal"]),
        "crystal": int(info["crystal"]),
        "deuterium": int(info["deuterium"]),
        "seconds": max(1, int(info["seconds"])),
        "why": f"magazyn {_STORAGE_NAME[item_id]} — cap < 24 h produkcji",
        "name": name,
    }


def _live_eco_candidate(
    planet: Planet,
    levels: dict[int, int],
    sats: int,
    pending_sats: int,
    caps: dict[str, int],
    rates: dict[str, int],
    unpaid: list[dict[str, Any]],
    unpaid_i: int,
    speed: float,
    now: float,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]]]:
    """Następny krok eko: kolejka gry, potem mag 24 h, potem cel / ROI."""
    if unpaid_i < len(unpaid):
        return dict(unpaid[unpaid_i]), []
    short = storage_hours_short(caps, rates)
    if short:
        return _mag_candidate(levels, int(short[0]), speed), []
    from backend.bot.game.account.planner import _goal_pack, roi_next_pack

    pack = _goal_pack(planet, levels, now)
    if not pack:
        pack = roi_next_pack(planet, levels, sats, pending_sats)
    if not pack:
        return None, []
    sats_rows = [dict(s) for s in pack if str(s.get("kind") or "") == "ship"]
    buildings = [dict(s) for s in pack if str(s.get("kind") or "building") != "ship"]
    if buildings:
        from backend.bot.game.account.eco_energy import eco_step_id, stamp_eco_step

        step = stamp_eco_step(buildings[0])
        sid = eco_step_id(step)
        marked = [stamp_eco_step(dict(sat), for_step=sid) for sat in sats_rows]
        return step, marked
    if sats_rows:
        qty = sum(max(1, _int(s.get("quantity"), 1)) for s in sats_rows)
        sat = dict(sats_rows[0])
        cost = unit_cost(_SAT, qty)
        sat["quantity"] = qty
        sat["metal"] = int(cost["metal"])
        sat["crystal"] = int(cost["crystal"])
        sat["deuterium"] = int(cost["deuterium"])
        sat["kind"] = "ship"
        sat["item_id"] = _SAT
        return sat, []
    return None, []


def simulate_planet_axis(
    planet: Planet,
    moment: float,
    *,
    eco_orders: list[dict[str, Any]] | None = None,
    include_lf: bool = True,
    hub_fed: bool = False,
    include_research: bool | None = None,
) -> dict[str, Any]:
    """
    Przelicz czasy wszystkich kolejek na jednej kupce planety.
    eco_orders=None → żywy plan eko (cel / ROI / mag 24 h).
    eco_orders=lista → ta lista jako kolejka eko (testy / stary caller).
    """
    del hub_fed
    live_eco = eco_orders is None
    eco = [dict(row) for row in (eco_orders or [])]
    # Stare testy osi bez FŻ: zostaw oryginalne czasy przekazanej listy eko.
    if (
        not live_eco
        and (not include_lf or not getattr(planet, "lf_race", None))
        and not (include_research if include_research is not None else _is_research_planet(planet))
    ):
        buildings = [row for row in eco if not _is_ship(row)]
        ships = [row for row in eco if _is_ship(row)]
        return {
            "buildings": buildings,
            "shipyard": ships,
            "lf_buildings": [],
            "lf_research": [],
            "research": [],
            "orders": eco,
            "include_lf": bool(include_lf),
            "include_research": False,
        }
    buildings_in = [row for row in eco if not _is_ship(row)]
    ships_in = [row for row in eco if _is_ship(row)]
    paired = _pair_sats(buildings_in, ships_in) if not live_eco else []
    leftover_ships: list[dict[str, Any]] = []
    if not live_eco:
        used_ids = {id(sat) for group in paired for sat in group}
        for sat in ships_in:
            if id(sat) not in used_ids:
                leftover_ships.append(sat)

    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    caps = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    if not any(caps.values()):
        _, caps = _refresh_rates(planet, _levels_of(planet), int(planet.effective_sats()))
    clock = Clock(stock, _potential(planet), caps, _planet_drops(planet, moment), t=moment)
    view = _LfView(planet)
    levels = _levels_of(planet)
    sats = int(planet.effective_sats())
    pending_sats = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    energy_left = planet.energy_left
    per_sat = _sat_energy_each(planet)
    yard = planet.level(21) if hasattr(planet, "level") else 0
    nanite = planet.level(15) if hasattr(planet, "level") else 0
    speed = float(planet.account.economy_speed) if planet.account else 1.0
    horizon = moment + float(_AXIS_HORIZON_S)
    afford_limit = moment + float(_AFFORD_LIMIT_S)

    building_free = moment
    ship_free = moment
    lf_free = moment
    lf_res_free = moment
    research_free = moment
    pending_sat_energy = 0

    for row in planet.build_queue or []:
        end = float(row.get("end") or 0)
        if end > building_free:
            building_free = end
        item_id = _int(row.get("id"))
        to_level = _int(row.get("to"))
        if item_id and to_level and end > moment:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
            view.buildings[str(item_id)] = levels[item_id]
    live_shipyard = False
    for row in planet.ship_queue or []:
        if float(row.get("end") or 0) > moment:
            live_shipyard = True
            break
    for row in planet.ship_queue or []:
        end = float(row.get("end") or 0)
        if end > ship_free:
            ship_free = end
        if live_shipyard and _int(row.get("id")) == _SAT:
            pending_sat_energy += max(0, _int(row.get("quantity"), 1)) * per_sat
    if planet.lf_building_queue:
        for row in planet.lf_building_queue:
            ready = lf_queue_ready_at(row)
            if ready > lf_free:
                lf_free = ready
        if not lf_queue_idle(planet.lf_building_queue, now=moment):
            lf_free = max(lf_free, moment)
    if getattr(planet, "lf_research_queue", None):
        for row in planet.lf_research_queue or []:
            ready = lf_queue_ready_at(row)
            if ready > lf_res_free:
                lf_res_free = ready
        if not lf_queue_idle(planet.lf_research_queue, now=moment):
            lf_res_free = max(lf_res_free, moment)
    account = planet.account
    research_levels: dict[int, int] = {}
    if account is not None:
        for key, value in (account.researches or {}).items():
            try:
                research_levels[int(key)] = int(value or 0)
            except (TypeError, ValueError):
                continue
        for row in account.research_queue or []:
            end = float(row.get("end") or 0)
            if end > research_free:
                research_free = end
            item_id = _int(row.get("id"))
            to_level = _int(row.get("to"))
            if item_id and to_level:
                research_levels[item_id] = max(int(research_levels.get(item_id) or 0), to_level)

    unpaid = []
    if live_eco and hasattr(planet, "unpaid_build_steps"):
        unpaid = [dict(step) for step in planet.unpaid_build_steps()]
    unpaid_i = 0

    out_buildings: list[dict[str, Any]] = []
    out_ships: list[dict[str, Any]] = []
    out_lf: list[dict[str, Any]] = []
    out_lf_res: list[dict[str, Any]] = []
    out_research: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []

    b_i = 0
    ship_i = 0
    want_lf = bool(include_lf) and bool(planet.lf_race)
    if include_research is None:
        want_research = _is_research_planet(planet)
    else:
        want_research = bool(include_research) and _is_research_planet(planet)

    def apply_due() -> None:
        nonlocal energy_left, pending_sat_energy, sats, pending_sats, nanite, yard
        due = [row for row in active if float(row["complete_at"]) <= clock.t + 1e-6]
        if not due:
            return
        active[:] = [row for row in active if float(row["complete_at"]) > clock.t + 1e-6]
        rates_dirty = False
        for row in due:
            kind = str(row.get("kind") or "")
            if kind == "ship" or _int(row.get("item_id")) == _SAT:
                qty = max(1, _int(row.get("quantity"), 1))
                pending_sat_energy = max(0, pending_sat_energy - qty * per_sat)
                sats += qty
                pending_sats = max(0, pending_sats - qty)
                if energy_left is not None:
                    energy_left = int(energy_left) + qty * per_sat
                    view.energy_left = energy_left
                rates_dirty = True
            elif kind == "lf_building":
                tech_id = _int(row.get("tech_id"))
                to_level = _int(row.get("to_level"))
                view.lf_buildings[str(tech_id)] = to_level
                if building_slot(tech_id) == 1 and to_level > 0:
                    cap = population_capacity(tech_id, to_level)
                    if cap > int(view.lf_population or 0):
                        view.lf_population = cap
                need = _int(row.get("energy"))
                if energy_left is not None and need > 0:
                    energy_left = int(energy_left) - need
                    view.energy_left = energy_left
            elif kind == "lf_research":
                tech_id = _int(row.get("tech_id"))
                to_level = _int(row.get("to_level"))
                for slot in view.lf_technologies.values():
                    if isinstance(slot, dict) and _int(slot.get("tech_id")) == tech_id:
                        slot["level"] = to_level
            elif kind == "research":
                item_id = _int(row.get("item_id"))
                to_level = _int(row.get("to_level"))
                if item_id and to_level:
                    research_levels[item_id] = to_level
            elif _int(row.get("item_id")):
                item_id = _int(row.get("item_id"))
                to_level = _int(row.get("to_level"))
                if item_id and to_level:
                    levels[item_id] = to_level
                    view.buildings[str(item_id)] = to_level
                    if item_id == 15:
                        nanite = to_level
                    if item_id == 21:
                        yard = to_level
                    rates_dirty = True
                need = _int(row.get("energy"))
                if energy_left is not None and need > 0:
                    energy_left = int(energy_left) - need
                    view.energy_left = energy_left
        if rates_dirty:
            pot, new_caps = _refresh_rates(planet, levels, sats)
            clock.set_rates(pot)
            clock.set_caps(new_caps)

    def advance_to(target: float) -> None:
        goal = float(target)
        guard = 0
        while clock.t < goal - 1e-9 and guard < 200_000:
            guard += 1
            dues = [float(row["complete_at"]) for row in active]
            stop = goal
            if dues:
                stop = min(stop, min(dues))
            drop_at = clock.next_drop_at()
            if drop_at is not None:
                stop = min(stop, drop_at)
            if stop <= clock.t + 1e-9:
                clock.tick()
            else:
                clock.advance_to(stop)
            apply_due()

    def afford_at(cost: dict[str, int], earliest: float) -> float | None:
        probe_t = earliest if earliest > clock.t + 1e-9 else clock.t
        probe = clock.clone()
        if probe_t > probe.t:
            probe.advance_to(probe_t)
        return probe.next_afford_at(cost, afford_limit)

    wait_limit_s = _wait_dosyl_s()

    def stock_when_free(free_t: float) -> dict[str, int]:
        probe = clock.clone()
        target = max(float(clock.t), float(free_t))
        if target > probe.t + 1e-9:
            probe.advance_to(target)
        return {key: int(probe.stock[key]) for key in _RES}

    def lack_when_free(cost: dict[str, int], free_t: float) -> dict[str, int]:
        have = stock_when_free(free_t)
        return {key: max(0, int(cost.get(key) or 0) - int(have[key])) for key in _RES}

    def park_decision(cost: dict[str, int], free_t: float) -> tuple[bool, float | None, dict[str, int]]:
        """Parkuj, gdy nie uzbiera sama albo zbieranie od zwolnienia kolejki trwa > limitu."""
        lack = lack_when_free(cost, free_t)
        t_aff = afford_at(cost, max(clock.t, float(free_t)))
        if t_aff is None:
            return True, None, lack
        free_at = max(float(clock.t), float(free_t))
        if float(t_aff) > free_at + wait_limit_s + 1e-6:
            return True, t_aff, lack
        return False, t_aff, lack

    def free_energy() -> int | None:
        if energy_left is None:
            return None
        return int(energy_left) + int(pending_sat_energy)

    def sat_step(qty: int, why: str) -> dict[str, Any]:
        cost = unit_cost(_SAT, qty)
        seconds = unit_time_s(_SAT, qty, shipyard=yard, nanite=nanite, speed=speed or 1.0)
        return {
            "item_id": _SAT,
            "kind": "ship",
            "from_level": 0,
            "to_level": 0,
            "quantity": qty,
            "metal": int(cost["metal"]),
            "crystal": int(cost["crystal"]),
            "deuterium": int(cost["deuterium"]),
            "seconds": int(seconds),
            "why": why,
            "name": "Satelita słoneczny",
            "label": f"Satelita słoneczny ×{qty}",
            "energy": 0,
        }

    def start_sats(qty: int, why: str) -> None:
        nonlocal ship_free, pending_sat_energy, pending_sats
        if qty <= 0 or yard < 1:
            return
        step = sat_step(qty, why)
        cost = _cost_of(step)
        if not _afford(clock, cost):
            return
        clock.drop(cost)
        start_at = max(clock.t, ship_free)
        duration = max(1, _int(step.get("seconds"), 1))
        row = _order_row(step, start_at, duration, moment, queue="shipyard")
        out_ships.append(row)
        active.append(
            {
                "kind": "ship",
                "item_id": _SAT,
                "quantity": qty,
                "complete_at": row["complete_at"],
                "energy": 0,
            }
        )
        ship_free = float(row["complete_at"])
        pending_sat_energy += qty * per_sat
        pending_sats += qty

    def start_building(step: dict[str, Any]) -> None:
        nonlocal building_free
        cost = _cost_of(step)
        clock.drop(cost)
        duration = max(1, _int(step.get("seconds"), 1))
        from backend.bot.game.account.eco_energy import stamp_eco_step

        row = _order_row(stamp_eco_step(step), clock.t, duration, moment, queue="buildings")
        out_buildings.append(row)
        active.append(
            {
                "kind": "building",
                "item_id": _int(step.get("item_id")),
                "to_level": _int(step.get("to_level")),
                "quantity": 1,
                "complete_at": row["complete_at"],
                "energy": _int(step.get("energy")),
            }
        )
        building_free = float(row["complete_at"])

    def start_lf(batch: dict[str, Any]) -> None:
        nonlocal lf_free
        cost = _cost_of(batch)
        clock.drop(cost)
        duration = _lf_batch_seconds(view, batch)
        step = dict(batch)
        step["kind"] = "lf_building"
        step["item_id"] = _int(batch.get("tech_id"))
        step["quantity"] = max(1, _int(batch.get("batch"), 1))
        row = _order_row(step, clock.t, duration, moment, queue="lf_buildings")
        out_lf.append(row)
        active.append(
            {
                "kind": "lf_building",
                "tech_id": _int(batch.get("tech_id")),
                "to_level": _int(batch.get("to_level")),
                "quantity": 1,
                "complete_at": row["complete_at"],
                "energy": _lf_batch_energy(batch),
            }
        )
        lf_free = float(row["complete_at"])
        tech_id = _int(batch.get("tech_id"))
        to_level = _int(batch.get("to_level"))
        if tech_id > 0 and to_level > 0:
            view.lf_buildings[str(tech_id)] = to_level

    def start_lf_research(batch: dict[str, Any]) -> None:
        nonlocal lf_res_free
        cost = _cost_of(batch)
        clock.drop(cost)
        duration = _lf_research_seconds(view, batch)
        step = dict(batch)
        step["kind"] = "lf_research"
        step["item_id"] = _int(batch.get("tech_id"))
        step["quantity"] = max(1, _int(batch.get("batch"), 1))
        row = _order_row(step, clock.t, duration, moment, queue="lf_research")
        out_lf_res.append(row)
        active.append(
            {
                "kind": "lf_research",
                "tech_id": _int(batch.get("tech_id")),
                "to_level": _int(batch.get("to_level")),
                "quantity": 1,
                "complete_at": row["complete_at"],
                "energy": 0,
            }
        )
        lf_res_free = float(row["complete_at"])
        tech_id = _int(batch.get("tech_id"))
        to_level = _int(batch.get("to_level"))
        for slot in view.lf_technologies.values():
            if isinstance(slot, dict) and _int(slot.get("tech_id")) == tech_id:
                slot["level"] = to_level

    def start_research(job: dict[str, Any]) -> None:
        nonlocal research_free
        cost = _cost_of(job)
        clock.drop(cost)
        duration = max(1, _int(job.get("seconds"), 1))
        row = _order_row(job, clock.t, duration, moment, queue="research")
        out_research.append(row)
        active.append(
            {
                "kind": "research",
                "item_id": _int(job.get("item_id")),
                "to_level": _int(job.get("to_level")),
                "quantity": 1,
                "complete_at": row["complete_at"],
                "energy": 0,
            }
        )
        research_free = float(row["complete_at"])
        item_id = _int(job.get("item_id"))
        to_level = _int(job.get("to_level"))
        if item_id and to_level:
            research_levels[item_id] = to_level

    def park_waiting(
        step: dict[str, Any],
        queue: str,
        bucket: list[dict[str, Any]],
        lack: dict[str, int] | None = None,
    ) -> None:
        duration = max(1, _int(step.get("seconds"), 1))
        from backend.bot.game.account.eco_energy import stamp_eco_step

        row = _order_row(
            stamp_eco_step(step),
            None,
            duration,
            moment,
            queue=queue,
            wait_for=_WAIT_DOSYL,
            lack=lack,
        )
        bucket.append(row)

    parked_q = {
        "eco": False,
        "lf_buildings": False,
        "lf_research": False,
        "research": False,
    }

    for _ in range(_GUARD):
        apply_due()

        next_b = None
        next_pair: list[dict[str, Any]] = []
        live_sats: list[dict[str, Any]] = []
        if parked_q["eco"]:
            next_b = None
        elif live_eco:
            if clock.t + 1e-9 >= building_free or not out_buildings:
                cand, live_sats = _live_eco_candidate(
                    planet,
                    levels,
                    sats,
                    pending_sats,
                    dict(clock.caps),
                    dict(clock.rates),
                    unpaid,
                    unpaid_i,
                    speed,
                    clock.t,
                )
                next_b = cand
        else:
            next_b = buildings_in[b_i] if b_i < len(buildings_in) else None
            next_pair = paired[b_i] if next_b is not None and b_i < len(paired) else []

        next_lf = None
        if want_lf and not parked_q["lf_buildings"] and clock.t + 1e-9 >= lf_free:
            next_lf = _next_lf_batch(view, clock)
        next_lf_res = None
        if want_lf and not parked_q["lf_research"] and clock.t + 1e-9 >= lf_res_free:
            next_lf_res = _next_lf_research_batch(view, clock)
        next_res = None
        if (
            want_research
            and not parked_q["research"]
            and account is not None
            and clock.t + 1e-9 >= research_free
        ):
            next_res = _next_research_job(account, research_levels)

        eco_busy = next_b is not None and clock.t + 1e-9 < building_free and not live_eco
        if live_eco and next_b is not None and clock.t + 1e-9 < building_free:
            eco_busy = True
        if next_b is not None and not _is_ship(next_b) and planet.account is not None:
            from backend.bot.game.account.locks import building_blocked_until

            until, _why = building_blocked_until(
                planet.account, planet, _int(next_b.get("item_id")), clock.t
            )
            # Zaślepka „stocznia bez data-end” — nie czekaj w nieskończoność.
            if until < 10**12 and until > clock.t + 1e-9:
                building_free = max(building_free, until)
                eco_busy = True
            elif until >= 10**12:
                next_b = None

        have_any = (
            next_b is not None
            or next_lf is not None
            or next_lf_res is not None
            or next_res is not None
            or (not live_eco and ship_i < len(leftover_ships))
        )
        if not have_any:
            if not active:
                break
            dues = [float(row["complete_at"]) for row in active]
            nxt = min(dues) if dues else None
            if nxt is None or nxt >= afford_limit:
                break
            advance_to(nxt)
            continue

        # Luźne satelity z planu eko — stocznia, gdy wolna i stać najwcześniej.
        if not live_eco and ship_i < len(leftover_ships) and clock.t + 1e-9 >= ship_free:
            loose = leftover_ships[ship_i]
            loose_cost = _cost_of(loose)
            t_ship = afford_at(loose_cost, max(clock.t, ship_free))
            if t_ship is not None:
                if t_ship > clock.t + 1e-9:
                    advance_to(t_ship)
                if _afford(clock, loose_cost) and clock.t + 1e-9 >= ship_free:
                    clock.drop(loose_cost)
                    duration = max(1, _int(loose.get("seconds"), 1))
                    row = _order_row(loose, clock.t, duration, moment, queue="shipyard")
                    out_ships.append(row)
                    qty = max(1, _int(loose.get("quantity"), 1))
                    active.append(
                        {
                            "kind": "ship",
                            "item_id": _SAT,
                            "quantity": qty,
                            "complete_at": row["complete_at"],
                            "energy": 0,
                        }
                    )
                    ship_free = float(row["complete_at"])
                    pending_sat_energy += qty * per_sat
                    ship_i += 1
                    continue

        cands: list[dict[str, Any]] = []

        if next_b is not None and not eco_busy:
            eco_cost = _cost_of(next_b)
            pair_cost = {key: 0 for key in _RES}
            pair_rows = live_sats if live_eco else next_pair
            for sat in pair_rows:
                pair_cost = _add_cost(pair_cost, _cost_of(sat))
            eco_need = _add_cost(eco_cost, pair_cost)
            park_eco, t_eco, lack_eco = park_decision(eco_need, building_free)
            if park_eco:
                from backend.bot.game.account.eco_energy import eco_step_id, stamp_eco_step

                parked_step = stamp_eco_step(next_b)
                park_waiting(parked_step, "buildings", out_buildings, lack_eco)
                sid = eco_step_id(parked_step)
                for sat in pair_rows:
                    park_waiting(
                        stamp_eco_step(dict(sat), for_step=sid),
                        "shipyard",
                        out_ships,
                        lack_eco,
                    )
                parked_q["eco"] = True
            else:
                cands.append(
                    {
                        "queue": "eco",
                        "step": next_b,
                        "need": eco_need,
                        "cost": eco_cost,
                        "pair": pair_rows,
                        "t": t_eco,
                        "free": building_free,
                    }
                )

        if next_lf is not None:
            lf_cost = _cost_of(next_lf)
            lf_energy = _lf_batch_energy(next_lf)
            lf_sat_qty = 0
            have_e = free_energy()
            if have_e is not None and lf_energy > have_e and yard >= 1:
                lf_sat_qty = _sats_for_hole(lf_energy - have_e, per_sat)
            lf_sat_cost = (
                _cost_of(sat_step(lf_sat_qty, "energia_fz")) if lf_sat_qty else {key: 0 for key in _RES}
            )
            lf_need = _add_cost(lf_cost, lf_sat_cost)
            park_lf, t_lf, lack_lf = park_decision(lf_need, lf_free)
            if park_lf:
                park_waiting(next_lf, "lf_buildings", out_lf, lack_lf)
                parked_q["lf_buildings"] = True
            else:
                cands.append(
                    {
                        "queue": "lf_buildings",
                        "step": next_lf,
                        "need": lf_need,
                        "cost": lf_cost,
                        "sat_qty": lf_sat_qty,
                        "t": t_lf,
                        "free": lf_free,
                    }
                )

        if next_lf_res is not None:
            res_cost = _cost_of(next_lf_res)
            park_lr, t_lr, lack_lr = park_decision(res_cost, lf_res_free)
            if park_lr:
                park_waiting(next_lf_res, "lf_research", out_lf_res, lack_lr)
                parked_q["lf_research"] = True
            else:
                cands.append(
                    {
                        "queue": "lf_research",
                        "step": next_lf_res,
                        "need": res_cost,
                        "cost": res_cost,
                        "t": t_lr,
                        "free": lf_res_free,
                    }
                )

        if next_res is not None:
            r_cost = _cost_of(next_res)
            park_r, t_r, lack_r = park_decision(r_cost, research_free)
            if park_r:
                park_waiting(next_res, "research", out_research, lack_r)
                parked_q["research"] = True
            else:
                cands.append(
                    {
                        "queue": "research",
                        "step": next_res,
                        "need": r_cost,
                        "cost": r_cost,
                        "t": t_r,
                        "free": research_free,
                    }
                )

        ready = [c for c in cands if c["t"] is not None]

        if not ready:
            dues = [float(row["complete_at"]) for row in active]
            wait_until = min(dues) if dues else None
            if next_b is not None and not parked_q["eco"]:
                bf = max(clock.t, building_free)
                wait_until = bf if wait_until is None else min(wait_until, bf)
            if next_lf is not None:
                wait_until = lf_free if wait_until is None else min(wait_until, max(clock.t, lf_free))
            if next_lf_res is not None:
                wait_until = (
                    lf_res_free if wait_until is None else min(wait_until, max(clock.t, lf_res_free))
                )
            if next_res is not None:
                wait_until = (
                    research_free if wait_until is None else min(wait_until, max(clock.t, research_free))
                )
            drop_at = clock.next_drop_at()
            if drop_at is not None:
                wait_until = drop_at if wait_until is None else min(wait_until, drop_at)
            # Slot zajęty albo dolot w drodze — poczekaj. Zaparkowana kolejka nie zatrzymuje osi.
            busy_slot = bool(eco_busy) or (
                next_lf is not None and clock.t + 1e-9 < lf_free
            ) or (
                next_lf_res is not None and clock.t + 1e-9 < lf_res_free
            ) or (
                next_res is not None and clock.t + 1e-9 < research_free
            )
            still_open = (
                (want_lf and not parked_q["lf_buildings"])
                or (want_lf and not parked_q["lf_research"])
                or (want_research and not parked_q["research"])
                or (not parked_q["eco"])
            )
            if wait_until is not None and wait_until > clock.t + 1e-9 and (
                drop_at is not None or busy_slot or dues
            ):
                advance_to(wait_until)
                continue
            if still_open and (busy_slot or dues or drop_at is not None):
                if wait_until is not None and wait_until > clock.t + 1e-9:
                    advance_to(wait_until)
                    continue
            # Zostały tylko zaparkowane / puste kolejki.
            if live_eco and not out_buildings:
                cand, _sats = _live_eco_candidate(
                    planet,
                    levels,
                    sats,
                    pending_sats,
                    dict(clock.caps),
                    dict(clock.rates),
                    unpaid,
                    unpaid_i,
                    speed,
                    clock.t,
                )
                if cand is not None and not _is_ship(cand):
                    park_waiting(
                        cand,
                        "buildings",
                        out_buildings,
                        lack_when_free(_cost_of(cand), building_free),
                    )
            break

        ready.sort(key=lambda c: (float(c["t"]), _cost_321(c["need"])))
        winner = ready[0]
        target = float(winner["t"])
        if target > clock.t + 1e-9:
            advance_to(target)

        started = False
        # Po dojściu do t: startuj zwycięzcę, potem innych, na których jeszcze stać.
        ready_now = []
        for cand in ready:
            if float(cand["t"]) <= clock.t + 1e-6 and clock.t + 1e-9 >= float(cand["free"]):
                ready_now.append(cand)
        ready_now.sort(key=lambda c: _cost_321(c["need"]))
        for cand in ready_now:
            if not _afford(clock, cand["need"]):
                continue
            q = str(cand["queue"])
            if q == "eco":
                if clock.t + 1e-9 < building_free:
                    continue
                from backend.bot.game.account.eco_energy import eco_step_id, stamp_eco_step

                eco_sid = eco_step_id(cand.get("step") or {})
                for sat in cand.get("pair") or []:
                    qty = max(1, _int(sat.get("quantity"), 1))
                    if yard >= 1 and clock.t + 1e-9 >= ship_free and _afford(clock, _cost_of(sat)):
                        clock.drop(_cost_of(sat))
                        duration = max(1, _int(sat.get("seconds"), 1))
                        row = _order_row(
                            stamp_eco_step(dict(sat), for_step=eco_sid),
                            clock.t,
                            duration,
                            moment,
                            queue="shipyard",
                        )
                        out_ships.append(row)
                        active.append(
                            {
                                "kind": "ship",
                                "item_id": _SAT,
                                "quantity": qty,
                                "complete_at": row["complete_at"],
                                "energy": 0,
                            }
                        )
                        ship_free = float(row["complete_at"])
                        pending_sat_energy += qty * per_sat
                step = cand["step"]
                if _is_ship(step):
                    if yard >= 1 and clock.t + 1e-9 >= ship_free and _afford(clock, _cost_of(step)):
                        clock.drop(_cost_of(step))
                        duration = max(1, _int(step.get("seconds"), 1))
                        row = _order_row(step, clock.t, duration, moment, queue="shipyard")
                        out_ships.append(row)
                        qty = max(1, _int(step.get("quantity"), 1))
                        active.append(
                            {
                                "kind": "ship",
                                "item_id": _SAT,
                                "quantity": qty,
                                "complete_at": row["complete_at"],
                                "energy": 0,
                            }
                        )
                        ship_free = float(row["complete_at"])
                        pending_sat_energy += qty * per_sat
                        started = True
                elif _afford(clock, cand["cost"]):
                    start_building(stamp_eco_step(step))
                    started = True
                if started:
                    if live_eco:
                        if unpaid_i < len(unpaid):
                            unpaid_i += 1
                    else:
                        b_i += 1
            elif q == "lf_buildings":
                if clock.t + 1e-9 < lf_free:
                    continue
                sat_qty = int(cand.get("sat_qty") or 0)
                if sat_qty and yard >= 1:
                    sat_cost = _cost_of(sat_step(sat_qty, "energia_fz"))
                    if _afford(clock, _add_cost(sat_cost, cand["cost"])):
                        if clock.t + 1e-9 >= ship_free:
                            start_sats(sat_qty, "energia_fz")
                if _afford(clock, cand["cost"]):
                    start_lf(cand["step"])
                    started = True
            elif q == "lf_research":
                if clock.t + 1e-9 < lf_res_free:
                    continue
                if _afford(clock, cand["cost"]):
                    start_lf_research(cand["step"])
                    started = True
            elif q == "research":
                if clock.t + 1e-9 < research_free:
                    continue
                if _afford(clock, cand["cost"]):
                    start_research(cand["step"])
                    started = True
            if started:
                # Jeden start na obrót pętli — kolejka wystawia następnego kandydata.
                break

        if not started:
            dues = [float(row["complete_at"]) for row in active]
            nxt = min(dues) if dues else None
            frees = []
            if next_b is not None:
                frees.append(building_free)
            if next_lf is not None:
                frees.append(lf_free)
            if next_lf_res is not None:
                frees.append(lf_res_free)
            if next_res is not None:
                frees.append(research_free)
            if frees:
                nxt_free = min(frees)
                nxt = nxt_free if nxt is None else min(nxt, nxt_free)
            if nxt is None or nxt <= clock.t + 1e-9:
                clock.tick()
                apply_due()
            else:
                advance_to(nxt)

        # Poza horyzontem wykresu: zostaw już policzone starty, nie dokładaj w nieskończoność.
        if clock.t >= horizon - 1e-9:
            if live_eco and not out_buildings:
                cand, _s = _live_eco_candidate(
                    planet,
                    levels,
                    sats,
                    pending_sats,
                    dict(clock.caps),
                    dict(clock.rates),
                    unpaid,
                    unpaid_i,
                    speed,
                    clock.t,
                )
                if cand is not None and not _is_ship(cand):
                    park_one, t_one, lack_one = park_decision(_cost_of(cand), building_free)
                    if park_one:
                        park_waiting(cand, "buildings", out_buildings, lack_one)
                    else:
                        duration = max(1, _int(cand.get("seconds"), 1))
                        out_buildings.append(
                            _order_row(cand, t_one, duration, moment, queue="buildings")
                        )
            break

    # Gdy pętla skończyła bez żadnego budynku — dopisz pierwszy krok eko.
    if live_eco and not out_buildings:
        cand, _s = _live_eco_candidate(
            planet,
            levels,
            sats,
            pending_sats,
            dict(clock.caps),
            dict(clock.rates),
            unpaid,
            unpaid_i,
            speed,
            clock.t,
        )
        if cand is not None and not _is_ship(cand):
            park_one, t_one, lack_one = park_decision(_cost_of(cand), building_free)
            if park_one:
                park_waiting(cand, "buildings", out_buildings, lack_one)
            else:
                duration = max(1, _int(cand.get("seconds"), 1))
                out_buildings.append(_order_row(cand, t_one, duration, moment, queue="buildings"))

    orders = list(out_buildings) + list(out_ships)
    orders.sort(
        key=lambda row: (
            float(row["start_at"]) if row.get("start_at") is not None else 1e18,
            0 if not _is_ship(row) else 1,
        )
    )
    return {
        "buildings": out_buildings,
        "shipyard": out_ships,
        "lf_buildings": out_lf,
        "lf_research": out_lf_res,
        "research": out_research,
        "orders": orders,
        "include_lf": bool(include_lf),
        "include_research": bool(want_research),
    }
