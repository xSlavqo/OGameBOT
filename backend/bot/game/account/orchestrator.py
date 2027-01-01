"""
Orkiestrator planu konta: snapshot → oś → badania → dosył.

Wykonawcy (autobuild, research_auto, tick dosyłu) biorą gotowy wynik.
Stocznia wejdzie tu później tym samym łańcuchem, bez zmiany wykonawców.
"""

from __future__ import annotations

import threading
from typing import Any

from backend.bot.core.state.settings import settings
from backend.bot.game.account.dispatch import (
    dispatch_board,
    find_dispatch_origin,
    find_hub,
    outbound_transport_dests,
    plan_dispatch,
)
from backend.bot.game.account.hub_resolve import get_active_hub_id, planet_hub_fed
from backend.bot.game.account.incoming import flying_dests_from_pending, merge_incoming
from backend.bot.game.account.research_plan import lab_status
from backend.bot.game.account.schedule import request_and_schedule
from backend.bot.game.account.hub_queue import planned_arrivals
from backend.bot.game.account.timeline import (
    clear_plan_drops,
    clear_planned_drops,
    set_axis_pass,
    set_plan_drops,
    set_planned_drops,
)

# Jeden plan naraz: panel i bot nie liczą osi równolegle.
_plan_account_lock = threading.Lock()

_SCHEME_LIMIT = 10


def _live_trips() -> list:
    try:
        from backend.bot.game.fleet_watch import get_live_snapshot

        return list((get_live_snapshot() or {}).get("trips") or [])
    except Exception:
        return []


