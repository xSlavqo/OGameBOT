"""
Autobudowa na żywo, gdy przełącznik w panelu jest włączony.

Wchodzi na planetę w chwili, gdy kolejka spadnie do 2 i policzone surowce
starczą na następną budowę. Dokłada pozycje do 5.
"""

from __future__ import annotations

import random
import time

from backend.bot.browser.chrome import find_game_page
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.keyboard import press_key
from backend.bot.core.control import control
from backend.bot.game.autobuild.planner import autobuild_settings, plan_fill, planet_on
from backend.bot.game.autobuild.queue import (
    chain_queue,
    hourly_paused,
    occupied_at,
    patch_planet,
    seed_steps,
    sync_finished,
    wake_at,
)
from backend.bot.game.autobuild.read import read_facilities, read_supplies
from backend.bot.game.autobuild.schedule import next_visit, prepare_record, unlock_ready_at
from backend.bot.game.autobuild.store import load_stan, save_stan
from backend.bot.game.autobuild.ui import enqueue, enqueue_station, is_station_step, open_facilities, open_planet, open_supplies
from backend.bot.game.empire.live import shipyard_item_from_order, upsert_planet_live
from backend.bot.game.empire.store import get_empire_snapshot, get_planet, request_empire_scan
from backend.bot.log import logger

_pause_until = 0.0
_empire_max_age = random.uniform(8, 16) * 3600


def tick_autobuild(context) -> None:
    global _pause_until
    cfg = autobuild_settings()
    if not cfg.get("enabled"):
        return
    now = time.time()
    if now < _pause_until:
        return

    page = find_game_page(context)
    if page is None:
        return

    try:
        from backend.bot.game.empire.live import migrate_stan_queues_into_empire

        migrate_stan_queues_into_empire()
    except Exception:
        pass
    empire = get_empire_snapshot()
    _refresh_empire_if_old(empire, now)
    speed = float((empire.get("universe") or {}).get("speed_economy") or 1) or 1
    planets = [raw for raw in (empire.get("planets") or []) if isinstance(raw, dict) and int(raw.get("type") or 1) == 1]
    stan = load_stan()
    due, later = _due_planets(planets, stan, now, speed, cfg)
    if not due:
        _sleep_until(later, now)
        return

    try:
        if not open_supplies(page):
            logger.info("Autobudowa: nie otworzyłem Surowców")
            _pause_until = now + 60
            return
    except Exception as exc:
        logger.info("Autobudowa: nie otworzyłem Surowców — %s", exc)
        _pause_until = now + 60
        return

    failed_due = False
    for raw in due:
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()
        if not _visit(page, raw, speed, cfg, stan):
            failed_due = True
        human_delay(2.2, 0.8)

    save_stan(stan)
    now = time.time()
    _, later = _due_planets(planets, stan, now, speed, cfg)
    # Nieudana wizyta planety „na teraz” — sprawdzamy za chwilę, nie śpimy do later innej
    if failed_due:
        _pause_until = now + 60
        return
    _pause_until = now + 8
    if later is not None and later > _pause_until:
        _pause_until = later


def _refresh_empire_if_old(empire: dict, now: float) -> None:
    """Imperium starsze niż 8–16 h (losowo przy każdym skanie) → zlecenie skanu na następny obrót pętli."""
    global _empire_max_age
    age = empire.get("age_s")
    if age is not None and age < _empire_max_age:
        return
    if (empire.get("status") or {}).get("state") in ("queued", "scanning"):
        return
    ok, _ = request_empire_scan()
    if ok:
        logger.info("Autobudowa: Imperium ma %s h, zlecam skan", "?" if age is None else round(age / 3600, 1))
        _empire_max_age = random.uniform(8, 16) * 3600


