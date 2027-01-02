"""Dane zakładek WWW: FS, ekspo, dosył, badania. Panel tylko wyświetla."""

from __future__ import annotations

import time
from typing import Any

_DAY_S = 24 * 3600
_RES = ("metal", "crystal", "deuterium")


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _place(account: Any, body_id: str) -> str:
    from backend.bot.game.account.place_names import body_label

    return body_label(account, body_id) or str(body_id or "")


def fs_tab_extra(payload: dict[str, Any], account: Any) -> dict[str, Any]:
    """Uzupełnij kartę FS: nazwy odcinków, skład, własne loty."""
    from backend.bot.game.calc.data import UNITS
    from backend.bot.game.fleet_watch import get_live_snapshot

    legs = []
    for item in payload.get("legs") or []:
        if not isinstance(item, dict):
            continue
        row = dict(item)
        if not row.get("origin_name"):
            row["origin_name"] = _place(account, str(row.get("origin_id") or ""))
        if not row.get("dest_name"):
            row["dest_name"] = _place(account, str(row.get("dest_id") or ""))
        legs.append(row)
    payload["legs"] = legs

    lead = payload.get("lead") if isinstance(payload.get("lead"), dict) else None
    ships_view = []
    ships_total = 0
    if lead is not None:
        for key, value in (lead.get("ships") or {}).items():
            n = _int(value)
            if n <= 0:
                continue
            sid = _int(key)
            unit = UNITS.get(sid)
            ships_view.append({"id": sid, "name": str(unit[1]) if unit else str(sid), "n": n})
            ships_total += n
        ships_view.sort(key=lambda row: int(row["id"]))
        lead["ships_view"] = ships_view
        lead["ships_total"] = ships_total
        payload["lead"] = lead

    live = {}
    try:
        live = get_live_snapshot() or {}
    except Exception:
        live = {}
    from backend.bot.game.account.place_names import rewrite_game_place

    own = []
    for trip in live.get("trips") or []:
        if not isinstance(trip, dict):
            continue
        if trip.get("is_own") is False:
            continue
        relation = str(trip.get("relation") or "own")
        if relation not in ("own", "friendly", ""):
            continue
        ships = trip.get("ships") if isinstance(trip.get("ships"), dict) else {}
        ships_total = _int(trip.get("ships_total"))
        if ships_total <= 0:
            ships_total = sum(_int(v) for v in ships.values())
        own.append(
            {
                "fleet_id": str(trip.get("fleet_id") or trip.get("trip_id") or ""),
                "role": str(trip.get("role") or "ręczny"),
                "origin": rewrite_game_place(str(trip.get("origin") or trip.get("origin_name") or "")),
                "dest": rewrite_game_place(str(trip.get("dest") or trip.get("dest_name") or "")),
                "dep_at": trip.get("dep_at"),
                "arr_at": trip.get("arr_at"),
                "ret_at": trip.get("ret_at"),
                "phase": str(trip.get("phase") or ""),
                "mission": str(trip.get("mission") or trip.get("mission_label") or ""),
                "ships": ships,
                "ships_total": ships_total,
                "cargo": trip.get("cargo") or {},
            }
        )
    payload["own_flights"] = own
    payload["now"] = time.time()
    return payload