def collect_inputs(
    account: Any,
    *,
    trips: list | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Snapshot wejścia: hub, doloty (eventlista ∪ pending), loty TAM."""
    import time

    moment = time.time() if now is None else float(now)
    trip_rows = list(trips) if trips is not None else _live_trips()
    incoming = merge_incoming(account, after=moment)
    flying = outbound_transport_dests(trip_rows)
    flying |= flying_dests_from_pending(account)
    hub_id = get_active_hub_id(account, settings)
    hub = find_dispatch_origin(account)
    if hub is not None:
        hub_id = str(hub.id or hub_id)
    return {
        "now": moment,
        "hub_id": hub_id,
        "hub": hub,
        "incoming": incoming,
        "trips": trip_rows,
        "flying": flying,
        "pending_transports": dict(getattr(account, "pending_transports", None) or {}),
    }


def plan_schedule(
    account: Any,
    incoming: list[dict[str, Any]],
    *,
    now: float | None = None,
    limit: int = _SCHEME_LIMIT,
    planned: dict[str, list[dict[str, Any]]] | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Tylko oś i kolejność budów — bez dosyłu i bez klikania."""
    if planned is None:
        clear_planned_drops()
        set_axis_pass(1)
    else:
        set_planned_drops(planned)
        set_axis_pass(2)
    set_plan_drops(incoming)
    planets: dict[str, Any] = {}
    try:
        for planet in account.planets.values():
            if planet.temperature_max is None:
                planets[str(planet.id)] = {
                    "planet_id": planet.id,
                    "name": planet.name,
                    "ok": False,
                    "message": "brak temperature_max",
                }
                continue
            from backend.bot.game.lifeforms.dispatch import lf_axis_on

            planets[str(planet.id)] = request_and_schedule(
                planet,
                now=now,
                limit=max(1, int(limit)),
                hub_fed=planet_hub_fed(planet, account),
                include_lf=bool(include_lf) and lf_axis_on(planet),
            )
    finally:
        clear_plan_drops()
    return planets


def plan_account(
    account: Any,
    *,
    limit: int = _SCHEME_LIMIT,
    trips: list | None = None,
    now: float | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """
    Jeden plan konta:
    1) doloty z eventlisty i Account.pending_transports
    2) schedule (oś + orders)
    3) research_plan (status labu)
    4) dispatch + hub_queue
    5) drugi przebieg osi z planned_arrivals (gotowe teraz i zaplanowane na później)
    """
    with _plan_account_lock:
        return _plan_account_body(
            account,
            limit=limit,
            trips=trips,
            now=now,
            include_lf=include_lf,
        )


def _plan_account_body(
    account: Any,
    *,
    limit: int = _SCHEME_LIMIT,
    trips: list | None = None,
    now: float | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    # Klik i autobudowa czytają `real`. Oś, dosył i FŻ liczą na kopii.
    real = account
    if hasattr(account, "to_dict"):
        from backend.bot.game.account.model import Account

        account = Account.from_dict(account.to_dict())
    inputs = collect_inputs(account, trips=trips, now=now)
    incoming = list(inputs.get("incoming") or [])
    moment = inputs.get("now")
    try:
        planets = plan_schedule(
            account,
            incoming,
            now=moment,
            limit=limit,
            include_lf=include_lf,
        )
        research = lab_status(real)
        blocked = research.get("blocked") or {}
        from backend.bot.game.lifeforms.planner import plan_lf_planet

        lf_plans: dict[str, Any] = {}
        for pid, row in planets.items():
            if isinstance(row, dict):
                row["lab_blocked"] = bool(blocked.get(str(pid)))
            planet = account.planet(str(pid))
            if planet is not None:
                lf_plans[str(pid)] = plan_lf_planet(planet, now=moment)
                if isinstance(row, dict):
                    row["lf"] = lf_plans[str(pid)]
        dispatch = plan_dispatch(
            account,
            planets,
            hub=inputs.get("hub"),
            flying=set(inputs.get("flying") or []),
            now=moment,
        )
        planned = planned_arrivals(
            dispatch,
            now=moment,
            account=account,
            hub=inputs.get("hub"),
        )
        if planned:
            planets = plan_schedule(
                account,
                incoming,
                now=moment,
                limit=limit,
                planned=planned,
                include_lf=include_lf,
            )
            for pid, row in planets.items():
                if isinstance(row, dict):
                    row["lab_blocked"] = bool(blocked.get(str(pid)))
                    if str(pid) in lf_plans:
                        row["lf"] = lf_plans[str(pid)]
        for pid, row in planets.items():
            if isinstance(row, dict):
                row["dispatch"] = dispatch.get(str(pid)) or {}
        return {
            "planets": planets,
            "dispatch": dispatch,
            "research": research,
            "lf": lf_plans,
            "hub_id": inputs.get("hub_id") or "",
            "incoming": incoming,
            "planned_arrivals": planned,
            "queue_max": 5,
        }
    finally:
        # Następny request_and_schedule poza orkiestratorem = przebieg 1.
        clear_planned_drops()
        set_axis_pass(1)


def plan_for_readers(
    account: Any,
    *,
    who: str,
    limit: int = _SCHEME_LIMIT,
    trips: list | None = None,
    now: float | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Dosył i panel: plik planet_demand.json, przy starości plan_account()."""
    from backend.bot.game.account.demand import painted_from_file_or_plan

    return painted_from_file_or_plan(
        account,
        who=who,
        limit=limit,
        trips=trips,
        now=now,
        include_lf=include_lf,
    )


def plan_with_hub(
    account: Any,
    *,
    limit: int = _SCHEME_LIMIT,
    trips: list | None = None,
    include_lf: bool = True,
) -> dict[str, Any]:
    """Cienki wrapper — ten sam kształt co dawniej plan_with_hub."""
    return plan_for_readers(
        account,
        who="panel",
        limit=limit,
        trips=trips,
        include_lf=include_lf,
    )


def dispatch_board_view(account: Any, trips: list | None = None) -> dict[str, Any]:
    """Karta WWW Dosył: najpierw plik planet, potem kształt tablicy."""
    painted = plan_for_readers(account, who="panel", trips=trips)
    if painted.get("plan_computing"):
        return {
            "ok": True,
            "plan_computing": True,
            "enabled": False,
            "hub": None,
            "rows": [],
            "packs": [],
            "groups": {"flying": [], "planned": [], "arrived": [], "uncovered": []},
        }
    data = dispatch_board(account, trips, painted)
    try:
        from backend.bot.game.account.times import build_dispatch_packs

        data["packs"] = build_dispatch_packs(account, painted)
    except Exception:
        data["packs"] = []
    return data


def timeline_view(
    account: Any,
    *,
    trips: list | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Oś surowców z 2. przebiegu: prawdziwe floty + planned_arrivals."""
    from backend.bot.game.account.timeline import project_account

    painted = plan_for_readers(account, who="panel", trips=trips, now=now)
    with _plan_account_lock:
        incoming = list(painted.get("incoming") or [])
        planned = painted.get("planned_arrivals") or {}
        set_plan_drops(incoming)
        if planned:
            set_planned_drops(planned)
        else:
            clear_planned_drops()
        try:
            return project_account(account, now=now)
        finally:
            clear_plan_drops()
            clear_planned_drops()
