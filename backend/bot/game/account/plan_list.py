"""Lista planu budów dla panelu Planety. Liczy backend z tej samej osi co bot."""

from __future__ import annotations

import time
from typing import Any

_RES = ("metal", "crystal", "deuterium")
_WAIT_DOSYL = "czeka na dosył"
_GAP_S = 30.0
_WEEK_S = 7 * 24 * 3600
_SAT = 212


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _float(value: Any) -> float | None:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number or number == float("inf") or number == float("-inf"):
        return None
    return number


def _ts(value: Any) -> float | None:
    number = _float(value)
    if number is None or number <= 0:
        return None
    return number


def _cost(row: dict[str, Any] | None) -> dict[str, int]:
    src = row or {}
    return {key: max(0, _int(src.get(key))) for key in _RES}


def _add_cost(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    return {key: int(a.get(key) or 0) + int(b.get(key) or 0) for key in _RES}


def _item_name(item_id: int, kind: str = "building") -> str:
    try:
        from backend.bot.game.calc.data import BUILDINGS, RESEARCH, UNITS
    except Exception:
        BUILDINGS, RESEARCH, UNITS = {}, {}, {}
    if kind == "ship" or item_id in UNITS:
        row = UNITS.get(item_id)
        return str(row[1]) if row else f"Statek {item_id}"
    row = BUILDINGS.get(item_id) or RESEARCH.get(item_id)
    return str(row[1]) if row else (f"Budynek {item_id}" if item_id else "")


def _label(row: dict[str, Any] | None) -> str:
    item = row or {}
    text = str(item.get("label") or "").strip()
    if text:
        return text
    item_id = _int(item.get("item_id") or item.get("id") or item.get("tech_id"))
    kind = str(item.get("kind") or "building")
    name = str(item.get("name") or "").strip() or _item_name(item_id, kind)
    level = _int(item.get("to_level") or item.get("to"))
    qty = max(1, _int(item.get("quantity"), 1))
    if item_id == _SAT or kind == "ship":
        return f"{name or 'Satelita słoneczny'} ×{qty}"
    if name and level:
        return f"{name} {level}"
    return name or "krok"


def _kind_of(row: dict[str, Any] | None) -> str:
    item = row or {}
    kind = str(item.get("kind") or "")
    queue = str(item.get("queue") or "")
    if kind in ("lf_building", "lf") or queue == "lf_buildings":
        return "lf"
    if kind == "lf_research" or queue == "lf_research":
        return "lf"
    if kind == "research" or queue == "research":
        return "research"
    if kind == "ship" or _int(item.get("item_id")) == _SAT:
        return "ship"
    return "building"


def _queue_of(row: dict[str, Any] | None) -> str:
    """Kolejka kroku: buildings / shipyard / lf_buildings / lf_research / research."""
    item = row or {}
    queue = str(item.get("queue") or "").strip()
    if queue:
        return queue
    kind = _kind_of(item)
    if kind == "lf":
        if str(item.get("kind") or "") == "lf_research":
            return "lf_research"
        return "lf_buildings"
    if kind == "research":
        return "research"
    if kind == "ship":
        return "shipyard"
    return "buildings"


def _fill_plan_row_queues(rows: list[dict[str, Any]]) -> None:
    """Dopisz queue do przerw i dosyłów z sąsiedniego kroku planu."""
    last = ""
    pending: list[dict[str, Any]] = []
    for row in rows:
        queue = str(row.get("queue") or "").strip()
        if queue:
            for prev in pending:
                prev["queue"] = queue
            pending = []
            last = queue
            continue
        if last:
            row["queue"] = last
        else:
            pending.append(row)
    if pending and last:
        for prev in pending:
            prev["queue"] = last


def _queue_from_step(step: str) -> str:
    """Dosył bez kroku osi: FŻ gdy nazwa jest z katalogu Form Życia."""
    text = str(step or "").strip().lower()
    if not text:
        return "buildings"
    try:
        from backend.bot.data.lifeforms.catalog import BUILDINGS, TECHNOLOGIES
    except Exception:
        return "buildings"
    for catalog in (BUILDINGS, TECHNOLOGIES):
        for meta in (catalog or {}).values():
            name = str((meta or {}).get("name_pl") or (meta or {}).get("name_en") or "").strip().lower()
            if name and name in text:
                return "lf_buildings" if catalog is BUILDINGS else "lf_research"
    return "buildings"


def _is_sat(row: dict[str, Any] | None) -> bool:
    item = row or {}
    return _kind_of(item) == "ship" or _int(item.get("item_id")) == _SAT


def _waits_dispatch(row: dict[str, Any] | None) -> bool:
    item = row or {}
    if str(item.get("wait_for") or "") == _WAIT_DOSYL:
        return True
    if str(item.get("status") or "") == _WAIT_DOSYL:
        return True
    return False


def _hub_pool(account: Any, hub_pool: dict[str, Any] | None) -> dict[str, int]:
    src = hub_pool if isinstance(hub_pool, dict) else {}
    if not src and account is not None:
        src = getattr(account, "hub_stock", None) or {}
    pool = {}
    for key in _RES:
        pool[key] = max(0, _int(src.get("pool_" + key) or src.get(key)))
    return pool


def _uncovered_gap_reason(
    order: dict[str, Any],
    account: Any,
    packs: list[dict[str, Any]] | None,
    *,
    hub_pool: dict[str, Any] | None = None,
    planet_id: str = "",
) -> str:
    """Luka bez paczki: liczby z puli huba po wcześniejszych paczkach."""
    from backend.bot.game.account.hub_queue import coverage_why

    pool = _hub_pool(account, hub_pool)
    first_names: list[str] = []
    for pack in packs or []:
        if not isinstance(pack, dict):
            continue
        for key in _RES:
            pool[key] = max(0, int(pool[key]) - _int(pack.get(key)))
        name = str(pack.get("place") or pack.get("planet") or "").strip()
        if name and name not in first_names:
            first_names.append(name)
    need = _cost(order)
    why = coverage_why(
        {"metal": need["metal"], "crystal": need["crystal"], "deuterium": need["deuterium"]},
        pool,
        first_names=first_names,
    )
    return "bez pokrycia: " + why


def _gap_reason(row: dict[str, Any] | None) -> str:
    item = row or {}
    wait = str(item.get("wait_for") or "").strip()
    if wait == _WAIT_DOSYL:
        return "czeka na dosył"
    names = {"metal": "brak metalu", "crystal": "brak kryształu", "deuterium": "brak deuteru"}
    if wait in names:
        return names[wait]
    if wait in ("storage", "magazyn", "mag"):
        return "magazyn"
    lack = _cost(
        {
            "metal": item.get("lack_metal"),
            "crystal": item.get("lack_crystal"),
            "deuterium": item.get("lack_deuterium"),
        }
    )
    if lack["metal"] > 0:
        return "brak metalu"
    if lack["crystal"] > 0:
        return "brak kryształu"
    if lack["deuterium"] > 0:
        return "brak deuteru"
    return "czeka na surowce"


def _eco_plan_what(planet: Any, order: dict[str, Any]) -> str:
    title = _label(order)
    item_id = _int(order.get("item_id") or order.get("id"))
    if item_id not in (1, 2, 3) or planet is None:
        return title
    from backend.bot.game.account.eco_energy import eco_sats_needed, plan_energy_suffix

    paid = bool(order.get("paid") or str(order.get("why") or "") in ("in_game", "queue_plan"))
    qty = _int(order.get("sat_qty"))
    if qty < 1:
        qty = eco_sats_needed(planet, None if paid else [order])
    extra = plan_energy_suffix(planet, order, qty)
    if "Satelita" in title and extra.startswith("+ Satelita"):
        energy_bit = extra.split(" · ", 1)[-1] if " · " in extra else ""
        extra = energy_bit
    if extra and extra not in title:
        return f"{title} · {extra}" if title else extra
    return title


def _merge_mine_sats(orders: list[dict[str, Any]]) -> list[dict[str, Any]]:
    used: set[int] = set()
    out: list[dict[str, Any]] = []
    from backend.bot.game.account.eco_energy import eco_step_id, sat_belongs_to_step, stamp_eco_step

    stamped = [stamp_eco_step(dict(order)) for order in orders]
    leftover_plain = [
        (j, sat)
        for j, sat in enumerate(stamped)
        if _is_sat(sat) and not eco_step_id(sat)
    ]
    for i, order in enumerate(stamped):
        if i in used:
            continue
        if _kind_of(order) != "building" or _int(order.get("item_id")) not in (1, 2, 3):
            out.append(dict(order))
            continue
        sats = []
        for j, sat in enumerate(stamped):
            if j == i or j in used or not _is_sat(sat):
                continue
            if sat_belongs_to_step(order, sat):
                sats.append(sat)
                used.add(j)
        if not sats and leftover_plain:
            j, sat = leftover_plain.pop(0)
            if j not in used:
                sats.append(sat)
                used.add(j)
        row = dict(order)
        if sats:
            qty = sum(max(1, _int(sat.get("quantity"), 1)) for sat in sats)
            extra = {key: 0 for key in _RES}
            for sat in sats:
                extra = _add_cost(extra, _cost(sat))
            cost = _add_cost(_cost(order), extra)
            row.update(cost)
            row["sat_qty"] = qty
            title = _label(order)
            row["label"] = title if "Satelita" in title else f"{title} + Satelita słoneczny ×{qty}"
        out.append(row)
    return out


def _queue_rows(planet: Any, account: Any, *, now: float) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []

    def add_queue(items: Any, *, kind: str, queue: str) -> None:
        live = [row for row in (items or []) if isinstance(row, dict)]
        for row in live:
            start = _ts(row.get("start_at") or row.get("start"))
            end = _ts(row.get("end_at") or row.get("end"))
            if end is None or end <= now:
                continue
            item = {
                "kind": kind,
                "queue": queue,
                "item_id": _int(row.get("id") or row.get("item_id") or row.get("tech_id")),
                "name": str(row.get("name") or ""),
                "to_level": _int(row.get("to") or row.get("to_level")),
                "quantity": max(1, _int(row.get("quantity"), 1)),
                "start_at": start,
                "complete_at": end,
                "seconds": max(0, int((end - start) if start else 0)),
                "paid": True,
                "metal": 0,
                "crystal": 0,
                "deuterium": 0,
            }
            item["label"] = _label(item)
            rows.append(item)

    add_queue(getattr(planet, "build_queue", None), kind="building", queue="buildings")
    add_queue(getattr(planet, "ship_queue", None), kind="ship", queue="shipyard")
    add_queue(getattr(planet, "lf_building_queue", None), kind="lf_building", queue="lf_buildings")
    add_queue(getattr(planet, "lf_research_queue", None), kind="lf_research", queue="lf_research")
    lab_id = ""
    try:
        from backend.bot.core.state.settings import settings

        lab_id = str(getattr(settings, "research_lab_planet_id", "") or "")
    except Exception:
        lab_id = ""
    if lab_id and str(getattr(planet, "id", "") or "") == lab_id:
        add_queue(getattr(account, "research_queue", None), kind="research", queue="research")
    rows.sort(key=lambda row: (_ts(row.get("start_at")) or now, _ts(row.get("complete_at")) or now))
    return rows


def _pack_status(pack: dict[str, Any], now: float) -> str:
    dep = _ts(pack.get("dep_at"))
    arr = _ts(pack.get("arr_at"))
    if arr is not None and now >= arr:
        return "doleciał"
    if dep is not None and now >= dep:
        return "leci"
    if pack.get("flying") and (dep is None or now >= (dep or 0)):
        if arr is None or now < arr:
            return "leci"
    return "planowany"


def _same_step(pack: dict[str, Any], order: dict[str, Any]) -> bool:
    step = str(pack.get("step") or "").strip().lower()
    label = _label(order).lower()
    if step and label and (step in label or label in step):
        return True
    start = _ts(order.get("start_at"))
    pack_start = _ts(pack.get("step_start_at"))
    if start is not None and pack_start is not None and abs(start - pack_start) <= 120:
        return True
    arr = _ts(pack.get("arr_at"))
    if start is not None and arr is not None and 0 <= start - arr <= 180:
        return True
    return False


def _remain(kind: str, start: float | None, end: float | None, now: float) -> dict[str, Any]:
    if kind in ("running", "flying"):
        if end is None:
            return {"remain_s": None, "remain_kind": "none", "remain_why": "brak czasu końca"}
        left = end - now
        if left != left:
            return {"remain_s": None, "remain_kind": "none", "remain_why": "czas nie do policzenia"}
        return {"remain_s": max(0, int(round(left))), "remain_kind": "end", "remain_why": ""}
    if kind in ("done",):
        if start is None or end is None or end < start:
            return {"remain_s": None, "remain_kind": "none", "remain_why": "brak czasu trwania"}
        span = end - start
        if span != span:
            return {"remain_s": None, "remain_kind": "none", "remain_why": "czas nie do policzenia"}
        return {"remain_s": max(0, int(round(span))), "remain_kind": "duration", "remain_why": ""}
    if start is None:
        return {"remain_s": None, "remain_kind": "none", "remain_why": "brak czasu startu"}
    left = start - now
    if left != left:
        return {"remain_s": None, "remain_kind": "none", "remain_why": "czas nie do policzenia"}
    if left <= 0 and end is not None:
        return _remain("running", start, end, now)
    return {"remain_s": max(0, int(round(left))), "remain_kind": "start", "remain_why": ""}


def _progress(start: float | None, end: float | None, now: float) -> float | None:
    if start is None or end is None or end <= start:
        return None
    pct = (now - start) / (end - start)
    if pct != pct:
        return None
    return max(0.0, min(1.0, pct))


def _row_base(**kwargs: Any) -> dict[str, Any]:
    row = {
        "kind": "",
        "state": "",
        "what": "",
        "start_at": None,
        "end_at": None,
        "cost": {"metal": 0, "crystal": 0, "deuterium": 0},
        "source": None,
        "progress": None,
        "gap_reason": "",
        "dispatch": None,
        "impact": None,
        "remain_s": None,
        "remain_kind": "none",
        "remain_why": "",
        "queue": "",
    }
    row.update(kwargs)
    return row


def _impact_text(
    *,
    start_with: float | None,
    start_without: float | None,
    now: float,
) -> dict[str, Any]:
    week = now + _WEEK_S
    without_late = start_without is None or start_without > week
    return {
        "start_with": start_with,
        "start_without": None if without_late else start_without,
        "without_late": without_late,
    }


def starts_without_dispatch(planet: Any, *, now: float, include_lf: bool = True) -> dict[str, float | None]:
    """Start kroków z tej samej osi, ale bez planned_arrivals."""
    from backend.bot.game.account.axis import simulate_planet_axis
    from backend.bot.game.account.timeline import (
        clear_planned_drops,
        plan_axis_pass,
        set_axis_pass,
        set_planned_drops,
        _planned_drops,
    )
    from backend.bot.game.lifeforms.dispatch import lf_axis_on

    saved_pass = plan_axis_pass()
    saved = {key: list(rows) for key, rows in (_planned_drops or {}).items()}
    out: dict[str, float | None] = {}
    try:
        clear_planned_drops()
        set_axis_pass(1)
        axis = simulate_planet_axis(
            planet,
            now,
            eco_orders=None,
            include_lf=bool(include_lf) and lf_axis_on(planet),
        )
        rows = (
            list(axis.get("orders") or [])
            + list(axis.get("lf_buildings") or [])
            + list(axis.get("lf_research") or [])
            + list(axis.get("research") or [])
        )
        for row in _merge_mine_sats([dict(item) for item in rows if isinstance(item, dict)]):
            key = _label(row)
            out[key] = _ts(row.get("start_at"))
    except Exception:
        return out
    finally:
        set_planned_drops(saved)
        set_axis_pass(saved_pass)
    return out


def build_plan_list(
    planet: Any,
    schedule_row: dict[str, Any] | None,
    packs: list[dict[str, Any]] | None,
    *,
    account: Any = None,
    now: float | None = None,
    starts_without: dict[str, float | None] | None = None,
    hub_pool: dict[str, Any] | None = None,
) -> dict[str, Any]:
    moment = time.time() if now is None else float(now)
    row = schedule_row if isinstance(schedule_row, dict) else {}
    orders = []
    for key in ("orders", "lf_buildings", "lf_research", "research"):
        for item in row.get(key) or []:
            if isinstance(item, dict):
                orders.append(dict(item))
    orders = _merge_mine_sats(orders)
    running = _queue_rows(planet, account if account is not None else getattr(planet, "account", None), now=moment)
    running_labels = {_label(item) for item in running}
    future = []
    for order in orders:
        if order.get("paid") or str(order.get("why") or "") in ("in_game", "queue_plan"):
            continue
        if _label(order) in running_labels:
            continue
        start = _ts(order.get("start_at"))
        end = _ts(order.get("complete_at"))
        if start is not None and end is not None and end <= moment:
            continue
        if start is not None and start <= moment and end is not None and end > moment:
            continue
        future.append(order)
    future.sort(
        key=lambda item: (
            _ts(item.get("start_at")) if _ts(item.get("start_at")) is not None else 10**12,
            _label(item),
        )
    )

    from backend.bot.game.account.place_names import planet_label

    dest_name = planet_label(planet) if planet is not None else ""
    planet_packs = [
        dict(pack)
        for pack in (packs or [])
        if isinstance(pack, dict) and str(pack.get("planet_id") or "") == str(getattr(planet, "id", "") or "")
    ]
    planet_packs.sort(key=lambda pack: (_ts(pack.get("arr_at")) or 10**12, _ts(pack.get("dep_at")) or 0))

    without = starts_without if isinstance(starts_without, dict) else {}
    rows: list[dict[str, Any]] = []
    for item in running:
        start = _ts(item.get("start_at"))
        end = _ts(item.get("complete_at"))
        remain = _remain("running", start, end, moment)
        rows.append(
            _row_base(
                kind="running",
                state="W TOKU",
                what=_eco_plan_what(planet, item),
                start_at=start,
                end_at=end,
                progress=_progress(start, end, moment),
                queue=_queue_of(item),
                **remain,
            )
        )

    last_end = moment
    if running:
        last_end = max((_ts(item.get("complete_at")) or moment) for item in running)

    used_packs: set[int] = set()
    for order in future:
        start = _ts(order.get("start_at"))
        end = _ts(order.get("complete_at"))
        waits = _waits_dispatch(order)
        reason = _gap_reason(order)
        matched: list[tuple[int, dict[str, Any]]] = []
        for i, pack in enumerate(planet_packs):
            if i in used_packs:
                continue
            if _same_step(pack, order):
                matched.append((i, pack))
                if not waits:
                    break

        if start is None and matched:
            start = _ts(matched[0][1].get("arr_at"))
            if start is not None and start < last_end:
                start = last_end
            if start is not None and end is None:
                seconds = max(1, _int(order.get("seconds"), 1))
                end = start + seconds
        if start is not None and start < last_end:
            start = last_end

        gap_from = last_end
        gap_to = start
        pack_arr = None
        if matched:
            pack_arr = _ts(matched[0][1].get("arr_at"))
        # Krok z pokrytą paczką czeka na dosył, nawet gdy oś pisała „brak metalu”.
        if matched:
            waits = True
            reason = "czeka na dosył"
        if waits:
            gap_to = pack_arr
        if waits and not matched:
            reason = _uncovered_gap_reason(
                order,
                account,
                packs,
                hub_pool=hub_pool,
                planet_id=str(getattr(planet, "id", "") or ""),
            )
        need_gap = False
        if waits and (pack_arr is None or pack_arr > gap_from + 1):
            need_gap = True
        elif start is not None and start > gap_from + _GAP_S:
            need_gap = True
            if not reason or reason == "czeka na surowce":
                reason = _gap_reason(order)

        merged = False
        if need_gap and waits and matched:
            pack_i, pack = matched[0]
            arr = _ts(pack.get("arr_at"))
            if arr is not None and arr > gap_from + 1:
                status = _pack_status(pack, moment)
                state = {
                    "planowany": "CZEKA NA DOSYŁ",
                    "leci": "DOSYŁ LECI",
                    "doleciał": "DOSYŁ DOLECIAŁ",
                }.get(status, "CZEKA NA DOSYŁ")
                remain_kind = "flying" if status == "leci" else ("done" if status == "doleciał" else "plan")
                remain_start = gap_from
                remain_end = arr
                remain = _remain(
                    "flying" if status == "leci" else ("done" if status == "doleciał" else "future"),
                    remain_start if status != "planowany" else (_ts(pack.get("dep_at")) or gap_from),
                    remain_end,
                    moment,
                )
                if status == "planowany":
                    remain = _remain("future", _ts(pack.get("dep_at")) or arr, arr, moment)
                impact = _impact_text(
                    start_with=start if start is not None else arr,
                    start_without=without.get(_label(order)),
                    now=moment,
                )
                rows.append(
                    _row_base(
                        kind="merged",
                        state=state,
                        what=str(pack.get("step") or _label(order)),
                        start_at=gap_from,
                        end_at=arr,
                        gap_reason="czeka na dosył",
                        dispatch={
                            "from": str(pack.get("origin") or pack.get("from") or "hub"),
                            "planet": dest_name or str(pack.get("place") or ""),
                            "metal": _int(pack.get("metal")),
                            "crystal": _int(pack.get("crystal")),
                            "deuterium": _int(pack.get("deuterium")),
                            "dep_at": _ts(pack.get("dep_at")),
                            "arr_at": arr,
                            "status": status,
                            "step": str(pack.get("step") or _label(order)),
                        },
                        impact=impact,
                        queue=_queue_of(order),
                        **remain,
                    )
                )
                used_packs.add(pack_i)
                merged = True
                last_end = arr or last_end

        if need_gap and not merged:
            remain = _remain("future", gap_from, gap_to, moment)
            if gap_to is None:
                remain = {"remain_s": None, "remain_kind": "none", "remain_why": "brak czasu końca przerwy"}
            else:
                remain = {
                    "remain_s": max(0, int(round(gap_to - gap_from))),
                    "remain_kind": "duration",
                    "remain_why": "",
                }
            rows.append(
                _row_base(
                    kind="gap",
                    state="PRZERWA",
                    what=reason,
                    start_at=gap_from,
                    end_at=gap_to,
                    gap_reason=reason,
                    queue=_queue_of(order),
                    **remain,
                )
            )
            if gap_to is not None:
                last_end = gap_to

        if not merged:
            for pack_i, pack in matched:
                if pack_i in used_packs:
                    continue
                status = _pack_status(pack, moment)
                dep = _ts(pack.get("dep_at"))
                arr = _ts(pack.get("arr_at"))
                remain = _remain(
                    "flying" if status == "leci" else ("done" if status == "doleciał" else "future"),
                    dep,
                    arr,
                    moment,
                )
                impact = _impact_text(
                    start_with=start,
                    start_without=without.get(_label(order)),
                    now=moment,
                )
                rows.append(
                    _row_base(
                        kind="dispatch",
                        state="DOSYŁ",
                        what=str(pack.get("step") or _label(order)),
                        start_at=dep,
                        end_at=arr,
                        dispatch={
                            "from": str(pack.get("origin") or pack.get("from") or "hub"),
                            "planet": dest_name or str(pack.get("place") or ""),
                            "metal": _int(pack.get("metal")),
                            "crystal": _int(pack.get("crystal")),
                            "deuterium": _int(pack.get("deuterium")),
                            "dep_at": dep,
                            "arr_at": arr,
                            "status": status,
                            "step": str(pack.get("step") or _label(order)),
                        },
                        impact=impact,
                        queue=_queue_of(order),
                        **remain,
                    )
                )
                used_packs.add(pack_i)

        funded = bool(matched) or waits
        source = "dispatch" if funded else "own"
        plan_what = _eco_plan_what(planet, order)
        if matched:
            step = str(matched[0][1].get("step") or "").strip()
            if step and plan_what and plan_what in step:
                plan_what = step
        if start is None and not waits:
            remain = {"remain_s": None, "remain_kind": "none", "remain_why": "brak czasu startu"}
        elif waits and start is None:
            remain = {"remain_s": None, "remain_kind": "none", "remain_why": "czeka na dosył"}
        else:
            remain = _remain("future", start, end, moment)
        rows.append(
            _row_base(
                kind="plan",
                state="PLAN",
                what=plan_what,
                start_at=start,
                end_at=end,
                cost=_cost(order),
                source=source,
                queue=_queue_of(order),
                **remain,
            )
        )
        if end is not None:
            last_end = end
        elif start is not None:
            last_end = start

    for i, pack in enumerate(planet_packs):
        if i in used_packs:
            continue
        status = _pack_status(pack, moment)
        dep = _ts(pack.get("dep_at"))
        arr = _ts(pack.get("arr_at"))
        remain = _remain(
            "flying" if status == "leci" else ("done" if status == "doleciał" else "future"),
            dep,
            arr,
            moment,
        )
        rows.append(
            _row_base(
                kind="dispatch",
                state="DOSYŁ",
                what=str(pack.get("step") or "dosył"),
                start_at=dep,
                end_at=arr,
                dispatch={
                    "from": str(pack.get("origin") or pack.get("from") or "hub"),
                    "metal": _int(pack.get("metal")),
                    "crystal": _int(pack.get("crystal")),
                    "deuterium": _int(pack.get("deuterium")),
                    "dep_at": dep,
                    "arr_at": arr,
                    "status": status,
                    "step": str(pack.get("step") or ""),
                },
                queue=_queue_from_step(str(pack.get("step") or "")),
                **remain,
            )
        )

    _fill_plan_row_queues(rows)

    flying_n = 0
    planned_n = 0
    gaps_s = 0
    plan_until = None
    for item in rows:
        if item["kind"] in ("dispatch", "merged"):
            status = str((item.get("dispatch") or {}).get("status") or "")
            if status == "leci":
                flying_n += 1
            elif status == "planowany":
                planned_n += 1
        if item["kind"] in ("gap", "merged"):
            a = _ts(item.get("start_at"))
            b = _ts(item.get("end_at"))
            if a is not None and b is not None and b > a:
                gaps_s += int(round(b - a))
            elif a is not None and b is not None and a > b:
                gaps_s += 0
        end = _ts(item.get("end_at"))
        if end is not None:
            plan_until = end if plan_until is None else max(plan_until, end)

    if planet is not None:
        try:
            from backend.bot.game.account.eco_roi import skip_plan_rows

            rows.extend(skip_plan_rows(planet))
        except Exception:
            pass

    return {
        "summary": {
            "flying": flying_n,
            "planned": planned_n,
            "gaps_s": gaps_s,
            "plan_until": plan_until,
        },
        "rows": rows,
        "now": moment,
    }


def attach_plan_lists(
    painted: dict[str, Any],
    account: Any,
    *,
    packs: list[dict[str, Any]] | None = None,
    now: float | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    moment = time.time() if now is None else float(now)
    planets = painted.get("planets") if isinstance(painted.get("planets"), dict) else {}
    pack_rows = packs
    if pack_rows is None:
        try:
            from backend.bot.game.account.times import build_dispatch_packs

            pack_rows = build_dispatch_packs(account, painted)
        except Exception:
            pack_rows = []
    for pid, row in planets.items():
        if not isinstance(row, dict) or row.get("ok") is False:
            continue
        planet = account.planet(str(pid)) if hasattr(account, "planet") else None
        if planet is None:
            continue
        without = None
        has_pack = any(str(pack.get("planet_id") or "") == str(pid) for pack in pack_rows or [])
        if has_pack:
            without = starts_without_dispatch(planet, now=moment, include_lf=include_lf)
        hub_pool = painted.get("hub") if isinstance(painted.get("hub"), dict) else None
        row["plan_list"] = build_plan_list(
            planet,
            row,
            pack_rows,
            account=account,
            now=moment,
            starts_without=without,
            hub_pool=hub_pool,
        )
    return painted
