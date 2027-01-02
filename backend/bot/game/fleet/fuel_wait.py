"""
Czekanie na deuter: ekspo / dosył / zwózka nie klikają Floty w pętli.
Alarm FS tego stanu nie czyta.
"""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.log import logger

_PROD_RECHECK_MAX_S = 10.0 * 60.0
_MOON_BACKOFF_MIN_S = 3.0 * 60.0
_MOON_BACKOFF_MAX_S = 5.0 * 60.0
_LAND_EXTRA_S = 5.0
_last_expo_consumption: dict[str, dict[str, Any]] = {}
_last_fuel_log: tuple[int, int, int] | None = None

# Zapas 150% na jedną falę: paliwo × 1,5 × wyprawy w fali.
EXPO_FUEL_PAD_NUM = 3
EXPO_FUEL_PAD_DEN = 2
EXPO_WAVES_KEEP = 4


def fmt_spaced(n: Any) -> str:
    try:
        value = int(n or 0)
    except (TypeError, ValueError):
        value = 0
    return f"{value:,}".replace(",", " ")


def expo_wave_deut(fuel_one: Any, slots: Any) -> int:
    """Deuter na 1 falę z zapasem 150%: paliwo × 1,5 × sloty."""
    try:
        fuel = max(0, int(fuel_one or 0))
        n = max(0, int(slots or 0))
    except (TypeError, ValueError):
        return 0
    if fuel <= 0 or n <= 0:
        return 0
    return fuel * EXPO_FUEL_PAD_NUM * n // EXPO_FUEL_PAD_DEN


def expo_keep_deut(fuel_one: Any, slots: Any, waves: Any = EXPO_WAVES_KEEP) -> int:
    """Deuter na księżycu wypraw: fala z zapasem × liczba fal."""
    try:
        keep_waves = max(0, int(waves or 0))
    except (TypeError, ValueError):
        keep_waves = EXPO_WAVES_KEEP
    if keep_waves <= 0:
        keep_waves = EXPO_WAVES_KEEP
    return expo_wave_deut(fuel_one, slots) * keep_waves


def _expo_slots_for_log() -> int:
    try:
        from backend.bot.game.fleet_watch.store import get_slots

        n = int(get_slots().get("expedition_max") or 0)
        if n > 0:
            return n
    except Exception:
        pass
    try:
        from backend.bot.core.state import settings

        return max(1, int(settings.expedition_slots_limit or 1))
    except Exception:
        return 1


def log_expo_fuel_keep(fuel_one: int, slots: int, *, wave_label: str = "") -> None:
    """Jedna linia, gdy zmienia się paliwo, liczba wypraw albo wynik."""
    global _last_fuel_log
    fuel = max(0, int(fuel_one or 0))
    n = max(0, int(slots or 0))
    keep = expo_keep_deut(fuel, n)
    key = (fuel, n, keep)
    if key == _last_fuel_log or fuel <= 0 or n <= 0 or keep <= 0:
        return
    _last_fuel_log = key
    extra = f" (fala {wave_label})" if wave_label else ""
    logger.info(
        "Paliwo wypraw: %s D × 1,5 × %s × %s = %s D%s",
        fmt_spaced(fuel),
        fmt_spaced(n),
        EXPO_WAVES_KEEP,
        fmt_spaced(keep),
        extra,
    )


def _consumption_n(value: Any) -> int:
    if isinstance(value, dict):
        try:
            return max(0, int(value.get("n") or value.get("consumption") or 0))
        except (TypeError, ValueError):
            return 0
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def copy_last_expo_consumption(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict) or not raw:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, value in raw.items():
        oid = str(key or "").strip()
        n = _consumption_n(value)
        if not oid or n <= 0:
            continue
        if isinstance(value, dict):
            out[oid] = {
                "n": n,
                "at": float(value.get("at") or 0),
                "ver": max(0, int(value.get("ver") or 0)),
            }
        else:
            # Stary zapis: sama liczba, bez godziny.
            out[oid] = {"n": n, "at": 0.0, "ver": 0}
    return out


def forget_expo_consumption_ram() -> None:
    """Restart procesu: RAM pusta, zapis w account.json zostaje."""
    _last_expo_consumption.clear()


