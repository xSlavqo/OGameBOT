"""Etykiety planet i księżyców: nazwa z konta, nie numer pozycji."""

from __future__ import annotations

from typing import Any


def planet_label(planet: Any) -> str:
    name = str(getattr(planet, "name", "") or "").strip()
    if name:
        return name
    return str(getattr(planet, "id", "") or "")


def moon_label(account: Any, moon: Any) -> str:
    parent = None
    pid = str(getattr(moon, "parent_planet_id", "") or "")
    if pid and account is not None and hasattr(account, "planet"):
        parent = account.planet(pid)
    if parent is not None:
        base = planet_label(parent)
    else:
        base = str(getattr(moon, "name", "") or getattr(moon, "id", "") or "").strip()
    if not base:
        return ""
    if base.endswith("(k)"):
        return base
    return f"{base} (k)"


def rewrite_game_place(name: str) -> str:
    """Nazwa z listy ruchów: 002ksiezyc → 002 (k)."""
    text = str(name or "").strip()
    if not text:
        return ""
    compact = (
        text.replace(" ", "")
        .replace("ę", "e")
        .replace("Ę", "E")
        .replace("ż", "z")
        .replace("Ż", "Z")
    )
    low = compact.lower()
    if low.endswith("ksiezyc"):
        base = compact[: -len("ksiezyc")]
        if base.endswith("(k)"):
            return base
        if base:
            return f"{base} (k)"
    return text


def body_label(account: Any, body_id: str) -> str:
    bid = str(body_id or "")
    if not bid or account is None:
        return bid
    planet = account.planet(bid) if hasattr(account, "planet") else None
    if planet is not None:
        return planet_label(planet)
    moon = account.moon(bid) if hasattr(account, "moon") else None
    if moon is not None:
        return moon_label(account, moon)
    return bid
