"""Znacznik at/ver i odrzut danych huba starszych niż lądowanie FS."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.log import logger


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


def hub_entry_fresh(moon_id: str, at: float, *, what: str) -> bool:
    """False gdy wpis huba jest starszy niż lądowanie FS. Loguje odrzut."""
    moment = _float(at)
    # Stary zapis bez godziny — zostawiamy, żeby nie zmieniać logiki na starym account.json.
    if moment <= 0:
        return True
    landed = fs_landed_at_for(moon_id)
    if landed > 0 and moment + 0.001 < landed:
        logger.info(
            "Odrzucono %s huba %s: at %.3f starsze niż lądowanie FS %.3f",
            what,
            moon_id,
            moment,
            landed,
        )
        return False
    return True
