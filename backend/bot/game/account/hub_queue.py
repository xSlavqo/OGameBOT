"""Hub tylko wykonuje zlecenia: priorytet + godzina, aż starczy puli."""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.calc.roi import metal_eq

_RES = ("metal", "crystal", "deuterium")
_PRIO = {"pilne": 0, "wysokie": 1, "sredni": 2, "niski": 3}


def eco_eq(planet: Planet) -> float:
    """Potencjał kopalń — nie 0 przy pełnym magu (to nie znaczy, że planeta goni)."""
    hourly = {}
    if hasattr(planet, "potential_hourly"):
        hourly = planet.potential_hourly() or {}
    if not hourly:
        hourly = planet.hourly or {}
    return metal_eq(
        int(hourly.get("metal") or 0),
        int(hourly.get("crystal") or 0),
        int(hourly.get("deuterium") or 0),
    )


def catching_up_ids(account: Account, hub: Any | None) -> set[str]:
    """Goni = eko metal_eq /h poniżej średniej kolonii (hub-planeta poza średnią)."""
    hub_planet = ""
    if hub is not None and not bool(getattr(hub, "is_moon", False)):
        hub_planet = str(getattr(hub, "id", "") or "")
    rows: list[tuple[float, str]] = []
    for planet in account.planets.values():
        if hub_planet and str(planet.id) == hub_planet:
            continue
        rows.append((eco_eq(planet), str(planet.id)))
    if not rows:
        return set()
    avg = sum(eq for eq, _ in rows) / float(len(rows))
    return {pid for eq, pid in rows if eq < avg - 1e-6}


def lab_planet_id(account: Account) -> str:
    """Planeta labu: ustawienie, inaczej najwyższy lab 31."""
    hid = str(getattr(settings, "research_lab_planet_id", "") or "").strip()
    if hid and account.planet(hid) is not None:
        return hid
    best = ""
    best_lab = -1
    for planet in account.planets.values():
        lab = int(planet.level(31) if hasattr(planet, "level") else 0)
        if lab > best_lab:
            best_lab = lab
            best = str(planet.id)
    return best


def priority_for(planet_id: str, catching: set[str], *, research: bool = False) -> str:
    if research:
        return "pilne"
    if str(planet_id) in catching:
        return "wysokie"
    return "sredni"


def hub_stock(account: Account, hub: Any | None) -> dict[str, int]:
    empty = {key: 0 for key in _RES}
    if hub is None:
        return empty
    from backend.bot.game.account.hub_scan import moon_hub_stock

    moon = moon_hub_stock(hub, account)
    if moon is not None:
        return moon
    planet = account.planet(str(getattr(hub, "id", "") or ""))
    if planet is None:
        parent = str(getattr(hub, "planet_id", "") or "")
        if parent:
            planet = account.planet(parent)
    if planet is None:
        return empty
    return {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }


def hub_reserve() -> dict[str, int]:
    return {
        "metal": max(0, int(getattr(settings, "dispatch_reserve_metal", 0) or 0)),
        "crystal": max(0, int(getattr(settings, "dispatch_reserve_crystal", 0) or 0)),
        "deuterium": max(0, int(getattr(settings, "dispatch_reserve_deuterium", 0) or 0)),
    }


def hub_pool(account: Account, hub: Any | None) -> dict[str, int]:
    stock = hub_stock(account, hub)
    reserve = hub_reserve()
    return {key: max(0, int(stock[key]) - int(reserve[key])) for key in _RES}


def planned_arrivals(dispatch: dict[str, Any]) -> dict[str, list[dict[str, Any]]]:
    """can_send → pik dolotu na osi (send_at + eta)."""
    out: dict[str, list[dict[str, Any]]] = {}
    for pid, row in (dispatch or {}).items():
        if not isinstance(row, dict) or not row.get("can_send"):
            continue
        if row.get("is_hub"):
            continue
        send_at = float(row.get("send_at") or 0)
        eta_s = float(row.get("eta_s") or 0)
        if send_at <= 0:
            continue
        arrive = send_at + max(0.0, eta_s)
        metal = int(row.get("metal") or 0)
        crystal = int(row.get("crystal") or 0)
        deuterium = int(row.get("deuterium") or 0)
        if metal + crystal + deuterium <= 0:
            continue
        out[str(pid)] = [
            {
                "at": arrive,
                "metal": metal,
                "crystal": crystal,
                "deuterium": deuterium,
                "label": "Dosył",
            }
        ]
    return out


def apply_queue(account: Account, rows: list[dict[str, Any]], hub: Any | None) -> None:
    """Nadaj priorytet i odrzuć to, na co nie starczy puli (od pilne w dół)."""
    catching = catching_up_ids(account, hub)
    research_on = bool(getattr(settings, "research_hub_enabled", False)) or (
        bool(getattr(settings, "autoresearch_enabled", False))
        and bool(getattr(account, "research_plan", None))
    )
    lab = lab_planet_id(account) if research_on else ""
    for row in rows:
        if row.get("is_hub"):
            row["priority"] = ""
            row["purpose"] = ""
            continue
        pid = str(row.get("planet_id") or "")
        is_lab = bool(lab) and pid == lab
        row["purpose"] = "research" if is_lab else ""
        row["priority"] = priority_for(pid, catching, research=is_lab)
    pool = hub_pool(account, hub)
    ranked = sorted(
        [row for row in rows if not row.get("is_hub")],
        key=lambda row: (
            _PRIO.get(str(row.get("priority") or "niski"), 9),
            float(row.get("send_at") or 0),
            str(row.get("name") or ""),
        ),
    )
    for row in ranked:
        if not row.get("can_send"):
            continue
        need = {key: int(row.get(key) or 0) for key in _RES}
        if need["metal"] + need["crystal"] + need["deuterium"] <= 0:
            continue
        if any(int(pool[key]) < int(need[key]) for key in _RES):
            row["skip_code"] = "pula"
            row["skip"] = "pula"
            row["can_send"] = False
            row["send_at"] = 0.0
            continue
        for key in _RES:
            pool[key] = int(pool[key]) - int(need[key])
