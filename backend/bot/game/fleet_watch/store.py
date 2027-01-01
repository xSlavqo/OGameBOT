"""
Pamięć flot: ostatni udany odczyt eventlisty.

Panel zawsze liczy countdown z arrival_time vs teraz — działa też „z pamięci”.
Lot + powrót → jedna trasa A → B → A.
"""

from __future__ import annotations

import re
import threading
import time
from typing import Any

_lock = threading.RLock()
# Testy: None = czytaj plan dosyłu; lista = udawane czasy startu.
_forced_dispatch_starts: list[float] | None = None
_DISPATCH_LOOKAHEAD_S = 20 * 60
# Dolot już zszedł z eventlisty, a planeta jeszcze nie była odczytana.
_landed_transports: list[dict[str, Any]] = []
_landed_own: list[dict[str, Any]] = []
_snapshot: dict[str, Any] = {
    "updated_at": 0.0,
    "source": "empty",
    "fleets": [],
    "time_delta_ms": 0,
}


def get_snapshot() -> dict[str, Any]:
    """Surowa eventlista z pamięci — bez tras i expo home."""
    with _lock:
        return {
            "updated_at": float(_snapshot.get("updated_at") or 0),
            "source": str(_snapshot.get("source") or "empty"),
            "fleets": [dict(row) for row in (_snapshot.get("fleets") or [])],
            "time_delta_ms": int(_snapshot.get("time_delta_ms") or 0),
        }


def remember_eventlist_time_delta(time_delta_ms: Any) -> None:
    """Zapisz timeDelta z eventlisty (ms): zegar gry minus zegar bota."""
    try:
        value = int(time_delta_ms or 0)
    except (TypeError, ValueError):
        value = 0
    with _lock:
        _snapshot["time_delta_ms"] = value


def get_eventlist_time_delta_ms() -> int:
    with _lock:
        return int(_snapshot.get("time_delta_ms") or 0)


def get_slots() -> dict[str, Any]:
    """Limity floty / ekspo z Account.fleet_slots."""
    from backend.bot.game.account.model import copy_fleet_slots
    from backend.bot.game.account.store import load_account

    return copy_fleet_slots(load_account().fleet_slots)


def get_fleet_key(fleet: dict[str, Any]) -> str:
    return _fleet_key(fleet)


def get_free_fleet_slots(
    *,
    fleet_max: int | None = None,
    fleet_used: int | None = None,
    reserve_fs: int = 1,
) -> int:
    """
    Wolne sloty floty po rezerwie na FS.
    Domyślnie: max z Account, zajęte = własne loty na eventliście.
    """
    slots = get_slots()
    maximum = int(slots.get("fleet_max") or 0) if fleet_max is None else int(fleet_max or 0)
    if fleet_used is None:
        used = count_own_fleet_used()
    else:
        used = max(0, int(fleet_used or 0))
    if maximum <= 0:
        return 0
    free = max(0, maximum - used)
    return max(0, free - max(0, int(reserve_fs or 0)))


def _counts_as_own_slot(fleet: dict[str, Any]) -> bool:
    """Własny slot: zwykła własna flota albo odkrycie FŻ (OGame: przyjazny)."""
    if fleet.get("is_own", True):
        return True
    from backend.bot.game.fleet_watch.trip_memory import is_life_search

    return is_life_search(fleet)


def _own_unique_flights() -> list[dict[str, Any]]:
    """
    Jedna pozycja na lot. TAM + POWRÓT (to samo data-id / kotwica) = 1 slot.
    """
    from backend.bot.game.fleet_watch.trip_memory import group_own_fleets, is_life_search

    rows: list[dict[str, Any]] = []
    for fleet in get_snapshot().get("fleets") or []:
        if not _counts_as_own_slot(fleet):
            continue
        row = dict(fleet)
        if is_life_search(row):
            row["is_own"] = True
        rows.append(row)

    groups, order, _foreign = group_own_fleets(rows)
    out: list[dict[str, Any]] = []
    for key in order:
        group = groups.get(key) or {}
        outs = list(group.get("outs") or [])
        ret = group.get("ret")
        if outs:
            item = dict(outs[0])
            item["return_flight"] = False
        elif ret is not None:
            item = dict(ret)
        else:
            continue
        out.append(item)
    return out


def _own_active_fleets() -> list[dict[str, Any]]:
    return _own_unique_flights()


def count_own_fleet_used() -> int:
    """Ile slotów floty zajmują własne loty (TAM+POWRÓT liczone raz)."""
    return len(_own_unique_flights())


def count_own_mission(mission_type: int) -> int:
    """Ile własnych lotów danej misji jeszcze wisi na eventliście."""
    want = int(mission_type or 0)
    n = 0
    for fleet in _own_active_fleets():
        if int(fleet.get("mission_type") or 0) == want:
            n += 1
    return n


def own_mission_dest_coords(mission_type: int) -> set[str]:
    """Cele własnych lotów danej misji (G:S:P)."""
    want = int(mission_type or 0)
    out: set[str] = set()
    for fleet in _own_active_fleets():
        if int(fleet.get("mission_type") or 0) != want:
            continue
        dest = str(fleet.get("dest_coords") or "").strip()
        dest = dest.replace("[", "").replace("]", "").replace(" ", "")
        if dest:
            out.add(dest)
    return out


def set_forced_dispatch_starts(starts: list[float] | None) -> None:
    """Testy: None = plan z gry; lista = udawane starty dosyłu (unix)."""
    global _forced_dispatch_starts
    if starts is None:
        _forced_dispatch_starts = None
        return
    _forced_dispatch_starts = [float(x) for x in starts]


def get_surplus_discovery_slots(account, settings) -> int:
    """
    Nadwyżka slotów na falę odkryć FŻ (misja 18).
    Poprzednia fala musi wrócić w całości. Zostaje 1 slot na Alarm FS
    i niewysłane ekspo. Rezerwa dosyłu (% planet, min. 2) tylko gdy
    dosył leci albo startuje w ciągu 20 min; inaczej 0.
    """
    if count_own_mission(18) > 0:
        return 0

    limits = discovery_slot_limits(account, settings)
    surplus = (
        int(limits["fleet_max"])
        - int(limits["fleet_used"])
        - 1
        - int(limits["unsent_expo_slots"])
        - int(limits["dispatch_reserve"])
    )
    cap = max(0, int(getattr(settings, "lf_discovery_max_slots", 15) or 0))
    return max(0, min(surplus, cap))


def discovery_slot_limits(account, settings) -> dict[str, int]:
    """Limity fali odkryć: max, zajęte, niewysłane ekspo, rezerwa dosyłu."""
    import math

    slots = get_slots()
    fleet_max = int(slots.get("fleet_max") or 0)
    fleet_used = count_own_fleet_used()
    expedition_max = int(slots.get("expedition_max") or 0)
    expedition_used = count_own_mission(15)

    unsent_expo_slots = 0
    if bool(getattr(settings, "expedition_enabled", False)):
        unsent_expo_slots = max(0, expedition_max - expedition_used)

    pending_dispatch_slots = 0
    for fleet in _own_active_fleets():
        if int(fleet.get("mission_type") or 0) != 3:
            continue
        if fleet.get("return_flight"):
            continue
        pending_dispatch_slots += 1

    pct = int(getattr(settings, "lf_discovery_dispatch_reserve_pct", 50) or 0)
    planets_n = len(getattr(account, "planets", None) or {})
    pct_reserve = max(2, int(math.ceil(planets_n * pct / 100.0))) if planets_n else 2
    if _dispatch_reserve_needed(account, pending_dispatch_slots):
        dispatch_reserve = max(pending_dispatch_slots, pct_reserve)
    else:
        dispatch_reserve = 0
    cap_used = max(0, fleet_max - 1 - unsent_expo_slots - dispatch_reserve)
    return {
        "fleet_max": fleet_max,
        "fleet_used": fleet_used,
        "unsent_expo_slots": unsent_expo_slots,
        "dispatch_reserve": dispatch_reserve,
        "cap_used": cap_used,
        "pending_dispatch_slots": pending_dispatch_slots,
    }


