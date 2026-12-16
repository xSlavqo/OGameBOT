"""
Trwałe czasy tras flot → runtime/fleet_trips.json.

Cel: wylot / dolot / eksplo / powrót przeżywają restart;
paski i skala linii w panelu nie skaczą od zera.
"""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic

# OGameBOT/: …/fleet_watch/trip_memory.py → parents[4]
PROJECT_DIR = Path(__file__).resolve().parents[4]
TRIPS_PATH = PROJECT_DIR / "runtime" / "fleet_trips.json"

# po zniknięciu z eventlisty — nie kasuj od razu
_GRACE_S = 180

_lock = threading.RLock()
_cache: dict[str, dict[str, Any]] = {}
_loaded = False


def is_life_search(fleet: dict[str, Any]) -> bool:
    """Wyszukaj formy życia (misja 18) — tam i z powrotem, także przyjazna."""
    if int(fleet.get("mission_type") or 0) == 18:
        return True
    text = f"{fleet.get('mission_title') or ''} {fleet.get('mission_label') or ''}".lower()
    return "formy życia" in text or "formy zycia" in text


def own_trip_key(fleet: dict[str, Any]) -> str:
    """misja|start|cel|kotwica — kotwica (id powrotu) rozdziela floty na ten sam cel."""
    mission = str(int(fleet.get("mission_type") or 0))
    origin = str(fleet.get("origin_coords") or "")
    dest = str(fleet.get("dest_coords") or "")
    parts = [mission, origin, dest]
    anchor = str(fleet.get("trip_anchor") or "")
    if anchor:
        parts.append(anchor)
    return "|".join(parts)


def _event_num(fleet: dict[str, Any]) -> int:
    try:
        return int(str(fleet.get("event_id") or "").strip())
    except ValueError:
        return 0


def group_own_fleets(
    fleets: list[dict[str, Any]],
) -> tuple[dict[str, dict[str, Any]], list[str], list[dict[str, Any]]]:
    """
    Własne wiersze eventlisty → jedna grupa na flotę.

    Gra nadaje wierszom jednej floty kolejne id:
    ekspo: dolot n, eksplo n+1, powrót n+2; inne misje: lot n, powrót n+1.
    Kotwica = id powrotu (przy braku (R) — przewidywane id powrotu).
    Ustawia fleet["trip_anchor"]; zwraca (groups, order, foreign).
    """
    foreign: list[dict[str, Any]] = []
    own: list[dict[str, Any]] = []
    for f in fleets:
        # własne oraz przyjazne „formy życia” — para dolot + (R)
        if f.get("is_own", True) or is_life_search(f):
            own.append(f)
        else:
            foreign.append(f)

    # id powrotów / lotów w obrębie tej samej misji i trasy
    rets: dict[str, set[int]] = {}
    outs: dict[str, set[int]] = {}
    for f in own:
        n = _event_num(f)
        if n <= 0:
            continue
        bucket = own_trip_key({**f, "trip_anchor": ""})
        (rets if f.get("return_flight") else outs).setdefault(bucket, set()).add(n)

    for f in own:
        n = _event_num(f)
        if n <= 0:
            f["trip_anchor"] = ""
            continue
        if f.get("return_flight"):
            f["trip_anchor"] = str(n)
            continue
        bucket = own_trip_key({**f, "trip_anchor": ""})
        b_rets = rets.get(bucket) or set()
        b_outs = outs.get(bucket) or set()
        expo = int(f.get("mission_type") or 0) == 15
        if n + 1 in b_rets:
            anchor = n + 1
        elif expo and n + 2 in b_rets:
            anchor = n + 2
        elif expo and n + 1 in b_outs:
            # dolot z widocznym eksplo, bez (R) w DOM
            anchor = n + 2
        else:
            anchor = n + 1
        f["trip_anchor"] = str(anchor)

    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for f in own:
        key = own_trip_key(f)
        if key not in groups:
            groups[key] = {"outs": [], "ret": None}
            order.append(key)
        if f.get("return_flight"):
            prev = groups[key]["ret"]
            if prev is None or int(f.get("arrival_time") or 0) < int(
                prev.get("arrival_time") or 0
            ):
                groups[key]["ret"] = f
        else:
            groups[key]["outs"].append(f)
    return groups, order, foreign


