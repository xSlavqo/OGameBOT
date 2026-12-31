"""Status panelu: czysty komunikat, flota, lista nadchodzących akcji."""

from __future__ import annotations

import time
from typing import Any

_PLAN_CACHE_S = 2.0
_plan_cache: dict[str, Any] = {"at": 0.0, "rows": None}


def clean_notice(text: Any) -> str:
    """Zdejmij surowy prefiks [USER] z komunikatu panelu."""
    raw = str(text or "").strip()
    if raw.startswith("[USER]"):
        raw = raw[6:].strip()
    return raw


def notice_kind_of(notice: Any, kind: Any = "") -> str:
    """ok / warn / error. Stary [USER] bez kind = zwykła akcja."""
    want = str(kind or "").strip().lower()
    if want in ("ok", "warn", "error"):
        return want
    raw = str(notice or "").strip()
    if not raw:
        return ""
    if raw.startswith("[USER]"):
        return "ok"
    return "warn"


def _pos_label(position: Any) -> str:
    try:
        pos = int(position or 0)
    except (TypeError, ValueError):
        pos = 0
    if pos > 0:
        return f"{pos:03d}"
    return ""


def _item(kind: str, label: str, detail: str, at: float, now: float) -> dict[str, Any]:
    eta = max(0, int(round(float(at) - float(now))))
    return {
        "kind": kind,
        "label": label,
        "detail": str(detail or "").strip(),
        "at": float(at),
        "eta_s": eta,
    }


def _dispatch_rows(account: Any, trips: list | None, now: float) -> list[dict[str, Any]]:
    """Wiersze dosyłu z planera w pamięci. Cache 2 s, bez zapytań do gry."""
    cached_at = float(_plan_cache.get("at") or 0)
    cached_rows = _plan_cache.get("rows")
    if cached_rows is not None and (now - cached_at) < _PLAN_CACHE_S:
        return list(cached_rows)

    from backend.bot.game.account.orchestrator import plan_for_readers

    painted = plan_for_readers(account, who="panel", trips=trips, now=now)
    rows: list[dict[str, Any]] = []
    dispatch = painted.get("dispatch") or {}
    if isinstance(dispatch, dict):
        values = dispatch.values()
    else:
        values = dispatch or []
    for row in values:
        if not isinstance(row, dict):
            continue
        rows.append(row)
        follow = row.get("followup")
        if isinstance(follow, dict):
            rows.append(follow)
    _plan_cache["at"] = now
    _plan_cache["rows"] = rows
    return list(rows)


def _upcoming_dispatch(
    account: Any,
    *,
    now: float,
    trips: list | None,
    dispatch_rows: list[dict[str, Any]] | None,
    settings_obj: Any,
) -> dict[str, Any] | None:
    if not bool(getattr(settings_obj, "dispatch_enabled", False)):
        return None
    rows = dispatch_rows
    if rows is None:
        try:
            rows = _dispatch_rows(account, trips, now)
        except Exception:
            return None
    best: dict[str, Any] | None = None
    best_at = 0.0
    for row in rows or []:
        if not isinstance(row, dict) or row.get("is_hub"):
            continue
        send_at = float(row.get("send_at") or 0)
        if send_at <= 0:
            continue
        if best is None or send_at < best_at:
            best = row
            best_at = send_at
    if best is None:
        return None
    pack = str(best.get("pack_kind") or "")
    label = "Dosył (badania)" if pack in ("research", "both") else "Dosył"
    detail = _pos_label(best.get("position")) or str(best.get("name") or "")
    return _item("dispatch", label, detail, best_at, now)


def _upcoming_research(
    account: Any,
    *,
    now: float,
    settings_obj: Any,
) -> dict[str, Any] | None:
    from backend.bot.game.account.locks import research_blocked_until
    from backend.bot.game.account.research_plan import next_job, research_remain_s

    plan = list(getattr(account, "research_plan", None) or [])
    if plan:
        research_on = bool(getattr(settings_obj, "autoresearch_enabled", False))
    else:
        research_on = bool(getattr(settings_obj, "auto_research_enabled", False))
    if not research_on:
        return None
    remain = research_remain_s(account, now=now)
    queue = list(getattr(account, "research_queue", None) or [])
    if remain > 0 and queue:
        row = max(queue, key=lambda item: float(item.get("end") or 0))
        name = str(row.get("name") or "").strip()
        to_level = int(row.get("to") or 0)
        detail = f"{name} {to_level}".strip() if to_level else name
        return _item("research", "Badanie", detail or "koniec", now + remain, now)

    job = next_job(account)
    if job is None:
        return None
    blocked_until, _why = research_blocked_until(account, now)
    at = now
    if blocked_until > now + 1.0 and blocked_until < now + 7 * 86400:
        at = blocked_until
    name = str(job.get("name") or "").strip()
    to_level = int(job.get("to") or 0)
    detail = f"{name} {to_level}".strip() if to_level else name
    return _item("research", "Badanie", detail or "start", at, now)


