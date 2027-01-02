"""Planeta i konto trzymają dane do kalkulatora.

Kupka na planecie — jeden stan:
  1) sync paska → `snap_stocks` (kupka + pojemność magazynu + energia),
  2) między syncami → `catch_up` dokłada z hourly ze wzoru (ułamki w resource_frac),
  3) po dolocie floty → dolicz ładunek i trzymaj go, aż pasek go potwierdzi.

Tempo /h zawsze z kalkulatora (poziomy eko + energia). Pasek nie nadpisuje prędkości.
Zmiana poziomu / temperatury → `recalc()` → hourly / potencjał.
"""

from __future__ import annotations

import math
import time
from typing import Any

from backend.bot.log import logger

from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.production import (
    crawler_energy_used,
    crawler_rate,
    energy_production_factor,
    energy_ratio,
    mine_energy,
    planned_hourly,
    satellite_energy,
    storage_capacity,
    total_energy_produced,
)

_MINES = (1, 2, 3)
_STORAGE_BUILDINGS = (("metal", 22), ("crystal", 23), ("deuterium", 24))
_CLASS = {1: "collector", 2: "general", 3: "discoverer"}
_OFFICERS = ("commander", "admiral", "engineer", "geologist", "technocrat")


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


def _pick_level(src: dict | None, item_id: int, default: int) -> int:
    if src is None:
        return default
    if item_id in src:
        return _int(src[item_id])
    key = str(item_id)
    if key in src:
        return _int(src[key])
    return default


class BuildingLevels(dict):
    """Dict poziomów budynków: zmiana klucza → Planet.recalc() (produkcja/h)."""

    def __init__(self, data: dict[str, Any] | None = None) -> None:
        super().__init__()
        self._planet: Planet | None = None
        self._mute = True
        for key, value in (data or {}).items():
            super().__setitem__(str(key), _int(value))
        self._mute = False

    def bind(self, planet: Planet) -> None:
        self._planet = planet

    def __setitem__(self, key: Any, value: Any) -> None:
        super().__setitem__(str(key), _int(value))
        if not self._mute and self._planet is not None:
            self._planet.recalc()

    def __delitem__(self, key: Any) -> None:
        super().__delitem__(str(key))
        if not self._mute and self._planet is not None:
            self._planet.recalc()

    def clear(self) -> None:
        super().clear()
        if not self._mute and self._planet is not None:
            self._planet.recalc()