def foreign_trip_key(fleet: dict[str, Any]) -> str:
    eid = str(fleet.get("event_id") or "").strip()
    if eid:
        return f"foreign|{eid}"
    return "|".join(
        [
            "foreign",
            str(int(fleet.get("mission_type") or 0)),
            str(fleet.get("origin_coords") or ""),
            str(fleet.get("dest_coords") or ""),
            str(int(fleet.get("arrival_time") or 0)),
        ]
    )


def get_record(key: str) -> dict[str, Any] | None:
    """Odczyt rekordu (cache; przy starcie ładuje JSON)."""
    if not key:
        return None
    with _lock:
        _ensure_loaded()
        row = _cache.get(key)
        return dict(row) if row else None


def sync_from_fleets(fleets: list[dict[str, Any]], now: int | None = None) -> None:
    """
    Zsynchronizuj JSON z bieżącą listą eventów:
    match → uzupełnij arrival/event_id → wylicz wylot z powrotu → cleanup.
    """
    ts = int(now if now is not None else time.time())
    with _lock:
        _ensure_loaded()
        trips = {k: dict(v) for k, v in _cache.items()}
        active: set[str] = set()

        groups, order, foreign = group_own_fleets(fleets)
        for key in order:
            g = groups[key]
            rec = trips.get(key) or _blank_own(key, g)
            _apply_own(rec, g["outs"], g["ret"], ts)
            trips[key] = rec
            active.add(key)

        for f in foreign:
            key = foreign_trip_key(f)
            rec = trips.get(key) or _blank_foreign(key, f)
            _apply_foreign(rec, f, ts)
            trips[key] = rec
            active.add(key)

        for key in list(trips.keys()):
            if key in active:
                continue
            if _expired(trips[key], ts):
                del trips[key]

        _cache.clear()
        _cache.update(trips)
        save_file_atomic(TRIPS_PATH, {"trips": trips})


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    raw = load_file(TRIPS_PATH)
    trips = raw.get("trips") if isinstance(raw, dict) else {}
    if isinstance(trips, dict):
        for key, row in trips.items():
            if isinstance(row, dict):
                _cache[str(key)] = dict(row)
    _loaded = True


def _blank_own(key: str, group: dict[str, Any]) -> dict[str, Any]:
    sample = (group.get("outs") or [None])[0] or group.get("ret") or {}
    return {
        "key": key,
        "mission_type": int(sample.get("mission_type") or 0),
        "relation": str(sample.get("relation") or "own"),
        "origin_coords": str(sample.get("origin_coords") or ""),
        "dest_coords": str(sample.get("dest_coords") or ""),
        "event_ids": [],
        "depart_at": 0,
        "out_at": 0,
        "hold_at": 0,
        "ret_at": 0,
        "out_dur_s": 0,
        "hold_dur_s": 0,
        "ret_dur_s": 0,
        "updated_at": 0,
    }


def _blank_foreign(key: str, fleet: dict[str, Any]) -> dict[str, Any]:
    return {
        "key": key,
        "mission_type": int(fleet.get("mission_type") or 0),
        "relation": str(fleet.get("relation") or "friendly"),
        "origin_coords": str(fleet.get("origin_coords") or ""),
        "dest_coords": str(fleet.get("dest_coords") or ""),
        "event_ids": [],
        "depart_at": 0,
        "out_at": 0,
        "hold_at": 0,
        "ret_at": 0,
        "out_dur_s": 0,
        "hold_dur_s": 0,
        "ret_dur_s": 0,
        "updated_at": 0,
    }


def _apply_own(
    rec: dict[str, Any],
    outs: list[dict[str, Any]],
    ret: dict[str, Any] | None,
    now: int,
) -> None:
    outs_sorted = sorted(outs, key=lambda x: int(x.get("arrival_time") or 0))
    mission = int(rec.get("mission_type") or 0)
    if outs_sorted:
        mission = int(outs_sorted[0].get("mission_type") or mission)
    elif ret is not None:
        mission = int(ret.get("mission_type") or mission)
    rec["mission_type"] = mission
    sample = outs_sorted[0] if outs_sorted else ret or {}
    rec["relation"] = str(sample.get("relation") or rec.get("relation") or "own")

    ids = {str(x) for x in (rec.get("event_ids") or []) if x}
    for f in outs_sorted:
        _touch_meta(rec, f, ids)
    if ret is not None:
        _touch_meta(rec, ret, ids)
    rec["event_ids"] = sorted(ids)

    if mission == 15:
        _apply_expo(rec, outs_sorted, ret, now)
    else:
        _apply_round_trip(rec, outs_sorted, ret, now)

    rec["updated_at"] = now