def expo_tab_payload(account: Any, need: dict[str, Any] | None = None) -> dict[str, Any]:
    """Fala, kafelki lotów, ładownia, księżyc wypraw."""
    from backend.bot.core.state.settings import settings
    from backend.bot.game.account.fleet_stock import count_pathfinders
    from backend.bot.game.account.model import copy_expedition_state
    from backend.bot.game.expeditions.need import expo_panel_payload
    from backend.bot.game.fleet.continuous_fs import cycle_state, expo_moon_id
    from backend.bot.game.fleet_watch import get_live_snapshot
    from backend.bot.game.fleet_watch.store import get_slots

    data = dict(need) if isinstance(need, dict) else expo_panel_payload()
    state = copy_expedition_state(getattr(account, "expedition_state", None))
    live = {}
    try:
        live = get_live_snapshot() or {}
    except Exception:
        live = {}
    slots = {}
    try:
        slots = get_slots() or {}
    except Exception:
        slots = {}
    wave_n = max(_int(state.get("sent")), _int(slots.get("expedition_max")), _int(data.get("flights")))
    tiles = []
    last_return = 0.0
    flying_n = 0
    returned_n = 0
    idx = 0
    for trip in live.get("trips") or []:
        if not isinstance(trip, dict):
            continue
        if _int(trip.get("mission_type")) != 15:
            continue
        if trip.get("is_own") is False:
            continue
        idx += 1
        ret_at = _float(trip.get("ret_at") or trip.get("arr_at"))
        phase = str(trip.get("phase") or "")
        done = phase == "done" or (ret_at > 0 and ret_at <= time.time())
        if done:
            returned_n += 1
        else:
            flying_n += 1
        if ret_at > last_return:
            last_return = ret_at
        tiles.append(
            {
                "n": idx,
                "return_at": ret_at or None,
                "returned": bool(done),
                "fleet_id": str(trip.get("fleet_id") or ""),
            }
        )
    sent = max(_int(state.get("sent")), flying_n + returned_n, len(tiles))
    returned = max(_int(state.get("returned")), returned_n)
    if wave_n <= 0:
        wave_n = max(sent, len(tiles), 1)
    next_wave = _float(state.get("next_wave_at") or state.get("resend_ready_at"))
    wait_last = last_return if last_return > time.time() else 0.0
    duration_h = max(1, _int(getattr(settings, "expedition_duration_h", 1), 1))
    sample = 0.0
    durs = []
    for trip in live.get("trips") or []:
        if not isinstance(trip, dict) or _int(trip.get("mission_type")) != 15:
            continue
        dep = _float(trip.get("dep_at"))
        ret = _float(trip.get("ret_at"))
        if dep > 0 and ret > dep:
            durs.append(ret - dep)
    if durs:
        sample = sum(durs) / len(durs)
    elif duration_h:
        sample = duration_h * 3600 + 2 * 1800
    start_new = next_wave if next_wave > 0 else (wait_last + 60 if wait_last else 0.0)
    est_back = (start_new + sample) if start_new > 0 and sample > 0 else None

    moon_id = str(data.get("moon_id") or expo_moon_id(settings, account) or "")
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    moon_name = str(data.get("moon_name") or "")
    if moon is not None:
        from backend.bot.game.account.place_names import moon_label

        moon_name = moon_label(account, moon) or moon_name
    ships = getattr(moon, "ships", None) if moon is not None else {}
    ships = ships if isinstance(ships, dict) else {}
    read_at = 0.0
    if moon is not None:
        read_at = _float(getattr(moon, "ships_at", 0) or getattr(moon, "scanned_at", 0) or getattr(moon, "resources_at", 0))
    fs_state = {}
    try:
        fs_state = cycle_state() or {}
    except Exception:
        fs_state = {}
    pickup = None
    try:
        from backend.bot.game.fleet.fs_gather import _lead_targets
        from backend.bot.game.fleet.fs_registry import lead_from_cycle

        lead = lead_from_cycle(fs_state, account)
        targets = _lead_targets(account, lead, fs_state)
        dest_id = str(targets.get("dest_id") or "")
        next_id = str(targets.get("next_id") or "")
        if moon_id and dest_id == moon_id:
            pickup = _float(targets.get("dest_eta")) or None
        elif moon_id and next_id == moon_id:
            pickup = _float(targets.get("next_eta")) or None
        elif moon_id and str(fs_state.get("standing_id") or "") == moon_id and str(fs_state.get("phase") or "") != "flying":
            pickup = _float(fs_state.get("landed_at")) or time.time()
    except Exception:
        pickup = None

    data["tab"] = {
        "wave": {
            "n": wave_n,
            "sent": sent,
            "returned": returned,
            "started_at": _float(state.get("wave_started_at") or state.get("last_wave_at")) or None,
            "wait_last_at": wait_last or None,
            "next_wave_at": start_new or None,
            "est_return_at": est_back,
        },
        "tiles": tiles,
        "cargo": {
            "with_pathfinder": _int(data.get("target_with_pathfinder")),
            "without_pathfinder": _int(data.get("target_without_pathfinder")),
            "pathfinders": count_pathfinders(account),
        },
        "moon": {
            "id": moon_id,
            "name": moon_name,
            "read_at": read_at or None,
            "dt": _int(ships.get("203") or ships.get(203)),
            "mt": _int(ships.get("202") or ships.get(202)),
            "pathfinder": _int(ships.get("219") or ships.get(219)),
            "deuterium": _int(getattr(moon, "deuterium", 0) if moon is not None else 0),
            "fs_pickup_at": pickup,
        },
    }
    data["moon_name"] = moon_name
    return data


