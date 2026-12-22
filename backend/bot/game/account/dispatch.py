"""
Paczka dysponenta (kafel w panelu) — nie rusza osi 24 h.

Slot 1 w toku = już skończony. Sloty 2–5 jakby brakowało surowców.
Paczka z osi (magazyn + eko + saty), nie z samego ROI.
Gdy planeta do lotu sama uzbiera na pierwszy krok — ten krok wypada z paczki.
Zapas: 1 budynek albo do 2 h eko; ogon po pierwszym kliku ≤ 80% capu.
Kolejny lot: dojechać kilka sekund przed końcem ostatniego budynku w kolejce gry
(wtedy planeta czeka na surowce na kolejny klik).
Saty: w paczce (koszt wysyłki), bez 2 h i bez korka magu. Słońce: tylko energia.
Hub = dispatch_hub_id z paska (planeta albo księżyc).
Paczka tylko na planetę z włączoną autobudową.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR, settings
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.account.planner import _levels, _rates, plan_orders, roi_next_pack
from backend.bot.game.calc.account import flight_params
from backend.bot.game.calc.costs import unit_cost, upgrade
from backend.bot.game.calc.data import BUILDINGS
from backend.bot.game.calc.flight import flight
from backend.bot.game.calc.roi import _wait_to_afford_s

_RES = ("metal", "crystal", "deuterium")
_MIN_BUILDINGS = 2
_MIN_WORK_S = 2 * 3600
_MAG_FILL = 0.80
_STEP_GUARD = 80
_SOLAR = 4
_SAT = 212
_LAST_PATH = PROJECT_DIR / "runtime" / "dispatch_last.json"
# Przylot chwilę przed zejściem ostatniego budynku z kolejki.
_ARRIVE_LEAD_S = 8


@dataclass
class HubPlace:
    """Start dosyłu: id z paska + koordynaty lotu."""

    id: str
    name: str
    galaxy: int
    system: int
    position: int
    is_moon: bool
    planet_id: str


def _coords(planet: Planet) -> tuple[int, int, int]:
    return (int(planet.galaxy), int(planet.system), int(planet.position))


def _parse_coords(text: str) -> tuple[int, int, int]:
    raw = str(text or "").strip().strip("[]")
    parts = raw.replace(" ", "").split(":")
    if len(parts) != 3:
        return (0, 0, 0)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (TypeError, ValueError):
        return (0, 0, 0)


def find_hub(account: Account) -> HubPlace | None:
    hid = str(settings.dispatch_hub_id or "").strip()
    if not hid:
        return None
    planet = account.planet(hid)
    if planet is not None:
        return HubPlace(
            id=str(planet.id),
            name=str(planet.name or planet.id),
            galaxy=int(planet.galaxy),
            system=int(planet.system),
            position=int(planet.position),
            is_moon=False,
            planet_id=str(planet.id),
        )
    try:
        from backend.bot.game.planet_watch import get_planets_snapshot

        rows = list(get_planets_snapshot().get("planets") or [])
    except Exception:
        rows = []
    for row in rows:
        moon = row.get("moon") if isinstance(row, dict) else None
        if not isinstance(moon, dict):
            continue
        if str(moon.get("planet_id") or "").strip() != hid:
            continue
        g, s, p = _parse_coords(str(moon.get("coords") or row.get("coords") or ""))
        parent_id = str(row.get("planet_id") or "").strip()
        parent = account.planet(parent_id) if parent_id else None
        if parent is not None and (g, s, p) == (0, 0, 0):
            g, s, p = _coords(parent)
        name = str(row.get("name") or (parent.name if parent else hid))
        return HubPlace(
            id=hid,
            name=f"{name} (k)",
            galaxy=g,
            system=s,
            position=p,
            is_moon=True,
            planet_id=parent_id,
        )
    return None


def _item_name(item_id: int, to_level: int) -> str:
    row = BUILDINGS.get(item_id)
    name = str(row[1]) if row else f"Budynek {item_id}"
    return f"{name} {to_level}" if to_level else name


def _role(step: dict[str, Any]) -> str:
    item_id = int(step.get("item_id") or 0)
    if item_id == _SAT or str(step.get("kind") or "") == "ship":
        return "sat"
    if item_id == _SOLAR:
        return "solar"
    return "eco"


def _is_building(step: dict[str, Any]) -> bool:
    return _role(step) != "sat"


def _cost(step: dict[str, Any]) -> dict[str, int]:
    if _role(step) == "solar":
        return {key: 0 for key in _RES}
    return {key: int(step.get(key) or 0) for key in _RES}


def _sum_cost(steps: list[dict[str, Any]]) -> dict[str, int]:
    out = {key: 0 for key in _RES}
    for step in steps:
        for key in _RES:
            out[key] += int(_cost(step)[key])
    return out


def _counted_n(steps: list[dict[str, Any]]) -> int:
    return sum(1 for step in steps if _role(step) == "eco")


def _work_s(steps: list[dict[str, Any]]) -> int:
    total = 0
    for step in steps:
        if _role(step) != "eco":
            continue
        total += max(1, int(step.get("seconds") or 0))
    return total


def _eco_after_first(steps: list[dict[str, Any]]) -> dict[str, int]:
    """Zostaje po kliku 1 — tylko eko (saty mogą przebić mag, słońce 0)."""
    out = {key: 0 for key in _RES}
    seen_eco = 0
    for step in steps:
        if _role(step) != "eco":
            continue
        seen_eco += 1
        if seen_eco == 1:
            continue
        for key in _RES:
            out[key] += int(_cost(step)[key])
    return out


def _complete_paid(planet: Planet) -> dict[int, int]:
    levels = _levels(planet)
    for row in planet.build_queue or []:
        if not row.get("paid"):
            continue
        item_id = int(row.get("id") or 0)
        to_level = int(row.get("to") or 0)
        if item_id and to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
    return levels


def _unpaid_after(planet: Planet, levels: dict[int, int]) -> list[dict[str, Any]]:
    speed = float(planet.account.economy_speed) if planet.account else 1.0
    state = dict(levels)
    steps: list[dict[str, Any]] = []
    for row in planet.build_queue or []:
        if row.get("paid"):
            continue
        item_id = int(row.get("id") or 0)
        to_level = int(row.get("to") or 0)
        if not item_id or not to_level:
            continue
        from_level = max(int(state.get(item_id, 0)), to_level - 1)
        if to_level <= from_level:
            continue
        info = upgrade(
            item_id,
            from_level,
            to_level,
            robotics=int(state.get(14, 0)),
            nanite=int(state.get(15, 0)),
            speed=speed,
        )
        steps.append(
            {
                "item_id": item_id,
                "kind": "building",
                "from_level": from_level,
                "to_level": to_level,
                "metal": int(info["metal"]),
                "crystal": int(info["crystal"]),
                "deuterium": int(info["deuterium"]),
                "seconds": max(1, int(info["seconds"])),
                "label": _item_name(item_id, to_level),
            }
        )
        state[item_id] = to_level
    return steps


def _apply_step(levels: dict[int, int], sats: int, step: dict[str, Any]) -> int:
    if not _is_building(step):
        return sats + max(1, int(step.get("quantity") or 1))
    item_id = int(step.get("item_id") or 0)
    to_level = int(step.get("to_level") or 0)
    if item_id and to_level:
        levels[item_id] = to_level
    return sats


def _normalize_step(step: dict[str, Any], levels: dict[int, int], planet: Planet) -> dict[str, Any]:
    row = dict(step)
    item_id = int(row.get("item_id") or 0)
    role = _role(row)
    if role == "sat":
        qty = max(1, int(row.get("quantity") or 1))
        if not (int(row.get("metal") or 0) or int(row.get("crystal") or 0)):
            cost = unit_cost(_SAT, qty)
            row["metal"] = int(cost["metal"])
            row["crystal"] = int(cost["crystal"])
            row["deuterium"] = int(cost["deuterium"])
        row["seconds"] = 0
        row["quantity"] = qty
        row["label"] = f"Satelity ×{qty}"
        return row
    to_level = int(row.get("to_level") or 0)
    from_level = int(row.get("from_level") or levels.get(item_id, 0))
    if not to_level:
        to_level = from_level + 1
    if not int(row.get("seconds") or 0) or role == "solar":
        info = upgrade(
            item_id,
            from_level,
            to_level,
            robotics=int(levels.get(14, 0)),
            nanite=int(levels.get(15, 0)),
            speed=float(planet.account.economy_speed) or 1.0,
        )
        if not int(row.get("seconds") or 0):
            row["seconds"] = max(1, int(info["seconds"]))
        row.setdefault("metal", int(info["metal"]))
        row.setdefault("crystal", int(info["crystal"]))
        row.setdefault("deuterium", int(info["deuterium"]))
    if role == "solar":
        row["seconds"] = 0
        row["metal"] = 0
        row["crystal"] = 0
        row["deuterium"] = 0
        row["label"] = _item_name(item_id, to_level) + " (energia)"
    else:
        row["label"] = str(row.get("name") or "") or _item_name(item_id, to_level)
    row["to_level"] = to_level
    return row


def _peek_roi_pack(
    planet: Planet,
    levels: dict[int, int],
    sats: int,
) -> list[dict[str, Any]]:
    pending = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    pack = roi_next_pack(planet, levels, sats, pending)
    return [_normalize_step(dict(raw), levels, planet) for raw in pack or []]


def _plan_pending_steps(planet: Planet) -> list[dict[str, Any]]:
    """Kolejka klików z osi: magazyn przed eko, tak jak po dolocie."""
    levels = _complete_paid(planet)
    sats = int(planet.ships.get("212") or 0)
    out: list[dict[str, Any]] = []
    for raw in plan_orders(planet, time.time()):
        if int(raw.get("item_id") or 0) <= 0:
            continue
        step = _normalize_step(dict(raw), levels, planet)
        out.append(step)
        sats = _apply_step(levels, sats, step)
    if out:
        return out
    unpaid = _unpaid_after(planet, levels)
    for step in unpaid:
        out.append(step)
        sats = _apply_step(levels, sats, step)
    guard = 0
    while guard < _STEP_GUARD:
        guard += 1
        more = _peek_roi_pack(planet, levels, sats)
        if not more:
            break
        for step in more:
            out.append(step)
            sats = _apply_step(levels, sats, step)
        if len(out) > 40:
            break
    return out


def _local_at_eta(
    stock: dict[str, int],
    rates: dict[str, int],
    caps: dict[str, int],
    eta_s: float,
) -> dict[str, int]:
    out: dict[str, int] = {}
    hours = max(0.0, float(eta_s)) / 3600.0
    for key in _RES:
        grown = int(stock.get(key) or 0) + int(rates.get(key) or 0) * hours
        cap = int(caps.get(key) or 0)
        if cap > 0:
            grown = min(grown, cap)
        out[key] = max(0, int(grown))
    return out


def _send_of(cost: dict[str, int], local: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(cost.get(key) or 0) - int(local.get(key) or 0)) for key in _RES}


def _over_mag(pile: dict[str, int], caps: dict[str, int]) -> bool:
    for key in _RES:
        cap = int(caps.get(key) or 0)
        if cap <= 0:
            continue
        if int(pile.get(key) or 0) > _MAG_FILL * cap:
            return True
    return False


def _flight_eta_s(hub: HubPlace | None, dest: Planet) -> int:
    if hub is None:
        return 0
    if not hub.is_moon and str(hub.id) == str(dest.id):
        return 0
    params = flight_params()
    row = flight(
        (int(hub.galaxy), int(hub.system), int(hub.position)),
        _coords(dest),
        {203: 1},
        uni=params["uni"],
        drives=params["drives"],
        percent=100,
        mission="peaceful",
        player_class=params["player_class"],
        hyperspace_tech=int(params["hyperspace_tech"]),
    )
    return max(0, int(row.get("seconds") or 0))


def _slot1_row(planet: Planet) -> dict[str, Any] | None:
    now = time.time()
    for row in planet.build_queue or []:
        if not row.get("paid"):
            continue
        end = float(row.get("end") or 0)
        if end > now:
            return row
    return None


def _load_last_packs() -> dict[str, Any]:
    raw = load_file(_LAST_PATH)
    return raw if isinstance(raw, dict) else {}


def remember_dispatch_pack(planet_id: str, orders: list[dict[str, Any]] | None) -> None:
    """Zapamiętaj eko z wysłanej paczki — kotwica kolejnego lotu."""
    pid = str(planet_id or "").strip()
    if not pid:
        return
    eco: list[dict[str, Any]] = []
    for row in orders or []:
        if _role(row) == "sat":
            continue
        iid = int(row.get("item_id") or 0)
        to_level = int(row.get("to_level") or 0)
        if not iid:
            continue
        eco.append(
            {
                "item_id": iid,
                "to_level": to_level,
                "seconds": int(row.get("seconds") or 0),
                "label": str(row.get("label") or _item_name(iid, to_level)),
            }
        )
    data = _load_last_packs()
    data[pid] = {"orders": eco, "sent_at": time.time()}
    save_file_atomic(_LAST_PATH, data)


def _queue_row_label(row: dict[str, Any]) -> str:
    name = str(row.get("name") or "").strip()
    to_level = int(row.get("to") or row.get("to_level") or 0)
    if name and to_level:
        return f"{name} {to_level}"
    if name:
        return name
    return _item_name(int(row.get("id") or row.get("item_id") or 0), to_level)


def _queue_remain(planet: Planet) -> tuple[float, str]:
    """Do zejścia ostatniego budynku w kolejce gry — potem czekanie na surowce."""
    now = time.time()
    last_end = 0.0
    label = ""
    for row in planet.build_queue or []:
        if not row.get("paid"):
            continue
        end = float(row.get("end") or 0)
        if end <= now:
            continue
        last_end = max(last_end, end)
        label = _queue_row_label(row)
    clock = last_end if last_end > 0 else now
    unpaid = planet.unpaid_build_steps() if hasattr(planet, "unpaid_build_steps") else []
    for step in unpaid:
        clock += max(1, int(step.get("seconds") or 0))
        last_end = clock
        label = str(step.get("label") or "") or _queue_row_label(step)
    if last_end <= 0:
        return 0.0, ""
    return max(0.0, last_end - now), label


def _slot1_label(planet: Planet) -> str:
    row = _slot1_row(planet)
    if row is None:
        return ""
    name = str(row.get("name") or "").strip()
    to_level = int(row.get("to") or 0)
    if name and to_level:
        return f"{name} {to_level}"
    if name:
        return name
    return _item_name(int(row.get("id") or 0), to_level)


def _step_preview(step: dict[str, Any] | None) -> dict[str, Any]:
    if step is None:
        return {"label": "", "metal": 0, "crystal": 0, "deuterium": 0}
    cost = _cost(step)
    return {
        "label": str(
            step.get("label")
            or _item_name(int(step.get("item_id") or 0), int(step.get("to_level") or 0))
        ),
        "metal": int(cost["metal"]),
        "crystal": int(cost["crystal"]),
        "deuterium": int(cost["deuterium"]),
    }


def _next_build_step(planet: Planet, pending: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = pending if pending is not None else _plan_pending_steps(planet)
    return _step_preview(rows[0] if rows else None)


def _next_build_cost(planet: Planet) -> dict[str, int]:
    step = _next_build_step(planet)
    return {key: int(step.get(key) or 0) for key in _RES}


def _covers(local: dict[str, int], cost: dict[str, int]) -> bool:
    for key in _RES:
        if int(local.get(key) or 0) < int(cost.get(key) or 0):
            return False
    return True


def _dispatch_on(planet_id: str) -> bool:
    """Ptaszek na karcie Dosył — bez niego ta planeta nie dostaje paczki."""
    paused = settings.dispatch_paused_planets or []
    return str(planet_id) not in {str(x) for x in paused}


def _autobuild_on(planet_id: str) -> bool:
    """Dosył tylko gdy autobudowa globalnie i na tej planecie jest włączona."""
    if not bool(settings.autobuild_enabled):
        return False
    from backend.bot.game.account.autobuild import planet_queue_enabled

    return planet_queue_enabled(planet_id)


def _is_hub_planet(planet: Planet, hub: HubPlace | None) -> bool:
    if hub is None or hub.is_moon:
        return False
    return str(planet.id) == str(hub.id)


def _first_pending_step(
    planet: Planet,
    pending: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    rows = pending if pending is not None else _plan_pending_steps(planet)
    return rows[0] if rows else None


def _has_cost(cost: dict[str, int]) -> bool:
    return bool(cost["metal"] or cost["crystal"] or cost["deuterium"])


def _sub_stock(local: dict[str, int], cost: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(local.get(key) or 0) - int(cost.get(key) or 0)) for key in _RES}


def _pack_steps(
    pending: list[dict[str, Any]],
    caps: dict[str, int],
    *,
    skip_first: bool = False,
) -> list[dict[str, Any]]:
    picked: list[dict[str, Any]] = []
    rest = pending[1:] if skip_first and pending else list(pending)

    def take(step: dict[str, Any]) -> bool:
        trial = picked + [step]
        # Pierwszy budynek zawsze (klikalny po dolocie). Ogon ≤ 80% capu.
        if _counted_n(trial) >= 2 and _over_mag(_eco_after_first(trial), caps):
            return False
        picked.append(step)
        return True

    def done() -> bool:
        return _counted_n(picked) >= _MIN_BUILDINGS and _work_s(picked) >= _MIN_WORK_S

    for step in rest:
        if not take(step):
            return picked
        if done():
            return picked
    return picked


def _row_from_planet(planet: Planet, hub: HubPlace | None) -> dict[str, Any]:
    levels = _complete_paid(planet)
    sats = int(planet.ships.get("212") or 0)
    pot, caps = _rates(planet, levels, sats)
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    eta_s = _flight_eta_s(hub, planet)
    local = _local_at_eta(stock, pot, caps, eta_s)
    pending = _plan_pending_steps(planet)
    first = _first_pending_step(planet, pending)
    first_cost = _cost(first) if first is not None else {key: 0 for key in _RES}
    self_paid = bool(first is not None and _has_cost(first_cost) and _covers(local, first_cost))
    local_send = _sub_stock(local, first_cost) if self_paid else dict(local)
    steps = _pack_steps(pending, caps, skip_first=self_paid)
    cost = _sum_cost(steps)
    send = _send_of(cost, local_send)
    wait = _wait_to_afford_s(stock, pot, cost if cost else {"metal": 1, "crystal": 0, "deuterium": 0})
    if not steps:
        wait = 0.0
    is_hub = _is_hub_planet(planet, hub)
    remain_s, remain_label = _queue_remain(planet)
    next_step = _next_build_step(planet, pending)
    if self_paid and steps:
        nxt = steps[0]
        next_step = {
            "label": str(nxt.get("label") or _item_name(int(nxt.get("item_id") or 0), int(nxt.get("to_level") or 0))),
            "metal": int(_cost(nxt)["metal"]),
            "crystal": int(_cost(nxt)["crystal"]),
            "deuterium": int(_cost(nxt)["deuterium"]),
        }
    next_cost = {key: int(next_step.get(key) or 0) for key in _RES}
    skip_code = ""
    if is_hub:
        skip_code = "hub"
    elif hub is None:
        skip_code = "brak_huba"
    elif not _dispatch_on(planet.id):
        skip_code = "wylaczona"
    elif not _autobuild_on(planet.id):
        skip_code = "autobudowa"
    elif remain_s > float(eta_s) + _ARRIVE_LEAD_S and remain_s > 0:
        skip_code = "za_wczesnie"
    elif send["metal"] + send["crystal"] + send["deuterium"] <= 0:
        skip_code = "brak_paczki"
    orders = [
        {
            "label": str(step.get("label") or _item_name(int(step.get("item_id") or 0), int(step.get("to_level") or 0))),
            "item_id": int(step.get("item_id") or 0),
            "to_level": int(step.get("to_level") or 0),
            "metal": int(step.get("metal") or 0),
            "crystal": int(step.get("crystal") or 0),
            "deuterium": int(step.get("deuterium") or 0),
            "seconds": int(step.get("seconds") or 0),
            "role": _role(step),
            "quantity": int(step.get("quantity") or 1),
        }
        for step in steps
    ]
    return {
        "planet_id": planet.id,
        "name": planet.name,
        "galaxy": int(planet.galaxy),
        "system": int(planet.system),
        "position": int(planet.position),
        "is_hub": is_hub,
        "eta_s": 0 if is_hub else eta_s,
        "remain_s": remain_s,
        "slot1_label": remain_label or _slot1_label(planet),
        "pack_anchor": remain_label,
        "next_label": str(next_step.get("label") or ""),
        "next_metal": next_cost["metal"],
        "next_crystal": next_cost["crystal"],
        "next_deuterium": next_cost["deuterium"],
        "stock_metal": stock["metal"],
        "stock_crystal": stock["crystal"],
        "stock_deuterium": stock["deuterium"],
        "local_metal": local["metal"],
        "local_crystal": local["crystal"],
        "local_deuterium": local["deuterium"],
        "self_paid": self_paid,
        "self_paid_label": str((first or {}).get("label") or "") if self_paid else "",
        "left_metal": local_send["metal"],
        "left_crystal": local_send["crystal"],
        "left_deuterium": local_send["deuterium"],
        "wait_s": None if wait == float("inf") else float(wait),
        "metal": 0 if is_hub else send["metal"],
        "crystal": 0 if is_hub else send["crystal"],
        "deuterium": 0 if is_hub else send["deuterium"],
        "cost_metal": cost["metal"],
        "cost_crystal": cost["crystal"],
        "cost_deuterium": cost["deuterium"],
        "seconds": _work_s(steps),
        "n": _counted_n(steps),
        "orders": [] if is_hub else orders,
        "rank": 0,
        "rank_total": 0,
        "hub_name": hub.name if hub is not None else "",
        "hub_id": hub.id if hub is not None else "",
        "skip_code": skip_code,
        "skip": skip_code,
        "dispatch_on": (not is_hub) and _dispatch_on(planet.id),
        "can_send": (not is_hub) and skip_code == "",
        "send_at": _send_at(skip_code, remain_s, eta_s, is_hub),
    }


def _send_at(skip_code: str, remain_s: float, eta_s: float, is_hub: bool) -> float:
    """Unix: kiedy ruszyć z huba, by dolecieć kilka sekund przed końcem kolejki."""
    if is_hub or skip_code in ("hub", "brak_huba", "autobudowa", "brak_paczki", "wylaczona"):
        return 0.0
    wait = max(0.0, float(remain_s or 0) - float(eta_s or 0) - _ARRIVE_LEAD_S)
    return time.time() + wait


def _queue_sort_key(row: dict[str, Any]) -> tuple:
    at = float(row.get("send_at") or 0)
    if row.get("is_hub"):
        return (0, 0.0, str(row.get("name") or ""))
    if at <= 0:
        return (2, 9e15, str(row.get("name") or ""))
    return (1, at, str(row.get("name") or ""))


def _assign_queue_ranks(rows: list[dict[str, Any]]) -> None:
    queue = [row for row in rows if not row.get("is_hub") and float(row.get("send_at") or 0) > 0]
    queue.sort(key=lambda row: (float(row.get("send_at") or 0), str(row.get("name") or "")))
    total = len(queue)
    seen = {str(row.get("planet_id") or "") for row in queue}
    for i, row in enumerate(queue, start=1):
        row["rank"] = i
        row["rank_total"] = total
    for row in rows:
        pid = str(row.get("planet_id") or "")
        if pid in seen:
            continue
        row["rank"] = 0
        row["rank_total"] = total


def preview_all(account: Account) -> dict[str, dict[str, Any]]:
    """planet_id → paczka dosyłu + ranking (1 = najbliższa wysyłka)."""
    hub = find_hub(account)
    rows = [_row_from_planet(planet, hub) for planet in account.planets.values()]
    _assign_queue_ranks(rows)
    return {str(row["planet_id"]): row for row in rows}


def _coords_label(galaxy: int, system: int, position: int) -> str:
    return f"{int(galaxy)}:{int(system)}:{int(position)}"


def outbound_transport_dests(trips: list | None) -> set[str]:
    """Koordy dest z własnym transportem TAM (powrót nie blokuje)."""
    out: set[str] = set()
    for trip in trips or []:
        if not trip.get("is_own", True):
            continue
        if int(trip.get("mission_type") or 0) != 3:
            continue
        phase = str(trip.get("phase") or "")
        if phase in ("return", "done"):
            continue
        dest = str(trip.get("dest_coords") or "").strip()
        if dest:
            out.add(dest.replace("[", "").replace("]", "").replace(" ", ""))
    return out


def dispatch_board(account: Account, trips: list | None = None) -> dict[str, Any]:
    """Karta WWW: hub + lista kolonii z skip (TAM z eventlisty)."""
    hub = find_hub(account)
    preview = preview_all(account)
    flying = outbound_transport_dests(trips)
    rows = []
    for planet in account.planets.values():
        row = dict(preview.get(planet.id) or {})
        dest = _coords_label(planet.galaxy, planet.system, planet.position)
        if row.get("can_send") and dest in flying:
            row["skip_code"] = "tam_w_locie"
            row["skip"] = "tam_w_locie"
            row["can_send"] = False
        rows.append(row)
    _assign_queue_ranks(rows)
    rows.sort(key=_queue_sort_key)
    return {
        "ok": True,
        "enabled": bool(settings.dispatch_enabled),
        "hub": None
        if hub is None
        else {
            "id": hub.id,
            "name": hub.name,
            "is_moon": hub.is_moon,
            "coords": _coords_label(hub.galaxy, hub.system, hub.position),
        },
        "rows": rows,
    }
