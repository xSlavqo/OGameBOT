"""
Parametry konta do kalkulatora — z obiektów planet (runtime/account.json).

Badania (napędy, nadprzestrzeń) + klasa gracza z importu Origin.
Prędkości uniwersum: skan overlay „Ustawienia serwera”, inaczej domyślne Universe.
"""

from __future__ import annotations

from typing import Any

from backend.bot.game.calc.flight import Universe


def flight_params() -> dict[str, Any]:
    """Gotowe argumenty do `flight(...)`. Brak konta → wartości domyślne."""
    from backend.bot.game.account.store import load_account

    account = load_account()

    def level(item_id: int) -> int:
        return account.research(item_id)

    player_class = account.player_class if account.player_class in (
        "collector",
        "general",
        "discoverer",
        "none",
    ) else "none"

    uni_raw = account.universe if isinstance(account.universe, dict) else {}

    def _f(key: str, default: float) -> float:
        try:
            n = float(uni_raw.get(key))
        except (TypeError, ValueError):
            return default
        return n if n > 0 else default

    def _i(key: str, default: int) -> int:
        try:
            n = int(uni_raw.get(key))
        except (TypeError, ValueError):
            return default
        return n if n > 0 else default

    uni = Universe(
        galaxies=_i("galaxies", 9),
        systems=_i("systems", 499),
        donut_galaxy=bool(uni_raw.get("donut_galaxy")),
        donut_system=bool(uni_raw.get("donut_system")),
        fleet_speed_peaceful=_f("fleet_speed_peaceful", 1),
        fleet_speed_war=_f("fleet_speed_war", 1),
        fleet_speed_holding=_f("fleet_speed_holding", 1),
        deuterium_factor=_f("deuterium_factor", 1),
    )
    return {
        "uni": uni,
        "drives": {
            "combustion": level(115),
            "impulse": level(117),
            "hyperspace": level(118),
        },
        "hyperspace_tech": level(114),
        "player_class": player_class if player_class != "none" else "none",
    }
