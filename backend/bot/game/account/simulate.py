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
    """Źródło zleceń na oś — żywy plan eko z jednej osi."""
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
