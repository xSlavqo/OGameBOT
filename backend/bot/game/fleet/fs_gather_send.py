"""
Prawdziwa wysyłka zbiórki FS.

Plan liczy fs_gather.py. Tu: żywy odczyt, paliwo, sloty, czekanie na FS, rejestr.
"""

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.fleet.fleet_send_log import (
    clock_hms,
    log_gather_send,
    log_hard_stop,
    log_wait,
)
from backend.bot.game.fleet.fs_gather import (
    FUEL_PAD,
    LAND_WINDOW_S,
    _flight_info,
    _fmt_ships,
    _lead_targets,
    _place_label,
    _slot_budget,
    build_gather_plan,
    gather_auto_on,
    land_in_lead_window,
    pick_speed_to_land_before,
    reserve_for,
    save_plan,
    split_take,
)
from backend.bot.game.fleet.fs_registry import (
    ROLE_GATHER,
    STATUS_FLYING,
    drop_gather_flight,
    gather_flights_flying,
    refresh_gather_flights,
    upsert_gather_flight,
)
from backend.bot.log import logger

FS_MISSION = 4
FS_TARGET_MOON = 3
LOOKUP_GAP_S = 3.0
LOOKUP_LIMIT_S = 30.0

_busy = False
_wait_log: dict[str, str] = {}
_slot_wait_logged = False
_last_send_rows: list[dict[str, Any]] = []


def gather_send_busy() -> bool:
    return bool(_busy)


def last_gather_sends() -> list[dict[str, Any]]:
    return list(_last_send_rows)


def reset_gather_send_memory() -> None:
    global _busy, _slot_wait_logged, _last_send_rows
    _busy = False
    _slot_wait_logged = False
    _last_send_rows = []
    _wait_log.clear()


def _clock(ts: float) -> str:
    if float(ts or 0) <= 0:
        return "—"
    return datetime.fromtimestamp(float(ts)).strftime("%H:%M")


def _clock_hms(ts: float) -> str:
    return clock_hms(ts)


def _ships_int(ships: dict[str, int] | dict[int, int] | None) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in (ships or {}).items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[sid] = n
    return out


def ships_from_live_scan(scan: dict[str, Any] | None, place_id: str) -> dict[str, int]:
    """Skład z obiektu po zapisie, ponad rezerwę. Argument scan zostaje dla testów starego API."""
    del scan
    return ships_from_body(place_id)


def ships_from_body(place_id: str) -> dict[str, int]:
    """Żywy skład obiektu ponad rezerwę, bez satelit / pełzaczy / kolonizatorów."""
    from backend.bot.game.account.fleet_stock import ships_on_body

    standing = ships_on_body(place_id)
    from backend.bot.game.fleet.fs_gather import gather_reserve_for

    _stand, _keep, fly = split_take(standing, gather_reserve_for(place_id))
    return fly


def padded_fuel(raw: int) -> int:
    n = max(0, int(raw or 0))
    if n <= 0:
        return 0
    return int(math.ceil(n * FUEL_PAD))


def fuel_need_for_leg(
    origin: tuple[int, int, int],
    dest: tuple[int, int, int],
    ships: dict[str, int],
    speed: int,
) -> int:
    info = _flight_info(origin, dest, ships, int(speed or 10))
    return padded_fuel(int(info.get("deuterium") or 0))


def planet_leg1_fuel_ok(have_d: int, need_leg1: int) -> bool:
    return int(have_d or 0) >= max(0, int(need_leg1 or 0))


def cargo_deuterium_for_leg2(have_d: int, need_leg1: int, need_leg2: int) -> int:
    """Po paliwie odcinka 1 reszta D z planety leci jako ładunek na odcinek 2."""
    left = max(0, int(have_d or 0) - max(0, int(need_leg1 or 0)))
    return min(left, max(0, int(need_leg2 or 0)))


def moon_leg_fuel_gap(have_d: int, need: int) -> int:
    return max(0, int(need or 0) - max(0, int(have_d or 0)))