def _apply_expo(
    rec: dict[str, Any],
    outs: list[dict[str, Any]],
    ret: dict[str, Any] | None,
    now: int,
) -> None:
    out_f = outs[0] if outs else None
    hold_f = outs[1] if len(outs) >= 2 else None

    # jeden outbound + powrót → ten outbound to eksplo (dolot zniknął)
    if out_f is not None and hold_f is None and ret is not None:
        hold_f = out_f
        out_f = None

    if out_f is not None:
        arr = int(out_f.get("arrival_time") or 0)
        if arr > 0:
            rec["out_at"] = arr
            _seed_leg_duration(rec, "out_dur_s", arr, now, out_f)

    if hold_f is not None:
        arr = int(hold_f.get("arrival_time") or 0)
        if arr > 0:
            rec["hold_at"] = arr
            _seed_leg_duration(rec, "hold_dur_s", arr, now, hold_f)

    if ret is not None:
        arr = int(ret.get("arrival_time") or 0)
        if arr > 0:
            rec["ret_at"] = arr
            _seed_leg_duration(rec, "ret_dur_s", arr, now, ret)

    out_at = int(rec.get("out_at") or 0)
    hold_at = int(rec.get("hold_at") or 0)
    ret_at = int(rec.get("ret_at") or 0)

    # dokładna długość eksplo = hold_at - out_at
    # (za krótkie gap = zły pomiar ETA, nie prawdziwa eksplo — bierz default)
    default_hold = _default_hold_s()
    if out_at > 0 and hold_at > out_at:
        gap = hold_at - out_at
        if gap >= max(300, default_hold // 4):
            rec["hold_dur_s"] = gap
        else:
            rec["hold_dur_s"] = max(int(rec.get("hold_dur_s") or 0), default_hold)
            rec["out_at"] = hold_at - int(rec["hold_dur_s"])
            out_at = int(rec["out_at"])
    elif hold_at > 0 and int(rec.get("hold_dur_s") or 0) < max(300, default_hold // 4):
        rec["hold_dur_s"] = default_hold

    # symetria: czas dolotu = czas powrotu
    flight_dur = 0
    if ret_at > 0 and hold_at > 0 and ret_at > hold_at:
        flight_dur = ret_at - hold_at
    elif ret_at > 0 and out_at > 0 and ret_at > out_at and hold_at <= 0:
        # brak hold w DOM — lot ≈ ret - out tylko gdy to nie ekspo hold gap
        flight_dur = int(rec.get("ret_dur_s") or 0) or int(rec.get("out_dur_s") or 0)

    if flight_dur > 0:
        rec["out_dur_s"] = flight_dur
        rec["ret_dur_s"] = flight_dur
        if out_at > 0:
            rec["depart_at"] = out_at - flight_dur
        elif hold_at > 0:
            hold_dur = int(rec.get("hold_dur_s") or 0) or default_hold
            if hold_dur < max(300, default_hold // 4):
                hold_dur = default_hold
            out_at = hold_at - hold_dur
            if out_at > 0:
                rec["out_at"] = out_at
                rec["hold_dur_s"] = hold_dur
                rec["depart_at"] = out_at - flight_dur
        elif ret_at > 0:
            hold_dur = int(rec.get("hold_dur_s") or 0) or default_hold
            if hold_dur < max(300, default_hold // 4):
                hold_dur = default_hold
            hold_at = ret_at - flight_dur
            out_at = hold_at - hold_dur
            if hold_at > 0:
                rec["hold_at"] = hold_at
            if out_at > 0:
                rec["out_at"] = out_at
                rec["depart_at"] = out_at - flight_dur
            rec["hold_dur_s"] = hold_dur

    # bez powrotu — wylot z pierwszego ETA dolotu
    if not rec.get("depart_at") and out_at > 0:
        dur = int(rec.get("out_dur_s") or 0)
        if dur > 0:
            rec["depart_at"] = out_at - dur


def _apply_round_trip(
    rec: dict[str, Any],
    outs: list[dict[str, Any]],
    ret: dict[str, Any] | None,
    now: int,
) -> None:
    out_f = outs[0] if outs else None
    if out_f is not None:
        arr = int(out_f.get("arrival_time") or 0)
        if arr > 0:
            rec["out_at"] = arr
            _seed_leg_duration(rec, "out_dur_s", arr, now, out_f)
        rec["origin_coords"] = str(out_f.get("origin_coords") or rec.get("origin_coords") or "")
        rec["dest_coords"] = str(out_f.get("dest_coords") or rec.get("dest_coords") or "")

    if ret is not None:
        arr = int(ret.get("arrival_time") or 0)
        if arr > 0:
            rec["ret_at"] = arr
            _seed_leg_duration(rec, "ret_dur_s", arr, now, ret)
        if not outs:
            # (R) w DOM: origin=dom, dest=cel — jak outbound
            rec["origin_coords"] = str(ret.get("origin_coords") or rec.get("origin_coords") or "")
            rec["dest_coords"] = str(ret.get("dest_coords") or rec.get("dest_coords") or "")

    out_at = int(rec.get("out_at") or 0)
    ret_at = int(rec.get("ret_at") or 0)

    flight_dur = 0
    if ret_at > 0 and out_at > 0 and ret_at > out_at:
        flight_dur = ret_at - out_at
    elif ret_at > 0:
        flight_dur = max(int(rec.get("ret_dur_s") or 0), int(rec.get("out_dur_s") or 0))

    if flight_dur > 0:
        rec["out_dur_s"] = flight_dur
        rec["ret_dur_s"] = flight_dur
        if out_at > 0:
            rec["depart_at"] = out_at - flight_dur
        elif ret_at > 0:
            # sam powrót: dolot już był — odtwórz out_at
            out_at = ret_at - flight_dur
            if out_at > 0:
                rec["out_at"] = out_at
                rec["depart_at"] = out_at - flight_dur

    if not rec.get("depart_at") and out_at > 0:
        dur = int(rec.get("out_dur_s") or 0)
        if dur > 0:
            rec["depart_at"] = out_at - dur


def _apply_foreign(rec: dict[str, Any], fleet: dict[str, Any], now: int) -> None:
    arr = int(fleet.get("arrival_time") or 0)
    eta = max(0, arr - now) if arr else 0
    ids = {str(x) for x in (rec.get("event_ids") or []) if x}
    _touch_meta(rec, fleet, ids)
    rec["event_ids"] = sorted(ids)
    rec["relation"] = str(fleet.get("relation") or rec.get("relation") or "friendly")
    rec["origin_coords"] = str(fleet.get("origin_coords") or "")
    rec["dest_coords"] = str(fleet.get("dest_coords") or "")
    if arr > 0:
        rec["out_at"] = arr
        dur = max(
            int(rec.get("out_dur_s") or 0),
            eta,
            int(fleet.get("leg_duration_s") or 0),
        )
        if dur > 0:
            rec["out_dur_s"] = dur
            rec["depart_at"] = arr - dur
    rec["updated_at"] = now


def _touch_meta(rec: dict[str, Any], fleet: dict[str, Any], ids: set[str]) -> None:
    eid = str(fleet.get("event_id") or "").strip()
    if eid and not eid.startswith("synth-"):
        ids.add(eid)
    if not rec.get("origin_coords"):
        rec["origin_coords"] = str(fleet.get("origin_coords") or "")
    if not rec.get("dest_coords"):
        rec["dest_coords"] = str(fleet.get("dest_coords") or "")


def _seed_leg_duration(
    rec: dict[str, Any],
    field: str,
    arrival: int,
    now: int,
    fleet: dict[str, Any] | None = None,
) -> None:
    eta = max(0, arrival - now) if arrival else 0
    prev = int(rec.get(field) or 0)
    from_fleet = int((fleet or {}).get("leg_duration_s") or 0)
    rec[field] = max(prev, eta, from_fleet)


def _default_hold_s() -> int:
    try:
        from backend.bot.core.state.settings import settings

        hours = max(1, min(4, int(settings.expedition_duration_h or 1)))
        return hours * 3600
    except Exception:
        return 3600


def _expired(rec: dict[str, Any], now: int) -> bool:
    times = [
        int(rec.get("out_at") or 0),
        int(rec.get("hold_at") or 0),
        int(rec.get("ret_at") or 0),
    ]
    latest = max(times) if times else 0
    if latest <= 0:
        updated = int(rec.get("updated_at") or 0)
        return updated > 0 and now - updated > _GRACE_S
    return now >= latest + _GRACE_S
