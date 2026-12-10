"""
Rejestr własnych lotów ekspo.

Bot nadaje ID, pamięta skład przy wysyłce, porównuje z powrotem
(statki ±, surowce) i wykrywa utratę całej floty.
Zakończone loty → runtime/expo_flights.json (bilans w panelu).
"""

from __future__ import annotations

import secrets
import threading
import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.game.expeditions.compose import SHIP_META

# krótkie etykiety w panelu
SHIP_LABELS = {sid: meta["short"] for sid, meta in SHIP_META.items()}

# nazwy z tooltipa eventlisty → id
_TIP_NAME_TO_ID: dict[str, int] = {
    meta["label"].lower(): sid for sid, meta in SHIP_META.items()
}
_TIP_NAME_TO_ID.update(
    {
        "maly transporter": 202,
        "duzy transporter": 203,
        "lekki mysliwiec": 204,
        "ciezki mysliwiec": 205,
        "sonda": 210,
        "pathfinder": 219,
        "explorer": 219,
        "gwiazda smierci": 214,
        "okret wojenny": 207,
    }
)

# …/expeditions/flights.py → parents[4] = root projektu
PROJECT_DIR = Path(__file__).resolve().parents[4]
FLIGHTS_PATH = PROJECT_DIR / "runtime" / "expo_flights.json"

_RECENT_MAX = 100
_LOSS_GRACE_S = 90

_lock = threading.RLock()
_active: dict[str, dict[str, Any]] = {}
_recent: list[dict[str, Any]] = []
_loaded = False


def register_sent(
    *,
    composition: dict[int, int],
    galaxy: int,
    system: int,
    origin_coords: str = "",
) -> str:
    """Po udanej wysyłce — nowe ID lotu + skład wyjściowy."""
    dest = f"{int(galaxy)}:{int(system)}:16"
    ships = _normalize_id_ships(composition)
    flight_id = _new_id()
    row = {
        "flight_id": flight_id,
        "status": "active",
        "sent_at": int(time.time()),
        "dest_coords": dest,
        "origin_coords": str(origin_coords or ""),
        "ships_sent": ships,
        "ships_return": {},
        "ships_delta": {},
        "cargo": {},
        "hold_end_at": 0,
        "return_end_at": 0,
        "flight_dur_s": 0,
        "saw_return": False,
        "linked": False,
        "outcome": "",
    }
    with _lock:
        _active[flight_id] = row
    return flight_id


def sync_with_trips(trips: list[dict[str, Any]], *, source: str = "live") -> None:
    """Dopnij aktywne loty do tras ekspo; policz delty; wykryj utratę."""
    now = int(time.time())
    expo = [
        t
        for t in (trips or [])
        if t.get("is_own", True) and int(t.get("mission_type") or 0) == 15
    ]
    by_dest: dict[str, list[dict[str, Any]]] = {}
    for t in expo:
        dest = _norm_coords(t.get("dest_coords"))
        if dest:
            by_dest.setdefault(dest, []).append(t)

    with _lock:
        claimed: set[str] = set()
        for flight_id, fl in list(_active.items()):
            if fl.get("status") != "active":
                continue
            dest = _norm_coords(fl.get("dest_coords"))
            trip = _pick_trip(by_dest.get(dest) or [], claimed, fl)
            if trip is not None:
                _update_from_trip(fl, trip, now)
                claimed.add(str(trip.get("trip_id") or id(trip)))
            elif source == "live":
                _maybe_mark_lost(fl, now)

        finished = [
            fid for fid, fl in _active.items() if fl.get("status") in ("returned", "lost")
        ]
        if finished:
            _ensure_loaded()
            for fid in finished:
                row = _active.pop(fid)
                row["finished_at"] = now
                _recent.insert(0, dict(row))
            del _recent[_RECENT_MAX:]
            _persist()