def _due_planets(planets, stan, now, speed, cfg) -> tuple[list, float | None]:
    """Planety na teraz oraz najbliższa godzina, gdy inna będzie gotowa."""
    from backend.bot.game.autobuild.status import _record_from_empire

    due = []
    later = None
    soonest = None
    for raw in planets:
        pid = str(raw.get("id") or "")
        if not planet_on(cfg, pid):
            continue
        planet = get_planet(pid) or raw
        meta = (stan.get("planets") or {}).get(pid)
        record = _record_from_empire(planet, meta)
        visit = next_visit(planet, record, now, speed, cfg)
        at = visit["at"]
        if at is None:
            continue
        if at <= now + 1:
            due.append((at, planet))
            continue
        if later is None or at < later:
            later = at
            soonest = (planet.get("name"), visit)
    if later is not None and soonest is not None and not due:
        name, visit = soonest
        if visit["kind"] == "resources":
            logger.info(
                "Autobudowa: %s — kolejka do 2 o %s, surowce na %s o %s",
                name,
                _clock(visit["slot_at"]),
                visit["label"],
                _clock(later),
            )
        else:
            logger.info("Autobudowa: %s — wejście %s (%s)", name, _clock(later), visit["label"] or "odczyt")
    due.sort(key=lambda pair: pair[0])
    return [raw for _, raw in due], later


def _sleep_until(later: float | None, now: float) -> None:
    global _pause_until
    if later is None:
        _pause_until = now + 30 * 60
        logger.info("Autobudowa: nic nie wchodzi w ciągu 2 dni, sprawdzę za 30 min")
        return
    _pause_until = later