def _dispatch_reserve_needed(account, pending_dispatch_slots: int, now: float | None = None) -> bool:
    """True gdy dosył już leci albo start z planu jest w ciągu 20 min."""
    if int(pending_dispatch_slots or 0) > 0:
        return True
    starts = _planned_dispatch_starts(account, now=now)
    if starts is None:
        return True
    moment = time.time() if now is None else float(now)
    horizon = moment + float(_DISPATCH_LOOKAHEAD_S)
    for start in starts:
        if float(start) <= horizon:
            return True
    return False


def _planned_dispatch_starts(account, now: float | None = None) -> list[float] | None:
    """Czasy startu zaplanowanych dosyłów. None = nie da się odczytać planu."""
    if _forced_dispatch_starts is not None:
        return list(_forced_dispatch_starts)
    try:
        from backend.bot.core.state.settings import settings as live_settings

        if not bool(getattr(live_settings, "dispatch_enabled", False)):
            return []
        from backend.bot.game.account.orchestrator import plan_for_readers

        moment = time.time() if now is None else float(now)
        painted = plan_for_readers(account, who="dosył", now=moment)
        dispatch = painted.get("dispatch") or {}
        starts: list[float] = []
        for row in dispatch.values():
            if not isinstance(row, dict) or row.get("is_hub"):
                continue
            pack_rows = [row]
            follow = row.get("followup")
            if isinstance(follow, dict):
                pack_rows.append(follow)
            for pack in pack_rows:
                send_at = float(pack.get("send_at") or 0)
                if send_at <= 0 and pack.get("can_send"):
                    send_at = moment
                if send_at > 0:
                    starts.append(send_at)
        return starts
    except Exception:
        return None


def save_fleet_slots(*, fleet_max: int, expedition_max: int) -> None:
    """Zapamiętaj max slotów floty / ekspo w Account po skanie fleetdispatch."""
    from backend.bot.game.account.model import copy_fleet_slots
    from backend.bot.game.account.store import mutate_account

    fm = int(fleet_max or 0)
    em = int(expedition_max or 0)

    def _apply(account) -> bool:
        from backend.bot.game.account.freshness import stamp_at_ver

        slots = copy_fleet_slots(account.fleet_slots)
        changed = False
        if fm > 0 and slots["fleet_max"] != fm:
            slots["fleet_max"] = fm
            changed = True
        if em > 0 and slots["expedition_max"] != em:
            slots["expedition_max"] = em
            changed = True
        if changed:
            stamp_at_ver(slots, prev_ver=slots.get("ver"))
            account.fleet_slots = slots
        return changed

    mutate_account(_apply, save=True)


# ostatnie liczniki z fetchEventBox
_eventbox: dict[str, Any] = {
    "hostile": 0,
    "neutral": 0,
    "friendly": 0,
    "updated_at": 0.0,
}


def save_eventbox_counters(counters: dict[str, Any]) -> None:
    """Zapisz liczniki z getAjaxEventbox / fetchEventBox."""
    with _lock:
        _eventbox["hostile"] = int(counters.get("hostile") or 0)
        _eventbox["neutral"] = int(counters.get("neutral") or 0)
        _eventbox["friendly"] = int(counters.get("friendly") or 0)
        _eventbox["updated_at"] = time.time()


def get_eventbox_state() -> dict[str, Any]:
    with _lock:
        return dict(_eventbox)


def save_fleets(fleets: list[dict[str, Any]], *, source: str = "live", page=None) -> None:
    from backend.bot.game.fleet_watch.pending_transports import (
        merge_pending_into_fleets,
        persist_from_fleets,
        reconcile_startup,
    )

    now = int(time.time())
    incoming = merge_pending_into_fleets(list(fleets or []))
    persist_from_fleets(incoming)
    reconcile_startup(incoming)
    rows: list[dict[str, Any]] = []
    for f in incoming:
        row = dict(f)
        row["leg_duration_s"] = _remember_duration(None, row, now)
        rows.append(row)
    rows = _drop_landed(rows, now)
    with _lock:
        prev = list(_snapshot.get("fleets") or [])
        _snapshot["updated_at"] = time.time()
        _snapshot["source"] = source
        _snapshot["fleets"] = rows
    _alert_hostiles(prev, rows, now, page=page)
    _push_trip_memory(rows, now)
    _observe_hub_fs(rows)
    _observe_fs_registry(rows)


def sync_live_fleets(fleets: list[dict[str, Any]], *, page=None) -> None:
    """
    Powrót do live: aktualizuj po event_id / fleet_id, dorzuć nowe,
    zostaw tylko to, co widać w grze (lekka synchronizacja).
    """
    from backend.bot.game.fleet_watch.pending_transports import (
        merge_pending_into_fleets,
        persist_from_fleets,
        reconcile_startup,
    )

    incoming = merge_pending_into_fleets(list(fleets or []))
    persist_from_fleets(incoming)
    reconcile_startup(incoming)
    with _lock:
        prev = list(_snapshot.get("fleets") or [])
        by_id: dict[str, dict[str, Any]] = {}
        for f in prev:
            key = _fleet_key(f)
            if key:
                by_id[key] = f

        merged: list[dict[str, Any]] = []
        seen: set[str] = set()
        now = int(time.time())
        for f in incoming:
            key = _fleet_key(f)
            if key and key in by_id:
                old = by_id[key]
                # tip ze shipami = wiarygodny odczyt; puste cargo {} nie zastępuj starym
                ships_live = f.get("ships") if isinstance(f.get("ships"), dict) else {}
                new_cargo = (
                    dict(f["cargo"])
                    if isinstance(f.get("cargo"), dict) and f.get("cargo")
                    else {}
                )
                old_cargo = (
                    dict(old["cargo"])
                    if isinstance(old.get("cargo"), dict) and old.get("cargo")
                    else {}
                )
                if ships_live:
                    ships = ships_live
                else:
                    ships = f.get("ships") or old.get("ships") or {}
                cargo = new_cargo or old_cargo
                row = {**old, **f, "ships": ships, "cargo": cargo}
                row["leg_duration_s"] = _remember_duration(old, row, now)
                merged.append(row)
                seen.add(key)
            else:
                row = dict(f)
                row["leg_duration_s"] = _remember_duration(None, row, now)
                merged.append(row)
                if key:
                    seen.add(key)

        kept = _drop_landed(merged, now)
        _snapshot["updated_at"] = time.time()
        _snapshot["source"] = "live"
        _snapshot["fleets"] = kept
    _alert_hostiles(prev, kept, now, page=page)
    _push_trip_memory(kept, now)
    _observe_hub_fs(kept)
    _observe_fs_registry(kept)


