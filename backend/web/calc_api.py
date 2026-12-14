"""
API kalkulatora dla panelu www — dane konta ze skanu Imperium, liczenie wzorami z `bot.game.calc`.
"""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.json_io import load_file
from backend.bot.game.calc import flight, flight_params, ship_speed, unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.data import BUILDINGS, RESEARCH, SHIP_DRIVES, UNITS
from backend.bot.game.empire.store import EMPIRE_PATH

_IRN = 123


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _coords(text: Any) -> tuple[int, int, int] | None:
    parts = str(text or "").strip().strip("[]").split(":")
    if len(parts) != 3 or not all(p.strip().isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def _bodies(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Planety i księżyce: id, nazwa, współrzędne, poziomy (budynki, badania) i statki."""
    out = []
    for kind, items in (("planet", data.get("planets") or []), ("moon", data.get("moons") or [])):
        for body in items:
            values = body.get("values") or {}
            out.append({
                "id": str(body.get("id") or ""),
                "name": body.get("name") or "?",
                "coords": body.get("coordinates") or "",
                "moon": kind == "moon",
                "levels": {str(i): _int(values.get(str(i))) for i in (*BUILDINGS, *RESEARCH)},
                "ships": {str(i): _int(values.get(str(i))) for i in SHIP_DRIVES},
            })
    return out


def _lab_level(bodies: list[dict[str, Any]], body: dict[str, Any]) -> int:
    """Lab z siecią badań: lab tej planety + (poziom sieci) najwyższych labów z pozostałych."""
    irn = body["levels"].get(str(_IRN), 0)
    others = sorted(
        (b["levels"].get("31", 0) for b in bodies if not b["moon"] and b["id"] != body["id"]), reverse=True
    )
    return body["levels"].get("31", 0) + sum(others[:irn])


def calc_meta() -> dict[str, Any]:
    data = load_file(EMPIRE_PATH) or {}
    universe = data.get("universe") or {}
    params = flight_params()
    uni = params["uni"]
    return {
        "updated_at": data.get("updated_at"),
        "bodies": _bodies(data),
        "account": {
            "player_class": params["player_class"],
            "drives": params["drives"],
            "hyperspace_tech": params["hyperspace_tech"],
            "speed_economy": _int(universe.get("speed_economy"), 1) or 1,
            "fleet_speed": {
                "peaceful": uni.fleet_speed_peaceful,
                "war": uni.fleet_speed_war,
                "holding": uni.fleet_speed_holding,
            },
            "donut_galaxy": uni.donut_galaxy,
            "donut_system": uni.donut_system,
        },
        "items": {
            "buildings": [{"id": i, "name": v[1]} for i, v in BUILDINGS.items()],
            "research": [{"id": i, "name": v[1]} for i, v in RESEARCH.items()],
            "units": [{"id": i, "name": v[1]} for i, v in UNITS.items()],
        },
        "ships": [
            {"id": i, "name": UNITS[i][1], "speed": ship_speed(i, params["drives"], player_class=params["player_class"])}
            for i in SHIP_DRIVES
        ],
    }


def calc_flight(body: dict[str, Any]) -> dict[str, Any]:
    a, b = _coords(body.get("from")), _coords(body.get("to"))
    if not a or not b:
        return {"ok": False, "message": "złe współrzędne (format G:S:P)"}
    ships = {_int(sid): _int(n) for sid, n in (body.get("ships") or {}).items() if _int(sid) in SHIP_DRIVES}
    ships = {sid: n for sid, n in ships.items() if n > 0}
    if not ships:
        return {"ok": False, "message": "podaj liczbę statków"}
    mission = str(body.get("mission") or "peaceful")
    params = flight_params()
    step = 5 if params["player_class"] == "general" else 10
    rows = [
        {"percent": pct, **flight(a, b, ships, percent=pct, mission=mission, **params)}
        for pct in range(100, 0, -step)
    ]
    return {"ok": True, "rows": rows}


def calc_build(body: dict[str, Any]) -> dict[str, Any]:
    item_id = _int(body.get("item_id"))
    data = load_file(EMPIRE_PATH) or {}
    bodies = _bodies(data)
    place = next((b for b in bodies if b["id"] == str(body.get("body_id") or "")), None)
    levels = place["levels"] if place else {}
    speed = _int((data.get("universe") or {}).get("speed_economy"), 1) or 1

    if item_id in UNITS:
        quantity = max(1, _int(body.get("quantity"), 1))
        shipyard, nanite = levels.get("21", 0), levels.get("15", 0)
        return {
            "ok": True,
            **unit_cost(item_id, quantity),
            "energy": 0,
            "seconds": unit_time_s(item_id, quantity, shipyard=shipyard, nanite=nanite, speed=speed),
            "facilities": f"stocznia {shipyard} · nanity {nanite} · ekonomia x{speed}",
        }

    if item_id not in BUILDINGS and item_id not in RESEARCH:
        return {"ok": False, "message": "nieznany element"}
    from_level = max(0, _int(body.get("from_level")))
    to_level = max(from_level + 1, _int(body.get("to_level"), from_level + 1))
    if item_id in RESEARCH:
        lab = _lab_level(bodies, place) if place else 0
        discoverer = flight_params()["player_class"] == "discoverer"
        technocrat = bool(body.get("technocrat"))
        result = upgrade(item_id, from_level, to_level, lab=lab, research_speed=speed,
                         discoverer=discoverer, technocrat=technocrat)
        extra = (" · Odkrywca −25%" if discoverer else "") + (" · Technokrata −25%" if technocrat else "")
        facilities = f"lab (z siecią) {lab} · ekonomia x{speed}{extra}"
    else:
        robotics, nanite = levels.get("14", 0), levels.get("15", 0)
        result = upgrade(item_id, from_level, to_level, robotics=robotics, nanite=nanite, speed=speed)
        facilities = f"roboty {robotics} · nanity {nanite} · ekonomia x{speed}"
    return {"ok": True, **result, "facilities": facilities}
