"""
Dosył: trzy niezależne źródła — Budowa, FŻ, Badania.

Hub nie liczy własnych budynków. Paczka Budowy bierze orders eko z schedule
(energia + min. 1 budynek, okno = max(2 h, lot TAM), max 5 budynków, 80% magu).
FŻ i Badania dokładają własny koszt, gdy ich źródło jest włączone.
send = max(0, koszt włączonych źródeł − kupka przy ETA).
Kolejka w grze → wylot, by dolecieć najwyżej 5 min przed końcem slotu.
Pusty slot → wylot od razu (uzupełnienie pierwszego kliku Planu).
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.hub_resolve import get_active_hub_id
from backend.bot.game.account.locks import building_blocked_until, shipyard_blocked_until
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.account.dispatch_sources import (
    build_dispatch_on,
    lab_research_dispatch_on,
    planet_dispatch_sources,
    planet_has_dispatch_source,
)
from backend.bot.game.calc.account import flight_params
from backend.bot.game.calc.costs import unit_cost, upgrade
from backend.bot.game.calc.data import BUILDINGS, RESEARCH, UNITS
from backend.bot.game.calc.flight import flight
from backend.bot.game.calc.roi import _wait_to_afford_s

_RES = ("metal", "crystal", "deuterium")
_SOLAR = 4
_SAT = 212
# Przylot najwyżej 5 min przed zejściem ostatniego budynku z kolejki.
def _early_arrival_max_s() -> float:
    try:
        value = float(getattr(settings, "dispatch_early_arrival_max_s", 300) or 300)
    except (TypeError, ValueError):
        value = 300.0
    return max(0.0, value)


def arrival_in_window(*, arrive_at: float, queue_end_at: float) -> bool:
    """True gdy przylot nie jest wcześniej niż koniec kolejki minus okno."""
    if float(queue_end_at) <= 0:
        return True
    return float(arrive_at) + 1e-6 >= float(queue_end_at) - _early_arrival_max_s()


def _package_send_at(send_at: float, moment: float, hub: HubPlace | None) -> float:
    send = float(send_at) if float(send_at) > 0 else float(moment)
    if send < moment:
        send = float(moment)
    if hub is not None and bool(getattr(hub, "flying", False)):
        land_at = float(getattr(hub, "land_at", 0) or 0)
        if land_at > send:
            send = land_at
    return send


def _queue_ready_for_arrival(*, idle: bool, remain_s: float, arrive_at: float, moment: float) -> bool:
    """Kolejka wchodzi do paczki, gdy jest wolna albo kończy się w oknie przylotu."""
    if idle or float(remain_s) <= 0:
        return True
    queue_end = float(moment) + float(remain_s)
    return arrival_in_window(arrive_at=float(arrive_at), queue_end_at=queue_end)
# Duża paczka na starym pasku planety — najpierw odśwież kupkę.
STALE_SCAN_S = 30 * 60
LARGE_SEND_MIN = 5_000_000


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
    flying: bool = False
    land_at: float = 0.0
    dest_name: str = ""
    cargo_source: str = ""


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


def find_dispatch_origin(account: Account) -> HubPlace | None:
    """Start dosyłu: w ciągłym FS księżyc postoju FS (chwilowy hub), inaczej aktywny hub."""
    from backend.bot.game.fleet.continuous_fs import (
        continuous_fs_on,
        cycle_state,
        dispatch_origin_id,
        flying_hub_dest_id,
        resolve_fs_cargo,
    )

    if continuous_fs_on():
        dest_id = flying_hub_dest_id()
        if dest_id:
            moon = account.moon(dest_id) if hasattr(account, "moon") else (account.moons or {}).get(dest_id)
            if moon is None:
                return None
            place = _hub_place_from_moon(account, dest_id, moon)
            state = cycle_state()
            cargo = resolve_fs_cargo(state, account=account)
            place.flying = True
            place.land_at = float(state.get("eta") or 0)
            place.dest_name = place.name
            place.cargo_source = str(cargo.get("source") or "")
            land_at = float(place.land_at or 0)
            clock = ""
            if land_at > 0:
                from datetime import datetime

                clock = datetime.fromtimestamp(land_at).strftime("%H:%M")
            if clock:
                place.name = f"hub FS na {place.dest_name} od {clock}"
            else:
                place.name = f"hub FS na {place.dest_name}"
            return place
        oid = dispatch_origin_id()
        if not oid:
            return None
        moon = account.moon(oid) if hasattr(account, "moon") else (account.moons or {}).get(oid)
        if moon is not None:
            return _hub_place_from_moon(account, oid, moon)
        return None
    return find_hub(account)


def _continuous_fs_on() -> bool:
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on

    return bool(continuous_fs_on())


def _hub_select_label(hub: HubPlace) -> str:
    if bool(getattr(hub, "flying", False)):
        return "ruchomy (FS)"
    return str(hub.name or "")


def plan_hub(account: Account) -> HubPlace | None:
    """Hub do planu i panelu. W ciągłym FS w locie = FS, nie księżyc."""
    from backend.bot.game.fleet.continuous_fs import continuous_fs_on

    if continuous_fs_on():
        return find_dispatch_origin(account)
    return find_hub(account)


def find_hub(account: Account) -> HubPlace | None:
    hid = get_active_hub_id(account, settings)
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
    moon = account.moon(hid) if hasattr(account, "moon") else (account.moons or {}).get(hid)
    if moon is not None:
        return _hub_place_from_moon(account, hid, moon)
    # Pasek tylko gdy Account.moons jeszcze puste (pierwszy start przed syncem).
    if account.moons:
        return None
    try:
        from backend.bot.game.planet_watch import get_planets_snapshot

        rows = list(get_planets_snapshot().get("planets") or [])
    except Exception:
        rows = []
    for row in rows:
        watch_moon = row.get("moon") if isinstance(row, dict) else None
        if not isinstance(watch_moon, dict):
            continue
        if str(watch_moon.get("planet_id") or "").strip() != hid:
            continue
        g, s, p = _parse_coords(str(watch_moon.get("coords") or row.get("coords") or ""))
        parent_id = str(row.get("planet_id") or "").strip()
        parent = account.planet(parent_id) if parent_id else None
        if parent is not None and (g, s, p) == (0, 0, 0):
            g, s, p = _coords(parent)
        name = str(watch_moon.get("name") or row.get("name") or (parent.name if parent else hid))
        return HubPlace(
            id=hid,
            name=f"{name} (k)" if not str(name).endswith("(k)") else str(name),
            galaxy=g,
            system=s,
            position=p,
            is_moon=True,
            planet_id=parent_id,
        )
    return None


def _hub_place_from_moon(account: Account, hid: str, moon: Any) -> HubPlace:
    parent_id = str(getattr(moon, "parent_planet_id", "") or "").strip()
    parent = account.planet(parent_id) if parent_id else None
    g, s, p = _parse_coords(str(getattr(moon, "coords", "") or ""))
    if parent is not None and (g, s, p) == (0, 0, 0):
        g, s, p = _coords(parent)
    from backend.bot.game.account.place_names import moon_label

    name = moon_label(account, moon) or str(hid)
    return HubPlace(
        id=hid,
        name=name,
        galaxy=g,
        system=s,
        position=p,
        is_moon=True,
        planet_id=parent_id,
    )


def _item_name(item_id: int, to_level: int) -> str:
    row = BUILDINGS.get(item_id) or RESEARCH.get(item_id) or UNITS.get(item_id)
    if row:
        name = str(row[1])
    elif item_id in UNITS:
        name = f"Statek {item_id}"
    else:
        name = f"Budynek {item_id}"
    if item_id in UNITS:
        return name
    return f"{name} {to_level}" if to_level else name


def _order_label(step: dict[str, Any]) -> str:
    """Nazwa kroku na kartę: znane id statku/obrony zawsze z UNITS."""
    item_id = int(step.get("item_id") or step.get("tech_id") or 0)
    to_level = int(step.get("to_level") or 0)
    qty = max(1, int(step.get("quantity") or 1))
    if item_id in UNITS:
        name = _item_name(item_id, to_level)
        if item_id == _SAT:
            return f"{name} ×{qty}"
        return name
    label = str(step.get("label") or step.get("name") or "").strip()
    sat_qty = int(step.get("sat_qty") or 0)
    if sat_qty > 0 and "Satelita" not in label:
        base = label if label and not label.startswith("Budynek ") else _item_name(item_id, to_level)
        return f"{base} + Satelita słoneczny ×{sat_qty}"
    if label and not label.startswith("Budynek "):
        return label
    return _item_name(item_id, to_level)


def _role(step: dict[str, Any]) -> str:
    item_id = int(step.get("item_id") or 0)
    if item_id == _SAT or str(step.get("kind") or "") == "ship":
        return "sat"
    if item_id == _SOLAR:
        return "solar"
    return "eco"


def _is_lf_sat_order(step: dict[str, Any]) -> bool:
    """Satelity energia_fz należą do źródła FŻ, nie do paczki Budowy."""
    item_id = int(step.get("item_id") or 0)
    if item_id != _SAT and str(step.get("kind") or "") != "ship":
        return False
    return "energia_fz" in str(step.get("why") or "")


def _is_building(step: dict[str, Any]) -> bool:
    return _role(step) != "sat"


def _is_energy(step: dict[str, Any]) -> bool:
    return _role(step) in ("sat", "solar")


def _cost(step: dict[str, Any]) -> dict[str, int]:
    return {key: int(step.get(key) or 0) for key in _RES}


def _energy_prefix(pending: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    i = 0
    while i < len(pending) and _is_energy(pending[i]):
        i += 1
    return pending[:i], pending[i:]


def _click_label(steps: list[dict[str, Any]]) -> str:
    parts: list[str] = []
    for step in steps:
        label = _order_label(step)
        if label:
            parts.append(label)
    return " + ".join(parts)


def _sum_cost(steps: list[dict[str, Any]]) -> dict[str, int]:
    out = {key: 0 for key in _RES}
    for step in steps:
        for key in _RES:
            out[key] += int(_cost(step)[key])
    return out


def _counted_n(steps: list[dict[str, Any]]) -> int:
    return sum(1 for step in steps if _role(step) == "eco")


def _building_n(steps: list[dict[str, Any]]) -> int:
    """Sloty kolejki gry: budynki (słońce + eko), bez satelit."""
    return sum(1 for step in steps if _is_building(step))


def pack_horizon_s() -> int:
    minutes = int(getattr(settings, "dispatch_pack_horizon_m", 120) or 120)
    return max(0, minutes) * 60


def pack_storage_pct() -> int:
    pct = int(getattr(settings, "dispatch_pack_storage_pct", 80) or 80)
    return max(1, min(100, pct))


def _work_s(steps: list[dict[str, Any]]) -> int:
    total = 0
    for step in steps:
        if _role(step) != "eco":
            continue
        total += max(1, int(step.get("seconds") or 0))
    return total


def _complete_paid(planet: Planet) -> dict[int, int]:
    return planet.levels_after_paid_queue()


def _unpaid_after(planet: Planet, levels: dict[int, int] | None = None) -> list[dict[str, Any]]:
    del levels
    steps: list[dict[str, Any]] = []
    for step in planet.unpaid_build_steps():
        row = dict(step)
        row["label"] = _order_label(row)
        steps.append(row)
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
        row["label"] = f"Satelita słoneczny ×{qty}"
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
        row["label"] = _item_name(item_id, to_level) + " (energia)"
    else:
        row["label"] = _order_label(row)
    row["to_level"] = to_level
    return row


def _step_lock_until(planet: Planet, step: dict[str, Any], now: float) -> float:
    """Kiedy ten krok z osi wolno ruszyć (blokada silnika albo start_at po odblokowaniu)."""
    item_id = int(step.get("item_id") or 0)
    kind = str(step.get("kind") or "")
    if kind == "ship" or item_id == _SAT:
        until, _reason = shipyard_blocked_until(planet, now)
    else:
        until, _reason = building_blocked_until(planet.account, planet, item_id, now)
    start_at = float(step.get("start_at") or 0)
    # Start z osi po odblokowaniu — okno wysyłki liczy się od tej chwili.
    if until > now + 1.0 and start_at > until:
        until = start_at
    return until


def _pending_from_orders(
    planet: Planet,
    orders: list | None,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Nieopłacone kliknięcia z wyniku schedule — dispatch sam nie liczy osi."""
    levels = _complete_paid(planet)
    sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)
    out: list[dict[str, Any]] = []
    moment = time.time() if now is None else float(now)
    for raw in orders or []:
        if not isinstance(raw, dict):
            continue
        if raw.get("paid"):
            continue
        if int(raw.get("item_id") or 0) <= 0:
            continue
        if _is_lf_sat_order(raw):
            continue
        # Lab przeskoczony na osi nie wchodzi; zablokowany krok czeka na realny start.
        lock_until = _step_lock_until(planet, raw, moment)
        if lock_until > moment + 1.0 and int(raw.get("item_id") or 0) == 31:
            continue
        # Aktywny wpis kolejki nie wchodzi do paczki, nawet przy starej fladze paid=false.
        skip_active = False
        for i, qrow in enumerate(planet.build_queue or []):
            same = int(qrow.get("id") or 0) == int(raw.get("item_id") or 0) and int(
                qrow.get("to") or 0
            ) == int(raw.get("to_level") or raw.get("to") or 0)
            if same and hasattr(planet, "row_is_paid") and planet.row_is_paid(qrow, i, moment):
                skip_active = True
                break
        if skip_active:
            continue
        step = _normalize_step(dict(raw), levels, planet)
        out.append(step)
        sats = _apply_step(levels, sats, step)
    return out