def attach_to_trips(trips: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Doklej flight_id / skład / delty do tras ekspo w snapshotcie."""
    with _lock:
        by_dest: dict[str, dict[str, Any]] = {}
        for fl in _active.values():
            if fl.get("status") != "active":
                continue
            dest = _norm_coords(fl.get("dest_coords"))
            if dest and dest not in by_dest:
                by_dest[dest] = fl

        out: list[dict[str, Any]] = []
        for t in trips or []:
            row = dict(t)
            if (
                row.get("is_own", True)
                and int(row.get("mission_type") or 0) == 15
            ):
                fl = by_dest.get(_norm_coords(row.get("dest_coords")))
                if fl:
                    row.update(_public_fields(fl))
            out.append(row)
        return out


def get_recent_flights() -> list[dict[str, Any]]:
    with _lock:
        _ensure_loaded()
        return [_public_fields(r) for r in _recent]


def get_expo_stats() -> dict[str, Any]:
    """
    Bilans zakończonych ekspo: suma ships_delta + cargo.
    Wysyłka vs powrót (utrata całej floty = −skład wysłany).
    """
    with _lock:
        _ensure_loaded()
        rows = [dict(r) for r in _recent]

    ships_delta: dict[str, int] = {}
    cargo_sum: dict[str, int] = {}
    returned = 0
    lost = 0
    ship_loss = 0
    ship_gain = 0
    with_loot = 0

    for fl in rows:
        status = str(fl.get("status") or "")
        outcome = str(fl.get("outcome") or "")
        if status == "lost" or outcome == "total_loss":
            lost += 1
        else:
            returned += 1
        if outcome == "ship_loss":
            ship_loss += 1
        elif outcome == "ship_gain":
            ship_gain += 1

        cargo = fl.get("cargo") or {}
        if isinstance(cargo, dict) and any(int(v or 0) > 0 for v in cargo.values()):
            with_loot += 1
            for name, amount in cargo.items():
                n = int(amount or 0)
                if n:
                    cargo_sum[str(name)] = cargo_sum.get(str(name), 0) + n

        for sid, n in _coerce_to_ids(fl.get("ships_delta") or {}).items():
            if not n:
                continue
            label = SHIP_LABELS.get(sid, str(sid))
            ships_delta[label] = ships_delta.get(label, 0) + int(n)

    return {
        "flights": len(rows),
        "returned": returned,
        "lost": lost,
        "ship_loss": ship_loss,
        "ship_gain": ship_gain,
        "with_loot": with_loot,
        "ships_delta": {
            k: ships_delta[k]
            for k in sorted(ships_delta.keys())
            if ships_delta[k]
        },
        "cargo": {
            k: cargo_sum[k]
            for k in ("Metal", "Kryształ", "Deuter", "Pożywienie")
            if cargo_sum.get(k)
        },
    }


def ships_to_labels(ships: dict[Any, Any] | None) -> dict[str, int]:
    """{id|nazwa → n} → {MT: n, …} tylko >0."""
    ids = _coerce_to_ids(ships or {})
    return {
        SHIP_LABELS.get(sid, str(sid)): n
        for sid, n in sorted(ids.items())
        if n > 0
    }


def _public_fields(fl: dict[str, Any]) -> dict[str, Any]:
    sent = _normalize_id_ships(fl.get("ships_sent") or {})
    ret = _normalize_id_ships(fl.get("ships_return") or {})
    delta = _coerce_to_ids(fl.get("ships_delta") or {})
    return {
        "flight_id": fl.get("flight_id"),
        "flight_status": fl.get("status"),
        "flight_outcome": fl.get("outcome") or "",
        "ships_sent": ships_to_labels(sent),
        "ships_return": ships_to_labels(ret) if ret else {},
        "ships_delta": {
            SHIP_LABELS.get(sid, str(sid)): n
            for sid, n in sorted(delta.items())
            if n != 0
        },
        "cargo": dict(fl.get("cargo") or {}),
        "dest_coords": fl.get("dest_coords") or "",
        "sent_at": int(fl.get("sent_at") or 0),
    }


def _update_from_trip(fl: dict[str, Any], trip: dict[str, Any], now: int) -> None:
    fl["linked"] = True
    if not fl.get("origin_coords"):
        fl["origin_coords"] = str(trip.get("origin_coords") or "")

    hold = trip.get("hold") or {}
    ret = trip.get("return")
    out = trip.get("outbound") or {}

    hold_end = int(hold.get("arrival_time") or 0)
    if hold_end > 0:
        fl["hold_end_at"] = hold_end

    if ret:
        fl["saw_return"] = True
        ret_end = int(ret.get("arrival_time") or 0)
        if ret_end > 0:
            fl["return_end_at"] = ret_end
        if hold_end > 0 and ret_end > hold_end:
            fl["flight_dur_s"] = ret_end - hold_end

        tip_ships = _coerce_to_ids(
            trip.get("ships_return") or trip.get("ships") or {}
        )
        cargo = dict(trip.get("cargo") or {})
        if tip_ships:
            fl["ships_return"] = tip_ships
            fl["ships_delta"] = _delta(fl.get("ships_sent") or {}, tip_ships)
        # nie kasuj już zapisanego łupu pustym tipem przy phase=done
        if cargo:
            fl["cargo"] = cargo
        elif not fl.get("cargo"):
            fl["cargo"] = {}

        # zamknij dopiero po lądowaniu (trasa phase=done)
        if str(trip.get("phase") or "") == "done":
            _finish_returned(fl)
    else:
        # dolot/eksplo: zapamiętaj czas lotu z dolotu jeśli znamy wylot
        out_end = int(out.get("arrival_time") or 0)
        if out_end > 0 and int(fl.get("sent_at") or 0) > 0:
            dur = out_end - int(fl["sent_at"])
            if dur > 0 and not fl.get("flight_dur_s"):
                fl["flight_dur_s"] = dur


def _finish_returned(fl: dict[str, Any]) -> None:
    fl["status"] = "returned"
    delta = fl.get("ships_delta") or {}
    cargo = fl.get("cargo") or {}
    if any(int(v) < 0 for v in delta.values()):
        fl["outcome"] = "ship_loss"
    elif any(int(v) > 0 for v in delta.values()):
        fl["outcome"] = "ship_gain"
    elif any(int(v) > 0 for v in cargo.values()):
        fl["outcome"] = "resources"
    else:
        fl["outcome"] = "ok"


def _maybe_mark_lost(fl: dict[str, Any], now: int) -> None:
    """Brak trasy w live — utrata, gdy minął oczekiwany powrót bez eventu return."""
    if fl.get("saw_return"):
        # widzieliśmy powrót, zniknął z listy → normalny koniec
        if fl.get("ships_return"):
            _finish_returned(fl)
        else:
            fl["status"] = "returned"
            fl["outcome"] = "ok"
        return

    if not fl.get("linked"):
        # nigdy nie złapaliśmy w eventliście — nie krzycz „utrata” od razu
        if now - int(fl.get("sent_at") or 0) > 8 * 3600:
            fl["status"] = "lost"
            fl["outcome"] = "total_loss"
            fl["ships_return"] = {}
            fl["ships_delta"] = {
                sid: -n for sid, n in (fl.get("ships_sent") or {}).items() if n
            }
        return

    hold_end = int(fl.get("hold_end_at") or 0)
    flight_dur = int(fl.get("flight_dur_s") or 0)
    if hold_end <= 0:
        return
    # bez znanego czasu lotu: zakładaj min. 1 h na powrót
    expect_home = hold_end + max(flight_dur, 3600) + _LOSS_GRACE_S
    if now < expect_home:
        return

    fl["status"] = "lost"
    fl["outcome"] = "total_loss"
    fl["ships_return"] = {}
    fl["ships_delta"] = {
        sid: -int(n) for sid, n in (fl.get("ships_sent") or {}).items() if int(n) > 0
    }
    fl["cargo"] = {}


def _pick_trip(
    candidates: list[dict[str, Any]],
    claimed: set[str],
    fl: dict[str, Any],
) -> dict[str, Any] | None:
    free = [
        t
        for t in candidates
        if str(t.get("trip_id") or id(t)) not in claimed
    ]
    if not free:
        return None
    # jeden cel :16 = jedna ekspo; przy remisie najbliższy sent_at
    sent_at = int(fl.get("sent_at") or 0)

    def score(t: dict[str, Any]) -> tuple[int, int]:
        out = t.get("outbound") or {}
        arr = int(out.get("arrival_time") or 0)
        return (abs(arr - sent_at) if arr and sent_at else 0, arr)

    free.sort(key=score)
    return free[0]


def _delta(sent: dict[int, int], returned: dict[int, int]) -> dict[int, int]:
    """
    Różnica tylko dla typów widocznych w powrocie.
    Brak typu w tipie ≠ strata (tip bywa niekompletny).
    """
    out: dict[int, int] = {}
    for sid, ret_n in returned.items():
        d = int(ret_n) - int(sent.get(sid) or 0)
        if d:
            out[sid] = d
    return out


def _normalize_id_ships(raw: dict[Any, Any] | None) -> dict[int, int]:
    return {sid: n for sid, n in _coerce_to_ids(raw or {}).items() if n > 0}


def _coerce_to_ids(raw: dict[Any, Any]) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, val in (raw or {}).items():
        n = int(val or 0)
        if n == 0 and val != 0:
            continue
        sid = _key_to_id(key)
        if sid is None:
            continue
        out[sid] = out.get(sid, 0) + n
    return out


def _key_to_id(key: Any) -> int | None:
    if isinstance(key, int):
        return key if key in SHIP_LABELS or key in SHIP_META else key
    text = str(key or "").strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    # etykieta MT/DT
    for sid, label in SHIP_LABELS.items():
        if text.upper() == label.upper():
            return sid
    norm = (
        text.lower()
        .replace("ł", "l")
        .replace("ó", "o")
        .replace("ś", "s")
        .replace("ż", "z")
        .replace("ź", "z")
        .replace("ć", "c")
        .replace("ń", "n")
        .replace("ą", "a")
        .replace("ę", "e")
    )
    if norm in _TIP_NAME_TO_ID:
        return _TIP_NAME_TO_ID[norm]
    # oryginalny PL bez transliteracji
    low = text.lower()
    if low in _TIP_NAME_TO_ID:
        return _TIP_NAME_TO_ID[low]
    return None


def _norm_coords(value: Any) -> str:
    text = str(value or "").strip()
    text = text.replace("[", "").replace("]", "")
    parts = text.split(":")
    if len(parts) != 3:
        return text
    try:
        return f"{int(parts[0])}:{int(parts[1])}:{int(parts[2])}"
    except ValueError:
        return text


def _new_id() -> str:
    return f"E-{secrets.token_hex(2).upper()}"


def _ensure_loaded() -> None:
    global _loaded
    if _loaded:
        return
    raw = load_file(FLIGHTS_PATH)
    rows = raw.get("flights") if isinstance(raw, dict) else None
    if isinstance(rows, list):
        cleaned: list[dict[str, Any]] = []
        for row in rows:
            if isinstance(row, dict) and row.get("flight_id"):
                cleaned.append(dict(row))
        _recent.clear()
        _recent.extend(cleaned[:_RECENT_MAX])
    _loaded = True


def _persist() -> None:
    """Zapisz zakończone loty (wołać pod _lock)."""
    save_file_atomic(
        FLIGHTS_PATH,
        {"flights": [dict(r) for r in _recent]},
    )