def _visit(page, raw, speed, cfg, stan) -> bool:
    """True gdy wizyta przeszła (nawet gdy nic nie weszło do kolejki). False = błąd wejścia/odczytu."""
    pid = str(raw.get("id") or "")
    name = str(raw.get("name") or "")
    if not open_planet(page, pid, name):
        return False
    if not open_supplies(page):
        return False
    old = (stan.get("planets") or {}).get(pid) or {}
    fac = _known_facilities(page, old, raw, name)
    if not open_supplies(page):
        return False
    snap = _read_supplies_or_refresh(page, name)
    if snap is None:
        return False
    _fill_gaps_from_empire(snap, raw)
    logger.info(
        "Autobudowa: %s — surowce %s / %s / %s",
        name,
        _fmt(snap["resources"].get("metal")),
        _fmt(snap["resources"].get("crystal")),
        _fmt(snap["resources"].get("deuterium")),
    )

    facilities = _facilities(fac, speed)
    items = chain_queue(snap.get("building_running"), snap.get("building_waiting") or [], facilities, time.time())
    record = _store_record(stan, pid, snap, items, fac, speed)
    alerts = stan.setdefault("hourly_alerts", {})
    alerts[pid] = _check_formula(name, pid, record, speed, alerts.get(pid))

    # Odblokowanie w kolejce: nie klikamy nic — wrócimy po końcu stoczni pod ROI.
    end_at = unlock_ready_at(record, time.time())
    if end_at is not None:
        logger.info("Autobudowa: %s — stocznia w kolejce, wrócę o %s pod ROI", name, _clock(end_at))
        return True

    slots = occupied_at(items, time.time())
    refill_at = int(cfg["refill_at"])
    if slots > refill_at:
        soon = wake_at(items, time.time(), refill_at)
        wait = soon - time.time()
        if 0 < wait <= 90:
            logger.info("Autobudowa: %s — kolejka spadnie do %s za %s s, czekam na miejscu", name, refill_at, int(wait))
            human_delay(wait + 3, 1)
            fresh = read_supplies(page)
            items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
            record = _store_record(stan, pid, fresh, items, fac, speed)
            slots = occupied_at(items, time.time())
        if slots > refill_at:
            logger.info("Autobudowa: %s — w kolejce %s budowy, czekam aż spadnie do %s", name, slots, refill_at)
            return True

    free = int(cfg["queue_slots"]) - slots
    if free <= 0:
        return True
    now = time.time()
    block = _sats_blocked(items, now) or bool(snap.get("shipyard_running"))
    steps = _plan_from_empire(pid, record, now, speed, cfg, free, block, items)
    if not steps:
        logger.info("Autobudowa: %s — nic nie wchodzi na teraz", name)
        return True

    station_batch = [step for step in steps if is_station_step(step)]
    unlock = any(int(step.get("id") or 0) == 21 for step in steps)
    if unlock and station_batch and len(station_batch) == len(steps):
        if not open_facilities(page):
            return False
        seen = read_facilities(page)
        if int(seen.get("21") or 0) >= 1:
            logger.info("Autobudowa: %s — stocznia już stoi (lvl %s), zapisuję i ROI", name, seen.get("21"))
            _sync_station_levels(pid, fac, seen, speed)
            if not open_supplies(page):
                return False
            fresh = read_supplies(page)
            items = chain_queue(
                fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time()
            )
            record = _store_record(stan, pid, fresh, items, fac, speed)
            facilities = _facilities(fac, speed)
            slots = occupied_at(items, time.time())
            free = int(cfg["queue_slots"]) - slots
            if free <= 0:
                return True
            now = time.time()
            steps = _plan_from_empire(pid, record, now, speed, cfg, free, _sats_blocked(items, now), items)
            if not steps:
                logger.info("Autobudowa: %s — po stoczni nic jeszcze nie wchodzi", name)
                return True
        else:
            for step in station_batch:
                logger.info("Autobudowa: %s — %s", name, step.get("name") or "pozycja")
            if not enqueue_station(page, station_batch):
                return False
            fresh = read_supplies(page)
            items = chain_queue(
                fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time()
            )
            record = _store_record(stan, pid, fresh, items, fac, speed)
            _write_queue_energy_deltas(pid, station_batch, speed)
            end_at = unlock_ready_at(record, time.time())
            if end_at is not None:
                logger.info(
                    "Autobudowa: %s — stocznia w kolejce do %s, potem ROI",
                    name,
                    _clock(end_at),
                )
            return True

    i = 0
    while i < len(steps):
        control.raise_if_hard_stop()
        if is_station_step(steps[i]):
            batch = []
            while i < len(steps) and is_station_step(steps[i]):
                batch.append(steps[i])
                i += 1
            for step in batch:
                logger.info("Autobudowa: %s — %s", name, step.get("name") or "pozycja")
            if not enqueue_station(page, batch):
                break
            fresh = read_supplies(page)
            waiting = fresh.get("building_waiting") or []
            previous = (get_planet(pid) or {}).get("queue_buildings") or []
            for step in batch:
                waiting = _with_known_durations(waiting, previous, step)
                previous = waiting
            items = chain_queue(fresh.get("building_running"), waiting, facilities, time.time())
            _store_record(stan, pid, fresh, items, fac, speed)
            _write_queue_energy_deltas(pid, batch, speed)
            if occupied_at(items, time.time()) >= int(cfg["queue_slots"]):
                break
            human_delay(0.9, 0.35)
            continue
        step = steps[i]
        i += 1
        label = step.get("name") or "pozycja"
        if step.get("kind") == "satellites":
            label = f"{step.get('count')}× satelita"
        logger.info("Autobudowa: %s — %s", name, label)
        if not enqueue(page, step):
            break
        if step.get("kind") == "satellites":
            planet = get_planet(pid) or {}
            values = planet.get("values") or {}
            now_s = time.time()
            item = shipyard_item_from_order(
                int(step.get("count") or 1),
                max(int(fac.get("21") or 0), int(values.get("21") or 0)),
                max(int(fac.get("15") or 0), int(values.get("15") or 0)),
                speed,
                now_s,
            )
            # Dopisz do kolejki Imperium; nie kasuj innych paczek 212
            queue = [dict(row) for row in (planet.get("queue_shipyard") or []) if int(row.get("remaining") or 0) > 0]
            if queue and int(queue[-1].get("id") or 0) == 212:
                last = queue[-1]
                last["remaining"] = int(last.get("remaining") or 0) + int(item["remaining"])
                if not last.get("unit_s"):
                    last["unit_s"] = item["unit_s"]
                if float(last.get("next_end") or 0) <= now_s:
                    last["next_end"] = item["next_end"]
            else:
                queue.append(item)
            patch = {"queue_shipyard": queue}
            if step.get("sat_energy") is not None:
                patch["sat_energy"] = int(step["sat_energy"])
            upsert_planet_live(pid, patch, speed=speed)
        human_delay(0.9, 0.35)
        fresh = read_supplies(page)
        waiting = _with_known_durations(
            fresh.get("building_waiting") or [],
            (get_planet(pid) or {}).get("queue_buildings") or [],
            step,
        )
        items = chain_queue(fresh.get("building_running"), waiting, facilities, time.time())
        _store_record(stan, pid, fresh, items, fac, speed)
        if step.get("kind") != "satellites":
            _write_queue_energy_deltas(pid, [step], speed)
        if occupied_at(items, time.time()) >= int(cfg["queue_slots"]):
            break
    return True