class Planet:
    def __init__(self, raw: dict[str, Any], account: Account) -> None:
        self.account = account
        self.id = str(raw.get("id") or "")
        self.name = str(raw.get("name") or "")
        self.galaxy = _int(raw.get("galaxy"))
        self.system = _int(raw.get("system"))
        self.position = _int(raw.get("position"))
        self.diameter = _int(raw.get("diameter"))
        fields = raw.get("fields") or {}
        self.fields_used = _int(fields.get("used"))
        self.fields_total = _int(fields.get("total"))
        self.buildings = BuildingLevels(raw.get("buildings") or {})
        self.buildings.bind(self)
        from backend.bot.game.account.build_goals import normalize_goals, prune_done

        self.build_goals = normalize_goals(raw.get("build_goals"))
        prune_done(self)
        self.ships = {str(key): _int(value) for key, value in (raw.get("ships") or {}).items()}
        # Ostatni odczyt Floty (fleetdispatch). 0 = jeszcze nie było odczytu.
        self.ships_at = _float(raw.get("ships_at"))
        self.ships_ver = max(0, _int(raw.get("ships_ver")))
        species = raw.get("speciesBuildings") or {}
        if not isinstance(species, dict):
            species = {}
        self.species_buildings = {str(key): _int(value) for key, value in species.items()}
        resources = raw.get("resources") or {}
        self.metal = _int(resources.get("metal"))
        self.crystal = _int(resources.get("crystal"))
        self.deuterium = _int(resources.get("deuterium"))
        self.energy_left = _int(resources.get("energy"))
        base = raw.get("baseProduction") or {}
        self.base_production = {
            "metal": _float(base.get("metal")),
            "crystal": _float(base.get("crystal")),
            "deuterium": _float(base.get("deuterium")),
        }
        seen = raw.get("production") or {}
        self.production_game = {
            "metal": _float(seen.get("metal")),
            "crystal": _float(seen.get("crystal")),
            "deuterium": _float(seen.get("deuterium")),
        }
        temp = raw.get("temperature_max")
        self._temperature_max = None if temp is None else _int(temp)
        # Procenty z karty „Formy życia” i dopalacze przedmiotów. Eksport ich nie podaje, start od zera.
        life = raw.get("lifeform") or {}
        boost = raw.get("item_boost") or {}
        self.lifeform = {
            "metal": _float(life.get("metal")),
            "crystal": _float(life.get("crystal")),
            "deuterium": _float(life.get("deuterium")),
            "energy": _float(life.get("energy")),
        }
        self.item_boost = {
            "metal": _float(boost.get("metal")),
            "crystal": _float(boost.get("crystal")),
            "deuterium": _float(boost.get("deuterium")),
        }
        self.hourly: dict[str, int] | None = None
        # Potencjał/h: wzór przy pełnej energii (UI „Potencjał”).
        self.hourly_potential: dict[str, int] | None = None
        # Ostatnia produkcja z paska gry — recalc jej nie kasuje.
        seen_prod = raw.get("production_seen") or raw.get("productionSeen")
        self.production_seen: dict[str, int] | None = None
        if isinstance(seen_prod, dict) and seen_prod:
            self.production_seen = {
                "metal": _int(seen_prod.get("metal")),
                "crystal": _int(seen_prod.get("crystal")),
                "deuterium": _int(seen_prod.get("deuterium")),
            }
        self.energy: dict[str, int] | None = None
        self.storage: dict[str, int] = {}
        self.build_queue = _queue_rows(raw.get("build_queue"))
        self.ship_queue = _ship_queue_rows(raw.get("ship_queue"))
        # Zamówione satelity: w bilansie do świeżego paska po końcu całej paczki.
        self.sat_hold_qty = max(0, _int(raw.get("sat_hold_qty")))
        self.sat_hold_until = _float(raw.get("sat_hold_until"))
        self.resources_at = _float(raw.get("resources_at"))
        # Ostatni sync paska tej planety — dolot sprzed tej chwili już siedzi w kupce.
        self.bar_at = _float(raw.get("bar_at"))
        keys = raw.get("landed_keys") or []
        self.landed_keys = [str(k) for k in keys if str(k).strip()] if isinstance(keys, list) else []
        # Pasek sprzed ostatniego syncu — czy dolot już był na kupce.
        self.prev_bar_at = _float(raw.get("prev_bar_at"))
        prev_bar = raw.get("prev_bar") or {}
        if not isinstance(prev_bar, dict):
            prev_bar = {}
        self.prev_bar = {
            "metal": _int(prev_bar.get("metal")),
            "crystal": _int(prev_bar.get("crystal")),
            "deuterium": _int(prev_bar.get("deuterium")),
        }
        # Dolot dopisany, a pasek jeszcze go nie pokazał.
        pending = raw.get("pending_lands") or []
        self.pending_lands = [dict(row) for row in pending if isinstance(row, dict)]
        # Ostatni skan zakładki Surowce (poziomy + aktywna budowa).
        self.supplies_at = _float(raw.get("supplies_at"))
        # Osobne flagi onboardingu: surowce i stacja zeskanowane choć raz.
        self.supplies_scanned = bool(raw.get("supplies_scanned"))
        self.facilities_scanned = bool(raw.get("facilities_scanned"))
        # Formy Życia — osobny stan planety. Stary zapis bez tych pól dostaje puste wartości.
        self.lf_race = _lf_race(raw.get("lf_race"))
        self.lf_population = max(0, _int(raw.get("lf_population")))
        self.lf_food = max(0, _int(raw.get("lf_food")))
        self.lf_buildings = _lf_level_map(raw.get("lf_buildings"))
        self.lf_building_queue = _lf_queue_field(raw, "lf_building_queue")
        self.lf_technologies = _lf_slot_map(raw.get("lf_technologies"))
        self.lf_research_queue = _lf_queue_field(raw, "lf_research_queue")
        self.lf_tier_populations = _lf_tier_pops(raw.get("lf_tier_populations"))
        self.lf_scanned_at = _float(raw.get("lf_scanned_at"))
        # Cele bazy FŻ — edytowalne per planeta. Stary zapis dostaje domyślne sufity.
        self.lf_autobuild = bool(raw.get("lf_autobuild"))
        self.lf_target_housing = _lf_cap(raw.get("lf_target_housing"), 50)
        self.lf_target_lab = _lf_cap(raw.get("lf_target_lab"), 5)
        self.lf_target_t2 = _lf_cap(raw.get("lf_target_t2"), 7)
        from backend.bot.game.lifeforms.presets import normalize_lf_tier

        # Pusty tier = dotychczasowe ręczne sufity (zgodność wsteczna).
        self.lf_target_tier = normalize_lf_tier(raw.get("lf_target_tier"))
        self.lf_caps_override = bool(raw.get("lf_caps_override"))
        self.lf_auto_research_target = _lf_cap(raw.get("lf_auto_research_target"), 0)
        from backend.bot.game.lifeforms.goals import normalize_lf_goals, prune_lf_goals

        self.lf_goals = normalize_lf_goals(raw.get("lf_goals"), race=self.lf_race)
        prune_lf_goals(self)
        # Pojemność z paska gry. Wzór z poziomów wchodzi dopiero po imporcie albo skanie surowców.
        seen_store = raw.get("storage_seen") or raw.get("storageSeen")
        self.storage_seen: dict[str, int] | None = None
        if isinstance(seen_store, dict) and seen_store:
            self.storage_seen = {
                "metal": _int(seen_store.get("metal")),
                "crystal": _int(seen_store.get("crystal")),
                "deuterium": _int(seen_store.get("deuterium")),
            }
        # Ułamek surowca między sekundami — catch_up nie gubi produkcji przy krótkich krokach.
        frac = raw.get("resource_frac") or {}
        self._resource_frac = {
            "metal": max(0.0, _float(frac.get("metal"))),
            "crystal": max(0.0, _float(frac.get("crystal"))),
            "deuterium": max(0.0, _float(frac.get("deuterium"))),
        }
        self.recalc()

    def drop_stale_ship_queue(self, now: float | None = None) -> None:
        """Wyrzuć wpisy z końcem w przeszłości. start>0 po końcu to stary skan, nie żywa kolejka."""
        rows = list(self.ship_queue or [])
        if not rows:
            return
        moment = time.time() if now is None else float(now)
        live_timer = any(float(row.get("end") or 0) > moment for row in rows)
        kept: list[dict[str, Any]] = []
        for row in rows:
            end = float(row.get("end") or 0)
            if end > moment:
                kept.append(row)
            elif end <= 0 and live_timer:
                # Czeka za inną produkcją — własnego końca jeszcze nie ma.
                kept.append(row)
        self.ship_queue = kept

    def pending_sats(self) -> int:
        """Satelity w kolejce stoczni tylko gdy koniec jest w przyszłości (albo czekają za żywym timerem)."""
        rows = list(self.ship_queue or [])
        now = time.time()
        live_timer = any(float(row.get("end") or 0) > now for row in rows)
        total = 0
        for row in rows:
            if int(row.get("id") or 0) != 212:
                continue
            end = float(row.get("end") or 0)
            if end > now or (end <= 0 and live_timer):
                total += max(0, int(row.get("quantity") or 0))
        return total

    def sat_order_open(self, now: float | None = None) -> bool:
        """True dopóki nie ma świeżego paska po końcu całego zamówienia satelitów."""
        qty = max(0, int(getattr(self, "sat_hold_qty", 0) or 0))
        until = float(getattr(self, "sat_hold_until", 0) or 0)
        if qty < 1 or until <= 0:
            return False
        moment = time.time() if now is None else float(now)
        bar_at = float(getattr(self, "bar_at", 0) or 0)
        if moment > until and bar_at > until:
            return False
        return True

    def held_sats(self, now: float | None = None) -> int:
        if not self.sat_order_open(now):
            return 0
        return max(0, int(getattr(self, "sat_hold_qty", 0) or 0))

    def note_sat_order(self, qty: int, until: float) -> None:
        self.sat_hold_qty = max(0, int(qty))
        self.sat_hold_until = float(until or 0)

    def clear_sat_hold_if_fresh(self, now: float | None = None) -> None:
        if self.sat_order_open(now):
            return
        self.sat_hold_qty = 0
        self.sat_hold_until = 0.0

    def scanned_sats(self) -> int:
        return max(0, int(self.ships.get("212") or self.ships.get(212) or 0))

    def effective_sats(self) -> int:
        """Satelity do planu energii. Gdy skan Floty ich nie widzi, dolicz z paska energii."""
        scanned = self.scanned_sats()
        if "212" in (self.ships or {}) or 212 in (self.ships or {}):
            return scanned
        if self.energy_left is None or self._temperature_max is None or self.account is None:
            return scanned
        energy_tech = self.account.research(113)
        factor = energy_production_factor(
            collector=self.account.player_class == "collector",
            engineer=self.account.officer("engineer"),
            commanding_staff=self.account.commanding_staff,
            alliance_merchant=self.account.alliance_trader,
        )
        tmax = int(self._temperature_max or 0)
        produced_scan = total_energy_produced(
            solar=self.level(4),
            fusion=self.level(12),
            energy_tech=energy_tech,
            sats=scanned,
            tmax=tmax,
            factor=factor,
        )
        used = sum(mine_energy(mine, self.level(mine)) for mine in _MINES)
        used += crawler_energy_used(
            int(self.ships.get("217") or 0),
            self.level(1),
            self.level(2),
            self.level(3),
        )
        produced_bar = int(used) + int(self.energy_left)
        raw = satellite_energy(tmax)
        per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else int(raw)
        per = max(1, int(per))
        if produced_bar <= produced_scan + max(40, per // 2):
            return scanned
        extra = int(round((produced_bar - produced_scan) / float(per)))
        return scanned + max(0, extra)

    def free_build_slots(self) -> int:
        """Wolne miejsca w kolejce budynków (max 5)."""
        return max(0, 5 - len(self.build_queue or []))

    def row_is_paid(self, row: dict[str, Any], index: int = 0, now: float | None = None) -> bool:
        """Aktywny slot (timer w grze) jest zawsze opłacony — nawet gdy flaga została false."""
        if bool(row.get("paid")):
            return True
        moment = time.time() if now is None else float(now)
        end = float(row.get("end") or 0)
        start = float(row.get("start") or 0)
        if end > moment and (index == 0 or start > 0):
            return True
        return False

    def ensure_running_paid(self, now: float | None = None) -> bool:
        """Slot 0 / wpis z timerem → paid=True. Zwraca True gdy coś przestawiono."""
        moment = time.time() if now is None else float(now)
        changed = False
        for i, row in enumerate(self.build_queue or []):
            if row.get("paid"):
                continue
            if self.row_is_paid(row, i, moment):
                row["paid"] = True
                changed = True
        return changed

    def queued_upgrade(self, row: dict[str, Any]) -> dict[str, int]:
        """Koszt i czas wpisu kolejki od bieżącego poziomu."""
        item_id = int(row.get("id") or 0)
        to_level = int(row.get("to") or 0)
        from_level = max(self.level(item_id), to_level - 1)
        info = upgrade(
            item_id,
            from_level,
            to_level,
            robotics=self.level(14),
            nanite=self.level(15),
            speed=float(self.account.economy_speed) if self.account else 1.0,
        )
        return {
            "metal": int(info["metal"]),
            "crystal": int(info["crystal"]),
            "deuterium": int(info["deuterium"]),
            "seconds": max(1, int(info["seconds"])),
        }

    def try_start_next_queued(self, now: float | None = None) -> bool:
        """
        Poprzedni budynek skończony, następny w kolejce ma surowce → start jak w grze.
        paid=True, zdejmij koszt, ustaw start/end.
        """
        moment = time.time() if now is None else float(now)
        self.ensure_running_paid(moment)
        for i, row in enumerate(self.build_queue or []):
            if self.row_is_paid(row, i, moment) and float(row.get("end") or 0) > moment:
                return False
        nxt = None
        for i, row in enumerate(self.build_queue or []):
            if not self.row_is_paid(row, i, moment):
                nxt = row
                break
        if nxt is None:
            return False
        item_id = int(nxt.get("id") or 0)
        to_level = int(nxt.get("to") or 0)
        if not item_id or not to_level:
            return False
        if float(nxt.get("end") or 0) > moment:
            nxt["paid"] = True
            return True
        info = self.queued_upgrade(nxt)
        if (
            int(self.metal) < info["metal"]
            or int(self.crystal) < info["crystal"]
            or int(self.deuterium) < info["deuterium"]
        ):
            return False
        self.metal = int(self.metal) - info["metal"]
        self.crystal = int(self.crystal) - info["crystal"]
        self.deuterium = int(self.deuterium) - info["deuterium"]
        nxt["paid"] = True
        nxt["start"] = moment
        nxt["end"] = moment + float(info["seconds"])
        logger.debug(
            "Kolejka start %s: %s %s paid=True (−M %s −K %s −D %s)",
            self.name or self.id,
            nxt.get("name") or item_id,
            to_level,
            info["metal"],
            info["crystal"],
            info["deuterium"],
        )
        return True

    def mark_paid_if_bar_spent_queue(
        self,
        drop_metal: int,
        drop_crystal: int,
        drop_deuterium: int,
        now: float | None = None,
    ) -> bool:
        """
        Pasek nagle spadł o koszt następnego wpisu (kolejka ruszyła między skanami)
        albo aktywna budowa ma błędne paid=false → paid=True.
        """
        moment = time.time() if now is None else float(now)
        if self.ensure_running_paid(moment):
            return True
        nxt = None
        for i, row in enumerate(self.build_queue or []):
            if not self.row_is_paid(row, i, moment):
                nxt = row
                break
        if nxt is None:
            return False
        info = self.queued_upgrade(nxt)
        drop = {
            "metal": int(drop_metal),
            "crystal": int(drop_crystal),
            "deuterium": int(drop_deuterium),
        }
        spent_any = False
        for key in ("metal", "crystal", "deuterium"):
            cost = int(info[key])
            gone = int(drop[key])
            if cost <= 0:
                if gone > 500:
                    return False
                continue
            tol = max(500, int(cost * 0.02))
            if gone < cost - tol or gone > cost + tol:
                return False
            spent_any = True
        if not spent_any:
            return False
        info_s = int(info["seconds"])
        nxt["paid"] = True
        if float(nxt.get("start") or 0) <= 0:
            nxt["start"] = moment
        if float(nxt.get("end") or 0) <= moment:
            nxt["end"] = moment + float(info_s)
        logger.info(
            "Kolejka paid z paska %s: %s %s (spadek M %+d K %+d D %+d)",
            self.name or self.id,
            nxt.get("name") or nxt.get("id"),
            nxt.get("to"),
            drop["metal"],
            drop["crystal"],
            drop["deuterium"],
        )
        return True

    def levels_after_paid_queue(self) -> dict[int, int]:
        """Poziomy po dokończeniu płatnych slotów (roboty 9 w kolejce → czas deut/mag z 9)."""
        levels: dict[int, int] = {}
        for key, value in self.buildings.items():
            try:
                levels[int(key)] = int(value or 0)
            except (TypeError, ValueError):
                continue
        now = time.time()
        for i, row in enumerate(self.build_queue or []):
            if not self.row_is_paid(row, i, now):
                continue
            item_id = int(row.get("id") or 0)
            to_level = int(row.get("to") or 0)
            if item_id and to_level:
                levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
        return levels

    def unpaid_build_steps(self) -> list[dict[str, Any]]:
        """
        Sloty 2–5: koszt i czas, płatność przy starcie (nie teraz).
        Czasy z poziomów po płatnej kolejce (oś i dosył ten sam zegar).
        """
        levels = self.levels_after_paid_queue()
        speed = float(self.account.economy_speed) if self.account else 1.0
        steps: list[dict[str, Any]] = []
        now = time.time()
        for i, row in enumerate(self.build_queue or []):
            if self.row_is_paid(row, i, now):
                continue
            item_id = int(row.get("id") or 0)
            to_level = int(row.get("to") or 0)
            if not item_id or not to_level:
                continue
            from_level = max(int(levels.get(item_id, 0)), to_level - 1)
            if to_level <= from_level:
                continue
            info = upgrade(
                item_id,
                from_level,
                to_level,
                robotics=int(levels.get(14, 0)),
                nanite=int(levels.get(15, 0)),
                speed=speed,
            )
            steps.append(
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
                    "why": "queue_plan",
                    "name": str(row.get("name") or ""),
                }
            )
            levels[item_id] = to_level
        return steps

    def queue_remain(self, now: float) -> tuple[float, str]:
        """Do zejścia ostatniego budynku w kolejce — ten sam koniec co karta planety."""
        last_end = 0.0
        label = ""
        for i, row in enumerate(self.build_queue or []):
            if not self.row_is_paid(row, i, now):
                continue
            end = float(row.get("end") or 0)
            if end <= now:
                continue
            last_end = max(last_end, end)
            name = str(row.get("name") or "").strip()
            to_level = int(row.get("to") or 0)
            if name and to_level:
                label = f"{name} {to_level}"
            elif name:
                label = name
        clock = last_end if last_end > 0 else now
        for step in self.unpaid_build_steps():
            clock += max(1, int(step.get("seconds") or 0))
            last_end = clock
            name = str(step.get("name") or "").strip()
            to_level = int(step.get("to_level") or 0)
            if name and to_level:
                label = f"{name} {to_level}"
            elif name:
                label = name
        if last_end <= 0:
            return 0.0, ""
        return max(0.0, last_end - now), label

    def frozen_queue_cost(self) -> dict[str, int]:
        """Surowce zamrożone na sloty 2–5 (gra zbierze je przy starcie)."""
        metal = crystal = deuterium = 0
        for step in self.unpaid_build_steps():
            metal += int(step.get("metal") or 0)
            crystal += int(step.get("crystal") or 0)
            deuterium += int(step.get("deuterium") or 0)
        return {"metal": metal, "crystal": crystal, "deuterium": deuterium}

    def stock_free_of_queue(self) -> dict[str, int]:
        """Kupka minus zamrożone 2–5 — to wolno wydać na nowy klik / ROI."""
        frozen = self.frozen_queue_cost()
        return {
            "metal": max(0, int(self.metal) - frozen["metal"]),
            "crystal": max(0, int(self.crystal) - frozen["crystal"]),
            "deuterium": max(0, int(self.deuterium) - frozen["deuterium"]),
        }

    @property
    def temperature_max(self) -> int | None:
        return self._temperature_max

    @temperature_max.setter
    def temperature_max(self, value: int) -> None:
        self._temperature_max = int(value)
        self.recalc()

    def set_building(self, item_id: int | str, level: int) -> None:
        """Zmiana poziomu → automatyczny recalc (przez BuildingLevels)."""
        self.buildings[str(item_id)] = int(level)

    def set_resources(self, metal: int, crystal: int, deuterium: int) -> None:
        self.metal = int(metal)
        self.crystal = int(crystal)
        self.deuterium = int(deuterium)
        self._resource_frac = {"metal": 0.0, "crystal": 0.0, "deuterium": 0.0}
        self.recalc()

    def snap_stocks(self, metal: int, crystal: int, deuterium: int, *, at: float) -> None:
        """Sync paska: wstaw prawdę z gry i wyzeruj ułamki — lokalny przyrost rusza od `at`."""
        self.metal = int(metal)
        self.crystal = int(crystal)
        self.deuterium = int(deuterium)
        self._resource_frac = {"metal": 0.0, "crystal": 0.0, "deuterium": 0.0}
        self.resources_at = float(at)

    def level(self, item_id: int) -> int:
        return _int(self.buildings.get(str(item_id)))

    def set_storage_seen(self, metal: int | None, crystal: int | None, deuterium: int | None) -> None:
        """Pojemność z resourcesBar. Zostaje, dopóki nie znamy poziomów magazynów."""
        seen = dict(self.storage_seen or {})
        for key, value in (("metal", metal), ("crystal", crystal), ("deuterium", deuterium)):
            if value is None:
                continue
            amount = _int(value)
            if amount > 0:
                seen[key] = amount
        self.storage_seen = seen or None

    def storage_levels_trusted(self) -> bool:
        """Import Origin albo skan zakładki Surowce — poziom 22/23/24 jest prawdziwy."""
        if self.supplies_scanned:
            return True
        return bool(str(getattr(self.account, "imported_at", "") or "").strip())

    def storage_caps(self, levels: dict | None = None, *, real_levels: dict | None = None) -> dict[str, int]:
        """
        Cap niezależny od kupki.
        Znany poziom → wzór. Inaczej pasek. Brak obu → brak sufitu (0), także pod 10 000.
        Wyższy poziom w symulacji (magazyn skończony) podnosi cap wzorem.
        """
        trusted = self.storage_levels_trusted()
        seen = self.storage_seen or {}
        out: dict[str, int] = {}
        for key, item_id in _STORAGE_BUILDINGS:
            real = _pick_level(real_levels, item_id, self.level(item_id))
            level = real if levels is None else _pick_level(levels, item_id, real)
            formula = storage_capacity(level)
            bar = _int(seen.get(key))
            if trusted:
                out[key] = formula
            elif level > real:
                # Ukończony magazyn w symulacji podnosi cap, nie zbija odczytu z paska.
                out[key] = max(bar, formula) if bar > 0 else formula
            elif bar > 0:
                out[key] = bar
            else:
                out[key] = 0
        return out

    def set_production_seen(self, metal: int, crystal: int, deuterium: int) -> None:
        """Stary zapis z paska — tylko awaryjnie bez temperatury. Sync paska tego nie woła."""
        self.production_seen = {
            "metal": int(metal),
            "crystal": int(crystal),
            "deuterium": int(deuterium),
        }

    def recalc(self) -> None:
        """Magazyn z paska/poziomów. Tempo /h ze wzoru eko, gdy znamy temperaturę."""
        self.storage = self.storage_caps()
        if self._temperature_max is None:
            # Bez temp wzór milczy — awaryjnie stary production_seen, jeśli jest.
            if self.production_seen:
                self.hourly = dict(self.production_seen)
                self.production_game = {
                    "metal": float(self.production_seen["metal"]),
                    "crystal": float(self.production_seen["crystal"]),
                    "deuterium": float(self.production_seen["deuterium"]),
                }
            return
        plasma = self.account.research(122)
        energy_tech = self.account.research(113)
        geologist = self.account.officer("geologist")
        factor = energy_production_factor(
            collector=self.account.player_class == "collector",
            engineer=self.account.officer("engineer"),
            commanding_staff=self.account.commanding_staff,
            alliance_merchant=self.account.alliance_trader,
        )
        produced = total_energy_produced(
            solar=self.level(4),
            fusion=self.level(12),
            energy_tech=energy_tech,
            sats=self.effective_sats(),
            tmax=self._temperature_max,
            factor=factor,
        )
        crawlers = self.ships.get("217", 0)
        used = sum(mine_energy(mine, self.level(mine)) for mine in _MINES)
        used += crawler_energy_used(crawlers, self.level(1), self.level(2), self.level(3))
        # Pasek: energia = produced − used → skoryguj zużycie, gdy wzór mocno mija się z grą.
        if used > 0 and self.energy_left is not None:
            used_bar = produced - int(self.energy_left)
            if used_bar > 0 and abs(used_bar - used) > 40:
                used = used_bar
        ratio = energy_ratio(produced, used)
        crawler = crawler_rate(crawlers, self.level(1), self.level(2), self.level(3), geologist=geologist)
        boosts = dict(
            geologist=geologist,
            staff=self.account.commanding_staff,
            collector=self.account.player_class == "collector",
            crawler=crawler,
            item_boosts=(self.item_boost["metal"], self.item_boost["crystal"], self.item_boost["deuterium"]),
            lifeform=(self.lifeform["metal"], self.lifeform["crystal"], self.lifeform["deuterium"]),
        )
        pot_m, pot_c, pot_d = planned_hourly(
            self.buildings,
            self.account.economy_speed,
            self._temperature_max,
            self.position,
            plasma,
            energy=1.0,
            **boosts,
        )
        self.hourly_potential = {"metal": pot_m, "crystal": pot_c, "deuterium": pot_d}
        metal, crystal, deuterium = planned_hourly(
            self.buildings,
            self.account.economy_speed,
            self._temperature_max,
            self.position,
            plasma,
            energy=ratio,
            **boosts,
        )
        self.energy = {"produced": produced, "used": used}
        self.hourly = {"metal": metal, "crystal": crystal, "deuterium": deuterium}
        self.production_game = {"metal": float(metal), "crystal": float(crystal), "deuterium": float(deuterium)}

    def potential_hourly(self) -> dict[str, int]:
        """Tempo wzrostu kupki ze wzoru eko — przed bramką magazynu."""
        if self.hourly:
            return {
                "metal": int(self.hourly.get("metal") or 0),
                "crystal": int(self.hourly.get("crystal") or 0),
                "deuterium": int(self.hourly.get("deuterium") or 0),
            }
        return {
            "metal": int(self.production_game.get("metal") or 0),
            "crystal": int(self.production_game.get("crystal") or 0),
            "deuterium": int(self.production_game.get("deuterium") or 0),
        }

    def effective_hourly(self) -> dict[str, int]:
        """Ile naprawdę wpada: 0 gdy stock >= magazyn (także nadmiar z transportu)."""
        pot = self.potential_hourly()
        stock = {"metal": self.metal, "crystal": self.crystal, "deuterium": self.deuterium}
        return {
            key: 0
            if int(self.storage.get(key) or 0) > 0 and stock[key] >= int(self.storage.get(key) or 0)
            else pot[key]
            for key in ("metal", "crystal", "deuterium")
        }

    def catch_up(self, t0: float, t1: float) -> None:
        """
        Lokalny przyrost kupki od t0 do t1 (tempo ze wzoru eko / hourly).
        Ułamki w `_resource_frac` — krótkie kroki nie gubią produkcji/h.
        Sync paska robi `snap_stocks` i nadpisuje kupkę; stąd catch_up tylko między syncami.
        """
        self.drop_stale_ship_queue(t1 if t1 > 0 else time.time())
        if t1 <= t0:
            return
        # Kolejka FŻ po data-end+3 s: dopisz poziom, zanim oś / dosył wezmą stary stan.
        from backend.bot.game.lifeforms.planner import expire_lf_queues

        expire_lf_queues(self, now=t1)
        self.ensure_running_paid(t0)
        # Paid z końcem już za nami (zegar przeskoczył) — dopisz poziom.
        still: list[dict[str, Any]] = []
        for i, row in enumerate(self.build_queue or []):
            end = float(row.get("end") or 0)
            if self.row_is_paid(row, i, t0) and 0 < end <= t0:
                self.set_building(row["id"], row["to"])
                continue
            still.append(row)
        self.build_queue = still
        # Float + ułamek z poprzedniego kroku.
        stock = {
            "metal": float(self.metal) + float(self._resource_frac.get("metal") or 0),
            "crystal": float(self.crystal) + float(self._resource_frac.get("crystal") or 0),
            "deuterium": float(self.deuterium) + float(self._resource_frac.get("deuterium") or 0),
        }
        rate = self.potential_hourly()
        storage = {
            "metal": float(self.storage.get("metal") or 0),
            "crystal": float(self.storage.get("crystal") or 0),
            "deuterium": float(self.storage.get("deuterium") or 0),
        }
        # Tylko slot 1 z gry: surowce już zdjęte, czas z DOM.
        pending = [
            row
            for i, row in enumerate(self.build_queue)
            if self.row_is_paid(row, i, t0) and float(row.get("end") or 0) > 0 and t0 < float(row["end"]) <= t1
        ]
        pending.sort(key=lambda row: float(row["end"]))
        marks = [float(row["end"]) for row in pending]
        marks.append(t1)
        cursor = t0
        for mark in marks:
            step = max(0.0, mark - cursor)
            for key in stock:
                cap = storage[key]
                if not step or rate[key] <= 0:
                    continue
                if cap > 0 and stock[key] >= cap:
                    continue
                grown = stock[key] + rate[key] * step / 3600.0
                stock[key] = min(cap, grown) if cap > 0 else grown
            done = [row for row in pending if float(row["end"]) <= mark + 0.001]
            for row in done:
                pending.remove(row)
                self.set_building(row["id"], row["to"])
            if done:
                rate = self.potential_hourly()
                storage = {
                    "metal": float(self.storage.get("metal") or 0),
                    "crystal": float(self.storage.get("crystal") or 0),
                    "deuterium": float(self.storage.get("deuterium") or 0),
                }
            cursor = mark
        for key in ("metal", "crystal", "deuterium"):
            whole = int(stock[key])
            self._resource_frac[key] = max(0.0, stock[key] - whole)
            if key == "metal":
                self.metal = whole
            elif key == "crystal":
                self.crystal = whole
            else:
                self.deuterium = whole
        kept: list[dict[str, Any]] = []
        for i, row in enumerate(self.build_queue):
            if not self.row_is_paid(row, i, t1):
                kept.append(row)
                continue
            if float(row.get("end") or 0) > t1:
                kept.append(row)
        self.build_queue = kept[:5]
        self.resources_at = t1
        # Poprzedni zszedł, następny ma surowce → gra już go odpala i zdejmuje koszt.
        self.try_start_next_queued(t1)

    def advance_account_clock(self, t0: float, t1: float) -> None:
        self.catch_up(t0, t1)

    def _queue_for_panel(self) -> list[dict[str, Any]]:
        """Kolejka do WWW: unpaid mają koszt (płatność przy starcie)."""
        unpaid: dict[tuple[int, int], dict[str, Any]] = {}
        for step in self.unpaid_build_steps():
            key = (int(step.get("item_id") or 0), int(step.get("to_level") or 0))
            unpaid[key] = step
        out: list[dict[str, Any]] = []
        now = time.time()
        for i, row in enumerate(self.build_queue):
            item = dict(row)
            if self.row_is_paid(row, i, now):
                item["paid"] = True
                out.append(item)
                continue
            step = unpaid.get((int(item.get("id") or 0), int(item.get("to") or 0)))
            if step:
                item["metal"] = int(step.get("metal") or 0)
                item["crystal"] = int(step.get("crystal") or 0)
                item["deuterium"] = int(step.get("deuterium") or 0)
                item["seconds"] = int(step.get("seconds") or 0)
            out.append(item)
        return out

    def building_cost(self, item_id: int, to_level: int | None = None) -> dict[str, int]:
        """Koszt i czas jednego następnego poziomu (albo wskazanego)."""
        current = self.level(item_id)
        target = current + 1 if to_level is None else int(to_level)
        return upgrade(
            item_id,
            current,
            target,
            robotics=self.level(14),
            nanite=self.level(15),
            speed=self.account.economy_speed,
        )

    def to_dict(self) -> dict[str, Any]:
        from backend.bot.game.account.times import planet_time_fields, stamp_queue

        data = {
            "id": self.id,
            "name": self.name,
            "galaxy": self.galaxy,
            "system": self.system,
            "position": self.position,
            "diameter": self.diameter,
            "fields": {"used": self.fields_used, "total": self.fields_total},
            "buildings": dict(self.buildings),
            "ships": dict(self.ships),
            "ships_at": float(self.ships_at or 0),
            "ships_ver": int(self.ships_ver or 0),
            "speciesBuildings": dict(self.species_buildings),
            "resources": {
                "metal": self.metal,
                "crystal": self.crystal,
                "deuterium": self.deuterium,
                "energy": self.energy_left,
            },
            "baseProduction": dict(self.base_production),
            "production": dict(self.production_game),
            "production_seen": dict(self.production_seen) if self.production_seen else None,
            "temperature_max": self._temperature_max,
            "lifeform": dict(self.lifeform),
            "item_boost": dict(self.item_boost),
            # UI „Potencjał /h” = pełna energia; „aktualna” = wzór + energia + bramka magazynu.
            "hourly": self.hourly_potential or self.hourly,
            "effective": self.effective_hourly(),
            "energy_calc": self.energy,
            "storage": dict(self.storage),
            "storage_seen": dict(self.storage_seen) if self.storage_seen else None,
            "build_queue": self._queue_for_panel(),
            "build_goals": [dict(row) for row in self.build_goals],
            "frozen_queue": self.frozen_queue_cost(),
            "ship_queue": [dict(row) for row in self.ship_queue],
            "sat_hold_qty": int(getattr(self, "sat_hold_qty", 0) or 0),
            "sat_hold_until": float(getattr(self, "sat_hold_until", 0) or 0),
            "resources_at": self.resources_at,
            "bar_at": self.bar_at,
            "landed_keys": list(self.landed_keys),
            "prev_bar_at": self.prev_bar_at,
            "prev_bar": dict(self.prev_bar),
            "pending_lands": [dict(row) for row in self.pending_lands],
            "supplies_at": self.supplies_at,
            "supplies_scanned": bool(self.supplies_scanned),
            "facilities_scanned": bool(self.facilities_scanned),
            "lf_race": self.lf_race,
            "lf_race_name": _lf_race_name(self.lf_race),
            "lf_population": int(self.lf_population),
            "lf_food": int(self.lf_food),
            "lf_buildings": dict(self.lf_buildings),
            "lf_building_queue": _lf_queue_dump(self.lf_building_queue),
            "lf_technologies": {
                slot: dict(row) for slot, row in self.lf_technologies.items()
            },
            "lf_research_queue": _lf_queue_dump(self.lf_research_queue),
            "lf_tier_populations": dict(self.lf_tier_populations),
            "lf_scanned_at": float(self.lf_scanned_at or 0),
            "lf_building_rows": _lf_building_rows(self.lf_buildings),
            "lf_tech_rows": _lf_tech_rows(self.lf_technologies),
            "lf_autobuild": bool(self.lf_autobuild),
            "lf_target_housing": int(self.lf_target_housing),
            "lf_target_lab": int(self.lf_target_lab),
            "lf_target_t2": int(self.lf_target_t2),
            "lf_target_tier": str(self.lf_target_tier or ""),
            "lf_caps_override": bool(self.lf_caps_override),
            "lf_caps_effective": _lf_caps_effective(self),
            "lf_auto_research_target": int(self.lf_auto_research_target),
            "lf_goals": [dict(row) for row in (self.lf_goals or [])],
            "resource_frac": {
                "metal": float(self._resource_frac.get("metal") or 0),
                "crystal": float(self._resource_frac.get("crystal") or 0),
                "deuterium": float(self._resource_frac.get("deuterium") or 0),
            },
        }
        data.update(planet_time_fields(self))
        data["build_queue"] = stamp_queue(data.get("build_queue"))
        if data.get("lf_building_queue") is not None:
            data["lf_building_queue"] = stamp_queue(data.get("lf_building_queue"))
        if data.get("lf_research_queue") is not None:
            data["lf_research_queue"] = stamp_queue(data.get("lf_research_queue"))
        return data


