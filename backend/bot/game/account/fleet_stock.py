"""
Flota stojąca na planecie albo księżycu.

Jedno źródło: obiekt w runtime/account.json (ships + ships_at + deuter).
Zapis przy każdym odczycie fleetdispatch.
Po wysyłce: odejmij statki i ładunek. Po lądowaniu / powrocie: dopisz statki.
Żywy skan Floty dalej nadpisuje obiekt jako prawda z gry.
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


def _norm_ships(ships: dict[str, int] | None) -> dict[str, int]:
    delta: dict[str, int] = {}
    raw = ships or {}
    # Tip eventlisty trzyma nazwy (Duży transporter), obiekt konta — id.
    try:
        from backend.bot.game.expeditions.flights import _coerce_to_ids

        ids = _coerce_to_ids(raw)
        if ids:
            return {str(sid): int(n) for sid, n in ids.items() if int(n) > 0}
    except Exception:
        pass
    for key, value in raw.items():
        try:
            sid = str(int(key))
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            delta[sid] = n
    return delta


def _cargo_take(cargo: dict[str, int] | None, fuel: int = 0) -> dict[str, int]:
    row = {
        "metal": max(0, int((cargo or {}).get("metal") or 0)),
        "crystal": max(0, int((cargo or {}).get("crystal") or 0)),
        "deuterium": max(0, int((cargo or {}).get("deuterium") or 0)) + max(0, int(fuel or 0)),
    }
    return row


def _stamp_ships(body: Any) -> None:
    body.ships_at = time.time()
    body.ships_ver = next_ver(getattr(body, "ships_ver", 0))


def _change_ships(
    place_id: str,
    ships: dict[str, int] | None,
    *,
    add: bool,
    cargo: dict[str, int] | None = None,
    fuel: int = 0,
) -> bool:
    """Dopisz albo odejmij statki. Przy starcie też ładunek i paliwo."""
    pid = str(place_id or "").strip()
    delta = _norm_ships(ships)
    take = _cargo_take(cargo, fuel) if not add else {"metal": 0, "crystal": 0, "deuterium": 0}
    cargo_any = take["metal"] + take["crystal"] + take["deuterium"] > 0
    if not pid or (not delta and not cargo_any):
        return False

    from backend.bot.game.account.store import mutate_account

    def _apply(account: Any) -> bool:
        body = _body(account, pid)
        if body is None:
            return False
        if delta:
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
            _stamp_ships(body)
        if cargo_any:
            body.metal = max(0, int(getattr(body, "metal", 0) or 0) - take["metal"])
            body.crystal = max(0, int(getattr(body, "crystal", 0) or 0) - take["crystal"])
            body.deuterium = max(0, int(getattr(body, "deuterium", 0) or 0) - take["deuterium"])
            if hasattr(account, "moon") and account.moon(pid) is not None:
                from backend.bot.game.account.model import refresh_moon_views

                refresh_moon_views(account)
        return True

    return bool(mutate_account(_apply, save=True))


def subtract_ships_on_depart(
    place_id: str,
    ships: dict[str, int] | None,
    cargo: dict[str, int] | None = None,
    fuel: int = 0,
) -> bool:
    """Po wysłanym locie odejmij statki i zabrany ładunek/deuter z obiektu startu."""
    return _change_ships(place_id, ships, add=False, cargo=cargo, fuel=fuel)


def add_ships_on_land(place_id: str, ships: dict[str, int] | None) -> bool:
    """Po lądowaniu dopisz statki do obiektu celu."""
    return _change_ships(place_id, ships, add=True)


def note_own_depart(
    place_id: str,
    ships: dict[str, int] | None,
    *,
    cargo: dict[str, int] | None = None,
    fuel: int = 0,
    cargo_already_taken: bool = False,
) -> bool:
    """Haczyk po potwierdzonej wysyłce wypraw / dosyłu / FS."""
    if cargo_already_taken:
        return subtract_ships_on_depart(place_id, ships, cargo=None, fuel=int(fuel or 0))
    return subtract_ships_on_depart(place_id, ships, cargo=cargo, fuel=int(fuel or 0))


def _norm_coords(coords: str) -> str:
    text = str(coords or "").strip().strip("[]").replace(" ", "")
    parts = text.split(":")
    if len(parts) != 3:
        return ""
    try:
        return f"{int(parts[0])}:{int(parts[1])}:{int(parts[2])}"
    except (TypeError, ValueError):
        return ""


def place_id_by_coords(account: Any, coords: str, *, moon: bool) -> str:
    want = _norm_coords(coords)
    if not want or account is None:
        return ""
    if moon:
        for mid, body in (getattr(account, "moons", None) or {}).items():
            raw = _norm_coords(str(getattr(body, "coords", "") or ""))
            if raw == want:
                return str(mid)
            parent_id = str(getattr(body, "parent_planet_id", "") or "")
            parent = account.planet(parent_id) if parent_id and hasattr(account, "planet") else None
            if parent is not None:
                got = f"{int(parent.galaxy)}:{int(parent.system)}:{int(parent.position)}"
                if got == want:
                    return str(mid)
        return ""
    for pid, planet in (getattr(account, "planets", None) or {}).items():
        got = f"{int(planet.galaxy)}:{int(planet.system)}:{int(planet.position)}"
        if got == want:
            return str(pid)
    return ""


def _fleet_is_own(fleet: dict[str, Any]) -> bool:
    if fleet.get("is_own"):
        return True
    return str(fleet.get("relation") or "") == "own"


def _land_place_id(account: Any, fleet: dict[str, Any]) -> str:
    """Gdzie lądują statki: cel przy Stacjonuj, start przy powrocie."""
    mission = int(fleet.get("mission_type") or 0)
    returning = bool(fleet.get("return_flight"))
    dest = str(fleet.get("dest_coords") or "")
    origin = str(fleet.get("origin_coords") or "")
    dest16 = dest.endswith(":16") or dest.endswith(":16]")
    if returning:
        moon = bool(fleet.get("origin_moon"))
        return place_id_by_coords(account, origin, moon=moon)
    if mission == 4:
        moon = bool(fleet.get("dest_moon"))
        return place_id_by_coords(account, dest, moon=moon)
    if mission in (3, 15) or dest16:
        return ""
    return ""


_APPLIED_LAND_KEYS: list[str] = []


def reset_land_keys() -> None:
    global _APPLIED_LAND_KEYS
    _APPLIED_LAND_KEYS = []


def apply_landed_ships(now: float | None = None) -> int:
    """Po dolocie własnego Stacjonuj albo powrotu: dopisz statki. Ładunek robi apply_landed_cargo."""
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet_watch.store import landed_own_fleets

    moment = time.time() if now is None else float(now)
    account = load_account()
    added = 0
    for fleet in landed_own_fleets() or []:
        at = float(fleet.get("arrival_time") or 0)
        if at <= 0 or at > moment:
            continue
        if not _fleet_is_own(fleet):
            continue
        key = str(fleet.get("event_id") or fleet.get("fleet_id") or "")
        if not key:
            key = "|".join(
                [
                    str(fleet.get("mission_type") or 0),
                    "1" if fleet.get("return_flight") else "0",
                    str(fleet.get("origin_coords") or ""),
                    str(fleet.get("dest_coords") or ""),
                    str(int(at)),
                ]
            )
        if key in _APPLIED_LAND_KEYS:
            continue
        place_id = _land_place_id(account, fleet)
        ships = fleet.get("ships") if isinstance(fleet.get("ships"), dict) else {}
        if not place_id or not ships:
            _APPLIED_LAND_KEYS.append(key)
            continue
        body = _body(account, place_id)
        ships_at = float(getattr(body, "ships_at", 0) or 0) if body is not None else 0.0
        # Skan Floty po lądowaniu jest prawdą — nie dubluj statków.
        if ships_at + 0.001 >= at:
            _APPLIED_LAND_KEYS.append(key)
            continue
        if add_ships_on_land(place_id, ships):
            added += 1
            account = load_account()
        _APPLIED_LAND_KEYS.append(key)
    if len(_APPLIED_LAND_KEYS) > 80:
        _APPLIED_LAND_KEYS[:] = _APPLIED_LAND_KEYS[-80:]
    return added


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
