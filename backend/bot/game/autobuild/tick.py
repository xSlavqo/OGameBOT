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
from backend.bot.game.autobuild.schedule import next_visit, prepare_record
from backend.bot.game.autobuild.store import load_stan, save_stan
from backend.bot.game.autobuild.ui import enqueue, enqueue_station, is_station_step, open_facilities, open_planet, open_supplies
from backend.bot.game.empire.live import shipyard_item_from_order, upsert_planet_live
from backend.bot.game.empire.store import get_empire_snapshot, request_empire_scan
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
        open_supplies(page)
    except Exception as exc:
        logger.info("Autobudowa: nie otworzyłem Surowców — %s", exc)
        _pause_until = now + 60
        return

    for raw in due:
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()
        _visit(page, raw, speed, cfg, stan)
        human_delay(2.2, 0.8)

    save_stan(stan)
    now = time.time()
    _, later = _due_planets(planets, stan, now, speed, cfg)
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
    unlocking = []
    later = None
    soonest = None
    for raw in planets:
        pid = str(raw.get("id") or "")
        if not planet_on(cfg, pid):
            continue
        meta = (stan.get("planets") or {}).get(pid)
        record = _record_from_empire(raw, meta)
        fac = (record or {}).get("facilities") or (meta or {}).get("facilities") or {}
        items = list((record or {}).get("queue") or [])
        if record and _unlock_queue_active(items, fac, now):
            unlocking.append(raw)
            continue
        visit = next_visit(raw, record, now, speed, cfg)
        at = visit["at"]
        if at is None:
            continue
        if at <= now + 1:
            due.append((at, raw))
            continue
        if later is None or at < later:
            later = at
            soonest = (raw.get("name"), visit)
    # Stocznia w toku: tylko ta planeta, bez skakania na inne zadania.
    if unlocking:
        return unlocking, None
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


def _visit(page, raw, speed, cfg, stan) -> None:
    pid = str(raw.get("id") or "")
    name = str(raw.get("name") or "")
    if not open_planet(page, pid, name):
        return
    old = (stan.get("planets") or {}).get(pid) or {}
    fac = _known_facilities(page, old, raw, name)
    snap = read_supplies(page)
    _fill_gaps_from_empire(snap, raw)
    logger.info(
        "Autobudowa: %s — surowce %s / %s / %s",
        name,
        _fmt(snap["resources"].get("metal")),
        _fmt(snap["resources"].get("crystal")),
        _fmt(snap["resources"].get("deuterium")),
    )
    if not any(name and name in head for head in snap.get("headers") or []):
        logger.info("Autobudowa: %s — zły nagłówek, nic nie klikam", name)
        return
    if not snap.get("has_building_box"):
        logger.info("Autobudowa: %s — nie widzę skrzynki budowy, nic nie klikam", name)
        return

    facilities = _facilities(fac, speed)
    items = chain_queue(snap.get("building_running"), snap.get("building_waiting") or [], facilities, time.time())
    record = _store_record(stan, pid, snap, items, fac, raw, speed)
    alerts = stan.setdefault("hourly_alerts", {})
    alerts[pid] = _check_formula(name, raw, record, speed, alerts.get(pid))

    # Odblokowanie stoczni: nie skaczemy na inne planety — czekamy na miejscu.
    if _unlock_queue_active(items, fac, time.time()):
        items, record = _wait_shipyard_unlock(page, name, items, facilities, stan, pid, raw, speed, fac)
        facilities = _facilities(fac, speed)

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
            record = _store_record(stan, pid, fresh, items, fac, raw, speed)
            slots = occupied_at(items, time.time())
        if slots > refill_at:
            logger.info("Autobudowa: %s — w kolejce %s budowy, czekam aż spadnie do %s", name, slots, refill_at)
            return

    free = int(cfg["queue_slots"]) - slots
    if free <= 0:
        return
    now = time.time()
    block = _sats_blocked(items, now) or bool(snap.get("shipyard_running"))
    steps = plan_fill(
        patch_planet(raw, prepare_record(record, raw, speed), now),
        speed,
        cfg,
        seed=seed_steps(items, now),
        slot_limit=free,
        block_sats=block,
    )
    if not steps:
        logger.info("Autobudowa: %s — nic nie wchodzi na teraz", name)
        return

    station_batch = [step for step in steps if is_station_step(step)]
    if station_batch and len(station_batch) == len(steps):
        for step in station_batch:
            logger.info("Autobudowa: %s — %s", name, step.get("name") or "pozycja")
        if not enqueue_station(page, station_batch):
            return
        fresh = read_supplies(page)
        items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
        record = _store_record(stan, pid, fresh, items, fac, raw, speed)
        items, record = _wait_shipyard_unlock(page, name, items, facilities, stan, pid, raw, speed, fac)
        facilities = _facilities(fac, speed)
        slots = occupied_at(items, time.time())
        free = int(cfg["queue_slots"]) - slots
        if free <= 0:
            return
        now = time.time()
        block = _sats_blocked(items, now)
        steps = plan_fill(
            patch_planet(raw, prepare_record(record, raw, speed), now),
            speed,
            cfg,
            seed=seed_steps(items, now),
            slot_limit=free,
            block_sats=block,
        )
        if not steps:
            logger.info("Autobudowa: %s — po stoczni nic jeszcze nie wchodzi", name)
            return

    i = 0
    while i < len(steps):
        control.raise_if_hard_stop()
        if is_station_step(steps[i]):
            logger.info("Autobudowa: %s — pomijam niepełną Stację w kolejce eko", name)
            break
        step = steps[i]
        i += 1
        label = step.get("name") or "pozycja"
        if step.get("kind") == "satellites":
            label = f"{step.get('count')}× satelita"
        logger.info("Autobudowa: %s — %s", name, label)
        if not enqueue(page, step):
            break
        if step.get("kind") == "satellites":
            item = shipyard_item_from_order(
                int(step.get("count") or 1),
                int(fac.get("21") or 0),
                int(fac.get("15") or 0),
                speed,
                time.time(),
            )
            upsert_planet_live(pid, {"queue_shipyard": [item]}, speed=speed)
            # Satelity dają energię dopiero po zbudowaniu — bez kopalni w międzyczasie.
            items, record = _wait_satellites(page, name, facilities, stan, pid, raw, speed, fac)
            slots = occupied_at(items, time.time())
            free = int(cfg["queue_slots"]) - slots
            if free <= 0:
                return
            now = time.time()
            steps = plan_fill(
                patch_planet(raw, prepare_record(record, raw, speed), now),
                speed,
                cfg,
                seed=seed_steps(items, now),
                slot_limit=free,
                block_sats=_sats_blocked(items, now),
            )
            i = 0
            continue
        human_delay(0.9, 0.35)
        fresh = read_supplies(page)
        items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
        _store_record(stan, pid, fresh, items, fac, raw, speed)
        if occupied_at(items, time.time()) >= int(cfg["queue_slots"]):
            break


