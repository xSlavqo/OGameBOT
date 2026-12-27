"""Trzy niezależne źródła dosyłu: Budowa, FŻ, Badania."""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.queue_flags import planet_queue_enabled


def build_dispatch_on(planet_id: str) -> bool:
    """Eko + saty eko: globalna Autobudowa i planeta bez pauzy budowy."""
    if not bool(getattr(settings, "autobuild_enabled", False)):
        return False
    return planet_queue_enabled(planet_id)


def lf_dispatch_on(planet: Any) -> bool:
    """FŻ + saty energia_fz: global, ptaszek planety i cel/tier."""
    from backend.bot.game.lifeforms.dispatch import lf_axis_on

    return bool(lf_axis_on(planet))


def research_dispatch_on(account: Any) -> bool:
    """Dosył badań: checkbox Dosył badań i aktywny klik badań."""
    from backend.bot.game.account.research_plan import research_click_on

    if not bool(getattr(settings, "research_hub_enabled", False)):
        return False
    return bool(research_click_on(account))


def lab_research_dispatch_on(account: Any, planet_id: str) -> bool:
    """Badania dosyłamy tylko na planetę labu."""
    if not research_dispatch_on(account):
        return False
    from backend.bot.game.account.research_plan import lab_id

    return str(planet_id or "") == str(lab_id(account) or "")


def planet_dispatch_sources(account: Any, planet: Any) -> dict[str, bool]:
    pid = str(getattr(planet, "id", "") or "")
    return {
        "build": build_dispatch_on(pid),
        "lf": lf_dispatch_on(planet),
        "research": lab_research_dispatch_on(account, pid),
    }


def planet_has_dispatch_source(account: Any, planet: Any) -> bool:
    flags = planet_dispatch_sources(account, planet)
    return bool(flags["build"] or flags["lf"] or flags["research"])