def remember_expo_consumption(origin_id: str, consumption: int) -> None:
    oid = str(origin_id or "").strip()
    n = max(0, int(consumption or 0))
    if not oid or n <= 0:
        return
    now = time.time()
    prev = _consumption_n(_last_expo_consumption.get(oid))
    if prev <= 0:
        prev = _consumption_n(_consumption_row_from_file(oid))
    try:
        from backend.bot.game.account.freshness import next_ver
        from backend.bot.game.account.store import mutate_account

        def _apply(account: Any) -> bool:
            rows = copy_last_expo_consumption(getattr(account, "last_expo_consumption", None))
            old = rows.get(oid) or {}
            rows[oid] = {"n": n, "at": now, "ver": next_ver(old.get("ver"))}
            account.last_expo_consumption = rows
            _last_expo_consumption[oid] = dict(rows[oid])
            return True

        mutate_account(_apply, save=True)
    except Exception:
        _last_expo_consumption[oid] = {"n": n, "at": now, "ver": 1}
    if n != prev:
        label = time.strftime("%H:%M")
        log_expo_fuel_keep(n, _expo_slots_for_log(), wave_label=label)


def _consumption_row_from_file(oid: str) -> dict[str, Any]:
    """Odczyt last_expo_consumption z pliku konta — bez kopii całego Account."""
    try:
        from backend.bot.core.state.json_io import load_file
        from backend.bot.game.account import store

        raw = load_file(store.ACCOUNT_PATH) or {}
        rows = raw.get("last_expo_consumption") if isinstance(raw, dict) else None
        copied = copy_last_expo_consumption(rows)
        row = copied.get(oid) or {}
        return row if isinstance(row, dict) else {}
    except Exception:
        return {}


def last_expo_consumption(origin_id: str) -> int:
    """Ostatnie #consumption jednej floty ekspo. 0 = nie znamy.

    Ważne do następnej wysyłki. Data względem lądowania FS nie ma znaczenia.
    """
    oid = str(origin_id or "").strip()
    if not oid:
        return 0
    ram = _last_expo_consumption.get(oid) or {}
    n = _consumption_n(ram)
    if n > 0:
        return n
    row = _consumption_row_from_file(oid)
    n = _consumption_n(row)
    if n > 0:
        _last_expo_consumption[oid] = {
            "n": n,
            "at": float(row.get("at") or 0),
            "ver": int(row.get("ver") or 0),
        }
        return n
    return 0


def reset_fuel_wait_state() -> None:
    """Testy: wyczyść pamięć zużycia i wpisy w Account."""
    global _last_fuel_log
    _last_expo_consumption.clear()
    _last_fuel_log = None
    try:
        from backend.bot.game.account.store import mutate_account

        def _apply(account: Any) -> bool:
            account.fuel_wait = {}
            account.last_expo_consumption = {}
            return True

        mutate_account(_apply, save=True)
    except Exception:
        pass


