"""
API kalkulatora dla panelu www — liczenie wzorami z `bot.game.calc`.

Wartości startowe (uniwersum, badania, budynki planet) idą ze skanu Imperium w `calc_meta`.
Panel odsyła je w `params` / `facilities` — można je tam zmienić ręcznie; brak pola = wartość ze skanu.
"""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.json_io import load_file
from backend.bot.game.calc import Universe, flight, flight_params, ship_speed, unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.data import BUILDINGS, RESEARCH, SHIP_DRIVES, UNITS
from backend.bot.game.empire.store import EMPIRE_PATH

_IRN = 123
_CLASSES = ("none", "collector", "general", "discoverer")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _num(value: Any, default: float) -> float:
    try:
        return float(value) if value not in (None, "") else default
    except (TypeError, ValueError):
        return default


def _coords(text: Any) -> tuple[int, int, int] | None:
    parts = str(text or "").strip().strip("[]").split(":")
    if len(parts) != 3 or not all(p.strip().isdigit() for p in parts):
        return None
    return int(parts[0]), int(parts[1]), int(parts[2])


def _bodies(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Planety i księżyce: id, nazwa, współrzędne, poziomy, statki i budynki do czasów budowy."""
    out = []
    for kind, items in (("planet", data.get("planets") or []), ("moon", data.get("moons") or [])):
        for body in items:
            values = body.get("values") or {}
            levels = {str(i): _int(values.get(str(i))) for i in (*BUILDINGS, *RESEARCH)}
            out.append({
                "id": str(body.get("id") or ""),
                "name": body.get("name") or "?",
                "coords": body.get("coordinates") or "",
                "moon": kind == "moon",
                "levels": levels,
                "ships": {str(i): _int(values.get(str(i))) for i in SHIP_DRIVES},
                "facilities": {"robotics": levels["14"], "nanite": levels["15"], "shipyard": levels["21"]},
            })
    for body in out:
        body["facilities"]["lab"] = _lab_level(out, body)
    return out


def _lab_level(bodies: list[dict[str, Any]], body: dict[str, Any]) -> int:
    """Lab z siecią badań: lab tej planety + (poziom sieci) najwyższych labów z pozostałych."""
    irn = body["levels"].get(str(_IRN), 0)
    others = sorted(
        (b["levels"].get("31", 0) for b in bodies if not b["moon"] and b["id"] != body["id"]), reverse=True
    )
    return body["levels"].get("31", 0) + sum(others[:irn])


def _defaults() -> dict[str, Any]:
    """Parametry ze skanu — płasko, tak jak pola formularza w panelu."""
    data = load_file(EMPIRE_PATH) or {}
    params = flight_params()
    uni = params["uni"]
    return {
        "player_class": params["player_class"],
        "speed_economy": _int((data.get("universe") or {}).get("speed_economy"), 1) or 1,
        "fleet_speed_peaceful": uni.fleet_speed_peaceful,
        "fleet_speed_war": uni.fleet_speed_war,
        "fleet_speed_holding": uni.fleet_speed_holding,
        "donut_galaxy": uni.donut_galaxy,
        "donut_system": uni.donut_system,
        "galaxies": uni.galaxies,
        "systems": uni.systems,
        "deuterium_factor": uni.deuterium_factor,
        **params["drives"],
        "hyperspace_tech": params["hyperspace_tech"],
    }


def _params(body: dict[str, Any]) -> dict[str, Any]:
    """Wartości z panelu na wierzchu wartości ze skanu."""
    base = _defaults()
    given = body.get("params") or {}
    out = {}
    for key, default in base.items():
        value = given.get(key)
        if isinstance(default, bool):
            out[key] = bool(value) if key in given else default
        elif key == "player_class":
            out[key] = value if value in _CLASSES else default
        else:
            out[key] = _num(value, default)
    return out


def _flight_kwargs(p: dict[str, Any]) -> dict[str, Any]:
    return {
        "uni": Universe(
            galaxies=int(p["galaxies"]),
            systems=int(p["systems"]),
            donut_galaxy=p["donut_galaxy"],
            donut_system=p["donut_system"],
            fleet_speed_peaceful=p["fleet_speed_peaceful"],
            fleet_speed_war=p["fleet_speed_war"],
            fleet_speed_holding=p["fleet_speed_holding"],
            deuterium_factor=p["deuterium_factor"],
        ),
        "drives": {k: int(p[k]) for k in ("combustion", "impulse", "hyperspace")},
        "hyperspace_tech": int(p["hyperspace_tech"]),
        "player_class": p["player_class"],
    }


def calc_meta() -> dict[str, Any]:
    data = load_file(EMPIRE_PATH) or {}
    return {
        "updated_at": data.get("updated_at"),
        "bodies": _bodies(data),
        "params": _defaults(),
        "items": {
            "buildings": [{"id": i, "name": v[1]} for i, v in BUILDINGS.items()],
            "research": [{"id": i, "name": v[1]} for i, v in RESEARCH.items()],
            "units": [{"id": i, "name": v[1]} for i, v in UNITS.items()],
        },
        "ships": [{"id": i, "name": UNITS[i][1]} for i in SHIP_DRIVES],
    }


def calc_flight(body: dict[str, Any]) -> dict[str, Any]:
    kwargs = _flight_kwargs(_params(body))
    speeds = {i: ship_speed(i, kwargs["drives"], player_class=kwargs["player_class"]) for i in SHIP_DRIVES}
    a, b = _coords(body.get("from")), _coords(body.get("to"))
    if not a or not b:
        return {"ok": False, "speeds": speeds, "message": "złe współrzędne (format G:S:P)"}
    ships = {_int(sid): _int(n) for sid, n in (body.get("ships") or {}).items() if _int(sid) in SHIP_DRIVES}
    ships = {sid: n for sid, n in ships.items() if n > 0}
    if not ships:
        return {"ok": False, "speeds": speeds, "message": "podaj liczbę statków"}
    mission = str(body.get("mission") or "peaceful")
    step = 5 if kwargs["player_class"] == "general" else 10
    rows = [
        {"percent": pct, **flight(a, b, ships, percent=pct, mission=mission, **kwargs)}
        for pct in range(100, 0, -step)
    ]
    return {"ok": True, "speeds": speeds, "rows": rows}


def calc_build(body: dict[str, Any]) -> dict[str, Any]:
    item_id = _int(body.get("item_id"))
    p = _params(body)
    speed = p["speed_economy"] or 1
    place = next((b for b in _bodies(load_file(EMPIRE_PATH) or {}) if b["id"] == str(body.get("body_id") or "")), None)
    base_fac = place["facilities"] if place else {"robotics": 0, "nanite": 0, "shipyard": 0, "lab": 0}
    given = body.get("facilities") or {}
    fac = {key: int(_num(given.get(key), value)) for key, value in base_fac.items()}

    if item_id in UNITS:
        quantity = max(1, _int(body.get("quantity"), 1))
        return {
            "ok": True,
            **unit_cost(item_id, quantity),
            "energy": 0,
            "seconds": unit_time_s(item_id, quantity, shipyard=fac["shipyard"], nanite=fac["nanite"], speed=speed),
            "facilities": f"stocznia {fac['shipyard']} · nanity {fac['nanite']} · ekonomia x{speed:g}",
        }

    if item_id not in BUILDINGS and item_id not in RESEARCH:
        return {"ok": False, "message": "nieznany element"}
    from_level = max(0, _int(body.get("from_level")))
    to_level = max(from_level + 1, _int(body.get("to_level"), from_level + 1))
    if item_id in RESEARCH:
        discoverer = p["player_class"] == "discoverer"
        technocrat = bool(body.get("technocrat"))
        result = upgrade(item_id, from_level, to_level, lab=fac["lab"], research_speed=speed,
                         discoverer=discoverer, technocrat=technocrat)
        extra = (" · Odkrywca −25%" if discoverer else "") + (" · Technokrata −25%" if technocrat else "")
        facilities = f"lab (z siecią) {fac['lab']} · ekonomia x{speed:g}{extra}"
    else:
        result = upgrade(item_id, from_level, to_level, robotics=fac["robotics"], nanite=fac["nanite"], speed=speed)
        facilities = f"roboty {fac['robotics']} · nanity {fac['nanite']} · ekonomia x{speed:g}"
    return {"ok": True, **result, "facilities": facilities}
