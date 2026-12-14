"""
Loty floty: odległość, prędkość, czas, paliwo, ładownia.

Odległość:  inne galaktyki 20000·Δg · inne układy 2700 + 95·Δs · ta sama pozycja-układ 1000 + 5·Δp · to samo miejsce 5
Czas (s):   (10 + 350000 / procent · √(10 · odległość / prędkość)) / prędkość floty świata, zaokrąglone
Paliwo:     Σ zużycie · ilość · odległość/35000 · (v/10 + 1)²,  v = 35000 / (czas·świat − 10) · √(10·odległość/prędkość statku)
            zużycie statku = ⌊baza · współczynnik deuteru świata⌋, Generał potem ⌊· 0,75⌋ (min 1)
            udział każdego typu min 1, zaokrąglona dopiero suma floty
Ładownia:   baza · (1 + 5%·hiperprzestrzeń + 25% Kolekcjoner dla transporterów + 20% Generał dla recyklera/pioniera)
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from backend.bot.game.calc.data import CARGO_SHIPS, COMBAT_SHIPS, DRIVE_BONUS, SHIP_CARGO, SHIP_DRIVES


@dataclass
class Universe:
    galaxies: int = 9
    systems: int = 499
    donut_galaxy: bool = False
    donut_system: bool = False
    fleet_speed_peaceful: float = 1
    fleet_speed_war: float = 1
    fleet_speed_holding: float = 1
    deuterium_factor: float = 1

    def fleet_speed(self, mission: str) -> float:
        return {
            "war": self.fleet_speed_war,
            "holding": self.fleet_speed_holding,
        }.get(mission, self.fleet_speed_peaceful)


def distance(a: tuple[int, int, int], b: tuple[int, int, int], uni: Universe) -> int:
    (g1, s1, p1), (g2, s2, p2) = a, b
    if g1 != g2:
        d = abs(g1 - g2)
        if uni.donut_galaxy:
            d = min(d, uni.galaxies - d)
        return 20_000 * d
    if s1 != s2:
        d = abs(s1 - s2)
        if uni.donut_system:
            d = min(d, uni.systems - d)
        return 2700 + 95 * d
    if p1 != p2:
        return 1000 + 5 * abs(p1 - p2)
    return 5


def _drive(ship_id: int, drives: dict[str, int]) -> tuple[str, int, int]:
    """(napęd, prędkość bazowa, zużycie) — ostatni wiersz, do którego mamy poziom napędu."""
    best = SHIP_DRIVES[ship_id][0]
    for row in SHIP_DRIVES[ship_id]:
        if drives.get(row[0], 0) >= row[1]:
            best = row
    return best[0], best[2], best[3]


def ship_speed(ship_id: int, drives: dict[str, int], *, player_class: str = "none") -> int:
    """
    drives = {"combustion": L, "impulse": L, "hyperspace": L}.
    Kolekcjoner: +100% bazy dla transporterów; Generał: +100% bazy dla bojowych, recyklera i pioniera.
    """
    drive, base, _fuel = _drive(ship_id, drives)
    bonus = DRIVE_BONUS[drive] * drives.get(drive, 0)
    if player_class == "collector" and ship_id in CARGO_SHIPS:
        bonus += 1
    if player_class == "general" and (ship_id in COMBAT_SHIPS or ship_id in (209, 219)) and ship_id != 214:
        bonus += 1
    return int(base * (1 + bonus))


def fleet_duration_s(dist: int, slowest_speed: int, *, percent: int = 100, uni_speed: float = 1) -> int:
    """`percent` = ustawienie prędkości 10…100 (Generał co 5)."""
    seconds = (10 + 350_000 / percent * math.sqrt(10 * dist / slowest_speed)) / uni_speed
    return round(seconds)


def flight(
    a: tuple[int, int, int],
    b: tuple[int, int, int],
    ships: dict[int, int],
    *,
    uni: Universe | None = None,
    drives: dict[str, int] | None = None,
    percent: int = 100,
    mission: str = "peaceful",
    player_class: str = "none",
    hyperspace_tech: int = 0,
) -> dict[str, int]:
    """Czas w jedną stronę (s), deuter i ładownia floty `ships` = {id_statku: ilość}."""
    uni = uni or Universe()
    drives = drives or {}
    ships = {sid: n for sid, n in ships.items() if n > 0}
    dist = distance(a, b, uni)
    uni_speed = uni.fleet_speed(mission)

    speeds = {sid: ship_speed(sid, drives, player_class=player_class) for sid in ships}
    slowest = min(speeds.values())
    seconds = fleet_duration_s(dist, slowest, percent=percent, uni_speed=uni_speed)

    fuel = 0.0
    for sid, count in ships.items():
        _drv, _base, consumption = _drive(sid, drives)
        consumption = max(1, math.floor(consumption * uni.deuterium_factor + 1e-9))
        if player_class == "general":
            consumption = max(1, math.floor(consumption * 0.75 + 1e-9))
        v = 35_000 / (seconds * uni_speed - 10) * math.sqrt(10 * dist / speeds[sid])
        fuel += max(1, consumption * count * dist / 35_000 * (v / 10 + 1) ** 2)

    cargo = 0
    for sid, count in ships.items():
        bonus = 0.05 * hyperspace_tech
        if player_class == "collector" and sid in CARGO_SHIPS:
            bonus += 0.25
        if player_class == "general" and sid in (209, 219):
            bonus += 0.2
        cargo += int(SHIP_CARGO.get(sid, 0) * (1 + bonus)) * count

    return {
        "distance": dist,
        "speed": slowest,
        "seconds": seconds,
        "deuterium": max(1, round(fuel)),
        "cargo": cargo,
    }