def copy_fuel_wait(raw: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(raw, dict) or not raw:
        return {}
    out: dict[str, dict[str, Any]] = {}
    for key, row in raw.items():
        oid = str(key or "").strip()
        if not oid or not isinstance(row, dict):
            continue
        out[oid] = {
            "need_deut": max(0, int(row.get("need_deut") or 0)),
            "fuel_wait_until": float(row.get("fuel_wait_until") or 0),
            "have": max(0, int(row.get("have") or 0)),
            "name": str(row.get("name") or oid),
            "is_moon": bool(row.get("is_moon")),
            "reason": str(row.get("reason") or ""),
            "wave_n": max(0, int(row.get("wave_n") or 0)),
        }
    return out


def _load_wait() -> dict[str, dict[str, Any]]:
    from backend.bot.game.account.store import load_account

    return copy_fuel_wait(getattr(load_account(), "fuel_wait", None))


def _save_wait(rows: dict[str, dict[str, Any]]) -> None:
    from backend.bot.game.account.store import mutate_account

    body = copy_fuel_wait(rows)

    def _apply(account: Any) -> bool:
        account.fuel_wait = copy_fuel_wait(body)
        return True

    mutate_account(_apply, save=True)


def origin_deuterium(origin_id: str, account: Any | None = None) -> int:
    oid = str(origin_id or "").strip()
    if not oid:
        return 0
    if account is None:
        from backend.bot.game.account.store import load_account

        account = load_account()
    moon = account.moon(oid) if hasattr(account, "moon") else None
    if moon is not None:
        from backend.bot.game.account.freshness import entry_at, hub_entry_fresh

        at = entry_at(moon.to_stock_dict() if hasattr(moon, "to_stock_dict") else {}, "scanned_at")
        if not hub_entry_fresh(oid, at, what="kupka"):
            return 0
        return max(0, int(getattr(moon, "deuterium", 0) or 0))
    planet = account.planet(oid) if hasattr(account, "planet") else None
    if planet is not None:
        return max(0, int(getattr(planet, "deuterium", 0) or 0))
    return 0


def origin_info(origin_id: str, account: Any | None = None) -> dict[str, Any]:
    oid = str(origin_id or "").strip()
    if account is None:
        from backend.bot.game.account.store import load_account

        account = load_account()
    moon = account.moon(oid) if hasattr(account, "moon") else None
    if moon is not None:
        return {
            "id": oid,
            "name": str(moon.name or oid),
            "is_moon": True,
            "coords": str(moon.coords or ""),
            "deuterium": max(0, int(moon.deuterium or 0)),
            "hourly_d": 0,
        }
    planet = account.planet(oid) if hasattr(account, "planet") else None
    if planet is None:
        return {
            "id": oid,
            "name": oid,
            "is_moon": False,
            "coords": "",
            "deuterium": 0,
            "hourly_d": 0,
        }
    hourly = 0
    if isinstance(planet.hourly, dict):
        hourly = int(planet.hourly.get("deuterium") or 0)
    elif isinstance(planet.production_seen, dict):
        hourly = int(planet.production_seen.get("deuterium") or 0)
    coords = ""
    g = int(getattr(planet, "galaxy", 0) or 0)
    s = int(getattr(planet, "system", 0) or 0)
    p = int(getattr(planet, "position", 0) or 0)
    if g and s and p:
        coords = f"{g}:{s}:{p}"
    return {
        "id": oid,
        "name": str(planet.name or oid),
        "is_moon": False,
        "coords": coords,
        "deuterium": max(0, int(planet.deuterium or 0)),
        "hourly_d": max(0, hourly),
    }


def maybe_clear_fuel_wait(origin_id: str, deuterium: int | None = None) -> bool:
    """True gdy zdjęto czekanie, bo deuter doszedł do need_deut."""
    oid = str(origin_id or "").strip()
    if not oid:
        return False
    rows = _load_wait()
    row = rows.get(oid)
    if not row:
        return False
    have = origin_deuterium(oid) if deuterium is None else max(0, int(deuterium or 0))
    need = int(row.get("need_deut") or 0)
    if have < need:
        return False
    rows.pop(oid, None)
    _save_wait(rows)
    logger.info("Deuter OK na %s (jest %s, potrzeba %s) — wznawiam wysyłki", row.get("name") or oid, have, need)
    return True


def fuel_wait_blocks(origin_id: str, *, deuterium: int | None = None, now: float | None = None) -> bool:
    """True = nie zaczynaj ekspo/dosyłu/zwózki z tego obiektu."""
    oid = str(origin_id or "").strip()
    if not oid:
        return False
    maybe_clear_fuel_wait(oid, deuterium)
    row = _load_wait().get(oid)
    if not row:
        return False
    ts = float(now if now is not None else time.time())
    until = float(row.get("fuel_wait_until") or 0)
    return until > ts


def _norm_coords(text: Any) -> str:
    return str(text or "").strip().strip("[]").replace(" ", "")


def nearest_own_landing_eta(
    origin: dict[str, Any],
    fleets: list[dict[str, Any]] | None,
    *,
    now: float,
) -> float | None:
    """Najbliższy dolot własnej floty na obiekt (powrót / transport / zwózka)."""
    from backend.bot.game.fleet.alarm_fs import fleet_lands_on_object

    obj = {
        "coords": origin.get("coords") or "",
        "galaxy": 0,
        "system": 0,
        "position": 0,
        "is_moon": bool(origin.get("is_moon")),
    }
    best = None
    for fleet in fleets or []:
        if not fleet_lands_on_object(fleet, obj):
            continue
        eta = float(fleet.get("arrival_time") or 0)
        if eta <= 0:
            continue
        if eta + 1 < now:
            continue
        if best is None or eta < best:
            best = eta
    return best


def compute_fuel_wait_until(
    origin: dict[str, Any],
    *,
    need_deut: int,
    have: int,
    fleets: list[dict[str, Any]] | None,
    now: float,
    rng: random.Random | None = None,
) -> tuple[float, str]:
    land = nearest_own_landing_eta(origin, fleets, now=now)
    if land is not None:
        return float(land) + _LAND_EXTRA_S, "dolot"
    missing = max(0, int(need_deut) - int(have))
    hourly = int(origin.get("hourly_d") or 0)
    if not origin.get("is_moon") and hourly > 0 and missing > 0:
        seconds = missing / float(hourly) * 3600.0
        wait = min(_PROD_RECHECK_MAX_S, max(30.0, seconds))
        return now + wait, "produkcja"
    dice = rng if rng is not None else random.Random()
    wait = dice.uniform(_MOON_BACKOFF_MIN_S, _MOON_BACKOFF_MAX_S)
    return now + wait, "backoff"


def set_fuel_wait(
    origin_id: str,
    *,
    need_deut: int,
    have: int,
    wave_n: int = 0,
    fleets: list[dict[str, Any]] | None = None,
    now: float | None = None,
    rng: random.Random | None = None,
    account: Any | None = None,
) -> dict[str, Any]:
    oid = str(origin_id or "").strip()
    ts = float(now if now is not None else time.time())
    info = origin_info(oid, account)
    if fleets is None:
        try:
            from backend.bot.game.fleet_watch.store import get_live_snapshot

            fleets = list(get_live_snapshot().get("fleets") or [])
        except Exception:
            fleets = []
    until, reason = compute_fuel_wait_until(
        info,
        need_deut=int(need_deut),
        have=int(have),
        fleets=fleets,
        now=ts,
        rng=rng,
    )
    row = {
        "need_deut": max(0, int(need_deut)),
        "fuel_wait_until": float(until),
        "have": max(0, int(have)),
        "name": str(info.get("name") or oid),
        "is_moon": bool(info.get("is_moon")),
        "reason": reason,
        "wave_n": max(0, int(wave_n or 0)),
    }
    rows = _load_wait()
    rows[oid] = row
    _save_wait(rows)
    stamp = time.strftime("%H:%M:%S", time.localtime(until))
    name = row["name"]
    if wave_n > 0:
        head = f"Brak deuteru na {name} na falę {wave_n} ekspo (jest {have}, potrzeba {need_deut})"
    else:
        head = f"Brak deuteru na {name} (jest {have}, potrzeba {need_deut})"
    if reason == "dolot":
        logger.notify("%s — czekam na dolot do %s", head, stamp, kind="warn")
    elif reason == "produkcja":
        mins = max(1, int(round((until - ts) / 60.0)))
        logger.notify("%s — czekam %s min", head, mins, kind="warn")
    else:
        mins = max(1, int(round((until - ts) / 60.0)))
        logger.notify("%s — czekam %s min", head, mins, kind="warn")
    return row


def estimate_expo_wave_deut(
    fleets: list[dict[int, int]],
    systems: list[int],
    *,
    galaxy: int,
    home_system: int,
    home_pos: int,
    speed_percent: int,
    origin_id: str = "",
) -> int:
    """Suma paliwa fali. Gdy wzór milczy — N × zapamiętane #consumption."""
    n = min(len(fleets or []), len(systems or []))
    if n <= 0:
        return 0
    total = 0
    try:
        from backend.bot.game.calc.account import flight_params
        from backend.bot.game.calc.flight import flight

        params = flight_params()
        start = (int(galaxy), int(home_system), int(home_pos))
        for composition, system in zip(fleets[:n], systems[:n]):
            info = flight(
                start,
                (int(galaxy), int(system), 16),
                {int(k): int(v) for k, v in (composition or {}).items()},
                uni=params["uni"],
                drives=params["drives"],
                percent=int(speed_percent or 100),
                mission="holding",
                player_class=str(params.get("player_class") or "none"),
                hyperspace_tech=int(params.get("hyperspace_tech") or 0),
            )
            total += max(0, int(info.get("deuterium") or 0))
    except Exception:
        total = 0
    remembered = last_expo_consumption(origin_id)
    if remembered > 0:
        total = max(total, n * remembered)
    return total