def _observe_fs_registry(fleets: list[dict[str, Any]]) -> None:
    try:
        from backend.bot.game.fleet.fs_registry import after_eventlist_scan

        after_eventlist_scan(fleets)
    except Exception:
        pass


def _observe_hub_fs(fleets: list[dict[str, Any]]) -> None:
    try:
        from backend.bot.game.account.hub_resolve import observe_hub_fs_from_fleets

        observe_hub_fs_from_fleets(fleets)
    except Exception:
        pass


def _alert_hostiles(
    prev: list[dict[str, Any]],
    current: list[dict[str, Any]],
    now: int,
    *,
    page=None,
) -> None:
    try:
        from backend.bot.game.fleet_watch.alerts import notify_new_hostiles

        notify_new_hostiles(prev, current, now=now, page=page)
    except Exception:
        pass


def _push_trip_memory(fleets: list[dict[str, Any]], now: int) -> None:
    try:
        from backend.bot.game.fleet_watch.trip_memory import sync_from_fleets

        sync_from_fleets(fleets, now)
    except Exception:
        pass


def _trip_memory_record(*fleets: dict[str, Any] | None) -> dict[str, Any]:
    try:
        from backend.bot.game.fleet_watch.trip_memory import get_record, own_trip_key

        for f in fleets:
            if not f:
                continue
            rec = get_record(own_trip_key(f))
            if rec:
                return rec
    except Exception:
        pass
    return {}


def mark_memory() -> None:
    """Odczyt niedostępny — dalej serwujemy stare dane jako memory."""
    with _lock:
        if _snapshot["fleets"]:
            _snapshot["source"] = "memory"


def has_active_fleets(now: int | None = None) -> bool:
    """Czy w pamięci są jeszcze loty z ETA > 0."""
    ts = int(now if now is not None else time.time())
    with _lock:
        for f in _snapshot.get("fleets") or []:
            arrival = int(f.get("arrival_time") or 0)
            if arrival > ts:
                return True
    return False


def has_any_fleets() -> bool:
    with _lock:
        return bool(_snapshot.get("fleets"))


def clear_fleets() -> None:
    with _lock:
        _snapshot["updated_at"] = 0.0
        _snapshot["source"] = "empty"
        _snapshot["fleets"] = []
        _snapshot["time_delta_ms"] = 0


def _fleet_key(fleet: dict[str, Any]) -> str:
    eid = str(fleet.get("event_id") or "").strip()
    if eid:
        return f"e:{eid}"
    fid = str(fleet.get("fleet_id") or "").strip()
    if fid:
        returning = "1" if fleet.get("return_flight") else "0"
        return f"f:{fid}:{returning}"
    return "|".join(
        [
            str(int(fleet.get("mission_type") or 0)),
            "1" if fleet.get("return_flight") else "0",
            str(fleet.get("origin_coords") or ""),
            str(fleet.get("dest_coords") or ""),
            str(int(fleet.get("arrival_time") or 0)),
        ]
    )


def _side_is_moon(fleet: dict[str, Any], side: str) -> bool:
    from backend.bot.game.fleet_watch.parser import is_moon_label

    if side == "origin":
        if fleet.get("origin_moon"):
            return True
        return is_moon_label(fleet.get("origin_name"))
    if fleet.get("dest_moon"):
        return True
    return is_moon_label(fleet.get("dest_name"))


def _expo_home_moon_coords(coords: str) -> bool:
    """Dom ekspo to księżyc przy tych samych koordynatach co planeta."""
    from backend.bot.core.state.settings import settings

    hid = str(getattr(settings, "expedition_home_planet_id", "") or "").strip()
    try:
        from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
        from backend.bot.game.account.store import load_account

        live = load_account()
        home = str(get_active_expedition_home_id(live, settings) or "").strip()
        if home:
            hid = home
    except Exception:
        pass
    if not hid or not coords:
        return False
    try:
        from backend.bot.game.planet_watch.store import get_planets_snapshot

        rows = list(get_planets_snapshot(incoming=False).get("planets") or [])
    except Exception:
        rows = []
    for row in rows:
        moon = row.get("moon") if isinstance(row, dict) else None
        if not isinstance(moon, dict):
            continue
        if str(moon.get("planet_id") or "").strip() != hid:
            continue
        return _same_coords(str(row.get("coords") or ""), coords)
    return False


def _delivery_is_moon(fleet: dict[str, Any]) -> bool:
    """Czy ładunek schodzi na księżyc, nie na planetę (te same G:S:P)."""
    mission = int(fleet.get("mission_type") or 0)
    returning = bool(fleet.get("return_flight"))
    origin = str(fleet.get("origin_coords") or "").strip()
    dest = str(fleet.get("dest_coords") or "").strip()
    if mission in (3, 4, 7):
        side = "dest"
    elif returning:
        if _is_pos16(dest) and origin and not _is_pos16(origin):
            side = "origin"
        elif _is_pos16(origin) and dest and not _is_pos16(dest):
            side = "dest"
        else:
            side = "origin"
    else:
        side = "dest"
    if _side_is_moon(fleet, side):
        return True
    if mission == 15:
        landing = _cargo_delivery_coords(fleet)
        if landing and _expo_home_moon_coords(landing):
            return True
    return False


def _cargo_delivery_coords(fleet: dict[str, Any]) -> str:
    """
    Gdzie fizycznie dolecą surowce.

    OGame w (R) często zostawia origin=dom, dest=cel (albo :16 przy ekspo).
    Transport (3) / stacjonuj (4) / kolonizacja (7): surowce zrzucane przy dolocie
    „tam”; tip na powrocie często nadal pokazuje „Dostawę” — nie liczymy na dom.
    Kolonizacja: ładunek należy do nowej planety (cel), nie do planety startowej.
    """
    origin = str(fleet.get("origin_coords") or "").strip()
    dest = str(fleet.get("dest_coords") or "").strip()
    returning = bool(fleet.get("return_flight"))
    mission = int(fleet.get("mission_type") or 0)

    # Transport / stacjonuj / kolonizacja: dostawa na cel przy locie „tam”
    if mission in (3, 4, 7):
        if returning:
            return ""
        if _is_pos16(dest):
            return ""
        return dest

    if returning:
        if _is_pos16(dest) and origin and not _is_pos16(origin):
            return origin
        if _is_pos16(origin) and dest and not _is_pos16(dest):
            return dest
        # atak / ekspo (R): łup wraca na dom (w DOM origin = dom)
        return origin or dest

    # lot „tam”: cargo na dest (nie na pozycję 16)
    if _is_pos16(dest):
        return ""
    return dest


_CARGO_RES = {"Metal": "metal", "Kryształ": "crystal", "Deuter": "deuterium"}


def _same_coords(a: str, b: str) -> bool:
    def norm(text: str) -> str:
        m = re.search(r"(\d+)\s*:\s*(\d+)\s*:\s*(\d+)", str(text or ""))
        if not m:
            return ""
        return f"{int(m.group(1))}:{int(m.group(2))}:{int(m.group(3))}"

    left, right = norm(a), norm(b)
    return bool(left) and left == right


