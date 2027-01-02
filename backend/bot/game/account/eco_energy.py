"""Energia eko: ID kroku, satelity z bilansu po budowach, zapis liczb."""

from __future__ import annotations

import math
from typing import Any

from backend.bot.game.calc.costs import unit_cost
from backend.bot.game.calc.production import (
    energy_production_factor,
    mine_energy,
    satellite_energy,
)

MINE_IDS = {1, 2, 3}
SAT_ID = 212
_RES = ("metal", "crystal", "deuterium")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def fmt_num(value: int) -> str:
    """Liczba z odstępem tysięcy i znakiem minus jak na pasku: −1 010."""
    n = int(value)
    body = f"{abs(n):,}".replace(",", " ")
    if n < 0:
        return f"−{body}"
    return body


def fmt_energy(value: int) -> str:
    n = int(value)
    if n > 0:
        return f"+{fmt_num(n)}"
    return fmt_num(n)


def eco_step_id(row: dict[str, Any] | None) -> str:
    """ID kroku eko: kopalnia 2 na 33 → eco:2:33. Satelita niesie for_step."""
    item = row or {}
    for key in ("for_step", "step_id"):
        text = str(item.get(key) or "").strip()
        if text:
            return text
    item_id = _int(item.get("item_id") or item.get("id"))
    to_level = _int(item.get("to_level") or item.get("to"))
    if item_id in MINE_IDS and to_level > 0:
        return f"eco:{item_id}:{to_level}"
    return ""


def stamp_eco_step(row: dict[str, Any], *, for_step: str = "") -> dict[str, Any]:
    item = dict(row)
    sid = str(for_step or eco_step_id(item) or "").strip()
    if not sid:
        return item
    item["step_id"] = sid
    kind = str(item.get("kind") or "")
    if kind == "ship" or _int(item.get("item_id")) == SAT_ID:
        item["for_step"] = sid
    return item


def sat_belongs_to_step(building: dict[str, Any], sat: dict[str, Any]) -> bool:
    if _int(building.get("item_id")) not in MINE_IDS:
        return False
    b_id = eco_step_id(building)
    s_id = eco_step_id(sat)
    if b_id and s_id:
        return b_id == s_id
    return False


def sat_energy_each(planet: Any) -> int:
    """Energia z 1 satelity: floor(surowa × bonus), np. 38°C → 29 × 1,12 = 32."""
    tmax = int(getattr(planet, "temperature_max", 0) or 0)
    account = getattr(planet, "account", None)
    factor = 1.0
    if account is not None:
        factor = energy_production_factor(
            collector=getattr(account, "player_class", "") == "collector",
            engineer=bool(account.officer("engineer")) if hasattr(account, "officer") else False,
            commanding_staff=bool(getattr(account, "commanding_staff", False)),
            alliance_merchant=bool(getattr(account, "alliance_trader", False)),
        )
    raw = satellite_energy(tmax)
    per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else int(raw)
    return max(1, int(per))


def mine_extra_used(item_id: int, from_level: int, to_level: int) -> int:
    if int(item_id) not in MINE_IDS:
        return 0
    before = mine_energy(int(item_id), max(0, int(from_level)))
    after = mine_energy(int(item_id), max(0, int(to_level)))
    return max(0, int(after) - int(before))


def clicking_extra(planet: Any, buildings: list[dict[str, Any]] | None) -> int:
    """Dodatkowe zużycie kopalń klikanych teraz. Trwające już są w pasku."""
    extra = 0
    levels: dict[int, int] = {}
    if hasattr(planet, "level"):
        for mine in (1, 2, 3):
            levels[mine] = int(planet.level(mine) or 0)
    for row in buildings or []:
        item_id = _int(row.get("item_id"))
        if item_id not in MINE_IDS:
            continue
        to_level = _int(row.get("to_level") or row.get("to"))
        from_level = _int(row.get("from_level"), levels.get(item_id, 0))
        if from_level <= 0:
            from_level = int(levels.get(item_id) or 0)
        extra += mine_extra_used(item_id, from_level, to_level)
        if to_level:
            levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
    return extra


def bar_energy(planet: Any) -> int:
    left = getattr(planet, "energy_left", None)
    if left is not None:
        return int(left)
    calc = getattr(planet, "energy", None) or {}
    return int(calc.get("produced") or 0) - int(calc.get("used") or 0)