def _read_supplies_or_refresh(page, name: str) -> dict | None:
    """Pudełka Budynki+Stocznia. Brak w DOM → jedno F5 i odczyt jeszcze raz."""
    snap = read_supplies(page)
    if snap.get("has_building_box") and snap.get("has_shipyard_box"):
        return snap
    logger.info("Autobudowa: %s — brak pudełek kolejki, F5", name)
    press_key(page, "F5")
    human_delay(2.0, 0.6)
    if not open_supplies(page):
        return None
    snap = read_supplies(page)
    if snap.get("has_building_box") and snap.get("has_shipyard_box"):
        return snap
    logger.info("Autobudowa: %s — po F5 nadal brak pudełek kolejki", name)
    return None


def _plan_from_empire(pid, record, now, speed, cfg, free, block_sats, items) -> list:
    """Planer tylko ze świeżej planety Imperium — nigdy ze starego raw z wizyty."""
    planet = get_planet(pid)
    if not isinstance(planet, dict):
        return []
    prepared = prepare_record(record, planet, speed)
    return plan_fill(
        patch_planet(planet, prepared, now),
        speed,
        cfg,
        seed=seed_steps(items, now),
        slot_limit=free,
        block_sats=block_sats,
        moment=now,
    )


def _store_record(stan, pid, snap, items, fac, speed) -> dict:
    """Zapis zdarzenia do Imperium; record pod planer/harmonogram. `raw` nie jest źródłem prawdy."""
    now = time.time()
    planet = get_planet(pid) or {}
    record = prepare_record(_record(snap, items, fac), planet, speed)
    levels = dict(record.get("levels") or {})
    for key in ("14", "15", "21"):
        levels[key] = max(int(levels.get(key) or 0), int(fac.get(key) or 0), int((planet.get("values") or {}).get(key) or 0))
    record["levels"] = levels
    record["hourly_paused"] = hourly_paused(record)
    sync_finished(record, planet if planet else {"id": pid}, speed, now)
    shipyard_q = _shipyard_queue(snap, fac, speed, now, previous=planet.get("queue_shipyard"))
    storage_caps = {}
    for name, key in (("metal", "metalStorage"), ("crystal", "crystalStorage"), ("deuterium", "deuteriumStorage")):
        storage_caps[key] = int((record.get("storage") or {}).get(name) or 10_000)
    # Live satelity z paska Surowców, gdy DOM podał liczbę
    sats = record.get("sats")
    if sats is None and snap.get("sats") is not None:
        sats = snap.get("sats")
    queue_buildings = _merge_queue_energy_deltas(
        list(record.get("queue") or items),
        planet.get("queue_buildings") or [],
    )
    upsert_planet_live(
        pid,
        {
            "resources": dict(record.get("resources") or {}),
            "levels": levels,
            "storage_caps": storage_caps,
            "sats": sats,
            "energy_produced": record.get("energy_produced"),
            "energy_used": record.get("energy_used"),
            "seen_at": float(record.get("seen_at") or now),
            "queue_buildings": queue_buildings,
            "queue_shipyard": shipyard_q,
            "sources": {"supplies_at": now},
        },
        speed=speed,
    )
    # stan: tylko meta bota
    meta = stan.setdefault("planets", {}).setdefault(pid, {})
    meta["facilities"] = dict(fac)
    meta["hourly_seen"] = list(snap.get("hourly") or [0, 0, 0])
    meta["hourly_paused"] = list(record.get("hourly_paused") or [])
    meta["seen_at"] = float(record.get("seen_at") or now)
    save_stan(stan)
    return record


def _shipyard_queue(snap, fac, speed, now: float, previous=None) -> list[dict]:
    """Live stocznia → remaining/unit_s/next_end. Pusty DOM nie kasuje aktywnej kolejki Imperium."""
    out = []
    running = snap.get("shipyard_running")
    if isinstance(running, dict) and int(running.get("id") or 0) == 212:
        end = float(running.get("end") or now)
        start = float(running.get("start") or now)
        count = max(1, int(running.get("to") or running.get("count") or 1))
        unit_s = max(1, int((end - start) if end > start else 0)) or max(
            1, int(shipyard_item_from_order(1, int(fac.get("21") or 0), int(fac.get("15") or 0), speed, now)["unit_s"])
        )
        # DOM często pokazuje 1 — nie zaniżaj remaining względem Imperium
        prev_rem = 0
        for item in previous or []:
            if int(item.get("id") or 0) == 212:
                prev_rem = max(prev_rem, int(item.get("remaining") or 0))
        remaining = max(count, prev_rem)
        out.append(
            {
                "id": 212,
                "name": "Satelita słoneczny",
                "remaining": remaining,
                "unit_s": unit_s,
                "next_end": end if remaining == 1 else min(end, start + unit_s),
                "start": start,
            }
        )
    for wait in snap.get("shipyard_waiting") or []:
        if int(wait.get("id") or 0) != 212:
            continue
        count = max(1, int(wait.get("to") or wait.get("count") or 1))
        out.append(shipyard_item_from_order(count, int(fac.get("21") or 0), int(fac.get("15") or 0), speed, now))
    if out:
        return out
    # DOM nic nie pokazał — zachowaj Imperium (mózg dociągnie sztuki / orphan)
    kept = []
    for item in previous or []:
        if int(item.get("id") or 0) != 212:
            continue
        if int(item.get("remaining") or 0) <= 0:
            continue
        kept.append(dict(item))
    return kept