def dispatch_groups(
    account: Any,
    board: dict[str, Any],
    painted: dict[str, Any] | None,
    *,
    now: float | None = None,
) -> dict[str, Any]:
    """Grupy karty Dosył z tych samych paczek co wysyłka."""
    moment = time.time() if now is None else float(now)
    flying: list[dict[str, Any]] = []
    planned: list[dict[str, Any]] = []
    arrived: list[dict[str, Any]] = []
    uncovered: list[dict[str, Any]] = []

    pending = ((getattr(account, "pending_transports", None) or {}).get("transports") or {})
    flying_ids: set[str] = set()
    for key, row in pending.items():
        if not isinstance(row, dict):
            continue
        pid = str(row.get("planet_id") or key)
        flying_ids.add(pid)
        dep = _float(row.get("depart_at") or row.get("sent_at") or row.get("dep_at"))
        arr = _float(row.get("arrive_at") or row.get("eta") or row.get("arr_at"))
        packed = _pack_row(
            account,
            pid,
            row,
            dep_at=dep or None,
            arr_at=arr or None,
            status="leci",
        )
        if arr > 0 and moment >= arr:
            packed["status"] = "doleciał"
            arrived.append(packed)
        else:
            flying.append(packed)

    seen_uncovered: set[str] = set()
    source_rows: list[dict[str, Any]] = []
    if isinstance(board, dict):
        source_rows.extend([row for row in (board.get("rows") or []) if isinstance(row, dict)])
    painted_dispatch = (painted or {}).get("dispatch") if isinstance(painted, dict) else {}
    if isinstance(painted_dispatch, dict):
        for pid, row in painted_dispatch.items():
            if not isinstance(row, dict):
                continue
            source_rows.append(row)
            follow = row.get("followup")
            if isinstance(follow, dict):
                source_rows.append(follow)
    planned_map = (painted or {}).get("planned_arrivals") if isinstance(painted, dict) else {}
    seen_pack: set[str] = set()
    for row in source_rows:
        if row.get("is_hub"):
            continue
        pid = str(row.get("planet_id") or "")
        skip = str(row.get("skip_code") or row.get("skip") or "")
        if skip in ("pula", "malo_statkow"):
            key = pid + "|" + skip + "|" + str(_int(row.get("metal"))) + "|" + str(_int(row.get("crystal")))
            if key in seen_uncovered:
                continue
            seen_uncovered.add(key)
            uncovered.append(
                {
                    **_pack_row(account, pid, row, dep_at=None, arr_at=None, status="bez pokrycia"),
                    "why": str(row.get("coverage_why") or skip),
                }
            )
            continue
        if pid in flying_ids:
            continue
        send_at = _float(row.get("send_at"))
        eta_s = _float(row.get("eta_s"))
        cargo = _int(row.get("metal")) + _int(row.get("crystal")) + _int(row.get("deuterium"))
        if cargo <= 0 or send_at <= 0:
            continue
        if isinstance(planned_map, dict) and planned_map and pid not in planned_map and str(pid) not in planned_map:
            continue
        pack_key = pid + "|" + str(_int(row.get("metal"))) + "|" + str(_int(row.get("crystal"))) + "|" + str(int(send_at))
        if pack_key in seen_pack:
            continue
        seen_pack.add(pack_key)
        arr_at = send_at + eta_s if eta_s > 0 else None
        packed = _pack_row(
            account,
            pid,
            row,
            dep_at=send_at,
            arr_at=arr_at,
            status="planowany",
        )
        if arr_at and moment >= arr_at:
            packed["status"] = "doleciał"
            arrived.append(packed)
        elif moment >= send_at:
            packed["status"] = "leci"
            flying.append(packed)
        else:
            planned.append(packed)

    try:
        from backend.bot.game.fleet_watch import get_live_snapshot

        trips = (get_live_snapshot() or {}).get("trips") or []
    except Exception:
        trips = []
    for trip in trips:
        if not isinstance(trip, dict):
            continue
        if str(trip.get("role") or "") != "dosył":
            continue
        arr = _float(trip.get("arr_at"))
        ret = _float(trip.get("ret_at"))
        landed = arr if arr > 0 else ret
        if landed <= 0 or landed > moment:
            continue
        if moment - landed > _DAY_S:
            continue
        arrived.append(
            {
                "planet_id": "",
                "planet": str(trip.get("dest") or trip.get("dest_name") or ""),
                "step": str(trip.get("mission") or "dosył"),
                "from": str(trip.get("origin") or ""),
                "metal": _int((trip.get("cargo") or {}).get("metal")),
                "crystal": _int((trip.get("cargo") or {}).get("crystal")),
                "deuterium": _int((trip.get("cargo") or {}).get("deuterium")),
                "dep_at": trip.get("dep_at"),
                "arr_at": landed,
                "step_start_at": None,
                "status": "doleciał",
            }
        )

    flying.sort(key=lambda row: _float(row.get("arr_at")) or 10**12)
    planned.sort(key=lambda row: _float(row.get("dep_at")) or 10**12)
    arrived.sort(key=lambda row: _float(row.get("arr_at")), reverse=True)
    return {
        "flying": flying,
        "planned": planned,
        "arrived": arrived,
        "uncovered": uncovered,
        "early_arrival_max_s": _early_window(),
    }


