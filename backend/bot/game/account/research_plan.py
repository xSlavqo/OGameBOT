"""Plan autobadań: kolejka +1 / +5. Bot trzyma tylko aktywne badanie w grze."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.game.account.locks import labs_hold_research, research_blocked_until
from backend.bot.game.calc.costs import upgrade
from backend.bot.game.calc.data import RESEARCH, RESEARCH_REQ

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


def _level_at(account: Any, levels: dict[int, int] | None, item_id: int) -> int:
    if levels is not None and int(item_id) in levels:
        return int(levels.get(int(item_id)) or 0)
    return int(account.research(int(item_id)) or 0)


def next_job_at_levels(account: Any, levels: dict[int, int]) -> dict[str, Any] | None:
    """
    Następne badanie przy podanych poziomach.
    Nie rusza konta: bez prune_done i bez zapisu researches.
    """
    from backend.bot.core.state.settings import settings

    plan = list(getattr(account, "research_plan", None) or [])
    for job in plan:
        item_id = _int(job.get("id"))
        to_level = _int(job.get("to"))
        have = _level_at(account, levels, item_id)
        if have >= to_level:
            continue
        if queue_covers(account, job):
            continue
        row = dict(job)
        row["from"] = have
        return row
    if plan:
        # Ręczny plan jeszcze nie domknięty na tych poziomach — bez automatu.
        still_open = False
        for job in plan:
            if _level_at(account, levels, _int(job.get("id"))) < _int(job.get("to")):
                still_open = True
                break
        if still_open:
            return None
    if not bool(getattr(settings, "auto_research_enabled", False)):
        return None
    caps = auto_max_levels()
    hours_cap = auto_max_hours()
    msbn_cap = msbn_auto_cap(account)
    best: tuple[float, int, int, dict[str, Any]] | None = None
    for item_id in RESEARCH:
        cap = msbn_cap if int(item_id) == _IRN else int(caps.get(int(item_id), 0) or 0)
        if cap <= 0:
            continue
        current = _level_at(account, levels, int(item_id))
        if current >= cap:
            continue
        if not research_reqs_ok(account, int(item_id), levels=levels):
            continue
        job = {
            "id": int(item_id),
            "kind": "one",
            "from": current,
            "to": current + 1,
            "name": str(RESEARCH[item_id][1]),
            "auto": True,
        }
        cost = job_cost(account, job)
        seconds = int(cost.get("seconds") or 0)
        if hours_cap > 0 and seconds > hours_cap * 3600 + 1e-6:
            continue
        key = (cost_321(cost), seconds, int(item_id), job)
        if best is None or key[:3] < best[:3]:
            best = key
    if best is None:
        return None
    return dict(best[3])


def cost_321(cost: dict[str, Any]) -> float:
    """Koszt w metalu przy kursie 3:2:1 (M + 1.5 K + 3 D)."""
    metal = float(cost.get("metal") or 0)
    crystal = float(cost.get("crystal") or 0)
    deuterium = float(cost.get("deuterium") or 0)
    return metal + 1.5 * crystal + 3.0 * deuterium


def default_auto_levels() -> dict[str, int]:
    from backend.bot.core.state.settings import _DEFAULTS

    raw = _DEFAULTS.get("auto_research_max_levels") or {}
    out: dict[str, int] = {}
    for key, value in raw.items():
        if _int(key) == _IRN:
            continue
        out[str(key)] = max(0, _int(value))
    return out


def manual_level_ids() -> list[str]:
    """Id badań z ręcznym limitem. MSBN (123) tu nie wchodzi."""
    return [str(item_id) for item_id in RESEARCH if int(item_id) != _IRN]


def auto_max_levels() -> dict[int, int]:
    """Limity z settings, brakujące id biorą domyślne. MSBN nie ma wpisu."""
    from backend.bot.core.state.settings import settings

    merged = default_auto_levels()
    raw = getattr(settings, "auto_research_max_levels", None)
    if isinstance(raw, dict):
        for key, value in raw.items():
            item_id = _int(key)
            if item_id not in RESEARCH or item_id == _IRN:
                continue
            merged[str(item_id)] = max(0, _int(value))
    return {int(key): int(val) for key, val in merged.items()}


def stored_auto_levels() -> dict[str, int]:
    """Aktualne limity bez MSBN — baza pod zapis jednego klucza."""
    return {str(key): int(val) for key, val in auto_max_levels().items()}


def merge_auto_levels_patch(raw: Any) -> dict[str, int]:
    """
    Zapis limitów z panelu.
    Pusta lista nic nie zmienia. Brakujące klucze zostają.
    Wpis 123 jest ignorowany i nie wraca do pliku.
    """
    from backend.bot.log import logger

    current = stored_auto_levels()
    expected = manual_level_ids()
    if not isinstance(raw, dict) or not raw:
        got = 0 if not isinstance(raw, dict) else len(raw)
        logger.error(
            "Limity badań: pusta lista z panelu (przyszło %s kluczy, jest %s) — nic nie zapisuję",
            got,
            len(current),
        )
        raise ValueError("pusta lista limitów")
    incoming: dict[str, int] = {}
    for key_id, value in raw.items():
        item_id = _int(key_id)
        if item_id == _IRN:
            continue
        if item_id not in RESEARCH:
            continue
        incoming[str(item_id)] = max(0, _int(value))
    if not incoming:
        logger.error(
            "Limity badań: pusta lista z panelu (przyszło %s kluczy, jest %s) — nic nie zapisuję",
            len(raw),
            len(current),
        )
        raise ValueError("pusta lista limitów")
    missing = [key for key in expected if key not in incoming]
    if len(incoming) > 1 and missing:
        logger.error(
            "Limity badań: niepełna lista (przyszło %s, brakuje %s, oczekiwane %s) — brakujące bez zmian",
            len(incoming),
            len(missing),
            len(expected),
        )
    merged = dict(current)
    for key, value in incoming.items():
        merged[key] = int(value)
    merged.pop("123", None)
    return merged


def auto_max_hours() -> float:
    from backend.bot.core.state.settings import settings

    try:
        hours = float(getattr(settings, "auto_research_max_hours", 24.0) or 0)
    except (TypeError, ValueError):
        hours = 24.0
    return max(0.0, hours)


def planet_count(account: Any) -> int:
    planets = getattr(account, "planets", None) or {}
    return len(planets)


def msbn_auto_cap(account: Any) -> int:
    """MSBN powyżej liczba_planet-1 nic nie daje."""
    return max(0, planet_count(account) - 1)


def research_reqs_ok(
    account: Any,
    item_id: int,
    *,
    levels: dict[int, int] | None = None,
) -> bool:
    """Lab na planecie badań + wymagane technologie. Grawitony: 300k energii."""
    item_id = int(item_id)
    req = RESEARCH_REQ.get(item_id)
    if req is None:
        return False
    need_lab, techs = req
    planet = account.planet(lab_id(account))
    if planet is None:
        return False
    if int(planet.level(_LAB) or 0) < int(need_lab):
        return False
    for tech_id, need in (techs or {}).items():
        have = (
            int(levels.get(int(tech_id), 0) or 0)
            if levels is not None
            else account.research(int(tech_id))
        )
        if have < int(need):
            return False
    if item_id == 199:
        energy = planet.energy_left
        if energy is None or int(energy) < 300_000:
            return False
    return True


def researches_after_queue(account: Any) -> dict[int, int]:
    """Poziomy badań po zejściu aktualnej kolejki gry (kolejny klik)."""
    levels = {int(item_id): int(account.research(int(item_id)) or 0) for item_id in RESEARCH}
    for row in account.research_queue or []:
        item_id = _int(row.get("id"))
        to_level = _int(row.get("to"))
        if item_id not in RESEARCH or to_level <= 0:
            continue
        levels[item_id] = max(int(levels.get(item_id) or 0), to_level)
    return levels


def pick_auto_job(account: Any) -> dict[str, Any] | None:
    """
    Najtańsze +1 po koszcie 3:2:1, przy remisie krótszy czas.
    Tylko gdy ręczna kolejka jest pusta i auto_research_enabled.
    Pomija badanie, które już leci w kolejce gry — wtedy bierze następny klik.
    """
    from backend.bot.core.state.settings import settings

    if not bool(getattr(settings, "auto_research_enabled", False)):
        return None
    prune_done(account)
    if account.research_plan:
        return None
    caps = auto_max_levels()
    hours_cap = auto_max_hours()
    msbn_cap = msbn_auto_cap(account)
    after = researches_after_queue(account)
    best: tuple[float, int, int, dict[str, Any]] | None = None
    for item_id in RESEARCH:
        cap = msbn_cap if int(item_id) == _IRN else int(caps.get(int(item_id), 0) or 0)
        if cap <= 0:
            continue
        current = int(after.get(int(item_id), 0) or 0)
        if current >= cap:
            continue
        if not research_reqs_ok(account, int(item_id), levels=after):
            continue
        job = {
            "id": int(item_id),
            "kind": "one",
            "from": current,
            "to": current + 1,
            "name": str(RESEARCH[item_id][1]),
            "auto": True,
        }
        cost = job_cost(account, job)
        seconds = int(cost.get("seconds") or 0)
        if hours_cap > 0 and seconds > hours_cap * 3600 + 1e-6:
            continue
        key = (cost_321(cost), seconds, int(item_id), job)
        if best is None or key[:3] < best[:3]:
            best = key
    if best is None:
        return None
    return dict(best[3])


def next_job(account: Any) -> dict[str, Any] | None:
    """Ręczna kolejka ma pierwszeństwo; pusta → automat 3:2:1."""
    job = next_open_job(account)
    if job is not None:
        return job
    return pick_auto_job(account)


def research_click_on(account: Any) -> bool:
    """Czy bot ma klikać badania: ręczny plan albo automat."""
    from backend.bot.core.state.settings import settings

    prune_done(account)
    if account.research_plan:
        return bool(getattr(settings, "autoresearch_enabled", False))
    return bool(getattr(settings, "auto_research_enabled", False))


def auto_idle_why(account: Any) -> str:
    """Prawdziwy powód, czemu automat nie bierze badania. Bez zmiany limitów."""
    from backend.bot.core.state.settings import settings

    if not bool(getattr(settings, "auto_research_enabled", False)):
        return "moduł badań wyłączony"
    caps = auto_max_levels()
    hours_cap = auto_max_hours()
    msbn_cap = msbn_auto_cap(account)
    after = researches_after_queue(account)
    hours_block = ""
    req_block = ""
    open_n = 0
    for item_id in RESEARCH:
        cap = msbn_cap if int(item_id) == _IRN else int(caps.get(int(item_id), 0) or 0)
        current = int(after.get(int(item_id), 0) or 0)
        if cap <= 0 or current >= cap:
            continue
        open_n += 1
        if not research_reqs_ok(account, int(item_id), levels=after):
            if not req_block:
                req_block = f"{RESEARCH[item_id][1]}: brak wymagań"
            continue
        job = {
            "id": int(item_id),
            "kind": "one",
            "from": current,
            "to": current + 1,
            "name": str(RESEARCH[item_id][1]),
        }
        seconds = int(job_cost(account, job).get("seconds") or 0)
        if hours_cap > 0 and seconds > hours_cap * 3600 + 1e-6:
            hours = seconds / 3600.0
            hours_block = (
                f"{job['name']} {job['to']} trwa "
                f"{str(round(hours, 1)).replace('.', ',')} h, limit {str(hours_cap).replace('.', ',')} h"
            )
            continue
    if hours_block:
        return hours_block
    if req_block:
        return req_block
    if open_n <= 0:
        return "wszystkie badania na limicie"
    return "brak kandydata"


def auto_status(account: Any) -> dict[str, Any]:
    """Status do panelu WWW: następne badanie albo powód czekania."""
    from backend.bot.core.state.settings import settings

    prune_done(account)
    enabled = bool(getattr(settings, "auto_research_enabled", False))
    blocked_until, blocked_why = research_blocked_until(account, time.time())
    wait = ""
    nxt = None
    if account.research_plan:
        wait = "kolejka ręczna"
        nxt = next_open_job(account)
    elif not enabled:
        wait = "moduł badań wyłączony"
    elif account.research_queue:
        wait = "trwa badanie"
    elif labs_hold_research(account) or blocked_until > time.time() + 1e-6:
        wait = "czeka na Laby w planie"
    else:
        nxt = pick_auto_job(account)
        if nxt is None:
            wait = auto_idle_why(account)
    if nxt is not None and not wait:
        wait = ""
    cost = job_cost(account, nxt) if nxt is not None else None
    return {
        "enabled": enabled,
        "max_hours": auto_max_hours(),
        "max_levels": {str(k): int(v) for k, v in auto_max_levels().items()},
        "next": dict(nxt) if isinstance(nxt, dict) else None,
        "next_cost_321": cost_321(cost) if cost else 0,
        "next_seconds": int((cost or {}).get("seconds") or 0),
        "wait": wait,
        "planet_count": planet_count(account),
        "msbn_cap": msbn_auto_cap(account),
        "blocked_why": blocked_why,
    }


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
    if account.research_queue:
        return False
    until, _reason = research_blocked_until(account, time.time())
    if until > time.time() + 1e-6:
        return False
    return True


def need_now(account: Any, *, eta_s: float = 0) -> dict[str, Any] | None:
    """
    Następny klik, gdy lab wolny, albo 60 s przed końcem aktywnego (+ ogon +5).
    Budowa Labu (31) na dowolnej planecie wstrzymuje start badania.
    """
    job = next_job(account)
    if job is None:
        return None
    until, _reason = research_blocked_until(account, time.time())
    if until > time.time() + 1e-6:
        return None
    if lab_idle(account):
        return job
    remain = research_remain_s(account)
    if remain <= float(eta_s) + _ARRIVE_LEAD_S:
        return job
    return None


def lab_blocks_build(account: Any, planet_id: str) -> bool:
    """
    Budowa i badania są osobnymi kolejkami.
    Lab wstrzymuje tylko własne blokady z gry (locks), nie całą autobudowę.
    """
    return False


def lab_status(account: Any) -> dict[str, Any]:
    """Rezerwa / status labu dla orkiestratora: wolny lab, następny klik, blokady budów."""
    lid = lab_id(account)
    job = next_job(account)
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
    blocked_until, blocked_why = research_blocked_until(account, time.time())
    return {
        "lab_id": lid,
        "idle": lab_idle(account),
        "job": dict(job) if isinstance(job, dict) else None,
        "cost": cost,
        "remain_s": research_remain_s(account),
        "blocked": blocked,
        "research_blocked_until": blocked_until,
        "research_blocked_why": blocked_why,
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
    view = {
        "plan": rows,
        "plan_metal": sum_m,
        "plan_crystal": sum_c,
        "plan_deuterium": sum_d,
        "plan_seconds": sum_s,
        "open": next_open_job(account),
        "auto": auto_status(account),
    }
    from backend.bot.game.account.research_auto import enrich_research_preview

    return enrich_research_preview(account, view)