class Moon:
    """Własny księżyc konta: tożsamość z paska + kupka / statki ze skanu."""

    def __init__(self, raw: dict[str, Any] | None = None) -> None:
        data = raw if isinstance(raw, dict) else {}
        pid = str(data.get("planet_id") or data.get("id") or "").strip()
        self.planet_id = pid
        self.name = str(data.get("name") or "")
        self.coords = str(data.get("coords") or "").strip().strip("[]").replace(" ", "")
        self.parent_planet_id = str(
            data.get("parent_planet_id") or data.get("parent_id") or ""
        ).strip()
        self.metal = _int(data.get("metal"))
        self.crystal = _int(data.get("crystal"))
        self.deuterium = _int(data.get("deuterium"))
        self.storage_metal = _int(data.get("storage_metal"))
        self.storage_crystal = _int(data.get("storage_crystal"))
        self.storage_deuterium = _int(data.get("storage_deuterium"))
        ships = data.get("ships")
        self.ships = (
            {str(key): _int(value) for key, value in ships.items()}
            if isinstance(ships, dict)
            else {}
        )
        self.scanned_at = _float(data.get("scanned_at"))
        self.at = _float(data.get("at") or data.get("scanned_at"))
        self.resources_at = _float(data.get("resources_at") or data.get("at") or data.get("scanned_at"))
        self.ver = max(0, _int(data.get("ver")))
        self.ships_at = _float(data.get("ships_at"))
        self.ships_ver = max(0, _int(data.get("ships_ver")))
        # Pola dolotu — ten sam kształt co dawny moon_stocks (widok API).
        self.prev_metal = _int(data.get("prev_metal"))
        self.prev_crystal = _int(data.get("prev_crystal"))
        self.prev_deuterium = _int(data.get("prev_deuterium"))
        self.prev_scanned_at = _float(data.get("prev_scanned_at"))
        keys = data.get("landed_keys") or []
        self.landed_keys = [str(k) for k in keys if str(k).strip()] if isinstance(keys, list) else []
        pending = data.get("pending_lands") or []
        self.pending_lands = (
            [dict(item) for item in pending if isinstance(item, dict)]
            if isinstance(pending, list)
            else []
        )

    def apply_stock_dict(self, raw: dict[str, Any] | None) -> None:
        """Nadpisz kupkę / skan, zostaw metadane gdy w raw ich nie ma."""
        data = raw if isinstance(raw, dict) else {}
        if data.get("name"):
            self.name = str(data.get("name") or "")
        coords = str(data.get("coords") or "").strip().strip("[]").replace(" ", "")
        if coords:
            self.coords = coords
        parent = str(data.get("parent_planet_id") or data.get("parent_id") or "").strip()
        if parent:
            self.parent_planet_id = parent
        if "metal" in data:
            self.metal = _int(data.get("metal"))
        if "crystal" in data:
            self.crystal = _int(data.get("crystal"))
        if "deuterium" in data:
            self.deuterium = _int(data.get("deuterium"))
        if "storage_metal" in data:
            self.storage_metal = _int(data.get("storage_metal"))
        if "storage_crystal" in data:
            self.storage_crystal = _int(data.get("storage_crystal"))
        if "storage_deuterium" in data:
            self.storage_deuterium = _int(data.get("storage_deuterium"))
        ships = data.get("ships")
        if isinstance(ships, dict):
            self.ships = {str(key): _int(value) for key, value in ships.items()}
        if "scanned_at" in data:
            self.scanned_at = _float(data.get("scanned_at"))
        if "at" in data:
            self.at = _float(data.get("at"))
        elif "scanned_at" in data:
            self.at = _float(data.get("scanned_at"))
        if "resources_at" in data:
            self.resources_at = _float(data.get("resources_at"))
        elif "at" in data or "scanned_at" in data:
            self.resources_at = float(self.at or self.scanned_at or 0)
        if "ver" in data:
            self.ver = max(0, _int(data.get("ver")))
        if "ships_at" in data:
            self.ships_at = _float(data.get("ships_at"))
        if "ships_ver" in data:
            self.ships_ver = max(0, _int(data.get("ships_ver")))
        if "prev_metal" in data:
            self.prev_metal = _int(data.get("prev_metal"))
        if "prev_crystal" in data:
            self.prev_crystal = _int(data.get("prev_crystal"))
        if "prev_deuterium" in data:
            self.prev_deuterium = _int(data.get("prev_deuterium"))
        if "prev_scanned_at" in data:
            self.prev_scanned_at = _float(data.get("prev_scanned_at"))
        if "landed_keys" in data:
            keys = data.get("landed_keys") or []
            self.landed_keys = [str(k) for k in keys if str(k).strip()] if isinstance(keys, list) else []
        if "pending_lands" in data:
            pending = data.get("pending_lands") or []
            self.pending_lands = (
                [dict(item) for item in pending if isinstance(item, dict)]
                if isinstance(pending, list)
                else []
            )

    def apply_meta(self, *, name: str = "", coords: str = "", parent_planet_id: str = "") -> bool:
        """Z paska: nazwa, koordy, rodzic. True gdy coś się zmieniło."""
        changed = False
        want_name = str(name or "").strip()
        want_coords = str(coords or "").strip().strip("[]").replace(" ", "")
        want_parent = str(parent_planet_id or "").strip()
        if want_name and self.name != want_name:
            self.name = want_name
            changed = True
        if want_coords and self.coords != want_coords:
            self.coords = want_coords
            changed = True
        if want_parent and self.parent_planet_id != want_parent:
            self.parent_planet_id = want_parent
            changed = True
        return changed

    def to_dict(self) -> dict[str, Any]:
        from backend.bot.game.account.times import moon_time_fields

        data = {
            "planet_id": self.planet_id,
            "name": self.name,
            "coords": self.coords,
            "parent_planet_id": self.parent_planet_id,
            "metal": int(self.metal),
            "crystal": int(self.crystal),
            "deuterium": int(self.deuterium),
            "storage_metal": int(self.storage_metal),
            "storage_crystal": int(self.storage_crystal),
            "storage_deuterium": int(self.storage_deuterium),
            "ships": dict(self.ships),
            "scanned_at": float(self.scanned_at or 0),
            "at": float(self.at or self.scanned_at or 0),
            "resources_at": float(self.resources_at or self.at or self.scanned_at or 0),
            "ver": int(self.ver or 0),
            "ships_at": float(self.ships_at or 0),
            "ships_ver": int(self.ships_ver or 0),
            "prev_metal": int(self.prev_metal),
            "prev_crystal": int(self.prev_crystal),
            "prev_deuterium": int(self.prev_deuterium),
            "prev_scanned_at": float(self.prev_scanned_at or 0),
            "landed_keys": list(self.landed_keys),
            "pending_lands": [dict(row) for row in self.pending_lands],
        }
        data.update(moon_time_fields(self))
        return data

    def to_stock_dict(self) -> dict[str, Any]:
        """Widok moon_stocks / hub_stock dla API i starego kodu."""
        row = self.to_dict()
        row["id"] = self.planet_id
        return row