def _early_window() -> int:
    from backend.bot.core.state.settings import settings

    try:
        return max(0, int(getattr(settings, "dispatch_early_arrival_max_s", 300) or 300))
    except (TypeError, ValueError):
        return 300


def _step_start_from_axis(account: Any, pid: str, step: str, arr_at: float | None) -> float | None:
    """Start kroku: z osi/kolejki, albo lądowanie dosyłu. Inaczej pusto → panel pisze „po dosyle”."""
    label = str(step or "").strip().lower()
    planet = account.planet(pid) if pid and hasattr(account, "planet") else None
    queues = []
    if planet is not None:
        queues.extend(list(getattr(planet, "build_queue", None) or []))
        queues.extend(list(getattr(planet, "ship_queue", None) or []))
    last_end = 0.0
    for item in queues:
        if not isinstance(item, dict):
            continue
        end = _float(item.get("end_at") or item.get("end"))
        if end > last_end:
            last_end = end
        name = str(item.get("label") or item.get("name") or "").strip().lower()
        start = _float(item.get("start_at") or item.get("start"))
        if label and name and (label in name or name in label) and start > 0:
            return start
    if last_end > 0:
        if arr_at and arr_at > last_end:
            return float(arr_at)
        return last_end
    if arr_at and arr_at > 0:
        return float(arr_at)
    return None


def _pack_row(
    account: Any,
    pid: str,
    row: dict[str, Any],
    *,
    dep_at: float | None,
    arr_at: float | None,
    status: str,
) -> dict[str, Any]:
    planet = account.planet(pid) if pid and hasattr(account, "planet") else None
    name = ""
    if planet is not None:
        from backend.bot.game.account.place_names import planet_label

        name = planet_label(planet)
    name = name or str(row.get("name") or row.get("place") or pid)
    step_start = _float(row.get("step_start_at")) or None
    if not step_start:
        step_start = _step_start_from_axis(account, pid, str(row.get("next_label") or row.get("step") or ""), arr_at)
    kind = str(row.get("pack_kind") or "")
    purpose = str(row.get("purpose") or "")
    research = kind in ("research", "both") or purpose == "research"
    if not research:
        for step in row.get("orders") or []:
            if isinstance(step, dict) and str(step.get("queue") or "") == "research":
                research = True
                break
    step = str(row.get("next_label") or row.get("step") or row.get("label") or "")
    if research and str(row.get("research_label") or "").strip():
        step = str(row.get("research_label") or step)
    return {
        "planet_id": pid,
        "planet": name,
        "step": step,
        "from": str(row.get("hub_name") or row.get("origin") or row.get("from_name") or "hub"),
        "metal": _int(row.get("metal")),
        "crystal": _int(row.get("crystal")),
        "deuterium": _int(row.get("deuterium")),
        "dep_at": dep_at,
        "arr_at": arr_at,
        "step_start_at": step_start,
        "status": status,
        "pack_kind": kind,
        "research": research,
    }


