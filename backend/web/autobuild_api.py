"""Podgląd autobudowy: ostatni odczyt kolejki i plan dołożenia."""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.autobuild.status import build_status


def autobuild_plan() -> dict[str, Any]:
    return build_status()


def set_planet_enabled(planet_id: Any, on: bool) -> dict[str, Any]:
    """Włącza albo wyłącza autobudowę na jednej planecie. Reszta ustawień zostaje."""
    pid = str(planet_id or "").strip()
    if not pid:
        return {"ok": False, "message": "brak planety"}
    raw = settings.autobuild
    cfg = dict(raw) if isinstance(raw, dict) else {}
    planets = dict(cfg.get("planets") or {})
    planets[pid] = bool(on)
    cfg["planets"] = planets
    settings.autobuild = cfg
    return {"ok": True, "id": pid, "enabled": bool(on)}
