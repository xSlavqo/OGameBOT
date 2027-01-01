"""
Flota stojąca na planecie albo księżycu.

Jedno źródło: obiekt w runtime/account.json (ships + ships_at + deuter).
Zapis przy każdym odczycie fleetdispatch. Etap 3: odejmij przy starcie, dopisz przy lądowaniu.
"""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.account.freshness import next_ver
from backend.bot.log import logger


def ships_from_scan(rows: list | None) -> dict[str, int]:
    out: dict[str, int] = {}
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        try:
            sid = int(row.get("id") or 0)
            n = int(row.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[str(sid)] = n
    return out


def _body(account: Any, place_id: str) -> Any | None:
    pid = str(place_id or "").strip()
    if not pid or account is None:
        return None
    moon = account.moon(pid) if hasattr(account, "moon") else None
    if moon is not None:
        return moon
    planet = account.planet(pid) if hasattr(account, "planet") else None
    return planet


def save_body_fleet(scan: dict[str, Any] | None, *, source: str = "flota", at: float | None = None) -> bool:
    """Pełny skład i deuter z fleetdispatch → obiekt planety albo księżyca."""
    if not isinstance(scan, dict):
        return False
    origin = str(scan.get("originPlanetId") or "").strip()
    if not origin:
        return False
    moment = float(at or 0) or float(scan.get("scanned_at") or 0) or time.time()
    ships = ships_from_scan(scan.get("shipsOnPlanet"))
    deut = max(0, int(scan.get("deuteriumOnPlanet") or 0))

    from backend.bot.game.account.store import mutate_account

    def _apply(account: Any) -> tuple[str, bool, int, int]:
        moon = account.moon(origin)
        if moon is not None:
            from backend.bot.game.account.hub_scan import save_moon_ships_on

            ok = save_moon_ships_on(account, origin, ships, at=moment, source=source)
            return "moon", bool(ok), int(moon.metal or 0), int(moon.crystal or 0)
        planet = account.planet(origin)
        if planet is None:
            return "none", False, 0, 0
        prev_at = float(getattr(planet, "ships_at", 0) or 0)
        if prev_at > 0 and moment + 0.001 < prev_at:
            return "planet", False, 0, 0
        planet.ships = dict(ships)
        planet.ships_at = moment
        planet.ships_ver = next_ver(getattr(planet, "ships_ver", 0))
        planet.deuterium = deut
        return "planet", True, 0, 0

    try:
        kind, ok, metal, crystal = mutate_account(_apply, save=True)
    except Exception as exc:
        logger.debug("zapis floty %s: %s", origin, exc)
        return False
    if kind == "moon" and ok:
        from backend.bot.game.account.hub_scan import save_hub_bar

        save_hub_bar(origin, metal, crystal, deut, at=moment, source=source)
    return bool(ok)


def _change_ships(place_id: str, ships: dict[str, int] | None, *, add: bool) -> bool:
    """Dopisz albo odejmij statki na obiekcie. Etap 3 — na razie tylko testy."""
    pid = str(place_id or "").strip()
    delta = {}
    for key, value in (ships or {}).items():
        try:
            sid = str(int(key))
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            delta[sid] = n
    if not pid or not delta:
        return False

    from backend.bot.game.account.store import mutate_account

    def _apply(account: Any) -> bool:
        body = _body(account, pid)
        if body is None:
            return False
        stock = dict(getattr(body, "ships", None) or {})
        for sid, n in delta.items():
            have = int(stock.get(sid) or 0)
            if add:
                stock[sid] = have + n
            else:
                left = have - n
                if left > 0:
                    stock[sid] = left
                else:
                    stock.pop(sid, None)
        body.ships = stock
        return True

    return bool(mutate_account(_apply, save=True))


def subtract_ships_on_depart(place_id: str, ships: dict[str, int] | None) -> bool:
    """Po wysłanym locie odejmij statki z obiektu startu."""
    return _change_ships(place_id, ships, add=False)


def add_ships_on_land(place_id: str, ships: dict[str, int] | None) -> bool:
    """Po lądowaniu dopisz statki do obiektu celu."""
    return _change_ships(place_id, ships, add=True)


def migrate_fleet_positions() -> int:
    """Stary plik skanu → obiekty konta, potem kasujemy plik."""
    from pathlib import Path

    from backend.bot.core.state.json_io import load_file
    from backend.bot.game.account.store import ACCOUNT_PATH

    path = Path(ACCOUNT_PATH).resolve().parent / "fleet_positions.json"
    if not path.exists():
        return 0
    data = load_file(path)
    places = data.get("places") if isinstance(data, dict) else {}
    moved = 0
    if isinstance(places, dict):
        for pid, row in places.items():
            if not isinstance(row, dict):
                continue
            ships = []
            for key, value in (row.get("ships") or {}).items():
                try:
                    ships.append({"id": int(key), "number": int(value or 0)})
                except (TypeError, ValueError):
                    continue
            scan = {
                "originPlanetId": str(pid),
                "shipsOnPlanet": ships,
                "deuteriumOnPlanet": int(row.get("deuterium") or 0),
                "scanned_at": float(row.get("at") or 0),
            }
            if save_body_fleet(scan, source="skan", at=float(row.get("at") or 0) or None):
                moved += 1
    try:
        path.unlink()
    except OSError as exc:
        logger.debug("kasowanie fleet_positions.json: %s", exc)
    if moved:
        logger.info("Flota: przeniesiono %s miejsc z fleet_positions.json do konta", moved)
    return moved
