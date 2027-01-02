"""Zapotrzebowanie ekspo dla FS: runtime/expo_need.json. Zapisuje tylko ten moduł."""

from __future__ import annotations

import time
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.account.fleet_stock import count_pathfinders
from backend.bot.log import logger

WAVES_KEEP = 4
_MT = 202
_DT = 203
_PF = 219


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


def _ships_int(raw: Any) -> dict[int, int]:
    out: dict[int, int] = {}
    for key, value in _int_ships(raw).items():
        out[int(key)] = int(value)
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


def _plan_kwargs(account: Any) -> dict[str, Any]:
    from backend.bot.game.expeditions.compose import resolve_ship_modes
    from backend.bot.game.expeditions.top1 import effective_top1_points

    hs = int(account.research(114)) if hasattr(account, "research") else 0
    pclass = str(getattr(account, "player_class", "none") or "none")
    eco = float(getattr(account, "economy_speed", 0) or 0) or 1.0
    return {
        "ship_modes": resolve_ship_modes(
            expedition_ships=settings.expedition_ships,
            allow_ships=settings.expedition_allow_ships,
            send_probe=bool(settings.expedition_send_probe),
            send_explorer=bool(settings.expedition_send_explorer),
        ),
        "hyperspace_tech": hs,
        "player_class": pclass,
        "economy_speed": eco,
        "top1_points": effective_top1_points(),
        "lf_bonus_pct": float(settings.expedition_lf_resource_bonus_pct or 0.0),
        "use_cargo_cap": as_bool(settings.expedition_use_cargo_cap, True),
    }


def _moon_coords(account: Any, moon_id: str) -> str:
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    return str(getattr(moon, "coords", "") or "").strip()


def _moon_stock(account: Any, moon_id: str) -> dict[int, int]:
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    return _ships_int(getattr(moon, "ships", None) if moon is not None else {})


def _all_ships(raw: Any) -> dict[int, int]:
    """Jak _ships_int, ale bez gubienia typów — FS wozi też Pionierów."""
    out: dict[int, int] = {}
    if not isinstance(raw, dict):
        return out
    for key, value in raw.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[sid] = n
    return out


def fs_incoming_ships(account: Any, moon_id: str) -> dict[int, int]:
    """
    Statki FS, które będą na księżycu ekspo po lądowaniu.
    Gdy skan księżyca jest już po lądowaniu — pusto (są już w stanie księżyca).
    """
    state = getattr(account, "continuous_fs_state", None)
    if not isinstance(state, dict):
        state = {}
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    moon_at = float(getattr(moon, "ships_at", 0) or 0) if moon is not None else 0.0
    phase = str(state.get("phase") or "")
    standing_id = str(state.get("standing_id") or "")
    landed_at = float(state.get("landed_at") or 0)
    if standing_id == str(moon_id or "") and phase == "landed" and landed_at > 0 and moon_at >= landed_at:
        return {}

    incoming = _all_ships(state.get("sent_ships"))
    partner_id = str(state.get("partner_id") or "").strip()
    origin_id = ""
    if standing_id and standing_id != str(moon_id or ""):
        origin_id = standing_id
    elif partner_id and partner_id != str(moon_id or ""):
        origin_id = partner_id
    origin_ships = _moon_stock(account, origin_id) if origin_id else {}
    for sid, n in origin_ships.items():
        if int(incoming.get(sid) or 0) <= 0 and n > 0:
            incoming[sid] = n
    return incoming


def ships_available_after_fs(account: Any, moon_id: str, returning: dict[int, int] | None = None) -> dict[int, int]:
    """Księżyc ekspo + ładunek FS + wracające ekspedycje."""
    standing = _moon_stock(account, moon_id)
    incoming = fs_incoming_ships(account, moon_id)
    back = returning if returning is not None else returning_expo_ships(account, moon_id)
    return _add_stock(_add_stock(standing, incoming), back)


