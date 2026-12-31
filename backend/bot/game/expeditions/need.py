"""Zapotrzebowanie ekspo dla FS: runtime/expo_need.json. Zapisuje tylko ten moduł."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import settings
from backend.bot.log import logger

WAVES_KEEP = 4


def need_path() -> Path:
    """runtime/expo_need.json — obok account.json (testy mają własny katalog)."""
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "expo_need.json"


def _int_ships(raw: Any) -> dict[str, int]:
    out: dict[str, int] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[str(sid)] = n
    return out


def _expo_moon_id(account: Any) -> str:
    from backend.bot.game.account.hub_resolve import get_active_expedition_home_id
    from backend.bot.game.fleet.continuous_fs import expo_moon_id

    mid = expo_moon_id(settings, account)
    if mid:
        return mid
    return str(get_active_expedition_home_id(account, settings) or "").strip()


def _slots_now() -> int:
    from backend.bot.game.fleet.continuous_fs import _expo_slots_max

    return max(1, int(_expo_slots_max() or 1))


def _settings_sig() -> dict[str, Any]:
    return {
        "expedition_enabled": bool(getattr(settings, "expedition_enabled", False)),
        "expedition_home_planet_id": str(getattr(settings, "expedition_home_planet_id", "") or ""),
        "expedition_ships": dict(getattr(settings, "expedition_ships", None) or {}),
        "expedition_allow_ships": dict(getattr(settings, "expedition_allow_ships", None) or {}),
        "expedition_send_probe": bool(getattr(settings, "expedition_send_probe", False)),
        "expedition_send_explorer": bool(getattr(settings, "expedition_send_explorer", False)),
        "expedition_speed_percent": int(getattr(settings, "expedition_speed_percent", 100) or 100),
        "expedition_slots_limit": int(getattr(settings, "expedition_slots_limit", 1) or 1),
        "expedition_use_cargo_cap": bool(getattr(settings, "expedition_use_cargo_cap", True)),
        "expedition_per_system": int(getattr(settings, "expedition_per_system", 2) or 2),
        "continuous_fs_expo_moon_id": str(getattr(settings, "continuous_fs_expo_moon_id", "") or ""),
    }


def need_inputs(account: Any) -> dict[str, Any]:
    """Stan, z którego liczono zapotrzebowanie ekspo."""
    from backend.bot.game.fleet.fuel_wait import last_expo_consumption

    moon_id = _expo_moon_id(account)
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    ships = _int_ships(getattr(moon, "ships", None) if moon is not None else {})
    return {
        "moon_id": moon_id,
        "slots": _slots_now(),
        "ships": ships,
        "consumption": int(last_expo_consumption(moon_id) or 0) if moon_id else 0,
        "settings": _settings_sig(),
    }


def _source_label(raw: str) -> str:
    text = str(raw or "").strip()
    if text in ("pamięć", "pomiar"):
        return "pomiar"
    if text == "wzór":
        return "wzór"
    return text or "wzór"


def build_expo_need(
    account: Any,
    *,
    now: float | None = None,
    prev_ver: Any = 0,
) -> dict[str, Any]:
    """Policz zapotrzebowanie tą samą ścieżką co dotychczasowy FS."""
    from backend.bot.game.account.freshness import next_ver
    from backend.bot.game.fleet.continuous_fs import estimate_wave_deut_info, expo_wave_keep_ships

    moment = time.time() if now is None else float(now)
    inputs = need_inputs(account)
    moon_id = str(inputs.get("moon_id") or "")
    slots = int(inputs.get("slots") or 1)
    wave_d, src = estimate_wave_deut_info(account, moon_id, slots)
    ships_raw = inputs.get("ships") or {}
    ships_need = expo_wave_keep_ships(
        {int(k): int(v) for k, v in ships_raw.items()},
        expo_slots=slots,
        account=account,
    )
    ships_out = {str(sid): int(n) for sid, n in ships_need.items() if int(n or 0) > 0}
    wave_d = max(0, int(wave_d or 0))
    return {
        "moon_id": moon_id,
        "ships": ships_out,
        "flights": slots,
        "wave_d": wave_d,
        "waves_keep": WAVES_KEEP,
        "deut_need": wave_d * WAVES_KEEP,
        "ships_need": dict(ships_out),
        "source": _source_label(src),
        "at": moment,
        "ver": next_ver(prev_ver),
        "inputs": inputs,
    }


def load_expo_need() -> dict[str, Any]:
    return load_file(need_path())


def save_expo_need(data: dict[str, Any]) -> None:
    """Jedyny zapis pliku — atomowo (tmp + rename)."""
    save_file_atomic(need_path(), data)


def refresh_expo_need(account: Any | None = None, *, now: float | None = None) -> dict[str, Any]:
    """Przelicz i zapisz. Woła tylko moduł ekspedycji."""
    from backend.bot.game.account.store import load_account

    live = account if account is not None else load_account()
    prev = load_expo_need()
    data = build_expo_need(live, now=now, prev_ver=prev.get("ver"))
    save_expo_need(data)
    return data


def expo_need_stale_reason(data: dict[str, Any] | None, account: Any) -> str:
    if not isinstance(data, dict) or not data:
        return "brak pliku"
    if float(data.get("at") or 0) <= 0 or int(data.get("ver") or 0) <= 0:
        return "brak at/ver"
    if str(data.get("moon_id") or "") != str(need_inputs(account).get("moon_id") or ""):
        return "inny księżyc ekspo"
    if data.get("inputs") != need_inputs(account):
        return "skład albo ustawienia nowsze niż plik"
    if "deut_need" not in data or "ships_need" not in data:
        return "brak deut_need/ships_need"
    return ""


def tick_expo_need(account: Any | None = None) -> bool:
    """Odśwież gdy pliku brak albo zmienił się skład / ustawienia."""
    from backend.bot.game.account.store import load_account

    live = account if account is not None else load_account()
    if not expo_need_stale_reason(load_expo_need(), live):
        return False
    refresh_expo_need(live)
    return True


def fs_need_from_file_or_fallback(
    account: Any,
    expo_id: str,
    expo_slots: int,
    stock: dict[int, int] | dict[str, int] | None,
) -> tuple[int, str, dict[int, int]]:
    """
    FS: deut fali i statki fali z pliku.
    Brak / stary plik → stary wzór i log fallback.
    """
    from backend.bot.game.fleet.continuous_fs import estimate_wave_deut_info, expo_wave_keep_ships

    data = load_expo_need()
    reason = expo_need_stale_reason(data, account)
    if not reason and str(data.get("moon_id") or "") == str(expo_id or ""):
        wave_d = max(0, int(data.get("wave_d") or 0))
        source = _source_label(str(data.get("source") or ""))
        ships = {}
        raw = data.get("ships_need") or data.get("ships") or {}
        if isinstance(raw, dict):
            for key, value in raw.items():
                try:
                    sid = int(key)
                    n = int(value or 0)
                except (TypeError, ValueError):
                    continue
                if sid > 0 and n > 0:
                    ships[sid] = n
        return wave_d, source, ships
    if not reason:
        reason = "plik innego księżyca"
    logger.info("expo_need: fallback FS — %s", reason)
    wave_d, source = estimate_wave_deut_info(account, expo_id, expo_slots)
    ships = expo_wave_keep_ships(stock, expo_slots=expo_slots, account=account)
    return max(0, int(wave_d or 0)), str(source or ""), ships