def _record(snap, items, fac) -> dict:
    return {
        "seen_at": time.time(),
        "facilities": dict(fac),
        "resources": dict(snap.get("resources") or {}),
        "hourly_seen": list(snap.get("hourly") or [0, 0, 0]),
        "storage": dict(snap.get("storage") or {}),
        "energy_produced": snap.get("energy_produced"),
        "energy_used": snap.get("energy_used"),
        "levels": dict(snap.get("levels") or {}),
        "sats": snap.get("sats"),
        "queue": items,
    }


def _facilities(fac, speed) -> dict:
    return {"robotics": int(fac.get("14") or 0), "nanite": int(fac.get("15") or 0), "speed": speed}


def _known_facilities(page, old, raw, name) -> dict:
    """Roboty/nanity/stocznia: Budynki (co 8–16 h) + poziomy/kolejka z Imperium."""
    now = time.time()
    pid = str(raw.get("id") or "")
    fac = dict(old.get("facilities") or {})
    if not fac or now >= float(fac.get("next_read") or 0):
        seen = read_facilities(page) if open_facilities(page) else {}
        if not open_supplies(page):
            logger.info("Autobudowa: %s — po Budynkach nie wróciłem na Surowce", name)
        if "14" in seen and "15" in seen:
            logger.info("Autobudowa: %s — Budynki: roboty %s, nanity %s", name, seen["14"], seen["15"])
            fac = {**seen, "next_read": now + random.uniform(8, 16) * 3600}
        else:
            logger.info("Autobudowa: %s — nie odczytałem Budynków, spróbuję przy następnym wejściu", name)
            fac["next_read"] = now
    planet = get_planet(pid) or raw
    values = planet.get("values") or {}
    for key in ("14", "15", "21"):
        fac[key] = max(int(fac.get(key) or 0), int(values.get(key) or 0))
    for item in planet.get("queue_buildings") or []:
        key = str(item.get("id") or "")
        if key in ("14", "15", "21") and float(item.get("end") or 0) <= now:
            fac[key] = max(int(fac.get(key) or 0), int(item.get("to") or 0))
    return fac


def _fill_gaps_from_empire(snap: dict, raw: dict) -> None:
    """Pasek czasem nie oddaje liczb. Wtedy zostają te z ostatniego Imperium."""
    values = raw.get("values") or {}
    names = ("metal", "crystal", "deuterium")
    if sum(int(snap["resources"].get(name) or 0) for name in names) == 0:
        empire_sum = sum(int(values.get(name) or 0) for name in names)
        if empire_sum > 0:
            snap["resources"] = {name: int(values.get(name) or 0) for name in names}
            logger.info("Autobudowa: pasek nie podał surowców, biorę ilości z Imperium")
    storage = snap.get("storage") or {}
    if all(int(storage.get(name) or 0) <= 10_000 for name in names):
        keys = {"metal": "metalStorage", "crystal": "crystalStorage", "deuterium": "deuteriumStorage"}
        empire_storage = {name: int(values.get(key) or 0) for name, key in keys.items()}
        if any(amount > 10_000 for amount in empire_storage.values()):
            snap["storage"] = empire_storage