def returning_expo_ships(
    account: Any,
    moon_id: str,
    trips: list[dict[str, Any]] | None = None,
) -> dict[int, int]:
    """Statki ekspo wracające na księżyc — z eventlisty, razem ze znalezionymi."""
    from backend.bot.game.expeditions.compose import own_expedition_trips_any
    from backend.bot.game.expeditions.flights import _coerce_to_ids

    if trips is None:
        try:
            from backend.bot.game.fleet_watch import get_live_snapshot

            trips = list((get_live_snapshot() or {}).get("trips") or [])
        except Exception:
            trips = []
    home = _moon_coords(account, moon_id)
    total: dict[int, int] = {}
    for trip in own_expedition_trips_any(trips):
        origin = str(trip.get("origin_coords") or "").strip()
        if home and origin and origin != home:
            continue
        raw = (
            trip.get("ships_return")
            or trip.get("ships")
            or trip.get("ships_sent")
            or trip.get("ships_out")
            or {}
        )
        ids = _coerce_to_ids(raw if isinstance(raw, dict) else {})
        if not ids:
            ids = _ships_int(raw)
        for sid, n in ids.items():
            if n > 0:
                total[int(sid)] = int(total.get(int(sid)) or 0) + int(n)
    return total


def _add_stock(a: dict[int, int], b: dict[int, int]) -> dict[int, int]:
    out = dict(a)
    for sid, n in (b or {}).items():
        out[int(sid)] = int(out.get(int(sid)) or 0) + int(n or 0)
    return out