def _planet_needs_sync(account: Account | None, planet_id: str) -> bool:
    if account is None:
        return False
    sync = (account.pending_transports or {}).get("needs_sync") or []
    return str(planet_id) in {str(x) for x in sync}


def planet_land_hold(planet: Planet | None) -> bool:
    """Dolot już dopisany, pasek jeszcze go nie zaksięgował."""
    if planet is None:
        return False
    return bool(planet.pending_lands)


def planet_bar_age_s(planet: Planet | None, now: float | None = None) -> float:
    """Ile sekund od ostatniego realnego odczytu paska tej planety."""
    if planet is None:
        return 1e18
    moment = time.time() if now is None else float(now)
    at = float(planet.bar_at or 0)
    if at <= 0:
        return 1e18
    return max(0.0, moment - at)


def cargo_total(cargo: dict[str, int] | None) -> int:
    row = cargo or {}
    return int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)


def large_send_needs_refresh(
    planet: Planet | None,
    cargo: dict[str, int] | None,
    now: float | None = None,
) -> bool:
    """Duża paczka i stary pasek celu — przed wysyłką trzeba wejść na planetę."""
    if cargo_total(cargo) <= LARGE_SEND_MIN:
        return False
    return planet_bar_age_s(planet, now) > STALE_SCAN_S