def _resource_drop(fleet: dict[str, Any]) -> dict[str, Any] | None:
    """Ładunek, który naprawdę ląduje na planecie. Pusty, gdy flota nic nie przywozi."""
    if fleet.get("relation") == "hostile":
        return None
    dest = _cargo_delivery_coords(fleet)
    if not dest or _is_pos16(dest):
        return None
    cargo = fleet.get("cargo") or {}
    if not isinstance(cargo, dict):
        return None
    row = {
        "at": float(fleet.get("arrival_time") or 0),
        "metal": 0,
        "crystal": 0,
        "deuterium": 0,
        "coords": dest,
        "moon": _delivery_is_moon(fleet),
        "label": str(fleet.get("mission_label") or "Dolot"),
    }
    for key, amount in cargo.items():
        name = _CARGO_RES.get(str(key))
        if name:
            row[name] += int(amount or 0)
    if not (row["metal"] or row["crystal"] or row["deuterium"]) or row["at"] <= 0:
        return None
    return row


def incoming_transports(
    coords: str,
    after: float = 0,
    *,
    moon: bool = False,
) -> list[dict[str, Any]]:
    """Surowce dolatujące na planetę po `after`. Domyślnie bez księżyca (te same G:S:P)."""
    if not str(coords or "").strip():
        return []
    ts = float(after or 0)
    with _lock:
        fleets = list(_snapshot.get("fleets") or []) + list(_landed_transports)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fleet in fleets:
        row = _resource_drop(fleet)
        if row is None or row["at"] <= ts or not _same_coords(row["coords"], coords):
            continue
        if bool(row.get("moon")) != bool(moon):
            continue
        key = _fleet_key(fleet) or f"{int(row['at'])}|{row['coords']}|{row['metal']}|{row['crystal']}|{row['deuterium']}"
        if key in seen:
            continue
        seen.add(key)
        out.append(row)
    out.sort(key=lambda row: row["at"])
    return out


def _remember_landed_own(fleet: dict[str, Any], now: int) -> None:
    """Własny lot po dolocie — statki do dopisania na obiekcie."""
    own = bool(fleet.get("is_own")) or str(fleet.get("relation") or "") == "own"
    if not own:
        return
    ships = fleet.get("ships") if isinstance(fleet.get("ships"), dict) else {}
    if not ships and int(fleet.get("ships_total") or 0) <= 0:
        return
    key = _fleet_key(fleet)
    if any(_fleet_key(row) == key for row in _landed_own):
        return
    _landed_own.append(dict(fleet))
    keep_after = now - 6 * 3600
    _landed_own[:] = [
        row for row in _landed_own if int(row.get("arrival_time") or 0) > keep_after
    ]


def landed_own_fleets() -> list[dict[str, Any]]:
    with _lock:
        return [dict(row) for row in _landed_own]


def landed_deliveries() -> list[dict[str, Any]]:
    """Ładunki, które już doleciały, a planeta mogła jeszcze nie dostać skanu paska."""
    with _lock:
        fleets = list(_landed_transports)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for fleet in fleets:
        row = _resource_drop(fleet)
        if row is None:
            continue
        key = _fleet_key(fleet) or (
            f"{int(row['at'])}|{row['coords']}|{row['metal']}|{row['crystal']}|{row['deuterium']}"
        )
        if key in seen:
            continue
        seen.add(key)
        item = dict(row)
        item["key"] = key
        out.append(item)
    out.sort(key=lambda row: row["at"])
    return out


def incoming_cargo_by_coords(now: int | None = None) -> dict[str, dict[str, int]]:
    """
    Surowce w drodze do planety: suma cargo flot jeszcze w locie,
    przypięta do prawdziwego celu dostawy (dom przy powrocie).
    """
    ts = int(now if now is not None else time.time())
    with _lock:
        fleets = list(_snapshot.get("fleets") or [])

    by_dest: dict[str, dict[str, int]] = {}
    for f in fleets:
        arrival = int(f.get("arrival_time") or 0)
        # tylko loty jeszcze w drodze
        if arrival <= ts:
            continue
        cargo = f.get("cargo") or {}
        if not isinstance(cargo, dict) or not cargo:
            continue
        dest = _cargo_delivery_coords(f)
        if not dest or _is_pos16(dest) or _delivery_is_moon(f):
            continue
        bucket = by_dest.setdefault(dest, {})
        for name, amount in cargo.items():
            n = int(amount or 0)
            if n > 0:
                bucket[str(name)] = int(bucket.get(str(name)) or 0) + n
    return by_dest


def _drop_landed(fleets: list[dict[str, Any]], now: int) -> list[dict[str, Any]]:
    """Wyrzuć loty po dolocie (arrival ≤ teraz) — nie wiszą na 0sek. w panelu."""
    out: list[dict[str, Any]] = []
    for f in fleets:
        arrival = int(f.get("arrival_time") or 0)
        if arrival > 0 and arrival <= now:
            _remember_landed_transport(f, now)
            _remember_landed_own(f, now)
            continue
        out.append(f)
    return out


def _remember_landed_transport(fleet: dict[str, Any], now: int) -> None:
    """Zostaw ładunek po zniknięciu z listy, aż planeta zostanie odczytana."""
    if _resource_drop(fleet) is None:
        return
    key = _fleet_key(fleet)
    if any(_fleet_key(row) == key for row in _landed_transports):
        return
    _landed_transports.append(dict(fleet))
    keep_after = now - 6 * 3600
    _landed_transports[:] = [
        row for row in _landed_transports if int(row.get("arrival_time") or 0) > keep_after
    ]


def get_live_snapshot() -> dict[str, Any]:
    """Dla API: trasy (A→B→A) + ETA z arrival_time."""
    now = int(time.time())
    with _lock:
        fleets = list(_snapshot.get("fleets") or [])
        kept = _drop_landed(fleets, now)
        if len(kept) != len(fleets):
            _snapshot["fleets"] = kept
            fleets = kept
        updated_at = float(_snapshot.get("updated_at") or 0)
        source = str(_snapshot.get("source") or "empty")

    live_rows = [_enrich(f, now) for f in fleets]
    trips = build_trips(live_rows, now)

    try:
        from backend.bot.game.expeditions.flights import (
            attach_to_trips,
            sync_with_trips,
        )

        sync_with_trips(trips, source=source)
        trips = attach_to_trips(trips)
    except Exception:
        pass

    try:
        from backend.bot.game.expeditions.reports import (
            aggregate_stats,
            get_recent_reports,
        )

        recent_reports = get_recent_reports(300)
        expo_stats = aggregate_stats(recent_reports, period="all")
    except Exception:
        recent_reports = []
        expo_stats = {
            "period": "all",
            "reports": 0,
            "with_loot": 0,
            "by_result": {},
            "resources": {"metal": 0, "crystal": 0, "deuterium": 0},
            "dark_matter": 0,
            "ships": {},
            "navigation": {"faster": 0, "slower": 0},
        }

    try:
        from backend.bot.game.expeditions.lf_reports import (
            get_recent_reports as get_recent_lf_reports,
        )

        recent_lf_reports = get_recent_lf_reports(300)
    except Exception:
        recent_lf_reports = []

    expo_slots = {
        str(t.get("dest_coords") or "")
        for t in trips
        if int(t.get("mission_type") or 0) == 15 and str(t.get("dest_coords") or "")
    }
    own_active = [
        t
        for t in trips
        if t.get("is_own", True) and str(t.get("phase") or "") != "done"
    ]
    fleet_used = len(own_active)
    expedition_used = sum(
        1 for t in own_active if int(t.get("mission_type") or 0) == 15
    )
    slots = get_slots()
    fleet_max = int(slots.get("fleet_max") or 0)
    expedition_max = int(slots.get("expedition_max") or 0)

    kinds = _own_mission_kind_counts(trips)

    hub_status = None
    try:
        from backend.bot.game.account.hub_scan import fleets_hub_status

        hub_status = fleets_hub_status(live_rows, trips)
    except Exception:
        hub_status = None

    try:
        from backend.bot.game.account.store import load_account
        from backend.bot.game.account.times import flight_role, stamp_trip_times
        from backend.bot.game.fleet.fs_registry import load_registry

        account = load_account()
        fs_id = str((getattr(account, "continuous_fs_state", None) or {}).get("fleet_id") or "")
        gather_ids = {
            str(row.get("fleet_id") or "")
            for row in (load_registry().get("flights") or [])
            if isinstance(row, dict) and str(row.get("fleet_id") or "")
        }
        stamped = []
        for trip in trips:
            if not isinstance(trip, dict):
                continue
            role = flight_role(trip, fs_fleet_id=fs_id, gather_ids=gather_ids)
            stamped.append(stamp_trip_times(trip, role=role))
        trips = stamped
    except Exception:
        pass

    return {
        "updated_at": updated_at,
        "age_s": max(0.0, time.time() - updated_at) if updated_at else None,
        "source": source,
        "fleets": live_rows,
        "trips": trips,
        "recent_reports": recent_reports,
        "expo_stats": expo_stats,
        "recent_lf_reports": recent_lf_reports,
        "counts": {
            "total": len(live_rows),
            "trips": len(trips),
            "expeditions_outbound": sum(
                1 for t in trips if t.get("phase") in ("outbound", "hold")
            ),
            "expedition_slots": len(expo_slots),
            "fleet_used": fleet_used,
            "fleet_max": fleet_max,
            "expedition_used": expedition_used,
            "expedition_max": expedition_max,
            "own_attack": kinds["attack"],
            "own_transport": kinds["transport"],
            "own_spy": kinds["spy"],
            "own_expo": kinds["expo"],
        },
        "hub": hub_status,
        "lf_discovery": _lf_discovery_payload(),
    }