def _check_formula(name, pid, record, speed, last: str | None) -> str:
    """Odczyt z paska sprawdza wzór. Różnica → Discord (raz na ten sam rozjazd)."""
    planet = get_planet(pid) or {}
    calc = prepare_record(record, planet, speed)["hourly"]
    seen = record.get("hourly_seen") or [0, 0, 0]
    resources = record.get("resources") or {}
    storage = record.get("storage") or {}
    labels = ("metal", "kryształ", "deuter")
    diffs = []
    paused = set(record.get("hourly_paused") or hourly_paused(record))
    for i, res in enumerate(("metal", "crystal", "deuterium")):
        got = int(seen[i] if i < len(seen) else 0)
        want = int(calc[i])
        have = int(resources.get(res) or 0)
        cap = int(storage.get(res) or 10_000)
        at_cap = have >= cap and have <= cap + max(100, int(cap * 0.02))
        if res in paused or (got == 0 and at_cap):
            continue
        if abs(got - want) > max(5, want * 0.02):
            diffs.append(f"{labels[i]}: wzór {_fmt(want)}/h, gra {_fmt(got)}/h")
    signature = "; ".join(diffs)
    if signature and signature != last:
        logger.notify(
            "Autobudowa: %s — produkcja z gry różni się od wzoru (%s). Liczę dalej ze wzoru, sprawdź czemu.",
            name,
            signature,
            kind="warn",
        )
    return signature


def _with_known_durations(waiting: list, previous: list, step: dict | None) -> list:
    """Czas z panelu gry zostaje na pozycji. Wzór tylko gdy gra go nie pokazała."""
    known = {}
    for item in previous or []:
        seconds = int(item.get("build_seconds") or 0)
        if seconds <= 0:
            continue
        known[(int(item.get("id") or 0), int(item.get("to") or 0))] = seconds
    if isinstance(step, dict) and step.get("kind") != "satellites" and int(step.get("build_seconds") or 0) > 0:
        known[(int(step.get("id") or 0), int(step.get("to") or 0))] = int(step["build_seconds"])
    out = []
    for raw in waiting or []:
        row = dict(raw)
        key = (int(row.get("id") or 0), int(row.get("to") or 0))
        if key in known:
            row["build_seconds"] = known[key]
            row["seconds"] = known[key]
        out.append(row)
    return out


def _merge_queue_energy_deltas(new_items: list, previous: list) -> list:
    """DOM nie zna delt — przepisz energy_delta z poprzedniej kolejki Imperium."""
    by_key = {}
    for item in previous or []:
        if not isinstance(item, dict) or item.get("energy_delta") is None:
            continue
        key = (int(item.get("id") or 0), int(item.get("to") or 0))
        by_key[key] = int(item["energy_delta"])
    out = []
    for item in new_items or []:
        row = dict(item)
        key = (int(row.get("id") or 0), int(row.get("to") or 0))
        if key in by_key and row.get("energy_delta") is None:
            row["energy_delta"] = by_key[key]
        if row.get("build_seconds") is None:
            for item in previous or []:
                same = (int(item.get("id") or 0), int(item.get("to") or 0)) == key
                if same and int(item.get("build_seconds") or 0) > 0:
                    row["build_seconds"] = int(item["build_seconds"])
                    break
        out.append(row)
    return out


def _write_queue_energy_deltas(pid: str, steps: list, speed: float) -> None:
    """Po enqueue: wpisz energy_delta z panelu na matching pozycje kolejki."""
    deltas = {}
    for step in steps or []:
        if step.get("kind") == "satellites":
            continue
        if step.get("energy_delta") is None:
            continue
        key = (int(step.get("id") or 0), int(step.get("to") or 0))
        deltas[key] = int(step["energy_delta"])
    if not deltas:
        return
    planet = get_planet(pid) or {}
    queue = []
    changed = False
    for item in planet.get("queue_buildings") or []:
        row = dict(item)
        key = (int(row.get("id") or 0), int(row.get("to") or 0))
        if key in deltas:
            row["energy_delta"] = deltas[key]
            changed = True
        queue.append(row)
    if changed:
        upsert_planet_live(pid, {"queue_buildings": queue}, speed=speed)


def _fmt(value) -> str:
    return f"{int(value or 0):,}".replace(",", " ")


def _clock(ts: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


def _sats_blocked(items, now) -> bool:
    return any(int(item.get("id") or 0) == 21 and float(item.get("end") or 0) > now for item in items)


def _sync_station_levels(pid: str, fac: dict, seen: dict, speed: float) -> None:
    for key, level in (seen or {}).items():
        fac[key] = max(int(fac.get(key) or 0), int(level))
    upsert_planet_live(
        pid,
        {"levels": {key: int(fac.get(key) or 0) for key in ("14", "15", "21")}},
        speed=speed,
    )