def energy_after_builds(planet: Any, clicking: list[dict[str, Any]] | None = None) -> int:
    """
    Bilans po kopalniach już budowanych (są w pasku) i klikanych teraz.
    Pasek minus dodatkowe zużycie nowych kliknięć.
    """
    return int(bar_energy(planet)) - int(clicking_extra(planet, clicking))


def pending_sat_count(planet: Any) -> int:
    live = 0
    if hasattr(planet, "pending_sats"):
        live = max(0, int(planet.pending_sats() or 0))
    held = 0
    if hasattr(planet, "held_sats"):
        held = max(0, int(planet.held_sats() or 0))
    # Kolejka i otwarte zamówienie to ta sama paczka — nie sumuj drugi raz.
    return max(live, held)


def sats_needed_for_balance(after: int, per: int, pending: int = 0) -> int:
    hole = max(0, -int(after) - max(0, int(pending)) * max(1, int(per)))
    if hole < 1:
        return 0
    return int(math.ceil(hole / float(max(1, int(per)))))


def eco_sats_needed(planet: Any, clicking: list[dict[str, Any]] | None = None) -> int:
    yard = int(planet.level(21) if hasattr(planet, "level") else 0)
    if yard < 1:
        return 0
    if getattr(planet, "temperature_max", None) is None:
        return 0
    after = energy_after_builds(planet, clicking)
    per = sat_energy_each(planet)
    return sats_needed_for_balance(after, per, pending_sat_count(planet))


def affordable_sats(qty: int, stock: dict[str, int]) -> int:
    if qty < 1:
        return 0
    one = unit_cost(SAT_ID, 1)
    have = {key: int(stock.get(key) or 0) for key in _RES}
    can = 0
    while can < qty:
        if any(have[key] < int(one.get(key) or 0) for key in _RES):
            break
        for key in _RES:
            have[key] -= int(one.get(key) or 0)
        can += 1
    return can


def sat_cost_rows(qty: int, *, step_id: str = "", why: str = "") -> list[dict[str, Any]]:
    if qty < 1:
        return []
    cost = unit_cost(SAT_ID, qty)
    row = {
        "item_id": SAT_ID,
        "kind": "ship",
        "quantity": int(qty),
        "metal": int(cost["metal"]),
        "crystal": int(cost["crystal"]),
        "deuterium": int(cost["deuterium"]),
        "seconds": 1,
        "why": why or "energia pod kopalnię",
        "name": "Satelita słoneczny",
        "label": f"Satelita słoneczny ×{qty}",
        "energy": 0,
    }
    if step_id:
        row["step_id"] = step_id
        row["for_step"] = step_id
    return [row]


def energy_log_line(
    planet: Any,
    *,
    clicking: list[dict[str, Any]] | None = None,
    sat_qty: int = 0,
) -> str:
    from datetime import datetime

    from backend.bot.game.account.place_names import planet_label

    name = planet_label(planet) or str(getattr(planet, "id", "") or "")
    bar = bar_energy(planet)
    after = energy_after_builds(planet, clicking)
    per = sat_energy_each(planet)
    pending = pending_sat_count(planet)
    hole = max(0, -int(after) - pending * per)
    bar_at = float(getattr(planet, "bar_at", 0) or 0)
    fresh = datetime.fromtimestamp(bar_at).strftime("%H:%M") if bar_at > 0 else "—"
    return (
        f"Energia {name}: pasek {fmt_energy(bar)} (świeży {fresh}), "
        f"w zamówieniu {fmt_num(pending)}, brak {fmt_num(hole)} → "
        f"satelity +{fmt_num(int(sat_qty))} (po {fmt_num(per)})"
    )


def plan_energy_suffix(planet: Any, building: dict[str, Any], sat_qty: int) -> str:
    """Dopisek wiersza planu: satelity i bilans po budowie."""
    item_id = _int(building.get("item_id") or building.get("id"))
    if item_id not in MINE_IDS:
        return ""
    paid = bool(building.get("paid") or str(building.get("why") or "") in ("in_game", "queue_plan"))
    clicking = [] if paid else [building]
    after = energy_after_builds(planet, clicking)
    per = sat_energy_each(planet)
    pending = pending_sat_count(planet)
    qty = max(0, int(sat_qty))
    balance = int(after) + (qty + pending) * per
    bits = []
    if qty > 0:
        bits.append(f"+ Satelita słoneczny ×{qty}")
    bits.append(f"energia {fmt_energy(balance)}")
    return " · ".join(bits)
