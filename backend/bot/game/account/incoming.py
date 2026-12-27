"""Doloty do symulacji: eventlista + Account.pending_transports, bez duplikatów."""

from __future__ import annotations

import re
from typing import Any

_RES = ("metal", "crystal", "deuterium")


def coords_key(text: str) -> str:
    match = re.search(r"(\d+)\s*:\s*(\d+)\s*:\s*(\d+)", str(text or ""))
    if not match:
        return ""
    return f"{int(match.group(1))}:{int(match.group(2))}:{int(match.group(3))}"


def drop_sig(row: dict[str, Any]) -> str:
    """Klucz deduplikacji: koordy + ETA w sekundach + ładunek."""
    coords = coords_key(str(row.get("coords") or ""))
    at = int(float(row.get("at") or row.get("eta") or 0))
    metal = int(row.get("metal") or 0)
    crystal = int(row.get("crystal") or 0)
    deuterium = int(row.get("deuterium") or 0)
    return f"{coords}|{at}|{metal}|{crystal}|{deuterium}"


def pending_drop_rows(account: Any, *, after: float = 0) -> list[dict[str, Any]]:
    """TAM z Account.pending_transports jako doloty na oś."""
    trans = ((getattr(account, "pending_transports", None) or {}).get("transports") or {})
    ts = float(after or 0)
    out: list[dict[str, Any]] = []
    if not isinstance(trans, dict):
        return out
    for key, raw in trans.items():
        if not isinstance(raw, dict):
            continue
        at = float(raw.get("eta") or raw.get("at") or 0)
        if at <= ts:
            continue
        coords = coords_key(str(raw.get("coords") or ""))
        if not coords:
            continue
        metal = int(raw.get("metal") or 0)
        crystal = int(raw.get("crystal") or 0)
        deuterium = int(raw.get("deuterium") or 0)
        if metal + crystal + deuterium <= 0:
            continue
        out.append(
            {
                "key": str(raw.get("key") or key),
                "planet_id": str(raw.get("planet_id") or ""),
                "coords": coords,
                "at": at,
                "metal": metal,
                "crystal": crystal,
                "deuterium": deuterium,
                "label": "Transport",
                "moon": False,
            }
        )
    return out


def eventlist_drop_rows(account: Any, *, after: float = 0) -> list[dict[str, Any]]:
    """Doloty z eventlisty (incoming_transports) dla planet konta."""
    try:
        from backend.bot.game.fleet_watch.store import incoming_transports
    except Exception:
        return []
    ts = float(after or 0)
    out: list[dict[str, Any]] = []
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        coords = f"{int(planet.galaxy)}:{int(planet.system)}:{int(planet.position)}"
        try:
            rows = incoming_transports(coords, after=ts)
        except Exception:
            rows = []
        for row in rows or []:
            item = dict(row)
            item["coords"] = coords_key(str(item.get("coords") or coords)) or coords
            item["planet_id"] = str(planet.id)
            item.setdefault("label", "Flota")
            out.append(item)
    return out


def merge_incoming(account: Any, *, after: float = 0) -> list[dict[str, Any]]:
    """Eventlista + pending_transports. Ten sam lot zostaje raz."""
    seen: set[str] = set()
    keys: set[str] = set()
    out: list[dict[str, Any]] = []
    for row in eventlist_drop_rows(account, after=after) + pending_drop_rows(account, after=after):
        key = str(row.get("key") or "").strip()
        sig = drop_sig(row)
        if key and key in keys:
            continue
        if sig in seen:
            continue
        if key:
            keys.add(key)
        seen.add(sig)
        out.append(row)
    out.sort(key=lambda row: float(row.get("at") or 0))
    return out


def drops_for_planet(
    rows: list[dict[str, Any]],
    planet: Any,
    now: float,
) -> list[dict[str, Any]]:
    """Doloty jednej planety po chwili `now` — format osi (_planet_drops)."""
    coords = f"{int(planet.galaxy)}:{int(planet.system)}:{int(planet.position)}"
    pid = str(getattr(planet, "id", "") or "")
    out: list[dict[str, Any]] = []
    for row in rows or []:
        at = float(row.get("at") or 0)
        if at <= float(now):
            continue
        same_pid = pid and str(row.get("planet_id") or "") == pid
        same_coords = coords_key(str(row.get("coords") or "")) == coords
        if not (same_pid or same_coords):
            continue
        if bool(row.get("moon")):
            continue
        out.append(
            {
                "at": at,
                "metal": int(row.get("metal") or 0),
                "crystal": int(row.get("crystal") or 0),
                "deuterium": int(row.get("deuterium") or 0),
                "label": str(row.get("label") or "Flota"),
            }
        )
    out.sort(key=lambda row: float(row["at"]))
    return out


def flying_dests_from_pending(account: Any) -> set[str]:
    """Koordy planet z TAM zapisanym w Account — tam_w_locie bez eventlisty."""
    out: set[str] = set()
    for row in pending_drop_rows(account, after=0):
        coords = coords_key(str(row.get("coords") or ""))
        if coords:
            out.add(coords)
    return out


def _pending_rows_all(account: Any) -> list[dict[str, Any]]:
    """Wszystkie TAM z konta, także po ETA — dopóki dolot nie zszedł z pending."""
    trans = ((getattr(account, "pending_transports", None) or {}).get("transports") or {})
    out: list[dict[str, Any]] = []
    if not isinstance(trans, dict):
        return out
    for key, raw in trans.items():
        if not isinstance(raw, dict):
            continue
        coords = coords_key(str(raw.get("coords") or ""))
        metal = int(raw.get("metal") or 0)
        crystal = int(raw.get("crystal") or 0)
        deuterium = int(raw.get("deuterium") or 0)
        if metal + crystal + deuterium <= 0:
            continue
        out.append(
            {
                "key": str(raw.get("key") or key),
                "planet_id": str(raw.get("planet_id") or ""),
                "coords": coords,
                "at": float(raw.get("eta") or raw.get("at") or 0),
                "metal": metal,
                "crystal": crystal,
                "deuterium": deuterium,
                "moon": False,
            }
        )
    return out


def incoming_stock_for_planet(account: Any, planet: Any) -> dict[str, int]:
    """Surowce już lecące na planetę: pending_transports + eventlista, bez duplikatów."""
    out = {key: 0 for key in _RES}
    if planet is None:
        return out
    pid = str(getattr(planet, "id", "") or "")
    coords = f"{int(getattr(planet, 'galaxy', 0) or 0)}:{int(getattr(planet, 'system', 0) or 0)}:{int(getattr(planet, 'position', 0) or 0)}"
    seen: set[str] = set()
    rows = _pending_rows_all(account) + eventlist_drop_rows(account, after=0)
    for row in rows:
        if bool(row.get("moon")):
            continue
        same_pid = pid and str(row.get("planet_id") or "") == pid
        same_coords = coords_key(str(row.get("coords") or "")) == coords
        if not (same_pid or same_coords):
            continue
        key = str(row.get("key") or "").strip() or drop_sig(row)
        if key in seen:
            continue
        seen.add(key)
        sig = drop_sig(row)
        if sig in seen:
            continue
        seen.add(sig)
        for name in _RES:
            out[name] += int(row.get(name) or 0)
    return out
