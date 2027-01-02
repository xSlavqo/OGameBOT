"""
Alarmowy FS: reaktywna ucieczka przed atakiem.

Wykrycie z fleet_watch (Atak / ACS / Niszcz, nie powrót, nie szpieg).
Losuje raz okno 3–7 min przed dolotem. Cel: własny albo najbliższy księżyc.
Ten sam atak może mieć kilka fal FS, gdy własne floty wracają przed uderzeniem.
"""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import settings
from backend.bot.game.calc.account import flight_params
from backend.bot.game.calc.data import SHIP_DRIVES
from backend.bot.game.calc.flight import distance, fleet_duration_s, ship_speed
from backend.bot.game.fleet.send import NoDeuteriumError, plan_load_dkm, scan_fleetdispatch, send_fleet
from backend.bot.log import logger

_ALARM_MISSIONS = {1, 2, 9}
_IMMOBILE = {208, 212, 217}  # kolonizator, satelita, pełzacz
_SPEEDS = (10, 20, 30, 40, 50, 60, 70, 80, 90, 100)
_SEND_TRIES = 3
_RETURN_MARGIN_S = 20.0
_AFTER_RETURN_S = 5.0
_GROUP_GAP_S = 20.0
_SWEEP_MIN_S = 60.0
_SWEEP_MAX_S = 90.0
_RETRY_MIN_S = 15.0
_RETRY_MAX_S = 20.0
_MIN_ATTACK_LEFT_S = 20.0

# obiekty z żywym atakiem (pauza ekspo / dosył)
_attacked_ids: set[str] = set()
_busy = False


def _copy_plans(raw: Any) -> dict[str, dict[str, Any]]:
    from backend.bot.game.account.model import copy_alarm_fs_plans

    return copy_alarm_fs_plans(raw)


def _load_plans() -> dict[str, dict[str, Any]]:
    from backend.bot.game.account.store import load_account

    return _copy_plans(getattr(load_account(), "alarm_fs_plans", None))


def _save_plans(plans: dict[str, dict[str, Any]]) -> None:
    from backend.bot.game.account.store import mutate_account

    body = _copy_plans(plans)

    def _apply(account: Any) -> bool:
        account.alarm_fs_plans = _copy_plans(body)
        return True

    mutate_account(_apply, save=True)


def reset_alarm_fs_state() -> None:
    """Testy: wyczyść plany i blokady."""
    global _busy
    _attacked_ids.clear()
    _busy = False
    try:
        _save_plans({})
    except Exception:
        pass


def alarm_fs_plans() -> dict[str, dict[str, Any]]:
    return _load_plans()


def attacked_object_ids() -> set[str]:
    return set(_attacked_ids)


def _alarm_runtime_on() -> bool:
    from backend.bot.game.fleet.continuous_fs import alarm_fs_runtime_on

    return alarm_fs_runtime_on(settings)


def alarm_fs_busy() -> bool:
    """Plan, atak albo trwająca ucieczka — inne ticki klikające schodzą z karty."""
    if not _alarm_runtime_on():
        return False
    if _busy:
        return True
    if _attacked_ids:
        return True
    try:
        if _load_plans():
            return True
    except Exception:
        return False
    return False


def is_object_under_attack(object_id: str) -> bool:
    oid = str(object_id or "").strip()
    return bool(oid) and oid in _attacked_ids


def expeditions_paused_by_alarm() -> bool:
    """Ekspo z domu — pauza gdy ten obiekt (albo jego księżyc) jest atakowany."""
    if not _alarm_runtime_on():
        return False
    if not _attacked_ids:
        return False
    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.account.store import load_account

    home = get_active_expedition_home_id(load_account(), settings)
    if home:
        return home in _attacked_ids
    return True


def dispatch_paused_by_alarm(hub_id: str = "") -> bool:
    """Dosył z huba — pauza gdy hub jest atakowany."""
    if not _alarm_runtime_on():
        return False
    hid = str(hub_id or "").strip()
    if hid:
        return hid in _attacked_ids
    return bool(_attacked_ids)


def dispatch_dest_blocked(planet_id: str) -> bool:
    """Dosył na planetę — pauza gdy ta planeta jest atakowana."""
    if not _alarm_runtime_on():
        return False
    return is_object_under_attack(planet_id)


def is_alarm_attack(fleet: dict[str, Any] | None) -> bool:
    """Przychodzący wrogi Atak / ACS / Niszcz. Szpieg i powrót — nie."""
    if not isinstance(fleet, dict):
        return False
    if str(fleet.get("relation") or "") != "hostile":
        return False
    if fleet.get("is_own"):
        return False
    if fleet.get("return_flight"):
        return False
    mission = int(fleet.get("mission_type") or 0)
    return mission in _ALARM_MISSIONS


