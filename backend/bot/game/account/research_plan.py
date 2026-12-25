"""Plan autobadań: kolejka +1 / +5. Bot trzyma tylko aktywne badanie w grze."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.data import RESEARCH

_RES = ("metal", "crystal", "deuterium")
_LAB = 31
_IRN = 123
_ARRIVE_LEAD_S = 60
# Ten sam lot, gdy obie wysyłki w tym oknie.
_SAME_FLIGHT_S = 180


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_plan(raw: Any) -> list[dict[str, Any]]:
    """Lista zleceń: id badania, kind one|plus5, to = docelowy poziom."""
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw[:40]:
        if not isinstance(row, dict):
            continue
        item_id = _int(row.get("id"))
        if item_id not in RESEARCH:
            continue
        kind = str(row.get("kind") or "one")
        if kind not in ("one", "plus5"):
            kind = "one"
        to_level = _int(row.get("to"))
        if to_level <= 0:
            continue
        name = str(RESEARCH[item_id][1])
        out.append(
            {
                "id": item_id,
                "kind": kind,
                "to": to_level,
                "from": max(0, to_level - (5 if kind == "plus5" else 1)),
                "name": name,
            }
        )
    return out


def lab_id(account: Any) -> str:
    from backend.bot.game.account.hub_queue import lab_planet_id

    return lab_planet_id(account)


def lab_level(account: Any) -> int:
    planet = account.planet(lab_id(account))
    if planet is None:
        return 0
    irn = account.research(_IRN)
    others = sorted(
        (
            other.level(_LAB)
            for other in account.planets.values()
            if other.id != planet.id
        ),
        reverse=True,
    )
    return int(planet.level(_LAB)) + sum(others[:irn])


def _time_kw(account: Any) -> dict[str, Any]:
    uni = account.universe if isinstance(account.universe, dict) else {}
    speed = float(uni.get("research_speed") or account.economy_speed or 1) or 1
    return {
        "lab": lab_level(account),
        "research_speed": speed,
        "discoverer": account.player_class == "discoverer",
        "technocrat": bool(account.officer("technocrat")),
    }


def job_cost(account: Any, job: dict[str, Any]) -> dict[str, int]:
    item_id = _int(job.get("id"))
    to_level = _int(job.get("to"))
    from_level = _int(job.get("from"))
    if item_id not in RESEARCH or to_level <= from_level:
        return {key: 0 for key in _RES} | {"energy": 0, "seconds": 0}
    info = upgrade(item_id, from_level, to_level, **_time_kw(account))
    return {
        "metal": int(info["metal"]),
        "crystal": int(info["crystal"]),
        "deuterium": int(info["deuterium"]),
        "energy": int(info.get("energy") or 0),
        "seconds": int(info.get("seconds") or 0),
    }


def projected_level(account: Any, item_id: int, *, plan: list | None = None) -> int:
    lvl = account.research(item_id)
    for job in plan if plan is not None else (account.research_plan or []):
        if _int(job.get("id")) == int(item_id):
            lvl = max(lvl, _int(job.get("to")))
    return lvl


def add_job(account: Any, item_id: int, kind: str) -> dict[str, Any] | None:
    item_id = int(item_id)
    if item_id not in RESEARCH:
        return None
    kind = "plus5" if kind == "plus5" else "one"
    start = projected_level(account, item_id)
    to_level = start + (5 if kind == "plus5" else 1)
    job = {
        "id": item_id,
        "kind": kind,
        "from": start,
        "to": to_level,
        "name": str(RESEARCH[item_id][1]),
    }
    account.research_plan = list(account.research_plan or []) + [job]
    return job


def remove_job(account: Any, index: int) -> bool:
    plan = list(account.research_plan or [])
    if index < 0 or index >= len(plan):
        return False
    del plan[index]
    # Po wycięciu przelicz from/to kolejnych kroków tego samego techu.
    account.research_plan = _relabel(account, plan)
    return True


def _relabel(account: Any, plan: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[int, int] = {}
    out = []
    for job in plan:
        item_id = _int(job.get("id"))
        start = seen.get(item_id, account.research(item_id))
        kind = str(job.get("kind") or "one")
        span = 5 if kind == "plus5" else 1
        to_level = start + span
        seen[item_id] = to_level
        out.append(
            {
                "id": item_id,
                "kind": kind,
                "from": start,
                "to": to_level,
                "name": str(RESEARCH.get(item_id, ("", str(item_id)))[1]),
            }
        )
    return out


def prune_done(account: Any) -> None:
    """Zdejmij z planu to, co już jest na poziomie albo leci w kolejce gry."""
    plan = list(account.research_plan or [])
    kept = []
    for job in plan:
        item_id = _int(job.get("id"))
        to_level = _int(job.get("to"))
        if account.research(item_id) >= to_level:
            continue
        kept.append(job)
    account.research_plan = kept


def queue_covers(account: Any, job: dict[str, Any]) -> bool:
    """To zlecenie już jest w kolejce gry (opłacone +1 albo cała piątka)."""
    item_id = _int(job.get("id"))
    to_level = _int(job.get("to"))
    for row in account.research_queue or []:
        if _int(row.get("id")) != item_id:
            continue
        if _int(row.get("to")) >= to_level:
            return True
        # +5: ostatni slot może mieć to == job.to, pierwszy to == from+1
        if str(job.get("kind")) == "plus5" and _int(row.get("to")) > _int(job.get("from")):
            return True
    return False


def job_started(account: Any, job: dict[str, Any] | None) -> bool:
    if not job:
        return True
    if account.research(_int(job.get("id"))) >= _int(job.get("to")):
        return True
    return queue_covers(account, job)


def next_open_job(account: Any) -> dict[str, Any] | None:
    """Pierwsze zlecenie, którego jeszcze nie ma w grze."""
    prune_done(account)
    for job in account.research_plan or []:
        if not job_started(account, job):
            return job
    return None


def research_remain_s(account: Any, now: float | None = None) -> float:
    """Do końca ostatniego badania w kolejce gry."""
    ts = time.time() if now is None else float(now)
    last = 0.0
    for row in account.research_queue or []:
        end = float(row.get("end") or 0)
        if end > last:
            last = end
    if last <= 0:
        return 0.0
    return max(0.0, last - ts)


def lab_idle(account: Any) -> bool:
    return not bool(account.research_queue)


def need_now(account: Any, *, eta_s: float = 0) -> dict[str, Any] | None:
    """
    Następny klik, gdy lab wolny, albo 60 s przed końcem aktywnego (+ ogon +5).
    """
    job = next_open_job(account)
    if job is None:
        return None
    if lab_idle(account):
        return job
    remain = research_remain_s(account)
    if remain <= float(eta_s) + _ARRIVE_LEAD_S:
        return job
    return None


def lab_blocks_build(account: Any, planet_id: str) -> bool:
    """
    Na labie autobudowa czeka, gdy lab wolny i kolejny krok planu jeszcze nie wszedł w grę.
    Gdy badanie już leci w boxie — autobudowa może brać resztę kupki.
    """
    from backend.bot.core.state.settings import settings

    if not bool(getattr(settings, "autoresearch_enabled", False)):
        return False
    if not (account.research_plan or []):
        return False
    if str(planet_id) != lab_id(account):
        return False
    if not lab_idle(account):
        return False
    return next_open_job(account) is not None


def lab_status(account: Any) -> dict[str, Any]:
    """Rezerwa / status labu dla orkiestratora: wolny lab, następny klik, blokady budów."""
    lid = lab_id(account)
    job = next_open_job(account)
    blocked = {
        str(planet.id): lab_blocks_build(account, planet.id)
        for planet in (getattr(account, "planets", None) or {}).values()
    }
    cost = job_cost(account, job) if job is not None else {
        "metal": 0,
        "crystal": 0,
        "deuterium": 0,
        "energy": 0,
        "seconds": 0,
    }
    return {
        "lab_id": lid,
        "idle": lab_idle(account),
        "job": dict(job) if isinstance(job, dict) else None,
        "cost": cost,
        "remain_s": research_remain_s(account),
        "blocked": blocked,
    }


def plan_view(account: Any) -> dict[str, Any]:
    """Do WWW: zlecenia z kosztem i czasem + suma całego planu."""
    prune_done(account)
    rows = []
    sum_m = sum_c = sum_d = sum_s = 0
    for job in account.research_plan or []:
        cost = job_cost(account, job)
        sum_m += cost["metal"]
        sum_c += cost["crystal"]
        sum_d += cost["deuterium"]
        sum_s += cost["seconds"]
        rows.append(
            {
                **job,
                "metal": cost["metal"],
                "crystal": cost["crystal"],
                "deuterium": cost["deuterium"],
                "energy": cost["energy"],
                "seconds": cost["seconds"],
                "sum_metal": sum_m,
                "sum_crystal": sum_c,
                "sum_deuterium": sum_d,
                "sum_seconds": sum_s,
                "started": job_started(account, job),
            }
        )
    return {
        "plan": rows,
        "plan_metal": sum_m,
        "plan_crystal": sum_c,
        "plan_deuterium": sum_d,
        "plan_seconds": sum_s,
        "open": next_open_job(account),
    }
