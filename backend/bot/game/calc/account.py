"""
Parametry konta do kalkulatora — z ostatniego skanu Imperium (runtime/empire.json).

Badania (napędy, nadprzestrzeń) + ustawienia uniwersum (prędkości flot, donut) + klasa gracza.
Liczba galaktyk/układów i współczynnik deuteru nie ma w tagach gry → domyślne 9 / 499 / 1.
"""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.json_io import load_file
from backend.bot.game.calc.flight import Universe
from backend.bot.game.empire.store import EMPIRE_PATH

_CLASSES = {"Kolekcjoner": "collector", "Generał": "general", "Odkrywca": "discoverer"}


def flight_params() -> dict[str, Any]:
    """Gotowe argumenty do `flight(a, b, ships, **flight_params())`. Brak skanu → wartości domyślne."""
    data = load_file(EMPIRE_PATH) or {}
    uni = data.get("universe") or {}
    planets = data.get("planets") or []
    research = planets[0].get("values", {}) if planets else {}

    def level(item_id: int) -> int:
        try:
            return int(research.get(str(item_id)) or 0)
        except (TypeError, ValueError):
            return 0

    return {
        "uni": Universe(
            donut_galaxy=bool(uni.get("donut_galaxy")),
            donut_system=bool(uni.get("donut_system")),
            fleet_speed_peaceful=uni.get("speed_fleet_peaceful") or 1,
            fleet_speed_war=uni.get("speed_fleet_war") or 1,
            fleet_speed_holding=uni.get("speed_fleet_holding") or 1,
        ),
        "drives": {"combustion": level(115), "impulse": level(117), "hyperspace": level(118)},
        "hyperspace_tech": level(114),
        "player_class": _CLASSES.get(uni.get("player_class") or "", "none"),
    }
