"""
Planeta układa schemat ROI na osi czasu (kolejka budynków ≤5).

Przepływ: zegar 1 s (kupka) → ROI doradza pakiet → planer nanosi drop / mag /
complete → zlecenia (autobuild jako wykonawca).

Czas budowy liczony w chwili startu z robotów/nanitów już gotowych na osi.
Satelity wyrównane do startu powiązanej kopalni (jedna paczka na wizytę).

Stabilność osi: bez execute godzina startu z symulacji jest zamrożona (anchor +
rel). Odświeżenie tylko przelicza odliczanie (start − teraz). Nowy szablon przy
zmianie poziomów / kolejki albo gdy żywa kupka pozwala zacząć ≥30 s wcześniej.

Pełny plan_orders (zegar 1 s × 24 h) tylko przy zmianie fingerprintu albo starcie
≥30 s wcześniej. Cache: RAM + runtime/schedule_cache.json (przeżywa reset).
Stare „licz zawsze”: _ALWAYS_RESIMULATE = True — patrz komentarz przy fladze.
"""

from __future__ import annotations

import copy
import math
import threading
import time
from pathlib import Path
from typing import Any

from backend.bot.game.account.constants import FACILITY_IDS, SUPPLY_IDS
from backend.bot.game.account.build_goals import fingerprint as goals_fingerprint
from backend.bot.game.account.locks import (
    building_blocked_until,
    research_busy_until,
    shipyard_blocked_until,
    shipyard_busy_until,
)
from backend.bot.game.account.model import Planet
from backend.bot.game.account.timeline import (
    _OPEN_HORIZON_S,
    _RES,
    _apply_drop,
    _effective,
    _grow,
    _next_fill_at,
    _planet_drops,
    _point,
    _potential,
    _still_growing,
    plan_axis_pass,
    planned_drop_sig,
)
from backend.bot.game.calc.costs import unit_cost, unit_time_s, upgrade
from backend.bot.game.calc.data import BUILDINGS, RESEARCH, UNITS
from backend.bot.game.account.planner import _nanite_eco_min_m, blocker_for, plan_orders, roi_next_pack
from backend.bot.game.calc.production import energy_production_factor, satellite_energy, storage_upgrade_caps
from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR
from backend.bot.game.calc.roi import scheme_from_planet

_QUEUE_MAX = 5
_SCHEME_LIMIT = 10
# Przerwa ≥ to (s) — do wykrywania grup na osi (info); dryf i tak jedzie całą formacją.
_GAP_SEC = 20 * 60
# Wersja logiki kolejki — zmiana unieważnia cache dryfu (budynki sekwencyjnie).
_SCHED_LOGIC = "build_seq_v36_sats_from_energy_bar"

# --- revert: przeliczanie planu / symulacji ---
# DAWNEJ (do 2026-12): schedule_scheme ZAWSZE wołał plan_orders (zegar 1 s × 24 h)
# na każdej planecie: co tick bota + co 5 s z panelu (/api/account/schedule).
# To blokowało wykresy po resecie. Cache dryfu był tylko w RAM i i tak najpierw
# leciała pełna symulacja.
# Żeby wrócić do tamtego (gdy plan „nie łapie” zmian stanu):
#   _ALWAYS_RESIMULATE = True
# Wtedy znowu: fresh = plan_orders(...) przy każdym request_and_schedule.
# Nie ruszaj _apply_drift / fingerprintu — to ta sama lista powodów do nowego szablonu.
_ALWAYS_RESIMULATE = False
def cache_path() -> Path:
    """schedule_cache.json obok account.json — testy nie piszą do żywego runtime."""
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "schedule_cache.json"


def _account_planet_ids() -> set[str]:
    try:
        from backend.bot.game.account.store import load_account

        live = load_account()
        return {str(pid) for pid in (live.planets or {})}
    except Exception:
        return set()


def _cache_key_planet_id(key: str) -> str:
    text = str(key or "")
    if "|" in text:
        return text.split("|", 1)[0]
    return text

# Cache schematu ROI per planeta — ten sam fingerprint → ta sama lista budynków.
_scheme_cache: dict[str, tuple[str, dict[str, Any]]] = {}
# Plan bez execute: (fingerprint, anchor_now, szablon z rel_start/duration).
# Absolutne start_at = anchor + rel_start — godzina na osi stoi, maleje tylko odliczanie.
_plan_drift: dict[str, tuple[str, float, list[dict[str, Any]]]] = {}
_plan_lock = threading.Lock()
_disk_loaded = False


def _ensure_plan_cache() -> None:
    """Raz na proces: dryf + ROI z dysku (po resecie panelu)."""
    global _disk_loaded
    with _plan_lock:
        if _disk_loaded:
            return
        _disk_loaded = True
        raw = load_file(cache_path())
        if str(raw.get("logic") or "") != _SCHED_LOGIC:
            return
        planets = raw.get("planets")
        if not isinstance(planets, dict):
            return
        known = _account_planet_ids()
        for pid, row in planets.items():
            if not isinstance(row, dict):
                continue
            if known and _cache_key_planet_id(str(pid)) not in known:
                continue
            finger = str(row.get("finger") or "")
            template = row.get("template")
            if not finger or not isinstance(template, list):
                continue
            try:
                anchor = float(row.get("anchor") or 0)
            except (TypeError, ValueError):
                continue
            key = str(pid)
            if "|" not in key:
                key = f"{key}|1"
            _plan_drift[key] = (finger, anchor, [dict(item) for item in template if isinstance(item, dict)])
            scheme = row.get("scheme")
            if isinstance(scheme, dict):
                _scheme_cache[key] = (finger, scheme)


def _persist_plan_cache() -> None:
    """Zapis szablonu — tylko po pełnym plan_orders, nie przy suchym odliczaniu."""
    planets: dict[str, Any] = {}
    known = _account_planet_ids()
    with _plan_lock:
        for pid, (finger, anchor, template) in _plan_drift.items():
            if known and _cache_key_planet_id(str(pid)) not in known:
                continue
            row: dict[str, Any] = {
                "finger": finger,
                "anchor": anchor,
                "template": template,
            }
            hit = _scheme_cache.get(pid)
            if hit and hit[0] == finger:
                row["scheme"] = hit[1]
            planets[pid] = row
    save_file_atomic(cache_path(), {"logic": _SCHED_LOGIC, "planets": planets})


def _paid_slot_free_at(planet: Planet, moment: float, *, ship: bool) -> float:
    """Wolny slot budynku albo stoczni z kolejki gry."""
    free = float(moment)
    if ship:
        for row in getattr(planet, "ship_queue", None) or []:
            end = float(row.get("end") or 0)
            if end > free:
                free = end
        return free
    for i, row in enumerate(planet.build_queue or []):
        paid = planet.row_is_paid(row, i, moment) if hasattr(planet, "row_is_paid") else bool(row.get("paid"))
        if not paid:
            continue
        end = float(row.get("end") or 0)
        if end > free:
            free = end
    return free


def _stock_allows_early_start(
    planet: Planet,
    moment: float,
    hit: tuple[str, float, list[dict[str, Any]]],
) -> bool:
    """Kupka / dolot: pierwszy krok ≥30 s wcześniej niż zamrożona godzina."""
    _finger, anchor, template = hit
    if not template:
        return False
    first = template[0]
    frozen_start = float(anchor) + float(first.get("rel_start") or 0)
    cost = {key: int(first.get(key) or 0) for key in _RES}
    if all(value <= 0 for value in cost.values()):
        return False
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    afford_at, _ = when_afford(
        stock,
        storage,
        _potential(planet),
        cost,
        moment,
        _planet_drops(planet, moment),
    )
    if afford_at is None:
        return False
    ship = str(first.get("kind") or "") == "ship" or int(first.get("item_id") or 0) == 212
    slot = _paid_slot_free_at(planet, moment, ship=ship)
    candidate = max(float(afford_at), float(slot))
    return candidate + 30 < frozen_start


def _plan_cache_key(planet_id: str) -> str:
    """Osobny slot 1. przebiegu (bez planned_arrivals) i 2. (z planned_arrivals)."""
    return f"{planet_id}|{plan_axis_pass()}"


def plan_cache_fingers() -> dict[str, str]:
    """Testy: klucz cache → fingerprint."""
    _ensure_plan_cache()
    with _plan_lock:
        return {key: hit[0] for key, hit in _plan_drift.items()}


def _can_reuse_plan(planet: Planet, finger: str, moment: float) -> bool:
    """True = pomiń plan_orders; szablon z cache. False = pełna symulacja."""
    if _ALWAYS_RESIMULATE:
        return False
    _ensure_plan_cache()
    with _plan_lock:
        hit = _plan_drift.get(_plan_cache_key(str(planet.id)))
    if hit is None or hit[0] != finger:
        return False
    if _stock_allows_early_start(planet, moment, hit):
        return False
    return True


def _materialize_template(
    anchor: float,
    template: list[dict[str, Any]],
    moment: float,
) -> list[dict[str, Any]]:
    """Absolutne start_at = anchor + rel_start (godzina stoi)."""
    orders: list[dict[str, Any]] = []
    for row in template:
        if row.get("rel_start") is None:
            orders.append(dict(row))
            continue
        start_at = float(anchor) + float(row["rel_start"])
        duration = float(row["duration"])
        order = {
            key: value
            for key, value in row.items()
            if key not in (
                "rel_start",
                "duration",
                "start_h",
                "complete_h",
                "rel_idle_from",
                "rel_idle_to",
                "idle_from",
                "idle_to",
            )
        }
        order["start_at"] = start_at
        order["complete_at"] = start_at + duration
        order["seconds"] = int(row.get("seconds") or max(1, round(duration)))
        if row.get("rel_idle_from") is not None and row.get("rel_idle_to") is not None:
            order["idle_from"] = float(anchor) + float(row["rel_idle_from"])
            order["idle_to"] = float(anchor) + float(row["rel_idle_to"])
        orders.append(order)
    return _stamp_relative(orders, moment)


