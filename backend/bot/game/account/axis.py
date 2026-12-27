"""
Wspólna oś planety: budynki, stocznia i FŻ na jednej kupce.

W każdym kroku: t_eco vs t_lf. Startuje ten, kto pierwszy uzbiera surowce.
Remis: oba naraz gdy stać na sumę; inaczej zwykły budynek.
Brak energii → Satelita słoneczny ×N w stoczni tuż przed krokiem.
"""

from __future__ import annotations

import math
from typing import Any

from backend.bot.game.account.model import Planet
from backend.bot.game.account.timeline import _OPEN_HORIZON_S, _RES, _planet_drops, _potential
from backend.bot.game.calc.costs import unit_cost, unit_time_s
from backend.bot.game.calc.production import energy_production_factor, satellite_energy
from backend.bot.game.calc.sim import Clock
from backend.bot.data.lifeforms import building_slot, population_capacity
from backend.bot.game.lifeforms.planner import (
    energy_need,
    lf_queue_idle,
    lf_queue_ready_at,
    next_lf_build,
    pick_lf_batch,
)

_GUARD = 4000
_SAT = 212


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


def _is_ship(row: dict[str, Any]) -> bool:
    kind = str(row.get("kind") or "")
    return kind == "ship" or _int(row.get("item_id")) == _SAT


class _LfView:
    """Kopia stanu FŻ na czas symulacji — nie ruszamy żywej planety."""

    def __init__(self, planet: Planet) -> None:
        self.id = planet.id
        self.account = planet.account
        self.buildings = planet.buildings
        self.lf_race = planet.lf_race
        self.lf_buildings = dict(planet.lf_buildings or {})
        self.lf_population = int(planet.lf_population or 0)
        self.lf_technologies = planet.lf_technologies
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

    def level(self, item_id: int) -> int:
        if hasattr(self.buildings, "get"):
            raw = self.buildings.get(str(item_id), self.buildings.get(item_id, 0))
            return max(0, _int(raw))
        return 0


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


def _lf_batch_energy(batch: dict[str, Any]) -> int:
    tech_id = _int(batch.get("tech_id"))
    have = _int(batch.get("from_level"))
    n = max(1, _int(batch.get("batch"), 1))
    total = 0
    for lvl in range(have + 1, have + n + 1):
        total += energy_need(tech_id, lvl)
    return total


def _order_row(
    step: dict[str, Any],
    start_at: float,
    duration: int,
    moment: float,
    *,
    queue: str,
) -> dict[str, Any]:
    complete_at = start_at + duration
    row = dict(step)
    row["seconds"] = int(duration)
    row["start_at"] = float(start_at)
    row["complete_at"] = float(complete_at)
    row["start_h"] = round((start_at - moment) / 3600.0, 6)
    row["complete_h"] = round((complete_at - moment) / 3600.0, 6)
    row["queue"] = queue
    return row


def _pair_sats(
    buildings: list[dict[str, Any]],
    ships: list[dict[str, Any]],
) -> list[list[dict[str, Any]]]:
    """Satelity z oryginalnego planu przyklejone do budynku o tym samym starcie."""
    unused = list(ships)
    paired: list[list[dict[str, Any]]] = []
    for building in buildings:
        start = float(building.get("start_at") or 0)
        group: list[dict[str, Any]] = []
        keep: list[dict[str, Any]] = []
        for sat in unused:
            if abs(float(sat.get("start_at") or 0) - start) <= 2.0:
                group.append(sat)
            else:
                keep.append(sat)
        unused = keep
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