def wait_fs_reason(
    standing_id: str,
    targets: dict[str, Any],
    *,
    can_make_hop: bool,
    moon_name: str,
) -> str:
    """Księżyc postoju = cel / następny cel wiodącego → flota czeka na FS."""
    stand = str(standing_id or "")
    dest = str(targets.get("dest_id") or "")
    nxt = str(targets.get("next_id") or "")
    dest_eta = float(targets.get("dest_eta") or 0)
    next_eta = float(targets.get("next_eta") or 0)
    flying = bool(targets.get("flying"))
    dest_name = str(targets.get("dest_name") or moon_name)
    next_name = str(targets.get("next_name") or moon_name)
    # Stoi na księżycu, dokąd FS właśnie leci — dołącza przy tym lądowaniu.
    if stand and stand == dest and flying:
        return f"dołącza przy lądowaniu FS na {dest_name} {_clock(dest_eta)}"
    # Stoi na następnym celu: leci teraz, jeśli zdąży przed FS. Inaczej czeka na powrót FS.
    if stand and stand == nxt:
        if can_make_hop:
            return ""
        land = next_eta if next_eta > 0 else dest_eta
        return f"czeka na FS na {next_name} (następny cel, lądowanie {_clock(land)})"
    if (not can_make_hop) and stand and stand == dest:
        return f"dołącza przy lądowaniu FS na {dest_name} {_clock(dest_eta)}"
    return ""


def slots_allow_gather(account: Any) -> tuple[bool, dict[str, int]]:
    budget = _slot_budget(account)
    free = int(budget.get("free_for_gather") or 0)
    flying_n = len(gather_flights_flying())
    # Wolne sloty z eventlisty; lecąca zbiórka już siedzi w fleet_used.
    ok = free > 0
    budget["gather_flying"] = flying_n
    return ok, budget


def _origin_busy(origin_id: str) -> bool:
    want = str(origin_id or "")
    for row in gather_flights_flying():
        if str(row.get("origin_id") or "") == want:
            return True
    return False


def _coords_of(account: Any, place_id: str) -> tuple[int, int, int]:
    from backend.bot.game.fleet.fs_gather import _coords_of_moon, _coords_of_planet

    moon = account.moon(place_id) if hasattr(account, "moon") else None
    if moon is not None:
        return _coords_of_moon(moon, account)
    planet = account.planet(place_id) if hasattr(account, "planet") else None
    if planet is not None:
        return _coords_of_planet(planet)
    return 0, 0, 0


def _place_kind(account: Any, place_id: str) -> str:
    if account is not None and hasattr(account, "moon") and account.moon(place_id) is not None:
        return "moon"
    return "planet"


def _note_wait(place_id: str, text: str, *, user: bool) -> None:
    prev = _wait_log.get(place_id)
    if prev == text:
        return
    _wait_log[place_id] = text
    if user:
        logger.notify("Zbiórka FS: %s — %s", place_id, text, kind="warn")
    else:
        logger.info("Zbiórka FS: %s — %s", place_id, text)


def hop_lead_eta(to_id: str, targets: dict[str, Any]) -> float:
    """ETA wiodącego na cel tego odcinka (aktualny albo następny)."""
    dest = str(targets.get("dest_id") or "")
    nxt = str(targets.get("next_id") or "")
    if str(to_id) == nxt and nxt:
        return float(targets.get("next_eta") or 0)
    if str(to_id) == dest and dest:
        return float(targets.get("dest_eta") or 0)
    return float(targets.get("dest_eta") or 0)


def check_gather_land_window(
    *,
    origin: tuple[int, int, int],
    dest: tuple[int, int, int],
    ships: dict[str, int],
    speed: int,
    now: float,
    lead_eta: float,
) -> dict[str, Any]:
    """Tuż przed wysyłką: lądowanie z aktualnej godziny i prędkości."""
    info = _flight_info(origin, dest, ships, int(speed or 10))
    dur = int(info.get("seconds") or 0)
    land_at = float(now) + max(0, dur)
    window_lo = float(lead_eta) - float(LAND_WINDOW_S) if lead_eta > 0 else 0.0
    window_hi = float(lead_eta or 0)
    ok = land_in_lead_window(land_at, lead_eta) if lead_eta > 0 and dur > 0 else False
    return {
        "ok": ok,
        "seconds": dur,
        "land_at": land_at,
        "window_lo": window_lo,
        "window_hi": window_hi,
        "now": float(now),
        "speed": int(speed or 0),
        "lead_eta": float(lead_eta or 0),
    }