def when_afford(
    stock: dict[str, int],
    storage: dict[str, int],
    potential: dict[str, int],
    cost: dict[str, Any],
    cursor: float,
    drops: list[dict[str, Any]],
) -> tuple[float | None, str | None]:
    """Najwcześniejszy czas ≥ cursor na koszt + surowiec, który najbardziej blokował."""
    need = {key: int(cost.get(key) or 0) for key in _RES}
    # Ułamki: int() na krótkim kroku (dolot / dobicie magazynu) gubił ostatnią sztukę
    # i plan skakał co sekundę, gdy kupka urosła o 1–2.
    sim = {key: float(stock[key]) for key in _RES}
    t = float(cursor)
    pending = [row for row in drops if float(row["at"]) >= cursor - 1e-6]
    short0 = [key for key in _RES if sim[key] < need[key]]
    blocker: str | None = None
    if short0:
        blocker = max(short0, key=lambda key: need[key] - sim[key])

    def _short_blocker(eff_now: dict[str, int]) -> str | None:
        short = [key for key in _RES if sim[key] + 1e-6 < need[key]]
        if not short:
            return blocker
        zero = [key for key in short if int(eff_now.get(key) or 0) <= 0 and int(potential.get(key) or 0) <= 0]
        pool = zero or short
        return max(pool, key=lambda key: need[key] - sim[key])

    for _ in range(50_000):
        if all(sim[key] + 1e-6 >= need[key] for key in _RES):
            return t, blocker if t > cursor + 1e-6 else None

        eff = _effective({key: int(sim[key]) for key in _RES}, storage, potential)
        future = [row for row in pending if row["at"] > t + 1e-6]
        hit: float | None = None
        hit_key: str | None = None
        for key in _RES:
            if sim[key] + 1e-6 >= need[key] or eff[key] <= 0:
                continue
            lack = need[key] - sim[key]
            cand = t + lack / eff[key] * 3600.0
            if hit is None or cand < hit:
                hit = cand
                hit_key = key

        drop_at = future[0]["at"] if future else None
        if hit is None and drop_at is None:
            return None, _short_blocker(eff)
        if hit is None:
            next_t = drop_at
        elif drop_at is None:
            next_t = hit
            if hit_key:
                blocker = hit_key
        else:
            next_t = min(hit, drop_at)
            if hit is not None and next_t == hit and hit_key:
                blocker = hit_key
        if next_t is None or next_t <= t + 1e-9:
            return None, _short_blocker(eff)

        step = next_t - t
        for key in _RES:
            if eff[key] <= 0 or step <= 0:
                continue
            cap = float(storage.get(key) or 0)
            grown = sim[key] + eff[key] * step / 3600.0
            sim[key] = min(cap, grown) if cap > 0 else grown
        t = next_t
        landed = [row for row in pending if abs(row["at"] - t) <= 0.51]
        for row in landed:
            _apply_drop(sim, row)
        if landed:
            pending = [row for row in pending if abs(row["at"] - t) > 0.51]

    return None, blocker


def _levels_from_planet(planet: Planet) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in planet.buildings.items():
        try:
            out[int(key)] = int(value or 0)
        except (TypeError, ValueError):
            continue
    return out


def _rates(planet: Planet, levels: dict[int, int], sats: int) -> tuple[dict[str, int], dict[str, int]]:
    """Wzór eko + storage dla wirtualnych poziomów (po complete kopalni linia idzie stromiej)."""
    saved_buildings = dict(planet.buildings)
    saved_ships = dict(planet.ships)
    planet.buildings._mute = True
    try:
        planet.buildings.clear()
        for key, value in levels.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = {**saved_ships, "212": int(sats)}
        planet.buildings._mute = False
        planet.recalc()
        pot = {
            "metal": int((planet.hourly or {}).get("metal") or 0),
            "crystal": int((planet.hourly or {}).get("crystal") or 0),
            "deuterium": int((planet.hourly or {}).get("deuterium") or 0),
        }
        storage = planet.storage_caps(levels, real_levels=saved_buildings)
    finally:
        planet.buildings._mute = True
        planet.buildings.clear()
        for key, value in saved_buildings.items():
            planet.buildings[str(key)] = int(value)
        planet.ships = saved_ships
        planet.buildings._mute = False
        planet.recalc()
    return pot, storage


def _paid_queue_rows(planet: Planet, moment: float) -> list[dict[str, Any]]:
    """Aktywne opłacone budowy z gry (end jeszcze w przyszłości)."""
    out: list[dict[str, Any]] = []
    for i, row in enumerate(planet.build_queue or []):
        paid = planet.row_is_paid(row, i, moment) if hasattr(planet, "row_is_paid") else bool(row.get("paid"))
        if not paid:
            continue
        end = float(row.get("end") or 0)
        if end <= moment:
            continue
        item = dict(row)
        item["paid"] = True
        out.append(item)
    return out


def _unpaid_queue_rows(planet: Planet, now: float | None = None) -> list[dict[str, Any]]:
    """Planowane sloty 2–5 (bez kosztu w grze)."""
    moment = time.time() if now is None else float(now)
    out: list[dict[str, Any]] = []
    for i, row in enumerate(planet.build_queue or []):
        paid = planet.row_is_paid(row, i, moment) if hasattr(planet, "row_is_paid") else bool(row.get("paid"))
        if paid:
            continue
        out.append(dict(row))
    return out


def _strip_steps_matching_queue(
    steps: list[dict[str, Any]],
    queue_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Wyrzuć z ROI kroki już w kolejce (ten sam id + to_level).
    Razem z poprzedzającymi satelitami energii pod tę kopalnię — inaczej
    sieroty ×N doklejają się do następnej budowy.
    """
    blocked = {
        (int(row.get("id") or 0), int(row.get("to") or 0))
        for row in queue_rows
        if int(row.get("id") or 0) and int(row.get("to") or 0)
    }
    if not blocked:
        return steps
    skip: set[int] = set()
    for i, step in enumerate(steps):
        kind = str(step.get("kind") or "building")
        if kind == "ship":
            continue
        key = (int(step.get("item_id") or 0), int(step.get("to_level") or 0))
        if key not in blocked:
            continue
        skip.add(i)
        j = i - 1
        while j >= 0 and j not in skip:
            prev = steps[j]
            if str(prev.get("kind") or "") != "ship" or int(prev.get("item_id") or 0) != 212:
                break
            skip.add(j)
            j -= 1
    return [step for i, step in enumerate(steps) if i not in skip]


def _unpaid_as_scheme_steps(planet: Planet, unpaid: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Sloty 2–5 z obiektu planety — koszt przy starcie, poziomy po kolei."""
    del unpaid
    steps = []
    for step in planet.unpaid_build_steps():
        row = dict(step)
        item_id = int(row.get("item_id") or 0)
        if not row.get("name") and item_id in BUILDINGS:
            row["name"] = str(BUILDINGS[item_id][1])
        steps.append(row)
    return steps


def _scheme_fingerprint(planet: Planet, limit: int, now: float | None = None) -> str:
    """Klucz stabilności: poziomy + parametry wzoru (bez kupki surowców)."""
    levels = sorted((int(k), int(v or 0)) for k, v in planet.buildings.items())
    account = planet.account
    moment = time.time() if now is None else float(now)
    paid = sorted(
        (int(r.get("id") or 0), int(r.get("to") or 0), int(float(r.get("end") or 0)))
        for i, r in enumerate(planet.build_queue or [])
        if (planet.row_is_paid(r, i, moment) if hasattr(planet, "row_is_paid") else r.get("paid"))
    )
    unpaid = sorted(
        (int(r.get("id") or 0), int(r.get("to") or 0))
        for i, r in enumerate(planet.build_queue or [])
        if not (planet.row_is_paid(r, i, moment) if hasattr(planet, "row_is_paid") else r.get("paid"))
    )
    return "|".join(
        [
            str(levels),
            str(int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)),
            str(int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0),
            str(int(planet.ships.get("217") or 0)),
            str(float(account.economy_speed)),
            str(int(planet.temperature_max or 0)),
            str(int(planet.position)),
            str(account.research(122)),
            str(account.research(113)),
            str(account.research(108)),
            str(_nanite_eco_min_m()),
            str(account.officer("geologist")),
            str(account.commanding_staff),
            str(account.player_class),
            str(account.officer("engineer")),
            str(account.alliance_trader),
            str(int(limit)),
            str(paid),
            str(unpaid),
            goals_fingerprint(planet),
            planned_drop_sig(str(planet.id)),
            str(int(research_busy_until(account, moment))),
            str(int(shipyard_busy_until(planet, moment))),
            str(int(shipyard_blocked_until(planet, moment)[0])),
            str(int(_hub_fed_flag(planet))),
            str(getattr(planet, "lf_race", "") or ""),
            str(getattr(planet, "lf_target_tier", "") or ""),
            str(int(bool(getattr(planet, "lf_caps_override", False)))),
            str(sorted((str(k), int(v or 0)) for k, v in (planet.lf_buildings or {}).items())),
            str(int(planet.lf_target_housing)),
            str(int(planet.lf_target_lab)),
            str(int(planet.lf_target_t2)),
            str(int(getattr(planet, "lf_population", 0) or 0)),
            str(list(getattr(planet, "lf_goals", None) or [])),
            str(getattr(planet, "lf_building_queue", None)),
            str(getattr(planet, "lf_research_queue", None)),
            str(int(getattr(planet, "lf_auto_research_target", 0) or 0)),
            str(
                sorted(
                    (
                        str(slot),
                        int((row or {}).get("tech_id") or 0),
                        int((row or {}).get("level") or 0),
                        str((row or {}).get("state") or ""),
                    )
                    for slot, row in (getattr(planet, "lf_technologies", None) or {}).items()
                    if isinstance(row, dict)
                )
            ),
            _SCHED_LOGIC,
        ]
    )


def _hub_fed_flag(planet: Planet, hub_fed: bool | None = None) -> bool:
    """Dosył z huba: z argumentu albo z ustawień konta."""
    if hub_fed is not None:
        return bool(hub_fed)
    from backend.bot.game.account.hub_resolve import planet_hub_fed

    return planet_hub_fed(planet)