def _store_record(stan, pid, snap, items, fac, raw, speed) -> dict:
    now = time.time()
    record = prepare_record(_record(snap, items, fac), raw, speed)
    record["hourly_paused"] = hourly_paused(record)
    sync_finished(record, raw, speed, now)
    shipyard_q = _shipyard_queue(snap, fac, speed, now)
    storage_caps = {}
    for name, key in (("metal", "metalStorage"), ("crystal", "crystalStorage"), ("deuterium", "deuteriumStorage")):
        storage_caps[key] = int((record.get("storage") or {}).get(name) or 10_000)
    upsert_planet_live(
        pid,
        {
            "resources": dict(record.get("resources") or {}),
            "levels": dict(record.get("levels") or {}),
            "storage_caps": storage_caps,
            "sats": record.get("sats"),
            "energy_produced": record.get("energy_produced"),
            "energy_used": record.get("energy_used"),
            "seen_at": float(record.get("seen_at") or now),
            "queue_buildings": list(record.get("queue") or items),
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


def _shipyard_queue(snap, fac, speed, now: float) -> list[dict]:
    """Live stocznia → remaining/unit_s/next_end (satelity po sztuce)."""
    out = []
    running = snap.get("shipyard_running")
    if isinstance(running, dict) and int(running.get("id") or 0) == 212:
        end = float(running.get("end") or now)
        start = float(running.get("start") or now)
        # DOM często nie podaje ilości — zakładamy 1 w running; waiting osobno
        count = max(1, int(running.get("to") or running.get("count") or 1))
        unit_s = max(1, int((end - start) if end > start else 0)) or max(
            1, int(shipyard_item_from_order(1, int(fac.get("21") or 0), int(fac.get("15") or 0), speed, now)["unit_s"])
        )
        # jeśli to paczka, remaining=count i next_end=end pierwszej
        out.append(
            {
                "id": 212,
                "name": "Satelita słoneczny",
                "remaining": count,
                "unit_s": unit_s,
                "next_end": end if count == 1 else min(end, start + unit_s),
                "start": start,
            }
        )
    for wait in snap.get("shipyard_waiting") or []:
        if int(wait.get("id") or 0) != 212:
            continue
        count = max(1, int(wait.get("to") or wait.get("count") or 1))
        out.append(shipyard_item_from_order(count, int(fac.get("21") or 0), int(fac.get("15") or 0), speed, now))
    return out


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
    """Roboty/nanity/stocznia tej planety: najwyższe z Budynków (co 8–16 h), Imperium i własnych skończonych budów."""
    now = time.time()
    fac = dict(old.get("facilities") or {})
    if not fac or now >= float(fac.get("next_read") or 0):
        seen = read_facilities(page) if open_facilities(page) else {}
        open_supplies(page)
        if "14" in seen and "15" in seen:
            logger.info("Autobudowa: %s — Budynki: roboty %s, nanity %s", name, seen["14"], seen["15"])
            fac = {**seen, "next_read": now + random.uniform(8, 16) * 3600}
        else:
            logger.info("Autobudowa: %s — nie odczytałem Budynków, spróbuję przy następnym wejściu", name)
            fac["next_read"] = now
    values = raw.get("values") or {}
    for key in ("14", "15", "21"):
        fac[key] = max(int(fac.get(key) or 0), int(values.get(key) or 0))
    for item in old.get("queue") or []:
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


def _check_formula(name, raw, record, speed, last: str | None) -> str:
    """Odczyt z paska sprawdza wzór. Różnica → Discord (raz na ten sam rozjazd)."""
    calc = prepare_record(record, raw, speed)["hourly"]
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


def _fmt(value) -> str:
    return f"{int(value or 0):,}".replace(",", " ")


def _clock(ts: float) -> str:
    return time.strftime("%d.%m %H:%M", time.localtime(ts))


def _sats_blocked(items, now) -> bool:
    return any(int(item.get("id") or 0) == 21 and float(item.get("end") or 0) > now for item in items)


def _unlock_queue_active(items, fac, now: float) -> bool:
    """Roboty/stocznia w kolejce, a stocznia jeszcze nie gotowa — trzymamy planetę."""
    if int(fac.get("21") or 0) >= 1:
        return False
    return any(
        int(item.get("id") or 0) in (14, 21) and float(item.get("end") or 0) > now
        for item in items
    )


def _wait_shipyard_unlock(page, name, items, facilities, stan, pid, raw, speed, fac) -> tuple[list, dict]:
    """Czeka na miejscu aż zejdą roboty/stocznia z kolejki; potem Surowce i świeży odczyt."""
    now = time.time()
    ends = [
        float(item["end"])
        for item in items
        if int(item.get("id") or 0) in (14, 21) and float(item.get("end") or 0) > now
    ]
    if not ends:
        open_supplies(page)
        fresh = read_supplies(page)
        items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
        record = _store_record(stan, pid, fresh, items, fac, raw, speed)
        return items, record

    deadline = max(ends)
    logger.info("Autobudowa: %s — czekam na stocznię (do %s), bez innych planet", name, _clock(deadline))
    while True:
        control.raise_if_hard_stop()
        now = time.time()
        active = [
            item
            for item in items
            if int(item.get("id") or 0) in (14, 21) and float(item.get("end") or 0) > now
        ]
        if not active:
            break
        deadline = max(float(item["end"]) for item in active)
        left = deadline - now
        if left > 0:
            human_delay(min(28, max(4, left * 0.35)), 2)
        else:
            human_delay(4, 1)
        fresh = read_supplies(page)
        items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
        _store_record(stan, pid, fresh, items, fac, raw, speed)
        if time.time() > deadline + 90:
            logger.info("Autobudowa: %s — stocznia nadal w kolejce po terminie, kończę czekanie", name)
            break

    fac["21"] = max(int(fac.get("21") or 0), 1)
    open_supplies(page)
    fresh = read_supplies(page)
    items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
    record = _store_record(stan, pid, fresh, items, fac, raw, speed)
    return items, record


def _wait_satellites(page, name, facilities, stan, pid, raw, speed, fac) -> tuple[list, dict]:
    """Czeka aż stocznia skończy satelity — dopiero potem wolno dokładać kopalnie."""
    open_supplies(page)
    fresh = read_supplies(page)
    items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
    record = _store_record(stan, pid, fresh, items, fac, raw, speed)
    logger.info("Autobudowa: %s — czekam na satelity (energia), bez kopalni w międzyczasie", name)
    guard = 0
    while guard < 80:
        control.raise_if_hard_stop()
        now = time.time()
        ship_q = _shipyard_queue(fresh, fac, speed, now)
        busy = [row for row in ship_q if int(row.get("id") or 0) == 212]
        if not busy:
            if not _has_shipyard_sats(fresh):
                break
        ends = [float(row.get("next_end") or 0) for row in busy if float(row.get("next_end") or 0) > now]
        left = (min(ends) - now) if ends else 8
        human_delay(min(20, max(3, left * 0.5)), 1.5)
        fresh = read_supplies(page)
        items = chain_queue(fresh.get("building_running"), fresh.get("building_waiting") or [], facilities, time.time())
        record = _store_record(stan, pid, fresh, items, fac, raw, speed)
        guard += 1
    return items, record


def _has_shipyard_sats(snap: dict) -> bool:
    running = snap.get("shipyard_running")
    if isinstance(running, dict) and int(running.get("id") or 0) == 212:
        return True
    for item in snap.get("shipyard_waiting") or []:
        if int(item.get("id") or 0) == 212:
            return True
    text = (snap.get("shipyard_text") or "").lower()
    return "satelit" in text