def _clear_wait(place_id: str) -> None:
    _wait_log.pop(str(place_id or ""), None)


def choose_ready_jobs(
    account: Any,
    plan: dict[str, Any],
    lead: dict[str, Any] | None,
    state: dict[str, Any],
    *,
    now: float | None = None,
) -> list[dict[str, Any]]:
    """Które odcinki są gotowe do wysyłki (bez klikania)."""
    moment = time.time() if now is None else float(now)
    targets = _lead_targets(account, lead, state)
    jobs: list[dict[str, Any]] = []
    waits: list[dict[str, Any]] = []
    flying_places = {str(r.get("place_id") or "") for r in gather_flights_flying()}
    flying_origins = {str(r.get("origin_id") or "") for r in gather_flights_flying()}
    hold_id = ""
    try:
        from backend.bot.game.fleet.continuous_fs import fs_hold_moon_id, fs_hold_skip_text

        hold_id = fs_hold_moon_id(state)
    except Exception:
        hold_id = ""

    for row in plan.get("rows") or []:
        place_id = str(row.get("place_id") or "")
        kind = str(row.get("kind") or "")
        legs = list(row.get("legs") or [])
        if hold_id and place_id == hold_id:
            name = str(row.get("place_name") or place_id)
            try:
                text = fs_hold_skip_text(name, state)
            except Exception:
                text = f"pomijam {name}: stoi FS"
            waits.append({"place_id": place_id, "from_id": place_id, "text": text})
            row["wait"] = text
            logger.info("Zbiórka FS: %s", text)
            continue
        if place_id in flying_places:
            continue
        if not (row.get("ships_fly") or {}):
            continue
        if not legs:
            from_id = str(row.get("place_id") or "")
            if _place_kind(account, from_id) == "moon" and (row.get("ships_fly") or {}):
                moon_name = str(row.get("place_name") or from_id)
                wait = wait_fs_reason(
                    from_id,
                    targets,
                    can_make_hop=False,
                    moon_name=moon_name,
                )
                if wait:
                    waits.append({"place_id": place_id, "from_id": from_id, "text": wait})
                    row["wait"] = wait
            continue
        # Odcinek z planety: od razu. Z księżyca: o depart_at.
        for index, leg in enumerate(legs):
            from_id = str(leg.get("from_id") or leg.get("from") or "")
            to_id = str(leg.get("to_id") or leg.get("to") or "")
            if not from_id or not to_id or from_id == to_id:
                continue
            if from_id in flying_origins:
                continue
            from_moon = _place_kind(account, from_id) == "moon"
            depart_at = float(leg.get("depart_at") or 0)
            if from_moon and depart_at > moment + 1.0:
                from_name = str(leg.get("from_name") or from_id)
                to_name = str(leg.get("to_name") or to_id)
                reason = str(leg.get("wait_reason") or row.get("wait_reason") or "za wcześnie na okno lądowania")
                wait_txt = f"czeka na wylot do {_clock_hms(depart_at)}"
                waits.append(
                    {
                        "place_id": place_id,
                        "from_id": from_id,
                        "from_name": from_name,
                        "to_name": to_name,
                        "text": wait_txt,
                        "reason": reason,
                        "depart_at": depart_at,
                        "land_at": float(leg.get("land_at") or leg.get("arrive_at") or 0),
                    }
                )
                row["wait"] = wait_txt
                row["wait_reason"] = reason
                row["depart_at"] = depart_at
                continue
            if (not from_moon) and index > 0:
                continue
            # Drugi odcinek z księżyca: dopiero gdy nic z tej planety już nie leci
            # i minął czas dolotu (depart_at).
            if from_moon and index > 0:
                prev = legs[index - 1]
                land_prev = float(prev.get("arrive_at") or prev.get("land_at") or 0)
                if land_prev > moment + 1.0:
                    continue
            moon_name = str(leg.get("from_name") or from_id)
            can_make = True
            hop_eta = hop_lead_eta(to_id, targets)
            if from_moon:
                dest_coords = _coords_of(account, to_id)
                origin = _coords_of(account, from_id)
                ships = row.get("ships_fly") or {}
                pick = None
                if hop_eta > moment:
                    pick = pick_speed_to_land_before(
                        origin,
                        dest_coords,
                        ships,
                        now=moment,
                        lead_eta=hop_eta,
                    )
                can_make = pick is not None
                wait = wait_fs_reason(
                    from_id,
                    targets,
                    can_make_hop=can_make,
                    moon_name=moon_name,
                )
                if wait:
                    waits.append({"place_id": place_id, "from_id": from_id, "text": wait})
                    row["wait"] = wait
                    continue
            jobs.append(
                {
                    "place_id": place_id,
                    "place_name": row.get("place_name"),
                    "kind": kind,
                    "leg_index": index,
                    "leg": leg,
                    "from_id": from_id,
                    "to_id": to_id,
                    "from_moon": from_moon,
                    "ships_fly": dict(row.get("ships_fly") or {}),
                    "fuel": dict(row.get("fuel") or {}),
                    "row": row,
                }
            )
            break
    plan["waits"] = waits
    for item in waits:
        from_id = str(item.get("from_id") or item.get("place_id") or "")
        text = str(item.get("text") or "")
        reason = str(item.get("reason") or text)
        depart_at = float(item.get("depart_at") or 0)
        from_name = str(item.get("from_name") or from_id)
        to_name = str(item.get("to_name") or "")
        prev = _wait_log.get(from_id)
        stamp = f"{text}|{reason}|{int(depart_at)}"
        if prev != stamp:
            _wait_log[from_id] = stamp
            if depart_at > 0 and "czeka na wylot" in text:
                log_wait(
                    what=from_name,
                    from_name=from_name,
                    to_name=to_name or "—",
                    reason=reason,
                    depart_at=depart_at,
                )
            else:
                logger.info("Zbiórka FS: czekam · %s · %s", from_name, text)
    return jobs