def _cached_scheme(planet: Planet, limit: int, now: float | None = None) -> dict[str, Any]:
    """Cache ROI bez magazynów — mag dokłada planer (zegar)."""
    _ensure_plan_cache()
    key = _plan_cache_key(str(planet.id))
    finger = _scheme_fingerprint(planet, limit, now=now)
    with _plan_lock:
        hit = _scheme_cache.get(key)
        if hit and hit[0] == finger:
            return hit[1]
    bare = scheme_from_planet(planet, limit=limit, enrich_storage=False)
    with _plan_lock:
        _scheme_cache[key] = (finger, bare)
    return bare


def _order_key(order: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(order.get("item_id") or 0),
        int(order.get("to_level") or 0),
        int(order.get("quantity") or 1),
        str(order.get("kind") or "building"),
    )


def _first_gap_index(orders: list[dict[str, Any]], moment: float) -> int | None:
    """Indeks pierwszej budowy po dłuższej przerwie (czekanie na surowce / lukę w czasie)."""
    if not orders:
        return None
    for i, order in enumerate(orders):
        if order.get("start_at") is None:
            continue
        start = float(order["start_at"])
        if i == 0:
            wait = start - moment
        else:
            prev = orders[i - 1]
            if prev.get("start_at") is None or prev.get("complete_at") is None:
                wait = start - moment
            else:
                # luka względem końca poprzedniej albo jej startu (równoległa kolejka)
                wait = start - max(float(prev["complete_at"]), float(prev["start_at"]))
                if wait < 0:
                    wait = start - float(prev["start_at"])
        if wait >= _GAP_SEC:
            return i
    return None


def _stamp_relative(orders: list[dict[str, Any]], moment: float) -> list[dict[str, Any]]:
    out = []
    for order in orders:
        row = dict(order)
        if row.get("start_at") is None or row.get("complete_at") is None:
            out.append(row)
            continue
        row["start_h"] = round((float(row["start_at"]) - moment) / 3600.0, 6)
        row["complete_h"] = round((float(row["complete_at"]) - moment) / 3600.0, 6)
        out.append(row)
    return out


def _template_from_fresh(fresh: list[dict[str, Any]], anchor: float) -> list[dict[str, Any]]:
    """Zapisz odstępy względem chwili pierwszego wyliczenia (bez kupki przy odświeżeniu)."""
    out = []
    for order in fresh:
        if order.get("start_at") is None or order.get("complete_at") is None:
            continue
        start = float(order["start_at"])
        complete = float(order["complete_at"])
        row = dict(order)
        row["rel_start"] = start - anchor
        row["duration"] = max(1.0, complete - start)
        if order.get("idle_from") is not None and order.get("idle_to") is not None:
            row["rel_idle_from"] = float(order["idle_from"]) - anchor
            row["rel_idle_to"] = float(order["idle_to"]) - anchor
        out.append(row)
    return out


