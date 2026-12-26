"""Jedna pętla: planeta → Plan (orders + potem malowanie w schedule)."""

from __future__ import annotations

from typing import Any

from backend.bot.game.account.model import Planet
from backend.bot.game.account.planner import plan_orders


def simulate(
    planet: Planet,
    moment: float,
    *,
    limit: int | None = None,
    hub_fed: bool = False,
) -> list[dict[str, Any]]:
    """Źródło zleceń na oś — to samo co plan_orders."""
    return plan_orders(planet, moment, limit=limit, hub_fed=hub_fed)