def _read_live(page, place_id: str) -> dict[str, Any]:
    from backend.bot.browser.human.delays import human_delay
    from backend.bot.game.expeditions.ui import refresh_fleet_page, switch_home_planet
    from backend.bot.game.fleet.send import scan_fleetdispatch
    from backend.bot.game.fleet_watch.store import save_fleet_slots

    switch_home_planet(page, place_id)
    human_delay(0.6, 0.2)
    refresh_fleet_page(page)
    scan = scan_fleetdispatch(page)
    save_fleet_slots(
        fleet_max=int(scan.get("maxFleetCount") or 0),
        expedition_max=int(scan.get("maxExpeditionCount") or 0),
    )
    return scan


def _ids_on_eventlist() -> set[str]:
    ids: set[str] = set()
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        for fleet in get_snapshot().get("fleets") or []:
            fid = str((fleet or {}).get("fleet_id") or "").strip()
            if fid:
                ids.add(fid)
    except Exception:
        pass
    return ids


def _match_new_stacjonuj(
    fleets: list | None,
    *,
    origin_coords: str,
    dest_coords: str,
    before_ids: set[str],
) -> dict[str, Any] | None:
    from backend.bot.game.account.fleet_stock import _norm_coords

    want_o = _norm_coords(origin_coords)
    want_d = _norm_coords(dest_coords)
    found = []
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True) and str(fleet.get("relation") or "") != "own":
            continue
        if int(fleet.get("mission_type") or 0) != FS_MISSION:
            continue
        if bool(fleet.get("return_flight")):
            continue
        if _norm_coords(str(fleet.get("origin_coords") or "")) != want_o:
            continue
        if _norm_coords(str(fleet.get("dest_coords") or "")) != want_d:
            continue
        fid = str(fleet.get("fleet_id") or "").strip()
        if fid and fid in before_ids:
            continue
        found.append(fleet)
    if len(found) == 1:
        return found[0]
    return None


def _wait_for_gather_row(
    page,
    *,
    origin_coords: str,
    dest_coords: str,
    before_ids: set[str],
) -> dict[str, Any]:
    from backend.bot.browser.human.delays import human_delay
    from backend.bot.game.fleet_watch.store import get_snapshot

    deadline = time.time() + LOOKUP_LIMIT_S
    while True:
        try:
            from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now

            refresh_eventlist_now(page)
        except Exception as exc:
            logger.debug("zbiórka eventlista: %s", exc)
        live = list(get_snapshot().get("fleets") or [])
        row = _match_new_stacjonuj(
            live,
            origin_coords=origin_coords,
            dest_coords=dest_coords,
            before_ids=before_ids,
        )
        if row is not None:
            return row
        if time.time() >= deadline:
            return {"_miss": "nie pojawiła się na liście ruchów"}
        human_delay(LOOKUP_GAP_S, 0.3)


