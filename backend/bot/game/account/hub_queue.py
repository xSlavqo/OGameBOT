"""Hub tylko wykonuje zlecenia: priorytet + godzina, aż starczy puli i DT/MT."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.account.model import Account, Planet
from backend.bot.game.calc.roi import metal_eq
from backend.bot.game.fleet.fleet_send_log import fmt_int
from backend.bot.log import logger
from backend.bot.game.expeditions.compose import (
    expo_dispatch_leftover,
    resolve_ship_modes,
    unit_transporter_cargo,
)
from backend.bot.game.expeditions.top1 import effective_top1_points

_RES = ("metal", "crystal", "deuterium")
_PRIO = {"pilne": 0, "wysokie": 1, "sredni": 2}
_MT = 202
_DT = 203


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


def row_need_at(row: dict[str, Any], *, now: float | None = None) -> float:
    """Kiedy linia potrzebuje surowców. Pusta kolejka = teraz."""
    moment = time.time() if now is None else float(now)
    stamped = float(row.get("need_at") or 0)
    if stamped > 0:
        return stamped
    kind = str(row.get("pack_kind") or "")
    if kind in ("research", "both"):
        end_at = float(row.get("research_end_at") or 0)
        if end_at > 0:
            return end_at
    remain = float(row.get("remain_s") or 0)
    if bool(row.get("queue_running")) and remain > 0:
        return moment + remain
    send_at = float(row.get("send_at") or 0)
    eta_s = float(row.get("eta_s") or 0)
    if send_at > moment + 1.0:
        return send_at + max(0.0, eta_s) + 60.0
    return moment


def _row_is_research(row: dict[str, Any], lab: str) -> bool:
    pid = str(row.get("planet_id") or "")
    kind = str(row.get("pack_kind") or "")
    if kind in ("research", "both"):
        return True
    return bool(lab) and pid == lab and str(row.get("purpose") or "") == "research"


def _row_is_delayed_build(row: dict[str, Any]) -> bool:
    """Budowa opóźniona: kolejka jeszcze leci albo wylot czeka na okno."""
    if str(row.get("pack_kind") or "") in ("research", "both"):
        return False
    if str(row.get("purpose") or "") == "research":
        return False
    if bool(row.get("queue_running")):
        return True
    if float(row.get("remain_s") or 0) > 0:
        return True
    skip = str(row.get("skip_code") or row.get("skip") or "")
    return skip in ("za_wczesnie", "za wcześnie")


def line_sort_key(row: dict[str, Any], *, lab: str = "") -> tuple:
    """Kolejność linii: badania, budowa opóźniona, zwykła budowa."""
    if _row_is_research(row, lab):
        group = 0
    elif _row_is_delayed_build(row):
        group = 1
    else:
        group = 2
    need = float(row.get("need_at") or 0)
    return (
        group,
        _PRIO.get(str(row.get("priority") or "sredni"), 9),
        need if need > 0 else 9e15,
        str(row.get("name") or ""),
    )


def _queue_rank_key(row: dict[str, Any], *, group3: bool = False) -> tuple:
    del group3
    return line_sort_key(row)


def _moon_stock_now(account: Account, hid: str) -> dict[str, int]:
    empty = {key: 0 for key in _RES}
    moon = account.moon(hid) if hasattr(account, "moon") else (account.moons or {}).get(hid)
    if moon is None:
        return empty
    from backend.bot.game.account.freshness import entry_at, hub_entry_fresh

    at = entry_at(moon.to_stock_dict(), "scanned_at")
    if not hub_entry_fresh(hid, at, what="kupka"):
        return empty
    return {
        "metal": int(moon.metal),
        "crystal": int(moon.crystal),
        "deuterium": int(moon.deuterium),
    }


def hub_stock(account: Account, hub: Any | None) -> dict[str, int]:
    empty = {key: 0 for key in _RES}
    if hub is None:
        return empty
    hid = str(getattr(hub, "id", "") or "")
    if bool(getattr(hub, "flying", False)):
        dest = _moon_stock_now(account, hid)
        from backend.bot.game.fleet.continuous_fs import resolve_fs_cargo

        cargo = (resolve_fs_cargo(account=account) or {}).get("cargo") or {}
        return {
            "metal": int(dest["metal"]) + int(cargo.get("metal") or 0),
            "crystal": int(dest["crystal"]) + int(cargo.get("crystal") or 0),
            "deuterium": int(dest["deuterium"]) + int(cargo.get("deuterium") or 0),
        }
    if bool(getattr(hub, "is_moon", False)):
        return _moon_stock_now(account, hid)
    planet = account.planet(hid)
    if planet is None:
        return empty
    return {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }


def _fs_keep_deuterium(hub_id: str, account: Any | None = None) -> int:
    """Deuter, który ma zostać na księżycu huba przy ciągłym FS."""
    hid = str(hub_id or "").strip()
    if not hid:
        return 0
    from backend.bot.game.fleet.continuous_fs import (
        EXPO_MOON_DEUT_FALLBACK,
        continuous_fs_on,
        estimate_wave_deut_info,
        expo_waves_keep,
        partner_deut_keep,
    )

    if not continuous_fs_on():
        return 0
    expo = str(getattr(settings, "continuous_fs_expo_moon_id", "") or "").strip()
    if hid != expo:
        return partner_deut_keep()
    wave = 0
    try:
        from backend.bot.game.expeditions.need import load_expo_need

        wave = int((load_expo_need() or {}).get("wave_d") or 0)
    except Exception:
        wave = 0
    if wave <= 0 and account is not None:
        slots = int(getattr(settings, "expedition_slots_limit", 0) or 0) or 16
        try:
            wave, _src = estimate_wave_deut_info(account, expo, slots)
        except Exception:
            wave = 0
    if wave <= 0:
        return EXPO_MOON_DEUT_FALLBACK
    return max(0, int(wave)) * expo_waves_keep()


def hub_reserve(hub_id: str = "", account: Any | None = None) -> dict[str, int]:
    metal = max(0, int(getattr(settings, "dispatch_reserve_metal", 0) or 0))
    crystal = max(0, int(getattr(settings, "dispatch_reserve_crystal", 0) or 0))
    deuterium = max(0, int(getattr(settings, "dispatch_reserve_deuterium", 0) or 0))
    hid = str(hub_id or "").strip()
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, current_fs_hub_id

        if continuous_fs_on():
            if not hid:
                hid = current_fs_hub_id(account)
            keep = _fs_keep_deuterium(hid, account)
            if keep > 0:
                deuterium = keep
    except Exception:
        pass
    return {"metal": metal, "crystal": crystal, "deuterium": deuterium}


def hub_pool(account: Account, hub: Any | None) -> dict[str, int]:
    stock = hub_stock(account, hub)
    hid = str(getattr(hub, "id", "") or "") if hub is not None else ""
    reserve = hub_reserve(hid, account=account)
    return {key: max(0, int(stock[key]) - int(reserve[key])) for key in _RES}


def _ship_count(ships: dict | None, ship_id: int) -> int:
    raw = ships or {}
    if ship_id in raw:
        return max(0, int(raw.get(ship_id) or 0))
    return max(0, int(raw.get(str(ship_id)) or 0))


def hub_cargo_ships(account: Account, hub: Any | None) -> tuple[dict[int, int], bool]:
    """DT/MT na hubie z Account. known=False gdy skan jeszcze nie zapisał 202/203."""
    empty = {_MT: 0, _DT: 0}
    if hub is None:
        return empty, False
    hid = str(getattr(hub, "id", "") or "")
    if bool(getattr(hub, "flying", False)):
        from backend.bot.game.fleet.continuous_fs import copy_sent_ships, cycle_state

        sent = copy_sent_ships(cycle_state().get("sent_ships"))
        if not sent:
            return empty, False
        return {_MT: _ship_count(sent, _MT), _DT: _ship_count(sent, _DT)}, True
    if bool(getattr(hub, "is_moon", False)):
        moon = account.moon(hid) if hasattr(account, "moon") else (account.moons or {}).get(hid)
        ships = getattr(moon, "ships", None) if moon is not None else None
        if moon is not None:
            from backend.bot.game.account.freshness import hub_entry_fresh

            ships_at = float(getattr(moon, "ships_at", 0) or 0)
            if not hub_entry_fresh(hid, ships_at, what="statki"):
                return empty, False
    else:
        planet = account.planet(hid)
        ships = getattr(planet, "ships", None) if planet is not None else None
    if not isinstance(ships, dict):
        return empty, False
    known = any(key in ships for key in (_MT, _DT, str(_MT), str(_DT)))
    return {_MT: _ship_count(ships, _MT), _DT: _ship_count(ships, _DT)}, known


def remember_hub_ships(
    hub: Any | None,
    ships_on_planet: list | None,
    *,
    scan_at: float | None = None,
    source: str = "flota",
) -> None:
    """Skan Floty huba → statki w Account (planter czyta DT/MT stąd)."""
    if hub is None:
        return
    import time

    moment = time.time() if scan_at is None else float(scan_at or 0)
    stock = {_MT: 0, _DT: 0}
    all_ships: dict[str, int] = {}
    for row in ships_on_planet or []:
        if not isinstance(row, dict):
            continue
        try:
            sid = int(row.get("id") or 0)
            n = int(row.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if sid <= 0:
            continue
        all_ships[str(sid)] = max(0, n)
        if sid in (_MT, _DT):
            stock[sid] = max(0, n)
    all_ships[str(_MT)] = stock[_MT]
    all_ships[str(_DT)] = stock[_DT]
    from backend.bot.game.account.store import mutate_account

    def _apply(account: Account) -> bool:
        hid = str(getattr(hub, "id", "") or "").strip()
        if bool(getattr(hub, "is_moon", False)):
            from backend.bot.game.account.hub_scan import save_moon_ships_on

            return save_moon_ships_on(account, hid, all_ships, at=moment, source=source)
        planet = account.planet(hid)
        if planet is None:
            return False
        planet.ships[str(_MT)] = stock[_MT]
        planet.ships[str(_DT)] = stock[_DT]
        return True

    mutate_account(_apply, save=True)


def _same_expo_hub(hub: Any | None) -> bool:
    if hub is None:
        return False
    if not bool(settings.dispatch_enabled) or not bool(settings.expedition_enabled):
        return False
    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.account.store import load_account

    home = get_active_expedition_home_id(load_account(), settings)
    hid = str(getattr(hub, "id", "") or "").strip()
    parent = str(getattr(hub, "planet_id", "") or "").strip()
    return bool(home) and home in {hid, parent}


def _expo_slots_for_reserve() -> int:
    """Wolne sloty ekspo: max z gry minus własne ekspo w locie."""
    expo_max = 0
    used = 0
    try:
        from backend.bot.game.fleet_watch import get_live_snapshot
        from backend.bot.game.fleet_watch.store import get_slots

        snap = get_live_snapshot() or {}
        expo_max = int((snap.get("counts") or {}).get("expedition_max") or 0)
        for trip in snap.get("trips") or []:
            if not trip.get("is_own", True):
                continue
            if int(trip.get("mission_type") or 0) != 15:
                continue
            if str(trip.get("phase") or "") == "done":
                continue
            used += 1
        if expo_max <= 0:
            expo_max = int(get_slots().get("expedition_max") or 0)
    except Exception:
        expo_max = 0
    return max(0, expo_max - used)


def hub_free_transporters(account: Account, hub: Any | None) -> dict[str, Any]:
    """
    Wolne DT/MT na dosył.
    Hub = baza ekspo → leftover z expo_dispatch_leftover (N slotów + sufit ładowni).
    Inny hub → cała pula DT/MT z Account.
    """
    ships, known = hub_cargo_ships(account, hub)
    stock = {_MT: int(ships[_MT]), _DT: int(ships[_DT])}
    reserved = False
    if known and _same_expo_hub(hub):
        modes = resolve_ship_modes(
            expedition_ships=settings.expedition_ships,
            allow_ships=settings.expedition_allow_ships,
            send_probe=bool(settings.expedition_send_probe),
            send_explorer=bool(settings.expedition_send_explorer),
        )
        leftover = expo_dispatch_leftover(
            expo_slots=_expo_slots_for_reserve(),
            stock=stock,
            ship_modes=modes,
            use_cargo_cap=as_bool(settings.expedition_use_cargo_cap, True),
            hyperspace_tech=int(account.research(114)),
            player_class=str(account.player_class or "none"),
            economy_speed=float(account.economy_speed or 0) or 1.0,
            top1_points=effective_top1_points(),
            lf_bonus_pct=float(settings.expedition_lf_resource_bonus_pct or 0.0),
        )
        stock = {_MT: int(leftover.get(_MT) or 0), _DT: int(leftover.get(_DT) or 0)}
        reserved = True
    hs = int(account.research(114))
    pclass = str(account.player_class or "none")
    return {
        "known": known,
        "reserved": reserved,
        "mt": int(stock[_MT]),
        "dt": int(stock[_DT]),
        "lad_mt": unit_transporter_cargo(None, _MT, hyperspace_tech=hs, player_class=pclass),
        "lad_dt": unit_transporter_cargo(None, _DT, hyperspace_tech=hs, player_class=pclass),
    }


def transports_needed(cargo_total: int, pool: dict[str, Any]) -> dict[str, int] | None:
    """DT potem MT. None = wolna pula nie uniesie ładunku."""
    left = max(0, int(cargo_total))
    if left <= 0:
        return {"dt": 0, "mt": 0}
    dt_have = int(pool.get("dt") or 0)
    mt_have = int(pool.get("mt") or 0)
    lad_dt = int(pool.get("lad_dt") or 0)
    lad_mt = int(pool.get("lad_mt") or 0)
    dt = 0
    mt = 0
    if dt_have > 0 and lad_dt > 0:
        dt = min(dt_have, (left + lad_dt - 1) // lad_dt)
        left -= dt * lad_dt
    if left > 0 and mt_have > 0 and lad_mt > 0:
        mt = min(mt_have, (left + lad_mt - 1) // lad_mt)
        left -= mt * lad_mt
    if left > 0:
        return None
    return {"dt": dt, "mt": mt}


def _row_cargo_total(row: dict[str, Any]) -> int:
    return int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)


def _is_eco_order(step: dict[str, Any]) -> bool:
    role = str(step.get("role") or "")
    item_id = int(step.get("item_id") or 0)
    if role == "eco":
        return True
    if role in ("sat", "solar"):
        return False
    return item_id not in (4, 212)


def _recompute_row_send(row: dict[str, Any]) -> None:
    """Po przycięciu paczki: koszt z orders, brak = koszt − kupka przy ETA."""
    orders = [dict(step) for step in (row.get("orders") or []) if isinstance(step, dict)]
    cost = {key: 0 for key in _RES}
    work = 0
    n = 0
    for step in orders:
        for key in _RES:
            cost[key] += int(step.get(key) or 0)
        if not _is_eco_order(step):
            continue
        n += 1
        work += max(1, int(step.get("seconds") or 0))
    local = {key: int(row.get(f"local_{key}") or 0) for key in _RES}
    send = {key: max(0, int(cost[key]) - int(local[key])) for key in _RES}
    kind = str(row.get("pack_kind") or "")
    if kind == "research" or (str(row.get("purpose") or "") == "research" and kind != "both" and not orders):
        need_r = {
            "metal": int(row.get("research_metal") or 0),
            "crystal": int(row.get("research_crystal") or 0),
            "deuterium": int(row.get("research_deuterium") or 0),
        }
        send = {key: max(0, int(need_r[key]) - int(local[key])) for key in _RES}
        cost = dict(need_r)
    elif kind == "both" or str(row.get("purpose") or "") == "research":
        need_r = {
            "metal": int(row.get("research_metal") or 0),
            "crystal": int(row.get("research_crystal") or 0),
            "deuterium": int(row.get("research_deuterium") or 0),
        }
        send = {key: max(0, int(need_r[key]) + int(cost[key]) - int(local[key])) for key in _RES}
        row["build_need_metal"] = int(cost["metal"])
        row["build_need_crystal"] = int(cost["crystal"])
        row["build_need_deuterium"] = int(cost["deuterium"])
    # Wspólna paczka: kupka przy ETA odejmowana raz od sumy budowy + FŻ.
    if bool(row.get("lf_combined")):
        for key in _RES:
            lf_need = int(row.get(f"lf_{key}") or 0)
            send[key] = max(0, int(cost[key]) + lf_need - int(local[key]))
    row["orders"] = orders
    row["cost_metal"] = int(cost["metal"])
    row["cost_crystal"] = int(cost["crystal"])
    row["cost_deuterium"] = int(cost["deuterium"])
    row["metal"] = int(send["metal"])
    row["crystal"] = int(send["crystal"])
    row["deuterium"] = int(send["deuterium"])
    row["seconds"] = work
    row["n"] = n
    if orders:
        first = orders[0]
        row["next_label"] = str(first.get("label") or row.get("next_label") or "")
        row["next_metal"] = int(first.get("metal") or 0)
        row["next_crystal"] = int(first.get("crystal") or 0)
        row["next_deuterium"] = int(first.get("deuterium") or 0)


def _trim_pack_to_ships(row: dict[str, Any], pool: dict[str, Any]) -> bool:
    """
    Przytnij paczkę do wolnych DT/MT.
    True = da się wysłać (pełna albo mniejsza, min. 1 budynek + energia).
    False = nawet 1 budynek nie wchodzi.
    """
    orders = [dict(step) for step in (row.get("orders") or []) if isinstance(step, dict)]
    if not orders:
        need = transports_needed(_row_cargo_total(row), pool)
        return need is not None

    def fits(steps: list[dict[str, Any]]) -> bool:
        probe = dict(row)
        probe["orders"] = steps
        _recompute_row_send(probe)
        return transports_needed(_row_cargo_total(probe), pool) is not None

    if fits(orders):
        return True

    def is_energy(step: dict[str, Any]) -> bool:
        role = str(step.get("role") or "")
        item_id = int(step.get("item_id") or 0)
        return role in ("sat", "solar") or item_id in (4, 212)

    prefix: list[dict[str, Any]] = []
    rest: list[dict[str, Any]] = []
    i = 0
    while i < len(orders) and is_energy(orders[i]):
        prefix.append(orders[i])
        i += 1
    rest = orders[i:]
    if not rest:
        return fits(prefix)

    # Od pełnej paczki w dół, minimum 1 budynek + prefiks energii.
    for keep in range(len(rest) - 1, 0, -1):
        cand = prefix + rest[:keep]
        if fits(cand):
            row["orders"] = cand
            _recompute_row_send(row)
            return True
    cand = prefix + rest[:1]
    if fits(cand):
        row["orders"] = cand
        _recompute_row_send(row)
        return True
    return False


def _row_skip(row: dict[str, Any]) -> str:
    return str(row.get("skip_code") or row.get("skip") or "")


def _fmt_need(n: int) -> str:
    value = max(0, int(n or 0))
    if value >= 1_000_000:
        text = f"{value / 1_000_000:.1f}".replace(".", ",")
        return text + "M"
    if value >= 1_000:
        text = f"{value / 1_000:.1f}".replace(".", ",")
        return text + "k"
    return str(value)


def coverage_why(
    row: dict[str, Any],
    pool: dict[str, int],
    *,
    first_names: list[str] | None = None,
    ships_short: bool = False,
) -> str:
    """Powód „cała linia albo nic” na liczbach z tej samej puli co wysyłka."""
    if ships_short:
        cargo = _row_cargo_total(row)
        return f"brak DT/MT w hubie na całą paczkę ({_fmt_need(cargo)})"
    names = {"metal": "metalu", "crystal": "kryształu", "deuterium": "deuteru"}
    bits = []
    for key in _RES:
        need = int(row.get(key) or 0)
        have = int(pool.get(key) or 0)
        if need > have:
            bits.append(
                f"brak {names[key]} w hubie: potrzeba {_fmt_need(need)}, zostaje {_fmt_need(have)}"
            )
    text = "; ".join(bits) if bits else "brak pokrycia w hubie"
    first = [str(name) for name in (first_names or []) if str(name).strip()]
    if first:
        text += " (najpierw " + ", ".join(first) + ")"
    return text


def _row_send_total(row: dict[str, Any]) -> int:
    return int(row.get("metal") or 0) + int(row.get("crystal") or 0) + int(row.get("deuterium") or 0)


def _take_coverage(pool: dict[str, int], ships: dict[str, Any], row: dict[str, Any]) -> bool:
    """Czy hub uniesie tę paczkę z pozostałej puli i DT/MT. True = zdejmij z puli."""
    if ships.get("known"):
        if transports_needed(_row_cargo_total(row), ships) is None:
            return False
    need = {key: int(row.get(key) or 0) for key in _RES}
    if any(int(pool[key]) < int(need[key]) for key in _RES):
        return False
    for key in _RES:
        pool[key] = int(pool[key]) - int(need[key])
    if ships.get("known"):
        used = transports_needed(_row_cargo_total(row), ships) or {"dt": 0, "mt": 0}
        ships["dt"] = max(0, int(ships["dt"]) - int(used["dt"]))
        ships["mt"] = max(0, int(ships["mt"]) - int(used["mt"]))
    return True


def _later_with_coverage(
    later_rows: list[tuple[str, dict[str, Any]]],
    ready_rows: list[tuple[str, dict[str, Any]]],
    account: Account,
    hub: Any | None,
) -> list[tuple[str, dict[str, Any]]]:
    """Późniejsze dostawy tylko gdy po gotowych zostaje pula i DT."""
    pool = hub_pool(account, hub)
    ships = hub_free_transporters(account, hub)
    for _pid, row in ready_rows:
        _take_coverage(pool, ships, row)
    ranked = sorted(
        later_rows,
        key=lambda item: _queue_rank_key(item[1], group3=True),
    )
    kept: list[tuple[str, dict[str, Any]]] = []
    taken_names = [str(row.get("name") or pid) for pid, row in ready_rows]
    for pid, row in ranked:
        pool_before = dict(pool)
        ships_before = dict(ships)
        if _take_coverage(pool, ships, row):
            kept.append((pid, row))
            taken_names.append(str(row.get("name") or pid))
            continue
        ships_short = bool(ships_before.get("known")) and transports_needed(
            _row_cargo_total(row), ships_before
        ) is None
        row["skip_code"] = "malo_statkow" if ships_short else "pula"
        row["skip"] = row["skip_code"]
        row["can_send"] = False
        row["coverage_why"] = coverage_why(
            row,
            pool_before,
            first_names=taken_names,
            ships_short=ships_short,
        )
    return kept


def planned_arrivals(
    dispatch: dict[str, Any],
    *,
    now: float | None = None,
    account: Account | None = None,
    hub: Any | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """
    Zaplanowane dostawy → pik dolotu na osi.
    Gotowe teraz: now + lot TAM. Później (za_wczesnie): send_at + lot TAM.
    Paczka po_ladowaniu / hub_w_drodze już zabrała pulę w apply_queue — wchodzi
    na oś od send_at (lądowanie FS), żeby lista i start kroku widziały dosył.
    Bez pokrycia huba (pula / DT) paczka nie wchodzi.
    """
    moment = time.time() if now is None else float(now)
    blocked = {
        "pula",
        "malo_statkow",
        "needs_sync",
        "dolot_hold",
        "tam_w_locie",
        "wylaczona",
        "paused",
        "hub",
        "brak_huba",
        "brak_zadan",
        "brak_paczki",
    }
    ready_rows: list[tuple[str, dict[str, Any]]] = []
    later_rows: list[tuple[str, dict[str, Any]]] = []
    flat: list[tuple[str, dict[str, Any]]] = []
    for pid, row in (dispatch or {}).items():
        if not isinstance(row, dict):
            continue
        flat.append((str(row.get("planet_id") or pid), row))
        follow = row.get("followup")
        if isinstance(follow, dict):
            flat.append((str(follow.get("planet_id") or pid), follow))
    for pid, row in flat:
        if row.get("is_hub"):
            continue
        skip = _row_skip(row)
        if skip in blocked:
            continue
        if _row_send_total(row) <= 0:
            continue
        send_at = float(row.get("send_at") or 0)
        reserved = skip in ("po_ladowaniu", "hub_w_drodze")
        if row.get("can_send") or reserved:
            ready_rows.append((str(pid), row))
            continue
        if skip in ("za_wczesnie",) or send_at > moment + 1.0:
            later_rows.append((str(pid), row))
    if account is not None and later_rows:
        later_rows = _later_with_coverage(later_rows, ready_rows, account, hub)
    out: dict[str, list[dict[str, Any]]] = {}
    for pid, row in ready_rows + later_rows:
        eta_s = float(row.get("eta_s") or 0)
        send_at = float(row.get("send_at") or 0)
        if send_at > moment + 1.0:
            arrive = send_at + max(0.0, eta_s)
            when = "later"
        else:
            arrive = moment + max(0.0, eta_s)
            when = "now"
        bucket = out.setdefault(str(pid), [])
        bucket.append(
            {
                "at": arrive,
                "arrive_at": arrive,
                "when": when,
                "eta_s": eta_s,
                "send_at": send_at if when == "later" else 0.0,
                "metal": int(row.get("metal") or 0),
                "crystal": int(row.get("crystal") or 0),
                "deuterium": int(row.get("deuterium") or 0),
                "label": "Dosył",
                "planet_id": str(pid),
            }
        )
    return out


def _row_local(row: dict[str, Any]) -> dict[str, int]:
    return {key: int(row.get(f"local_{key}") or 0) for key in _RES}


def _row_cost(row: dict[str, Any]) -> dict[str, int]:
    kind = str(row.get("pack_kind") or "")
    if kind == "research" or (
        str(row.get("purpose") or "") == "research" and kind != "both" and not (row.get("orders") or [])
    ):
        need_r = {
            "metal": int(row.get("research_metal") or 0),
            "crystal": int(row.get("research_crystal") or 0),
            "deuterium": int(row.get("research_deuterium") or 0),
        }
        if _send_total_cost(need_r) > 0:
            return need_r
    cost = {key: int(row.get(f"cost_{key}") or 0) for key in _RES}
    if _send_total_cost(cost) > 0:
        return cost
    for step in row.get("orders") or []:
        if not isinstance(step, dict):
            continue
        for key in _RES:
            cost[key] += int(step.get(key) or 0)
    return cost


def _send_total_cost(cost: dict[str, int]) -> int:
    return int(cost["metal"]) + int(cost["crystal"]) + int(cost["deuterium"])


def _set_row_send(row: dict[str, Any], local: dict[str, int]) -> None:
    cost = _row_cost(row)
    if _send_total_cost(cost) <= 0:
        return
    send = {key: max(0, int(cost[key]) - int(local.get(key) or 0)) for key in _RES}
    row["metal"] = int(send["metal"])
    row["crystal"] = int(send["crystal"])
    row["deuterium"] = int(send["deuterium"])


def _left_after_line(local: dict[str, int], row: dict[str, Any]) -> dict[str, int]:
    cost = _row_cost(row)
    send = {key: int(row.get(key) or 0) for key in _RES}
    return {key: max(0, int(local.get(key) or 0) + int(send[key]) - int(cost[key])) for key in _RES}


def _line_word(row: dict[str, Any], lab: str) -> str:
    if _row_is_research(row, lab):
        return "badanie"
    return "budowa"


def _log_line_skip(
    row: dict[str, Any],
    pool: dict[str, int],
    *,
    lab: str,
    research_sent: set[str],
) -> None:
    names = {"metal": "M", "crystal": "K", "deuterium": "D"}
    bits = []
    for key in _RES:
        need = int(row.get(key) or 0)
        have = int(pool.get(key) or 0)
        if need > have:
            bits.append(f"brak {names[key]} w hubie (potrzeba {fmt_int(need)}, jest {fmt_int(have)})")
    why = ", ".join(bits) if bits else "brak pokrycia w hubie"
    extra = ""
    pid = str(row.get("planet_id") or "")
    if _line_word(row, lab) == "budowa" and pid in research_sent:
        extra = ", badanie wysłane osobno"
    place = str(row.get("name") or pid)
    logger.info("%s %s: %s%s", place, _line_word(row, lab), why, extra)


def apply_queue(account: Account, rows: list[dict[str, Any]], hub: Any | None) -> None:
    """Nadaj priorytet i odrzuć to, na co nie starczy puli (od pilne w dół)."""
    catching = catching_up_ids(account, hub)
    from backend.bot.game.account.locks import labs_hold_research
    from backend.bot.game.account.research_plan import research_click_on

    hold_labs = labs_hold_research(account)
    research_on = (not hold_labs) and bool(getattr(settings, "research_hub_enabled", False)) and research_click_on(
        account
    )
    lab = lab_planet_id(account) if research_on else ""
    moment = time.time()
    for row in rows:
        if row.get("is_hub"):
            row["priority"] = ""
            row["purpose"] = ""
            continue
        pid = str(row.get("planet_id") or "")
        kind = str(row.get("pack_kind") or "")
        if _row_is_research(row, lab):
            row["purpose"] = "research"
            row_prio = priority_for(pid, catching, research=True)
        else:
            if str(row.get("purpose") or "") == "research" and kind == "build":
                row["purpose"] = ""
            if kind == "lf" or str(row.get("purpose") or "") == "lf":
                row["purpose"] = "lf"
            row_prio = priority_for(pid, catching, research=False)
        row["need_at"] = row_need_at(row, now=moment)
        row["priority"] = row_prio
    pool = hub_pool(account, hub)
    ships = hub_free_transporters(account, hub)
    flying = bool(getattr(hub, "flying", False))
    land_at = float(getattr(hub, "land_at", 0) or 0)
    hold_skip = {
        "hub",
        "brak_huba",
        "wylaczona",
        "needs_sync",
        "dolot_hold",
        "brak_zadan",
        "brak_paczki",
        "autobudowa",
        "paused",
    }
    now_rows: list[dict[str, Any]] = []
    later_keep: list[dict[str, Any]] = []
    for row in rows:
        if row.get("is_hub"):
            continue
        skip = _row_skip(row)
        ready = bool(row.get("can_send"))
        later = skip in ("za_wczesnie", "za wcześnie")
        send_at = float(row.get("send_at") or 0)
        if skip in hold_skip:
            continue
        if flying and land_at > 0 and (ready or (later and (send_at <= 0 or send_at < land_at))):
            now_rows.append(row)
            continue
        if ready:
            now_rows.append(row)
            continue
        if later:
            later_keep.append(row)
    now_rows.sort(key=lambda row: line_sort_key(row, lab=lab))
    later_keep.sort(key=lambda row: line_sort_key(row, lab=lab))
    taken_names: list[str] = []
    research_sent: set[str] = set()
    research_left: dict[str, dict[str, int]] = {}
    for row in now_rows:
        pid = str(row.get("planet_id") or "")
        if not _row_is_research(row, lab):
            local = research_left.get(pid) or _row_local(row)
            _set_row_send(row, local)
        if ships.get("known"):
            # Linia planety idzie w całości — bez przycinania paczki.
            need_ships = transports_needed(_row_cargo_total(row), ships)
            if need_ships is None:
                row["skip_code"] = "malo_statkow"
                row["skip"] = "malo_statkow"
                row["can_send"] = False
                row["send_at"] = 0.0
                row["coverage_why"] = coverage_why(row, pool, first_names=taken_names, ships_short=True)
                continue
        need = {key: int(row.get(key) or 0) for key in _RES}
        if need["metal"] + need["crystal"] + need["deuterium"] <= 0:
            continue
        if any(int(pool[key]) < int(need[key]) for key in _RES):
            row["skip_code"] = "pula"
            row["skip"] = "pula"
            row["can_send"] = False
            row["send_at"] = 0.0
            row["coverage_why"] = coverage_why(row, pool, first_names=taken_names)
            _log_line_skip(row, pool, lab=lab, research_sent=research_sent)
            continue
        taken_names.append(str(row.get("name") or row.get("planet_id") or ""))
        if _row_is_research(row, lab):
            research_sent.add(pid)
            research_left[pid] = _left_after_line(_row_local(row), row)
        for key in _RES:
            pool[key] = int(pool[key]) - int(need[key])
        if ships.get("known"):
            used = transports_needed(_row_cargo_total(row), ships) or {"dt": 0, "mt": 0}
            ships["dt"] = max(0, int(ships["dt"]) - int(used["dt"]))
            ships["mt"] = max(0, int(ships["mt"]) - int(used["mt"]))
            row["need_dt"] = int(used["dt"])
            row["need_mt"] = int(used["mt"])
        if flying and land_at > 0:
            row["skip_code"] = "po_ladowaniu"
            row["skip"] = "po_ladowaniu"
            row["can_send"] = False
            row["send_at"] = land_at
        else:
            row["skip_code"] = ""
            row["skip"] = ""
            row["can_send"] = True
        row["group"] = 1
    for row in now_rows:
        if _row_skip(row) == "pula":
            row["group"] = 2
    for row in later_keep:
        row["group"] = 3
