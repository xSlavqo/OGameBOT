"""
Planer osi: skok zegara + ROI + warunki mag.

ROI: eko do 3:2:1 + energia. 24 h sufit gdy ≥5 budynków, inaczej dłużej.
Slot 1 z gry już opłacony. Sloty 2–5 płacą w sekundzie startu.
"""

from __future__ import annotations

from typing import Any

from backend.bot.game.account.model import Planet
from backend.bot.game.account.conditions import (
    first_insert,
    mag_why,
    seconds_to_fill_cap,
)
from backend.bot.game.account.locks import (
    building_blocked_until,
    research_busy_until,
    shipyard_blocked_until,
    shipyard_busy_until,
)
from backend.bot.game.account.timeline import _OPEN_HORIZON_S, _RES, _planet_drops, _potential
from backend.bot.game.calc.costs import unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.production import storage_upgrade_caps
from backend.bot.game.calc.data import BUILDINGS, UNITS
from backend.bot.game.calc.roi import (
    _STORAGE_HOURS,
    _overflow_res_in_window,
    _wait_to_afford_s,
    best_scheme,
    clamp_nanite_eco_min_m,
    storage_hours_short,
)
from backend.bot.game.calc.sim import Clock

_STORAGE = {"metal": 22, "crystal": 23, "deuterium": 24}
_STORAGE_NAME = {22: "metalu", 23: "kryształu", 24: "deuteru"}
# Przy dosyle z huba nie licz wielodniowego zbierania z kopalń — hub dowiezie.
_HUB_WAIT_CAP_S = 2 * 3600.0
_GUARD = 400
# Hamulec pętli pakietów — anty-hang (oś może wyjść poza 24 h, aż min. 5 budynków).
_PACK_GUARD = 5000
_MIN_BUILDINGS = 5


def _nanite_eco_min_m() -> int:
    from backend.bot.core.state.settings import settings

    return clamp_nanite_eco_min_m(settings.roi_nanite_eco_min_m)


def _eco_roi_max_days() -> int:
    from backend.bot.core.state.settings import settings
    from backend.bot.game.calc.roi import clamp_eco_roi_max_days

    return clamp_eco_roi_max_days(settings.eco_roi_max_days)