def fs_keep_from_gap(
    *,
    cargo_target_wave: int,
    standing: dict[int, int],
    returning: dict[int, int],
    ships_need: dict[int, int],
    hyperspace_tech: int,
    player_class: str,
    ships_data: Any = None,
    ship_modes: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Brakująca pojemność → DT potem MT + brakujący Pionierzy i statki ×1."""
    from backend.bot.game.expeditions.compose import (
        composition_cargo,
        normalize_ship_modes,
        ships_for_cargo_gap,
        unit_transporter_cargo,
        _one_ship_ids,
    )

    have = _add_stock(standing, returning)
    cargo_have = composition_cargo(
        have,
        ships_data=ships_data,
        hyperspace_tech=hyperspace_tech,
        player_class=player_class,
    )
    missing = max(0, int(cargo_target_wave or 0) - cargo_have)
    returning_cargo = composition_cargo(
        returning,
        ships_data=ships_data,
        hyperspace_tech=hyperspace_tech,
        player_class=player_class,
    )
    # Po odlocie FS na księżycu ma zostać ładowność: cel fali minus to, co dowiozą ekspo.
    want_on_moon = max(0, int(cargo_target_wave or 0) - returning_cargo)
    lad_dt = unit_transporter_cargo(
        ships_data, _DT, hyperspace_tech=hyperspace_tech, player_class=player_class
    )
    lad_mt = unit_transporter_cargo(
        ships_data, _MT, hyperspace_tech=hyperspace_tech, player_class=player_class
    )
    modes = normalize_ship_modes(ship_modes)
    dt_on = modes.get("transporterLarge") != "off"
    mt_on = modes.get("transporterSmall") != "off"
    keep: dict[int, int] = {}
    kept_ones: dict[int, int] = {}
    for sid in _one_ship_ids(modes):
        need_n = int((ships_need or {}).get(sid) or (ships_need or {}).get(str(sid)) or 0)
        if need_n > 0:
            keep[sid] = need_n
            kept_ones[sid] = need_n
    ones_cargo = composition_cargo(
        kept_ones,
        ships_data=ships_data,
        hyperspace_tech=hyperspace_tech,
        player_class=player_class,
    )
    dt, mt = ships_for_cargo_gap(
        max(0, want_on_moon - ones_cargo),
        lad_dt=lad_dt,
        lad_mt=lad_mt,
        have_dt=10**9,
        have_mt=10**9,
        dt_on=dt_on,
        mt_on=mt_on,
    )
    if dt > 0:
        keep[_DT] = dt
    if mt > 0:
        keep[_MT] = mt
    keep_on_moon: dict[int, int] = {}
    for sid, n in keep.items():
        stand_n = int(standing.get(sid) or 0)
        leave = min(stand_n, max(0, int(n)))
        if leave > 0:
            keep_on_moon[sid] = leave
    return {
        "cargo_have": cargo_have,
        "cargo_missing": missing,
        "cargo_leave": want_on_moon,
        "keep": keep,
        "keep_on_moon": keep_on_moon,
        "lad_dt": lad_dt,
        "lad_mt": lad_mt,
    }


def _source_label(raw: str) -> str:
    text = str(raw or "").strip()
    if text in ("pamięć", "pomiar"):
        return "pomiar"
    if text == "wzór":
        return "wzór"
    return text or "wzór"


def need_inputs(account: Any) -> dict[str, Any]:
    """Stan, z którego liczono zapotrzebowanie ekspo."""
    from backend.bot.game.fleet.fuel_wait import last_expo_consumption
    from backend.bot.game.expeditions.top1 import effective_top1

    moon_id = _expo_moon_id(account)
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    ships = _int_ships(getattr(moon, "ships", None) if moon is not None else {})
    top1 = effective_top1()
    returning = returning_expo_ships(account, moon_id)
    incoming = fs_incoming_ships(account, moon_id)
    available = ships_available_after_fs(account, moon_id, returning)
    return {
        "moon_id": moon_id,
        "slots": _slots_now(),
        "ships": ships,
        "returning": {str(k): int(v) for k, v in returning.items()},
        "fs_incoming": {str(k): int(v) for k, v in incoming.items()},
        "available_pathfinders": count_pathfinders(account),
        "consumption": int(last_expo_consumption(moon_id) or 0) if moon_id else 0,
        "top1_points": int(top1.get("points") or 0),
        "settings": {
            "expedition_enabled": bool(getattr(settings, "expedition_enabled", False)),
            "expedition_home_planet_id": str(getattr(settings, "expedition_home_planet_id", "") or ""),
            "expedition_ships": dict(getattr(settings, "expedition_ships", None) or {}),
            "expedition_use_cargo_cap": bool(getattr(settings, "expedition_use_cargo_cap", True)),
            "expedition_lf_resource_bonus_pct": float(
                getattr(settings, "expedition_lf_resource_bonus_pct", 0.0) or 0.0
            ),
            "continuous_fs_expo_moon_id": str(getattr(settings, "continuous_fs_expo_moon_id", "") or ""),
            "expedition_top1_scan": bool(getattr(settings, "expedition_top1_scan", False)),
        },
    }


def build_expo_need(
    account: Any,
    *,
    now: float | None = None,
    prev_ver: Any = 0,
    trips: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Cel fali + brak dla FS. Nie zapisuje ostatniego składu wysyłki."""
    from backend.bot.game.account.freshness import next_ver
    from backend.bot.game.expeditions.compose import wave_target_plan
    from backend.bot.game.expeditions.found import load_found, ships_with_labels
    from backend.bot.game.expeditions.top1 import effective_top1
    from backend.bot.game.fleet.continuous_fs import estimate_wave_deut_info

    moment = time.time() if now is None else float(now)
    inputs = need_inputs(account)
    moon_id = str(inputs.get("moon_id") or "")
    slots = int(inputs.get("slots") or 1)
    kw = _plan_kwargs(account)
    standing = _moon_stock(account, moon_id)
    returning = returning_expo_ships(account, moon_id, trips=trips)
    available = ships_available_after_fs(account, moon_id, returning)
    plan = wave_target_plan(
        expo_slots=slots,
        stock=available,
        ship_modes=kw["ship_modes"],
        hyperspace_tech=kw["hyperspace_tech"],
        player_class=kw["player_class"],
        economy_speed=kw["economy_speed"],
        top1_points=kw["top1_points"],
        lf_bonus_pct=kw["lf_bonus_pct"],
    )
    ships_need = {int(k): int(v) for k, v in (plan.get("ships_need") or {}).items()}
    gap = fs_keep_from_gap(
        cargo_target_wave=int(plan.get("cargo_target_wave") or 0),
        standing=standing,
        returning=returning,
        ships_need=ships_need,
        hyperspace_tech=kw["hyperspace_tech"],
        player_class=kw["player_class"],
        ship_modes=kw["ship_modes"],
    )
    wave_d, src = estimate_wave_deut_info(account, moon_id, slots)
    wave_d = max(0, int(wave_d or 0))
    top1 = effective_top1()
    found = load_found()
    moon = account.moon(moon_id) if moon_id and hasattr(account, "moon") else None
    from backend.bot.game.account.place_names import moon_label

    moon_name = moon_label(account, moon) if moon is not None else str(moon_id or "")
    keep = gap.get("keep") or {}
    ships_out = {str(sid): int(n) for sid, n in ships_need.items() if int(n or 0) > 0}
    keep_out = {str(sid): int(n) for sid, n in keep.items() if int(n or 0) > 0}
    return {
        "moon_id": moon_id,
        "moon_name": moon_name,
        "ships": ships_out,
        "ships_need": dict(ships_out),
        "flights": slots,
        "wave_d": wave_d,
        "waves_keep": WAVES_KEEP,
        "deut_need": wave_d * WAVES_KEEP,
        "source": _source_label(src),
        "at": moment,
        "ver": next_ver(prev_ver),
        "inputs": inputs,
        "top1_points": int(top1.get("points") or 0),
        "top1_at": float(top1.get("at") or 0),
        "top1_date": str(top1.get("date") or ""),
        "top1_source": str(top1.get("source") or ""),
        "top1_name": str(top1.get("name") or ""),
        "lf_bonus_pct": float(kw["lf_bonus_pct"]),
        "target_with_pathfinder": int(plan.get("target_with_pathfinder") or 0),
        "target_without_pathfinder": int(plan.get("target_without_pathfinder") or 0),
        "cargo_target_wave": int(plan.get("cargo_target_wave") or 0),
        "fleets_with_pathfinder": int(plan.get("fleets_with_pathfinder") or 0),
        "last_wave_cargo": 0,
        "cargo_have": int(gap.get("cargo_have") or 0),
        "cargo_missing": int(gap.get("cargo_missing") or 0),
        "fs_keep": keep_out,
        "fs_keep_on_moon": {
            str(sid): int(n) for sid, n in (gap.get("keep_on_moon") or {}).items() if int(n) > 0
        },
        "standing": {str(k): int(v) for k, v in standing.items()},
        "returning": {str(k): int(v) for k, v in returning.items()},
        "available_pathfinders": count_pathfinders(account),
        "fs_incoming": {str(k): int(v) for k, v in fs_incoming_ships(account, moon_id).items()},
        "found_ships": dict(found.get("ships") or {}),
        "found_labels": ships_with_labels(found.get("ships") or {}),
        "found_prev": dict((found.get("prev") or {}).get("ships") or {}),
        "found_prev_labels": ships_with_labels((found.get("prev") or {}).get("ships") or {}),
        "found_period_started_at": float(found.get("period_started_at") or 0),
        "last_fs_depart_at": float(found.get("last_fs_depart_at") or 0),
        "last_fs_took": dict(found.get("last_fs_took") or {}),
        "last_fs_took_labels": ships_with_labels(found.get("last_fs_took") or {}),
        "hyperspace_tech": int(kw["hyperspace_tech"]),
        "player_class": str(kw["player_class"]),
        "economy_speed": float(kw["economy_speed"]),
        "target_fleets": plan.get("fleets") or [],
    }


def load_expo_need() -> dict[str, Any]:
    return load_file(need_path())


def save_expo_need(data: dict[str, Any]) -> None:
    """Jedyny zapis pliku — atomowo (tmp + rename)."""
    save_file_atomic(need_path(), data)


def refresh_expo_need(
    account: Any | None = None,
    *,
    now: float | None = None,
    trips: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Przelicz i zapisz. Woła tylko moduł ekspedycji."""
    from backend.bot.game.account.store import load_account

    live = account if account is not None else load_account()
    prev = load_expo_need()
    data = build_expo_need(live, now=now, prev_ver=prev.get("ver"), trips=trips)
    prev_cargo = int(prev.get("last_wave_cargo") or 0)
    if prev_cargo > 0:
        data["last_wave_cargo"] = prev_cargo
    else:
        data["last_wave_cargo"] = last_wave_cargo_from_flights(live)
    save_expo_need(data)
    try:
        from backend.bot.game.fleet.fuel_wait import last_expo_consumption, log_expo_fuel_keep

        fuel = int(last_expo_consumption(str(data.get("moon_id") or "")) or 0)
        if fuel <= 0:
            fuel = int((data.get("inputs") or {}).get("consumption") or 0)
        slots = int(data.get("flights") or 0)
        if fuel > 0 and slots > 0:
            log_expo_fuel_keep(fuel, slots)
    except Exception:
        pass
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
    if "cargo_target_wave" not in data:
        return "brak celu fali"
    try:
        from backend.bot.game.fleet.continuous_fs import estimate_wave_deut_info

        slots = int(data.get("flights") or need_inputs(account).get("slots") or 1)
        moon_id = str(data.get("moon_id") or "")
        want, _src = estimate_wave_deut_info(account, moon_id, slots)
        if int(data.get("wave_d") or 0) != int(want or 0):
            return "inne paliwo fali"
    except Exception:
        pass
    return ""


def tick_expo_need(account: Any | None = None) -> bool:
    """Odśwież gdy pliku brak albo zmienił się skład / ustawienia / powroty."""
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
    FS: deut fali i statki do zostawienia z pliku.
    Brak / stary plik → przelicz cel i brak.
    """
    data = load_expo_need()
    reason = expo_need_stale_reason(data, account)
    if reason or str(data.get("moon_id") or "") != str(expo_id or ""):
        if not reason:
            reason = "plik innego księżyca"
        logger.info("expo_need: fallback FS — %s", reason)
        data = refresh_expo_need(account)
    wave_d = max(0, int(data.get("wave_d") or 0))
    source = _source_label(str(data.get("source") or ""))
    if wave_d <= 0:
        from backend.bot.game.fleet.continuous_fs import estimate_wave_deut_info

        wave_d, src = estimate_wave_deut_info(account, expo_id, expo_slots)
        wave_d = max(0, int(wave_d or 0))
        source = _source_label(str(src or source or ""))
        if wave_d <= 0:
            logger.info("expo_need: fala 0 D — wzór i pomiar milczą (%s)", source or "brak")
    standing = _ships_int(stock)
    kw = _plan_kwargs(account)
    returning = returning_expo_ships(account, expo_id)
    ships_need = _ships_int(data.get("ships_need") or data.get("ships") or {})
    gap = fs_keep_from_gap(
        cargo_target_wave=int(data.get("cargo_target_wave") or 0),
        standing=standing or _moon_stock(account, expo_id),
        returning=returning,
        ships_need=ships_need,
        hyperspace_tech=kw["hyperspace_tech"],
        player_class=kw["player_class"],
        ship_modes=kw["ship_modes"],
    )
    keep = {int(sid): int(n) for sid, n in (gap.get("keep") or {}).items() if int(n) > 0}
    return wave_d, str(source or ""), keep


def flights_path() -> Path:
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "expo_flights.json"


def last_wave_cargo_from_flights(account: Any) -> int:
    """Ładowność ostatniej fali z expo_flights.json, gdy od restartu nie było wysyłki."""
    from backend.bot.game.expeditions.compose import composition_cargo
    from backend.bot.game.expeditions.flights import _coerce_to_ids

    raw = load_file(flights_path())
    rows = raw.get("flights") if isinstance(raw, dict) else None
    if not isinstance(rows, list) or not rows:
        return 0
    newest = 0
    for row in rows:
        if isinstance(row, dict):
            newest = max(newest, int(row.get("sent_at") or 0))
    if newest <= 0:
        return 0
    hs = int(account.research(114)) if hasattr(account, "research") else 0
    pclass = str(getattr(account, "player_class", "none") or "none")
    total = 0
    for row in rows:
        if not isinstance(row, dict):
            continue
        sent_at = int(row.get("sent_at") or 0)
        if abs(sent_at - newest) > 400:
            continue
        ships = _coerce_to_ids(row.get("ships_sent") or {})
        if not ships:
            ships = _all_ships(row.get("ships_sent"))
        total += composition_cargo(
            ships,
            hyperspace_tech=hs,
            player_class=pclass,
        )
    return max(0, int(total))


def save_last_wave_cargo(cargo: int) -> None:
    data = load_expo_need()
    if not isinstance(data, dict):
        data = {}
    data["last_wave_cargo"] = max(0, int(cargo or 0))
    save_expo_need(data)


def expo_panel_payload() -> dict[str, Any]:
    """Kafelek panelu Ekspedycje — tylko odczyt gotowego pliku."""
    try:
        data = load_expo_need()
    except Exception as exc:
        logger.debug("expo panel: %s", exc)
        data = {}
    payload = dict(data) if isinstance(data, dict) else {}
    try:
        from backend.bot.game.fleet.continuous_fs import cycle_state

        fs_state = cycle_state()
    except Exception:
        fs_state = {}
    payload["fs_phase"] = str(fs_state.get("phase") or "")
    payload["fs_eta"] = float(fs_state.get("eta") or 0)
    payload["fs_landed_at"] = float(fs_state.get("landed_at") or 0)
    payload["fs_dest_id"] = str(fs_state.get("dest_id") or fs_state.get("sent_dest_id") or "")
    payload["fs_standing_id"] = str(fs_state.get("standing_id") or "")
    return payload
