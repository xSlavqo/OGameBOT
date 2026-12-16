"""Planeta i konto trzymają dane do kalkulatora. Zapis pola przelicza produkcję.

Temperatura nie przychodzi z eksportu. Dopóki jej nie ma, godziny bierzemy z gry
(`production` w JSON), a wzór deuteru i satelit czeka.
"""

from __future__ import annotations

from typing import Any

from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.production import (
    crawler_energy_used,
    crawler_rate,
    energy_production_factor,
    energy_ratio,
    mine_energy,
    planned_hourly,
    storage_capacity,
    total_energy_produced,
)

_MINES = (1, 2, 3)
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
        self.buildings = {str(key): _int(value) for key, value in (raw.get("buildings") or {}).items()}
        self.ships = {str(key): _int(value) for key, value in (raw.get("ships") or {}).items()}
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
        self.energy: dict[str, int] | None = None
        self.storage: dict[str, int] = {}
        self.build_queue = _queue_rows(raw.get("build_queue"))
        self.resources_at = _float(raw.get("resources_at"))
        self.recalc()

    @property
    def temperature_max(self) -> int | None:
        return self._temperature_max

    @temperature_max.setter
    def temperature_max(self, value: int) -> None:
        self._temperature_max = int(value)
        self.recalc()

    def set_building(self, item_id: int | str, level: int) -> None:
        self.buildings[str(item_id)] = int(level)
        self.recalc()

    def set_resources(self, metal: int, crystal: int, deuterium: int) -> None:
        self.metal = int(metal)
        self.crystal = int(crystal)
        self.deuterium = int(deuterium)
        self.recalc()

    def level(self, item_id: int) -> int:
        return _int(self.buildings.get(str(item_id)))

    def recalc(self) -> None:
        """Magazyny zawsze. Godziny ze wzoru dopiero, gdy znamy temperaturę."""
        self.storage = {
            "metal": storage_capacity(self.level(22)),
            "crystal": storage_capacity(self.level(23)),
            "deuterium": storage_capacity(self.level(24)),
        }
        if self._temperature_max is None:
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
            sats=self.ships.get("212", 0),
            tmax=self._temperature_max,
            factor=factor,
        )
        crawlers = self.ships.get("217", 0)
        used = sum(mine_energy(mine, self.level(mine)) for mine in _MINES)
        used += crawler_energy_used(crawlers, self.level(1), self.level(2), self.level(3))
        ratio = energy_ratio(produced, used)
        crawler = crawler_rate(crawlers, self.level(1), self.level(2), self.level(3), geologist=geologist)
        metal, crystal, deuterium = planned_hourly(
            self.buildings,
            self.account.economy_speed,
            self._temperature_max,
            self.position,
            plasma,
            energy=ratio,
            geologist=geologist,
            staff=self.account.commanding_staff,
            collector=self.account.player_class == "collector",
            crawler=crawler,
            item_boosts=(self.item_boost["metal"], self.item_boost["crystal"], self.item_boost["deuterium"]),
            lifeform=(self.lifeform["metal"], self.lifeform["crystal"], self.lifeform["deuterium"]),
        )
        self.energy = {"produced": produced, "used": used}
        self.hourly = {"metal": metal, "crystal": crystal, "deuterium": deuterium}
        self.production_game = {"metal": float(metal), "crystal": float(crystal), "deuterium": float(deuterium)}

    def rates_for(self, levels: dict[str, int]) -> tuple[dict[str, int], dict[str, int]]:
        """Wydobycie i magazyny przy podanych poziomach, bez ruszania planety."""
        storage = {
            "metal": storage_capacity(_int(levels.get("22"))),
            "crystal": storage_capacity(_int(levels.get("23"))),
            "deuterium": storage_capacity(_int(levels.get("24"))),
        }
        if self._temperature_max is None:
            base = self.hourly or {
                "metal": int(self.production_game["metal"]),
                "crystal": int(self.production_game["crystal"]),
                "deuterium": int(self.production_game["deuterium"]),
            }
            return dict(base), storage
        saved = self.buildings
        self.buildings = {str(key): _int(value) for key, value in levels.items()}
        self.recalc()
        hourly, storage = dict(self.hourly or {}), dict(self.storage)
        self.buildings = saved
        self.recalc()
        return hourly, storage

    def resource_timeline(self, now: float) -> dict[str, Any]:
        """Kupka rośnie prostą, a po końcu budowy wchodzi nowy poziom i nowe wydobycie."""
        levels = dict(self.buildings)
        stock = {"metal": self.metal, "crystal": self.crystal, "deuterium": self.deuterium}
        rate, storage = self.rates_for(levels)
        coming = [row for row in self.build_queue if float(row["end"]) > now]
        coming.sort(key=lambda row: float(row["end"]))
        marks = [now]
        for row in coming:
            marks.append(float(row["end"]))
        # Osobny punkt, gdy kupka dobija do sufitu. Inaczej kreska uśrednia
        # wspinaczkę i postój i wygląda, jakby produkcja spadła.
        horizon = marks[-1] + 6 * 3600
        for key in stock:
            if rate[key] > 0 and stock[key] < storage[key]:
                horizon = max(horizon, now + (storage[key] - stock[key]) / rate[key] * 3600)
        horizon = min(horizon, now + 21 * 24 * 3600)
        if horizon <= now:
            horizon = now + 48 * 3600
        marks.append(horizon)

        points = []
        cursor = now
        queue_left = list(coming)
        while marks:
            mark = marks[0]
            for key in stock:
                if rate[key] <= 0 or stock[key] >= storage[key]:
                    continue
                hit = cursor + (storage[key] - stock[key]) / rate[key] * 3600
                if cursor + 1 < hit < mark - 1:
                    marks.insert(0, hit)
                    mark = hit
                    break
            marks.pop(0)
            if mark <= cursor:
                continue
            step = max(0.0, mark - cursor)
            for key in stock:
                if not step or rate[key] <= 0:
                    continue
                grown = stock[key] + rate[key] * step / 3600
                # Pod sufitem linia kładzie się na magazynie. Nad sufitem leci dalej,
                # żeby po budowie było widać, że nachylenie rośnie.
                if stock[key] < storage[key]:
                    stock[key] = min(storage[key], int(grown))
                else:
                    stock[key] = int(grown)
            done = [row for row in queue_left if float(row["end"]) <= mark + 0.5]
            for row in done:
                levels[str(row["id"])] = int(row["to"])
                queue_left.remove(row)
            if done:
                if self._temperature_max is not None:
                    rate, storage = self.rates_for(levels)
                else:
                    for row in done:
                        delta = row.get("hourly_delta") or [0, 0, 0]
                        rate["metal"] += _int(delta[0] if len(delta) > 0 else 0)
                        rate["crystal"] += _int(delta[1] if len(delta) > 1 else 0)
                        rate["deuterium"] += _int(delta[2] if len(delta) > 2 else 0)
                    storage = {
                        "metal": storage_capacity(_int(levels.get("22"))),
                        "crystal": storage_capacity(_int(levels.get("23"))),
                        "deuterium": storage_capacity(_int(levels.get("24"))),
                    }
            points.append({
                "h": round((mark - now) / 3600, 4),
                "metal": stock["metal"],
                "crystal": stock["crystal"],
                "deuterium": stock["deuterium"],
                "rate_metal": rate["metal"],
                "rate_crystal": rate["crystal"],
                "rate_deuterium": rate["deuterium"],
                "cap_metal": storage["metal"],
                "cap_crystal": storage["crystal"],
                "cap_deuterium": storage["deuterium"],
            })
            cursor = mark
        return {"from": now, "points": points}

    def catch_up(self, t0: float, t1: float) -> None:
        """Dociąga kupkę od ostatniego zapisu do t1. Skończona budowa zmienia tylko poziom."""
        if t1 <= t0:
            return
        stock = {"metal": self.metal, "crystal": self.crystal, "deuterium": self.deuterium}
        rate = dict(self.hourly or {
            "metal": int(self.production_game["metal"]),
            "crystal": int(self.production_game["crystal"]),
            "deuterium": int(self.production_game["deuterium"]),
        })
        storage = dict(self.storage)
        pending = [row for row in self.build_queue if t0 < float(row["end"]) <= t1]
        pending.sort(key=lambda row: float(row["end"]))
        marks = [float(row["end"]) for row in pending]
        marks.append(t1)
        cursor = t0
        for mark in marks:
            step = max(0.0, mark - cursor)
            for key in stock:
                if not step or rate[key] <= 0 or stock[key] >= storage[key]:
                    continue
                stock[key] = min(storage[key], int(stock[key] + rate[key] * step / 3600))
            done = [row for row in pending if float(row["end"]) <= mark + 0.001]
            for row in done:
                pending.remove(row)
                self.set_building(row["id"], row["to"])
            if done and self.hourly:
                rate = dict(self.hourly)
                storage = dict(self.storage)
            cursor = mark
        self.metal = stock["metal"]
        self.crystal = stock["crystal"]
        self.deuterium = stock["deuterium"]
        self.build_queue = [row for row in self.build_queue if float(row["end"]) > t1]
        self.resources_at = t1

    def advance_account_clock(self, t0: float, t1: float) -> None:
        self.catch_up(t0, t1)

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
        return {
            "id": self.id,
            "name": self.name,
            "galaxy": self.galaxy,
            "system": self.system,
            "position": self.position,
            "diameter": self.diameter,
            "fields": {"used": self.fields_used, "total": self.fields_total},
            "buildings": dict(self.buildings),
            "ships": dict(self.ships),
            "speciesBuildings": dict(self.species_buildings),
            "resources": {
                "metal": self.metal,
                "crystal": self.crystal,
                "deuterium": self.deuterium,
                "energy": self.energy_left,
            },
            "baseProduction": dict(self.base_production),
            "production": dict(self.production_game),
            "temperature_max": self._temperature_max,
            "lifeform": dict(self.lifeform),
            "item_boost": dict(self.item_boost),
            "hourly": self.hourly,
            "energy_calc": self.energy,
            "storage": dict(self.storage),
            "build_queue": [dict(row) for row in self.build_queue],
            "resources_at": self.resources_at,
        }