def research_tab_extra(account: Any, board: dict[str, Any]) -> dict[str, Any]:
    """Poziomy z limitem, lab, następne badanie z powodem."""
    from backend.bot.core.state.settings import settings
    from backend.bot.game.account.place_names import planet_label
    from backend.bot.game.account.research_plan import auto_max_levels, lab_id, msbn_auto_cap, research_remain_s
    from backend.bot.game.calc.data import RESEARCH

    lid = lab_id(account)
    planet = account.planet(lid) if lid and hasattr(account, "planet") else None
    lab_name = planet_label(planet) if planet is not None else ""
    caps = auto_max_levels()
    msbn_cap = msbn_auto_cap(account)
    levels = []
    for item_id, meta in RESEARCH.items():
        cap = msbn_cap if int(item_id) == 123 else int(caps.get(int(item_id), 0) or 0)
        if cap <= 0:
            cap = int(account.research(item_id) or 0)
        levels.append(
            {
                "id": int(item_id),
                "name": str(meta[1]),
                "level": int(account.research(item_id) or 0),
                "max": max(cap, int(account.research(item_id) or 0)),
            }
        )
    queue = list(getattr(account, "research_queue", None) or [])
    current = None
    if queue:
        row = max(queue, key=lambda item: _float(item.get("end") or item.get("end_at")))
        current = {
            "name": str(row.get("name") or ""),
            "to": _int(row.get("to") or row.get("to_level")),
            "start_at": _float(row.get("start") or row.get("start_at")) or None,
            "end_at": _float(row.get("end") or row.get("end_at")) or None,
        }
    auto = (board.get("auto") or {}) if isinstance(board, dict) else {}
    nxt = auto.get("next") if isinstance(auto.get("next"), dict) else None
    next_start = None
    remain = research_remain_s(account)
    if remain > 0:
        next_start = time.time() + remain
    reason = str(auto.get("wait") or "")
    if nxt and not reason:
        reason = "kolejka" if getattr(account, "research_plan", None) else "dobór 3:2:1"
    if nxt and planet is not None:
        from backend.bot.game.account.research_plan import job_cost

        cost = job_cost(account, nxt)
        lack = []
        for key, label in (("metal", "metalu"), ("crystal", "kryształu"), ("deuterium", "deuteru")):
            have = int(getattr(planet, key, 0) or 0)
            need = int(cost.get(key) or 0)
            if need > have:
                lack.append(label)
        if lack:
            reason = "brak " + ", ".join(lack) + " na " + (lab_name or "labie")
            try:
                from backend.bot.game.account.demand import load_planet_demand

                painted = (load_planet_demand() or {}).get("painted") or {}
                arrivals = (painted.get("planned_arrivals") or {}).get(str(lid)) or []
                first = arrivals[0] if arrivals else None
                arr = _float((first or {}).get("arrive_at") or (first or {}).get("at"))
                if arr > 0:
                    reason = "surowce od dosyłu"
                    next_start = arr if not next_start or arr > next_start else next_start
            except Exception:
                pass
    board["tab"] = {
        "lab_id": lid,
        "lab_name": lab_name,
        "current": current,
        "next": {
            "name": str((nxt or {}).get("name") or ""),
            "to": _int((nxt or {}).get("to") or (nxt or {}).get("to_level")),
            "start_at": next_start,
            "reason": reason,
        }
        if nxt or reason
        else None,
        "levels": levels,
        "hub_enabled": bool(getattr(settings, "research_hub_enabled", False)),
    }
    return board


_LF_QUEUES = ("lf_buildings", "lf_research")
_PLANET_SUBTABS = ("overview", "build", "lf", "lf-research")
_MISSING_LF = "brak danych (skan FŻ)"


def plan_row_lane(row: dict[str, Any] | None) -> str:
    """Wiersz planu: lf albo eco (budowa, stocznia, badania konta)."""
    item = row if isinstance(row, dict) else {}
    queue = str(item.get("queue") or "").strip()
    kind = str(item.get("kind") or "").strip()
    if queue in _LF_QUEUES or kind in ("lf_building", "lf_research", "lf"):
        return "lf"
    what = str(item.get("what") or item.get("step") or "").strip().lower()
    if what:
        try:
            from backend.bot.data.lifeforms.catalog import BUILDINGS, TECHNOLOGIES

            for catalog in (BUILDINGS, TECHNOLOGIES):
                for meta in (catalog or {}).values():
                    name = str((meta or {}).get("name_pl") or "").strip().lower()
                    if name and name in what:
                        return "lf"
        except Exception:
            pass
    return "eco"


