"""Znacznik at/ver i odrzut danych huba starszych niż lądowanie FS."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.log import logger

# Tylko zaokrąglenie unix. Różnicę zegara bota i gry daje timeDelta z eventlisty.
_SCAN_TIME_EPS_S = 0.001


def _float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def next_ver(prev: Any) -> int:
    return max(0, _int(prev)) + 1


def stamp_at_ver(row: dict[str, Any], *, prev_ver: Any = 0, now: float | None = None) -> dict[str, Any]:
    """Dopisz at (unix) i ver (+1) do wpisu."""
    moment = time.time() if now is None else float(now)
    row["at"] = moment
    row["ver"] = next_ver(prev_ver)
    return row


def entry_at(raw: Any, *fallback_keys: str) -> float:
    """Godzina wpisu: at, potem zapasowe pola (np. scanned_at)."""
    if isinstance(raw, dict):
        at = _float(raw.get("at"))
        if at > 0:
            return at
        for key in fallback_keys:
            at = _float(raw.get(key))
            if at > 0:
                return at
        return 0.0
    return 0.0


def fs_landed_at_for(moon_id: str) -> float:
    """Godzina lądowania FS na tym księżycu. 0 = brak lądowania / FS wyłączony."""
    mid = str(moon_id or "").strip()
    if not mid:
        return 0.0
    try:
        from backend.bot.game.fleet.continuous_fs import continuous_fs_on, cycle_state

        if not continuous_fs_on():
            return 0.0
        state = cycle_state()
        if str(state.get("phase") or "") != "landed":
            return 0.0
        if str(state.get("standing_id") or "") != mid:
            return 0.0
        return max(0.0, _float(state.get("landed_at")))
    except Exception:
        return 0.0


def format_hms(at: float) -> str:
    """Godzina HH:MM:SS z unix. Pusto → --:--:--."""
    moment = _float(at)
    if moment <= 0:
        return "--:--:--"
    return time.strftime("%H:%M:%S", time.localtime(moment))


def log_hub_scan(moon_id: str, at: float, *, accepted: bool, reason: str) -> None:
    """Jeden wiersz: skan huba HH:MM:SS przyjęty/odrzucony (powód)."""
    logger.info(
        "skan huba %s %s (%s) %s",
        format_hms(at),
        "przyjęty" if accepted else "odrzucony",
        str(reason or "?"),
        str(moon_id or ""),
    )


def game_clock_delta_s() -> float:
    """timeDelta z eventlisty: czas gry minus czas bota, w sekundach."""
    try:
        from backend.bot.game.fleet_watch.store import get_eventlist_time_delta_ms

        return float(get_eventlist_time_delta_ms() or 0) / 1000.0
    except Exception:
        return 0.0


def scan_at_game_clock(scan_at: float) -> float:
    """Godzina skanu na zegarze gry."""
    return _float(scan_at) + game_clock_delta_s()


def scan_older_than_landing(scan_at: float, landed_at: float) -> bool:
    """True gdy skan był przed przylotem z gry. Luz tylko na timeDelta zegara."""
    moment = _float(scan_at)
    landed = _float(landed_at)
    if moment <= 0 or landed <= 0:
        return False
    return scan_at_game_clock(moment) + _SCAN_TIME_EPS_S < landed


def hub_entry_fresh(moon_id: str, at: float, *, what: str) -> bool:
    """False gdy wpis huba jest starszy niż lądowanie FS. Loguje odrzut."""
    moment = _float(at)
    # Stary zapis bez godziny — zostawiamy, żeby nie zmieniać logiki na starym account.json.
    if moment <= 0:
        return True
    landed = fs_landed_at_for(moon_id)
    if scan_older_than_landing(moment, landed):
        log_hub_scan(
            moon_id,
            moment,
            accepted=False,
            reason=f"{what} starsze niż lądowanie FS {format_hms(landed)}",
        )
        return False
    return True


def moon_write_allowed(
    moon_id: str,
    at: float,
    *,
    prev_at: float,
    source: str,
    what: str,
) -> bool:
    """
    Zapis kupki/statków księżyca.
    Odrzut: brak godziny, starsze niż lądowanie FS, starsze niż obecny wpis.
    """
    mid = str(moon_id or "").strip()
    moment = _float(at)
    who = str(source or "?").strip() or "?"
    if not mid:
        return False
    if moment <= 0:
        logger.info("Odrzucono %s huba %s (%s): zapis bez godziny", what, mid, who)
        return False
    if not hub_entry_fresh(mid, moment, what=what):
        logger.info("Odrzucono %s huba %s: próbował moduł %s", what, mid, who)
        return False
    prev = _float(prev_at)
    if prev > 0 and moment + 0.001 < prev:
        logger.info(
            "Odrzucono %s huba %s (%s): at %.3f starsze niż obecny wpis %.3f",
            what,
            mid,
            who,
            moment,
            prev,
        )
        return False
    return True