def _lf_discovery_payload() -> dict[str, Any]:
    try:
        from backend.bot.game.fleet.lf_discovery import lf_discovery_panel_status

        return lf_discovery_panel_status()
    except Exception:
        return {}


def _own_mission_kind_counts(trips: list[dict[str, Any]]) -> dict[str, int]:
    """Podsumowanie własnych misji w toku (do powrotu włącznie)."""
    attack = 0
    transport = 0
    spy = 0
    expo = 0
    for t in trips:
        if not t.get("is_own", True):
            continue
        if str(t.get("phase") or "") == "done":
            continue
        mission = int(t.get("mission_type") or 0)
        if mission in (1, 2, 9):
            attack += 1
        elif mission == 3:
            transport += 1
        elif mission == 6:
            spy += 1
        elif mission == 15:
            expo += 1
    return {
        "attack": attack,
        "transport": transport,
        "spy": spy,
        "expo": expo,
    }


def build_trips(fleets: list[dict[str, Any]], now: int) -> list[dict[str, Any]]:
    """
    Własne ekspo: dolot → eksploracja → powrót (3 eventy).
    Inne własne: lot + powrót → A → B → A.
    Przyjazne/wrogie: jeden odcinek A → B.
    """
    from backend.bot.game.fleet_watch.trip_memory import group_own_fleets

    # jedna grupa na flotę (po id wierszy z gry), nie na parę start/cel
    groups, order, foreign = group_own_fleets(fleets)

    trips: list[dict[str, Any]] = []
    for key in order:
        g = groups[key]
        outs = sorted(
            g["outs"],
            key=lambda x: int(x.get("arrival_time") or 0),
        )
        ret = g["ret"]
        if not outs and ret is None:
            continue
        mission = int((outs[0] if outs else ret or {}).get("mission_type") or 0)
        if mission == 15 and len(outs) >= 2:
            trips.append(_make_expo_trip(outs[0], outs[1], ret, now))
        elif mission == 15 and len(outs) == 1 and ret is not None:
            # dolot zniknął — zostały eksplo + powrót
            trips.append(_make_expo_from_hold_and_return(outs[0], ret, now))
        elif mission == 15 and not outs and ret is not None:
            # tylko powrót w eventliście — dolot i eksplo i tak się odbyły
            trips.append(_make_expo_from_return_only(ret, now))
        elif mission == 15 and outs:
            # sam dolot (jeszcze bez osobnego eksplo / (R) w DOM)
            trips.append(_make_trip(outs[0], ret, now))
        else:
            out = outs[0] if outs else None
            trips.append(_make_trip(out, ret, now))

    for f in foreign:
        trips.append(_make_foreign_trip(f, now))

    # wrogie ataki zawsze na górze, potem ETA
    def _trip_sort_key(t: dict[str, Any]) -> tuple[int, int]:
        hostile = 0 if str(t.get("relation") or "") == "hostile" else 1
        eta = int(
            (
                t.get("outbound")
                or t.get("hold")
                or t.get("return")
                or {}
            ).get("arrival_time")
            or 0
        )
        return (hostile, eta)

    trips.sort(key=_trip_sort_key)
    return trips


def _make_foreign_trip(fleet: dict[str, Any], now: int) -> dict[str, Any]:
    """Jeden lot obcy (przyjazny/wrogi) — bez syntetycznego powrotu."""
    mission = int(fleet.get("mission_type") or 0)
    relation = str(fleet.get("relation") or "friendly")
    label = str(fleet.get("mission_label") or f"Misja {mission}")
    origin_name = str(fleet.get("origin_name") or "").strip()
    player = str(fleet.get("player_name") or "").strip()
    # wrogi: nazwa planety startu = kto leci; chat na dest to ofiara, nie napastnik
    if relation == "hostile":
        who = origin_name or player
        if who and who not in label:
            label = f"{label} · {who}"
    elif player and player not in label:
        label = f"{label} · {player}"

    try:
        from backend.bot.game.fleet_watch.trip_memory import (
            foreign_trip_key,
            get_record,
        )

        rec = get_record(foreign_trip_key(fleet)) or {}
    except Exception:
        rec = {}

    depart = int(rec.get("depart_at") or 0)
    out_at = int(rec.get("out_at") or fleet.get("arrival_time") or 0)
    if depart > 0 and out_at > 0:
        leg = _stage_leg_view(start_at=depart, end_at=out_at, now=now, event=fleet)
    else:
        leg = _leg_view(fleet, now)

    eta = int(fleet.get("eta_s") or 0)
    phase = "flight" if eta > 0 else "done"
    dest_name = str(fleet.get("dest_name") or "")
    if not dest_name and _is_pos16(str(fleet.get("dest_coords") or "")):
        dest_name = "Bezgraniczna dal"

    return {
        "trip_id": f"foreign|{fleet.get('event_id')}",
        "mission_type": mission,
        "mission_label": label,
        "phase": phase,
        "layout": "one_way",
        "relation": relation,
        "is_own": False,
        "player_name": player,
        "origin_name": origin_name,
        "origin_coords": str(fleet.get("origin_coords") or ""),
        "dest_name": dest_name,
        "dest_coords": str(fleet.get("dest_coords") or ""),
        "ships": fleet.get("ships") or {},
        "ships_total": int(fleet.get("ships_total") or 0),
        "cargo": fleet.get("cargo") or {},
        "outbound": leg,
        "return": None,
        "active_eta_s": eta,
        "active_eta_label": format_eta(eta),
    }