class MoonStocksView(dict):
    """moon_stocks jako widok na Account.moons — zapis idzie do Moon."""

    def __init__(self, account: Any) -> None:
        super().__init__()
        self._account = account
        self.refresh()

    def refresh(self) -> None:
        super().clear()
        for mid, moon in (self._account.moons or {}).items():
            super().__setitem__(str(mid), moon.to_stock_dict())

    def __setitem__(self, key: Any, value: Any) -> None:
        pid = str(key or "").strip()
        if not pid:
            return
        write_moon_stock(self._account, pid, value if isinstance(value, dict) else {})

    def __delitem__(self, key: Any) -> None:
        pid = str(key or "").strip()
        if pid in self._account.moons:
            del self._account.moons[pid]
        super().pop(pid, None)
        refresh_moon_views(self._account)


class Account:
    def __init__(self) -> None:
        self.player_id = ""
        self.player_name = ""
        self.player_class = "none"
        self.alliance_trader = False
        self.officers = {name: False for name in _OFFICERS}
        self.researches: dict[str, int] = {}
        self.research_queue: list[dict[str, Any]] = []
        self.research_plan: list[dict[str, Any]] = []
        self.research_scanned_at = 0.0
        self.universe: dict[str, Any] = {}
        self.universe_scanned_at = 0.0
        self.economy_speed = 1.0
        self.planets: dict[str, Planet] = {}
        # Planety zniknięte z paska w grze — pełny zapis, przywracane gdy wrócą.
        self.archived_planets: dict[str, dict[str, Any]] = {}
        self.exported_at = ""
        self.imported_at = ""
        self.resources_at = 0.0
        # Ostatni odczyt górnego paska surowców; bar_interval_s = wylosowana przerwa do następnego.
        self.bar_synced_at = 0.0
        self.bar_interval_s = 180
        # Księżyce konta — źródło prawdy (tożsamość + kupka).
        self.moons: dict[str, Moon] = {}
        # Widoki API: moon_stocks = Account.moons, hub_stock = moons[active_hub_id].
        self._moon_stocks_view = MoonStocksView(self)
        self._hub_stock: dict[str, Any] = {}
        # Auto-hub: aktywny księżyc + FS księżyc→księżyc (trwałe w account.json).
        self.active_hub_id: str | None = None
        self.hub_fs_target_id: str | None = None
        self.hub_fs_eta_ts: float | None = None
        # Lecące TAM + planety do syncu paska (dawniej runtime/pending_transports.json).
        self.pending_transports: dict[str, Any] = blank_pending_transports()
        # Plany Alarmowego FS: event_id → okno ucieczki (przeżywa restart).
        self.alarm_fs_plans: dict[str, dict[str, Any]] = {}
        # Limity slotów z Floty (dawniej runtime/fleet_slots.json).
        self.fleet_slots: dict[str, Any] = blank_fleet_slots()
        # Ostatnie paczki dosyłu (dawniej runtime/dispatch_last.json).
        self.dispatch_last: dict[str, Any] = {}
        # Stan fali ekspo — restart nie gubi przerwy / fill_remaining.
        self.expedition_state: dict[str, Any] = blank_expedition_state()
        # Czekanie na deuter: origin_id → need_deut + fuel_wait_until.
        self.fuel_wait: dict[str, dict[str, Any]] = {}
        # Ostatnie #consumption jednej floty ekspo — przeżywa restart.
        self.last_expo_consumption: dict[str, Any] = {}
        # Ciągły FS: postój / partner / okno dosyłu (odtwarzane z flot i księżyców).
        self.continuous_fs_state: dict[str, Any] = {}
        # Odkrycia FŻ: kursory układów i liczniki — restart nic nie gubi.
        self.lf_discovery_state: dict[str, Any] = blank_lf_discovery_state()
        # Artefakty FŻ są wspólne dla konta (pasek na lfresearch).
        self.lf_artifacts = 0
        self.lf_artifacts_cap = 0

    def officer(self, name: str) -> bool:
        return bool(self.officers.get(name))

    @property
    def commanding_staff(self) -> bool:
        return all(self.officers.values())

    def research(self, item_id: int) -> int:
        return _int(self.researches.get(str(item_id)))

    def set_research(self, item_id: int, level: int) -> None:
        self.researches[str(int(item_id))] = max(0, int(level))

    def planet(self, planet_id: str) -> Planet | None:
        return self.planets.get(str(planet_id))

    def moon(self, moon_id: str) -> Moon | None:
        return self.moons.get(str(moon_id))

    @property
    def moon_stocks(self) -> dict[str, dict[str, Any]]:
        return self._moon_stocks_view

    @moon_stocks.setter
    def moon_stocks(self, raw: Any) -> None:
        stocks = copy_moon_stocks(raw)
        kept: dict[str, Moon] = {}
        for pid, row in stocks.items():
            prev = self.moons.get(pid)
            body = dict(row)
            body.setdefault("planet_id", pid)
            if prev is not None:
                if not body.get("name"):
                    body["name"] = prev.name
                if not body.get("coords"):
                    body["coords"] = prev.coords
                if not body.get("parent_planet_id") and not body.get("parent_id"):
                    body["parent_planet_id"] = prev.parent_planet_id
            kept[pid] = Moon(body)
        self.moons = kept
        refresh_moon_views(self)

    @property
    def hub_stock(self) -> dict[str, Any]:
        return self._hub_stock

    @hub_stock.setter
    def hub_stock(self, raw: Any) -> None:
        stock = copy_hub_stock(raw)
        self._hub_stock = stock
        hid = str(stock.get("id") or "").strip()
        if not hid or not stock:
            return
        moon = self.moons.get(hid)
        body = dict(stock)
        body["planet_id"] = hid
        if moon is None:
            self.moons[hid] = Moon(body)
        else:
            moon.apply_stock_dict(body)
        refresh_moon_views(self)

    def to_dict(self) -> dict[str, Any]:
        from backend.bot.game.account.times import stamp_queue

        return {
            "player_id": self.player_id,
            "player_name": self.player_name,
            "player_class": self.player_class,
            "alliance_trader": self.alliance_trader,
            "officers": dict(self.officers),
            "researches": dict(self.researches),
            "research_queue": stamp_queue(self.research_queue),
            "research_plan": [dict(row) for row in self.research_plan],
            "research_scanned_at": self.research_scanned_at,
            "universe": dict(self.universe or {}),
            "universe_scanned_at": self.universe_scanned_at,
            "economy_speed": self.economy_speed,
            "exported_at": self.exported_at,
            "imported_at": self.imported_at,
            "resources_at": self.resources_at,
            "bar_synced_at": self.bar_synced_at,
            "bar_interval_s": int(self.bar_interval_s or 180),
            "planets": {pid: planet.to_dict() for pid, planet in self.planets.items()},
            "archived_planets": {
                pid: dict(row) for pid, row in self.archived_planets.items()
            },
            "moons": {mid: moon.to_dict() for mid, moon in self.moons.items()},
            "active_hub_id": self.active_hub_id or "",
            "hub_fs_target_id": self.hub_fs_target_id or "",
            "hub_fs_eta_ts": float(self.hub_fs_eta_ts or 0) or None,
            "pending_transports": copy_pending_transports(self.pending_transports),
            "alarm_fs_plans": copy_alarm_fs_plans(self.alarm_fs_plans),
            "fleet_slots": copy_fleet_slots(self.fleet_slots),
            "dispatch_last": copy_dispatch_last(self.dispatch_last),
            "expedition_state": copy_expedition_state(self.expedition_state),
            "fuel_wait": copy_fuel_wait(self.fuel_wait),
            "last_expo_consumption": copy_last_expo_consumption(self.last_expo_consumption),
            "continuous_fs_state": copy_continuous_fs_state(self.continuous_fs_state),
            "lf_discovery_state": copy_lf_discovery_state(self.lf_discovery_state),
            "lf_artifacts": int(self.lf_artifacts or 0),
            "lf_artifacts_cap": int(self.lf_artifacts_cap or 0),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Account:
        account = cls()
        account.player_id = str(raw.get("player_id") or "")
        account.player_name = str(raw.get("player_name") or "")
        account.player_class = normalize_player_class(raw.get("player_class") or "none")
        account.alliance_trader = bool(raw.get("alliance_trader"))
        officers = raw.get("officers") or {}
        account.officers = {name: bool(officers.get(name)) for name in _OFFICERS}
        account.researches = {str(key): _int(value) for key, value in (raw.get("researches") or {}).items()}
        account.research_queue = unique_research_queue(_queue_rows(raw.get("research_queue")))
        from backend.bot.game.account.research_plan import normalize_plan

        account.research_plan = normalize_plan(raw.get("research_plan"))
        account.research_scanned_at = _float(raw.get("research_scanned_at"))
        uni_raw = raw.get("universe")
        account.universe = dict(uni_raw) if isinstance(uni_raw, dict) else {}
        account.universe_scanned_at = _float(raw.get("universe_scanned_at"))
        account.economy_speed = _float(raw.get("economy_speed"), 1.0) or 1.0
        account.exported_at = str(raw.get("exported_at") or "")
        account.imported_at = str(raw.get("imported_at") or "")
        account.resources_at = _float(raw.get("resources_at"))
        account.bar_synced_at = _float(raw.get("bar_synced_at"))
        gap = _int(raw.get("bar_interval_s"))
        account.bar_interval_s = gap if gap > 0 else 180
        for pid, planet_raw in (raw.get("planets") or {}).items():
            body = dict(planet_raw)
            body.setdefault("id", pid)
            account.planets[str(pid)] = Planet(body, account)
        for pid, planet_raw in (raw.get("archived_planets") or {}).items():
            if isinstance(planet_raw, dict):
                account.archived_planets[str(pid)] = dict(planet_raw)
        account.active_hub_id = _opt_id(raw.get("active_hub_id"))
        account.hub_fs_target_id = _opt_id(raw.get("hub_fs_target_id"))
        eta = raw.get("hub_fs_eta_ts")
        account.hub_fs_eta_ts = _float(eta) if eta not in (None, "", 0, 0.0) else None
        load_moons_into_account(account, raw)
        sync_hub_stock_from_moons(account)
        account.pending_transports = copy_pending_transports(raw.get("pending_transports"))
        account.alarm_fs_plans = copy_alarm_fs_plans(raw.get("alarm_fs_plans"))
        account.fleet_slots = copy_fleet_slots(raw.get("fleet_slots"))
        account.dispatch_last = copy_dispatch_last(raw.get("dispatch_last"))
        account.expedition_state = copy_expedition_state(raw.get("expedition_state"))
        account.fuel_wait = copy_fuel_wait(raw.get("fuel_wait"))
        account.last_expo_consumption = copy_last_expo_consumption(raw.get("last_expo_consumption"))
        account.continuous_fs_state = copy_continuous_fs_state(raw.get("continuous_fs_state"))
        account.lf_discovery_state = copy_lf_discovery_state(raw.get("lf_discovery_state"))
        account.lf_artifacts = max(0, _int(raw.get("lf_artifacts")))
        account.lf_artifacts_cap = max(0, _int(raw.get("lf_artifacts_cap")))
        return account

    def advance(self, now: float) -> None:
        """Pierwszy raz tylko stawia godzinę. Potem dociąga surowce i skończone budowy/badania."""
        if now <= 0:
            return
        for planet in self.planets.values():
            last = planet.resources_at or self.resources_at
            if last <= 0:
                planet.resources_at = now
                continue
            if now > last:
                planet.catch_up(last, now)
        from backend.bot.game.account.build_goals import prune_done
        from backend.bot.game.lifeforms.goals import prune_lf_goals

        for planet in self.planets.values():
            prune_done(planet)
            prune_lf_goals(planet)
        self._complete_research(now)
        self.resources_at = now

    def _complete_research(self, now: float) -> None:
        """Badanie wspólne dla konta: po end z gry dopisz poziom."""
        if not self.research_queue:
            return
        kept: list[dict[str, Any]] = []
        changed = False
        for row in self.research_queue:
            end = float(row.get("end") or 0)
            item_id = int(row.get("id") or 0)
            to_level = int(row.get("to") or 0)
            paid = bool(row.get("paid"))
            if paid and item_id and to_level and end > 0 and end <= now:
                current = self.research(item_id)
                if to_level > current:
                    self.set_research(item_id, to_level)
                    changed = True
                    logger.info(
                        "Badanie gotowe: %s %s → %s",
                        row.get("name") or item_id,
                        current,
                        to_level,
                    )
                continue
            kept.append(row)
        self.research_queue = kept
        if changed:
            for planet in self.planets.values():
                planet.recalc()


def blank_pending_transports() -> dict[str, Any]:
    return {"transports": {}, "needs_sync": []}


def blank_fleet_slots() -> dict[str, Any]:
    return {"fleet_max": 0, "expedition_max": 0, "at": 0.0, "ver": 0}


def blank_expedition_state() -> dict[str, Any]:
    return {
        "wave_started_at": 0.0,
        "wave_busy": False,
        "resend_ready_at": None,
        "fill_remaining": False,
        "slots_blocked_until": 0.0,
        "wait_until_seen_expo": False,
        "last_wave_at": 0.0,
        "next_wave_at": None,
        "sent": 0,
        "returned": 0,
    }


def copy_hub_stock(raw: Any) -> dict[str, Any]:
    """Kopia stanu huba — te same pola co dawny hub_stock.json."""
    if not isinstance(raw, dict) or not raw:
        return {}
    row = dict(raw)
    keys = row.get("landed_keys") or []
    row["landed_keys"] = [str(k) for k in keys if str(k).strip()] if isinstance(keys, list) else []
    pending = row.get("pending_lands") or []
    row["pending_lands"] = [dict(item) for item in pending if isinstance(item, dict)] if isinstance(pending, list) else []
    ships = row.get("ships")
    if isinstance(ships, dict):
        row["ships"] = {str(key): _int(value) for key, value in ships.items()}
    return row


def copy_moon_stocks(raw: Any) -> dict[str, dict[str, Any]]:
    """Kopia mapy księżyc → HubStock."""
    if not isinstance(raw, dict) or not raw:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, row in raw.items():
        pid = str(key or "").strip()
        if not pid:
            continue
        copied = copy_hub_stock(row)
        if not copied:
            continue
        copied["id"] = str(copied.get("id") or pid)
        out[pid] = copied
    return out


def _opt_id(raw: Any) -> str | None:
    text = str(raw or "").strip()
    return text or None


def moon_stocks_view(account: Account) -> dict[str, dict[str, Any]]:
    """Słownik moon_stocks z Account.moons."""
    out: dict[str, dict[str, Any]] = {}
    for mid, moon in (account.moons or {}).items():
        pid = str(mid or "").strip()
        if not pid or moon is None:
            continue
        out[pid] = moon.to_stock_dict()
    return out


def refresh_moon_views(account: Account) -> None:
    """Odśwież widoki moon_stocks i hub_stock po zmianie Account.moons."""
    view = getattr(account, "_moon_stocks_view", None)
    if isinstance(view, MoonStocksView):
        view.refresh()
    else:
        account._moon_stocks_view = MoonStocksView(account)
    hid = str(account.active_hub_id or "").strip()
    if not hid:
        hid = str((account._hub_stock or {}).get("id") or "").strip()
    if not hid and len(account.moons or {}) == 1:
        hid = str(next(iter(account.moons)))
    moon = account.moons.get(hid) if hid else None
    if moon is not None:
        account._hub_stock = moon.to_stock_dict()
        return
    if hid and isinstance(account._hub_stock, dict) and str(account._hub_stock.get("id") or "") == hid:
        return
    if not hid:
        account._hub_stock = {}


def load_moons_into_account(account: Account, raw: dict[str, Any] | None) -> bool:
    """Wczytaj księżyce tylko z Account.moons."""
    data = raw if isinstance(raw, dict) else {}
    loaded = False
    moons_raw = data.get("moons")
    if isinstance(moons_raw, dict) and moons_raw:
        for key, row in moons_raw.items():
            pid = str(key or "").strip()
            if not pid or not isinstance(row, dict):
                continue
            body = dict(row)
            body.setdefault("planet_id", pid)
            account.moons[pid] = Moon(body)
            loaded = True
    refresh_moon_views(account)
    return loaded


def migrate_moon_stocks_into_moons(account: Account) -> bool:
    """Stary account w RAM: moon_stocks → moons, gdy moons jeszcze puste."""
    if account.moons:
        return False
    stocks = moon_stocks_view(account) if account.moons else {}
    if not stocks:
        raw = getattr(account, "moon_stocks", None) or {}
        stocks = copy_moon_stocks(raw)
    if not stocks:
        return False
    for pid, row in stocks.items():
        body = dict(row)
        body.setdefault("planet_id", pid)
        account.moons[pid] = Moon(body)
    refresh_moon_views(account)
    return True


def migrate_hub_stock_into_moon_stocks(account: Account) -> bool:
    """Stary account.json: jeden hub_stock → moons[hub_id]."""
    if account.moons:
        refresh_moon_views(account)
        return False
    stock = copy_hub_stock(account.hub_stock)
    hid = str(stock.get("id") or "").strip()
    if not hid or not stock:
        return False
    body = dict(stock)
    body.setdefault("planet_id", hid)
    account.moons[hid] = Moon(body)
    if not account.active_hub_id:
        account.active_hub_id = hid
    refresh_moon_views(account)
    return True


def moon_stock_row(account: Account, moon_id: str) -> dict[str, Any]:
    """Kupka jednego księżyca. Pusty dict gdy jeszcze nie było skanu."""
    pid = str(moon_id or "").strip()
    if not pid:
        return {}
    moon = account.moons.get(pid) if getattr(account, "moons", None) else None
    if moon is not None:
        return moon.to_stock_dict()
    hub = copy_hub_stock(account.hub_stock)
    if str(hub.get("id") or "") == pid:
        return hub
    return {}


def write_moon_stock(account: Account, moon_id: str, row: dict[str, Any]) -> None:
    """Zapisz kupkę księżyca w Account.moons i odśwież widoki API."""
    pid = str(moon_id or "").strip()
    if not pid:
        return
    stock = copy_hub_stock(row)
    stock["id"] = pid
    stock["planet_id"] = pid
    moon = account.moons.get(pid)
    if moon is None:
        moon = Moon(stock)
        account.moons[pid] = moon
    else:
        moon.apply_stock_dict(stock)
        moon.planet_id = pid
    # Kupka bez at: weź scanned_at albo teraz. ver rośnie przy nowym zapisie kupki.
    if float(moon.at or 0) <= 0:
        moon.at = float(moon.scanned_at or 0) or time.time()
    if int(moon.ver or 0) <= 0:
        moon.ver = 1
    refresh_moon_views(account)


def sync_hub_stock_from_moons(account: Account) -> None:
    """hub_stock = moons[active_hub_id], żeby stare odczyty nie padły."""
    hid = str(account.active_hub_id or "").strip()
    if not hid:
        hid = str((account.hub_stock or {}).get("id") or "").strip()
    if not hid:
        refresh_moon_views(account)
        return
    moon = account.moons.get(hid)
    if moon is not None:
        if not account.active_hub_id:
            account.active_hub_id = hid
        refresh_moon_views(account)
        return
    hub = copy_hub_stock(account.hub_stock)
    if hub and str(hub.get("id") or "") == hid:
        body = dict(hub)
        body.setdefault("planet_id", hid)
        account.moons[hid] = Moon(body)
        refresh_moon_views(account)


def copy_alarm_fs_plans(raw: Any) -> dict[str, dict[str, Any]]:
    """Kopia planów ucieczki Alarm FS (event_id → plan)."""
    if not isinstance(raw, dict) or not raw:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, row in raw.items():
        eid = str(key or "").strip()
        if not eid or not isinstance(row, dict):
            continue
        item = dict(row)
        obj = item.get("object")
        if isinstance(obj, dict):
            item["object"] = dict(obj)
        target = item.get("target")
        if isinstance(target, dict):
            item["target"] = dict(target)
        watch = item.get("watch_landings")
        if isinstance(watch, dict):
            item["watch_landings"] = dict(watch)
        out[eid] = item
    return out


def copy_fleet_slots(raw: Any) -> dict[str, Any]:
    data = raw if isinstance(raw, dict) else {}
    return {
        "fleet_max": max(0, _int(data.get("fleet_max"))),
        "expedition_max": max(0, _int(data.get("expedition_max"))),
        "at": _float(data.get("at")),
        "ver": max(0, _int(data.get("ver"))),
    }


def copy_dispatch_last(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict) or not raw:
        return {}
    out: dict[str, Any] = {}
    for key, row in raw.items():
        pid = str(key or "").strip()
        if not pid or not isinstance(row, dict):
            continue
        item = dict(row)
        orders = item.get("orders")
        if isinstance(orders, list):
            item["orders"] = [dict(step) for step in orders if isinstance(step, dict)]
        out[pid] = item
    return out


def blank_lf_discovery_state() -> dict[str, Any]:
    return {
        "done_count": 0,
        "limit_count": 0,
        "last_origin_id": "",
        "origin_galaxy": 0,
        "origin_system": 0,
        "next_dir": "right",
        "right_system": 0,
        "left_system": 0,
        "cursors_started_at": 0.0,
        "status": "",
        "cooldown_until": 0.0,
        "last_run_at": 0.0,
        "wave_fleet_used": 0,
    }


def copy_lf_discovery_state(raw: Any) -> dict[str, Any]:
    data = blank_lf_discovery_state()
    if not isinstance(raw, dict) or not raw:
        return data
    data["done_count"] = max(0, _int(raw.get("done_count")))
    data["limit_count"] = max(0, _int(raw.get("limit_count")))
    data["last_origin_id"] = str(raw.get("last_origin_id") or "").strip()
    data["origin_galaxy"] = max(0, _int(raw.get("origin_galaxy")))
    data["origin_system"] = max(0, _int(raw.get("origin_system")))
    direction = str(raw.get("next_dir") or "right").strip().lower()
    data["next_dir"] = "left" if direction == "left" else "right"
    data["right_system"] = max(0, _int(raw.get("right_system")))
    data["left_system"] = max(0, _int(raw.get("left_system")))
    data["cursors_started_at"] = _float(raw.get("cursors_started_at"))
    data["status"] = str(raw.get("status") or "")
    data["cooldown_until"] = _float(raw.get("cooldown_until"))
    data["last_run_at"] = _float(raw.get("last_run_at"))
    data["wave_fleet_used"] = max(0, _int(raw.get("wave_fleet_used")))
    return data


def copy_fuel_wait(raw: Any) -> dict[str, dict[str, Any]]:
    from backend.bot.game.fleet.fuel_wait import copy_fuel_wait as _copy

    return _copy(raw)


def copy_last_expo_consumption(raw: Any) -> dict[str, Any]:
    from backend.bot.game.fleet.fuel_wait import copy_last_expo_consumption as _copy

    return _copy(raw)


def copy_continuous_fs_state(raw: Any) -> dict[str, Any]:
    from backend.bot.game.fleet.continuous_fs import copy_cycle_state

    return copy_cycle_state(raw)


def copy_expedition_state(raw: Any) -> dict[str, Any]:
    data = blank_expedition_state()
    if not isinstance(raw, dict) or not raw:
        return data
    data["wave_started_at"] = _float(raw.get("wave_started_at"))
    data["wave_busy"] = bool(raw.get("wave_busy"))
    ready = raw.get("resend_ready_at")
    data["resend_ready_at"] = _float(ready) if ready not in (None, "", 0, 0.0) else None
    data["fill_remaining"] = bool(raw.get("fill_remaining"))
    data["slots_blocked_until"] = _float(raw.get("slots_blocked_until"))
    data["wait_until_seen_expo"] = bool(raw.get("wait_until_seen_expo"))
    data["last_wave_at"] = _float(raw.get("last_wave_at") or raw.get("wave_started_at"))
    nxt = raw.get("next_wave_at")
    if nxt in (None, "", 0, 0.0):
        nxt = data.get("resend_ready_at")
    data["next_wave_at"] = _float(nxt) if nxt not in (None, "", 0, 0.0) else None
    data["sent"] = max(0, _int(raw.get("sent")))
    data["returned"] = max(0, _int(raw.get("returned")))
    return data


def copy_pending_transports(raw: Any) -> dict[str, Any]:
    """Kopia TAM w locie + lista needs_sync."""
    if not isinstance(raw, dict):
        return blank_pending_transports()
    trans = raw.get("transports")
    if not isinstance(trans, dict):
        trans = {}
    sync = raw.get("needs_sync")
    if not isinstance(sync, list):
        sync = []
    ids: list[str] = []
    seen: set[str] = set()
    for item in sync:
        pid = str(item or "").strip()
        if not pid or pid in seen:
            continue
        seen.add(pid)
        ids.append(pid)
    return {
        "transports": {str(k): dict(v) for k, v in trans.items() if isinstance(v, dict)},
        "needs_sync": ids,
    }


def _queue_rows(raw: Any) -> list[dict[str, Any]]:
    """
    Najwyżej 5 slotów.
    paid=True: aktywna w grze (surowce zdjęte, start/end z DOM).
    paid=False: w kolejce gry albo plan (koszt przy starcie).
    """
    if not isinstance(raw, list):
        return []
    rows = []
    now = time.time()
    for i, item in enumerate(raw[:5]):
        if not isinstance(item, dict):
            continue
        end = _float(item.get("end"))
        start = _float(item.get("start"))
        if "paid" in item:
            paid = bool(item.get("paid"))
        else:
            # Stary zapis bez flagi: end w przyszłości = opłacona z gry.
            paid = end > 0 and start > 0
        # Slot 0 z timerem w grze jest zawsze opłacony.
        if end > now and (i == 0 or start > 0):
            paid = True
        elif i == 0 and end > 0 and start > 0:
            paid = True
        rows.append({
            "id": _int(item.get("id")),
            "name": str(item.get("name") or ""),
            "to": _int(item.get("to")),
            "start": start,
            "end": end,
            "paid": paid,
        })
    return rows


def unique_research_queue(raw: Any) -> list[dict[str, Any]]:
    """Jedno badanie (id + poziom) tylko raz — skaner czasem łapie dwa cancelresearch."""
    rows = raw if isinstance(raw, list) else []
    seen: set[tuple[int, int]] = set()
    out: list[dict[str, Any]] = []
    for item in rows:
        if not isinstance(item, dict):
            continue
        key = (_int(item.get("id")), _int(item.get("to")))
        if key[0] <= 0 or key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


_LF_RACES = ("humans", "rocktal", "mecha", "kaelesh")


def _lf_cap(raw: Any, default: int) -> int:
    if raw is None or raw == "":
        return max(0, int(default))
    return max(0, _int(raw, default))


def _lf_race(raw: Any) -> str | None:
    text = str(raw or "").strip().lower()
    if text in _LF_RACES:
        return text
    return None


def _lf_race_name(race: str | None) -> str:
    from backend.bot.data.lifeforms import race_name_pl

    return race_name_pl(race)


def _lf_caps_effective(planet: Any) -> dict[str, Any]:
    from backend.bot.game.lifeforms.presets import effective_lf_caps

    return dict(effective_lf_caps(planet))


def _lf_level_map(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for key, value in raw.items():
        try:
            tech_id = int(key)
        except (TypeError, ValueError):
            continue
        if tech_id <= 0:
            continue
        out[str(tech_id)] = max(0, _int(value))
    return out


def _lf_tier_pops(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for key, value in raw.items():
        tier = _int(key)
        if tier < 1 or tier > 3:
            continue
        out[str(tier)] = max(0, _int(value))
    return out


def _lf_slot_map(raw: Any) -> dict[str, dict[str, Any]]:
    """Slot 1–18 → selected / empty / locked. Stary zapis {tech_id, level} = selected."""
    if not isinstance(raw, dict):
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        slot = _int(key)
        if slot < 1 or slot > 18:
            continue
        if not isinstance(value, dict):
            continue
        state = str(value.get("state") or "").strip().lower()
        tech_id = _int(value.get("tech_id") or value.get("id"))
        if state in ("locked", "empty"):
            out[str(slot)] = {"slot": slot, "state": state}
            continue
        if tech_id <= 0:
            continue
        race = str(value.get("race") or "").strip()
        if not race:
            from backend.bot.data.lifeforms import race_from_tech_id

            race = race_from_tech_id(tech_id) or ""
        out[str(slot)] = {
            "slot": slot,
            "state": "selected",
            "tech_id": tech_id,
            "race": race,
            "level": max(0, _int(value.get("level"))),
            "status": str(value.get("status") or ""),
        }
    return out


def _lf_queue_field(raw: dict[str, Any], key: str) -> list[dict[str, Any]] | None:
    """Brak pola → pusta lista. Jawne None (brak rasy) zostaje None."""
    if key in raw and raw.get(key) is None:
        return None
    return _lf_queue_rows(raw.get(key))


def _lf_queue_dump(rows: list[dict[str, Any]] | None) -> list[dict[str, Any]] | None:
    if rows is None:
        return None
    return [dict(row) for row in rows]


def _lf_queue_rows(raw: Any) -> list[dict[str, Any]]:
    """Aktywna budowa / badanie FŻ. Ten sam kształt co kolejka budynków."""
    if not isinstance(raw, list):
        return []
    rows: list[dict[str, Any]] = []
    now = time.time()
    for i, item in enumerate(raw[:5]):
        if not isinstance(item, dict):
            continue
        item_id = _int(item.get("id") or item.get("tech_id"))
        to_level = _int(item.get("to"))
        if item_id <= 0 or to_level <= 0:
            continue
        end = _float(item.get("end"))
        start = _float(item.get("start"))
        ready_at = _float(item.get("ready_at"))
        if ready_at <= 0 and end > 0:
            from backend.bot.game.lifeforms.planner import LF_QUEUE_BUFFER_S

            ready_at = end + LF_QUEUE_BUFFER_S
        if "paid" in item:
            paid = bool(item.get("paid"))
        else:
            paid = end > 0 and start > 0
        if end > now and (i == 0 or start > 0):
            paid = True
        rows.append(
            {
                "id": item_id,
                "name": str(item.get("name") or ""),
                "to": to_level,
                "start": start,
                "end": end,
                "ready_at": ready_at,
                "paid": paid,
            }
        )
    return rows


def _lf_building_rows(levels: dict[str, int]) -> list[dict[str, Any]]:
    from backend.bot.data.lifeforms import building_name

    rows: list[dict[str, Any]] = []
    for key, level in sorted(levels.items(), key=lambda item: int(item[0])):
        tech_id = _int(key)
        if tech_id <= 0:
            continue
        rows.append(
            {
                "id": tech_id,
                "name": building_name(tech_id) or str(tech_id),
                "level": max(0, _int(level)),
            }
        )
    return rows


def _lf_tech_rows(slots: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    from backend.bot.data.lifeforms import technology_name

    rows: list[dict[str, Any]] = []
    for key, row in sorted(slots.items(), key=lambda item: int(item[0])):
        slot = _int(key)
        tech_id = _int((row or {}).get("tech_id"))
        state = str((row or {}).get("state") or "selected")
        if slot < 1 or tech_id <= 0 or state != "selected":
            continue
        rows.append(
            {
                "slot": slot,
                "tier": ((slot - 1) // 6) + 1,
                "tech_id": tech_id,
                "race": str((row or {}).get("race") or ""),
                "name": technology_name(tech_id) or str(tech_id),
                "level": max(0, _int((row or {}).get("level"))),
                "status": str((row or {}).get("status") or ""),
                "state": "selected",
            }
        )
    return rows


def _ship_queue_rows(raw: Any) -> list[dict[str, Any]]:
    """Kolejka stoczni z boxu (satelity / statki w produkcji)."""
    if not isinstance(raw, list):
        return []
    rows = []
    for item in raw[:40]:
        if not isinstance(item, dict):
            continue
        item_id = _int(item.get("id"))
        qty = _int(item.get("quantity") or item.get("qty"))
        if not item_id or qty < 1:
            continue
        rows.append({
            "id": item_id,
            "name": str(item.get("name") or ""),
            "quantity": qty,
            "start": _float(item.get("start")),
            "end": _float(item.get("end")),
            "paid": True,
        })
    return rows


def economy_speed_from_base(base_metal: float, position: int) -> float:
    """Baza metalu = 30 · prędkość · premia pozycji. Premia jak w kalkulatorze produkcji."""
    from backend.bot.game.calc.production import position_factor

    factor = position_factor(1, position) or 1.0
    if base_metal <= 0 or factor <= 0:
        return 1.0
    return base_metal / (30.0 * factor)


def class_name(class_id: Any) -> str:
    return _CLASS.get(_int(class_id), "none")


def normalize_player_class(value: Any) -> str:
    """collector / general / discoverer; puste i nieznane → none."""
    raw = str(value or "").strip().lower()
    if not raw or raw in ("none", "0", "null"):
        return "none"
    if raw in ("1", "collector", "zbieracz", "collecter"):
        return "collector"
    if raw in ("2", "general", "generał", "generalist"):
        return "general"
    if raw in ("3", "discoverer", "explorer", "odkrywca"):
        return "discoverer"
    named = class_name(raw)
    if named != "none":
        return named
    return "none"