def _apply_drift(
    planet_id: str,
    finger: str,
    moment: float,
    fresh: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """
    Bez execute: godzina startu z pierwszej symulacji stoi (anchor + rel_start).

    Odświeżenie tylko aktualizuje start_h = (start − teraz) — odliczanie maleje.
    Zmiana poziomów / kolejki → nowy szablon. Żywa kupka ≥30 s wcześniej → reset.
    """
    fresh_keys = [_order_key(o) for o in fresh]
    with _plan_lock:
        hit = _plan_drift.get(planet_id)
        if hit is None or hit[0] != finger:
            _plan_drift[planet_id] = (finger, moment, _template_from_fresh(fresh, moment))
            return _stamp_relative(fresh, moment)

        _finger, anchor, template = hit
        template_keys = [_order_key(o) for o in template]
        # Inna sekwencja (inne budynki) → nowy szablon.
        # STOP uciął ogon przy tym samym prefixie — zostaw dłuższy zamrożony plan
        # (inaczej lista miga co 5 s STOP ↔ M20).
        if template_keys != fresh_keys:
            fresh_is_prefix = (
                len(fresh_keys) < len(template_keys)
                and template_keys[: len(fresh_keys)] == fresh_keys
            )
            if not fresh_is_prefix:
                _plan_drift[planet_id] = (finger, moment, _template_from_fresh(fresh, moment))
                return _stamp_relative(fresh, moment)

        # Kupka skoczyła (pasek) — świeży plan startuje wcześniej niż zamrożona godzina.
        if fresh and template:
            fresh_start = float(fresh[0].get("start_at") or moment)
            frozen_start = float(anchor) + float(template[0].get("rel_start") or 0)
            if fresh_start + 30 < frozen_start:
                _plan_drift[planet_id] = (finger, moment, _template_from_fresh(fresh, moment))
                return _stamp_relative(fresh, moment)

    return _materialize_template(anchor, template, moment)


def _advance(
    moment: float,
    t0: float,
    t1: float,
    stock: dict[str, int],
    storage: dict[str, int],
    potential: dict[str, int],
    drops: list[dict[str, Any]],
    active: list[dict[str, Any]],
    levels: dict[int, int],
    sats: int,
    planet: Planet,
    points: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[float, dict[str, int], dict[str, int], int, list[dict[str, Any]]]:
    """Przesuń symulację z t0 do t1 (produkcja, floty, complete)."""
    t = t0
    guard = 0
    while t < t1 - 1e-9:
        guard += 1
        if guard > 20000:
            # Bezpiecznik: oś nie może dopisywać punktów w nieskończoność.
            _grow(stock, storage, _effective(stock, storage, potential), t1 - t)
            t = t1
            points.append(_point(moment, t, stock, storage, potential, _effective(stock, storage, potential)))
            break
        eff = _effective(stock, storage, potential)
        future_drop = min((row["at"] for row in drops if row["at"] > t + 1e-6), default=None)
        future_done = min((row["complete_at"] for row in active if row["complete_at"] > t + 1e-6), default=None)
        fill_at = _next_fill_at(t, stock, storage, eff)

        next_t = t1
        for cand in (future_drop, future_done, fill_at):
            if cand is not None and t < cand < next_t:
                next_t = cand
        if next_t <= t + 1e-9:
            break

        _grow(stock, storage, eff, next_t - t)
        t = next_t
        points.append(_point(moment, t, stock, storage, potential, _effective(stock, storage, potential)))

        for row in drops:
            if row.get("_used"):
                continue
            if abs(row["at"] - t) > 0.51:
                continue
            row["_used"] = True
            _apply_drop(stock, row)
            events.append({
                "t": t,
                "h": round((t - moment) / 3600.0, 6),
                "kind": "fleet",
                "metal": row["metal"],
                "crystal": row["crystal"],
                "deuterium": row["deuterium"],
                "label": row.get("label") or "Flota",
            })
            points.append(
                _point(moment, t + 0.001, stock, storage, potential, _effective(stock, storage, potential))
            )

        finished = [row for row in active if row["complete_at"] <= t + 1e-6]
        if finished:
            still = [row for row in active if row["complete_at"] > t + 1e-6]
            for row in finished:
                if row["kind"] == "ship":
                    sats += int(row.get("quantity") or 1)
                else:
                    levels[int(row["item_id"])] = int(row["to_level"])
                events.append({
                    "t": row["complete_at"],
                    "h": round((row["complete_at"] - moment) / 3600.0, 6),
                    "kind": "build_complete",
                    "item_id": row["item_id"],
                    "label": f"done {row['item_id']}",
                })
            active = still
            potential, storage = _rates(planet, levels, sats)
            points.append(
                _point(moment, t + 0.002, stock, storage, potential, _effective(stock, storage, potential))
            )

    return t, potential, storage, sats, active


def _simulate_orders(
    planet: Planet,
    moment: float,
    orders: list[dict[str, Any]],
    lf_buildings: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Narysuj oś dla gotowej listy zleceń (czasy absolutne już ustalone)."""
    levels = _levels_from_planet(planet)
    sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    potential = _potential(planet)
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    drops = _planet_drops(planet, moment)
    for row in drops:
        row["_used"] = False

    # Tylko opłacony slot z gry — bez drugiego zdejmowania kosztu.
    active: list[dict[str, Any]] = []
    for row in _paid_queue_rows(planet, moment):
        active.append({
            "item_id": int(row["id"]),
            "kind": "building",
            "to_level": int(row["to"]),
            "quantity": 1,
            "start_at": float(row.get("start") or moment),
            "complete_at": float(row["end"]),
            "paid": True,
        })

    events: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    cursor = moment
    points.append(_point(moment, cursor, stock, storage, potential, _effective(stock, storage, potential)))

    # posortuj starty; drop w start_at (paczka w tej samej chwili = jeden skok na osi)
    paint = list(orders)
    for row in lf_buildings or []:
        item = dict(row)
        item["_lf_paint"] = True
        paint.append(item)
    paint = [row for row in paint if row.get("start_at") is not None]
    pending = sorted(paint, key=lambda o: float(o["start_at"]))
    idx = 0
    while idx < len(pending):
        order0 = pending[idx]
        start_at = float(order0["start_at"])
        if start_at < moment - 1e-6:
            start_at = moment
        # Paczka z tym samym startem — etykieta przerwy z kupki PRZED dolotem do startu.
        look = idx
        peek: list[dict[str, Any]] = []
        while look < len(pending):
            nxt = pending[look]
            nxt_start = float(nxt["start_at"])
            if nxt_start < moment - 1e-6:
                nxt_start = moment
            if abs(nxt_start - start_at) > 0.51:
                break
            peek.append(nxt)
            look += 1
        if start_at > cursor + 30 and peek:
            need = {key: 0 for key in _RES}
            for row in peek:
                for key in _RES:
                    need[key] += int(row.get(key) or 0)
            wait_res = blocker_for(stock, potential, need)
            if wait_res:
                for row in peek:
                    if not row.get("wait_for"):
                        row["wait_for"] = wait_res
        if start_at > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, start_at, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )
        elif not points or abs(float(points[-1]["t"]) - start_at) > 0.5:
            # jesteśmy w start_at bez punktu „przed” — dopisz stan przed dropem
            points.append(
                _point(moment, start_at, stock, storage, potential, _effective(stock, storage, potential))
            )

        # wszystkie zlecenia z tym samym startem → jeden drop, jedna pionowa kreska
        batch: list[dict[str, Any]] = []
        while idx < len(pending):
            nxt = pending[idx]
            nxt_start = float(nxt["start_at"])
            if nxt_start < moment - 1e-6:
                nxt_start = moment
            if abs(nxt_start - start_at) > 0.51:
                break
            batch.append(nxt)
            idx += 1

        for order in batch:
            cost = {
                "metal": int(order["metal"]),
                "crystal": int(order["crystal"]),
                "deuterium": int(order["deuterium"]),
            }
            for key in _RES:
                stock[key] = max(0, int(stock[key]) - cost[key])
            complete_at = float(order["complete_at"])
            if complete_at < start_at:
                complete_at = start_at + max(1, int(order.get("seconds") or 1))
            if order.get("_lf_paint") or str(order.get("kind") or "") == "lf_building":
                enriched = dict(order)
                enriched["name"] = str(order.get("name") or "")
                enriched["label"] = str(order.get("label") or enriched["name"] or "FŻ")
                event_kind = "lf_build_start"
            else:
                enriched = _enrich_order({
                    **order,
                    "start_at": start_at,
                    "complete_at": complete_at,
                })
                event_kind = "build_start"
            events.append({
                "t": start_at,
                "h": round((start_at - moment) / 3600.0, 6),
                "kind": event_kind,
                "item_id": int(enriched.get("item_id") or enriched.get("tech_id") or 0),
                "to_level": int(enriched.get("to_level") or 0),
                "quantity": int(enriched.get("quantity") or 1),
                "name": enriched["name"],
                "label": enriched["label"],
                "seconds": int(enriched.get("seconds") or 0),
                "complete_at": complete_at,
                "complete_h": round((complete_at - moment) / 3600.0, 6),
                "metal": int(order["metal"]),
                "crystal": int(order["crystal"]),
                "deuterium": int(order["deuterium"]),
                "cost_metal": int(order["metal"]),
                "cost_crystal": int(order["crystal"]),
                "cost_deuterium": int(order["deuterium"]),
            })
            if not (order.get("_lf_paint") or str(order.get("kind") or "") == "lf_building"):
                active.append({
                    "item_id": int(order.get("item_id") or 0),
                    "kind": order.get("kind") or "building",
                    "to_level": int(order.get("to_level") or 0),
                    "quantity": int(order.get("quantity") or 1),
                    "start_at": start_at,
                    "complete_at": complete_at,
                })

        # po dropie: jeden punkt (+1 ms) = pionowy skok; bez duplikatu w tej samej chwili
        points.append(
            _point(
                moment,
                start_at + 0.001,
                stock,
                storage,
                potential,
                _effective(stock, storage, potential),
            )
        )
        cursor = start_at

    end_src = [
        o
        for o in list(orders) + list(lf_buildings or [])
        if o.get("complete_at") is not None
    ]
    if end_src:
        end_t = max(float(o["complete_at"]) for o in end_src)
        if end_t > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, end_t, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )

    # Po kolejce: każdy surowiec do swojego capu. Bez znanego sufitu — do 24 h.
    eff = _effective(stock, storage, potential)
    horizon = moment + _OPEN_HORIZON_S
    guard = 0
    while _still_growing(stock, storage, eff) and cursor < horizon - 1e-6 and guard < 5000:
        guard += 1
        eff = _effective(stock, storage, potential)
        fill_at = _next_fill_at(cursor, stock, storage, eff)
        future_drop = min(
            (row["at"] for row in drops if not row.get("_used") and row["at"] > cursor + 1e-6),
            default=None,
        )
        if fill_at is None and future_drop is None:
            next_t = horizon
        elif fill_at is None:
            next_t = future_drop
        elif future_drop is None:
            next_t = fill_at
        else:
            next_t = min(fill_at, future_drop)
        if next_t is None or next_t <= cursor + 1e-9:
            break
        if next_t > horizon:
            next_t = horizon
        cursor, potential, storage, sats, active = _advance(
            moment, cursor, next_t, stock, storage, potential, drops,
            active, levels, sats, planet, points, events,
        )
        eff = _effective(stock, storage, potential)

    # ujednolić h + nazwy na orders
    out_orders = []
    for order in orders:
        row = _enrich_order(order)
        if row.get("start_at") is None:
            out_orders.append(row)
            continue
        row["start_h"] = round((float(row["start_at"]) - moment) / 3600.0, 6)
        row["complete_h"] = round((float(row["complete_at"]) - moment) / 3600.0, 6)
        out_orders.append(row)

    return {
        "orders": out_orders,
        "points": points,
        "events": events,
        "levels_after": levels,
        "sats_after": sats,
        "stock_after": stock,
        "storage": storage,
        "hourly": potential,
        "effective": _effective(stock, storage, potential),
    }


def _step_duration(
    step: dict[str, Any],
    levels: dict[int, int],
    *,
    speed: float,
) -> int:
    """Czas kroku z robotów/nanitów (i stoczni) aktualnych w chwili startu."""
    kind = str(step.get("kind") or "building")
    item_id = int(step.get("item_id") or 0)
    robotics = int(levels.get(14, 0))
    nanite = int(levels.get(15, 0))
    if kind == "ship" or item_id in UNITS:
        qty = max(1, int(step.get("quantity") or 1))
        return max(
            1,
            int(
                unit_time_s(
                    item_id,
                    qty,
                    shipyard=int(levels.get(21, 0)),
                    nanite=nanite,
                    speed=float(speed) or 1.0,
                )
            ),
        )
    from_level = int(step.get("from_level") or levels.get(item_id, 0))
    to_level = int(step.get("to_level") or from_level + 1)
    if to_level <= from_level:
        to_level = from_level + 1
    info = upgrade(
        item_id,
        from_level,
        to_level,
        robotics=robotics,
        nanite=nanite,
        speed=float(speed) or 1.0,
    )
    return max(1, int(info["seconds"]))


def _is_sat_order(row: dict[str, Any]) -> bool:
    return str(row.get("kind") or "") == "ship" and int(row.get("item_id") or 0) == 212


def _is_mine_order(row: dict[str, Any]) -> bool:
    if str(row.get("kind") or "building") == "ship":
        return False
    return int(row.get("item_id") or 0) in (1, 2, 3)


def _sat_pack_from(rows: list[dict[str, Any]], levels: dict[int, int], *, speed: float) -> dict[str, Any]:
    """Jedna paczka satelit z kilku kroków ROI (×3 + ×2 → ×5)."""
    qty = sum(max(1, int(row.get("quantity") or 1)) for row in rows)
    qty = max(1, qty)
    shipyard = int(levels.get(21, 0))
    nanite = int(levels.get(15, 0))
    cost = unit_cost(212, qty)
    out = dict(rows[0])
    out["item_id"] = 212
    out["kind"] = "ship"
    out["quantity"] = qty
    out["metal"] = int(cost["metal"])
    out["crystal"] = int(cost["crystal"])
    out["deuterium"] = int(cost["deuterium"])
    out["seconds"] = max(
        1,
        int(unit_time_s(212, qty, shipyard=shipyard, nanite=nanite, speed=float(speed) or 1.0)),
    )
    return out


def _coalesce_sat_steps(
    steps: list[dict[str, Any]],
    levels: dict[int, int],
    *,
    speed: float,
) -> list[dict[str, Any]]:
    """
    Satelity pod jedną kopalnię = jedna paczka.
    ROI bywa: ×3, kopalnia, ×2 → ×5 + kopalnia (jedna wizyta w stoczni).
    """
    out: list[dict[str, Any]] = []
    i = 0
    n = len(steps)
    while i < n:
        row = steps[i]
        if not _is_sat_order(row):
            out.append(row)
            i += 1
            continue
        sats = []
        while i < n and _is_sat_order(steps[i]):
            sats.append(steps[i])
            i += 1
        mine = None
        if i < n and _is_mine_order(steps[i]):
            mine = steps[i]
            i += 1
            while i < n and _is_sat_order(steps[i]):
                sats.append(steps[i])
                i += 1
        out.append(_sat_pack_from(sats, levels, speed=speed))
        if mine is not None:
            out.append(mine)
    return out


def _align_sats_with_mines(orders: list[dict[str, Any]]) -> None:
    """
    Start paczki satelit = start powiązanej kopalni.
    Na liście satelity idą zaraz po kopalni — żeby przerwa (czekanie na surowce)
    była przed kopalnią, a nie między satelitami a budynkiem.
    """
    i = 0
    while i < len(orders):
        row = orders[i]
        if str(row.get("kind") or "") != "ship" or int(row.get("item_id") or 0) != 212:
            i += 1
            continue
        j = i
        while j < len(orders) and str(orders[j].get("kind") or "") == "ship":
            j += 1
        k = j
        mine_idx = None
        while k < len(orders):
            nxt = orders[k]
            if str(nxt.get("kind") or "") == "ship":
                break
            tid = int(nxt.get("item_id") or 0)
            if tid in (1, 2, 3):
                mine_idx = k
                break
            # Magazyn / słońce między satami a kopalnią — nie wiąż.
            break
        if mine_idx is None:
            i = j
            continue

        mine = orders[mine_idx]
        mine_start = float(mine["start_at"])
        sat_block = orders[i:j]
        for sat in sat_block:
            dur = max(1, int(sat.get("seconds") or 1))
            sat["start_at"] = mine_start
            sat["complete_at"] = mine_start + dur
            # Bez własnej przerwy — lukę pokazuje wiersz kopalni.
            sat["idle_from"] = mine_start
            sat["idle_to"] = mine_start
            sat["wait_for"] = None

        del orders[i:j]
        mine_idx -= len(sat_block)
        for offset, sat in enumerate(sat_block):
            orders.insert(mine_idx + 1 + offset, sat)
        i = mine_idx + 1 + len(sat_block)

    # Sieroty ×2 zaraz po kopalni (bez następnej kopalni) — ten sam start, potem merge.
    i = 0
    while i < len(orders):
        row = orders[i]
        if not _is_mine_order(row):
            i += 1
            continue
        mine_start = float(row["start_at"])
        j = i + 1
        while j < len(orders) and _is_sat_order(orders[j]):
            sat = orders[j]
            dur = max(1, int(sat.get("seconds") or 1))
            sat["start_at"] = mine_start
            sat["complete_at"] = mine_start + dur
            sat["idle_from"] = mine_start
            sat["idle_to"] = mine_start
            sat["wait_for"] = None
            j += 1
        i = j

    _merge_same_start_sats(orders)


def _merge_same_start_sats(orders: list[dict[str, Any]]) -> None:
    """Jedna wizyta / jeden start → jedna paczka satelit (×3 + ×1 → ×4)."""
    i = 0
    while i < len(orders):
        row = orders[i]
        if str(row.get("kind") or "") != "ship" or int(row.get("item_id") or 0) != 212:
            i += 1
            continue
        start = float(row.get("start_at") or 0)
        j = i + 1
        while j < len(orders):
            nxt = orders[j]
            if str(nxt.get("kind") or "") != "ship" or int(nxt.get("item_id") or 0) != 212:
                break
            if abs(float(nxt.get("start_at") or 0) - start) > 2.0:
                break
            j += 1
        if j <= i + 1:
            i = j
            continue
        total_qty = 0
        metal = crystal = deuterium = 0
        for t in range(i, j):
            total_qty += max(0, int(orders[t].get("quantity") or 0))
            metal += int(orders[t].get("metal") or 0)
            crystal += int(orders[t].get("crystal") or 0)
            deuterium += int(orders[t].get("deuterium") or 0)
        first = orders[i]
        first["quantity"] = total_qty
        first["metal"] = metal
        first["crystal"] = crystal
        first["deuterium"] = deuterium
        # Czas ≈ suma (stocznia sekwencyjna) albo max — bierzemy sumę sekund.
        total_sec = sum(max(1, int(orders[t].get("seconds") or 1)) for t in range(i, j))
        first["seconds"] = total_sec
        first["complete_at"] = float(first["start_at"]) + total_sec
        del orders[i + 1 : j]
        i += 1


def _schedule_fresh(
    planet: Planet,
    scheme: dict[str, Any],
    moment: float,
) -> list[dict[str, Any]]:
    """Jednorazowa symulacja czasów startu (bez locka) — tylko lista orders."""
    levels = _levels_from_planet(planet)
    sats = int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0)
    speed = float(planet.account.economy_speed) or 1.0
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    potential = _potential(planet)
    storage = {
        "metal": int(planet.storage.get("metal") or 0),
        "crystal": int(planet.storage.get("crystal") or 0),
        "deuterium": int(planet.storage.get("deuterium") or 0),
    }
    drops = _planet_drops(planet, moment)
    for row in drops:
        row["_used"] = False

    paid_rows = _paid_queue_rows(planet, moment)
    unpaid_rows = _unpaid_queue_rows(planet, moment)

    # Tylko opłacony slot z gry — kupka już po minusie w pasku.
    active: list[dict[str, Any]] = []
    for row in paid_rows:
        active.append({
            "item_id": int(row["id"]),
            "kind": "building",
            "to_level": int(row["to"]),
            "quantity": 1,
            "start_at": float(row.get("start") or moment),
            "complete_at": float(row["end"]),
            "paid": True,
        })

    ship_free_at = moment
    energy_ready_at = moment
    for row in getattr(planet, "ship_queue", None) or []:
        item_id = int(row.get("id") or 0)
        qty = max(1, int(row.get("quantity") or 1))
        end = float(row.get("end") or 0)
        start = float(row.get("start") or moment)
        if not item_id or end <= moment:
            continue
        active.append({
            "item_id": item_id,
            "kind": "ship",
            "to_level": 0,
            "quantity": qty,
            "start_at": start,
            "complete_at": end,
            "paid": True,
        })
        ship_free_at = max(ship_free_at, end)
        if item_id == 212:
            energy_ready_at = max(energy_ready_at, end)

    # ROI bez kroków już w kolejce; plan unpaid płaci przy starcie (prefix).
    scheme_steps = _strip_steps_matching_queue(
        [dict(step) for step in (scheme.get("steps") or [])],
        paid_rows + unpaid_rows,
    )
    plan_steps = _unpaid_as_scheme_steps(planet, unpaid_rows)
    pending = _coalesce_sat_steps(plan_steps + scheme_steps, levels, speed=speed)
    orders: list[dict[str, Any]] = []
    points: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    cursor = moment
    # Budynki: 1 naraz (kolejka gry jest sekwencyjna). Satelity = stocznia, mogą równolegle.
    building_free_at = moment
    for row in active:
        if row.get("kind") == "building":
            building_free_at = max(building_free_at, float(row["complete_at"]))
    guard = 0
    stop: dict[str, Any] | None = None

    while pending and guard < 300:
        guard += 1
        active = [row for row in active if row["complete_at"] > cursor + 1e-6]

        step = pending[0]
        kind = step.get("kind") or "building"
        item_id = int(step["item_id"])
        cost = {
            "metal": int(step["metal"]),
            "crystal": int(step["crystal"]),
            "deuterium": int(step["deuterium"]),
        }

        earliest = cursor
        if kind == "ship":
            earliest = max(earliest, ship_free_at)
            yard_until, _yard_why = shipyard_blocked_until(planet, earliest)
            earliest = max(earliest, yard_until)
            for row in active:
                if str(row.get("kind") or "") == "building" and int(row.get("item_id") or 0) in (15, 21):
                    earliest = max(earliest, float(row.get("complete_at") or 0))
        else:
            # następny budynek dopiero po zakończeniu poprzedniego
            earliest = max(earliest, building_free_at)
            lock_until, _lock_why = building_blocked_until(
                planet.account, planet, item_id, earliest
            )
            if lock_until >= 10**12:
                stop = _plan_stop(step, stock, potential, cost, "stocznia")
                break
            earliest = max(earliest, lock_until)
            if item_id in (15, 21):
                earliest = max(earliest, ship_free_at)
            if item_id == 31:
                earliest = max(earliest, research_busy_until(planet.account, earliest))
        # Kopalnia nie czeka na start satelit — start razem (align po pętli).
        # ten sam budynek: kolejny poziom po complete (także gdy w active z gry)
        same = [
            row
            for row in active
            if int(row["item_id"]) == item_id and row.get("kind") == kind
        ]
        if same:
            earliest = max(earliest, max(float(row["complete_at"]) for row in same))

        # Mag / kopalnia w active: najpierw dowieź complete (nowy cap, kupka),
        # dopiero potem pytaj czy stać na TEN slot — inaczej STOP przy starym capie.
        if earliest > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, earliest, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )

        afford_at, wait_for = when_afford(stock, storage, potential, cost, cursor, drops)
        if afford_at is None:
            # Paczka satów za duża przy 0 prod. jednego surowca → zejdź do tego, na co stać z kupki.
            shrunk = _shrink_ship_to_stock(
                step,
                stock,
                potential,
                levels,
                speed=speed,
            )
            if shrunk is not None:
                pending[0] = shrunk
                continue
            stop = _plan_stop(step, stock, potential, cost, wait_for)
            break

        start_at = max(cursor, afford_at)
        if start_at > cursor + 1e-9:
            cursor, potential, storage, sats, active = _advance(
                moment, cursor, start_at, stock, storage, potential, drops,
                active, levels, sats, planet, points, events,
            )
            if any(stock[key] < cost[key] for key in _RES):
                # _grow ucina ułamek i zostaje brak 1 sztuki na czasie wyliczonym pod koszt.
                for key in _RES:
                    if stock[key] >= cost[key]:
                        continue
                    cap = int(storage.get(key) or 0)
                    if stock[key] >= cost[key] - 1 and (cap <= 0 or cost[key] <= cap):
                        stock[key] = cost[key]
                if any(stock[key] < cost[key] for key in _RES):
                    continue

        # Czas z fabryk gotowych przed tym startem (po _advance).
        duration = _step_duration(step, levels, speed=speed)

        for key in _RES:
            stock[key] = int(stock[key]) - cost[key]
        complete_at = start_at + duration
        to_level = int(step.get("to_level") or 0)
        why = str(step.get("why") or "")
        order = {
            "item_id": item_id,
            "kind": kind,
            "from_level": int(step.get("from_level") or 0),
            "to_level": to_level,
            "quantity": int(step.get("quantity") or 1),
            "metal": cost["metal"],
            "crystal": cost["crystal"],
            "deuterium": cost["deuterium"],
            "seconds": duration,
            "start_at": start_at,
            "complete_at": complete_at,
            "start_h": round((start_at - moment) / 3600.0, 6),
            "complete_h": round((complete_at - moment) / 3600.0, 6),
            "why": why,
            # Już w kolejce gry (slot bez timera) — oś tak, lista planu nie.
            "queued": why == "queue_plan",
            # przerwa przed startem: slot wolny (przed _advance) → start
            "idle_from": float(earliest),
            "idle_to": float(start_at),
            "wait_for": wait_for if start_at > earliest + 30 else None,
        }
        caps = storage_upgrade_caps(item_id, int(order["from_level"]), to_level)
        if caps:
            order.update(caps)
        orders.append(order)
        active.append({
            "item_id": item_id,
            "kind": kind,
            "to_level": to_level,
            "quantity": int(step.get("quantity") or 1),
            "start_at": start_at,
            "complete_at": complete_at,
        })
        if kind == "ship" or item_id == 4:
            energy_ready_at = max(energy_ready_at, complete_at)
        if kind == "ship":
            ship_free_at = complete_at
        else:
            building_free_at = complete_at
        pending.pop(0)
        cursor = start_at

    _align_sats_with_mines(orders)
    return orders, stop


_RES_PL = {"metal": "metalu", "crystal": "kryształu", "deuterium": "deuteru"}


def _shrink_ship_to_stock(
    step: dict[str, Any],
    stock: dict[str, int],
    potential: dict[str, int],
    levels: dict[int, int],
    *,
    speed: float = 1.0,
) -> dict[str, Any] | None:
    """
    Gdy paczka satów/statków jest nieosiągalna (np. D=0/h), zmniejsz quantity
    do max. sztuk z bieżącej kupki przy surowcach bez produkcji.
    """
    if str(step.get("kind") or "") != "ship":
        return None
    item_id = int(step.get("item_id") or 0)
    qty = int(step.get("quantity") or 1)
    if item_id not in UNITS or qty <= 1:
        return None
    per = unit_cost(item_id, 1)
    # Surowce z produkcją > 0 kiedyś dojdą — nie limitują paczki „na zawsze”.
    # Przy 0/h limit = floor(stock / koszt_sztuki).
    max_qty = qty
    for key in _RES:
        unit = int(per.get(key) or 0)
        if unit <= 0:
            continue
        if int(potential.get(key) or 0) > 0:
            continue
        max_qty = min(max_qty, int(stock.get(key) or 0) // unit)
    max_qty = max(0, int(max_qty))
    if max_qty < 1 or max_qty >= qty:
        return None
    shipyard = int(levels.get(21, 0))
    nanite = int(levels.get(15, 0))
    cost = unit_cost(item_id, max_qty)
    out = dict(step)
    out["quantity"] = max_qty
    out["metal"] = int(cost["metal"])
    out["crystal"] = int(cost["crystal"])
    out["deuterium"] = int(cost["deuterium"])
    out["seconds"] = unit_time_s(
        item_id, max_qty, shipyard=shipyard, nanite=nanite, speed=float(speed) or 1.0
    )
    why = str(step.get("why") or "")
    out["why"] = (why + f" — paczka {max_qty}/{qty} z kupki").strip(" —")
    return out


def _plan_stop(
    step: dict[str, Any],
    stock: dict[str, int],
    potential: dict[str, int],
    cost: dict[str, int],
    blocker: str | None,
) -> dict[str, Any]:
    """Dlaczego oś urywa się przed następnym krokiem ROI."""
    label = _order_label(step)
    short = [key for key in _RES if int(stock.get(key) or 0) < int(cost.get(key) or 0)]
    zero = [key for key in short if int(potential.get(key) or 0) <= 0]
    res = blocker if blocker in _RES else None
    if res is None:
        res = (zero or short or ["metal"])[0]
    rate = int(potential.get(res) or 0)
    have = int(stock.get(res) or 0)
    need = int(cost.get(res) or 0)
    name = _RES_PL.get(res, res)
    if rate <= 0 and have < need:
        message = f"produkcja {name} 0/h — nigdy nie stać na {label}"
        reason = "prod_zero"
    else:
        message = f"brak {name} — nie da się zaplanować {label}"
        reason = "unaffordable"
    return {
        "reason": reason,
        "resource": res,
        "rate": rate,
        "have": have,
        "need": need,
        "next_label": label,
        "message": message,
        "metal": int(cost.get("metal") or 0),
        "crystal": int(cost.get("crystal") or 0),
        "deuterium": int(cost.get("deuterium") or 0),
    }


def _delay_new_starts(orders: list[dict[str, Any]], moment: float) -> list[dict[str, Any]]:
    """Plan liczy realnie; start nowego kroku jest 5 s później. Kolejka z gry bez zmian."""
    out: list[dict[str, Any]] = []
    for row in orders:
        item = dict(row)
        queued = (
            item.get("paid")
            or item.get("queued")
            or item.get("why") in ("in_game", "queue_plan")
        )
        if not queued and item.get("start_at") is not None:
            for key in ("start_at", "complete_at", "idle_from", "idle_to"):
                if item.get(key) is None:
                    continue
                item[key] = float(item[key]) + _START_DELAY_S
            item["start_h"] = round((float(item["start_at"]) - moment) / 3600.0, 6)
            item["complete_h"] = round((float(item["complete_at"]) - moment) / 3600.0, 6)
        out.append(item)
    return out


def _first_unpaid_building(orders: list[dict[str, Any]]) -> dict[str, Any] | None:
    for row in orders:
        if row.get("paid") or row.get("queued") or row.get("why") in ("in_game", "queue_plan"):
            continue
        if str(row.get("kind") or "building") == "ship":
            continue
        if int(row.get("item_id") or 0) == 212:
            continue
        return row
    return None


def _stock_covers_order(planet: Planet, row: dict[str, Any]) -> bool:
    stock = (
        planet.stock_free_of_queue()
        if hasattr(planet, "stock_free_of_queue")
        else {
            "metal": int(planet.metal),
            "crystal": int(planet.crystal),
            "deuterium": int(planet.deuterium),
        }
    )
    return all(int(stock.get(key) or 0) >= int(row.get(key) or 0) for key in _RES)


def _snap_ready_first_start(
    planet: Planet,
    orders: list[dict[str, Any]],
    moment: float,
) -> list[dict[str, Any]]:
    """
    Pusta kolejka, brak blokady i pełne surowce teraz:
    start pierwszego budynku nie ucieka o +5 s przy każdym przeliczeniu.
    """
    if list(planet.build_queue or []):
        return orders
    first = _first_unpaid_building(orders)
    if first is None:
        return orders
    item_id = int(first.get("item_id") or 0)
    if item_id:
        until, _reason = building_blocked_until(planet.account, planet, item_id, moment)
        if until > moment + 1e-6:
            return orders
    if not _stock_covers_order(planet, first):
        return orders
    out: list[dict[str, Any]] = []
    snapped = False
    want_to = int(first.get("to_level") or 0)
    for row in orders:
        item = dict(row)
        same = (
            not snapped
            and not item.get("paid")
            and str(item.get("kind") or "building") != "ship"
            and int(item.get("item_id") or 0) == item_id
            and int(item.get("to_level") or 0) == want_to
        )
        if same:
            start = float(item.get("start_at") or moment)
            if start > moment:
                shift = start - moment
                item["start_at"] = moment
                for key in ("complete_at", "idle_from", "idle_to"):
                    if item.get(key) is None:
                        continue
                    item[key] = float(item[key]) - shift
                item["start_h"] = 0.0
                if item.get("complete_at") is not None:
                    item["complete_h"] = round(
                        (float(item["complete_at"]) - moment) / 3600.0, 6
                    )
            snapped = True
        out.append(item)
    return out


def _paid_as_orders(planet: Planet, moment: float) -> list[dict[str, Any]]:
    """Aktywna budowa z gry na listę zleceń (koszt 0 — już zdjęty w pasku)."""
    out: list[dict[str, Any]] = []
    for row in _paid_queue_rows(planet, moment):
        start = float(row.get("start") or moment)
        end = float(row["end"])
        item_id = int(row["id"])
        to_level = int(row["to"])
        out.append(
            _enrich_order(
                {
                    "item_id": item_id,
                    "kind": "building",
                    "from_level": max(0, to_level - 1),
                    "to_level": to_level,
                    "quantity": 1,
                    "metal": 0,
                    "crystal": 0,
                    "deuterium": 0,
                    "seconds": max(1, int(end - start)),
                    "start_at": start,
                    "complete_at": end,
                    "start_h": round((start - moment) / 3600.0, 6),
                    "complete_h": round((end - moment) / 3600.0, 6),
                    "paid": True,
                    "why": "in_game",
                    "name": str(row.get("name") or ""),
                }
            )
        )
    return out


def schedule_scheme(
    planet: Planet,
    scheme: dict[str, Any] | None = None,
    *,
    now: float | None = None,
    limit: int = _SCHEME_LIMIT,
    hub_fed: bool | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Układ zaleceń ROI na osi: kolejka ≤5, lock ogona po przerwie ≥ _GAP_SEC."""
    moment = time.time() if now is None else float(now)
    from backend.bot.game.lifeforms.dispatch import lf_axis_on

    include_lf = bool(include_lf) and lf_axis_on(planet)
    _ensure_plan_cache()
    cache_key = _plan_cache_key(str(planet.id))
    finger = _scheme_fingerprint(planet, limit, now=moment)
    if scheme is None:
        scheme = _cached_scheme(planet, limit, now=moment)

    # Planer: zegar 1 s + ROI. Bez STOP od „brak metalu”.
    if scheme is None:
        scheme = _cached_scheme(planet, limit, now=moment)
    stop = None
    # DAWNEJ zawsze:
    #   fresh = plan_orders(planet, moment, limit=limit)
    #   orders = _apply_drift(str(planet.id), finger, moment, fresh)
    # Wróć: _ALWAYS_RESIMULATE = True (góra pliku).
    reuse = _can_reuse_plan(planet, finger, moment)
    hit = None
    if reuse:
        with _plan_lock:
            hit = _plan_drift.get(cache_key)
    if hit is not None and hit[0] == finger:
        orders = _materialize_template(hit[1], hit[2], moment)
    else:
        from backend.bot.game.account.simulate import simulate

        fresh = simulate(planet, moment, limit=limit, hub_fed=_hub_fed_flag(planet, hub_fed))
        orders = _apply_drift(cache_key, finger, moment, fresh)
        _persist_plan_cache()
    from backend.bot.game.account.axis import simulate_planet_axis

    axis = simulate_planet_axis(
        planet,
        moment,
        eco_orders=None,
        include_lf=include_lf,
        hub_fed=_hub_fed_flag(planet, hub_fed),
    )
    orders = list(axis.get("orders") or orders)
    lf_raw = list(axis.get("lf_buildings") or [])
    lf_res_raw = list(axis.get("lf_research") or [])
    research_raw = list(axis.get("research") or [])
    paint_extra = lf_raw + lf_res_raw + research_raw
    painted = _simulate_orders(planet, moment, orders, lf_buildings=paint_extra)
    # Paid z gry poza dryfem — sztywne czasy z DOM.
    # Nowe kroki: start 5 s po realnym czasie surowców.
    planned = _delay_new_starts(list(painted["orders"]), moment)
    planned = _snap_ready_first_start(planet, planned, moment)
    # _simulate_orders już zwraca kroki z start_at=None — bez drugiego doklejania.
    lf_rows = _delay_new_starts(lf_raw, moment)
    lf_res_rows = _delay_new_starts(lf_res_raw, moment)
    research_rows = _delay_new_starts(research_raw, moment)
    all_orders = _paid_as_orders(planet, moment) + planned
    # Oś zawsze trzyma plan — bez STOP „kupka / mag / 0/h”.
    stop = None

    from backend.bot.game.account.demand import planet_demand_line
    from backend.bot.game.account.dispatch_sources import planet_dispatch_sources

    flags = planet_dispatch_sources(planet.account, planet) if planet.account is not None else {
        "build": True,
        "lf": bool(include_lf),
        "research": bool(axis.get("include_research")),
    }
    demand = planet_demand_line(
        planet,
        axis,
        moment,
        include_build=True,
        include_lf=bool(include_lf),
        include_research=bool(axis.get("include_research")),
    )

    return {
        "planet_id": planet.id,
        "name": planet.name,
        "coords": f"{planet.galaxy}:{planet.system}:{planet.position}",
        "from": moment,
        "scheme": scheme,
        "orders": all_orders,
        "buildings": list(axis.get("buildings") or []),
        "shipyard": list(axis.get("shipyard") or []),
        "lf_buildings": lf_rows if include_lf else [],
        "lf_research": lf_res_rows if include_lf else [],
        "research": research_rows,
        "include_lf": bool(include_lf),
        "include_research": bool(axis.get("include_research")),
        "demand": demand,
        "dispatch_sources": flags,
        "stop": stop,
        "points": painted["points"],
        "events": painted["events"],
        "queue_max": _QUEUE_MAX,
        "gap_sec": _GAP_SEC,
        "levels_after": painted["levels_after"],
        "sats_after": painted["sats_after"],
        "stock_after": painted["stock_after"],
        "storage": painted["storage"],
        "hourly": painted["hourly"],
        "effective": painted["effective"],
        "frozen_queue": planet.frozen_queue_cost(),
    }


def _item_name(item_id: int, kind: str = "building") -> str:
    if kind == "ship" or item_id in UNITS:
        row = UNITS.get(item_id)
        return str(row[1]) if row else f"Statek {item_id}"
    row = BUILDINGS.get(item_id) or RESEARCH.get(item_id)
    return str(row[1]) if row else f"Budynek {item_id}"


def _enrich_order(order: dict[str, Any]) -> dict[str, Any]:
    """Dokłada name + label (nazwa i poziom) do zlecenia / eventu."""
    row = dict(order)
    item_id = int(row.get("item_id") or 0)
    kind = str(row.get("kind") or "building")
    to_level = int(row.get("to_level") or 0)
    qty = int(row.get("quantity") or 1)
    name = _item_name(item_id, kind)
    row["name"] = name
    if item_id == 212 or kind == "ship":
        row["label"] = f"{name} ×{qty}"
    elif to_level:
        row["label"] = f"{name} {to_level}"
    else:
        row["label"] = name
    return row


def _order_label(order: dict[str, Any]) -> str:
    """Etykieta na oś: pełna nazwa + poziom (albo ×szt. dla satelitów)."""
    return str(_enrich_order(order).get("label") or "budowa")


def request_and_schedule(
    planet: Planet,
    *,
    now: float | None = None,
    limit: int = _SCHEME_LIMIT,
    hub_fed: bool | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Planeta: zegar + ROI + planer; bez budów godzina startu stoi."""
    moment = time.time() if now is None else float(now)
    # Stary skan stoczni (start=0, end=0) nie może zostać w planie.
    if hasattr(planet, "drop_stale_ship_queue"):
        planet.drop_stale_ship_queue(moment)
    # Kupka na „teraz”.
    if planet.resources_at > 0 and moment > planet.resources_at:
        planet.catch_up(planet.resources_at, moment)
    _ensure_plan_cache()
    finger = _scheme_fingerprint(planet, limit, now=moment)
    scheme = _cached_scheme(planet, limit, now=moment)
    # next_pack tylko gdy i tak idzie pełna symulacja (inaczej best_scheme na darmo).
    if not _can_reuse_plan(planet, finger, moment):
        pack = roi_next_pack(
            planet,
            _levels_from_planet(planet),
            int(planet.effective_sats()) if hasattr(planet, "effective_sats") else int(planet.ships.get("212") or 0),
            int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0,
        )
        if pack:
            scheme = dict(scheme)
            scheme["next_pack"] = pack
    return schedule_scheme(
        planet,
        scheme,
        now=moment,
        limit=limit,
        hub_fed=_hub_fed_flag(planet, hub_fed),
        include_lf=include_lf,
    )


_MIN_FREE_SLOTS = 3
_QUEUE_MAX_VISIT = 5
# Start z planu i wejście bota: 5 s po chwili, gdy surowce już są.
_START_DELAY_S = 5.0
_MINE_IDS = {1, 2, 3}
_SUPPLY_IDS = SUPPLY_IDS
_FACILITY_IDS = FACILITY_IDS


def _dispatch_holds_stock(planet: Planet) -> bool:
    """Paczka w locie albo linia dosyłu już odjęła kupkę — satelity czekają."""
    account = planet.account
    if account is not None:
        from backend.bot.game.account.incoming import incoming_stock_for_planet

        incoming = incoming_stock_for_planet(account, planet)
        if any(int(incoming.get(key) or 0) > 0 for key in _RES):
            return True
    try:
        from backend.bot.core.state.settings import PROJECT_DIR, test_settings_active
        from backend.bot.game.account.demand import load_planet_demand
        from backend.bot.game.account.store import ACCOUNT_PATH

        live_account = (PROJECT_DIR / "runtime" / "account.json").resolve()
        if test_settings_active() and Path(ACCOUNT_PATH).resolve() == live_account:
            return False
        data = load_planet_demand()
        row = ((data or {}).get("planets") or {}).get(str(planet.id)) or {}
        line = row.get("line") if isinstance(row, dict) else {}
        if isinstance(line, dict) and any(int(line.get(key) or 0) > 0 for key in _RES):
            return True
        for step in (row.get("steps") or []) if isinstance(row, dict) else []:
            if not isinstance(step, dict):
                continue
            status = str(step.get("status") or "")
            if status.startswith("czeka"):
                return True
    except Exception:
        return False
    return False


def _next_unpaid_is_mine(orders: list[dict[str, Any]]) -> bool:
    """Kopalnia czeka na start — satelity idą z nią, nie wcześniej z kupki."""
    for row in orders or []:
        if not isinstance(row, dict) or row.get("paid"):
            continue
        if str(row.get("kind") or "building") == "ship":
            continue
        return int(row.get("item_id") or 0) in _MINE_IDS
    return False


def _energy_patch_sat_qty(planet: Planet, stock: dict[str, int]) -> int:
    """
    Osobna reguła: energia na minusie → saty z kupki (choć 1), aż 0+.
    Saty już w stoczni liczą się do dziury. Nie rusza pakietu kopalni.
    """
    if int(planet.level(21) if hasattr(planet, "level") else 0) < 1:
        return 0
    if planet.temperature_max is None:
        return 0
    tmax = int(planet.temperature_max or 0)
    account = planet.account
    factor = energy_production_factor(
        collector=account.player_class == "collector",
        engineer=account.officer("engineer"),
        commanding_staff=account.commanding_staff,
        alliance_merchant=account.alliance_trader,
    )
    raw = satellite_energy(tmax)
    per = math.floor(raw * factor + 1e-9) if abs(factor - 1.0) >= 1e-12 else int(raw)
    per = max(1, int(per))
    left = getattr(planet, "energy_left", None)
    if left is not None:
        hole = max(0, -int(left))
    else:
        calc = getattr(planet, "energy", None) or {}
        hole = max(0, int(calc.get("used") or 0) - int(calc.get("produced") or 0))
    pending = int(planet.pending_sats()) if hasattr(planet, "pending_sats") else 0
    hole = max(0, hole - pending * per)
    if hole < 1:
        return 0
    need = max(1, int(math.ceil(hole / float(per))))
    one = unit_cost(212, 1)
    have = {key: int(stock.get(key) or 0) for key in _RES}
    qty = 0
    while qty < need:
        if any(have[key] < int(one.get(key) or 0) for key in _RES):
            break
        for key in _RES:
            have[key] -= int(one.get(key) or 0)
        qty += 1
    return qty


def unpaid_queue_can_start(planet: Planet, now: float | None = None) -> bool:
    """Pierwszy slot czeka bez timera, a kupka już starczy na jego start."""
    moment = time.time() if now is None else float(now)
    if _paid_queue_rows(planet, moment):
        return False
    steps = planet.unpaid_build_steps() if hasattr(planet, "unpaid_build_steps") else []
    if not steps:
        return False
    first = steps[0]
    item_id = int(first.get("item_id") or 0)
    if item_id:
        until, _reason = building_blocked_until(planet.account, planet, item_id, moment)
        if until > moment + 1e-6:
            return False
    stock = {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }
    return all(int(stock[key]) >= int(first.get(key) or 0) for key in _RES)


def _queue_start_batch(planet: Planet, free: int) -> dict[str, Any]:
    steps = planet.unpaid_build_steps() if hasattr(planet, "unpaid_build_steps") else []
    first_id = int((steps[0] if steps else {}).get("item_id") or 0)
    return {
        "buildings": [],
        "sat_qty": 0,
        "free_slots": free,
        "ok": True,
        "reason": "queue_start",
        "tab": "facilities" if first_id in (14, 15, 21, 31, 33, 34, 36, 44, 45) else "supplies",
    }


def _lf_energy_short(planet: Planet) -> bool:
    """True gdy następna paczka FŻ nie mieści się w wolnej energii."""
    from backend.bot.game.lifeforms.planner import plan_lf_planet

    planned = plan_lf_planet(planet)
    build = planned.get("build") if isinstance(planned, dict) else None
    if not build:
        return False
    need = int(build.get("energy") or 0)
    if need <= 0:
        return False
    left = getattr(planet, "energy_left", None)
    if left is None:
        return True
    return int(left) < need


def _pending_sats_live(planet: Planet, now: float) -> int:
    """Satelity już w stoczni, także w kolejce za transporterem (bez własnego `end`)."""
    if hasattr(planet, "pending_sats"):
        return int(planet.pending_sats())
    total = 0
    live = False
    for row in planet.ship_queue or []:
        if float(row.get("end") or 0) > now or float(row.get("start") or 0) > 0:
            live = True
            break
    if not live:
        return 0
    for row in planet.ship_queue or []:
        if int(row.get("id") or 0) != 212:
            continue
        total += max(0, int(row.get("quantity") or 0))
    return total


def _lf_fz_sat_qty(
    planet: Planet,
    orders: list[dict[str, Any]],
    stock: dict[str, int],
    now: float,
) -> int:
    """
    Gotowe satelity z osi pod Formy Życia (`energia_fz`).
    Energia planety może być jeszcze na plusie — FŻ i tak potrzebuje zapasu.
    """
    yard = int(planet.level(21) if hasattr(planet, "level") else 0)
    if yard < 1:
        return 0
    yard_until, _yard_why = shipyard_blocked_until(planet, now)
    if yard_until > now + 1e-6:
        return 0
    qty = 0
    horizon = now + _START_DELAY_S + 2.0
    energia_rows = []
    for row in orders:
        if int(row.get("item_id") or 0) != 212:
            continue
        if str(row.get("kind") or "ship") not in ("ship", ""):
            continue
        if row.get("paid"):
            continue
        if "energia_fz" not in str(row.get("why") or ""):
            continue
        energia_rows.append(row)
    soon = any(float(row.get("start_at") or 0) <= horizon for row in energia_rows)
    # Gdy oś odłożyła wszystkie saty, a FŻ stoi na energii — i tak kliknij pierwszą paczkę.
    pull_delayed = (not soon) and _lf_energy_short(planet)
    for row in energia_rows:
        start_at = float(row.get("start_at") or 0)
        if start_at > horizon and not pull_delayed:
            continue
        qty += max(0, int(row.get("quantity") or 0))
        if pull_delayed:
            break
    qty = max(0, qty - _pending_sats_live(planet, now))
    if qty < 1:
        return 0
    one = unit_cost(212, 1)
    have = {key: int(stock.get(key) or 0) for key in _RES}
    can = 0
    while can < qty:
        if any(have[key] < int(one.get(key) or 0) for key in _RES):
            break
        for key in _RES:
            have[key] -= int(one.get(key) or 0)
        can += 1
    return can


def pick_visit_batch(
    planet: Planet,
    orders: list[dict[str, Any]],
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """
    Jedna wizyta: prefix budynków bez czekania na surowce + suma satelit
    tylko gdy każda kopalnia w prefiksie ma pokrycie z bieżącej kupki.
    Osobno: minus energii → saty z kupki (choć 1), nawet bez budynku.
    Osobno: gotowe satelity `energia_fz` pod FŻ, nawet przy energii ≥ 0
    i bez zwykłej kopalni do kliknięcia.
    Wisząca kolejka bez timera: wejdź i odpal, nawet gdy wolnych slotów < 3.
    """
    moment = time.time() if now is None else float(now)
    free = int(planet.free_build_slots()) if hasattr(planet, "free_build_slots") else max(
        0, _QUEUE_MAX_VISIT - len(planet.build_queue or [])
    )
    empty: dict[str, Any] = {
        "buildings": [],
        "sat_qty": 0,
        "free_slots": free,
        "ok": False,
        "reason": "none",
    }
    free_stock0 = planet.stock_free_of_queue() if hasattr(planet, "stock_free_of_queue") else {
        "metal": int(planet.metal),
        "crystal": int(planet.crystal),
        "deuterium": int(planet.deuterium),
    }

    def _patch_batch(stock: dict[str, int]) -> dict[str, Any] | None:
        if _dispatch_holds_stock(planet) or _next_unpaid_is_mine(orders):
            return None
        yard_until, _yard_why = shipyard_blocked_until(planet, moment)
        if yard_until > moment + 1e-6:
            return None
        qty = _energy_patch_sat_qty(planet, stock)
        if qty < 1:
            return None
        return {
            "buildings": [],
            "sat_qty": int(qty),
            "free_slots": free,
            "ok": True,
            "reason": "energy_patch",
            "tab": "supplies",
        }

    def _lf_fz_batch(stock: dict[str, int]) -> dict[str, Any] | None:
        qty = _lf_fz_sat_qty(planet, orders, stock, moment)
        if qty < 1:
            return None
        return {
            "buildings": [],
            "sat_qty": int(qty),
            "free_slots": free,
            "ok": True,
            "reason": "energia_fz",
            "tab": "supplies",
        }

    if free < _MIN_FREE_SLOTS:
        patched = _patch_batch(free_stock0)
        if patched is not None:
            return patched
        lf_sats = _lf_fz_batch(free_stock0)
        if lf_sats is not None:
            return lf_sats
        if unpaid_queue_can_start(planet, moment):
            return _queue_start_batch(planet, free)
        empty["reason"] = "slots"
        return empty

    # Budynki z osi: bez luki surowcowej po poprzednim (wait_for / idle).
    building_orders = [
        dict(row)
        for row in orders
        if str(row.get("kind") or "building") != "ship"
        and not row.get("paid")
    ]
    already = {
        (int(row.get("id") or 0), int(row.get("to") or 0))
        for row in (planet.build_queue or [])
        if int(row.get("id") or 0) and int(row.get("to") or 0)
    }
    chain: list[dict[str, Any]] = []
    prev_complete = moment
    paid = _paid_queue_rows(planet, moment)
    if paid:
        prev_complete = max(float(row["end"]) for row in paid)
    # Kupka minus zamrożone 2–5 — nowy klik nie zjada rezerwy kolejki.
    free_stock = dict(free_stock0)

    for row in building_orders:
        start_at = float(row.get("start_at") or 0)
        key = (int(row.get("item_id") or 0), int(row.get("to_level") or 0))
        if key in already:
            # Już w kolejce gry — nie klikamy drugi raz (oś i tak je odtwarza).
            prev_complete = float(row.get("complete_at") or start_at)
            continue
        if len(chain) >= free:
            break
        idle_from = float(row.get("idle_from") or start_at)
        if not chain:
            # Slot zajęty: wolno dopisać kolejkę, gdy surowce na klik już są.
            # Gdy start czeka na surowce — wejście dopiero po czasie z planu
            # (plan jest już +5 s po realnej chwili, gdy stać).
            queue_ahead = (
                prev_complete > moment + 1.0
                and idle_from > moment + 1.0
                and start_at <= prev_complete + _START_DELAY_S + 2.0
            )
            if not queue_ahead and moment < start_at:
                break
        else:
            if start_at > prev_complete + 30:
                break
        if any(int(free_stock.get(k) or 0) < int(row.get(k) or 0) for k in _RES):
            break
        item_id = int(row.get("item_id") or 0)
        until, _reason = building_blocked_until(planet.account, planet, item_id, moment)
        if until > moment + 1e-6:
            # Lab przy badaniu: przeskocz i bierz kolejne budynki. Nanity/Stocznia czekają.
            if item_id == 31:
                continue
            break
        chain.append(row)
        for k in _RES:
            free_stock[k] = int(free_stock.get(k) or 0) - int(row.get(k) or 0)
        prev_complete = float(row.get("complete_at") or start_at)

    if not chain:
        patched = _patch_batch(free_stock0)
        if patched is not None:
            return patched
        lf_sats = _lf_fz_batch(free_stock0)
        if lf_sats is not None:
            return lf_sats
        if unpaid_queue_can_start(planet, moment):
            return _queue_start_batch(planet, free)
        empty["reason"] = "no_building"
        return empty

    ship_orders = [
        dict(row)
        for row in orders
        if str(row.get("kind") or "") == "ship" and int(row.get("item_id") or 0) == 212
    ]

    def sat_qty_for(buildings: list[dict[str, Any]]) -> int:
        starts = [
            float(b.get("start_at") or 0)
            for b in buildings
            if int(b.get("item_id") or 0) in _MINE_IDS
        ]
        if not starts:
            return 0
        total = 0
        used: set[tuple[Any, ...]] = set()
        for sat in ship_orders:
            sat_start = float(sat.get("start_at") or 0)
            qty = max(0, int(sat.get("quantity") or 0))
            key = (qty, round(sat_start, 1))
            if key in used or qty < 1:
                continue
            if any(abs(sat_start - s) <= 2.0 for s in starts):
                used.add(key)
                total += qty
        return total

    def can_pay_sats(qty: int) -> bool:
        if qty < 1:
            return True
        cost = unit_cost(212, qty)
        return not any(int(free_stock.get(k) or 0) < int(cost.get(k) or 0) for k in _RES)

    kept = list(chain)
    while kept:
        qty = sat_qty_for(kept)
        if can_pay_sats(qty):
            break
        kept.pop()

    if not kept:
        patched = _patch_batch(free_stock0)
        if patched is not None:
            return patched
        lf_sats = _lf_fz_batch(free_stock0)
        if lf_sats is not None:
            return lf_sats
        empty["reason"] = "no_sat_cover"
        return empty

    sat_qty = sat_qty_for(kept)
    if not _dispatch_holds_stock(planet) and not _next_unpaid_is_mine(kept):
        patch = _energy_patch_sat_qty(planet, free_stock)
        if patch > sat_qty:
            sat_qty = patch
    yard_until, _yard_why = shipyard_blocked_until(planet, moment)
    if yard_until > moment + 1e-6:
        sat_qty = 0
    # Bez stoczni satelity nie wejdą — najpierw roboty / stocznia, bez kopalń pod saty.
    yard = int(planet.level(21)) if hasattr(planet, "level") else 0
    if yard < 1:
        sat_qty = 0
        unlock: list[dict[str, Any]] = []
        for row in kept:
            if int(row.get("item_id") or 0) in (14, 21):
                unlock.append(row)
            else:
                break
        if unlock:
            kept = unlock
    first_id = int(kept[0].get("item_id") or 0)
    return {
        "buildings": kept,
        "sat_qty": int(sat_qty),
        "free_slots": free,
        "ok": True,
        "reason": "ready",
        "tab": "facilities" if first_id in _FACILITY_IDS else "supplies",
    }