class Account:
    def __init__(self) -> None:
        self.player_id = ""
        self.player_name = ""
        self.player_class = "none"
        self.alliance_trader = False
        self.officers = {name: False for name in _OFFICERS}
        self.researches: dict[str, int] = {}
        self.economy_speed = 1.0
        self.planets: dict[str, Planet] = {}
        self.exported_at = ""
        self.resources_at = 0.0

    def officer(self, name: str) -> bool:
        return bool(self.officers.get(name))

    @property
    def commanding_staff(self) -> bool:
        return all(self.officers.values())

    def research(self, item_id: int) -> int:
        return _int(self.researches.get(str(item_id)))

    def planet(self, planet_id: str) -> Planet | None:
        return self.planets.get(str(planet_id))

    def to_dict(self) -> dict[str, Any]:
        return {
            "player_id": self.player_id,
            "player_name": self.player_name,
            "player_class": self.player_class,
            "alliance_trader": self.alliance_trader,
            "officers": dict(self.officers),
            "researches": dict(self.researches),
            "economy_speed": self.economy_speed,
            "exported_at": self.exported_at,
            "resources_at": self.resources_at,
            "planets": {pid: planet.to_dict() for pid, planet in self.planets.items()},
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> Account:
        account = cls()
        account.player_id = str(raw.get("player_id") or "")
        account.player_name = str(raw.get("player_name") or "")
        account.player_class = str(raw.get("player_class") or "none")
        account.alliance_trader = bool(raw.get("alliance_trader"))
        officers = raw.get("officers") or {}
        account.officers = {name: bool(officers.get(name)) for name in _OFFICERS}
        account.researches = {str(key): _int(value) for key, value in (raw.get("researches") or {}).items()}
        account.economy_speed = _float(raw.get("economy_speed"), 1.0) or 1.0
        account.exported_at = str(raw.get("exported_at") or "")
        account.resources_at = _float(raw.get("resources_at"))
        for pid, planet_raw in (raw.get("planets") or {}).items():
            body = dict(planet_raw)
            body.setdefault("id", pid)
            account.planets[str(pid)] = Planet(body, account)
        return account

    def advance(self, now: float) -> None:
        """Pierwszy raz tylko stawia godzinę. Potem dociąga surowce i skończone budowy."""
        last = self.resources_at
        if now <= 0:
            return
        for planet in self.planets.values():
            last = planet.resources_at or self.resources_at
            if last <= 0:
                planet.resources_at = now
                continue
            if now > last:
                planet.catch_up(last, now)
        self.resources_at = now


def _queue_rows(raw: Any) -> list[dict[str, Any]]:
    """Najwyżej 5 budów: pierwsza trwa, kolejne mają swój start i koniec."""
    if not isinstance(raw, list):
        return []
    rows = []
    for item in raw[:5]:
        if not isinstance(item, dict):
            continue
        rows.append({
            "id": _int(item.get("id")),
            "name": str(item.get("name") or ""),
            "to": _int(item.get("to")),
            "start": _float(item.get("start")),
            "end": _float(item.get("end")),
            "hourly_delta": list(item.get("hourly_delta") or []),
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