def _default_hold_duration_s() -> int:
    try:
        from backend.bot.core.state.settings import settings

        hours = max(1, min(4, int(settings.expedition_duration_h or 1)))
        return hours * 3600
    except Exception:
        return 3600


def _expo_hold_duration_s(hold: dict[str, Any], hold_arr: int, now: int) -> int:
    """Długość eksploracji: zapamiętane leg_duration, inaczej ustawienie / 1 h."""
    dur = int(hold.get("leg_duration_s") or 0)
    if dur > 0:
        return dur
    eta = max(0, hold_arr - now) if hold_arr else 0
    if eta > 0:
        return eta
    return _default_hold_duration_s()


def _make_expo_from_hold_and_return(
    hold: dict[str, Any],
    ret: dict[str, Any],
    now: int,
) -> dict[str, Any]:
    """
    W eventliście tylko eksplo + powrót — dolot już się odbył.
    Czas dolotu = czas powrotu (ret_arr - hold_arr);
    koniec dolotu = start eksplo (hold_arr - długość eksplo).
    """
    rec = _trip_memory_record(hold, ret)
    hold_arr = int(rec.get("hold_at") or hold.get("arrival_time") or 0)
    ret_arr = int(rec.get("ret_at") or ret.get("arrival_time") or 0)
    hold_dur = int(rec.get("hold_dur_s") or 0)
    if hold_dur <= 0:
        hold_dur = _expo_hold_duration_s(hold, hold_arr, now)
    if int(rec.get("out_at") or 0) > 0:
        out_arr = int(rec["out_at"])
    else:
        out_arr = hold_arr - hold_dur if hold_arr > 0 and hold_dur > 0 else 0
    if out_arr <= 0 and hold_arr > 0:
        out_arr = hold_arr

    flight_dur = int(rec.get("out_dur_s") or 0)
    if flight_dur <= 0 and ret_arr > hold_arr > 0:
        flight_dur = ret_arr - hold_arr

    synthetic_out = {
        **hold,
        "arrival_time": out_arr,
        "arrival_label": "",
        "event_id": f"synth-out-{hold.get('event_id') or hold_arr}",
        "return_flight": False,
        "eta_s": 0,
        "leg_duration_s": flight_dur,
    }
    return _make_expo_trip(synthetic_out, hold, ret, now)


def _make_expo_from_return_only(ret: dict[str, Any], now: int) -> dict[str, Any]:
    """
    W eventliście sam powrót — dolot i eksplo już się odbyły.
    Czas lotu z JSON / leg_duration powrotu; eksplo z pamięci lub ustawień.
    """
    rec = _trip_memory_record(ret)
    ret_arr = int(rec.get("ret_at") or ret.get("arrival_time") or 0)
    flight_dur = int(rec.get("out_dur_s") or rec.get("ret_dur_s") or 0)
    if flight_dur <= 0:
        flight_dur = int(ret.get("leg_duration_s") or 0)
    if flight_dur <= 0:
        flight_dur = max(0, ret_arr - now) if ret_arr else 0
    if flight_dur <= 0:
        flight_dur = 1

    hold_dur = int(rec.get("hold_dur_s") or 0) or _default_hold_duration_s()
    if int(rec.get("hold_at") or 0) > 0 and int(rec.get("out_at") or 0) > 0:
        hold_arr = int(rec["hold_at"])
        out_arr = int(rec["out_at"])
    else:
        hold_arr = ret_arr - flight_dur if ret_arr > flight_dur else max(0, ret_arr - 1)
        out_arr = hold_arr - hold_dur if hold_arr > hold_dur else max(0, hold_arr - 1)

    origin_coords, dest_coords, origin_name, dest_name = _trip_endpoints(None, ret)
    base = {
        "mission_type": 15,
        "mission_label": "Ekspedycja",
        "origin_coords": origin_coords,
        "dest_coords": dest_coords,
        "origin_name": origin_name,
        "dest_name": dest_name or "Bezgraniczna dal",
        "ships": dict(ret.get("ships") or {}),
        "ships_total": int(ret.get("ships_total") or 0),
        "cargo": {},
        "is_own": True,
        "return_flight": False,
        "eta_s": 0,
        "leg_duration_s": 0,
        "trip_anchor": str(ret.get("trip_anchor") or ""),
    }
    synthetic_out = {
        **base,
        "arrival_time": out_arr,
        "event_id": f"synth-out-{ret.get('event_id') or ret_arr}",
    }
    synthetic_hold = {
        **base,
        "arrival_time": hold_arr,
        "event_id": f"synth-hold-{ret.get('event_id') or ret_arr}",
        "leg_duration_s": hold_dur,
    }
    return _make_expo_trip(synthetic_out, synthetic_hold, ret, now)