def split_plan_rows(plan_list: dict[str, Any] | None) -> dict[str, list[dict[str, Any]]]:
    """Ta sama lista planu: eko osobno, FŻ osobno."""
    rows = []
    if isinstance(plan_list, dict):
        rows = [row for row in (plan_list.get("rows") or []) if isinstance(row, dict)]
    eco: list[dict[str, Any]] = []
    lf: list[dict[str, Any]] = []
    last_lane = "eco"
    pending: list[dict[str, Any]] = []
    for row in rows:
        lane = plan_row_lane(row)
        queue = str(row.get("queue") or "").strip()
        if not queue and str(row.get("kind") or "") in ("gap", "merged", "dispatch"):
            pending.append(row)
            continue
        if pending:
            for prev in pending:
                (lf if lane == "lf" else eco).append(prev)
            pending = []
        last_lane = lane
        (lf if lane == "lf" else eco).append(row)
    for prev in pending:
        (lf if last_lane == "lf" else eco).append(prev)
    return {"eco": eco, "lf": lf}


def planet_subtabs(*, is_moon: bool = False) -> list[str]:
    if is_moon:
        return ["overview"]
    return list(_PLANET_SUBTABS)


def lf_food_housing_status(planet: dict[str, Any] | None) -> dict[str, Any]:
    """Żywność ma być o 1 poziom wyżej niż Mieszkania. Bez skanu — brak danych."""
    row = planet if isinstance(planet, dict) else {}
    scanned = _float(row.get("lf_scanned_at")) > 0
    race = str(row.get("lf_race") or "").strip()
    buildings = row.get("lf_buildings") if isinstance(row.get("lf_buildings"), dict) else {}
    if not scanned or not race:
        return {
            "ok": False,
            "missing": True,
            "food": None,
            "housing": None,
            "text": _MISSING_LF,
        }
    try:
        from backend.bot.data.lifeforms import building_id_for_slot
    except Exception:
        return {
            "ok": False,
            "missing": True,
            "food": None,
            "housing": None,
            "text": _MISSING_LF,
        }
    housing_id = building_id_for_slot(race, 1)
    food_id = building_id_for_slot(race, 2)
    if not housing_id or not food_id:
        return {
            "ok": False,
            "missing": True,
            "food": None,
            "housing": None,
            "text": _MISSING_LF,
        }
    housing = _int(buildings.get(str(housing_id), buildings.get(housing_id)))
    food = _int(buildings.get(str(food_id), buildings.get(food_id)))
    ok = food == housing + 1
    mark = "✓" if ok else "⚠"
    text = f"Żywność {food} / Mieszkania {housing} {mark}"
    if not ok:
        text = f"Żywność {food} / Mieszkania {housing} — powinno być Żywność = Mieszkania + 1"
    return {
        "ok": ok,
        "missing": False,
        "food": food,
        "housing": housing,
        "text": text,
    }


def _lf_level(buildings: dict[str, Any], tech_id: int) -> int:
    if str(tech_id) in buildings:
        return _int(buildings.get(str(tech_id)))
    return _int(buildings.get(tech_id))