def _upcoming_build(
    account: Any,
    *,
    now: float,
    settings_obj: Any,
) -> dict[str, Any] | None:
    from backend.bot.game.account.queue_flags import planet_queue_enabled

    if not bool(getattr(settings_obj, "autobuild_enabled", False)):
        return None
    best_end = 0.0
    best_detail = ""
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        if not planet_queue_enabled(str(getattr(planet, "id", "") or "")):
            continue
        queue = list(getattr(planet, "build_queue", None) or [])
        for i, row in enumerate(queue):
            if not planet.row_is_paid(row, i, now):
                continue
            end = float(row.get("end") or 0)
            if end <= now:
                continue
            if best_end <= 0 or end < best_end:
                best_end = end
                name = str(row.get("name") or "").strip()
                to_level = int(row.get("to") or 0)
                pos = _pos_label(getattr(planet, "position", 0))
                bits = []
                if name and to_level:
                    bits.append(f"{name} {to_level}")
                elif name:
                    bits.append(name)
                if pos:
                    bits.append(pos)
                best_detail = " · ".join(bits)
    if best_end <= 0:
        return None
    return _item("build", "Budowa", best_detail, best_end, now)


def _trip_return_at(trip: dict[str, Any], now: float) -> float:
    ret = trip.get("return") if isinstance(trip.get("return"), dict) else {}
    arr = float((ret or {}).get("arrival_time") or 0)
    if arr > now:
        return arr
    eta = float(trip.get("active_eta_s") or 0)
    if eta > 0:
        return now + eta
    return 0.0


def _upcoming_expo(
    *,
    now: float,
    trips: list | None,
    expedition_timer: dict[str, Any] | None,
    settings_obj: Any,
) -> dict[str, Any] | None:
    if not bool(getattr(settings_obj, "expedition_enabled", False)):
        return None
    best_at = 0.0
    best_detail = ""
    timer = expedition_timer if isinstance(expedition_timer, dict) else {}
    next_at = float(timer.get("next_at") or 0)
    phase = str(timer.get("phase") or "")
    if next_at > 0:
        best_at = next_at
        labels = {
            "wake": "start fali",
            "resend_pause": "następna fala",
            "return_confirm": "powrót",
            "slots_blocked": "sloty",
            "no_astro": "sloty",
        }
        best_detail = labels.get(phase, "fala")

    for trip in trips or []:
        if not isinstance(trip, dict):
            continue
        if not trip.get("is_own", True):
            continue
        if int(trip.get("mission_type") or 0) != 15:
            continue
        ret_at = _trip_return_at(trip, now)
        if ret_at <= now:
            continue
        if best_at <= 0 or ret_at < best_at:
            best_at = ret_at
            dest = str(trip.get("dest_coords") or "").strip()
            best_detail = f"powrót {dest}".strip() if dest else "powrót"
    if best_at <= 0:
        return None
    return _item("expo", "Ekspo", best_detail, best_at, now)


def _upcoming_lf_build(
    account: Any,
    *,
    now: float,
    settings_obj: Any,
) -> dict[str, Any] | None:
    if not bool(getattr(settings_obj, "lf_build_enabled", False)):
        return None
    best_end = 0.0
    best_detail = ""
    planets = getattr(account, "planets", None) or {}
    for planet in planets.values():
        if not bool(getattr(planet, "lf_autobuild", False)):
            continue
        queues = (
            ("budowa", list(getattr(planet, "lf_building_queue", None) or [])),
            ("badanie", list(getattr(planet, "lf_research_queue", None) or [])),
        )
        for kind, queue in queues:
            for row in queue:
                if not isinstance(row, dict):
                    continue
                end = float(row.get("end") or 0)
                if end <= now:
                    continue
                if best_end <= 0 or end < best_end:
                    best_end = end
                    name = str(row.get("name") or "").strip()
                    to_level = int(row.get("to") or 0)
                    pos = _pos_label(getattr(planet, "position", 0))
                    bits = [kind]
                    if name and to_level:
                        bits.append(f"{name} {to_level}")
                    elif name:
                        bits.append(name)
                    if pos:
                        bits.append(pos)
                    best_detail = " · ".join(bits)
    if best_end <= 0:
        return None
    return _item("lf_build", "FŻ", best_detail, best_end, now)