def _make_expo_trip(
    out: dict[str, Any],
    hold: dict[str, Any],
    ret: dict[str, Any] | None,
    now: int,
) -> dict[str, Any]:
    """Ekspedycja: dolot → eksploracja → powrót."""
    origin_coords, dest_coords, origin_name, dest_name = _trip_endpoints(out, ret)
    if not dest_name or dest_name.endswith("..."):
        dest_name = "Bezgraniczna dal"

    rec = _trip_memory_record(out, hold, ret)
    out_arr = int(rec.get("out_at") or out.get("arrival_time") or 0)
    hold_arr = int(rec.get("hold_at") or hold.get("arrival_time") or 0)
    ret_arr = int(rec.get("ret_at") or 0)
    if ret is not None and ret_arr <= 0:
        ret_arr = int(ret.get("arrival_time") or 0)

    # za krótki gap out↔hold = zły pomiar ETA → oś czasu się skleja
    default_hold = _default_hold_duration_s()
    min_hold = max(300, default_hold // 4)
    hold_dur = int(rec.get("hold_dur_s") or 0)
    if out_arr > 0 and hold_arr > out_arr and (hold_arr - out_arr) < min_hold:
        hold_dur = max(hold_dur, default_hold)
        out_arr = hold_arr - hold_dur
    elif hold_dur < min_hold and hold_arr > 0:
        hold_dur = max(hold_dur, default_hold)
        if out_arr <= 0 or (hold_arr > out_arr and (hold_arr - out_arr) < min_hold):
            out_arr = hold_arr - hold_dur

    out_eta = max(0, out_arr - now) if out_arr else 0
    hold_eta = max(0, hold_arr - now) if hold_arr else 0
    ret_eta = max(0, ret_arr - now) if ret_arr else 0

    # dolot syntetyczny / już po przylocie → nie wracaj w fazę outbound
    if out_eta > 0 and out_arr > now:
        phase = "outbound"
        active_eta = out_eta
    elif hold_eta > 0:
        phase = "hold"
        active_eta = hold_eta
    elif ret_eta > 0:
        phase = "return"
        active_eta = ret_eta
    else:
        phase = "done"
        active_eta = 0

    # Dolot = powrót; wylot z JSON albo z ret_arr - hold_arr
    flight_dur = int(rec.get("out_dur_s") or rec.get("ret_dur_s") or 0)
    if flight_dur <= 0 and ret_arr > 0 and hold_arr > 0 and ret_arr > hold_arr:
        flight_dur = ret_arr - hold_arr
    depart_at = int(rec.get("depart_at") or 0)
    if depart_at <= 0 and flight_dur > 0 and out_arr > 0:
        depart_at = out_arr - flight_dur

    if phase != "outbound":
        # ukończony dolot — pasek zielony; koniec = out_arr, start z czasu powrotu
        if (flight_dur > 0 or depart_at > 0) and out_arr > 0:
            start = depart_at if depart_at > 0 else (out_arr - flight_dur)
            out_view = _leg_done(
                {
                    "event_id": out.get("event_id"),
                    "arrival_time": out_arr,
                    "arrival_label": out.get("arrival_label"),
                    "start_at": start,
                    "duration_s": flight_dur or max(0, out_arr - start),
                    "eta_s": 0,
                    "eta_label": "ok",
                    "progress": 1.0,
                    "done": True,
                    "ships_total": out.get("ships_total"),
                    "fleet_id": out.get("fleet_id"),
                }
            )
        else:
            out_view = _leg_done(_leg_view(out, now))
    elif depart_at > 0 and out_arr > 0:
        out_view = _stage_leg_view(
            start_at=depart_at,
            end_at=out_arr,
            now=now,
            event=out,
        )
    else:
        out_view = _leg_view(out, now)

    hold_start = out_arr
    if hold_start <= 0 and hold_arr > 0:
        hold_dur = int(rec.get("hold_dur_s") or 0)
        hold_start = hold_arr - hold_dur if hold_dur > 0 else hold_arr
    hold_view = _stage_leg_view(
        start_at=hold_start,
        end_at=hold_arr,
        now=now,
        event=hold,
    )
    if phase in ("return", "done"):
        hold_view = _leg_done(hold_view)

    ret_view = None
    if ret is not None:
        # powrót: ten sam czas lotu co dolot
        ret_view = _stage_leg_view(
            start_at=hold_arr if hold_arr > 0 else (ret_arr - flight_dur),
            end_at=ret_arr,
            now=now,
            event=ret,
        )
        if phase == "done":
            ret_view = _leg_done(ret_view)

    ships_out = dict(out.get("ships") or {})
    ships_hold = dict(hold.get("ships") or {})
    ships_ret = dict((ret or {}).get("ships") or {})
    # bieżący skład: powrót > eksplo > dolot
    if phase in ("return", "done") and ships_ret:
        ships = ships_ret
        ships_total = int((ret or {}).get("ships_total") or 0) or sum(ships_ret.values())
    elif phase == "hold" and ships_hold:
        ships = ships_hold
        ships_total = int(hold.get("ships_total") or 0) or sum(ships_hold.values())
    else:
        ships = ships_out or ships_hold or ships_ret
        ships_total = int(out.get("ships_total") or hold.get("ships_total") or 0) or sum(
            ships.values()
        )
    # przy powrocie nie doklejaj cargo z dolotu / hold (puste {} ma pierwszeństwo)
    if phase in ("return", "done"):
        cargo = dict((ret or {}).get("cargo") or {})
    elif phase == "hold":
        cargo = dict(hold.get("cargo") or out.get("cargo") or {})
    else:
        cargo = dict(out.get("cargo") or hold.get("cargo") or {})
    return {
        "trip_id": "|".join(
            x
            for x in (
                "15",
                origin_coords,
                dest_coords,
                str((ret or hold or out).get("trip_anchor") or ""),
            )
            if x
        ),
        "mission_type": 15,
        "mission_label": "Ekspedycja",
        "phase": phase,
        "layout": "expedition",
        "relation": "own",
        "is_own": True,
        "player_name": "",
        "origin_name": origin_name,
        "origin_coords": origin_coords,
        "dest_name": dest_name,
        "dest_coords": dest_coords,
        "ships": ships,
        "ships_out": ships_out,
        "ships_return": ships_ret,
        "ships_total": ships_total,
        "cargo": cargo,
        "outbound": out_view,
        "hold": hold_view,
        "return": ret_view,
        "active_eta_s": active_eta,
        "active_eta_label": format_eta(active_eta),
    }


def _stage_leg_view(
    *,
    start_at: int,
    end_at: int,
    now: int,
    event: dict[str, Any],
) -> dict[str, Any]:
    """Odcinek z jasnym startem/końcem (eksplo / powrót ekspo)."""
    if end_at <= 0:
        return _leg_view(event, now) or _leg_done(None)
    eta = max(0, end_at - now)
    if eta <= 0:
        duration = max(1, end_at - max(start_at, 0)) if start_at > 0 else int(
            event.get("leg_duration_s") or 0
        )
        done = _leg_done(_leg_view(event, now))
        done["arrival_time"] = end_at
        done["start_at"] = start_at if start_at > 0 else done.get("start_at") or 0
        done["duration_s"] = duration or done.get("duration_s") or 0
        return done
    if start_at > 0 and now < start_at:
        # etap jeszcze nie zaczął — pasek 0%, ETA = długość etapu
        duration = max(1, end_at - start_at)
        return {
            "event_id": event.get("event_id"),
            "arrival_time": end_at,
            "arrival_label": event.get("arrival_label"),
            "start_at": start_at,
            "duration_s": duration,
            "eta_s": duration,
            "eta_label": format_eta(duration),
            "progress": 0.0,
            "done": False,
            "ships_total": event.get("ships_total"),
            "fleet_id": event.get("fleet_id"),
            "waiting": True,
        }
    duration = max(end_at - max(start_at, 0), eta, 1)
    progress = 1.0 - (float(eta) / float(duration))
    return {
        "event_id": event.get("event_id"),
        "arrival_time": end_at,
        "arrival_label": event.get("arrival_label"),
        "start_at": start_at if start_at > 0 else end_at - duration,
        "duration_s": duration,
        "eta_s": eta,
        "eta_label": format_eta(eta),
        "progress": max(0.0, min(1.0, progress)),
        "done": False,
        "ships_total": event.get("ships_total"),
        "fleet_id": event.get("fleet_id"),
    }


def _make_trip(
    out: dict[str, Any] | None,
    ret: dict[str, Any] | None,
    now: int,
) -> dict[str, Any]:
    base = out or ret or {}
    mission = int(base.get("mission_type") or 0)
    origin_coords, dest_coords, origin_name, dest_name = _trip_endpoints(out, ret)
    ships = base.get("ships") or {}
    ships_total = int(base.get("ships_total") or 0)
    # cargo: przy powrocie tylko z (R) — nie doklejaj dostawy z dolotu
    if ret is not None:
        cargo = dict(ret.get("cargo") or {})
    elif out is not None:
        cargo = dict(out.get("cargo") or {})
    else:
        cargo = {}

    if mission == 15:
        label = "Ekspedycja"
        if not dest_name or dest_name.endswith("..."):
            dest_name = "Bezgraniczna dal"
    else:
        label = str(base.get("mission_label") or f"Misja {mission}")
        label = label.replace(" (R)", "")

    rec = _trip_memory_record(out, ret)
    relation = str(base.get("relation") or rec.get("relation") or "own")
    out_at = int(rec.get("out_at") or (out.get("arrival_time") if out else 0) or 0)
    ret_at = int(rec.get("ret_at") or (ret.get("arrival_time") if ret else 0) or 0)
    flight_dur = int(rec.get("out_dur_s") or rec.get("ret_dur_s") or 0)
    if flight_dur <= 0 and ret_at > out_at > 0:
        flight_dur = ret_at - out_at
    depart_at = int(rec.get("depart_at") or 0)
    if depart_at <= 0 and flight_dur > 0 and out_at > 0:
        depart_at = out_at - flight_dur

    out_eta = max(0, out_at - now) if out and out_at else (
        int(out.get("eta_s") or 0) if out else None
    )
    ret_eta = max(0, ret_at - now) if ret and ret_at else (
        int(ret.get("eta_s") or 0) if ret else None
    )

    if out and out_eta is not None and out_eta > 0:
        phase = "outbound"
        active_eta = out_eta
    elif ret is not None:
        if ret_eta and ret_eta > 0:
            phase = "return"
            active_eta = ret_eta
        else:
            phase = "done"
            active_eta = 0
    elif out is not None:
        phase = "hold"
        active_eta = 0
    else:
        phase = "return"
        active_eta = ret_eta or 0

    # dolot z start_at z JSON / symetrii powrotu
    if out is not None and depart_at > 0 and out_at > 0:
        out_view = _stage_leg_view(
            start_at=depart_at,
            end_at=out_at,
            now=now,
            event=out,
        )
    elif out is not None:
        out_view = _leg_view(out, now)
    elif ret is not None and out_at > 0:
        start = depart_at if depart_at > 0 else (
            out_at - flight_dur if flight_dur > 0 else 0
        )
        out_view = _leg_done(
            {
                "arrival_time": out_at,
                "start_at": start,
                "duration_s": flight_dur or max(0, out_at - start),
                "progress": 1.0,
                "done": True,
            }
        )
    else:
        out_view = None

    if out_view and (
        phase in ("return", "done", "hold") or out_view.get("done")
    ):
        out_view = _leg_done(out_view)

    if ret is not None and ret_at > 0 and out_at > 0:
        ret_view = _stage_leg_view(
            start_at=out_at,
            end_at=ret_at,
            now=now,
            event=ret,
        )
    elif ret is not None:
        ret_view = _leg_view(ret, now)
    else:
        ret_view = None

    return {
        "trip_id": "|".join(
            x
            for x in (
                str(mission),
                origin_coords,
                dest_coords,
                str((ret or out or {}).get("trip_anchor") or ""),
            )
            if x
        ),
        "mission_type": mission,
        "mission_label": label,
        "phase": phase,
        "layout": "round_trip",
        "relation": relation,
        "is_own": relation == "own" or mission == 18,
        "player_name": str(base.get("player_name") or ""),
        "origin_name": origin_name,
        "origin_coords": origin_coords,
        "dest_name": dest_name,
        "dest_coords": dest_coords,
        "ships": ships,
        "ships_total": ships_total,
        "cargo": cargo,
        "outbound": out_view,
        "hold": None,
        "return": ret_view,
        "active_eta_s": active_eta,
        "active_eta_label": format_eta(active_eta),
    }


def _trip_endpoints(
    out: dict[str, Any] | None,
    ret: dict[str, Any] | None,
) -> tuple[str, str, str, str]:
    """Zawsze A=dom, B=cel (przy ekspo B kończy się na :16)."""
    if out is not None:
        return (
            str(out.get("origin_coords") or ""),
            str(out.get("dest_coords") or ""),
            str(out.get("origin_name") or ""),
            str(out.get("dest_name") or ""),
        )
    if ret is None:
        return ("", "", "", "")

    oc = str(ret.get("origin_coords") or "")
    dc = str(ret.get("dest_coords") or "")
    on = str(ret.get("origin_name") or "")
    dn = str(ret.get("dest_name") or "")

    # Własne (R) w OGame: zwykle origin=dom, dest=cel — jak dolot (nie odwracać).
    # Wyjątek: czasem origin=:16 → wtedy zamień, żeby A=dom, B=:16.
    if _is_pos16(oc) and not _is_pos16(dc):
        return dc, oc, dn, on
    return oc, dc, on, dn


def _is_pos16(coords: str) -> bool:
    parts = str(coords or "").split(":")
    return len(parts) == 3 and parts[2] == "16"


def _leg_view(fleet: dict[str, Any] | None, now: int) -> dict[str, Any] | None:
    if fleet is None:
        return None
    eta = int(fleet.get("eta_s") or 0)
    arrival = int(fleet.get("arrival_time") or 0)
    duration = int(fleet.get("leg_duration_s") or 0) or eta
    start_at = arrival - duration if arrival > 0 and duration > 0 else 0
    return {
        "event_id": fleet.get("event_id"),
        "arrival_time": arrival,
        "arrival_label": fleet.get("arrival_label"),
        "start_at": start_at,
        "duration_s": duration,
        "eta_s": eta,
        "eta_label": format_eta(eta),
        "progress": _progress(fleet, now, eta),
        "done": eta <= 0,
        "ships_total": fleet.get("ships_total"),
        "fleet_id": fleet.get("fleet_id"),
    }


def _leg_done(leg: dict[str, Any] | None) -> dict[str, Any]:
    """Ukończony odcinek — sztywne 100%, bez „żywej” kropki w UI."""
    base = dict(leg or {})
    arrival = int(base.get("arrival_time") or 0)
    start_at = int(base.get("start_at") or 0)
    duration = int(base.get("duration_s") or 0)
    if duration <= 0 and arrival > 0 and start_at > 0:
        duration = max(0, arrival - start_at)
    base.update(
        {
            "eta_s": 0,
            "eta_label": "ok",
            "progress": 1.0,
            "done": True,
            "start_at": start_at,
            "duration_s": duration,
            "waiting": False,
        }
    )
    return base


def _enrich(fleet: dict[str, Any], now: int) -> dict[str, Any]:
    arrival = int(fleet.get("arrival_time") or 0)
    eta = max(0, arrival - now)
    duration = _remember_duration(fleet, fleet, now)
    row = {
        **fleet,
        "leg_duration_s": duration,
        "eta_s": eta,
        "eta_label": format_eta(eta),
        "status": _status_for(fleet, eta),
    }
    row["progress"] = _progress(row, now, eta)
    return row


def format_eta(seconds: int) -> str:
    s = max(0, int(seconds))
    h, rem = divmod(s, 3600)
    m, sec = divmod(rem, 60)
    if h > 0:
        return f"{h}g {m}min. {sec}sek."
    if m > 0:
        return f"{m}min. {sec}sek."
    return f"{sec}sek."


def _status_for(fleet: dict[str, Any], eta: int) -> str:
    if eta <= 0:
        return "done"
    if fleet.get("return_flight"):
        return "return"
    if int(fleet.get("mission_type") or 0) == 15:
        return "expedition"
    return "flight"


def _remember_duration(
    old: dict[str, Any] | None,
    fleet: dict[str, Any],
    now: int,
) -> int:
    """
    Zapamiętaj długość odcinka = max(wcześniejsze ETA).
    Pierwszy odczyt: duration ≈ bieżące ETA → pasek startuje od ~0%.
    """
    arrival = int(fleet.get("arrival_time") or 0)
    eta = max(0, arrival - now) if arrival > 0 else 0
    prev = 0
    if old:
        prev = int(old.get("leg_duration_s") or 0)
    prev = max(prev, int(fleet.get("leg_duration_s") or 0))
    return max(prev, eta)


def _progress(fleet: dict[str, Any], now: int, eta: int) -> float:
    """Postęp odcinka względem zapamiętanej długości lotu (nie sztywnych 3600 s)."""
    arrival = int(fleet.get("arrival_time") or 0)
    if arrival <= 0:
        return 0.0
    if eta <= 0:
        return 1.0
    duration = int(fleet.get("leg_duration_s") or 0)
    if duration <= 0:
        duration = eta
    duration = max(duration, eta)
    done = 1.0 - (float(eta) / float(duration))
    return max(0.0, min(1.0, done))