def simulate_planet_axis(
    planet: Planet,
    moment: float,
    *,
    eco_orders: list[dict[str, Any]] | None = None,
    include_lf: bool = True,
    hub_fed: bool = False,
) -> dict[str, Any]:
    """
    Przelicz czasy eko z uwzględnieniem FŻ.
    Zwraca buildings / shipyard / lf_buildings / orders (eko + saty).
    """
    del hub_fed
    eco = [dict(row) for row in (eco_orders or [])]
    # Bez FŻ zostaw oryginalne czasy eko — stare testy osi bez zmian.
    if not include_lf or not getattr(planet, "lf_race", None):
        buildings = [row for row in eco if not _is_ship(row)]
        ships = [row for row in eco if _is_ship(row)]
        return {
            "buildings": buildings,
            "shipyard": ships,
            "lf_buildings": [],
            "orders": eco,
            "include_lf": bool(include_lf),
        }
    buildings_in = [row for row in eco if not _is_ship(row)]
    ships_in = [row for row in eco if _is_ship(row)]
    paired = _pair_sats(buildings_in, ships_in)
    leftover_ships = []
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
    clock = Clock(stock, _potential(planet), caps, _planet_drops(planet, moment), t=moment)
    view = _LfView(planet)
    energy_left = planet.energy_left
    per_sat = _sat_energy_each(planet)
    yard = planet.level(21) if hasattr(planet, "level") else 0
    nanite = planet.level(15) if hasattr(planet, "level") else 0
    speed = float(planet.account.economy_speed) if planet.account else 1.0
    horizon = moment + float(_OPEN_HORIZON_S)

    building_free = moment
    ship_free = moment
    lf_free = moment
    pending_sat_energy = 0

    for row in planet.build_queue or []:
        end = float(row.get("end") or 0)
        if end > building_free:
            building_free = end
    live_shipyard = False
    for row in planet.ship_queue or []:
        if float(row.get("end") or 0) > moment:
            live_shipyard = True
            break
    for row in planet.ship_queue or []:
        end = float(row.get("end") or 0)
        if end > ship_free:
            ship_free = end
        # end=0 bez żywego timera = stary wpis po skanie; nie dopisuj energii.
        if live_shipyard and _int(row.get("id")) == _SAT:
            pending_sat_energy += max(0, _int(row.get("quantity"), 1)) * per_sat
    if planet.lf_building_queue:
        for row in planet.lf_building_queue:
            ready = lf_queue_ready_at(row)
            if ready > lf_free:
                lf_free = ready
        if not lf_queue_idle(planet.lf_building_queue, now=moment):
            lf_free = max(lf_free, moment)

    out_buildings: list[dict[str, Any]] = []
    out_ships: list[dict[str, Any]] = []
    out_lf: list[dict[str, Any]] = []
    active: list[dict[str, Any]] = []

    b_i = 0
    ship_i = 0

    def apply_due() -> None:
        nonlocal energy_left, pending_sat_energy
        due = [row for row in active if float(row["complete_at"]) <= clock.t + 1e-6]
        if not due:
            return
        active[:] = [row for row in active if float(row["complete_at"]) > clock.t + 1e-6]
        for row in due:
            kind = str(row.get("kind") or "")
            if kind == "ship" or _int(row.get("item_id")) == _SAT:
                qty = max(1, _int(row.get("quantity"), 1))
                pending_sat_energy = max(0, pending_sat_energy - qty * per_sat)
                if energy_left is not None:
                    energy_left = int(energy_left) + qty * per_sat
                    view.energy_left = energy_left
            elif kind == "lf_building":
                tech_id = _int(row.get("tech_id"))
                to_level = _int(row.get("to_level"))
                view.lf_buildings[str(tech_id)] = to_level
                # Slot 01 po ukończeniu podnosi populację — T2 nie czeka na skan.
                if building_slot(tech_id) == 1 and to_level > 0:
                    cap = population_capacity(tech_id, to_level)
                    if cap > int(view.lf_population or 0):
                        view.lf_population = cap
                need = _int(row.get("energy"))
                if energy_left is not None and need > 0:
                    energy_left = int(energy_left) - need
                    view.energy_left = energy_left
            elif _int(row.get("item_id")):
                need = _int(row.get("energy"))
                if energy_left is not None and need > 0:
                    energy_left = int(energy_left) - need
                    view.energy_left = energy_left

    def advance_to(target: float) -> None:
        goal = min(float(target), horizon)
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
        if earliest > clock.t + 1e-9:
            probe_t = earliest
        else:
            probe_t = clock.t
        probe = clock.clone()
        if probe_t > probe.t:
            probe.advance_to(probe_t)
        return probe.next_afford_at(cost, horizon)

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
        nonlocal ship_free, pending_sat_energy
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

    def start_building(step: dict[str, Any]) -> None:
        nonlocal building_free
        cost = _cost_of(step)
        clock.drop(cost)
        duration = max(1, _int(step.get("seconds"), 1))
        row = _order_row(step, clock.t, duration, moment, queue="buildings")
        out_buildings.append(row)
        active.append(
            {
                "kind": "building",
                "item_id": _int(step.get("item_id")),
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
        # Planer czyta poziom z view — bez tego następna pętla znów weźmie ten sam from→to.
        tech_id = _int(batch.get("tech_id"))
        to_level = _int(batch.get("to_level"))
        if tech_id > 0 and to_level > 0:
            view.lf_buildings[str(tech_id)] = to_level

    want_lf = bool(include_lf) and bool(planet.lf_race)

    for _ in range(_GUARD):
        if clock.t >= horizon - 1e-9:
            break
        apply_due()

        next_b = buildings_in[b_i] if b_i < len(buildings_in) else None
        next_pair = paired[b_i] if next_b is not None and b_i < len(paired) else []
        next_lf = _next_lf_batch(view, clock) if want_lf else None

        if next_b is None and next_lf is None and ship_i >= len(leftover_ships):
            if not active:
                break

        eco_cost = _cost_of(next_b) if next_b is not None else {key: 0 for key in _RES}
        pair_cost = {key: 0 for key in _RES}
        for sat in next_pair:
            pair_cost = _add_cost(pair_cost, _cost_of(sat))
        eco_need = _add_cost(eco_cost, pair_cost)

        lf_cost = _cost_of(next_lf) if next_lf is not None else {key: 0 for key in _RES}
        lf_energy = _lf_batch_energy(next_lf) if next_lf is not None else 0
        lf_sat_qty = 0
        have_e = free_energy()
        if next_lf is not None and have_e is not None and lf_energy > have_e and yard >= 1:
            lf_sat_qty = _sats_for_hole(lf_energy - have_e, per_sat)
        lf_sat_cost = _cost_of(sat_step(lf_sat_qty, "energia_fz")) if lf_sat_qty else {key: 0 for key in _RES}
        lf_need = _add_cost(lf_cost, lf_sat_cost)

        t_eco = None
        if next_b is not None:
            t_eco = afford_at(eco_need, max(clock.t, building_free))
        t_lf = None
        if next_lf is not None:
            t_lf = afford_at(lf_need, max(clock.t, lf_free))

        # Luźne satelity z planu eko (bez pary) — stocznia, gdy wolna.
        if ship_i < len(leftover_ships) and clock.t + 1e-9 >= ship_free:
            loose = leftover_ships[ship_i]
            loose_cost = _cost_of(loose)
            t_ship = afford_at(loose_cost, max(clock.t, ship_free))
            if t_ship is not None and (t_eco is None or t_ship <= t_eco + 1e-9) and (
                t_lf is None or t_ship <= t_lf + 1e-9
            ):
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

        pick_eco = False
        pick_lf = False
        both = False
        if t_eco is None and t_lf is None:
            wait_until = None
            if next_b is not None:
                wait_until = max(clock.t, building_free)
            if next_lf is not None:
                lf_ready = max(clock.t, lf_free)
                wait_until = lf_ready if wait_until is None else min(wait_until, lf_ready)
            dues = [float(row["complete_at"]) for row in active]
            if dues:
                due = min(dues)
                wait_until = due if wait_until is None else min(wait_until, due)
            if wait_until is None or wait_until >= horizon - 1e-9:
                break
            if wait_until > clock.t + 1e-9:
                advance_to(wait_until)
                continue
            break
        elif t_eco is None:
            pick_lf = True
        elif t_lf is None:
            pick_eco = True
        elif t_lf + 1e-6 < t_eco:
            pick_lf = True
        elif t_eco + 1e-6 < t_lf:
            pick_eco = True
        else:
            # Remis: oba gdy stać na sumę; inaczej zwykły budynek.
            total = _add_cost(eco_need, lf_need)
            probe_t = max(clock.t, t_eco)
            probe = clock.clone()
            if probe_t > probe.t:
                probe.advance_to(probe_t)
            if _afford(probe, total) and building_free <= probe_t + 1e-6 and lf_free <= probe_t + 1e-6:
                both = True
            else:
                pick_eco = True

        target = t_eco if pick_eco or both else t_lf
        if both:
            target = max(t_eco or clock.t, t_lf or clock.t)
        if target is None:
            break
        if target > clock.t + 1e-9:
            advance_to(target)

        if both or pick_eco:
            if next_b is None:
                pick_eco = False
                both = False
            elif clock.t + 1e-9 < building_free:
                advance_to(building_free)
            elif not _afford(clock, eco_need if not both else eco_need):
                continue

        if both or pick_lf:
            if next_lf is None:
                pick_lf = False
                both = False
            elif clock.t + 1e-9 < lf_free:
                if not pick_eco:
                    advance_to(lf_free)
            elif not both and not _afford(clock, lf_need):
                continue

        started = False
        if (both or pick_eco) and next_b is not None and clock.t + 1e-9 >= building_free:
            if both:
                total = _add_cost(eco_need, lf_need)
                if not _afford(clock, total):
                    both = False
                    pick_eco = True
                    pick_lf = False
            if _afford(clock, eco_need):
                for sat in next_pair:
                    qty = max(1, _int(sat.get("quantity"), 1))
                    if yard >= 1 and clock.t + 1e-9 >= ship_free and _afford(clock, _cost_of(sat)):
                        clock.drop(_cost_of(sat))
                        duration = max(1, _int(sat.get("seconds"), 1))
                        row = _order_row(sat, clock.t, duration, moment, queue="shipyard")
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
                if _afford(clock, eco_cost):
                    start_building(next_b)
                    b_i += 1
                    started = True

        if (both or pick_lf) and next_lf is not None and clock.t + 1e-9 >= lf_free:
            # Po czekaniu na lf_free poprzednia paczka już wbiła poziom — weź świeży krok.
            fresh_lf = _next_lf_batch(view, clock) if want_lf else None
            if fresh_lf is None:
                next_lf = None
            elif (
                _int(fresh_lf.get("tech_id")) != _int(next_lf.get("tech_id"))
                or _int(fresh_lf.get("from_level")) != _int(next_lf.get("from_level"))
                or _int(fresh_lf.get("to_level")) != _int(next_lf.get("to_level"))
            ):
                next_lf = fresh_lf
                lf_cost = _cost_of(next_lf)
                lf_energy = _lf_batch_energy(next_lf)
                lf_sat_qty = 0
                have_e = free_energy()
                if have_e is not None and lf_energy > have_e and yard >= 1:
                    lf_sat_qty = _sats_for_hole(lf_energy - have_e, per_sat)
            if next_lf is not None:
                if lf_sat_qty and yard >= 1:
                    sat_cost = _cost_of(sat_step(lf_sat_qty, "energia_fz"))
                    if _afford(clock, _add_cost(sat_cost, lf_cost)):
                        if clock.t + 1e-9 >= ship_free:
                            start_sats(lf_sat_qty, "energia_fz")
                if _afford(clock, lf_cost):
                    start_lf(next_lf)
                    started = True

        if not started:
            # Nic nie ruszyło — przesuń do najbliższego complete / końca kolejki.
            dues = [float(row["complete_at"]) for row in active]
            nxt = min(dues) if dues else None
            if next_b is not None:
                nxt = building_free if nxt is None else min(nxt, building_free)
            if next_lf is not None:
                nxt = lf_free if nxt is None else min(nxt, lf_free)
            if nxt is None or nxt <= clock.t + 1e-9:
                clock.tick()
                apply_due()
                if clock.t >= horizon - 1e-9:
                    break
                # Uniknij pętli w miejscu, gdy nigdy nie stać.
                if t_eco is None and t_lf is None:
                    break
            else:
                advance_to(nxt)

    orders = list(out_buildings) + list(out_ships)
    orders.sort(key=lambda row: (float(row.get("start_at") or 0), 0 if not _is_ship(row) else 1))
    return {
        "buildings": out_buildings,
        "shipyard": out_ships,
        "lf_buildings": out_lf,
        "orders": orders,
        "include_lf": bool(include_lf),
    }