def _handle_landings(account: Any) -> None:
    landed = refresh_gather_flights()
    for row in landed:
        dest_id = str(row.get("dest_id") or "")
        ships = row.get("ships") or {}
        try:
            from backend.bot.game.account.fleet_stock import add_ships_on_land
            from backend.bot.game.account.store import load_account

            body_acc = load_account()
            moon = body_acc.moon(dest_id) if dest_id else None
            ships_at = float(getattr(moon, "ships_at", 0) or 0) if moon is not None else 0.0
            eta = float(row.get("eta") or 0)
            if dest_id and ships and (eta <= 0 or ships_at + 0.001 < eta):
                add_ships_on_land(dest_id, ships)
        except Exception as exc:
            logger.debug("zbiórka dopisanie po lądowaniu: %s", exc)
        logger.notify(
            "Zbiórka FS: lądowanie %s → %s · %s",
            row.get("origin_name") or row.get("origin_id"),
            row.get("dest_name") or dest_id,
            _fmt_ships(ships),
            kind="system",
        )
        drop_gather_flight(fleet_id=str(row.get("fleet_id") or ""), origin_id=str(row.get("origin_id") or ""), dest_id=dest_id)


def _send_one(page, account: Any, job: dict[str, Any], lead: dict[str, Any] | None, state: dict[str, Any]) -> bool:
    from backend.bot.game.account.fleet_stock import note_own_depart
    from backend.bot.game.fleet.send import NoDeuteriumError, last_form_cargo, last_form_fuel, send_fleet

    from_id = str(job.get("from_id") or "")
    to_id = str(job.get("to_id") or "")
    try:
        from backend.bot.game.fleet.continuous_fs import fs_hold_moon_id, fs_hold_skip_text

        hold_id = fs_hold_moon_id(state)
        if hold_id and from_id == hold_id:
            name = str(job.get("place_name") or from_id)
            logger.info("Zbiórka FS: %s", fs_hold_skip_text(name, state))
            return False
    except Exception:
        pass
    leg = dict(job.get("leg") or {})
    scan = _read_live(page, from_id)
    origin_now = str(scan.get("originPlanetId") or "")
    if origin_now and origin_now != from_id:
        logger.info("Zbiórka FS: skan nie na %s tylko %s — pomijam", from_id, origin_now)
        return False
    from backend.bot.game.account.fleet_stock import fleet_scan_saved, resources_on_body

    if not fleet_scan_saved(scan):
        logger.info("Zbiórka FS: nie zapisałem stanu %s — wysyłka wstrzymana", from_id)
        return False
    fly = ships_from_body(from_id)
    if not fly:
        logger.info("Zbiórka FS: pusto ponad rezerwę na %s — pomijam i przeliczam plan", from_id)
        return False

    origin = _coords_of(account, from_id)
    dest = _coords_of(account, to_id)
    speed = int(leg.get("speed") or leg.get("speed_percent") or (100 if not job.get("from_moon") else 10))
    need = fuel_need_for_leg(origin, dest, fly, speed)
    have_d = max(0, int(resources_on_body(from_id).get("deuterium") or 0))
    cargo_d = 0
    next_need = 0
    row = job.get("row") or {}
    legs = list(row.get("legs") or [])
    index = int(job.get("leg_index") or 0)

    if not job.get("from_moon"):
        if not planet_leg1_fuel_ok(have_d, need):
            _note_wait(
                from_id,
                f"brak deuteru na odcinek z planety, zostaje na miejscu (trzeba {need} D, jest {have_d} D)",
                user=True,
            )
            return False
        if index + 1 < len(legs):
            nxt = legs[index + 1]
            next_need = fuel_need_for_leg(
                dest,
                _coords_of(account, str(nxt.get("to_id") or nxt.get("to") or "")),
                fly,
                int(nxt.get("speed") or 10),
            )
            cargo_d = cargo_deuterium_for_leg2(have_d, need, next_need)
    else:
        gap = moon_leg_fuel_gap(have_d, need)
        if gap > 0:
            moon_name, _c = _place_label(account, from_id, "moon")
            _note_wait(
                from_id,
                f"czeka na deuter, brakuje {gap} D",
                user=True,
            )
            row_wait = f"czeka na deuter, brakuje {gap} D"
            job["wait"] = row_wait
            return False

    dest_moon = account.moon(to_id)
    if dest_moon is None:
        return False

    # Twardy stop: księżyc → cel wiodącego. Tuż przed kliknięciem Wyślij.
    if job.get("from_moon"):
        now_send = time.time()
        targets_now = _lead_targets(account, lead, state)
        lead_eta_now = hop_lead_eta(to_id, targets_now)
        check = check_gather_land_window(
            origin=origin,
            dest=dest,
            ships=fly,
            speed=speed,
            now=now_send,
            lead_eta=lead_eta_now,
        )
        if not check.get("ok"):
            from_name_stop, _fc = _place_label(account, from_id, "moon")
            to_name_stop, _tc = _place_label(account, to_id, "moon")
            log_hard_stop(
                from_name=from_name_stop,
                to_name=to_name_stop,
                now=now_send,
                speed=speed,
                land_at=float(check.get("land_at") or 0),
                window_lo=float(check.get("window_lo") or 0),
                window_hi=float(check.get("window_hi") or 0),
            )
            return False

    g, s, p = dest
    before_ids = _ids_on_eventlist()
    cargo = {"metal": 0, "crystal": 0, "deuterium": cargo_d} if cargo_d > 0 else None
    try:
        send_fleet(
            page,
            origin_id=from_id,
            ships=_ships_int(fly),
            galaxy=int(g),
            system=int(s),
            position=int(p),
            mission=FS_MISSION,
            target_type=FS_TARGET_MOON,
            speed_percent=speed,
            cargo=cargo,
        )
    except NoDeuteriumError as exc:
        gap = max(0, int(exc.need or exc.consumption) - int(exc.have or 0))
        if job.get("from_moon"):
            _note_wait(from_id, f"czeka na deuter, brakuje {gap} D", user=True)
        else:
            _note_wait(
                from_id,
                f"brak deuteru na odcinek z planety, zostaje na miejscu (brakuje {gap} D)",
                user=True,
            )
        return False

    fuel_used = last_form_fuel()
    form_cargo = last_form_cargo() or {}
    try:
        note_own_depart(
            from_id,
            fly,
            cargo=form_cargo,
            fuel=fuel_used,
        )
    except Exception as exc:
        logger.debug("zbiórka odjęcie floty: %s", exc)

    from_name, from_coords = _place_label(
        account, from_id, "moon" if job.get("from_moon") else "planet"
    )
    to_name, to_coords = _place_label(account, to_id, "moon")
    sent_at = time.time()
    info = _flight_info(origin, dest, fly, speed)
    expect_eta = sent_at + int(info.get("seconds") or leg.get("seconds") or 0)
    found = _wait_for_gather_row(
        page,
        origin_coords=from_coords,
        dest_coords=to_coords,
        before_ids=before_ids,
    )
    fleet_id = str(found.get("fleet_id") or "")
    miss_reason = str(found.get("_miss") or "")
    if not fleet_id and not miss_reason:
        miss_reason = "nie odczytano z listy ruchów"
    eta = float(found.get("arrival_time") or 0) or expect_eta
    targets = _lead_targets(account, lead, state)
    lead_eta = hop_lead_eta(to_id, targets)
    if lead_eta <= 0:
        lead_eta = float((lead or {}).get("eta") or 0)
    before_s = max(0.0, lead_eta - eta) if lead_eta > 0 else float(leg.get("before_lead_s") or 0)
    before_min = round(before_s / 60.0, 1) if before_s else 0
    lead_id = str((lead or {}).get("fleet_id") or state.get("fleet_id") or "")
    flight = {
        "fleet_id": fleet_id,
        "role": ROLE_GATHER,
        "status": STATUS_FLYING,
        "origin_id": from_id,
        "origin_name": from_name,
        "origin_coords": from_coords,
        "dest_id": to_id,
        "dest_name": to_name,
        "dest_coords": to_coords,
        "sent_at": sent_at,
        "eta": eta,
        "ships": fly,
        "cargo_metal": int(form_cargo.get("metal") or 0),
        "cargo_crystal": int(form_cargo.get("crystal") or 0),
        "cargo_deuterium": int(form_cargo.get("deuterium") or 0),
        "speed_percent": speed,
        "fuel": int(fuel_used or need),
        "before_lead_min": before_min,
        "place_id": str(job.get("place_id") or from_id),
        "leg_index": index,
    }
    upsert_gather_flight(flight)
    _clear_wait(from_id)
    log_gather_send(
        fleet_id=fleet_id,
        fleet_id_reason=miss_reason,
        from_name=from_name,
        to_name=to_name,
        ships=fly,
        cargo=form_cargo,
        speed=speed,
        depart_at=sent_at,
        land_at=eta,
        before_min=before_min,
        lead_id=lead_id,
        lead_land_at=lead_eta,
    )
    _last_send_rows.append(flight)
    return True