def planet_lf_view(planet: dict[str, Any] | None) -> dict[str, Any]:
    """FŻ planety z cache konta. Puste pole po skanie ≠ zgadywanie."""
    row = planet if isinstance(planet, dict) else {}
    scanned = _float(row.get("lf_scanned_at")) > 0
    race = str(row.get("lf_race") or "").strip()
    buildings = row.get("lf_buildings") if isinstance(row.get("lf_buildings"), dict) else {}
    building_rows = [item for item in (row.get("lf_building_rows") or []) if isinstance(item, dict)]
    tech_rows = [item for item in (row.get("lf_tech_rows") or []) if isinstance(item, dict)]
    queue = row.get("lf_building_queue")
    research_queue = row.get("lf_research_queue")
    missing: list[str] = []
    if not scanned:
        missing.extend(["queue", "buildings", "research", "food_housing", "gather"])
    food = lf_food_housing_status(row)
    lab_id = 0
    lab_level = None
    if scanned and race:
        try:
            from backend.bot.data.lifeforms import building_id_for_slot

            lab_id = building_id_for_slot(race, 3)
            lab_level = _lf_level(buildings, lab_id) if lab_id else None
        except Exception:
            lab_level = None
    elif not scanned:
        lab_level = None
    research_levels = []
    if scanned:
        for item in tech_rows:
            if str(item.get("state") or "selected") != "selected":
                continue
            if _int(item.get("tech_id") or item.get("id")) <= 0:
                continue
            research_levels.append(
                {
                    "slot": _int(item.get("slot")),
                    "tech_id": _int(item.get("tech_id") or item.get("id")),
                    "name": str(item.get("name") or ""),
                    "level": _int(item.get("level")),
                    "race": str(item.get("race") or ""),
                }
            )
    # None po skanie = kolejka wolna (bot tak zapisuje pustą kolejkę).
    queue_rows = queue if isinstance(queue, list) else []
    research_queue_rows = research_queue if isinstance(research_queue, list) else []
    buildings_missing = (not scanned) or (scanned and race and not buildings and not building_rows)
    research_missing = not scanned
    return {
        "scanned": scanned,
        "scanned_at": _float(row.get("lf_scanned_at")) or None,
        "race": race,
        "race_name": str(row.get("lf_race_name") or ""),
        "queue": queue_rows,
        "queue_idle": scanned and not queue_rows,
        "queue_missing": (not scanned),
        "research_queue": research_queue_rows,
        "research_queue_missing": (not scanned),
        "buildings": building_rows,
        "buildings_missing": buildings_missing,
        "research": research_levels,
        "research_missing": research_missing,
        "food_housing": food,
        "lab_level": lab_level,
        "lab_target": _int(row.get("lf_target_lab")) if row.get("lf_target_lab") is not None else None,
        "autobuild": bool(row.get("lf_autobuild")),
        "missing": missing,
        "missing_text": _MISSING_LF,
    }


def planet_subtab_badge(
    *,
    lane: str,
    plan_rows: list[dict[str, Any]] | None = None,
    queue: list[dict[str, Any]] | None = None,
) -> str:
    """Krótki stan na podzakładce: W TOKU / czeka na dosył / …"""
    live = [row for row in (queue or []) if isinstance(row, dict)]
    if live:
        return "W TOKU"
    rows = [row for row in (plan_rows or []) if isinstance(row, dict)]
    for row in rows:
        if str(row.get("kind") or "") == "running" or str(row.get("state") or "") == "W TOKU":
            return "W TOKU"
    for row in rows:
        state = str(row.get("state") or "")
        status = str((row.get("dispatch") or {}).get("status") or "")
        if state == "CZEKA NA DOSYŁ" or status == "planowany":
            return "czeka na dosył"
        if state == "DOSYŁ LECI" or status == "leci":
            return "leci"
        if "bez pokrycia" in str(row.get("gap_reason") or row.get("what") or ""):
            return "bez pokrycia"
    if lane == "lf" and not rows:
        return ""
    return ""


def attach_planet_panel(data: dict[str, Any], account: Any = None) -> dict[str, Any]:
    """Dopisz widok podzakładek z już wczytanego konta. Bez nowego skanu."""
    planets = data.get("planets") if isinstance(data.get("planets"), dict) else {}
    moons = data.get("moons") if isinstance(data.get("moons"), dict) else {}
    panel: dict[str, Any] = {}
    for pid, row in planets.items():
        if not isinstance(row, dict):
            continue
        view = planet_lf_view(row)
        view["id"] = str(pid)
        view["name"] = str(row.get("name") or "")
        view["subtabs"] = planet_subtabs(is_moon=False)
        view["is_moon"] = False
        panel[str(pid)] = view
    moon_panel: dict[str, Any] = {}
    for mid, row in moons.items():
        moon_panel[str(mid)] = {
            "id": str(mid),
            "is_moon": True,
            "subtabs": planet_subtabs(is_moon=True),
            "name": str((row or {}).get("name") or "") if isinstance(row, dict) else "",
        }
    data["planet_panel"] = panel
    data["moon_panel"] = moon_panel
    return data