def large_send_allowed(
    planet: Planet | None,
    cargo: dict[str, int] | None,
    now: float | None = None,
    *,
    refreshed: bool = False,
) -> bool:
    """False = nie wysyłaj dużej paczki na starym skanie bez odświeżenia."""
    if not large_send_needs_refresh(planet, cargo, now):
        return True
    if not refreshed:
        return False
    return planet_bar_age_s(planet, now) <= STALE_SCAN_S


def _local_at_eta(
    stock: dict[str, int],
    rates: dict[str, int],
    caps: dict[str, int],
    eta_s: float,
    incoming: dict[str, int] | None = None,
) -> dict[str, int]:
    out: dict[str, int] = {}
    hours = max(0.0, float(eta_s)) / 3600.0
    fly = incoming or {}
    for key in _RES:
        have = int(stock.get(key) or 0)
        cap = int(caps.get(key) or 0)
        rate = int(rates.get(key) or 0)
        # Cap tnie tylko przyrost z produkcji. Kupka ponad magazyn zostaje.
        if cap > 0 and have >= cap:
            grown = have
        else:
            grown = have + int(rate * hours)
            if cap > 0:
                grown = min(grown, cap)
        # Lot w drodze nie znika przez sufit magazynu — i tak wyląduje.
        grown += int(fly.get(key) or 0)
        out[key] = max(0, int(grown))
    return out


def _send_of(cost: dict[str, int], local: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(cost.get(key) or 0) - int(local.get(key) or 0)) for key in _RES}


def _next_pack_gap_s(eta_s: int) -> int:
    """Okno paczki = max(horyzont 2 h, lot TAM)."""
    return max(pack_horizon_s(), max(0, int(eta_s)))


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


def _slot1_row(planet: Planet, now: float | None = None) -> dict[str, Any] | None:
    moment = time.time() if now is None else float(now)
    for i, row in enumerate(planet.build_queue or []):
        paid = planet.row_is_paid(row, i, moment) if hasattr(planet, "row_is_paid") else bool(row.get("paid"))
        if not paid:
            continue
        end = float(row.get("end") or 0)
        if end > moment:
            return row
    return None


def _queue_running(planet: Planet, now: float | None = None) -> bool:
    """True gdy w grze leci opłacony budynek z timerem."""
    return _slot1_row(planet, now) is not None


def _load_last_packs() -> dict[str, Any]:
    from backend.bot.game.account.model import copy_dispatch_last
    from backend.bot.game.account.store import load_account

    return copy_dispatch_last(load_account().dispatch_last)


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
                "label": _order_label(row),
            }
        )
    from backend.bot.game.account.model import copy_dispatch_last
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Account) -> bool:
        data = copy_dispatch_last(account.dispatch_last)
        data[pid] = {"orders": eco, "sent_at": time.time()}
        account.dispatch_last = data
        return True

    mutate_account(_apply, save=True)


def _queue_row_label(row: dict[str, Any]) -> str:
    name = str(row.get("name") or "").strip()
    to_level = int(row.get("to") or row.get("to_level") or 0)
    if name and to_level:
        return f"{name} {to_level}"
    if name:
        return name
    return _item_name(int(row.get("id") or row.get("item_id") or 0), to_level)


def _queue_remain(planet: Planet, now: float | None = None) -> tuple[float, str]:
    """Koniec kolejki z obiektu planety — ta sama godzina co karta / oś."""
    moment = time.time() if now is None else float(now)
    return planet.queue_remain(moment)


def _slot1_label(planet: Planet, now: float | None = None) -> str:
    row = _slot1_row(planet, now)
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
        "label": _order_label(step),
        "metal": int(cost["metal"]),
        "crystal": int(cost["crystal"]),
        "deuterium": int(cost["deuterium"]),
    }


def _next_build_step(planet: Planet, pending: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    rows = pending if pending is not None else []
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
    """Źródło Budowa: globalna Autobudowa i planeta bez pauzy budowy."""
    return build_dispatch_on(planet_id)


def _is_hub_planet(planet: Planet, hub: HubPlace | None) -> bool:
    if hub is None or hub.is_moon:
        return False
    return str(planet.id) == str(hub.id)


def _first_pending_step(
    planet: Planet,
    pending: list[dict[str, Any]] | None = None,
) -> dict[str, Any] | None:
    rows = pending if pending is not None else []
    return rows[0] if rows else None


def _has_cost(cost: dict[str, int]) -> bool:
    return bool(cost["metal"] or cost["crystal"] or cost["deuterium"])


def _sub_stock(local: dict[str, int], cost: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(local.get(key) or 0) - int(cost.get(key) or 0)) for key in _RES}


def _stock_after_pack(
    steps: list[dict[str, Any]],
    local: dict[str, int],
) -> dict[str, int]:
    """Kupka przy ETA po przyjęciu braku na tę paczkę."""
    cost = _sum_cost(steps)
    send = _send_of(cost, local)
    return {key: int(local.get(key) or 0) + int(send[key]) for key in _RES}


def _exceeds_storage_pct(
    steps: list[dict[str, Any]],
    local: dict[str, int],
    caps: dict[str, int],
    pct: int,
) -> bool:
    """True gdy po paczce którykolwiek M/K/D przekroczy pct% magazynu."""
    after = _stock_after_pack(steps, local)
    for key in _RES:
        cap = int(caps.get(key) or 0)
        if cap <= 0:
            continue
        if int(after[key]) * 100 > int(cap) * int(pct):
            return True
    return False


def _pack_steps(
    pending: list[dict[str, Any]],
    gap_s: int,
    *,
    local: dict[str, int] | None = None,
    caps: dict[str, int] | None = None,
    storage_pct: int | None = None,
) -> list[dict[str, Any]]:
    """
    Prefiks energii + min. 1 budynek (nawet ponad magazyn).
    Dokładaj, dopóki czas budowy < okno i < 5 budynków i następny nie przebije 80% magu.
    """
    prefix, rest = _energy_prefix(pending)
    first_eco = rest[0] if rest else None
    picked: list[dict[str, Any]] = list(prefix)
    if first_eco is not None:
        picked.append(first_eco)
        rest = rest[1:]
    else:
        rest = []
    window = max(0, int(gap_s))
    local = local or {key: 0 for key in _RES}
    caps = caps or {key: 0 for key in _RES}
    pct = pack_storage_pct() if storage_pct is None else int(storage_pct)
    if _work_s(picked) >= window:
        return picked
    for step in rest:
        if _building_n(picked) >= 5:
            return picked
        cand = picked + [step]
        if _exceeds_storage_pct(cand, local, caps, pct):
            return picked
        picked = cand
        if _work_s(picked) >= window:
            return picked
    return picked