def _block_reason() -> str:
    try:
        from backend.bot.game.fleet.continuous_fs import (
            continuous_fs_busy,
            cycle_state,
        )

        if continuous_fs_busy():
            return "wysyłka FS"
        state = cycle_state()
        if str(state.get("phase") or "") == "flying":
            eta = float(state.get("eta") or 0)
            if eta > 0 and eta - time.time() < 60:
                return "cisza przed lądowaniem FS"
        if str(state.get("phase") or "") == "landed" and not bool(state.get("dispatch_idle")):
            from backend.bot.game.fleet.continuous_fs import dispatch_window_open

            if dispatch_window_open():
                return "okno dosyłu"
    except Exception:
        pass
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy

        if expeditions_busy():
            return "wysyłka wypraw"
    except Exception:
        pass
    try:
        from backend.bot.game.fleet.tick import dispatch_busy

        if dispatch_busy():
            return "wysyłka dosyłu"
    except Exception:
        pass
    try:
        from backend.bot.game.fleet.fleet_scan import scan_busy

        if scan_busy():
            return "skan flot"
    except Exception:
        pass
    try:
        from backend.bot.game.fleet.continuous_fs import fs_landing_quiet

        if fs_landing_quiet():
            # Po lądowaniu FS, gdy dosył już wolny — zbiórka może lecieć.
            from backend.bot.game.fleet.continuous_fs import cycle_state, dispatch_window_open

            state = cycle_state()
            if str(state.get("phase") or "") == "flying":
                return "cisza przed lądowaniem FS"
            if dispatch_window_open() and not bool(state.get("dispatch_idle")):
                return "okno dosyłu"
    except Exception:
        pass
    return ""


