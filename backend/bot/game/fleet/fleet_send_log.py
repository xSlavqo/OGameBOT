"""Jedna czytelna linia logu: wysyłka, czekanie, twardy stop, powrót."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from backend.bot.log import logger

_return_logged: set[str] = set()


def clock_hms(ts: float) -> str:
    if float(ts or 0) <= 0:
        return "—"
    return datetime.fromtimestamp(float(ts)).strftime("%H:%M:%S")


def fleet_id_text(fleet_id: str, reason: str = "") -> str:
    fid = str(fleet_id or "").strip()
    if fid:
        return f"ID {fid}"
    why = str(reason or "").strip() or "nie odczytano z listy ruchów"
    return f"ID: brak ({why})"


def fmt_int(n: Any) -> str:
    try:
        value = int(n or 0)
    except (TypeError, ValueError):
        value = 0
    sign = "-" if value < 0 else ""
    digits = str(abs(value))
    parts = []
    while digits:
        parts.append(digits[-3:])
        digits = digits[:-3]
    return sign + " ".join(reversed(parts))


def cargo_text(cargo: dict[str, Any] | None) -> str:
    bag = cargo or {}
    metal = int(bag.get("metal") or bag.get("cargo_metal") or 0)
    crystal = int(bag.get("crystal") or bag.get("cargo_crystal") or 0)
    deut = int(bag.get("deuterium") or bag.get("cargo_deuterium") or 0)
    return f"M {fmt_int(metal)} · K {fmt_int(crystal)} · D {fmt_int(deut)}"


def ships_text(ships: dict[str, int] | dict[int, int] | None) -> str:
    from backend.bot.game.expeditions.compose import SHIP_META

    bits = []
    items = []
    for key, value in (ships or {}).items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if n > 0:
            items.append((sid, n))
    items.sort(key=lambda row: row[0])
    for sid, n in items:
        short = str((SHIP_META.get(sid) or {}).get("short") or sid)
        bits.append(f"{short} {fmt_int(n)}")
    return " · ".join(bits) if bits else "—"


def log_gather_send(
    *,
    fleet_id: str,
    fleet_id_reason: str,
    from_name: str,
    to_name: str,
    ships: dict,
    cargo: dict | None,
    speed: int,
    depart_at: float,
    land_at: float,
    before_min: float,
    lead_id: str,
    lead_land_at: float,
) -> None:
    lead_txt = str(lead_id or "").strip() or "brak"
    logger.notify(
        "Zbiórka FS: zbiórka · %s · %s → %s · %s · %s · %s%% · wylot %s · lądowanie %s · %s min przed wiodącym ID %s (lądowanie %s)",
        fleet_id_text(fleet_id, fleet_id_reason),
        from_name,
        to_name,
        ships_text(ships),
        cargo_text(cargo),
        int(speed or 0),
        clock_hms(depart_at),
        clock_hms(land_at),
        str(before_min).replace(".", ","),
        lead_txt,
        clock_hms(lead_land_at),
        kind="system",
    )


def log_dispatch_send(
    *,
    fleet_id: str,
    fleet_id_reason: str,
    from_name: str,
    to_name: str,
    ships: dict,
    cargo: dict | None,
    speed: int,
    depart_at: float,
    land_at: float,
    dest_planet: str,
    step: str,
    before_queue_min: float,
) -> None:
    step_txt = str(step or "").strip() or "—"
    logger.notify(
        "Dosył: dosył · %s · %s → %s · %s · %s · %s%% · wylot %s · lądowanie %s · planeta %s · krok %s · %s min przed końcem kolejki",
        fleet_id_text(fleet_id, fleet_id_reason),
        from_name,
        to_name,
        ships_text(ships),
        cargo_text(cargo),
        int(speed or 0),
        clock_hms(depart_at),
        clock_hms(land_at),
        dest_planet,
        step_txt,
        str(round(float(before_queue_min or 0), 1)).replace(".", ","),
        kind="dispatch",
    )


def log_wait(*, what: str, from_name: str, to_name: str, reason: str, depart_at: float) -> None:
    logger.notify(
        "Zbiórka FS: czekam · %s · %s → %s · %s · wylot %s",
        what,
        from_name,
        to_name,
        reason,
        clock_hms(depart_at),
        kind="system",
    )


def log_hard_stop(
    *,
    from_name: str,
    to_name: str,
    now: float,
    speed: int,
    land_at: float,
    window_lo: float,
    window_hi: float,
) -> None:
    logger.notify(
        "Zbiórka FS: twardy stop · %s → %s · teraz %s · %s%% · lądowanie %s · okno %s–%s",
        from_name,
        to_name,
        clock_hms(now),
        int(speed or 0),
        clock_hms(land_at),
        clock_hms(window_lo),
        clock_hms(window_hi),
        kind="warn",
    )


def log_dispatch_return(
    *,
    fleet_id: str,
    from_name: str,
    ships: dict,
    at: float,
    key: str = "",
) -> None:
    mark = str(key or fleet_id or "").strip()
    if mark and mark in _return_logged:
        return
    if mark:
        _return_logged.add(mark)
        if len(_return_logged) > 80:
            extra = list(_return_logged)[:-60]
            for item in extra:
                _return_logged.discard(item)
    logger.notify(
        "Dosył: powrót · %s · z %s · %s · %s",
        fleet_id_text(fleet_id, "brak ID przy powrocie"),
        from_name,
        ships_text(ships),
        clock_hms(at),
        kind="dispatch",
    )


def reset_return_log() -> None:
    _return_logged.clear()