def _row_from_planet(
    planet: Planet,
    hub: HubPlace | None,
    *,
    orders: list | None = None,
    account: Account | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    moment = time.time() if now is None else float(now)
    hourly = planet.effective_hourly() if hasattr(planet, "effective_hourly") else {}
    pot = {
        "metal": int((hourly or {}).get("metal") or 0),
        "crystal": int((hourly or {}).get("crystal") or 0),
        "deuterium": int((hourly or {}).get("deuterium") or 0),
    }
    caps = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    eta_s = _flight_eta_s(hub, planet)
    gap_s = _next_pack_gap_s(eta_s)
    live_for_fly = account if account is not None else getattr(planet, "account", None)
    incoming = {key: 0 for key in _RES}
    if live_for_fly is not None:
        from backend.bot.game.account.incoming import incoming_stock_for_planet

        incoming = incoming_stock_for_planet(live_for_fly, planet)
    local = _local_at_eta(stock, pot, caps, eta_s, incoming)
    build_on = _autobuild_on(planet.id)
    pending = _pending_from_orders(planet, orders, moment) if build_on else []
    prefix, rest = _energy_prefix(pending)
    first_eco = rest[0] if rest else None
    first_click = list(prefix) + ([first_eco] if first_eco is not None else [])
    first_cost = _sum_cost(first_click) if first_click else {key: 0 for key in _RES}
    self_paid = bool(first_click and _has_cost(first_cost) and _covers(local, first_cost))
    local_send = _sub_stock(local, first_cost) if self_paid else dict(local)
    steps = _pack_steps(pending, gap_s, local=local, caps=caps)
    cost = _sum_cost(steps)
    send = _send_of(cost, local)
    wait = _wait_to_afford_s(stock, pot, cost if cost else {"metal": 1, "crystal": 0, "deuterium": 0})
    if not steps:
        wait = 0.0
    is_hub = _is_hub_planet(planet, hub)
    remain_s, remain_label = _queue_remain(planet, moment)
    queue_running = _queue_running(planet, moment)
    timing_remain = remain_s if queue_running else 0.0
    lock_remain = 0.0
    if pending:
        lock_until = _step_lock_until(planet, pending[0], moment)
        if lock_until > moment + 1.0:
            lock_remain = lock_until - moment
            timing_remain = max(timing_remain, lock_remain)
    if first_click:
        next_step = {
            "label": _click_label(first_click),
            "metal": int(first_cost["metal"]),
            "crystal": int(first_cost["crystal"]),
            "deuterium": int(first_cost["deuterium"]),
        }
    else:
        next_step = _next_build_step(planet, pending)
    next_cost = {key: int(next_step.get(key) or 0) for key in _RES}
    skip_code = ""
    live = account if account is not None else getattr(planet, "account", None)

    if is_hub:
        skip_code = "hub"
    elif hub is None:
        skip_code = "brak_huba"
    elif not _dispatch_on(planet.id):
        skip_code = "wylaczona"
    elif _planet_needs_sync(live, planet.id):
        skip_code = "needs_sync"
    elif planet_land_hold(planet):
        skip_code = "dolot_hold"
    elif not build_on:
        skip_code = "brak_paczki"
    elif timing_remain > float(eta_s) + _early_arrival_max_s() and timing_remain > 0:
        skip_code = "za_wczesnie"
    elif send["metal"] + send["crystal"] + send["deuterium"] <= 0:
        skip_code = "brak_paczki"
    orders = [
        {
            "label": _order_label(step),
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
        "gap_s": 0 if is_hub else gap_s,
        "remain_s": remain_s,
        "lock_remain_s": lock_remain,
        "queue_running": queue_running,
        "slot1_label": remain_label or _slot1_label(planet, moment),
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
        "self_paid_label": _click_label(first_click) if self_paid else "",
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
        "cap_metal": caps["metal"],
        "cap_crystal": caps["crystal"],
        "cap_deuterium": caps["deuterium"],
        "seconds": _work_s(steps),
        "n": _counted_n(steps),
        "orders": [] if is_hub else orders,
        "rank": 0,
        "rank_total": 0,
        "hub_name": hub.name if hub is not None else "",
        "hub_id": hub.id if hub is not None else "",
        "skip_code": skip_code,
        "skip": skip_code,
        "pack_kind": "build",
        "dispatch_on": (not is_hub) and _dispatch_on(planet.id),
        "can_send": (not is_hub) and skip_code == "",
        "send_at": _send_at(skip_code, timing_remain, eta_s, is_hub, now=moment),
    }


def _send_at(
    skip_code: str,
    remain_s: float,
    eta_s: float,
    is_hub: bool,
    now: float | None = None,
) -> float:
    """Unix: kiedy ruszyć z huba, by nie wylądować wcześniej niż okno przed końcem kolejki."""
    if is_hub or skip_code in (
        "hub",
        "brak_huba",
        "brak_zadan",
        "brak_paczki",
        "wylaczona",
        "needs_sync",
        "dolot_hold",
        "malo_statkow",
        "pula",
    ):
        return 0.0
    wait = max(0.0, float(remain_s or 0) - float(eta_s or 0) - _early_arrival_max_s())
    moment = time.time() if now is None else float(now)
    return moment + wait


def _queue_sort_key(row: dict[str, Any]) -> tuple:
    from backend.bot.game.account.hub_queue import _PRIO

    if row.get("is_hub"):
        return (0, 0, 0.0, str(row.get("name") or ""))
    group = int(row.get("group") or 0)
    skip = str(row.get("skip_code") or row.get("skip") or "")
    if group <= 0:
        if row.get("can_send") or skip in ("po_ladowaniu", "hub_w_drodze", "tam_w_locie"):
            group = 1
        elif skip == "pula":
            group = 2
        elif skip in ("za_wczesnie", "za wcześnie"):
            group = 3
        else:
            group = 4
    need = float(row.get("need_at") or 0)
    return (
        group,
        _PRIO.get(str(row.get("priority") or "sredni"), 9),
        need if need > 0 else 9e15,
        str(row.get("name") or ""),
    )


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


def _clone_dispatch_row(row: dict[str, Any]) -> dict[str, Any]:
    out = dict(row)
    out["orders"] = [dict(step) for step in (row.get("orders") or []) if isinstance(step, dict)]
    out.pop("followup", None)
    return out


def _clear_research_from_build(row: dict[str, Any]) -> None:
    """Budowa w osobnej paczce nie niesie badania z późniejszej kolejki."""
    row["research_separate"] = True
    row["research_label"] = ""
    row["research_metal"] = 0
    row["research_crystal"] = 0
    row["research_deuterium"] = 0
    row["research_remain_s"] = 0.0
    row["research_end_at"] = 0.0
    if str(row.get("purpose") or "") == "research":
        row["purpose"] = ""


def _fill_research_fields(
    row: dict[str, Any],
    *,
    r_label: str,
    need_r: dict[str, int],
    remain_r: float,
    idle: bool,
    moment: float,
) -> None:
    row["research_label"] = r_label
    row["research_metal"] = int(need_r["metal"])
    row["research_crystal"] = int(need_r["crystal"])
    row["research_deuterium"] = int(need_r["deuterium"])
    row["research_remain_s"] = 0.0 if idle else float(remain_r)
    row["research_end_at"] = 0.0 if idle or remain_r <= 0 else moment + float(remain_r)
    row["lab_idle"] = bool(idle)


def _apply_research_timing(
    row: dict[str, Any],
    *,
    send: dict[str, int],
    send_at: float,
    moment: float,
    pack_kind: str,
    r_label: str,
) -> None:
    send_n = int(send["metal"]) + int(send["crystal"]) + int(send["deuterium"])
    skip = str(row.get("skip_code") or "")
    if skip in ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold"):
        pass
    elif send_n <= 0:
        skip = "brak_paczki"
    elif send_at > moment + 1.0:
        skip = "za_wczesnie"
    else:
        skip = ""
    row["metal"] = int(send["metal"])
    row["crystal"] = int(send["crystal"])
    row["deuterium"] = int(send["deuterium"])
    row["purpose"] = "research"
    row["pack_kind"] = pack_kind
    row["skip_code"] = skip
    row["skip"] = skip
    row["can_send"] = skip == "" and send_n > 0
    row["send_at"] = 0.0 if skip in ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold", "brak_paczki") else float(send_at)
    if r_label:
        row["next_label"] = r_label


def apply_lab_research(
    account: Account,
    row: dict[str, Any],
    planet: Planet,
    hub: HubPlace | None,
    now: float | None = None,
) -> None:
    """
    Lab: dosył na badanie ma własny termin (od razu albo 60 s przed końcem badania).
    Nie czeka na koniec budowy. W tym samym oknie — wspólna paczka; inaczej osobny wiersz.
    """
    from backend.bot.game.account.locks import research_blocked_until
    from backend.bot.game.account.research_plan import (
        job_cost,
        lab_id,
        lab_idle,
        next_job,
        research_click_on,
        research_remain_s,
    )

    row.setdefault("pack_kind", "build")
    if not lab_research_dispatch_on(account, str(planet.id)):
        return
    moment = time.time() if now is None else float(now)
    blocked_until, _why = research_blocked_until(account, moment)
    if blocked_until > moment + 1e-6:
        return
    if str(planet.id) != lab_id(account):
        return
    if row.get("is_hub"):
        return
    if str(row.get("skip_code") or "") in ("needs_sync", "dolot_hold"):
        return
    if not _dispatch_on(planet.id):
        return

    eta_s = float(row.get("eta_s") or 0)
    job = next_job(account)
    local = {key: int(row.get(f"local_{key}") or 0) for key in _RES}
    build_cost = {key: int(row.get(f"cost_{key}") or 0) for key in _RES}
    if not _autobuild_on(planet.id):
        build_cost = {key: 0 for key in _RES}

    need_r = {key: 0 for key in _RES}
    r_label = ""
    if job is not None:
        cost = job_cost(account, job)
        for key in _RES:
            need_r[key] = int(cost[key])
        kind = "+5" if str(job.get("kind")) == "plus5" else "+1"
        to_level = int(job.get("to") or 0)
        name = str(job.get("name") or job.get("id") or "")
        r_label = f"{name} {to_level} {kind}".strip() if to_level else f"{name} {kind}".strip()

    remain_r = research_remain_s(account, now=moment)
    idle = lab_idle(account)
    _fill_research_fields(row, r_label=r_label, need_r=need_r, remain_r=remain_r, idle=idle, moment=moment)
    row["build_need_metal"] = int(build_cost["metal"])
    row["build_need_crystal"] = int(build_cost["crystal"])
    row["build_need_deuterium"] = int(build_cost["deuterium"])

    if job is None:
        return

    leftover = _sub_stock(local, need_r)
    lack_r = {key: max(0, int(need_r[key]) - int(local[key])) for key in _RES}
    covers_build = _autobuild_on(planet.id) and _covers(local, build_cost) and _has_cost(build_cost)
    steal = covers_build and any(int(leftover[key]) < int(build_cost[key]) for key in _RES)
    research_cargo = any(lack_r[key] > 0 for key in _RES) or steal
    if not research_cargo:
        return

    if idle:
        r_send_at = moment
    else:
        wait = max(0.0, remain_r - eta_s - _early_arrival_max_s())
        r_send_at = moment + wait
    b_send_at = float(row.get("send_at") or 0)
    b_skip = str(row.get("skip_code") or "")
    build_ready = b_skip not in (
        "za_wczesnie",
        "hub",
        "brak_huba",
        "wylaczona",
        "brak_zadan",
        "brak_paczki",
    )
    similar = False
    if b_skip not in ("hub", "brak_huba", "wylaczona", "brak_zadan"):
        first_at = r_send_at
        if b_send_at > 0:
            first_at = min(r_send_at, b_send_at) if r_send_at > 0 else b_send_at
        arrive_at = _package_send_at(first_at, moment, hub) + eta_s
        build_idle = not bool(row.get("queue_running"))
        build_remain = float(row.get("remain_s") or 0)
        similar = _queue_ready_for_arrival(
            idle=build_idle, remain_s=build_remain, arrive_at=arrive_at, moment=moment
        ) and _queue_ready_for_arrival(
            idle=idle, remain_s=remain_r, arrive_at=arrive_at, moment=moment
        )
        if not similar and build_ready and idle and (idle or remain_r <= 0):
            similar = True
    combine = steal or similar

    if combine:
        send = {key: max(0, int(need_r[key]) + int(build_cost[key]) - int(local[key])) for key in _RES}
        send_at = r_send_at
        if b_send_at > 0:
            send_at = min(r_send_at, b_send_at) if r_send_at > 0 else b_send_at
        if idle or (build_ready and r_send_at <= moment + 1.0):
            send_at = moment
        _apply_research_timing(
            row,
            send=send,
            send_at=send_at,
            moment=moment,
            pack_kind="both",
            r_label=r_label,
        )
        return

    research_send = dict(lack_r)
    research_row = _clone_dispatch_row(row)
    research_row["orders"] = []
    research_row["n"] = 0
    research_row["seconds"] = 0
    research_row["cost_metal"] = 0
    research_row["cost_crystal"] = 0
    research_row["cost_deuterium"] = 0
    _fill_research_fields(
        research_row,
        r_label=r_label,
        need_r=need_r,
        remain_r=remain_r,
        idle=idle,
        moment=moment,
    )
    research_row["build_need_metal"] = 0
    research_row["build_need_crystal"] = 0
    research_row["build_need_deuterium"] = 0
    _apply_research_timing(
        research_row,
        send=research_send,
        send_at=r_send_at,
        moment=moment,
        pack_kind="research",
        r_label=r_label,
    )

    build_row = _clone_dispatch_row(row)
    build_row["pack_kind"] = "build"
    build_row["purpose"] = ""
    _clear_research_from_build(build_row)

    research_first = True
    if b_send_at > 0 and r_send_at > b_send_at + 1.0:
        research_first = False
    if research_first:
        follow = build_row
        row.clear()
        row.update(research_row)
        row["followup"] = follow
    else:
        row.clear()
        row.update(build_row)
        row["followup"] = research_row
        row["pack_kind"] = "build"


def preview_all(
    account: Account,
    plans: dict[str, Any] | None = None,
    *,
    hub: HubPlace | None = None,
    now: float | None = None,
) -> dict[str, dict[str, Any]]:
    """planet_id → szkic paczki z przekazanego wyniku schedule."""
    if hub is None:
        hub = plan_hub(account)
    plans = plans or {}
    rows = []
    for planet in account.planets.values():
        plan = plans.get(str(planet.id)) or plans.get(planet.id) or {}
        orders = list(plan.get("orders") or []) if isinstance(plan, dict) else []
        rows.append(_row_from_planet(planet, hub, orders=orders, account=account, now=now))
    return {str(row["planet_id"]): row for row in rows}


def _steps_cost(steps: list[dict[str, Any]]) -> dict[str, int]:
    cost = {key: 0 for key in _RES}
    for step in steps:
        for key in _RES:
            cost[key] += int(step.get(key) or 0)
    return cost


def _lack_of(cost: dict[str, int], stock: dict[str, int]) -> dict[str, int]:
    return {key: max(0, int(cost.get(key) or 0) - int(stock.get(key) or 0)) for key in _RES}


def _send_total(send: dict[str, int]) -> int:
    return int(send["metal"]) + int(send["crystal"]) + int(send["deuterium"])


def _left_after(stock: dict[str, int], cost: dict[str, int], send: dict[str, int]) -> dict[str, int]:
    return {
        key: max(0, int(stock[key]) + int(send[key]) - int(cost[key]))
        for key in _RES
    }


def _stamp_demand_send(
    row: dict[str, Any],
    *,
    send: dict[str, int],
    cost: dict[str, int],
    orders: list[dict[str, Any]],
    send_at: float,
    moment: float,
    pack_kind: str,
    purpose: str,
) -> None:
    send_n = _send_total(send)
    skip = ""
    if send_n <= 0:
        skip = "brak_paczki"
        send_at = 0.0
    elif send_at > moment + 1.0:
        skip = "za_wczesnie"
    row["orders"] = [dict(step) for step in orders]
    row["n"] = len(orders)
    row["cost_metal"] = int(cost["metal"])
    row["cost_crystal"] = int(cost["crystal"])
    row["cost_deuterium"] = int(cost["deuterium"])
    row["metal"] = int(send["metal"])
    row["crystal"] = int(send["crystal"])
    row["deuterium"] = int(send["deuterium"])
    row["pack_kind"] = pack_kind
    row["purpose"] = purpose
    row["skip_code"] = skip
    row["skip"] = skip
    row["can_send"] = skip == "" and send_n > 0
    row["send_at"] = float(send_at)
    if orders:
        first = orders[0]
        row["next_label"] = str(first.get("label") or row.get("next_label") or "")
        row["next_metal"] = int(first.get("metal") or 0)
        row["next_crystal"] = int(first.get("crystal") or 0)
        row["next_deuterium"] = int(first.get("deuterium") or 0)


def apply_planet_demand_line(
    account: Account,
    row: dict[str, Any],
    planet: Planet,
    plan: dict[str, Any],
    now: float | None = None,
    hub: HubPlace | None = None,
) -> None:
    """Jedna linia planety: dosył czyta zapotrzebowanie 120 min, bez dokładania kolejek."""
    moment = time.time() if now is None else float(now)
    if row.get("is_hub"):
        return
    hard = ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold")
    if str(row.get("skip_code") or "") in hard:
        return
    from backend.bot.game.account.demand import planet_demand_line
    from backend.bot.game.account.dispatch_sources import planet_dispatch_sources

    flags = planet_dispatch_sources(account, planet)
    from backend.bot.game.account.locks import labs_hold_research

    # Lab w planie / w budowie: oś może liczyć badania, dosył ich nie wysyła.
    send_research = bool(flags["research"]) and not labs_hold_research(account)
    demand = plan.get("demand") if isinstance(plan, dict) else None
    # Plan liczy eko zawsze; FŻ i badania według osi. Dosył bierze tylko włączone źródła.
    plan_build = True
    plan_lf = bool((plan or {}).get("include_lf"))
    plan_research = bool((plan or {}).get("include_research"))
    same_sources = (
        bool(flags["build"]) == plan_build
        and bool(flags["lf"]) == plan_lf
        and send_research == plan_research
    )
    if not isinstance(demand, dict) or not demand.get("steps") or not same_sources:
        axis = {
            "buildings": list((plan or {}).get("buildings") or (plan or {}).get("orders") or []),
            "shipyard": list((plan or {}).get("shipyard") or []),
            "lf_buildings": list((plan or {}).get("lf_buildings") or []),
            "lf_research": list((plan or {}).get("lf_research") or []),
            "research": list((plan or {}).get("research") or []),
        }
        demand = planet_demand_line(
            planet,
            axis,
            moment,
            include_build=bool(flags["build"]),
            include_lf=bool(flags["lf"]),
            include_research=send_research,
        )
    steps = [step for step in (demand.get("steps") or []) if isinstance(step, dict)]
    orders = [
        {
            "label": _order_label(step),
            "item_id": int(step.get("item_id") or step.get("tech_id") or 0),
            "to_level": int(step.get("to_level") or 0),
            "metal": int(step.get("metal") or 0),
            "crystal": int(step.get("crystal") or 0),
            "deuterium": int(step.get("deuterium") or 0),
            "seconds": int(step.get("seconds") or 0),
            "role": _role(step) if int(step.get("item_id") or 0) else str(step.get("kind") or "eco"),
            "quantity": int(step.get("quantity") or 1),
            "queue": str(step.get("queue") or ""),
            "sat_qty": int(step.get("sat_qty") or 0),
        }
        for step in steps
    ]
    row["seconds"] = int(demand.get("seconds") or 0)
    row["demand_label"] = str(demand.get("label") or "")
    skip = str(row.get("skip_code") or "")
    if skip in hard:
        return

    # Local = kupka + produkcja do ETA + lot w drodze. Bez tego dosył dubluje paczkę.
    stock = {
        "metal": int(row.get("local_metal") or planet.metal),
        "crystal": int(row.get("local_crystal") or planet.crystal),
        "deuterium": int(row.get("local_deuterium") or planet.deuterium),
    }
    build_orders = [step for step in orders if str(step.get("queue") or "") != "research"]
    research_orders = [step for step in orders if str(step.get("queue") or "") == "research"]
    build_cost = _steps_cost(build_orders)
    research_cost = _steps_cost(research_orders)
    build_send = _lack_of(build_cost, stock)
    research_send = _lack_of(research_cost, stock)
    build_need = _send_total(build_send) > 0
    research_need = _send_total(research_send) > 0
    if not build_need and not research_need:
        row["orders"] = orders
        row["n"] = len(orders)
        row["skip_code"] = "brak_paczki"
        row["skip"] = "brak_paczki"
        row["can_send"] = False
        row["send_at"] = 0.0
        row.pop("followup", None)
        return

    eta_s = float(row.get("eta_s") or 0)
    remain_s = float(row.get("remain_s") or 0)
    timing_remain = remain_s if bool(row.get("queue_running")) else 0.0
    lock_remain = float(row.get("lock_remain_s") or 0)
    if lock_remain > timing_remain:
        timing_remain = lock_remain
    build_at = moment
    if timing_remain > float(eta_s) + _early_arrival_max_s() and timing_remain > 0:
        # FŻ na wolnym slocie nie czeka na koniec budowy.
        lf_idle = True
        if flags["lf"]:
            from backend.bot.game.lifeforms.planner import lf_queue_idle

            lf_idle = lf_queue_idle(getattr(planet, "lf_building_queue", None), now=moment) or lf_queue_idle(
                getattr(planet, "lf_research_queue", None), now=moment
            )
        if not (flags["lf"] and lf_idle and not flags["build"]):
            build_at = moment + max(0.0, timing_remain - eta_s - _early_arrival_max_s())

    research_at = moment
    remain_r = 0.0
    lab_free = True
    if research_orders:
        from backend.bot.game.account.research_plan import lab_idle, research_remain_s

        remain_r = float(research_remain_s(account, now=moment) or 0)
        lab_free = bool(lab_idle(account))
        if not lab_free and remain_r > float(eta_s) + _early_arrival_max_s():
            research_at = moment + max(0.0, remain_r - eta_s - _early_arrival_max_s())

    build_kind = "lf" if flags["lf"] and not flags["build"] else "build"
    build_purpose = "lf" if build_kind == "lf" else ""
    if hub is None:
        hub = plan_hub(account)
    first_at = min(build_at, research_at) if research_need else build_at
    arrive_at = _package_send_at(first_at, moment, hub) + eta_s
    build_idle = not bool(row.get("queue_running"))
    same_time = _queue_ready_for_arrival(
        idle=build_idle,
        remain_s=timing_remain,
        arrive_at=arrive_at,
        moment=moment,
    ) and _queue_ready_for_arrival(
        idle=lab_free,
        remain_s=remain_r,
        arrive_at=arrive_at,
        moment=moment,
    )
    row.pop("followup", None)
    row["lf_combined"] = bool(flags["lf"])

    # Obie kolejki potrzebują surowców w tym samym oknie — jedna paczka.
    if build_need and research_need and same_time:
        both_cost = {key: build_cost[key] + research_cost[key] for key in _RES}
        both_send = _lack_of(both_cost, stock)
        send_at = min(build_at, research_at)
        _stamp_demand_send(
            row,
            send=both_send,
            cost=both_cost,
            orders=orders,
            send_at=send_at,
            moment=moment,
            pack_kind="both",
            purpose="research",
        )
        return

    # Jedna kolejka potrzebuje surowców — leci sama. Druga czeka na swój termin.
    if build_need and (not research_need or build_at <= research_at):
        _stamp_demand_send(
            row,
            send=build_send,
            cost=build_cost,
            orders=build_orders,
            send_at=build_at,
            moment=moment,
            pack_kind=build_kind,
            purpose=build_purpose,
        )
        _clear_research_from_build(row)
        if research_need:
            left = _left_after(stock, build_cost, build_send)
            follow = _clone_dispatch_row(row)
            _stamp_demand_send(
                follow,
                send=_lack_of(research_cost, left),
                cost=research_cost,
                orders=research_orders,
                send_at=research_at,
                moment=moment,
                pack_kind="research",
                purpose="research",
            )
            if research_orders:
                follow["research_label"] = str(research_orders[0].get("label") or "")
                follow["research_metal"] = int(research_cost["metal"])
                follow["research_crystal"] = int(research_cost["crystal"])
                follow["research_deuterium"] = int(research_cost["deuterium"])
                follow["research_remain_s"] = float(remain_r)
                follow["research_end_at"] = moment + float(remain_r) if remain_r > 0 else 0.0
            row["followup"] = follow
        return

    _stamp_demand_send(
        row,
        send=research_send,
        cost=research_cost,
        orders=research_orders,
        send_at=research_at,
        moment=moment,
        pack_kind="research",
        purpose="research",
    )
    if research_orders:
        row["research_label"] = str(research_orders[0].get("label") or "")
        row["research_metal"] = int(research_cost["metal"])
        row["research_crystal"] = int(research_cost["crystal"])
        row["research_deuterium"] = int(research_cost["deuterium"])
        row["research_remain_s"] = float(remain_r)
        row["research_end_at"] = moment + float(remain_r) if remain_r > 0 else 0.0
    if build_need:
        left = _left_after(stock, research_cost, research_send)
        follow = _clone_dispatch_row(row)
        _stamp_demand_send(
            follow,
            send=_lack_of(build_cost, left),
            cost=build_cost,
            orders=build_orders,
            send_at=build_at,
            moment=moment,
            pack_kind=build_kind,
            purpose=build_purpose,
        )
        _clear_research_from_build(follow)
        row["followup"] = follow


def plan_dispatch(
    account: Account,
    plans: dict[str, Any],
    *,
    hub: HubPlace | None = None,
    flying: set[str] | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """
    Plan dostaw z huba: snapshot + wynik schedule + pending/flying + aktywny hub.
    Nie woła schedule ani autobuild.
    """
    from backend.bot.game.account.hub_queue import apply_queue
    from backend.bot.game.account.incoming import coords_key, flying_dests_from_pending

    if hub is None:
        hub = plan_hub(account)
    tickets = preview_all(account, plans, hub=hub, now=now)
    dispatch: dict[str, Any] = {}
    by_id = {str(p.id): p for p in account.planets.values()}
    for pid, ticket in tickets.items():
        planet = by_id.get(str(pid))
        plan = plans.get(str(pid)) or {}
        packed = dispatch_from_plan(ticket, plan if isinstance(plan, dict) else {}, account, now=now)
        if planet is not None:
            apply_lab_research(account, packed, planet, hub, now=now)
            from backend.bot.game.lifeforms.dispatch import apply_lf_dispatch

            apply_lf_dispatch(account, packed, planet, hub, now=now)
            apply_planet_demand_line(
                account,
                packed,
                planet,
                plan if isinstance(plan, dict) else {},
                now=now,
                hub=hub,
            )
            finalize_dispatch_sources(account, packed, planet)
        dispatch[str(pid)] = packed
    flying_all = set(flying or [])
    flying_all |= flying_dests_from_pending(account)
    packed_rows: list[dict[str, Any]] = []
    for packed in dispatch.values():
        packed_rows.append(packed)
        follow = packed.get("followup")
        if isinstance(follow, dict):
            packed_rows.append(follow)
    for packed in packed_rows:
        dest = coords_key(
            f"{int(packed.get('galaxy') or 0)}:{int(packed.get('system') or 0)}:{int(packed.get('position') or 0)}"
        )
        if packed.get("can_send") and dest in flying_all:
            packed["skip_code"] = "tam_w_locie"
            packed["skip"] = "tam_w_locie"
            packed["can_send"] = False
            packed["send_at"] = 0.0
    apply_queue(account, packed_rows, hub)
    _assign_queue_ranks(packed_rows)
    return dispatch


def _order_card(step: dict[str, Any]) -> dict[str, Any]:
    return {
        "label": _order_label(step),
        "item_id": int(step.get("item_id") or 0),
        "to_level": int(step.get("to_level") or 0),
        "metal": int(step.get("metal") or 0),
        "crystal": int(step.get("crystal") or 0),
        "deuterium": int(step.get("deuterium") or 0),
        "seconds": int(step.get("seconds") or 0),
        "role": _role(step),
        "quantity": int(step.get("quantity") or 1),
    }


def _restore_build_dispatch(
    row: dict[str, Any],
    account: Account | None = None,
    now: float | None = None,
) -> None:
    """Paczka budowy jak w _row_from_planet: zapas na lot, okno przed końcem kolejki."""
    if row.get("is_hub"):
        return
    pid = str(row.get("planet_id") or "")
    # Planeta czeka na pasek po dolocie offline — nie zdejmuj blokady needs_sync.
    if str(row.get("skip_code") or "") == "needs_sync" or _planet_needs_sync(account, pid):
        row["skip_code"] = "needs_sync"
        row["skip"] = "needs_sync"
        row["can_send"] = False
        row["send_at"] = 0.0
        return
    planet_hold = account.planet(pid) if account is not None else None
    if str(row.get("skip_code") or "") == "dolot_hold" or planet_land_hold(planet_hold):
        row["skip_code"] = "dolot_hold"
        row["skip"] = "dolot_hold"
        row["can_send"] = False
        row["send_at"] = 0.0
        return
    local = {key: int(row.get(f"local_{key}") or 0) for key in _RES}
    cost = {key: int(row.get(f"cost_{key}") or 0) for key in _RES}
    send = _send_of(cost, local)
    remain_s = float(row.get("remain_s") or 0)
    timing_remain = remain_s if bool(row.get("queue_running")) else 0.0
    lock_remain = float(row.get("lock_remain_s") or 0)
    if lock_remain > timing_remain:
        timing_remain = lock_remain
    eta_s = float(row.get("eta_s") or 0)
    skip = ""
    if not bool(row.get("dispatch_on")):
        skip = "wylaczona"
    elif not _autobuild_on(pid):
        skip = "brak_paczki"
    elif timing_remain > float(eta_s) + _early_arrival_max_s() and timing_remain > 0:
        skip = "za_wczesnie"
    elif send["metal"] + send["crystal"] + send["deuterium"] <= 0:
        skip = "brak_paczki"
    row["metal"] = int(send["metal"])
    row["crystal"] = int(send["crystal"])
    row["deuterium"] = int(send["deuterium"])
    row["skip_code"] = skip
    row["skip"] = skip
    row["can_send"] = skip == ""
    row["send_at"] = _send_at(skip, timing_remain, eta_s, False, now=now)


def _zero_dispatch_row(row: dict[str, Any], skip: str) -> None:
    row["orders"] = []
    row["n"] = 0
    row["seconds"] = 0
    row["cost_metal"] = 0
    row["cost_crystal"] = 0
    row["cost_deuterium"] = 0
    row["metal"] = 0
    row["crystal"] = 0
    row["deuterium"] = 0
    row["skip_code"] = skip
    row["skip"] = skip
    row["can_send"] = False
    row["send_at"] = 0.0


def finalize_dispatch_sources(
    account: Account,
    row: dict[str, Any],
    planet: Planet,
) -> None:
    """Po nakładkach: flagi źródeł i status, gdy nic nie jest włączone."""
    flags = planet_dispatch_sources(account, planet)
    row["build_on"] = bool(flags["build"])
    row["lf_on"] = bool(flags["lf"])
    row["research_on"] = bool(flags["research"])
    follow = row.get("followup")
    if isinstance(follow, dict):
        follow["build_on"] = bool(flags["build"])
        follow["lf_on"] = bool(flags["lf"])
        follow["research_on"] = bool(flags["research"])
    hard = ("hub", "brak_huba", "wylaczona", "needs_sync", "dolot_hold")
    skip = str(row.get("skip_code") or "")
    if skip in hard:
        if isinstance(follow, dict) and str(follow.get("skip_code") or "") not in hard:
            finalize_dispatch_sources(account, follow, planet)
        return
    if planet_has_dispatch_source(account, planet):
        if isinstance(follow, dict):
            fskip = str(follow.get("skip_code") or "")
            if fskip not in hard and not follow.get("can_send") and fskip in ("", "brak_paczki"):
                send_n = (
                    int(follow.get("metal") or 0)
                    + int(follow.get("crystal") or 0)
                    + int(follow.get("deuterium") or 0)
                )
                if send_n <= 0 and fskip != "za_wczesnie":
                    follow["skip_code"] = "brak_paczki"
                    follow["skip"] = "brak_paczki"
        return
    _zero_dispatch_row(row, "brak_zadan")
    row["pack_kind"] = "build"
    row["purpose"] = ""
    row.pop("followup", None)
    row["lf_label"] = ""
    row["research_label"] = ""
    row["next_label"] = ""


def dispatch_from_plan(
    ticket: dict[str, Any],
    plan: dict[str, Any],
    account: Account | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Paczka = te same orders co wykres / autobudowa. Hub liczy tylko brak."""
    out = dict(ticket)
    if out.get("is_hub"):
        return out
    pending: list[dict[str, Any]] = []
    planet = None
    if account is not None:
        planet = account.planet(str(out.get("planet_id") or ""))
    moment = time.time() if now is None else float(now)
    for raw in plan.get("orders") or []:
        if not isinstance(raw, dict):
            continue
        if raw.get("paid"):
            continue
        if _is_lf_sat_order(raw):
            continue
        if planet is not None:
            skip_active = False
            for i, qrow in enumerate(planet.build_queue or []):
                same = int(qrow.get("id") or 0) == int(raw.get("item_id") or 0) and int(
                    qrow.get("to") or 0
                ) == int(raw.get("to_level") or raw.get("to") or 0)
                if same and planet.row_is_paid(qrow, i, moment):
                    skip_active = True
                    break
            if skip_active:
                continue
        if planet is not None:
            lock_until = _step_lock_until(planet, raw, moment)
            if lock_until > moment + 1.0 and int(raw.get("item_id") or 0) == 31:
                continue
        pending.append(dict(raw))
    if pending and planet is not None:
        lock_until = _step_lock_until(planet, pending[0], moment)
        if lock_until > moment + 1.0:
            out["lock_remain_s"] = lock_until - moment
    pid = str(out.get("planet_id") or "")
    if not _autobuild_on(pid):
        out["orders"] = []
        out["n"] = 0
        out["seconds"] = 0
        out["cost_metal"] = 0
        out["cost_crystal"] = 0
        out["cost_deuterium"] = 0
        out["metal"] = 0
        out["crystal"] = 0
        out["deuterium"] = 0
        out["next_label"] = ""
        out["next_metal"] = 0
        out["next_crystal"] = 0
        out["next_deuterium"] = 0
        _restore_build_dispatch(out, account, now=moment)
        return out
    pending = [row for row in pending if not _is_lf_sat_order(row)]
    if not pending:
        _restore_build_dispatch(out, account, now=moment)
        return out
    gap_s = int(out.get("gap_s") or 0)
    local = {key: int(out.get(f"local_{key}") or 0) for key in _RES}
    caps = {key: int(out.get(f"cap_{key}") or 0) for key in _RES}
    steps = _pack_steps(pending, gap_s, local=local, caps=caps)
    if not steps:
        steps = pending[:1]
    cards = [_order_card(step) for step in steps]
    out["orders"] = cards
    first = cards[0]
    out["next_label"] = str(first.get("label") or "")
    out["next_metal"] = int(first.get("metal") or 0)
    out["next_crystal"] = int(first.get("crystal") or 0)
    out["next_deuterium"] = int(first.get("deuterium") or 0)
    cost = _sum_cost(steps)
    out["cost_metal"] = int(cost["metal"])
    out["cost_crystal"] = int(cost["crystal"])
    out["cost_deuterium"] = int(cost["deuterium"])
    out["seconds"] = _work_s(steps)
    out["n"] = _counted_n(steps)
    # Overlay badań nie może dostać starej kwoty przy nowym koszcie paczki.
    _restore_build_dispatch(out, account, now=moment)
    return out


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


def dispatch_board(
    account: Account,
    trips: list | None = None,
    painted: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Karta WWW: paczki z orkiestratora (albo z przekazanego planu)."""
    from backend.bot.game.account.hub_queue import hub_pool, hub_stock
    from backend.bot.game.account.incoming import flying_dests_from_pending

    hub = plan_hub(account)
    preview = (painted or {}).get("dispatch") or {}
    flying = outbound_transport_dests(trips)
    flying |= flying_dests_from_pending(account)
    rows = []
    for planet in account.planets.values():
        row = dict(preview.get(str(planet.id)) or preview.get(planet.id) or {})
        dest = _coords_label(planet.galaxy, planet.system, planet.position)
        if row.get("can_send") and dest in flying:
            row["skip_code"] = "tam_w_locie"
            row["skip"] = "tam_w_locie"
            row["can_send"] = False
        follow = row.get("followup")
        rows.append(row)
        if isinstance(follow, dict):
            extra = dict(follow)
            extra.pop("followup", None)
            if extra.get("can_send") and dest in flying:
                extra["skip_code"] = "tam_w_locie"
                extra["skip"] = "tam_w_locie"
                extra["can_send"] = False
            rows.append(extra)
    _assign_queue_ranks(rows)
    rows.sort(key=_queue_sort_key)
    stock = hub_stock(account, hub)
    pool = hub_pool(account, hub)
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
            "metal": int(stock["metal"]),
            "crystal": int(stock["crystal"]),
            "deuterium": int(stock["deuterium"]),
            "pool_metal": int(pool["metal"]),
            "pool_crystal": int(pool["crystal"]),
            "pool_deuterium": int(pool["deuterium"]),
            "flying": bool(getattr(hub, "flying", False)),
            "land_at": float(getattr(hub, "land_at", 0) or 0),
            "dest_name": str(getattr(hub, "dest_name", "") or hub.name),
            "cargo_source": str(getattr(hub, "cargo_source", "") or ""),
            "continuous": _continuous_fs_on(),
            "select_label": _hub_select_label(hub),
            "pool_label": (
                f"ładunek FS + kupka {getattr(hub, 'dest_name', '') or hub.name}"
                if bool(getattr(hub, "flying", False))
                else ""
            ),
        },
        "rows": rows,
        "fs_start": _fs_start_payload(),
    }


def _fs_start_payload() -> dict[str, Any]:
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, fs_panel_status

        if not continuous_fs_on():
            return {"ok": True, "message": ""}
        return fs_panel_status()
    except Exception:
        return {"ok": True, "message": ""}
