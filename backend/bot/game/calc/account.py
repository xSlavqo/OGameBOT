"""
Parametry konta do kalkulatora — z obiektów planet (runtime/account.json).

Badania (napędy, nadprzestrzeń) + klasa gracza z importu Origin.
Prędkości uniwersum: domyślne Universe (panel może nadpisać).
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

    return {
        "uni": Universe(),
        "drives": {
            "combustion": level(115),
            "impulse": level(117),
            "hyperspace": level(118),
        },
        "hyperspace_tech": level(114),
        "player_class": player_class if player_class != "none" else "none",
    }