def _upcoming_lf(
    account: Any,
    *,
    now: float,
    trips: list | None,
    settings_obj: Any,
    lf_next_at: float | None,
) -> dict[str, Any] | None:
    if not bool(getattr(settings_obj, "lf_discovery_enabled", False)):
        return None
    best_at = 0.0
    best_detail = ""
    flying = 0
    for trip in trips or []:
        if not isinstance(trip, dict):
            continue
        if int(trip.get("mission_type") or 0) != 18:
            continue
        flying += 1
        ret_at = _trip_return_at(trip, now)
        if ret_at <= now:
            continue
        if best_at <= 0 or ret_at < best_at:
            best_at = ret_at
            best_detail = "powrót"
    state = getattr(account, "lf_discovery_state", None) or {}
    cooldown = float((state or {}).get("cooldown_until") or 0)
    if cooldown > now and (best_at <= 0 or cooldown < best_at):
        best_at = cooldown
        best_detail = "kolejna fala"
    next_at = float(lf_next_at or 0)
    if next_at > now and flying <= 0 and (best_at <= 0 or next_at < best_at):
        best_at = next_at
        best_detail = "fala"
    if best_at <= 0:
        return None
    return _item("lf", "Odkrycia FŻ", best_detail, best_at, now)


def build_upcoming(
    account: Any,
    *,
    now: float | None = None,
    trips: list | None = None,
    dispatch_rows: list[dict[str, Any]] | None = None,
    expedition_timer: dict[str, Any] | None = None,
    lf_next_at: float | None = None,
    settings_obj: Any = None,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Najbliższe zaplanowane akcje, max 5, rosnąco po czasie."""
    from backend.bot.core.state.settings import settings as default_settings

    moment = time.time() if now is None else float(now)
    cfg = settings_obj if settings_obj is not None else default_settings
    items: list[dict[str, Any]] = []
    for row in (
        _upcoming_dispatch(
            account,
            now=moment,
            trips=trips,
            dispatch_rows=dispatch_rows,
            settings_obj=cfg,
        ),
        _upcoming_research(account, now=moment, settings_obj=cfg),
        _upcoming_build(account, now=moment, settings_obj=cfg),
        _upcoming_lf_build(account, now=moment, settings_obj=cfg),
        _upcoming_expo(
            now=moment,
            trips=trips,
            expedition_timer=expedition_timer,
            settings_obj=cfg,
        ),
        _upcoming_lf(
            account,
            now=moment,
            trips=trips,
            settings_obj=cfg,
            lf_next_at=lf_next_at,
        ),
    ):
        if row is not None:
            items.append(row)
    items.sort(key=lambda item: (float(item.get("eta_s") or 0), str(item.get("kind") or "")))
    cap = max(1, int(limit or 5))
    return items[:cap]


def fleet_status_payload(
    *,
    live: dict[str, Any] | None = None,
    expedition_timer: dict[str, Any] | None = None,
    settings_obj: Any = None,
) -> dict[str, Any]:
    """Zwięzły stan slotów / ekspo / FŻ do karty statusu."""
    from backend.bot.core.state.settings import as_bool, settings as default_settings

    cfg = settings_obj if settings_obj is not None else default_settings
    snap = live if isinstance(live, dict) else {}
    counts = snap.get("counts") if isinstance(snap.get("counts"), dict) else {}
    lf = snap.get("lf_discovery") if isinstance(snap.get("lf_discovery"), dict) else {}
    timer = expedition_timer if isinstance(expedition_timer, dict) else {}
    return {
        "slots_used": int(counts.get("fleet_used") or 0),
        "slots_max": int(counts.get("fleet_max") or 0),
        "expo_used": int(counts.get("expedition_used") or 0),
        "expo_max": int(counts.get("expedition_max") or 0),
        "expo_phase": str(timer.get("phase") or "idle"),
        "lf_enabled": as_bool(getattr(cfg, "lf_discovery_enabled", False), False),
        "lf_done": int(lf.get("done_count") or 0),
        "lf_limit": int(lf.get("limit_count") or 0),
        "lf_flying": int(lf.get("flying") or 0),
    }


def live_upcoming_payload(
    *,
    expedition_timer: dict[str, Any] | None = None,
    live: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Upcoming z Account + snapshotu flot w pamięci."""
    from backend.bot.game.account.store import load_account

    account = load_account()
    snap = live if isinstance(live, dict) else {}
    trips = list(snap.get("trips") or [])
    lf_next = None
    try:
        from backend.bot.game.fleet import lf_discovery as lf_mod

        lf_next = float(getattr(lf_mod, "_next_at", 0) or 0)
    except Exception:
        lf_next = None
    return build_upcoming(
        account,
        trips=trips,
        expedition_timer=expedition_timer,
        lf_next_at=lf_next,
    )