def tick_fs_gather(context) -> None:
    """Po FS: lądowania zbiórki, plan, jedna wysyłka gdy auto włączone."""
    global _busy, _slot_wait_logged

    from backend.bot.game.fleet.continuous_fs import continuous_fs_on, cycle_state

    if not continuous_fs_on():
        return
    if _busy:
        return

    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.core.control import StopRequested, control
    from backend.bot.core.control.flags import STATE_RUNNING
    from backend.bot.game.account.store import load_account
    from backend.bot.game.fleet.fs_registry import lead_from_cycle, sync_lead_from_cycle

    account = load_account()
    state = cycle_state()
    sync_lead_from_cycle(state, account)
    lead = lead_from_cycle(state, account)

    _handle_landings(account)
    plan = build_gather_plan(account, lead, state)
    jobs = choose_ready_jobs(account, plan, lead, state)
    waits = list(plan.get("waits") or [])
    try:
        plan["waits"] = waits
        save_plan(plan)
    except Exception:
        pass

    if not gather_auto_on():
        return
    if not jobs:
        return

    reason = _block_reason()
    if reason:
        return

    ok_slot, budget = slots_allow_gather(account)
    if not ok_slot:
        if not _slot_wait_logged:
            logger.debug("Zbiórka FS: brak slotu — czekam (wolne %s)", budget.get("free_for_gather"))
            _slot_wait_logged = True
        return
    _slot_wait_logged = False

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = str(page.url or "")
    except Exception:
        return
    if not is_game_url(url):
        return

    job = jobs[0]
    _busy = True
    try:
        control.set_state(STATE_RUNNING, "zbiórka FS")
        sent = _send_one(page, account, job, lead, state)
        if not sent:
            # Pusto albo paliwo — plan odświeży się w następnym ticku.
            build_gather_plan(load_account(), lead, state)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("Zbiórka FS: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False