def collect_alarm_attacks(fleets: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for fleet in fleets or []:
        if is_alarm_attack(fleet):
            out.append(fleet)
    return out


def attack_event_id(fleet: dict[str, Any]) -> str:
    eid = str(fleet.get("event_id") or "").strip()
    if eid:
        return eid
    return "|".join(
        [
            str(int(fleet.get("mission_type") or 0)),
            str(fleet.get("origin_coords") or ""),
            str(fleet.get("dest_coords") or ""),
            str(int(fleet.get("arrival_time") or 0)),
        ]
    )


def parse_coords(text: Any) -> tuple[int, int, int]:
    raw = str(text or "").strip().strip("[]").replace(" ", "")
    parts = raw.split(":")
    if len(parts) != 3:
        return (0, 0, 0)
    try:
        return (int(parts[0]), int(parts[1]), int(parts[2]))
    except (TypeError, ValueError):
        return (0, 0, 0)


def coords_text(obj: dict[str, Any]) -> str:
    g = int(obj.get("galaxy") or 0)
    s = int(obj.get("system") or 0)
    p = int(obj.get("position") or 0)
    if g and s and p:
        return f"{g}:{s}:{p}"
    parsed = parse_coords(obj.get("coords"))
    if parsed != (0, 0, 0):
        return f"{parsed[0]}:{parsed[1]}:{parsed[2]}"
    return ""


def own_objects(
    account: Any | None = None,
    watch_rows: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Planety i księżyce z Account; pasek tylko gdy Account.moons puste."""
    if account is None:
        from backend.bot.game.account.store import load_account

        account = load_account()
    if watch_rows is None:
        try:
            from backend.bot.game.planet_watch.store import get_planets_snapshot

            watch_rows = list(get_planets_snapshot(incoming=False).get("planets") or [])
        except Exception:
            watch_rows = []

    moons = getattr(account, "moons", None) or {}
    moon_by_parent: dict[str, Any] = {}
    for mid, moon in moons.items():
        parent = str(getattr(moon, "parent_planet_id", "") or "").strip()
        if parent:
            moon_by_parent[parent] = moon
    if not moons:
        for row in watch_rows or []:
            if not isinstance(row, dict):
                continue
            watch_moon = row.get("moon")
            if not isinstance(watch_moon, dict):
                continue
            parent = str(row.get("planet_id") or "").strip()
            moon_id = str(watch_moon.get("planet_id") or "").strip()
            if parent and moon_id:
                moon_by_parent[parent] = watch_moon

    out: list[dict[str, Any]] = []
    planets = getattr(account, "planets", None) or {}
    seen_moons: set[str] = set()
    for pid, planet in planets.items():
        coords = (
            int(getattr(planet, "galaxy", 0) or 0),
            int(getattr(planet, "system", 0) or 0),
            int(getattr(planet, "position", 0) or 0),
        )
        moon = moon_by_parent.get(str(pid))
        moon_id = ""
        if moon is not None:
            moon_id = str(
                getattr(moon, "planet_id", None) or (moon.get("planet_id") if isinstance(moon, dict) else "") or ""
            ).strip()
        ships = getattr(planet, "ships", None) or {}
        out.append(
            {
                "id": str(pid),
                "name": str(getattr(planet, "name", "") or pid),
                "galaxy": coords[0],
                "system": coords[1],
                "position": coords[2],
                "coords": f"{coords[0]}:{coords[1]}:{coords[2]}",
                "is_moon": False,
                "parent_id": "",
                "moon_id": moon_id,
                "ships": dict(ships) if isinstance(ships, dict) else {},
            }
        )
        if moon_id:
            seen_moons.add(moon_id)
            raw_ships = getattr(moon, "ships", None) if not isinstance(moon, dict) else moon.get("ships")
            moon_ships = (
                {str(k): int(v or 0) for k, v in raw_ships.items()}
                if isinstance(raw_ships, dict)
                else {}
            )
            moon_coords = str(getattr(moon, "coords", "") or "") if not isinstance(moon, dict) else str(moon.get("coords") or "")
            parsed = parse_coords(moon_coords) if moon_coords else (0, 0, 0)
            mg, ms, mp = parsed if parsed != (0, 0, 0) else coords
            moon_name = ""
            if not isinstance(moon, dict):
                moon_name = str(getattr(moon, "name", "") or "")
            else:
                moon_name = str(moon.get("name") or "")
            if not moon_name:
                moon_name = f"{getattr(planet, 'name', pid)} (k)"
            elif not moon_name.endswith("(k)"):
                moon_name = f"{moon_name} (k)"
            out.append(
                {
                    "id": moon_id,
                    "name": moon_name,
                    "galaxy": mg,
                    "system": ms,
                    "position": mp,
                    "coords": f"{mg}:{ms}:{mp}",
                    "is_moon": True,
                    "parent_id": str(pid),
                    "moon_id": "",
                    "ships": dict(moon_ships),
                }
            )
    for mid, moon in moons.items():
        moon_id = str(mid or "").strip()
        if not moon_id or moon_id in seen_moons:
            continue
        parent_id = str(getattr(moon, "parent_planet_id", "") or "").strip()
        parsed = parse_coords(getattr(moon, "coords", "") or "")
        mg, ms, mp = parsed
        raw_ships = getattr(moon, "ships", None) or {}
        moon_ships = (
            {str(k): int(v or 0) for k, v in raw_ships.items()}
            if isinstance(raw_ships, dict)
            else {}
        )
        moon_name = str(getattr(moon, "name", "") or moon_id)
        if moon_name and not moon_name.endswith("(k)"):
            moon_name = f"{moon_name} (k)"
        out.append(
            {
                "id": moon_id,
                "name": moon_name,
                "galaxy": mg,
                "system": ms,
                "position": mp,
                "coords": f"{mg}:{ms}:{mp}" if mg and ms and mp else "",
                "is_moon": True,
                "parent_id": parent_id,
                "moon_id": "",
                "ships": dict(moon_ships),
            }
        )
    return out


def match_attacked_object(
    fleet: dict[str, Any],
    objects: list[dict[str, Any]],
) -> dict[str, Any] | None:
    dest = parse_coords(fleet.get("dest_coords"))
    if dest == (0, 0, 0):
        return None
    want_moon = bool(fleet.get("dest_moon"))
    dest_txt = f"{dest[0]}:{dest[1]}:{dest[2]}"
    for obj in objects or []:
        if coords_text(obj) != dest_txt:
            continue
        if bool(obj.get("is_moon")) == want_moon:
            return obj
    return None


def own_moons(objects: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [obj for obj in objects or [] if obj.get("is_moon")]


def _obj_coords(obj: dict[str, Any]) -> tuple[int, int, int]:
    g = int(obj.get("galaxy") or 0)
    s = int(obj.get("system") or 0)
    p = int(obj.get("position") or 0)
    if g and s and p:
        return (g, s, p)
    return parse_coords(obj.get("coords"))


def nearest_moon(
    origin: dict[str, Any],
    moons: list[dict[str, Any]],
    *,
    skip_id: str = "",
    uni: Any | None = None,
) -> dict[str, Any] | None:
    params = flight_params()
    universe = uni if uni is not None else params["uni"]
    start = _obj_coords(origin)
    best = None
    best_d = None
    skip = str(skip_id or "").strip()
    for moon in moons or []:
        mid = str(moon.get("id") or "").strip()
        if not mid or mid == skip:
            continue
        dist = distance(start, _obj_coords(moon), universe)
        if best is None or dist < best_d or (dist == best_d and mid < str(best.get("id") or "")):
            best = moon
            best_d = dist
    return best


def movable_ships(ships: Any) -> dict[int, int]:
    """Ruchome statki. Kolonizatory 208, satelity 212 i pełzacze 217 zostają."""
    stock: dict[int, int] = {}
    if isinstance(ships, dict):
        rows = [{"id": key, "number": val} for key, val in ships.items()]
    elif isinstance(ships, list):
        rows = ships
    else:
        rows = []
    for row in rows:
        if isinstance(row, dict):
            try:
                sid = int(row.get("id") or 0)
                n = int(row.get("number") or row.get("amount") or 0)
            except (TypeError, ValueError):
                continue
        else:
            continue
        if sid <= 0 or n <= 0:
            continue
        if sid in _IMMOBILE:
            continue
        if sid not in SHIP_DRIVES:
            continue
        stock[sid] = stock.get(sid, 0) + n
    return stock


def slowest_ship_speed(
    ships: dict[int, int],
    *,
    drives: dict[str, int] | None = None,
    player_class: str = "none",
) -> int:
    params = flight_params()
    drv = drives if drives is not None else params["drives"]
    klass = player_class or params["player_class"]
    speeds = [
        ship_speed(sid, drv, player_class=klass)
        for sid, n in (ships or {}).items()
        if int(n or 0) > 0
    ]
    if not speeds:
        return 1
    return max(1, min(speeds))


def allowed_moon_speeds(
    origin: dict[str, Any],
    dest: dict[str, Any],
    ships: dict[int, int],
    *,
    max_flight_h: float = 5.0,
    drives: dict[str, int] | None = None,
    player_class: str = "none",
    uni: Any | None = None,
) -> list[int]:
    """Prędkości 10…100, przy których lot księżyc→księżyc trwa ≤ max_flight_h."""
    params = flight_params()
    universe = uni if uni is not None else params["uni"]
    dist = distance(_obj_coords(origin), _obj_coords(dest), universe)
    slowest = slowest_ship_speed(ships, drives=drives, player_class=player_class)
    uni_speed = float(universe.fleet_speed("peaceful") or 1)
    limit_s = max(1.0, float(max_flight_h or 5.0) * 3600.0)
    ok: list[int] = []
    for pct in _SPEEDS:
        seconds = fleet_duration_s(dist, slowest, percent=pct, uni_speed=uni_speed)
        if seconds <= limit_s:
            ok.append(pct)
    if not ok:
        return [100]
    return ok


def pick_fs_target(
    origin: dict[str, Any],
    objects: list[dict[str, Any]],
    *,
    ships: dict[int, int] | None = None,
    max_flight_h: float | None = None,
    rng: random.Random | None = None,
    drives: dict[str, int] | None = None,
    player_class: str = "none",
    uni: Any | None = None,
) -> dict[str, Any] | None:
    """
    Planeta z księżycem → własny księżyc 100%.
    Planeta bez księżyca → najbliższy nasz księżyc 100%.
    Księżyc → inny nasz księżyc, losowa prędkość z tych ≤ max_flight_h.
    Brak bezpiecznego księżyca → None.
    """
    moons = own_moons(objects)
    origin_id = str(origin.get("id") or "").strip()
    limit_h = float(
        max_flight_h
        if max_flight_h is not None
        else (settings.alarm_fs_max_flight_h or 5.0)
    )
    dice = rng if rng is not None else random.Random()

    dest = None
    speed = 100
    if origin.get("is_moon"):
        dest = nearest_moon(origin, moons, skip_id=origin_id, uni=uni)
        if dest is None:
            return None
        fleet_ships = ships if ships is not None else movable_ships(origin.get("ships"))
        allowed = allowed_moon_speeds(
            origin,
            dest,
            fleet_ships,
            max_flight_h=limit_h,
            drives=drives,
            player_class=player_class,
            uni=uni,
        )
        speed = int(dice.choice(allowed))
    else:
        own_moon_id = str(origin.get("moon_id") or "").strip()
        if own_moon_id:
            for moon in moons:
                if str(moon.get("id") or "") == own_moon_id:
                    dest = moon
                    break
        if dest is None:
            dest = nearest_moon(origin, moons, uni=uni)
        if dest is None:
            return None
        speed = 100

    params = flight_params()
    universe = uni if uni is not None else params["uni"]
    fleet_ships = ships if ships is not None else movable_ships(origin.get("ships"))
    slowest = slowest_ship_speed(
        fleet_ships or {203: 1},
        drives=drives,
        player_class=player_class,
    )
    dist = distance(_obj_coords(origin), _obj_coords(dest), universe)
    flight_s = fleet_duration_s(
        dist,
        slowest,
        percent=speed,
        uni_speed=float(universe.fleet_speed("peaceful") or 1),
    )
    g, s, p = _obj_coords(dest)
    return {
        "id": str(dest.get("id") or ""),
        "name": str(dest.get("name") or dest.get("id") or ""),
        "galaxy": g,
        "system": s,
        "position": p,
        "coords": f"{g}:{s}:{p}",
        "is_moon": True,
        "mission": 4,
        "target_type": 3,
        "speed_percent": speed,
        "flight_s": int(flight_s),
        "allowed_speeds": allowed_moon_speeds(
            origin,
            dest,
            fleet_ships,
            max_flight_h=limit_h,
            drives=drives,
            player_class=player_class,
            uni=uni,
        )
        if origin.get("is_moon")
        else [100],
    }


def roll_flee_at(
    arrival_time: int,
    now: int,
    *,
    lead_min_m: float = 3.0,
    lead_max_m: float = 7.0,
    rng: random.Random | None = None,
) -> tuple[float, float]:
    """Losuje raz próg 3–7 min. Zwraca (flee_at, lead_s). Za późno → teraz."""
    lo = float(lead_min_m or 3.0)
    hi = float(lead_max_m or 7.0)
    if hi < lo:
        lo, hi = hi, lo
    dice = rng if rng is not None else random.Random()
    lead_s = dice.uniform(lo, hi) * 60.0
    arrival = int(arrival_time or 0)
    left = max(0.0, float(arrival - now)) if arrival else 0.0
    if left < lead_s:
        return float(now), lead_s
    return float(arrival) - lead_s, lead_s


def _is_own_fleet(fleet: dict[str, Any] | None) -> bool:
    if not isinstance(fleet, dict):
        return False
    if fleet.get("is_own"):
        return True
    return str(fleet.get("relation") or "") == "own"


def _pos16(coords: tuple[int, int, int]) -> bool:
    return coords != (0, 0, 0) and coords[2] == 16


def fleet_landing_place(fleet: dict[str, Any]) -> tuple[tuple[int, int, int], bool] | None:
    """Gdzie wyląduje własna flota: powrót na dom, lot tam na cel."""
    origin = parse_coords(fleet.get("origin_coords"))
    dest = parse_coords(fleet.get("dest_coords"))
    if fleet.get("return_flight"):
        if _pos16(origin) and dest != (0, 0, 0) and not _pos16(dest):
            return dest, bool(fleet.get("dest_moon"))
        if origin != (0, 0, 0) and not _pos16(origin):
            return origin, bool(fleet.get("origin_moon"))
        if dest != (0, 0, 0) and not _pos16(dest):
            return dest, bool(fleet.get("dest_moon"))
        return None
    if dest == (0, 0, 0) or _pos16(dest):
        return None
    return dest, bool(fleet.get("dest_moon"))


def fleet_lands_on_object(fleet: dict[str, Any], obj: dict[str, Any]) -> bool:
    if not _is_own_fleet(fleet):
        return False
    place = fleet_landing_place(fleet)
    if place is None:
        return False
    land_c, land_moon = place
    if land_c != _obj_coords(obj):
        return False
    return bool(land_moon) == bool(obj.get("is_moon"))


def own_landing_etas(
    fleets: list[dict[str, Any]] | None,
    obj: dict[str, Any],
    *,
    attack_arrival: int,
    now: float,
) -> list[float]:
    """ETA własnych flot lądujących na obiekcie przed atakiem (zapas 20 s)."""
    limit = float(attack_arrival or 0) - _RETURN_MARGIN_S
    out: list[float] = []
    for fleet in fleets or []:
        if not fleet_lands_on_object(fleet, obj):
            continue
        eta = float(fleet.get("arrival_time") or 0)
        if eta <= 0:
            continue
        if eta >= limit:
            continue
        out.append(eta)
    out.sort()
    return out


def returning_count_before_attack(
    fleets: list[dict[str, Any]] | None,
    obj: dict[str, Any],
    *,
    attack_arrival: int,
    now: float,
) -> int:
    """Ile własnych flot jeszcze wraca na obiekt przed atakiem."""
    n = 0
    for eta in own_landing_etas(fleets, obj, attack_arrival=attack_arrival, now=now):
        if float(eta) > float(now):
            n += 1
    return n


def fs_deuterium_reserve(returning_count: int) -> int:
    """Zapas D na kolejne fale. Ostatnia fala (0 powrotów) → 0, ładujemy do zera."""
    n = max(0, int(returning_count or 0))
    if n <= 0:
        return 0
    return min(1_000_000, max(200_000, 100_000 * n))


def next_return_wave_at(
    etas: list[float],
    *,
    attack_arrival: float,
    now: float,
) -> float | None:
    """
    Najbliższy powrót + 5 s.
    Kilka dolotów w oknie ~20 s → jedna fala po ostatnim z grupy,
    gdy do ataku zostaje zapas czasu.
    """
    if not etas:
        return None
    group_end = float(etas[0])
    for eta in etas[1:]:
        gap_ok = float(eta) - group_end <= _GROUP_GAP_S
        time_ok = float(eta) + _AFTER_RETURN_S <= float(attack_arrival) - _MIN_ATTACK_LEFT_S
        if gap_ok and time_ok:
            group_end = float(eta)
            continue
        break
    wave = group_end + _AFTER_RETURN_S
    if wave < now:
        wave = float(now)
    if float(attack_arrival) - wave < _MIN_ATTACK_LEFT_S:
        if float(attack_arrival) - now < _MIN_ATTACK_LEFT_S:
            return None
        wave = float(now)
    return wave


def roll_sweep_at(
    arrival_time: int,
    *,
    rng: random.Random | None = None,
) -> float:
    dice = rng if rng is not None else random.Random()
    lead = dice.uniform(_SWEEP_MIN_S, _SWEEP_MAX_S)
    return float(arrival_time or 0) - lead


def roll_retry_delay(*, rng: random.Random | None = None) -> float:
    dice = rng if rng is not None else random.Random()
    return dice.uniform(_RETRY_MIN_S, _RETRY_MAX_S)


def attack_time_left(plan: dict[str, Any], now: float) -> float:
    return float(int(plan.get("arrival_time") or 0) - now)


def _landing_watch_key(fleet: dict[str, Any]) -> str:
    eid = str(fleet.get("event_id") or "").strip()
    if eid:
        return eid
    return "|".join(
        [
            str(int(fleet.get("mission_type") or 0)),
            str(fleet.get("origin_coords") or ""),
            str(fleet.get("dest_coords") or ""),
            str(int(fleet.get("arrival_time") or 0)),
        ]
    )


def refresh_landing_watch(
    plan: dict[str, Any],
    fleets: list[dict[str, Any]] | None,
    obj: dict[str, Any],
    *,
    now: float,
) -> bool:
    """Zapamiętaj doloty; zniknięcie po ETA = coś wylądowało."""
    attack_arrival = int(plan.get("arrival_time") or 0)
    watch = dict(plan.get("watch_landings") or {})
    live: dict[str, float] = {}
    for fleet in fleets or []:
        if not fleet_lands_on_object(fleet, obj):
            continue
        eta = float(fleet.get("arrival_time") or 0)
        if eta <= 0:
            continue
        if eta >= float(attack_arrival) - _RETURN_MARGIN_S:
            continue
        live[_landing_watch_key(fleet)] = eta
        if eta <= now + 1:
            plan["landed_pending"] = True
            plan["last_land_at"] = max(float(plan.get("last_land_at") or 0), eta)
    landed = False
    for key, eta in list(watch.items()):
        if key in live:
            continue
        if float(eta) <= now + 2:
            landed = True
            plan["last_land_at"] = max(float(plan.get("last_land_at") or 0), float(eta), now)
        watch.pop(key, None)
    watch.update(live)
    plan["watch_landings"] = watch
    if landed:
        plan["landed_pending"] = True
    return bool(plan.get("landed_pending"))


def schedule_followup_wave(
    plan: dict[str, Any],
    fleets: list[dict[str, Any]] | None,
    *,
    now: float,
    rng: random.Random | None = None,
) -> dict[str, Any]:
    """
    Po fali / no_ships: kolejna fala po powrocie, ewentualny sweep, albo czysto.
    """
    obj = dict(plan.get("object") or {})
    arrival = float(int(plan.get("arrival_time") or 0))
    left = arrival - now
    refresh_landing_watch(plan, fleets, obj, now=now)
    last_wave = float(plan.get("last_wave_at") or 0)
    if last_wave > 0 and float(plan.get("last_land_at") or 0) <= last_wave:
        plan["landed_pending"] = False
    etas = own_landing_etas(fleets, obj, attack_arrival=int(arrival), now=now)
    if last_wave > 0:
        etas = [eta for eta in etas if eta > last_wave]
    retry_at = float(plan.get("retry_at") or 0)

    if left < _MIN_ATTACK_LEFT_S:
        plan["handled"] = True
        plan["clean"] = True
        plan["retry_at"] = 0
        return plan

    if retry_at > now:
        plan["handled"] = False
        plan["flee_at"] = retry_at
        return plan

    wave_at = next_return_wave_at(etas, attack_arrival=arrival, now=now)
    if wave_at is not None:
        plan["handled"] = False
        plan["clean"] = False
        plan["flee_at"] = float(wave_at)
        plan["retry_at"] = 0
        return plan

    if bool(plan.get("landed_pending")) and not bool(plan.get("awaiting_sweep")):
        plan["handled"] = False
        plan["clean"] = False
        plan["flee_at"] = float(now)
        plan["retry_at"] = 0
        return plan

    sweep_at = float(plan.get("sweep_at") or 0)
    if sweep_at <= 0 and arrival > 0:
        sweep_at = roll_sweep_at(int(arrival), rng=rng)
        plan["sweep_at"] = sweep_at
    landed_any = bool(plan.get("landed_pending")) or float(plan.get("last_land_at") or 0) > 0
    need_sweep = (
        bool(plan.get("started"))
        and landed_any
        and not bool(plan.get("sweep_done"))
        and sweep_at > 0
        and sweep_at < arrival - _MIN_ATTACK_LEFT_S
    )
    if need_sweep:
        plan["handled"] = False
        plan["clean"] = False
        plan["awaiting_sweep"] = True
        plan["flee_at"] = float(now) if now >= sweep_at else sweep_at
        return plan

    plan["handled"] = True
    plan["clean"] = True
    plan["retry_at"] = 0
    plan["awaiting_sweep"] = False
    return plan


def mark_retry(event_id: str, *, now: float | None = None, rng: random.Random | None = None) -> None:
    ts = float(now if now is not None else time.time())
    plans = _load_plans()
    plan = plans.get(str(event_id))
    if plan is None:
        return
    if attack_time_left(plan, ts) < _MIN_ATTACK_LEFT_S:
        plan["handled"] = True
        plan["clean"] = True
        _save_plans(plans)
        return
    delay = roll_retry_delay(rng=rng)
    plan["handled"] = False
    plan["retry_at"] = ts + delay
    plan["flee_at"] = ts + delay
    _save_plans(plans)
    logger.info("Alarm FS: ponowię za %.0fs (slot / chwilowy błąd)", delay)


def sync_alarm_plans(
    fleets: list[dict[str, Any]] | None,
    objects: list[dict[str, Any]],
    *,
    now: int | None = None,
    rng: random.Random | None = None,
    lead_min_m: float | None = None,
    lead_max_m: float | None = None,
) -> dict[str, Any]:
    """
    Nowe ataki → plan z jednym losowaniem.
    Atak zniknął przed ucieczką → anuluj.
    """
    ts = int(now if now is not None else time.time())
    lo = float(lead_min_m if lead_min_m is not None else (settings.alarm_fs_lead_min_m or 3))
    hi = float(lead_max_m if lead_max_m is not None else (settings.alarm_fs_lead_max_m or 7))
    live = collect_alarm_attacks(fleets)
    live_ids: set[str] = set()
    attacked: set[str] = set()
    plans = _load_plans()
    changed = False

    for fleet in live:
        obj = match_attacked_object(fleet, objects)
        if obj is None:
            continue
        eid = attack_event_id(fleet)
        if not eid:
            continue
        live_ids.add(eid)
        attacked.add(str(obj.get("id") or ""))
        if eid in plans:
            plan = plans[eid]
            new_arrival = int(fleet.get("arrival_time") or plan.get("arrival_time") or 0)
            if int(plan.get("arrival_time") or 0) != new_arrival:
                old_arrival = int(plan.get("arrival_time") or 0)
                plan["arrival_time"] = new_arrival
                sweep_lead = float(plan.get("sweep_lead_s") or 0)
                if sweep_lead > 0:
                    plan["sweep_at"] = float(new_arrival) - sweep_lead
                elif old_arrival > 0 and float(plan.get("sweep_at") or 0) > 0:
                    plan["sweep_at"] = float(plan.get("sweep_at") or 0) + (new_arrival - old_arrival)
                changed = True
            plan["object"] = dict(obj)
            if plan.get("started") and not plan.get("handled"):
                before = (
                    float(plan.get("flee_at") or 0),
                    bool(plan.get("handled")),
                    bool(plan.get("landed_pending")),
                    dict(plan.get("watch_landings") or {}),
                )
                schedule_followup_wave(plan, fleets, now=float(ts), rng=rng)
                after = (
                    float(plan.get("flee_at") or 0),
                    bool(plan.get("handled")),
                    bool(plan.get("landed_pending")),
                    dict(plan.get("watch_landings") or {}),
                )
                if after != before:
                    changed = True
            else:
                watch_before = dict(plan.get("watch_landings") or {})
                refresh_landing_watch(plan, fleets, obj, now=float(ts))
                if dict(plan.get("watch_landings") or {}) != watch_before:
                    changed = True
            continue
        flee_at, lead_s = roll_flee_at(
            int(fleet.get("arrival_time") or 0),
            ts,
            lead_min_m=lo,
            lead_max_m=hi,
            rng=rng,
        )
        sweep_lead = (rng if rng is not None else random.Random()).uniform(_SWEEP_MIN_S, _SWEEP_MAX_S)
        arrival_i = int(fleet.get("arrival_time") or 0)
        plans[eid] = {
            "event_id": eid,
            "object_id": str(obj.get("id") or ""),
            "object": dict(obj),
            "dest_coords": str(fleet.get("dest_coords") or ""),
            "dest_moon": bool(fleet.get("dest_moon")),
            "arrival_time": arrival_i,
            "mission_type": int(fleet.get("mission_type") or 0),
            "lead_s": lead_s,
            "flee_at": flee_at,
            "handled": False,
            "cancelled": False,
            "no_ships": False,
            "no_target": False,
            "started": False,
            "clean": False,
            "waves_sent": 0,
            "target": {},
            "sweep_lead_s": sweep_lead,
            "sweep_at": float(arrival_i) - sweep_lead if arrival_i else 0.0,
            "sweep_done": False,
            "landed_pending": False,
            "watch_landings": {},
            "retry_at": 0.0,
        }
        refresh_landing_watch(plans[eid], fleets, obj, now=float(ts))
        changed = True
        logger.info(
            "Alarm FS: plan %s na %s, ucieczka za %.0fs (próg %.1f min)",
            eid,
            obj.get("name") or obj.get("id"),
            max(0.0, flee_at - ts),
            lead_s / 60.0,
        )

    cancelled: list[str] = []
    for eid, plan in list(plans.items()):
        arrival = int(plan.get("arrival_time") or 0)
        expired = bool(arrival) and arrival < ts
        if eid in live_ids and not expired:
            continue
        if plan.get("handled") or plan.get("started") or expired:
            plans.pop(eid, None)
            changed = True
            continue
        plan["cancelled"] = True
        cancelled.append(eid)
        logger.info("Alarm FS: atak %s zniknął — anuluję ucieczkę", eid)
        plans.pop(eid, None)
        changed = True

    if changed:
        _save_plans(plans)

    _attacked_ids.clear()
    _attacked_ids.update(x for x in attacked if x)
    return {
        "live_ids": sorted(live_ids),
        "attacked_ids": sorted(_attacked_ids),
        "cancelled": cancelled,
        "plans": alarm_fs_plans(),
    }


def due_plans(now: float | None = None) -> list[dict[str, Any]]:
    ts = float(now if now is not None else time.time())
    rows = []
    for plan in _load_plans().values():
        if plan.get("handled") or plan.get("cancelled"):
            continue
        if float(plan.get("flee_at") or 0) <= ts:
            rows.append(dict(plan))
    rows.sort(key=lambda row: float(row.get("flee_at") or 0))
    return rows


def mark_handled(event_id: str, **extra: Any) -> None:
    plans = _load_plans()
    plan = plans.get(str(event_id))
    if plan is None:
        return
    plan["handled"] = True
    plan.update(extra)
    _save_plans(plans)


def save_plan(event_id: str, plan: dict[str, Any]) -> None:
    plans = _load_plans()
    plans[str(event_id)] = dict(plan)
    _save_plans(plans)


def _saved_target(plan: dict[str, Any]) -> dict[str, Any] | None:
    target = plan.get("target")
    if not isinstance(target, dict):
        return None
    if not str(target.get("id") or "").strip():
        return None
    if int(target.get("galaxy") or 0) <= 0:
        return None
    return dict(target)


def _slots_full(scan: dict[str, Any]) -> bool:
    maximum = int(scan.get("maxFleetCount") or 0)
    used = int(scan.get("fleetCount") or 0)
    return maximum > 0 and used >= maximum


def _ships_from_scan(scan: dict[str, Any]) -> dict[int, int]:
    """Ruchome statki z obiektu po zapisie Floty. scan tylko wskazuje miejsce."""
    from backend.bot.game.account.fleet_stock import ships_on_body

    origin = str((scan or {}).get("originPlanetId") or "").strip()
    if origin:
        return movable_ships(ships_on_body(origin))
    return movable_ships((scan or {}).get("shipsOnPlanet") or [])


def _fleet_ships_ready(page) -> bool:
    """True gdy jesteśmy na Flocie i gra wystawiła shipsOnPlanet."""
    try:
        url = str(page.url or "")
    except Exception:
        return False
    if "component=fleetdispatch" not in url:
        return False
    try:
        return bool(
            page.evaluate(
                "() => typeof shipsOnPlanet !== 'undefined' && Array.isArray(shipsOnPlanet)"
            )
        )
    except Exception:
        return False


def _wait_fleet_ships(page) -> bool:
    """Czeka na zakładkę Flota (jak ekspo) i listę statków."""
    deadline = time.time() + 15.0
    while time.time() < deadline:
        if _fleet_ships_ready(page):
            return True
        human_delay(0.35, 0.1)
    return _fleet_ships_ready(page)


def _notify(msg: str, *, ping: bool = False) -> None:
    try:
        logger.notify(msg, ping=ping, kind="alert")
    except Exception as exc:
        logger.debug("alarm fs discord: %s", exc)


def _finish_wave(
    eid: str,
    plan: dict[str, Any],
    fleets: list[dict[str, Any]] | None,
    *,
    now: float | None = None,
    sweep: bool = False,
) -> None:
    ts = float(now if now is not None else time.time())
    stored = _load_plans().get(eid) or {}
    live = dict(stored)
    live.update(plan)
    live["started"] = True
    live["retry_at"] = 0
    live["last_wave_at"] = ts
    live["landed_pending"] = False
    live["awaiting_sweep"] = False
    if sweep:
        live["sweep_done"] = True
    schedule_followup_wave(live, fleets, now=ts)
    save_plan(eid, live)
    if live.get("handled"):
        logger.info("Alarm FS: %s — obiekt czysty, koniec fal", eid)
    else:
        logger.info(
            "Alarm FS: %s — kolejna fala za %.0fs",
            eid,
            max(0.0, float(live.get("flee_at") or 0) - ts),
        )


def _execute_plan(
    page,
    plan: dict[str, Any],
    objects: list[dict[str, Any]],
    fleets: list[dict[str, Any]] | None = None,
) -> None:
    origin = dict(plan.get("object") or {})
    origin_id = str(origin.get("id") or plan.get("object_id") or "")
    eid = str(plan.get("event_id") or "")
    name = str(origin.get("name") or origin_id)
    now = time.time()
    sweep = bool(plan.get("awaiting_sweep"))
    if plan.get("started") and attack_time_left(plan, now) < _MIN_ATTACK_LEFT_S:
        mark_handled(eid, clean=True)
        return

    from backend.bot.game.expeditions.ui import open_fleet_page, switch_home_planet

    switch_home_planet(page, origin_id)
    human_delay(0.6, 0.2)
    open_fleet_page(page)
    if not _wait_fleet_ships(page):
        logger.info("Alarm FS: %s — Flota jeszcze niegotowa, ponowię", name)
        return
    scan = scan_fleetdispatch(page)
    from backend.bot.game.account.fleet_stock import fleet_scan_saved

    if not fleet_scan_saved(scan):
        logger.info("Alarm FS: %s — nie zapisałem stanu, wysyłka wstrzymana", name)
        mark_retry(eid, now=now)
        return
    if _slots_full(scan):
        logger.info("Alarm FS: %s — brak wolnego slotu floty", name)
        mark_retry(eid, now=now)
        return
    if not str(scan.get("originPlanetId") or "").strip():
        scan["originPlanetId"] = origin_id
    ships = _ships_from_scan(scan)
    if not ships:
        logger.info("Alarm FS: %s — brak ruchomych statków", name)
        if not plan.get("started"):
            _notify(f"Alarm FS: {name} — brak statków do ewakuacji.")
        live = dict(plan)
        live["no_ships"] = True
        _finish_wave(eid, live, fleets, now=now, sweep=sweep)
        return

    target = _saved_target(plan)
    if target is None:
        target = pick_fs_target(origin, objects, ships=ships)
    if target is None:
        logger.info("Alarm FS: %s — brak innego księżyca", name)
        _notify(
            f"Alarm FS: atak na {name} [{coords_text(origin)}] — brak bezpiecznego księżyca. Flota zostaje.",
            ping=True,
        )
        mark_handled(eid, no_target=True)
        return

    live_fleets = fleets
    try:
        from backend.bot.game.fleet_watch.store import get_live_snapshot

        snap_fleets = list(get_live_snapshot().get("fleets") or [])
        if snap_fleets:
            live_fleets = snap_fleets
    except Exception:
        live_fleets = fleets
    returning_n = returning_count_before_attack(
        live_fleets,
        origin,
        attack_arrival=int(plan.get("arrival_time") or 0),
        now=now,
    )
    reserve_d = fs_deuterium_reserve(returning_n)
    if reserve_d > 0:
        logger.info(
            "Alarm FS: %s — wraca %s flot, zostawiam %s deuteru na kolejne fale",
            name,
            returning_n,
            reserve_d,
        )

    last_exc: Exception | None = None
    for attempt in range(1, _SEND_TRIES + 1):
        control.raise_if_hard_stop()
        try:
            send_fleet(
                page,
                origin_id=origin_id,
                ships=ships,
                galaxy=int(target["galaxy"]),
                system=int(target["system"]),
                position=int(target["position"]),
                mission=4,
                target_type=3,
                speed_percent=int(target["speed_percent"]),
                max_cargo_dkm=True,
                fs_send=True,
                send_all_ships=True,
                deuterium_reserve=reserve_d,
            )
            last_exc = None
            break
        except StopRequested:
            raise
        except NoDeuteriumError as exc:
            logger.info(
                "Alarm FS: %s — brak deuteru (jest %s, potrzeba %s)",
                name,
                exc.have,
                exc.need,
            )
            mark_retry(eid, now=now)
            return
        except Exception as exc:
            if "brak_statkow" in str(exc):
                logger.info("Alarm FS: %s — brak statków do ewakuacji.", name)
                if not plan.get("started"):
                    _notify(f"Alarm FS: {name} — brak statków do ewakuacji.")
                live = dict(plan)
                live["no_ships"] = True
                _finish_wave(eid, live, fleets, now=now, sweep=sweep)
                return
            last_exc = exc
            logger.debug("Alarm FS: próba %s/%s — %s", attempt, _SEND_TRIES, exc)
            if attempt < _SEND_TRIES:
                human_delay(1.6, 0.4)

    if last_exc is not None:
        _notify(
            f"Alarm FS BŁĄD: {name} → {target.get('name')} — {last_exc}",
            ping=True,
        )
        mark_retry(eid, now=now)
        return

    live = dict(plan)
    live["target"] = dict(target)
    live["waves_sent"] = int(plan.get("waves_sent") or 0) + 1
    live["no_ships"] = False
    if origin.get("is_moon") and target.get("is_moon"):
        try:
            from backend.bot.game.account.hub_resolve import remember_hub_fs

            eta = time.time() + float(target.get("flight_s") or 0)
            remember_hub_fs(str(target.get("id") or ""), eta)
        except Exception as exc:
            logger.debug("alarm fs hub_fs: %s", exc)
    try:
        from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now

        refresh_eventlist_now(page)
    except Exception as exc:
        logger.debug("alarm fs eventlist: %s", exc)

    from backend.bot.game.fleet_watch.store import format_eta, get_live_snapshot

    fresh = fleets
    try:
        fresh = list(get_live_snapshot().get("fleets") or []) or fleets
    except Exception:
        fresh = fleets
    _finish_wave(eid, live, fresh, now=time.time(), sweep=sweep)

    eta_atk = max(0, int(plan.get("arrival_time") or 0) - int(time.time()))
    wave_n = int(live.get("waves_sent") or 1)
    _notify(
        "Alarm FS fala %s: %s [%s] → %s [%s] | %s%% | lot %s | ETA ataku %s"
        % (
            wave_n,
            name,
            coords_text(origin),
            target.get("name"),
            target.get("coords"),
            int(target.get("speed_percent") or 100),
            format_eta(int(target.get("flight_s") or 0)),
            format_eta(eta_atk),
        )
    )


def poll_alarm_from_page(page) -> bool:
    """
    Odczyt eventlisty w trakcie fali ekspo / dosyłu.
    True = jest aktywny atak, trzeba przerwać wysyłkę.
    """
    if not _alarm_runtime_on():
        return False
    if page is None:
        return False
    try:
        from backend.bot.game.fleet_watch.parser import parse_event_fleets_from_page
        from backend.bot.game.fleet_watch.store import (
            get_live_snapshot,
            has_any_fleets,
            save_fleets,
            sync_live_fleets,
        )

        parsed = parse_event_fleets_from_page(page)
        if parsed.get("ready"):
            fleets = list(parsed.get("fleets") or [])
            if fleets and has_any_fleets():
                sync_live_fleets(fleets, page=page)
            elif fleets:
                save_fleets(fleets, source="live", page=page)
    except Exception as exc:
        logger.debug("alarm fs poll DOM: %s", exc)

    snap = get_live_snapshot()
    fleets = list(snap.get("fleets") or [])
    objects = own_objects()
    sync_alarm_plans(fleets, objects)
    return bool(_attacked_ids)


def tick_alarm_fs(context) -> None:
    """Wysoki priorytet: plany z live flot, pauza ekspo/dosył, ucieczka w oknie."""
    page = find_game_page(context)
    tick_alarm_fs_on_page(page)


def tick_alarm_fs_on_page(page) -> None:
    """Ta sama ucieczka, gdy wołane z fali ekspo (mamy już page)."""
    global _busy

    if not _alarm_runtime_on():
        _attacked_ids.clear()
        return
    if _busy:
        return

    from backend.bot.game.fleet_watch.store import get_live_snapshot

    snap = get_live_snapshot()
    fleets = list(snap.get("fleets") or [])
    objects = own_objects()
    sync_alarm_plans(fleets, objects)

    due = due_plans()
    if not due:
        return

    if page is None:
        return
    try:
        url = str(page.url or "")
    except Exception:
        return
    if not is_game_url(url):
        return

    _busy = True
    try:
        control.set_state(STATE_RUNNING, "alarm FS — ucieczka")
        _execute_plan(page, due[0], objects, fleets)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("Alarm FS: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False


# eksport dla testów ładunku (ta sama funkcja co fallback UI)
__all__ = [
    "alarm_fs_busy",
    "allowed_moon_speeds",
    "attacked_object_ids",
    "collect_alarm_attacks",
    "dispatch_dest_blocked",
    "dispatch_paused_by_alarm",
    "due_plans",
    "expeditions_paused_by_alarm",
    "is_alarm_attack",
    "match_attacked_object",
    "movable_ships",
    "own_objects",
    "pick_fs_target",
    "plan_load_dkm",
    "reset_alarm_fs_state",
    "roll_flee_at",
    "schedule_followup_wave",
    "sync_alarm_plans",
    "tick_alarm_fs",
    "next_return_wave_at",
    "own_landing_etas",
    "returning_count_before_attack",
    "fs_deuterium_reserve",
]
