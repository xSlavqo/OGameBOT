"""Plan rozbudowy z własnych surowców. Nic nie klika."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.calc.costs import building_time_s, level_cost, unit_cost, unit_time_s
from backend.bot.game.calc.data import BUILDINGS, UNITS
from backend.bot.game.calc.production import (
    energy_ratio,
    mine_energy,
    mine_hourly,
    planned_hourly,
    planet_slot,
    satellite_energy,
    solar_energy,
    storage_capacity,
    temperature_max,
)
from backend.bot.game.empire.live import pending_satellite_energy
from backend.bot.game.empire.store import get_empire_snapshot

_METAL, _CRYSTAL, _DEUT = 1, 2, 3
_SOLAR = 4
_ROBOT, _NANITE = 14, 15
_MINES = (_METAL, _CRYSTAL, _DEUT)
# Ile najbliższych poziomów tej kopalni liczymy, gdy surowiec leży w trakcie budowy.
_SPEEDUP_MINES = 5
_STORAGE = {_METAL: 22, _CRYSTAL: 23, _DEUT: 24}
_RES_NAME = ("metal", "crystal", "deuterium")

_DEFAULTS = {
    "enabled": False,
    "live": False,
    "ratio": [3, 2, 1],
    "energy_reserve_pct": 5,
    "queue_slots": 5,
    "refill_at": 2,
    "storage_build_pct": 50,
}


def autobuild_settings() -> dict[str, Any]:
    raw = settings.autobuild
    cfg = dict(_DEFAULTS)
    if isinstance(raw, dict):
        cfg.update({key: raw[key] for key in _DEFAULTS if key in raw})
        flags = raw.get("planets")
        if isinstance(flags, dict):
            cfg["planets"] = {str(key): bool(value) for key, value in flags.items()}
    ratio = cfg["ratio"]
    if not (isinstance(ratio, (list, tuple)) and len(ratio) == 3 and all(float(x) > 0 for x in ratio)):
        cfg["ratio"] = [3, 2, 1]
    cfg.setdefault("planets", {})
    return cfg


def planet_on(cfg: dict[str, Any], planet_id: Any) -> bool:
    """Brak wpisu = planeta włączona. Wyłączenie jest zapisane jako false."""
    flags = cfg.get("planets")
    if not isinstance(flags, dict):
        return True
    value = flags.get(str(planet_id or ""))
    if value is None:
        return True
    return bool(value)


def plan_fill(
    raw: dict[str, Any],
    speed: float,
    cfg: dict[str, Any],
    *,
    seed: list[dict[str, Any]] | None = None,
    slot_limit: int,
    block_sats: bool = False,
    moment: float | None = None,
) -> list[dict[str, Any]]:
    """Nowe pozycje do doklejenia za kolejką, która już stoi na planecie."""
    return list(
        _plan_report(
            raw, speed, cfg, seed=seed, slot_limit=slot_limit, block_sats=block_sats, moment=moment
        )["steps"]
    )


def plan_report(
    raw: dict[str, Any],
    speed: float,
    cfg: dict[str, Any],
    *,
    seed: list[dict[str, Any]] | None = None,
    slot_limit: int,
    block_sats: bool = False,
    preview: bool = False,
    moment: float | None = None,
) -> dict[str, Any]:
    """Te same nowe pozycje plus zdanie, czemu nic nie weszło."""
    return _plan_report(
        raw,
        speed,
        cfg,
        seed=seed,
        slot_limit=slot_limit,
        block_sats=block_sats,
        preview=preview,
        moment=moment,
    )


def _future_transports(raw, moment) -> list[dict[str, Any]]:
    """Ładunki transportu, które dolecą po chwili `moment` (czas symulacji = 0)."""
    start = time.time() if moment is None else float(moment)
    coords = str((raw or {}).get("coordinates") or "")
    try:
        from backend.bot.game.fleet_watch.store import incoming_transports
    except Exception:
        return []
    out = []
    for row in incoming_transports(coords, after=start):
        item = dict(row)
        item["at_s"] = float(row["at"]) - start
        out.append(item)
    return out


def _plan_report(raw, speed, cfg, *, seed, slot_limit, block_sats, preview=False, moment=None) -> dict[str, Any]:
    planet = _plan_planet(
        raw,
        speed,
        cfg,
        seed=seed,
        slot_limit=slot_limit,
        block_sats=block_sats,
        preview=preview,
        deliveries=_future_transports(raw, moment),
    )
    return {"steps": list(planet.get("steps") or []), "skipped": planet.get("skipped") or ""}


def build_preview() -> dict[str, Any]:
    """Plan dla każdej planety. Zapisuje go wołający (store), tu tylko liczy."""
    empire = get_empire_snapshot()
    cfg = autobuild_settings()
    speed = float((empire.get("universe") or {}).get("speed_economy") or 1) or 1
    planets = []
    for raw in empire.get("planets") or []:
        if not isinstance(raw, dict) or int(raw.get("type") or 1) != 1:
            continue
        planets.append(_plan_planet(raw, speed, cfg))
    return {
        "ok": True,
        "live": bool(cfg.get("enabled")),
        "computed_at": time.time(),
        "empire_at": empire.get("updated_at"),
        "speed_economy": speed,
        "settings": {
            "ratio": cfg["ratio"],
            "queue_slots": cfg["queue_slots"],
            "storage_build_pct": cfg["storage_build_pct"],
            "enabled": bool(cfg["enabled"]),
        },
        "note": (
            "Włączone: bot wchodzi na planetę, gdy w kolejce zostało co najwyżej 2 budowy, i dokłada do 5. "
            "Surowce i czas pozycji, która jeszcze nie ruszyła, dolicza sam."
            if cfg.get("enabled")
            else "Podgląd. Przełącznik jest wyłączony, bot nic nie klika. "
            "Plan liczy kolejkę tak, jakby w grze była pusta."
        ),
        "planets": planets,
        "source": "runtime/empire.json",
    }


def _plan_planet(
    raw: dict[str, Any],
    speed: float,
    cfg: dict[str, Any],
    *,
    seed: list[dict[str, Any]] | None = None,
    slot_limit: int | None = None,
    block_sats: bool = False,
    preview: bool = False,
    deliveries: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    values = raw.get("values") or {}
    levels = {item: _int(values.get(str(item))) for item in (*_MINES, _SOLAR, 14, 15, 21, 22, 23, 24)}
    tmax = temperature_max(raw.get("temperature"))
    slot = planet_slot(raw.get("coordinates"))
    plasma = _int(values.get("122"))
    resources = {name: float(_int(values.get(name))) for name in _RES_NAME}
    storage = {
        mine: max(10_000, _int(values.get(key)))
        for mine, key in ((_METAL, "metalStorage"), (_CRYSTAL, "crystalStorage"), (_DEUT, "deuteriumStorage"))
    }
    produced = _int(raw.get("energy_produced"))
    # Satelity w stoczni są już w Imperium. Elektrownia w kolejce budynków
    # wchodzi przez seed — nie doliczamy jej drugi raz.
    sat_incoming = pending_satellite_energy(raw)
    used = _int(raw.get("energy_used"))
    hourly = planned_hourly(
        levels, speed, tmax, slot, plasma,
        energy=energy_ratio(raw.get("energy_produced"), raw.get("energy_used")),
    )
    sats = _int(values.get("212"))
    facilities = {"robotics": levels[14], "nanite": levels[15], "speed": speed}
    ratio = [float(x) for x in cfg["ratio"]]
    slots = int(cfg["queue_slots"] if slot_limit is None else slot_limit)
    storage_pct = float(cfg["storage_build_pct"])
    sat_one = satellite_energy(tmax)
    energy_k = _energy_factor(produced, levels[_SOLAR], sats, tmax)
    gate = _deut_gate(levels[_SOLAR], tmax, ratio)

    state = {
        "levels": dict(levels),
        "sats": sats,
        "t0": dict(resources),
        "hourly0": list(hourly),
        "builds": [],
        "free_at": 0.0,
        "produced": float(produced + sat_incoming),
        "used": float(used),
        "storage0": dict(storage),
        "storage": dict(storage),
        "slot": slot,
        "plasma": plasma,
        # Podgląd: satelity z dalszych kroków płacone w chwili startu, nie z puli „teraz”.
        "defer_sats": bool(preview),
        "deliveries": list(deliveries or []),
    }

    for step in seed or []:
        _apply(state, step, speed, tmax, energy_k, sat_one)
    _sync_facilities(facilities, state)
    if block_sats:
        state["levels"][21] = 0

    steps: list[dict[str, Any]] = []
    unlock_skip = ""
    if gate["open"] and state["levels"][21] < 1 and not block_sats:
        unlock_skip = _queue_shipyard_unlock(state, steps, slots, facilities, speed, tmax, energy_k, sat_one)
        # Stocznia w kolejce jeszcze nie działa — satelit / eko dopiero po jej końcu.
        state["levels"][21] = 0
        if steps:
            return {
                "id": raw.get("id"),
                "name": raw.get("name"),
                "coords": raw.get("coordinates"),
                "temperature_max": tmax,
                "levels": {str(mine): levels[mine] for mine in (*_MINES, _SOLAR)},
                "satellites": sats,
                "resources": {name: int(resources[name]) for name in _RES_NAME},
                "storage": {name: storage[_MINES[i]] for i, name in enumerate(_RES_NAME)},
                "hourly": [int(x) for x in hourly],
                "energy": {"produced": produced, "used": used, "balance": produced - used},
                "deut_open": gate["open"],
                "gate": gate,
                "shipyard": levels[21],
                "steps": steps,
                "ranking": [],
                "deferred": [],
                "skipped": "",
                "after": {
                    "levels": {str(mine): state["levels"][mine] for mine in (*_MINES, _SOLAR)},
                    "satellites": state["sats"],
                    "energy_balance": int(state["produced"] - state["used"]),
                },
            }

    _cover_energy(state, steps, slots, gate, sat_one, energy_k, facilities, tmax, speed)

    deferred: list[str] = []
    while len(_slot_steps(steps)) < slots:
        ranking = _rank_builds(
            state, gate, ratio, storage_pct, sat_one, energy_k, facilities, tmax, speed,
            slots - len(_slot_steps(steps)),
        )
        left = slots - len(_slot_steps(steps))
        ready = [
            row for row in ranking
            if row["package"] and row["affordable"] and row["roi_h"] is not None and _slots_of(row["package"]) <= left
        ]
        if not ready:
            # Bot klika tylko to, na co starcza od razu. Podgląd czeka, aż produkcja uzbiera koszt.
            if not preview:
                break
            picked = _pick_when_affordable(state, ranking, left)
            if picked is None:
                break
            best, extra = picked
            state["free_at"] = float(state["free_at"]) + extra
        else:
            best = ready[0]
        for row in ranking:
            if row["roi_h"] is not None and best["roi_h"] is not None and row["roi_h"] < best["roi_h"] and not row["affordable"]:
                deferred.append(f"{row['name']} {row['from']}→{row['to']} (ROI {row['roi_h']} h) — nie starczy na start")
        for step in best["package"]:
            if step["id"] == best["mine"] and step["kind"] == "building":
                step["roi_h"] = best["roi_h"]
                if best["mine"] in (_ROBOT, _NANITE):
                    step["reason"] = best.get("reason") or step["reason"]
                else:
                    step["reason"] = f"ROI {best['roi_h']} h"
            _apply(state, step, speed, tmax, energy_k, sat_one)
            _sync_facilities(facilities, state)
            steps.append(step)

    ranking = _rank_builds(
        state, gate, ratio, storage_pct, sat_one, energy_k, facilities, tmax, speed,
        max(0, slots - len(_slot_steps(steps))),
    )
    steps = _coalesce_satellites(steps, facilities, state["levels"][21])

    return {
        "id": raw.get("id"),
        "name": raw.get("name"),
        "coords": raw.get("coordinates"),
        "temperature_max": tmax,
        "levels": {str(mine): levels[mine] for mine in (*_MINES, _SOLAR)},
        "satellites": sats,
        "resources": {name: int(resources[name]) for name in _RES_NAME},
        "storage": {name: storage[_MINES[i]] for i, name in enumerate(_RES_NAME)},
        "hourly": [int(x) for x in hourly],
        "energy": {"produced": produced, "used": used, "balance": produced - used},
        "deut_open": gate["open"],
        "gate": gate,
        "shipyard": levels[21],
        "steps": steps,
        "ranking": [_public_rank(row) for row in ranking],
        "deferred": list(dict.fromkeys(deferred)),
        "skipped": "" if steps else (unlock_skip or _skip_reason(ranking)),
        "after": {
            "levels": {str(mine): state["levels"][mine] for mine in (*_MINES, _SOLAR)},
            "satellites": state["sats"],
            "energy_balance": int(state["produced"] - state["used"]),
        },
    }


def _coalesce_satellites(steps: list[dict], facilities: dict, shipyard: int) -> list[dict]:
    """Jedna paczka satelit na wizytę zamiast wielu kliknięć przed każdym eko."""
    sats = [step for step in steps if step.get("kind") == "satellites"]
    other = [step for step in steps if step.get("kind") != "satellites"]
    if len(sats) <= 1:
        return steps
    total = sum(max(1, int(step.get("count") or 1)) for step in sats)
    merged = _sat_step(total, facilities, shipyard, "jedna paczka satelit na dopełnienie kolejki")
    merged["start_s"] = 0
    return [merged, *other]


def _queue_shipyard_unlock(state, steps, slots, facilities, speed, tmax, energy_k, sat_one) -> str:
    """Cały łańcuch naraz (roboty→2, stocznia→1) albo nic. Wymaga surowców na wszystkie kroki od razu."""
    if state["levels"][21] >= 1:
        return ""
    probe = _clone(state)
    fac = dict(facilities)
    planned: list[dict[str, Any]] = []
    while probe["levels"][14] < 2:
        step = _building_step(14, probe["levels"][14], fac, "żeby odblokować stocznię")
        planned.append(step)
        _apply(probe, step, speed, tmax, energy_k, sat_one)
        fac["robotics"] = probe["levels"][14]
    if probe["levels"][21] < 1:
        step = _building_step(21, probe["levels"][21], fac, "żeby budować satelity")
        planned.append(step)
        _apply(probe, step, speed, tmax, energy_k, sat_one)
    if not planned:
        return ""
    if len(planned) > slots:
        return "brak slotu na roboty i stocznię"
    if not _package_affordable(state, planned):
        return "nie starczy surowców na roboty i stocznię"
    for step in planned:
        _apply(state, step, speed, tmax, energy_k, sat_one)
        _sync_facilities(facilities, state)
        steps.append(step)
    return ""


def _cover_energy(state, steps, slots, gate, sat_one, energy_k, facilities, tmax, speed) -> None:
    guard = 0
    while _energy_short(state) and len(_slot_steps(steps)) < slots and guard < 8:
        guard += 1
        reason = "bilans energii na minusie"
        step = _one_energy(state, gate, facilities, tmax, energy_k, sat_one, reason)
        if step is None or not _package_affordable(state, [step]):
            return
        _apply(state, step, speed, tmax, energy_k, sat_one)
        _sync_facilities(facilities, state)
        steps.append(step)


def _rank_builds(state, gate, ratio, storage_pct, sat_one, energy_k, facilities, tmax, speed, slots_left):
    """Kopalnie plus roboty albo nanity, gdy surowiec leży dłużej niż trwa budowa."""
    rows = [
        _score_mine(
            state, mine, gate, ratio, storage_pct, sat_one, energy_k, facilities, tmax, speed, slots_left,
        )
        for mine in _allowed_mines(gate)
    ]
    rows.extend(_speedup_rows(state, rows, ratio, storage_pct, facilities, slots_left))
    rows.sort(key=lambda row: (row["roi_h"] is None, row["roi_h"] or 0))
    return rows


def _speedup_rows(state, mines, ratio, storage_pct, facilities, slots_left):
    ready = [row for row in mines if row["package"] and row["roi_h"] is not None]
    if not ready:
        return []
    ref = min(ready, key=lambda row: row["roi_h"])
    out = []
    for item in (_ROBOT, _NANITE):
        row = _score_speedup(state, item, ref, ratio, storage_pct, facilities, slots_left)
        if row is not None:
            out.append(row)
    return out


def _score_speedup(state, item, ref, ratio, storage_pct, facilities, slots_left):
    """Jeden poziom robotów albo nanitów, gdy skrócenie zwraca się szybciej niż kopalnia."""
    level = int(state["levels"].get(item) or 0)
    if item == _NANITE and int(state["levels"].get(_ROBOT) or 0) < 10:
        return None
    limit = _AHEAD_HORIZON_S - float(state["free_at"])
    if ref["affordable"]:
        wait = 0.0
    elif limit <= 60:
        return None
    else:
        wait = _seconds_until_affordable(state, ref["package"], limit)
        if wait is None:
            return None
    mine_step = next(step for step in reversed(ref["package"]) if step["id"] == ref["mine"])
    build_s = int(mine_step["seconds"])
    idle_s = build_s - wait
    if build_s <= 0 or idle_s <= 1:
        return None
    fraction = 0.5 if item == _NANITE else 1 / (int(facilities["robotics"]) + 2)
    step = _building_step(item, level, facilities, "surowce leżą, skracam czas budowy")
    ahead = _ahead_seconds(ref["mine"], ref["from"], facilities, _SPEEDUP_MINES)
    idle_part = idle_s / build_s
    saved_s = ahead * idle_part * fraction - step["seconds"]
    if saved_s <= 0:
        return None
    ready_at = float(state["free_at"]) + wait
    stock = _stock_at(state, ready_at)
    spent = {name: 0.0 for name in _RES_NAME}
    for part in ref["package"]:
        for name in _RES_NAME:
            spent[name] += part["cost"][name]
    surplus = {name: max(0.0, float(stock[name]) - spent[name]) for name in _RES_NAME}
    hourly = {name: float(state["hourly0"][i]) for i, name in enumerate(_RES_NAME)}
    sitting = _value(surplus, ratio) + _value(hourly, ratio) * (ahead * idle_part / 3600)
    threshold = sitting * fraction
    cost_v = _value(step["cost"], ratio)
    if threshold <= 0 or cost_v >= threshold:
        return None
    package = _with_storage(state, step, storage_pct, facilities, slots_left)
    if not package:
        return None
    affordable = _package_affordable(state, package)
    return {
        "mine": item,
        "name": BUILDINGS[item][1],
        "from": level,
        "to": level + 1,
        "gain": {name: 0.0 for name in _RES_NAME},
        "roi_h": round(ref["roi_h"] * (cost_v / threshold), 2),
        "package": package,
        "affordable": affordable,
        "why_not": "" if affordable else "nie starczy surowców na start",
        "reason": "surowce leżą, skracam czas budowy",
    }


def _ahead_seconds(mine: int, level: int, facilities: dict, count: int) -> int:
    """Suma czasów kilku kolejnych poziomów tej samej kopalni, przy dzisiejszych robotach i nanitach."""
    total = 0
    for offset in range(count):
        total += building_time_s(
            mine, level + offset, level + offset + 1,
            robotics=int(facilities["robotics"]),
            nanite=int(facilities["nanite"]),
            speed=float(facilities["speed"]),
        )
    return total


def _with_storage(state, step, storage_pct, facilities, slots_left):
    pieces: list[dict[str, Any]] = []
    slots = 0
    for res_i, res_mine in enumerate(_MINES):
        need = step["cost"][_RES_NAME[res_i]]
        cap = state["storage"][res_mine]
        if need > cap * storage_pct / 100:
            if slots + 1 >= slots_left:
                return []
            store_id = _STORAGE[res_mine]
            pieces.append(
                _building_step(store_id, state["levels"][store_id], facilities, f"koszt przekracza {storage_pct:.0f}% magazynu")
            )
            slots += 1
    if slots + 1 > slots_left:
        return []
    pieces.append(step)
    return pieces


def _score_mine(state, mine, gate, ratio, storage_pct, sat_one, energy_k, facilities, tmax, speed, slots_left):
    level = state["levels"][mine]
    cost = level_cost(mine, level + 1)
    gain = _mine_gain(mine, level, speed, tmax, state["slot"], state["plasma"])
    gain_value = _value(gain, ratio)
    package, why_not = _package(
        state, mine, cost, gate, storage_pct, sat_one, energy_k, facilities, tmax, slots_left
    )
    extra = {name: 0 for name in _RES_NAME}
    for step in package:
        for name in _RES_NAME:
            extra[name] += step["cost"][name]
    effective = _value(extra, ratio)
    roi = (effective / gain_value) if gain_value > 0 and package else None
    affordable = bool(package) and _package_affordable(state, package)
    return {
        "mine": mine,
        "name": BUILDINGS[mine][1],
        "from": level,
        "to": level + 1,
        "gain": gain,
        "roi_h": round(roi, 2) if roi is not None else None,
        "package": package,
        "affordable": affordable,
        "why_not": "" if affordable else (why_not or "nie starczy surowców na start"),
    }


def _package(state, mine, cost, gate, storage_pct, sat_one, energy_k, facilities, tmax, slots_left):
    if slots_left < 1:
        return [], "brak slotu"
    future_used = state["used"] - mine_energy(mine, state["levels"][mine]) + mine_energy(mine, state["levels"][mine] + 1)
    target = future_used
    pieces: list[dict[str, Any]] = []
    produced = state["produced"]
    slots = 0
    if produced < target:
        if gate["open"]:
            if state["levels"][21] < 1:
                return [], "satelity tańsze, ale stocznia jest na poziomie 0"
            per = satellite_energy(tmax) * energy_k
            if per <= 0:
                return [], "satelita nie daje energii"
            count = max(1, int((target - produced + per - 1e-9) // per))
            pieces.append(_sat_step(count, facilities, state["levels"][21], "satelity przed kopalnią, osobna kolejka stoczni"))
        else:
            solar = state["levels"][_SOLAR]
            while produced < target:
                if slots + 1 >= slots_left:
                    return [], "energia nie zmieści się przed kopalnią w wolnych slotach"
                solar += 1
                pieces.append(_building_step(_SOLAR, solar - 1, facilities, "elektrownia przed kopalnią"))
                produced += (solar_energy(solar) - solar_energy(solar - 1)) * energy_k
                slots += 1
    for res_i, res_mine in enumerate(_MINES):
        if res_mine == _DEUT and not gate["open"]:
            continue
        need = cost[_RES_NAME[res_i]]
        cap = state["storage"][res_mine]
        if need > cap * storage_pct / 100:
            if slots + 1 >= slots_left:
                return [], "magazyn nie zmieści się przed kopalnią"
            store_id = _STORAGE[res_mine]
            pieces.append(
                _building_step(store_id, state["levels"][store_id], facilities, f"koszt przekracza {storage_pct:.0f}% magazynu")
            )
            slots += 1
    if slots + 1 > slots_left:
        return [], "brak slotu na kopalnię"
    step = _building_step(mine, state["levels"][mine], facilities, "najlepszy zwrot")
    gain = mine_hourly(mine, state["levels"][mine] + 1, facilities["speed"], tmax, state["slot"], state["plasma"])
    gain -= mine_hourly(mine, state["levels"][mine], facilities["speed"], tmax, state["slot"], state["plasma"])
    step["hourly_delta"] = [0, 0, 0]
    step["hourly_delta"][mine - 1] = gain
    pieces.append(step)
    return pieces, ""


_AHEAD_HORIZON_S = 14 * 24 * 3600


def _pay_at(state, step) -> float:
    if step["slot"] or state.get("defer_sats"):
        return float(state["free_at"])
    return 0.0


def _pick_when_affordable(state, ranking, left):
    """Najlepsze ROI, na które starczy po doliczeniu produkcji (maks. 14 dni)."""
    remain = _AHEAD_HORIZON_S - float(state["free_at"])
    if remain <= 60:
        return None
    for row in ranking:
        package = row.get("package") or []
        if row.get("roi_h") is None or not package or _slots_of(package) > left:
            continue
        wait = _seconds_until_affordable(state, package, remain)
        if wait is None:
            continue
        return row, wait
    return None


def _seconds_until_affordable(state, package, limit: float) -> float | None:
    if _package_affordable(state, package):
        return 0.0
    probe = _clone(state)
    probe["free_at"] = float(state["free_at"]) + limit
    if not _package_affordable(probe, package):
        return None
    lo, hi = 0.0, float(limit)
    for _ in range(20):
        mid = (lo + hi) / 2
        probe = _clone(state)
        probe["free_at"] = float(state["free_at"]) + mid
        if _package_affordable(probe, package):
            hi = mid
        else:
            lo = mid
    return hi


def _package_affordable(state, package) -> bool:
    probe = _clone(state)
    for step in package:
        deferred = bool(probe.get("defer_sats")) and not step["slot"]
        pay_at = _pay_at(probe, step)
        stock = _stock_at(probe, pay_at)
        if not _enough(stock, step["cost"]):
            return False
        if not step["slot"] and not deferred:
            for name in _RES_NAME:
                probe["t0"][name] -= step["cost"][name]
        elif deferred:
            probe["builds"].append(_build_event(step, pay_at))
        else:
            probe["builds"].append(_build_event(step, pay_at))
            probe["free_at"] = pay_at + step["seconds"]
    return True


def _apply(state, step, speed, tmax, energy_k, sat_one) -> None:
    deferred = bool(state.get("defer_sats")) and not step["slot"]
    pay_at = _pay_at(state, step)
    step["start_s"] = int(round(pay_at))
    if not step["slot"]:
        if deferred:
            state["builds"].append(_build_event(step, pay_at))
        else:
            for name in _RES_NAME:
                state["t0"][name] -= step["cost"][name]
        state["sats"] += int(step.get("count") or 0)
        state["produced"] += int(step.get("count") or 0) * sat_one * energy_k
        return
    state["builds"].append(_build_event(step, pay_at))
    item = int(step["id"])
    state["levels"][item] = int(step["to"])
    if item in _MINES:
        state["used"] += mine_energy(item, int(step["to"])) - mine_energy(item, int(step["from"]))
    if item == _SOLAR:
        state["produced"] += (solar_energy(int(step["to"])) - solar_energy(int(step["from"]))) * energy_k
    if item in (22, 23, 24):
        storage_mine = {22: _METAL, 23: _CRYSTAL, 24: _DEUT}[item]
        old = max(1, state["storage"][storage_mine])
        new = storage_capacity(int(step["to"]))
        prev = storage_capacity(int(step["from"]))
        if prev > 0:
            state["storage"][storage_mine] = max(new, int(old * new / prev))
    state["free_at"] = pay_at + step["seconds"]


def _stock_at(state, when: float) -> dict[str, float]:
    res = dict(state["t0"])
    hourly = list(state["hourly0"])
    storage = dict(state["storage0"])
    cursor = 0.0
    points: list[tuple[float, str, dict]] = []
    for build in state["builds"]:
        points.append((build["start"], "pay", build))
        points.append((build["end"], "done", build))
    for drop in state.get("deliveries") or []:
        points.append((float(drop.get("at_s") or 0), "drop", drop))
    kind_order = {"drop": 0, "pay": 1, "done": 2}
    points.sort(key=lambda row: (row[0], kind_order.get(row[1], 9)))
    for moment, kind, build in points:
        if moment > when:
            break
        _accrue(res, hourly, storage, cursor, moment)
        cursor = moment
        if kind == "drop":
            for name in _RES_NAME:
                res[name] += float(build.get(name) or 0)
        elif kind == "pay":
            for name in _RES_NAME:
                res[name] -= build["cost"][name]
        else:
            _hourly_after(state, hourly, build)
            if build.get("storage_mine"):
                storage[build["storage_mine"]] = build["storage_cap"]
    _accrue(res, hourly, storage, cursor, when)
    return res


def _accrue(res, hourly, storage, start, end) -> None:
    hours = (end - start) / 3600
    if hours <= 0:
        return
    for i, name in enumerate(_RES_NAME):
        cap = storage[_MINES[i]]
        if res[name] >= cap:
            continue
        res[name] = min(cap, res[name] + hourly[i] * hours)


def _hourly_after(state, hourly, build) -> None:
    delta = build.get("hourly_delta") or [0, 0, 0]
    for i in range(3):
        hourly[i] += float(delta[i] if i < len(delta) else 0)


def _clone(state) -> dict:
    return {
        "levels": dict(state["levels"]),
        "sats": state["sats"],
        "t0": dict(state["t0"]),
        "hourly0": list(state["hourly0"]),
        "builds": list(state["builds"]),
        "free_at": state["free_at"],
        "produced": state["produced"],
        "used": state["used"],
        "storage0": dict(state["storage0"]),
        "storage": dict(state["storage"]),
        "slot": state.get("slot") or 0,
        "plasma": state.get("plasma") or 0,
        "defer_sats": bool(state.get("defer_sats")),
        "deliveries": list(state.get("deliveries") or []),
    }


def _build_event(step, start) -> dict:
    hourly_delta = step.get("hourly_delta") or [0, 0, 0]
    return {
        "start": start,
        "end": start + step["seconds"],
        "cost": dict(step["cost"]),
        "hourly_delta": list(hourly_delta),
        "storage_mine": step.get("storage_mine"),
        "storage_cap": step.get("storage_cap"),
    }


def _one_energy(state, gate, facilities, tmax, energy_k, sat_one, reason):
    if gate["open"]:
        if state["levels"][21] < 1:
            return None
        per = satellite_energy(tmax) * energy_k
        if per <= 0:
            return None
        need = state["used"] - state["produced"]
        count = max(1, int((need + per - 1e-9) // per))
        return _sat_step(count, facilities, state["levels"][21], reason)
    return _building_step(_SOLAR, state["levels"][_SOLAR], facilities, reason)


def _sync_facilities(facilities: dict, state: dict) -> None:
    """Roboty i nanity z kolejki, która już stoi albo właśnie weszła do planu."""
    levels = state.get("levels") or {}
    facilities["robotics"] = int(levels.get(14) or 0)
    facilities["nanite"] = int(levels.get(15) or 0)


def _building_step(item_id, from_level, facilities, reason) -> dict[str, Any]:
    to_level = int(from_level) + 1
    cost = level_cost(item_id, to_level)
    seconds = building_time_s(
        item_id, from_level, to_level,
        robotics=int(facilities["robotics"]), nanite=int(facilities["nanite"]), speed=facilities["speed"],
    )
    name = BUILDINGS[item_id][1]
    step = {
        "kind": "building",
        "slot": True,
        "id": item_id,
        "name": name,
        "from": int(from_level),
        "to": to_level,
        "count": 1,
        "cost": {res: int(cost[res]) for res in _RES_NAME},
        "seconds": max(1, int(seconds)),
        "reason": reason,
        "roi_h": None,
        "start_s": 0,
        "hourly_delta": [0, 0, 0],
    }
    if item_id in _MINES:
        # przyrost godzinowy dopisuje się po końcu budowy; tu zostawiamy 0,
        # zwrot ROI liczy _mine_gain osobno
        step["hourly_delta"] = [0, 0, 0]
    if item_id in (22, 23, 24):
        step["storage_mine"] = {22: _METAL, 23: _CRYSTAL, 24: _DEUT}[item_id]
        step["storage_cap"] = storage_capacity(to_level)
    return step


def _sat_step(count, facilities, shipyard, reason) -> dict[str, Any]:
    cost = unit_cost(212, count)
    seconds = unit_time_s(212, count, shipyard=shipyard, nanite=facilities["nanite"], speed=facilities["speed"])
    name = UNITS[212][1]
    return {
        "kind": "satellites",
        "slot": False,
        "id": 212,
        "name": name,
        "from": 0,
        "to": 0,
        "count": int(count),
        "cost": {res: int(cost[res]) for res in _RES_NAME},
        "seconds": max(1, int(seconds)),
        "reason": reason,
        "roi_h": None,
        "start_s": 0,
    }


def _mine_gain(mine: int, level: int, speed: float, tmax: int, slot: int, plasma: int) -> dict[str, float]:
    delta = mine_hourly(mine, level + 1, speed, tmax, slot, plasma) - mine_hourly(mine, level, speed, tmax, slot, plasma)
    gain = {name: 0.0 for name in _RES_NAME}
    gain[_RES_NAME[mine - 1]] = delta
    return gain


def _deut_gate(solar_level: int, tmax: int, ratio: list[float]) -> dict[str, Any]:
    nxt = solar_level + 1
    solar_cost = _value(level_cost(_SOLAR, nxt), ratio)
    solar_gain = max(1, solar_energy(nxt) - solar_energy(solar_level))
    sat_cost = _value(unit_cost(212, 1), ratio)
    sat_gain = max(1, satellite_energy(tmax))
    solar_per = solar_cost / solar_gain
    sat_per = sat_cost / sat_gain
    return {
        "open": sat_per < solar_per,
        "solar_per_energy": round(solar_per, 1),
        "satellite_per_energy": round(sat_per, 1),
        "next_solar": nxt,
        "satellite_energy": sat_gain,
    }


def _allowed_mines(gate) -> tuple[int, ...]:
    return _MINES if gate["open"] else (_METAL, _CRYSTAL)


def _energy_short(state) -> bool:
    """Minus: zużycie większe niż produkcja. Zero jeszcze trzyma kopalnie na 100%."""
    return state["produced"] < state["used"]


def _energy_factor(produced: int, solar_level: int, sats: int, tmax: int) -> float:
    raw = solar_energy(solar_level) + sats * satellite_energy(tmax)
    if raw <= 0 or produced <= 0:
        return 1.0
    return produced / raw


def _value(cost: dict[str, float], ratio: list[float]) -> float:
    metal, crystal, deut = ratio
    return (
        float(cost.get("metal") or 0)
        + float(cost.get("crystal") or 0) * (metal / crystal)
        + float(cost.get("deuterium") or 0) * (metal / deut)
    )


def _int(value: Any) -> int:
    try:
        return int(value or 0)
    except (TypeError, ValueError):
        return 0


def _enough(resources: dict[str, float], cost: dict[str, int]) -> bool:
    return all(resources[name] + 1e-6 >= cost[name] for name in _RES_NAME)


def _slot_steps(steps: list[dict]) -> list[dict]:
    return [step for step in steps if step["slot"]]


def _slots_of(package: list[dict]) -> int:
    return sum(1 for step in package if step["slot"])


def _skip_reason(ranking: list[dict]) -> str:
    for row in ranking:
        if row["why_not"]:
            return f"{row['name']}: {row['why_not']}"
    return "brak kolejnej budowy"


def _public_rank(row: dict) -> dict[str, Any]:
    return {
        "mine": row["mine"],
        "name": row["name"],
        "from": row["from"],
        "to": row["to"],
        "roi_h": row["roi_h"],
        "affordable": row["affordable"],
        "why_not": row["why_not"],
        "gain": {name: int(round(row["gain"][name])) for name in _RES_NAME},
    }