def _levels(planet: Planet) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in planet.buildings.items():
        try:
            out[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    return out


def _rates(planet: Planet, levels: dict[int, int], sats: int) -> tuple[dict[str, int], dict[str, int]]:
    """Tempo i cap z wirtualnych poziomów (po complete)."""
    saved_buildings = dict(planet.buildings)
    saved_ships = dict(planet.ships)
    planet.buildings._mute = True
    try:
        planet.buildings.clear()
        for key, value in levels.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = {**saved_ships, "212": int(sats)}
        planet.buildings._mute = False
        planet.recalc()
        pot = {
            "metal": int((planet.hourly or {}).get("metal") or 0),
            "crystal": int((planet.hourly or {}).get("crystal") or 0),
            "deuterium": int((planet.hourly or {}).get("deuterium") or 0),
        }
        storage = planet.storage_caps(levels, real_levels=saved_buildings)
    finally:
        planet.buildings._mute = True
        planet.buildings.clear()
        for key, value in saved_buildings.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = saved_ships
        planet.buildings._mute = False
        planet.recalc()
    return pot, storage


def _roi_kw(planet: Planet) -> dict[str, Any]:
    account = planet.account
    return dict(
        speed=float(account.economy_speed),
        tmax=int(planet.temperature_max or 0),
        slot=int(planet.position),
        plasma=account.research(122),
        energy_tech=account.research(113),
        crawlers=int(planet.ships.get("217") or planet.ships.get(217) or 0),
        geologist=account.officer("geologist"),
        staff=account.commanding_staff,
        collector=account.player_class == "collector",
        engineer=account.officer("engineer"),
        alliance_merchant=account.alliance_trader,
        item_boosts=(
            float(planet.item_boost.get("metal") or 0),
            float(planet.item_boost.get("crystal") or 0),
            float(planet.item_boost.get("deuterium") or 0),
        ),
        lifeform=(
            float(planet.lifeform.get("metal") or 0),
            float(planet.lifeform.get("crystal") or 0),
            float(planet.lifeform.get("deuterium") or 0),
        ),
        computer_tech=account.research(108),
        nanite_eco_min_m=_nanite_eco_min_m(),
        eco_roi_max_days=_eco_roi_max_days(),
        # Pełny pierwszy pakiet (energia + kopalnia); nie ucinamy limitem 1.
        limit=10,
    )


def _goal_pack(planet: Planet, levels: dict[int, int], now: float | None = None) -> list[dict[str, Any]]:
    """Następny +1 z listy celów (kolejność = priorytet). Magazyn dokłada _plan_pack."""
    from backend.bot.game.account.build_goals import prune_done

    prune_done(planet)
    speed = float(planet.account.economy_speed) if planet.account else 1.0
    robotics = int(levels.get(14, 0))
    nanite = int(levels.get(15, 0))
    moment = float(now) if now is not None else 0.0
    account = planet.account
    for goal in planet.build_goals or []:
        item_id = int(goal.get("id") or 0)
        want = int(goal.get("to") or 0)
        have = int(levels.get(item_id, 0))
        if not item_id or have >= want:
            continue
        # Lab (31) przy trwającym badaniu: przeskocz, planeta bierze kolejny cel / ROI.
        if item_id == 31 and account is not None and moment > 0:
            if research_busy_until(account, moment) > moment:
                continue
        from_level = have
        to_level = from_level + 1
        info = upgrade(
            item_id,
            from_level,
            to_level,
            robotics=robotics,
            nanite=nanite,
            speed=float(speed) or 1.0,
        )
        name = str(goal.get("name") or "")
        if not name and item_id in BUILDINGS:
            name = str(BUILDINGS[item_id][1])
        return [
            {
                "item_id": item_id,
                "kind": "building",
                "from_level": from_level,
                "to_level": to_level,
                "quantity": 1,
                "metal": int(info["metal"]),
                "crystal": int(info["crystal"]),
                "deuterium": int(info["deuterium"]),
                "seconds": max(1, int(info["seconds"])),
                "why": "cel",
                "name": name,
            }
        ]
    return []


def roi_next_pack(planet: Planet, levels: dict[int, int], sats: int, pending_sats: int) -> list[dict[str, Any]]:
    """Jeden pakiet ROI: eko + źródło energii, jeśli pakiet tak każe."""
    buildings = {str(k): int(v) for k, v in levels.items()}
    scheme = best_scheme(buildings, sats=int(sats) + int(pending_sats), **_roi_kw(planet))
    upgrades = scheme.get("upgrades") or []
    if upgrades:
        return [dict(step) for step in (upgrades[0].get("steps") or [])]
    return [dict(step) for step in (scheme.get("steps") or [])]


def _cost(step: dict[str, Any]) -> dict[str, int]:
    return {key: int(step.get(key) or 0) for key in _RES}


def _afford(clock: Clock, cost: dict[str, int]) -> bool:
    return all(int(clock.stock[key]) >= int(cost[key]) for key in _RES)


def _sum_cost(steps: list[dict[str, Any]]) -> dict[str, int]:
    out = {key: 0 for key in _RES}
    for step in steps:
        for key in _RES:
            out[key] += int(step.get(key) or 0)
    return out


def _duration(step: dict[str, Any], levels: dict[int, int], speed: float) -> int:
    kind = str(step.get("kind") or "building")
    item_id = int(step.get("item_id") or 0)
    robotics = int(levels.get(14, 0))
    nanite = int(levels.get(15, 0))
    if kind == "ship" or item_id in UNITS:
        qty = max(1, int(step.get("quantity") or 1))
        return max(
            1,
            int(
                unit_time_s(
                    item_id,
                    qty,
                    shipyard=int(levels.get(21, 0)),
                    nanite=nanite,
                    speed=float(speed) or 1.0,
                )
            ),
        )
    from_level = int(step.get("from_level") or levels.get(item_id, 0))
    to_level = int(step.get("to_level") or from_level + 1)
    if to_level <= from_level:
        to_level = from_level + 1
    info = upgrade(
        item_id,
        from_level,
        to_level,
        robotics=robotics,
        nanite=nanite,
        speed=float(speed) or 1.0,
    )
    return max(1, int(info["seconds"]))


def _mag_step(levels: dict[int, int], item_id: int, speed: float, why: str) -> dict[str, Any]:
    from_level = int(levels.get(item_id, 0))
    info = upgrade(
        item_id,
        from_level,
        from_level + 1,
        robotics=int(levels.get(14, 0)),
        nanite=int(levels.get(15, 0)),
        speed=float(speed) or 1.0,
    )
    row = {
        "item_id": item_id,
        "kind": "building",
        "from_level": from_level,
        "to_level": from_level + 1,
        "quantity": 1,
        "metal": int(info["metal"]),
        "crystal": int(info["crystal"]),
        "deuterium": int(info["deuterium"]),
        "seconds": max(1, int(info["seconds"])),
        "why": why,
    }
    if "capacity_from" in info:
        row["capacity_from"] = int(info["capacity_from"])
        row["capacity_to"] = int(info["capacity_to"])
    return row


def _order(
    step: dict[str, Any],
    start_at: float,
    duration: int,
    earliest: float,
    *,
    moment: float,
    wait_for: str | None = None,
) -> dict[str, Any]:
    complete_at = start_at + duration
    if wait_for and start_at <= earliest + 30:
        wait_for = None
    row = {
        "item_id": int(step.get("item_id") or 0),
        "kind": str(step.get("kind") or "building"),
        "from_level": int(step.get("from_level") or 0),
        "to_level": int(step.get("to_level") or 0),
        "quantity": int(step.get("quantity") or 1),
        "metal": int(step.get("metal") or 0),
        "crystal": int(step.get("crystal") or 0),
        "deuterium": int(step.get("deuterium") or 0),
        "seconds": int(duration),
        "start_at": start_at,
        "complete_at": complete_at,
        "start_h": round((start_at - moment) / 3600.0, 6),
        "complete_h": round((complete_at - moment) / 3600.0, 6),
        "why": str(step.get("why") or ""),
        "queued": str(step.get("why") or "") == "queue_plan",
        "idle_from": float(earliest),
        "idle_to": float(start_at),
        "wait_for": wait_for,
        "name": str(step.get("name") or ""),
    }
    caps = storage_upgrade_caps(
        int(row["item_id"]),
        int(row["from_level"]),
        int(row["to_level"]),
    )
    if caps:
        row.update(caps)
    return row


def _is_plan_building(row: dict[str, Any]) -> bool:
    if str(row.get("kind") or "building") == "ship":
        return False
    if int(row.get("item_id") or 0) == 212:
        return False
    return True


def _building_n(sim: "_Sim") -> int:
    n = sum(1 for row in sim.orders if _is_plan_building(row))
    now = sim.moment
    for i, row in enumerate(sim.planet.build_queue or []):
        paid = (
            sim.planet.row_is_paid(row, i, now)
            if hasattr(sim.planet, "row_is_paid")
            else bool(row.get("paid"))
        )
        if not paid:
            continue
        if float(row.get("end") or 0) > now:
            n += 1
    return n


def _past_ceiling(sim: "_Sim") -> bool:
    if _building_n(sim) < _MIN_BUILDINGS:
        return False
    return sim.clock.t >= sim.ceiling - 1e-9


class _Sim:
    """Zegar + poziomy + aktywne budowy na osi."""

    def __init__(self, planet: Planet, moment: float) -> None:
        self.planet = planet
        self.moment = moment
        self.ceiling = moment + float(_OPEN_HORIZON_S)
        self.horizon = self.ceiling
        self.speed = float(planet.account.economy_speed) or 1.0
        self.levels = _levels(planet)
        self.sats = int(planet.effective_sats())
        self.pending_sats = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
        self.building_free = moment
        self.ship_free = moment
        self.unlimited = False
        pot = _potential(planet)
        caps = {
            "metal": int(planet.storage.get("metal") or 0),
            "crystal": int(planet.storage.get("crystal") or 0),
            "deuterium": int(planet.storage.get("deuterium") or 0),
        }
        if not any(caps.values()):
            _, caps = _rates(planet, self.levels, self.sats)
        stock = {
            "metal": int(planet.metal),
            "crystal": int(planet.crystal),
            "deuterium": int(planet.deuterium),
        }
        self.fleet_over_cap = {
            key for key in _RES if int(caps.get(key) or 0) > 0 and int(stock.get(key) or 0) > int(caps.get(key) or 0)
        }
        self.hub_fed = False
        drops = _planet_drops(planet, moment)
        self.clock = Clock(stock, pot, caps, drops, t=moment)
        self.active: list[dict[str, Any]] = []
        self.orders: list[dict[str, Any]] = []

    def refresh(self) -> None:
        pot, caps = _rates(self.planet, self.levels, self.sats)
        self.clock.set_rates(pot)
        self.clock.set_caps(caps)

    def apply_due(self) -> None:
        due = [row for row in self.active if float(row["complete_at"]) <= self.clock.t + 1e-6]
        if not due:
            return
        self.active = [row for row in self.active if float(row["complete_at"]) > self.clock.t + 1e-6]
        for row in due:
            if str(row.get("kind") or "") == "ship":
                qty = max(1, int(row.get("quantity") or 1))
                self.sats += qty
                if int(row.get("item_id") or 0) == 212:
                    self.pending_sats = max(0, self.pending_sats - qty)
            else:
                self.levels[int(row["item_id"])] = int(row["to_level"])
        self.refresh()

    def tick(self) -> None:
        if _past_ceiling(self):
            return
        self.clock.tick()
        self.apply_due()

    def tick_until(self, target: float) -> None:
        limit = float(target)
        if _building_n(self) >= _MIN_BUILDINGS:
            limit = min(limit, self.ceiling)
        guard = 0
        while self.clock.t < limit - 1e-9 and guard < 2_000_000:
            guard += 1
            dues = [float(row["complete_at"]) for row in self.active]
            stop = limit
            if dues:
                stop = min(stop, min(dues))
            drop_at = self.clock.next_drop_at()
            if drop_at is not None:
                stop = min(stop, drop_at)
            cap_s = self.clock.seconds_to_cap()
            if cap_s is not None:
                stop = min(stop, self.clock.t + cap_s)
            if stop <= self.clock.t + 1.0 + 1e-9:
                self.clock.tick()
                self.apply_due()
                continue
            self.clock.advance_to(stop)
            self.apply_due()


def _sim_active_until(sim: _Sim, ids: tuple[int, ...], *, ship: bool) -> float:
    """Koniec aktywnego wpisu z symulacji (kolejka żywa + kroki już naniesione na oś)."""
    until = sim.clock.t
    for row in sim.active:
        item_id = int(row.get("item_id") or 0)
        kind = str(row.get("kind") or "building")
        is_ship = kind == "ship" or item_id == 212
        if ship != is_ship:
            continue
        if ids and item_id not in ids:
            continue
        end = float(row.get("complete_at") or 0)
        if end > until:
            until = end
    return until


def _building_lock_until(sim: _Sim, item_id: int) -> float:
    """Żywa blokada + to, co oś już wystartowała (badanie / produkcja stoczni)."""
    moment = sim.clock.t
    until, _reason = building_blocked_until(sim.planet.account, sim.planet, int(item_id), moment)
    if int(item_id) in (15, 21):
        until = max(until, shipyard_busy_until(sim.planet, moment), sim.ship_free)
        until = max(until, _sim_active_until(sim, (), ship=True))
    if int(item_id) == 31:
        until = max(until, research_busy_until(sim.planet.account, moment))
    return until


def _ship_lock_until(sim: _Sim) -> float:
    """Stocznia czeka na koniec Nanitów (15) albo Stoczni (21) — także z osi."""
    moment = sim.clock.t
    until, _reason = shipyard_blocked_until(sim.planet, moment)
    until = max(until, _sim_active_until(sim, (15, 21), ship=False))
    return until


def _wait_building_lock(sim: _Sim, item_id: int) -> bool:
    until = _building_lock_until(sim, item_id)
    # Zaślepka „stocznia bez data-end” — nie wstawiaj nanitów na rok 33658.
    if until >= 10**12:
        return False
    if until > sim.clock.t + 1e-9:
        sim.tick_until(until)
    return not _past_ceiling(sim)


def _wait_ship_lock(sim: _Sim) -> bool:
    until = _ship_lock_until(sim)
    if until > sim.clock.t + 1e-9:
        sim.tick_until(until)
    return not _past_ceiling(sim)


def _wait_slot(sim: _Sim, *, ship: bool) -> bool:
    """Dociągnij zegar do wolnego slotu budynku albo stoczni."""
    free = sim.ship_free if ship else sim.building_free
    if free > sim.clock.t + 1e-9:
        sim.tick_until(free)
    if ship and not _wait_ship_lock(sim):
        return False
    return not _past_ceiling(sim)


def _short_keys(clock: Clock, cost: dict[str, int]) -> list[str]:
    return [key for key in _RES if int(clock.stock[key]) < int(cost.get(key) or 0)]


def _can_grow(clock: Clock, key: str) -> bool:
    if int(clock.rates.get(key) or 0) <= 0:
        return False
    cap = int(clock.caps.get(key) or 0)
    if cap > 0 and int(clock.stock[key]) >= cap:
        return False
    return True


def _over_cap_key(clock: Clock, cost: dict[str, int]) -> str | None:
    """Koszt większy niż pojemność — bez mag nie zapłacimy, nawet z pełnej kupki."""
    for key in _RES:
        cap = int(clock.caps.get(key) or 0)
        need = int(cost.get(key) or 0)
        if cap > 0 and need > cap:
            return key
    return None


def _hub_over_cap_skip(sim: _Sim, cost: dict[str, int]) -> set[str]:
    """Przy dosyle z huba koszt > cap nie wymusza magazynu — hub przeleje na 1 budynek."""
    if not sim.hub_fed:
        return set()
    skip: set[str] = set()
    for key in _RES:
        cap = int(sim.clock.caps.get(key) or 0)
        need = int(cost.get(key) or 0)
        if cap > 0 and need > cap:
            skip.add(key)
    return skip


def _hub_capped_wait_s(wait_s: float, hub_fed: bool) -> float:
    """Przy hub_fed czekanie na kopalnie max 2 h — resztę dowiezie hub."""
    wait = float(wait_s)
    if not hub_fed:
        return wait
    if wait == float("inf") or wait > _HUB_WAIT_CAP_S:
        return float(_HUB_WAIT_CAP_S)
    return max(0.0, wait)


def _natural_overflow_key(
    clock: Clock,
    cost: dict[str, int],
    duration_s: float,
    skip: set[str] | None = None,
    *,
    hub_fed: bool = False,
) -> str | None:
    """
    Mag, gdy w oknie czekanie+budowa kupka dobije 95% capu.
    Po dropie kosztu luz → None (eko bez magu).
    Kupka już > cap (dolot) albo skip z startu planety → ten surowiec pomijany.
    hub_fed: czekanie na własne kopalnie max 2 h.
    """
    skip = skip or set()
    caps: dict[str, int] = {}
    stock: dict[str, int] = {}
    rates: dict[str, int] = {}
    for key in _RES:
        cap = int(clock.caps.get(key) or 0)
        have = int(clock.stock.get(key) or 0)
        stock[key] = have
        rates[key] = int(clock.rates.get(key) or 0)
        # Nad capem = dolot / stara kupka, nie naturalne zapełnienie — mag nie z tego.
        over = key in skip or (cap > 0 and have > cap)
        caps[key] = 0 if over else cap
    wait = _hub_capped_wait_s(_wait_to_afford_s(stock, rates, cost), hub_fed)
    return _overflow_res_in_window(stock, rates, caps, cost, wait, duration_s)


def blocker_for(
    stock: dict[str, int],
    rates: dict[str, int],
    cost: dict[str, int],
) -> str | None:
    """Surowiec, którego najbardziej brakuje do kosztu (etykieta przerwy)."""
    short = [key for key in _RES if int(stock.get(key) or 0) < int(cost.get(key) or 0)]
    if not short:
        return None
    zero = [key for key in short if int((rates or {}).get(key) or 0) <= 0]
    pool = zero or short
    return max(pool, key=lambda key: int(cost.get(key) or 0) - int(stock.get(key) or 0))


def _blocker(clock: Clock, cost: dict[str, int]) -> str | None:
    return blocker_for(clock.stock, clock.rates, cost)


def _wait_afford(
    sim: _Sim,
    cost: dict[str, int],
    *,
    locked: bool,
) -> str | None:
    """
    Skok aż stać na koszt (produkcja + doloty + complete).
    Mag tylko gdy brakuje surowca, który stoi na capie.
    """
    guard = 0
    while guard < 50_000:
        guard += 1
        if _past_ceiling(sim):
            return None
        if _afford(sim.clock, cost):
            return None
        short = _short_keys(sim.clock, cost)
        sitting = sim.clock.sitting_on_cap()
        blocked = [key for key in short if key in sitting]
        if not locked and blocked:
            return blocked[0]
        drop_at = sim.clock.next_drop_at()
        can_prod = any(_can_grow(sim.clock, key) for key in short)
        if not can_prod and drop_at is None:
            return None
        afford_at = sim.clock.next_afford_at(cost, sim.clock.t + 14 * 24 * 3600)
        dues = [float(row["complete_at"]) for row in sim.active]
        stops: list[float] = []
        if afford_at is not None:
            stops.append(float(afford_at))
        if drop_at is not None:
            stops.append(drop_at)
        if dues:
            stops.append(min(dues))
        cap_s = sim.clock.seconds_to_cap()
        if cap_s is not None:
            stops.append(sim.clock.t + cap_s)
        if not stops:
            return None
        sim.tick_until(min(stops))
        if not locked and sim.clock.hit_caps and not _afford(sim.clock, cost):
            hit_short = [key for key in _short_keys(sim.clock, cost) if key in sim.clock.hit_caps]
            if hit_short:
                return hit_short[0]
    return None


def _start_step(
    sim: _Sim,
    step: dict[str, Any],
    earliest: float,
    wait_for: str | None = None,
) -> dict[str, Any]:
    duration = _duration(step, sim.levels, sim.speed)
    start_at = sim.clock.t
    sim.clock.drop(_cost(step))
    order = _order(
        step,
        start_at,
        duration,
        earliest,
        moment=sim.moment,
        wait_for=wait_for,
    )
    sim.orders.append(order)
    kind = str(step.get("kind") or "building")
    sim.active.append(
        {
            "item_id": int(step["item_id"]),
            "kind": kind,
            "to_level": int(step.get("to_level") or 0),
            "quantity": int(step.get("quantity") or 1),
            "complete_at": start_at + duration,
        }
    )
    if kind == "ship":
        sim.ship_free = start_at + duration
        if int(step.get("item_id") or 0) == 212:
            sim.pending_sats += int(step.get("quantity") or 1)
    else:
        sim.building_free = start_at + duration
    return order


def _run_locked_building(sim: _Sim, step: dict[str, Any]) -> bool:
    """Slot z gry: czekaj, zapłać przy starcie, cap w trakcie tylko na osi."""
    if not _wait_slot(sim, ship=False):
        return False
    item_id = int(step.get("item_id") or 0)
    if item_id and not _wait_building_lock(sim, item_id):
        return False
    if not _wait_slot(sim, ship=False):
        return False
    earliest = sim.clock.t
    cost = _cost(step)
    blocker = None
    if sim.unlimited:
        _grant(sim, cost)
    else:
        blocker = _blocker(sim.clock, cost)
        _wait_afford(sim, cost, locked=True)
    if not _afford(sim.clock, cost) or _past_ceiling(sim):
        return False
    order = _start_step(sim, step, earliest, wait_for=blocker)
    sim.tick_until(float(order["complete_at"]))
    return True


def _run_locked_sats(sim: _Sim) -> None:
    """Satelity już w stoczni: koszt zdjęty, tykaj do complete."""
    for row in sim.planet.ship_queue or []:
        item_id = int(row.get("id") or 0)
        qty = max(1, int(row.get("quantity") or 1))
        end = float(row.get("end") or 0)
        if not item_id or end <= sim.moment:
            continue
        start = float(row.get("start") or sim.moment)
        sim.active.append(
            {
                "item_id": item_id,
                "kind": "ship",
                "to_level": 0,
                "quantity": qty,
                "complete_at": end,
            }
        )
        sim.ship_free = max(sim.ship_free, end)
        if start < sim.moment:
            pass
    # pending_sats już wliczone z kolejki; apply_due doda sats po complete


def _grant(sim: _Sim, cost: dict[str, int]) -> None:
    """Dosył: brakujące sztuki od razu na kupce (bez czekania)."""
    if not sim.unlimited:
        return
    for key in _RES:
        need = int(cost.get(key) or 0)
        if int(sim.clock.stock[key]) < need:
            sim.clock.stock[key] = need


def _hours_short_res(sim: _Sim) -> str | None:
    """Pierwszy surowiec, którego mag nie trzyma 24 h produkcji tej planety."""
    ids = storage_hours_short(sim.clock.caps, sim.clock.rates)
    if not ids:
        return None
    item_id = int(ids[0])
    for key, iid in _STORAGE.items():
        if iid == item_id:
            return key
    return None


def _mag_before_overflow(
    sim: _Sim,
    *,
    skip: set[str] | None = None,
    spend: dict[str, int] | None = None,
    build_s: float = 0.0,
) -> str | None:
    """
    Mag teraz, gdy po zapłacie i budowie `spend` zbiornik nie zdąży
    skończyć się przed capem. Kupka po dropie (kopalnia K) ≠ kupka dziś.
    """
    skip = skip or set()
    probe = sim.clock.clone()
    limit = probe.t + 14 * 24 * 3600.0
    if spend and any(int(spend.get(key) or 0) > 0 for key in _RES):
        at = probe.next_afford_at(spend, limit)
        if at is None:
            wait = probe.seconds_to_afford(spend)
            if wait is not None:
                at = probe.t + float(wait)
            elif _afford(probe, spend):
                at = probe.t
        if at is not None:
            wait_s = max(0.0, float(at) - probe.t)
            wait_s = _hub_capped_wait_s(wait_s, sim.hub_fed)
            probe.advance_to(min(probe.t + wait_s, limit))
        if _afford(probe, spend):
            probe.drop(spend)
    if float(build_s) > 0:
        probe.advance_to(min(probe.t + float(build_s), limit))
    best: str | None = None
    best_fill: float | None = None
    for key in _RES:
        if key in skip:
            continue
        remain = seconds_to_fill_cap(probe, key)
        if remain is None:
            if key not in probe.sitting_on_cap():
                continue
            remain = 0.0
        step = _mag_step(sim.levels, _STORAGE[key], sim.speed, "")
        cost = _cost(step)
        mag_wait = probe.seconds_to_afford(cost)
        if mag_wait is None:
            mag_wait = 0.0 if _afford(probe, cost) else 14 * 24 * 3600.0
        mag_dur = float(step.get("seconds") or 0)
        if remain + 1e-6 < float(mag_wait) + mag_dur:
            if best_fill is None or remain < best_fill:
                best = key
                best_fill = remain
    return best


def _ensure_storage_hours(sim: _Sim) -> None:
    """Dokładaj magazyn, aż cap ≥ 24 h produkcji od zera (nie od bieżącej kupki)."""
    guard = 0
    while guard < _GUARD:
        guard += 1
        key = _hours_short_res(sim)
        if key is None:
            return
        why = (
            f"magazyn {_STORAGE_NAME[_STORAGE[key]]} — cap < {int(_STORAGE_HOURS)} h "
            "produkcji"
        )
        if not _try_mag(sim, key, why=why, wait=True):
            return


def _try_mag(
    sim: _Sim,
    res: str,
    why: str | None = None,
    *,
    wait: bool = False,
    _depth: int = 0,
) -> bool:
    """Mag z kupki. wait=True: zbierz na koszt magazynu. Bez mag-na-mag."""
    if _depth > 6:
        return False
    item_id = _STORAGE[res]
    step = _mag_step(
        sim.levels,
        item_id,
        sim.speed,
        why or f"magazyn {_STORAGE_NAME[item_id]} — cap przy zbieraniu / budowie",
    )
    if not _wait_slot(sim, ship=False):
        return False
    earliest = sim.clock.t
    cost = _cost(step)
    # Koszt magazynu ponad własny cap — bez drugiego magazynu pod spodem.
    if _over_cap_key(sim.clock, cost):
        return False
    duration = float(step.get("seconds") or 0)
    wait_s = sim.clock.seconds_to_afford(cost)
    if wait_s is None:
        wait_s = 0.0 if _afford(sim.clock, cost) else 24 * 3600.0
    other = _mag_before_overflow(
        sim, spend=cost, build_s=duration, skip={res}
    )
    if other:
        if _try_mag(
            sim,
            other,
            why=mag_why(other, "overflow"),
            wait=True,
            _depth=_depth + 1,
        ):
            return True
    _grant(sim, cost)
    blocker = None
    if wait and not sim.unlimited:
        blocker = _blocker(sim.clock, cost)
        hit = _wait_afford(sim, cost, locked=False)
        if hit:
            return False
    if not _afford(sim.clock, cost) or _past_ceiling(sim):
        return False
    order = _start_step(sim, step, earliest, wait_for=blocker)
    sim.tick_until(float(order["complete_at"]))
    return True


def _plan_pack(sim: _Sim, pack: list[dict[str, Any]]) -> bool:
    """
    Pakiet ROI: saty równolegle z kopalnią (jeden drop w tej samej sekundzie).
    Najpierw wydatek z kupki (oś: płasko + drop). Mag: cap < 24 h produkcji,
    okno czekanie+budowa dobije 95% (nie gdy kupka > cap). Koszt > cap tylko
    bez dosyłu z huba.
    """
    sats = [s for s in pack if str(s.get("kind") or "") == "ship"]
    buildings = [s for s in pack if str(s.get("kind") or "building") != "ship"]
    sat_step = None
    if sats:
        qty = sum(max(1, int(s.get("quantity") or 1)) for s in sats)
        sat_step = dict(sats[0])
        sat_step["quantity"] = qty
        sat_cost = unit_cost(212, qty)
        sat_step["metal"] = int(sat_cost["metal"])
        sat_step["crystal"] = int(sat_cost["crystal"])
        sat_step["deuterium"] = int(sat_cost["deuterium"])
        sat_step["kind"] = "ship"
        sat_step["item_id"] = 212

    for i, building in enumerate(buildings):
        pair_sats = sat_step is not None and (
            int(building.get("item_id") or 0) in (1, 2, 3) or i == len(buildings) - 1
        )
        # Saty startują z pierwszą kopalnią (albo z ostatnim budynkiem pakietu).
        if sat_step is not None and int(building.get("item_id") or 0) not in (1, 2, 3):
            pair_sats = False
        if i == 0 and sat_step is not None and not any(
            int(b.get("item_id") or 0) in (1, 2, 3) for b in buildings
        ):
            pair_sats = True

        guard = 0
        while guard < _GUARD:
            guard += 1
            if not _wait_slot(sim, ship=False):
                return False
            if not _wait_building_lock(sim, int(building.get("item_id") or 0)):
                return False
            if pair_sats and sat_step is not None:
                _wait_slot(sim, ship=True)
            _ensure_storage_hours(sim)
            if not _wait_slot(sim, ship=False):
                return False
            if not _wait_building_lock(sim, int(building.get("item_id") or 0)):
                return False
            # Slot wolny od tej chwili; start później = czekanie na surowce.
            earliest = sim.clock.t
            need = _cost(building)
            if pair_sats and sat_step is not None:
                sc = _cost(sat_step)
                need = {key: need[key] + sc[key] for key in _RES}
            build_s = float(_duration(building, sim.levels, sim.speed))
            wait_need = sim.clock.seconds_to_afford(need)
            if wait_need is None:
                wait_need = 0.0 if _afford(sim.clock, need) else 24 * 3600.0
            skip_over = set(sim.fleet_over_cap) | _hub_over_cap_skip(sim, need)
            late = _mag_before_overflow(sim, spend=need, build_s=build_s, skip=skip_over)
            if late:
                if _try_mag(sim, late, why=mag_why(late, "overflow"), wait=True):
                    continue
            overflow = _natural_overflow_key(
                sim.clock, need, build_s, skip=skip_over, hub_fed=sim.hub_fed
            )
            mag_key, mag_why_txt = first_insert(
                sim.clock, need, overflow_key=overflow, hub_fed=sim.hub_fed
            )
            if mag_key:
                wait = (not sim.hub_fed) and _over_cap_key(sim.clock, need) == mag_key
                if _try_mag(sim, mag_key, why=mag_why_txt, wait=wait):
                    continue
                if wait and not _afford(sim.clock, need):
                    return False
            blocker = None
            if sim.unlimited:
                _grant(sim, need)
            else:
                blocker = _blocker(sim.clock, need)
                hit = _wait_afford(sim, need, locked=False)
                if hit and not sim.hub_fed:
                    if _try_mag(sim, hit):
                        continue
            if not _afford(sim.clock, need):
                return False
            if pair_sats and sat_step is not None:
                _start_step(sim, sat_step, earliest, wait_for=blocker)
                sat_step = None
                pair_sats = False
            _start_step(sim, building, earliest, wait_for=blocker)
            sim.tick_until(sim.building_free)
            break
        else:
            return False

    if sat_step is not None:
        # Pakiet samych satelit.
        guard = 0
        while guard < _GUARD:
            guard += 1
            if not _wait_slot(sim, ship=True):
                return False
            _ensure_storage_hours(sim)
            if not _wait_slot(sim, ship=True):
                return False
            earliest = sim.clock.t
            need = _cost(sat_step)
            build_s = float(_duration(sat_step, sim.levels, sim.speed))
            wait_need = sim.clock.seconds_to_afford(need)
            if wait_need is None:
                wait_need = 0.0 if _afford(sim.clock, need) else 24 * 3600.0
            skip_over = set(sim.fleet_over_cap) | _hub_over_cap_skip(sim, need)
            late = _mag_before_overflow(sim, spend=need, build_s=build_s, skip=skip_over)
            if late:
                if _try_mag(sim, late, why=mag_why(late, "overflow"), wait=True):
                    continue
            overflow = _natural_overflow_key(
                sim.clock, need, build_s, skip=skip_over, hub_fed=sim.hub_fed
            )
            mag_key, mag_why_txt = first_insert(
                sim.clock, need, overflow_key=overflow, hub_fed=sim.hub_fed
            )
            if mag_key:
                wait = (not sim.hub_fed) and _over_cap_key(sim.clock, need) == mag_key
                if _try_mag(sim, mag_key, why=mag_why_txt, wait=wait):
                    continue
                if wait and not _afford(sim.clock, need):
                    return False
            blocker = None
            if sim.unlimited:
                _grant(sim, need)
            else:
                blocker = _blocker(sim.clock, need)
                hit = _wait_afford(sim, need, locked=False)
                if hit and not sim.hub_fed:
                    if _try_mag(sim, hit):
                        continue
            if not _afford(sim.clock, need):
                return False
            _start_step(sim, sat_step, earliest, wait_for=blocker)
            sim.tick_until(sim.ship_free)
            break
    return True


def _seed_sim(
    planet: Planet,
    moment: float,
    *,
    unlimited: bool = False,
    hub_fed: bool = False,
) -> _Sim:
    sim = _Sim(planet, moment)
    sim.unlimited = bool(unlimited)
    sim.hub_fed = bool(hub_fed)
    _run_locked_sats(sim)

    paid = [
        dict(row)
        for i, row in enumerate(planet.build_queue or [])
        if (
            planet.row_is_paid(row, i, moment)
            if hasattr(planet, "row_is_paid")
            else bool(row.get("paid"))
        )
        and float(row.get("end") or 0) > moment
    ]
    for row in paid:
        end = float(row["end"])
        sim.active.append(
            {
                "item_id": int(row["id"]),
                "kind": "building",
                "to_level": int(row["to"]),
                "quantity": 1,
                "complete_at": end,
            }
        )
        sim.building_free = max(sim.building_free, end)
    # Budynki i stocznia idą równolegle — nie czekaj na koniec ship_queue przed następnym budynkiem.
    sim.tick_until(sim.building_free)

    unpaid = planet.unpaid_build_steps() if hasattr(planet, "unpaid_build_steps") else []
    for step in unpaid:
        if not _run_locked_building(sim, step):
            break
    return sim


def _building_work_s(orders: list[dict[str, Any]]) -> float:
    total = 0.0
    for order in orders:
        if order.get("paid"):
            continue
        if str(order.get("kind") or "building") == "ship":
            continue
        if int(order.get("item_id") or 0) == 212:
            continue
        total += float(order.get("seconds") or 0)
    return total


def _next_pack(planet: Planet, sim: _Sim) -> list[dict[str, Any]]:
    """Cel przed ROI — bez surowca czekamy, nie wracamy do kopalń."""
    pack = _goal_pack(planet, sim.levels, sim.clock.t)
    if pack:
        return pack
    return roi_next_pack(planet, sim.levels, sim.sats, sim.pending_sats)


def plan_orders(
    planet: Planet,
    moment: float,
    *,
    limit: int | None = None,
    hub_fed: bool = False,
) -> list[dict[str, Any]]:
    """Zlecenia eko z jednej osi planety (magazyn tylko przy cap < 24 h)."""
    del limit
    from backend.bot.game.account.axis import simulate_planet_axis

    axis = simulate_planet_axis(
        planet,
        moment,
        eco_orders=None,
        include_lf=False,
        hub_fed=hub_fed,
        include_research=False,
    )
    return list(axis.get("orders") or [])


def plan_build_window(
    planet: Planet,
    moment: float,
    window_s: float = 6 * 3600,
    *,
    hub_fed: bool = False,
) -> list[dict[str, Any]]:
    """Budowy pod rząd (slot tylko), aż suma czasów ≥ okno. Surowce jakby były."""
    sim = _seed_sim(planet, moment, unlimited=True, hub_fed=hub_fed)
    _ensure_storage_hours(sim)
    packs = 0
    need = max(1.0, float(window_s))
    while packs < _PACK_GUARD and sim.clock.t < sim.horizon:
        if _building_work_s(sim.orders) >= need:
            break
        pack = _next_pack(planet, sim)
        if not pack:
            break
        if not _plan_pack(sim, pack):
            break
        packs += 1
    return sim.orders
