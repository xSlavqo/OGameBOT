"""
Ciągły FS: Stacjonuj 10% między księżycem ekspo a najbliższym własnym księżycem.

Ekspo mają pierwszeństwo. Dosył tylko w oknie po lądowaniu FS, z księżyca postoju.
Stan cyklu odtwarzany z eventlisty i statków na księżycach.
"""

from __future__ import annotations

import random
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.calc.account import flight_params
from backend.bot.game.calc.flight import distance
from backend.bot.game.fleet.alarm_fs import movable_ships, own_objects, parse_coords
from backend.bot.game.expeditions.top1 import effective_top1_points
from backend.bot.game.fleet.send import NoDeuteriumError, scan_fleetdispatch, send_fleet
from backend.bot.log import logger

SECOND_MOON_DEUT = 500_000
EXPO_WAVE_KEEP = 4
EXPO_MOON_DEUT_FALLBACK = 2_000_000
FS_SPEED = 10
FS_MISSION = 4
FS_TARGET_MOON = 3
NEAREST_POOL = 3
DEPART_DELAY_MIN_S = 4.0
DEPART_DELAY_MAX_S = 15.0
LANDING_QUIET_S = 60.0
DISPATCH_WAIT_LIMIT_S = 300.0
FS_EMPTY_RECHECK_S = 180.0
FS_EMPTY_FLEET_MSG = "Brak floty na księżycu postoju FS"
FS_NO_EXPO_MOON_MSG = "Ciągły FS: brak księżyca ekspedycji w ustawieniach"
FS_WAIT_MOONS_MSG = "Ciągły FS: czekam na księżyce z konta"
RECALL_SCAN_GAP_S = 90.0
FS_FLEET_RATIO = 0.9
FS_ETA_SLACK_S = 30.0
FS_ETA_SLACK_FRAC = 0.01
FS_SEND_LOOKUP_GAP_S = 3.0
FS_SEND_LOOKUP_LIMIT_S = 30.0
RECALL_AFTER_ETA_S = 60.0
CONFIRM_SCAN_GAP_S = 90.0

_busy = False
_ram_state: dict[str, Any] = {}
_need_fresh_ships = False
_recall_scan_at = 0.0
_confirm_scan_at = 0.0
_last_confirm_scan: dict[str, Any] = {}
_fs_lookup_status = "none"
_fs_panel_message = ""
_empty_fleet_next_at = 0.0
_unidentified_log_at = 0.0
_recall_next_is_dest = True


def continuous_fs_on(settings_obj: Any | None = None) -> bool:
    obj = settings if settings_obj is None else settings_obj
    return as_bool(getattr(obj, "continuous_fs_enabled", False), False)


def fs_speed_percent(settings_obj: Any | None = None) -> int:
    """Prędkość FS. Domyślnie 10% — ta sama liczba co stała FS_SPEED."""
    obj = settings if settings_obj is None else settings_obj
    try:
        n = int(getattr(obj, "continuous_fs_speed_percent", FS_SPEED) or FS_SPEED)
    except (TypeError, ValueError):
        n = FS_SPEED
    n = max(10, min(100, n))
    return (n // 10) * 10 or FS_SPEED


def _fs_send_speed(state: dict[str, Any] | None = None) -> int:
    """Prędkość tego lotu FS. Jednorazowy odzysk może dać 100%."""
    st = state if isinstance(state, dict) else {}
    try:
        once = int(st.get("recover_speed_once") or 0)
    except (TypeError, ValueError):
        once = 0
    if once >= 10:
        return max(10, min(100, once))
    return fs_speed_percent()


def _keep_recover_from_prev(state: dict[str, Any], prev: dict[str, Any] | None) -> dict[str, Any]:
    """Odzysk 100% przeżywa odtworzenie cyklu z gry."""
    src = prev if isinstance(prev, dict) else {}
    try:
        state["recover_speed_once"] = max(0, int(src.get("recover_speed_once") or 0))
    except (TypeError, ValueError):
        state["recover_speed_once"] = 0
    state["recover_done"] = bool(src.get("recover_done"))
    return state


def expo_waves_keep(settings_obj: Any | None = None) -> int:
    """Ile fal deuteru zostaje na księżycu ekspo. Domyślnie 4."""
    obj = settings if settings_obj is None else settings_obj
    try:
        n = int(getattr(obj, "continuous_fs_expo_waves", EXPO_WAVE_KEEP) or EXPO_WAVE_KEEP)
    except (TypeError, ValueError):
        n = EXPO_WAVE_KEEP
    return max(1, min(20, n))


def partner_deut_keep(settings_obj: Any | None = None) -> int:
    """Deuter zostawiany na księżycu-partnerze. Domyślnie 500 000."""
    obj = settings if settings_obj is None else settings_obj
    try:
        n = int(getattr(obj, "continuous_fs_partner_deut", SECOND_MOON_DEUT) or SECOND_MOON_DEUT)
    except (TypeError, ValueError):
        n = SECOND_MOON_DEUT
    return max(0, n)


def alarm_fs_runtime_on(settings_obj: Any | None = None) -> bool:
    """Alarm działa tylko gdy ciągły FS jest wyłączony."""
    if continuous_fs_on(settings_obj):
        return False
    obj = settings if settings_obj is None else settings_obj
    return as_bool(getattr(obj, "alarm_fs_enabled", True), True)


def expo_moon_id(settings_obj: Any | None = None, account: Any | None = None) -> str:
    obj = settings if settings_obj is None else settings_obj
    mid = str(getattr(obj, "continuous_fs_expo_moon_id", "") or "").strip()
    if mid:
        return mid
    mid = str(getattr(obj, "expedition_home_planet_id", "") or "").strip()
    if not mid:
        return ""
    acc = account
    if acc is None:
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
        except Exception:
            return mid
    moons = getattr(acc, "moons", None) or {}
    if mid in moons:
        return mid
    moon = None
    planet = acc.planet(mid) if hasattr(acc, "planet") else None
    if planet is not None:
        for cand_id, cand in moons.items():
            if str(getattr(cand, "parent_planet_id", "") or "") == str(planet.id):
                moon = str(cand_id)
                break
    return moon or mid


def blank_cycle_state() -> dict[str, Any]:
    return {
        "phase": "idle",
        "standing_id": "",
        "partner_id": "",
        "dest_id": "",
        "eta": 0.0,
        "window_open": False,
        "dispatch_idle": False,
        "depart_at": 0.0,
        "landed_at": 0.0,
        "confirmed_at": 0.0,
        "sent_dest_id": "",
        "ships_confirmed": False,
        "sent_ships": {},
        "cargo_metal": 0,
        "cargo_crystal": 0,
        "cargo_deuterium": 0,
        "cargo_source": "",
        "cargo_fleet_id": "",
        "fleet_id": "",
        "origin_coords": "",
        "dest_coords": "",
        "sent_at": 0.0,
        "cargo_at": 0.0,
        "cargo_ver": 0,
        "lead_ferry": False,
        "recover_speed_once": 0,
        "recover_done": False,
        "at": 0.0,
        "ver": 0,
        "legs": [],
    }


def copy_cycle_state(raw: Any) -> dict[str, Any]:
    data = blank_cycle_state()
    if not isinstance(raw, dict) or not raw:
        return data
    data["phase"] = str(raw.get("phase") or "idle")
    data["standing_id"] = str(raw.get("standing_id") or "")
    data["partner_id"] = str(raw.get("partner_id") or "")
    data["dest_id"] = str(raw.get("dest_id") or "")
    data["eta"] = float(raw.get("eta") or 0)
    data["window_open"] = bool(raw.get("window_open"))
    data["dispatch_idle"] = bool(raw.get("dispatch_idle"))
    data["depart_at"] = float(raw.get("depart_at") or 0)
    data["landed_at"] = float(raw.get("landed_at") or 0)
    data["confirmed_at"] = float(raw.get("confirmed_at") or 0)
    data["sent_dest_id"] = str(raw.get("sent_dest_id") or "")
    data["ships_confirmed"] = bool(raw.get("ships_confirmed"))
    data["sent_ships"] = copy_sent_ships(raw.get("sent_ships"))
    data["cargo_metal"] = max(0, int(raw.get("cargo_metal") or 0))
    data["cargo_crystal"] = max(0, int(raw.get("cargo_crystal") or 0))
    data["cargo_deuterium"] = max(0, int(raw.get("cargo_deuterium") or 0))
    data["cargo_source"] = str(raw.get("cargo_source") or "")
    data["cargo_fleet_id"] = str(raw.get("cargo_fleet_id") or "")
    data["fleet_id"] = str(raw.get("fleet_id") or raw.get("cargo_fleet_id") or "")
    data["origin_coords"] = _norm_coords(raw.get("origin_coords"))
    data["dest_coords"] = _norm_coords(raw.get("dest_coords"))
    data["sent_at"] = float(raw.get("sent_at") or 0)
    data["cargo_at"] = float(raw.get("cargo_at") or 0)
    data["cargo_ver"] = max(0, int(raw.get("cargo_ver") or 0))
    data["lead_ferry"] = bool(raw.get("lead_ferry"))
    try:
        data["recover_speed_once"] = max(0, int(raw.get("recover_speed_once") or 0))
    except (TypeError, ValueError):
        data["recover_speed_once"] = 0
    data["recover_done"] = bool(raw.get("recover_done"))
    data["at"] = float(raw.get("at") or 0)
    data["ver"] = max(0, int(raw.get("ver") or 0))
    from backend.bot.game.account.times import copy_fs_legs

    data["legs"] = copy_fs_legs(raw.get("legs"))
    return data


def copy_sent_ships(raw: Any) -> dict[str, int]:
    """Skład FS: wszystkie typy, które poleciały (MT/DT i reszta floty)."""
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


def _ship_n(ships: Any, sid: int) -> int:
    if not isinstance(ships, dict):
        return 0
    if sid in ships:
        return max(0, int(ships.get(sid) or 0))
    return max(0, int(ships.get(str(sid)) or 0))


def _moon_coords(moon: dict[str, Any]) -> tuple[int, int, int]:
    g = int(moon.get("galaxy") or 0)
    s = int(moon.get("system") or 0)
    p = int(moon.get("position") or 0)
    if g and s and p:
        return (g, s, p)
    return parse_coords(moon.get("coords"))


def nearest_partner_candidates(
    origin: dict[str, Any],
    moons: list[dict[str, Any]],
    *,
    uni: Any | None = None,
    pool: int = NEAREST_POOL,
) -> list[dict[str, Any]]:
    """Najbliższe własne księżyce (bez startu). Pula, nie najdalszy lot."""
    params = flight_params()
    universe = uni if uni is not None else params["uni"]
    start = _moon_coords(origin)
    origin_id = str(origin.get("id") or "").strip()
    ranked: list[tuple[int, str, dict[str, Any]]] = []
    for moon in moons or []:
        if not moon.get("is_moon", True):
            continue
        mid = str(moon.get("id") or "").strip()
        if not mid or mid == origin_id:
            continue
        dist = distance(start, _moon_coords(moon), universe)
        ranked.append((int(dist), mid, moon))
    ranked.sort(key=lambda row: (row[0], row[1]))
    if not ranked:
        return []
    take = max(1, min(int(pool or NEAREST_POOL), len(ranked)))
    nearest_d = ranked[0][0]
    near = [row[2] for row in ranked[:take]]
    # Gdy 2. i 3. są wyraźnie dalej niż najbliższy, zostań przy najbliższych.
    tight = [row[2] for row in ranked if row[0] <= max(nearest_d * 2, nearest_d)]
    if tight:
        return tight[:take]
    return near


def pick_partner_moon(
    origin: dict[str, Any],
    moons: list[dict[str, Any]],
    *,
    rng: random.Random | None = None,
    uni: Any | None = None,
) -> dict[str, Any] | None:
    cand = nearest_partner_candidates(origin, moons, uni=uni)
    if not cand:
        return None
    dice = rng if rng is not None else random.Random()
    return dict(dice.choice(cand))


def next_fs_dest_id(standing_id: str, expo_id: str, partner_id: str) -> str:
    """Z księżyca ekspo → partner. Z partnera → księżyc ekspo."""
    stand = str(standing_id or "").strip()
    expo = str(expo_id or "").strip()
    partner = str(partner_id or "").strip()
    if not stand or not expo:
        return ""
    if stand == expo:
        return partner
    return expo


def route_is_moon_pair(
    origin: dict[str, Any] | None,
    dest: dict[str, Any] | None,
    *,
    expo_id: str,
    partner_id: str,
) -> bool:
    if not origin or not dest:
        return False
    if not origin.get("is_moon") or not dest.get("is_moon"):
        return False
    oid = str(origin.get("id") or "").strip()
    did = str(dest.get("id") or "").strip()
    expo = str(expo_id or "").strip()
    partner = str(partner_id or "").strip()
    if not oid or not did or oid == did:
        return False
    ends = {expo, partner}
    return oid in ends and did in ends


def expo_wave_keep_ships(
    stock: dict[int, int] | dict[str, int] | None,
    *,
    expo_slots: int,
    ship_modes: dict[str, str] | None = None,
    account: Any | None = None,
) -> dict[int, int]:
    """Cel fali ekspo (statki). FS liczy brak pojemności osobno."""
    from backend.bot.game.expeditions.compose import (
        expo_split_keep_dispatch,
        resolve_ship_modes,
    )

    raw = stock or {}
    have: dict[int, int] = {}
    for key, val in raw.items():
        try:
            sid = int(key)
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            have[sid] = have.get(sid, 0) + n
    slots = max(0, int(expo_slots or 0))
    if slots <= 0 or not have:
        return {}
    modes = ship_modes
    if modes is None:
        modes = resolve_ship_modes(
            expedition_ships=settings.expedition_ships,
            allow_ships=settings.expedition_allow_ships,
            send_probe=bool(settings.expedition_send_probe),
            send_explorer=bool(settings.expedition_send_explorer),
        )
    acc = account
    hs = 0
    pclass = "none"
    eco = 1.0
    if acc is not None:
        hs = int(acc.research(114)) if hasattr(acc, "research") else 0
        pclass = str(getattr(acc, "player_class", "none") or "none")
        eco = float(getattr(acc, "economy_speed", 0) or 0) or 1.0
    fleets, _leftover = expo_split_keep_dispatch(
        expo_slots=slots,
        stock=have,
        ship_modes=modes,
        use_cargo_cap=as_bool(settings.expedition_use_cargo_cap, True),
        hyperspace_tech=hs,
        player_class=pclass,
        economy_speed=eco,
        top1_points=effective_top1_points(),
        lf_bonus_pct=float(settings.expedition_lf_resource_bonus_pct or 0.0),
    )
    used: dict[int, int] = {}
    for fleet in fleets:
        for sid, n in (fleet or {}).items():
            used[int(sid)] = int(used.get(int(sid)) or 0) + int(n or 0)
    return used


def fs_ships_to_send(
    stock: dict[int, int] | dict[str, int] | None,
    *,
    origin_id: str,
    expo_id: str,
    keep_ships: dict[int, int] | None = None,
) -> dict[int, int]:
    """Ruchome statki FS. Kolonizatory, satelity i pełzacze zostają. Na ekspo keep_ships."""
    have = movable_ships(stock)
    if str(origin_id or "") != str(expo_id or ""):
        return have
    keep = keep_ships or {}
    out: dict[int, int] = {}
    for sid, n in have.items():
        left = max(0, int(n) - int(keep.get(int(sid)) or keep.get(str(sid)) or 0))
        if left > 0:
            out[int(sid)] = left
    return out


def leave_gather_reserve_on_fs(
    ships: dict[int, int] | None,
    *,
    origin_id: str,
    expo_id: str,
) -> dict[int, int]:
    """Na księżycu poza ekspo FS zostawia rezerwę zbiórki. Na ekspo zasady wypraw jak dziś."""
    have = dict(ships or {})
    if str(origin_id or "") == str(expo_id or ""):
        return have
    try:
        from backend.bot.game.fleet.fs_gather import reserve_for

        reserve = reserve_for(str(origin_id or ""))
    except Exception:
        reserve = {}
    out: dict[int, int] = {}
    for sid, n in have.items():
        left = max(0, int(n or 0) - int(reserve.get(str(sid), 0) or 0))
        if left > 0:
            out[int(sid)] = left
    return out


def keep_ships_for_fs_origin(
    stock: dict[int, int] | dict[str, int] | None,
    *,
    origin_id: str,
    expo_id: str,
    expo_slots: int,
    account: Any | None = None,
) -> dict[int, int]:
    """
    Na księżycu ekspo FS zostawia brakującą pojemność do celu fali
    (ładowność stojących + wracających ekspo) oraz brakujących Pionierów / ×1.
    """
    if str(origin_id or "") != str(expo_id or ""):
        return {}
    from backend.bot.game.expeditions.need import fs_need_from_file_or_fallback

    acc = account
    if acc is None:
        try:
            from backend.bot.game.account.store import load_account

            acc = load_account()
        except Exception:
            acc = None
    _wave, _src, keep = fs_need_from_file_or_fallback(
        acc,
        expo_id,
        expo_slots,
        stock,
    )
    have = {}
    raw = stock or {}
    for key, val in raw.items():
        try:
            have[int(key)] = int(val or 0)
        except (TypeError, ValueError):
            continue
    out: dict[int, int] = {}
    for sid, n in (keep or {}).items():
        leave = min(int(have.get(int(sid)) or 0), max(0, int(n or 0)))
        if leave > 0:
            out[int(sid)] = leave
    return out


def deut_keep_for_origin(
    origin_id: str,
    expo_id: str,
    *,
    wave_deut: int,
    reason: str = "",
) -> int:
    if str(origin_id or "") == str(expo_id or ""):
        keep = max(0, int(wave_deut or 0)) * expo_waves_keep()
        if keep <= 0:
            why = str(reason or "").strip() or "brak danych fali ekspo"
            logger.notify(
                "Ciągły FS: nie da się policzyć zapasu deuteru na księżycu ekspo (%s) — zostawiam %s D",
                why,
                EXPO_MOON_DEUT_FALLBACK,
                kind="warn",
            )
            return EXPO_MOON_DEUT_FALLBACK
        return keep
    return partner_deut_keep()


def plan_fs_cargo(
    stock: dict[str, int] | None,
    *,
    cargo_cap: int,
    fuel: int,
    deut_keep: int,
) -> dict[str, int]:
    """Zabierz resztę surowców; deuter zostawia zapas + paliwo lotu."""
    from backend.bot.game.fleet.send import plan_load_dkm

    return plan_load_dkm(
        stock,
        cargo_cap=cargo_cap,
        fuel=fuel,
        deuterium_reserve=max(0, int(deut_keep or 0)),
    )


def _norm_coords(text: Any) -> str:
    return str(text or "").strip().strip("[]").replace(" ", "")


def saved_fs_fleet_id(state: dict[str, Any] | None = None) -> str:
    """Id lotu FS z zapisu cyklu. Pusto = jeszcze nieznane."""
    st = state if isinstance(state, dict) else {}
    return str(st.get("fleet_id") or st.get("cargo_fleet_id") or "").strip()


def has_own_fs_cycle(state: dict[str, Any] | None = None) -> bool:
    """True gdy bot ma już swój cykl FS albo zapisane fleet_id."""
    st = state if isinstance(state, dict) else {}
    if saved_fs_fleet_id(st):
        return True
    phase = str(st.get("phase") or "")
    standing = str(st.get("standing_id") or "").strip()
    return phase in {"flying", "landed"} and bool(standing)


def fmt_thousands(value: Any) -> str:
    """Liczba z odstępem tysięcy: 1234567 → 1 234 567."""
    try:
        n = int(value or 0)
    except (TypeError, ValueError):
        n = 0
    return f"{n:,}".replace(",", " ")


def fs_cycle_flying_or_standing(state: dict[str, Any] | None = None) -> bool:
    """True gdy ciągły FS leci albo stoi — wtedy wiodący nie zmienia się po wartości."""
    st = state if isinstance(state, dict) else {}
    if not st:
        try:
            st = cycle_state()
        except Exception:
            st = {}
    phase = str(st.get("phase") or "")
    return phase in {"flying", "landed"} and has_own_fs_cycle(st)


def fs_hold_moon_id(state: dict[str, Any] | None = None) -> str:
    """Księżyc postoju FS od lądowania do odlotu. Pusto = zbiórka może brać resztę."""
    st = state if isinstance(state, dict) else {}
    if not st:
        try:
            st = cycle_state()
        except Exception:
            st = {}
    if str(st.get("phase") or "") != "landed":
        return ""
    if not has_own_fs_cycle(st):
        return ""
    return str(st.get("standing_id") or "").strip()


def fs_hold_clock(ts: Any) -> str:
    try:
        moment = float(ts or 0)
    except (TypeError, ValueError):
        moment = 0.0
    if moment <= 0:
        return "—"
    from datetime import datetime

    return datetime.fromtimestamp(moment).strftime("%H:%M:%S")


def fs_hold_skip_text(moon_name: str, state: dict[str, Any] | None = None) -> str:
    """Tekst decyzji zbiórki: pomijam 005 (k): stoi FS 856551 (lądowanie … odlot …)."""
    st = state if isinstance(state, dict) else {}
    if not st:
        try:
            st = cycle_state()
        except Exception:
            st = {}
    fid = saved_fs_fleet_id(st) or "—"
    land = fs_hold_clock(st.get("landed_at"))
    depart = fs_hold_clock(st.get("depart_at"))
    name = str(moon_name or "").strip() or "księżyc"
    return f"pomijam {name}: stoi FS {fid} (lądowanie {land} odlot {depart})"


def fs_speed_once_armed(state: dict[str, Any] | None = None) -> bool:
    st = state if isinstance(state, dict) else {}
    if not st:
        try:
            st = cycle_state()
        except Exception:
            st = {}
    try:
        return int(st.get("recover_speed_once") or 0) == 100
    except (TypeError, ValueError):
        return False


def next_fs_depart_hint(state: dict[str, Any] | None = None) -> float:
    """Szacowana godzina następnego odlotu FS. 0 = jeszcze nie wiadomo."""
    st = state if isinstance(state, dict) else {}
    if not st:
        try:
            st = cycle_state()
        except Exception:
            st = {}
    depart_at = float(st.get("depart_at") or 0)
    if depart_at > 0:
        return depart_at
    if str(st.get("phase") or "") == "flying":
        eta = float(st.get("eta") or 0)
        if eta > 0:
            return eta
    return 0.0


def arm_fs_speed_once() -> dict[str, Any]:
    """Uzbrój jeden następny odlot ciągłego FS na 100%."""
    st = copy_cycle_state(cycle_state())
    st["recover_speed_once"] = 100
    st["recover_done"] = False
    _save_state(st)
    hint = next_fs_depart_hint(st)
    clock = fs_hold_clock(hint) if hint > 0 else "po lądowaniu"
    logger.info("Ciągły FS: uzbrojony następny odlot na 100%% (raz), odlot %s", clock)
    return cycle_state()


def cancel_fs_speed_once() -> dict[str, Any]:
    """Anuluj jednorazowy odlot 100%."""
    st = copy_cycle_state(cycle_state())
    st["recover_speed_once"] = 0
    _save_state(st)
    logger.info("Ciągły FS: anulowano jednorazowy odlot 100%%")
    return cycle_state()


def clear_fs_speed_once(state: dict[str, Any]) -> dict[str, Any]:
    state["recover_speed_once"] = 0
    state["recover_done"] = True
    return state


def fs_send_speed_attempts(state: dict[str, Any] | None = None) -> list[int]:
    """Kolejka prędkości: najpierw 100% gdy uzbrojone, potem zwykłe 10%."""
    normal = fs_speed_percent()
    if fs_speed_once_armed(state):
        if normal == 100:
            return [100]
        return [100, normal]
    return [normal]


def fs_speed_once_payload(state: dict[str, Any] | None = None) -> dict[str, Any]:
    st = state if isinstance(state, dict) else cycle_state()
    armed = fs_speed_once_armed(st)
    hint = next_fs_depart_hint(st) if armed else 0.0
    flying = str(st.get("phase") or "") == "flying"
    clock = ""
    if armed:
        if hint > 0 and not flying:
            clock = fs_hold_clock(hint)
        elif hint > 0 and flying:
            clock = f"po lądowaniu {fs_hold_clock(hint)}"
        else:
            clock = "po lądowaniu"
    return {
        "armed": armed,
        "depart_at": hint,
        "depart_text": clock,
    }


def ship_count(ships: Any) -> int:
    total = 0
    if not isinstance(ships, dict):
        return 0
    for value in ships.values():
        try:
            n = int(value or 0)
        except (TypeError, ValueError):
            n = 0
        if n > 0:
            total += n
    return total


def non_fs_take_blocked(
    origin_id: str,
    ships: dict | None,
    *,
    send_all: bool = False,
    fs_send: bool = False,
) -> tuple[bool, str]:
    """
    Twarda blokada: wysyłka nie-FS nie zabiera więcej niż 50% statków
    z księżyca, na którym stoi FS.
    """
    if fs_send:
        return False, ""
    hold = fs_hold_moon_id()
    oid = str(origin_id or "").strip()
    if not hold or oid != hold:
        return False, ""
    try:
        from backend.bot.game.account.fleet_stock import ships_on_body
        from backend.bot.game.account.store import load_account

        account = load_account()
        moon = account.moon(oid) if hasattr(account, "moon") else None
        if moon is None:
            return False, ""
        standing = ships_on_body(oid, account)
    except Exception:
        standing = {}
    total = ship_count(standing)
    take = total if send_all else ship_count(ships or {})
    if total <= 0:
        return False, ""
    if take * 2 <= total:
        return False, ""
    msg = (
        f"Blokada FS: wysyłka zabrałaby {fmt_thousands(take)} z {fmt_thousands(total)} "
        f"statków na księżycu postoju FS (limit 50%)"
    )
    logger.error("%s", msg)
    return True, msg


def fs_panel_status() -> dict[str, Any]:
    """Komunikat startu FS do panelu Dosył."""
    msg = str(_fs_panel_message or "").strip()
    return {"ok": not msg, "message": msg}


def _set_fs_panel_message(text: str) -> None:
    global _fs_panel_message
    msg = str(text or "").strip()
    if msg == _fs_panel_message:
        return
    _fs_panel_message = msg
    if msg:
        logger.info("%s", msg)


def expo_moon_has_fs_ships(account: Any, expo_id: str) -> bool:
    """Czy na księżycu ekspedycji są ruchome statki do FS."""
    want = str(expo_id or "").strip()
    if not want or account is None:
        return False
    moon = account.moon(want) if hasattr(account, "moon") else None
    ships = getattr(moon, "ships", None) if moon is not None else None
    return _movable_count(ships) > 0


def _fleet_ship_count(fleet: dict[str, Any] | None) -> int:
    row = fleet if isinstance(fleet, dict) else {}
    n = max(0, int(row.get("ships_total") or 0))
    if n > 0:
        return n
    ships = row.get("ships") if isinstance(row.get("ships"), dict) else {}
    total = 0
    for value in ships.values():
        try:
            total += max(0, int(value or 0))
        except (TypeError, ValueError):
            continue
    return total


def _moon_ids_at_fleet(
    fleet: dict[str, Any],
    moons: dict[str, dict[str, Any]],
) -> tuple[str, str]:
    origin_c = _norm_coords(fleet.get("origin_coords"))
    dest_c = _norm_coords(fleet.get("dest_coords"))
    origin_id = ""
    dest_id = ""
    for mid, row in (moons or {}).items():
        coords = _norm_coords(row.get("coords"))
        if coords and coords == origin_c:
            origin_id = str(mid)
        if coords and coords == dest_c:
            dest_id = str(mid)
    return origin_id, dest_id


def _fs_flight_view(
    fleet: dict[str, Any],
    moons: dict[str, dict[str, Any]],
    *,
    returning: bool | None = None,
) -> dict[str, Any] | None:
    origin_id, dest_id = _moon_ids_at_fleet(fleet, moons)
    if not origin_id or not dest_id or origin_id == dest_id:
        return None
    is_back = bool(fleet.get("return_flight")) if returning is None else bool(returning)
    land_id = origin_id if is_back else dest_id
    return {
        "origin_id": origin_id,
        "dest_id": land_id,
        "away_id": dest_id if is_back else origin_id,
        "eta": float(fleet.get("arrival_time") or 0),
        "fleet": fleet,
        "returning": is_back,
        "fleet_id": str(fleet.get("fleet_id") or ""),
    }


def _moon_coord_set(moons: dict[str, dict[str, Any]] | None) -> set[str]:
    out: set[str] = set()
    for row in (moons or {}).values():
        coords = _norm_coords((row or {}).get("coords"))
        if coords:
            out.add(coords)
    return out


def _coords_are_moon(
    fleet: dict[str, Any],
    moons: dict[str, dict[str, Any]] | None,
    *,
    origin: bool,
) -> bool:
    flag = fleet.get("origin_moon") if origin else fleet.get("dest_moon")
    if flag:
        return True
    coords = _norm_coords(fleet.get("origin_coords") if origin else fleet.get("dest_coords"))
    return bool(coords) and coords in _moon_coord_set(moons)


def _own_stacjonuj_rows(
    fleets: list[dict[str, Any]] | None,
    *,
    returning: bool | None = False,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if not fleet.get("is_own", True):
            continue
        if int(fleet.get("mission_type") or 0) != FS_MISSION:
            continue
        if returning is not None and bool(fleet.get("return_flight")) != bool(returning):
            continue
        rows.append(fleet)
    return rows


def _own_stacjonuj_moon_rows(
    fleets: list[dict[str, Any]] | None,
    *,
    returning: bool | None = False,
    moons: dict[str, dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for fleet in _own_stacjonuj_rows(fleets, returning=returning):
        if moons is None:
            if not fleet.get("origin_moon") or not fleet.get("dest_moon"):
                continue
        else:
            if not _coords_are_moon(fleet, moons, origin=True):
                continue
            if not _coords_are_moon(fleet, moons, origin=False):
                continue
        rows.append(fleet)
    return rows


def expected_fs_arrival(
    origin: dict[str, Any] | None,
    dest: dict[str, Any] | None,
    ships: dict[str, Any] | dict[int, int] | None,
    *,
    sent_at: float | None = None,
) -> float:
    """Wyliczona godzina przylotu FS (Stacjonuj 10%). 0 = nie da się policzyć."""
    if not origin or not dest:
        return 0.0
    have: dict[int, int] = {}
    raw = ships or {}
    for key, value in raw.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            have[sid] = n
    if not have:
        return 0.0
    try:
        from backend.bot.game.calc.flight import flight

        params = flight_params()
        info = flight(
            _moon_coords(origin),
            _moon_coords(dest),
            have,
            uni=params.get("uni"),
            drives=params.get("drives"),
            percent=fs_speed_percent(),
            mission="holding",
            player_class=str(params.get("player_class") or "none"),
            hyperspace_tech=int(params.get("hyperspace_tech") or 0),
        )
        seconds = int(info.get("seconds") or 0)
    except Exception:
        return 0.0
    if seconds <= 0:
        return 0.0
    moment = time.time() if sent_at is None else float(sent_at)
    try:
        from backend.bot.game.fleet_watch.store import get_eventlist_time_delta_ms

        moment += float(get_eventlist_time_delta_ms() or 0) / 1000.0
    except Exception:
        pass
    return moment + float(seconds)


def last_fs_lookup_status() -> str:
    return str(_fs_lookup_status or "none")


def _set_fs_lookup(status: str) -> None:
    global _fs_lookup_status
    _fs_lookup_status = str(status or "none")


def _warn_fs_match(reason: str) -> None:
    logger.warning("Ciągły FS: %s — nie zgaduję lotu", reason)


def fs_eta_slack_s(
    eta: float = 0.0,
    *,
    sent_at: float = 0.0,
    flight_s: float = 0.0,
    now: float | None = None,
) -> float:
    """Tolerancja ETA: co najmniej 30 s albo 1% czasu lotu."""
    duration = max(0.0, float(flight_s or 0))
    if duration <= 0 and float(sent_at or 0) > 0 and float(eta or 0) > 0:
        duration = max(0.0, float(eta) - float(sent_at))
    if duration <= 0 and float(eta or 0) > 0:
        moment = time.time() if now is None else float(now)
        duration = max(0.0, float(eta) - moment)
    return max(FS_ETA_SLACK_S, duration * FS_ETA_SLACK_FRAC)


def _stacjonuj_diag_rows(fleets: list[dict[str, Any]] | None) -> list[str]:
    lines: list[str] = []
    for fleet in _own_stacjonuj_rows(fleets, returning=None):
        lines.append(
            "id=%s start=%s cel=%s start_k=%s cel_k=%s eta=%s statki=%s"
            % (
                str(fleet.get("fleet_id") or "") or "—",
                _norm_coords(fleet.get("origin_coords")) or "—",
                _norm_coords(fleet.get("dest_coords")) or "—",
                "księżyc" if fleet.get("origin_moon") else "planeta/nieznany",
                "księżyc" if fleet.get("dest_moon") else "planeta/nieznany",
                int(float(fleet.get("arrival_time") or 0)),
                _fleet_ship_count(fleet),
            )
        )
    return lines


def _log_fs_match_miss(
    fleets: list[dict[str, Any]] | None,
    *,
    origin_id: str = "",
    dest_id: str = "",
    origin_coords: str = "",
    dest_coords: str = "",
    eta: float = 0.0,
    fleet_id: str = "",
) -> None:
    rows = _stacjonuj_diag_rows(fleets)
    logger.warning(
        "Ciągły FS: diagnostyka dopasowania — szukam id=%s start=%s (%s) cel=%s (%s) ETA=%s; Stacjonuj: %s",
        str(fleet_id or "") or "—",
        str(origin_id or "") or "—",
        _norm_coords(origin_coords) or "—",
        str(dest_id or "") or "—",
        _norm_coords(dest_coords) or "—",
        int(float(eta or 0)),
        " | ".join(rows) if rows else "brak wierszy",
    )


def _moon_coords_of(moons: dict[str, dict[str, Any]] | None, moon_id: str) -> str:
    row = (moons or {}).get(str(moon_id or "").strip()) or {}
    return _norm_coords(row.get("coords"))


def _pick_fallback_fs_row(
    candidates: list[dict[str, Any]],
    *,
    warn: bool,
) -> dict[str, Any] | None:
    if not candidates:
        _set_fs_lookup("none")
        if warn:
            _warn_fs_match("brak wiersza Stacjonuj zgodnego z lotem FS")
        return None
    if len(candidates) == 1:
        _set_fs_lookup("ok")
        return candidates[0]
    best_n = -1
    best: list[dict[str, Any]] = []
    for fleet in candidates:
        n = _fleet_ship_count(fleet)
        if n > best_n:
            best_n = n
            best = [fleet]
        elif n == best_n:
            best.append(fleet)
    if len(best) == 1 and best_n > 0:
        _set_fs_lookup("ok")
        return best[0]
    _set_fs_lookup("ambiguous")
    if warn:
        _warn_fs_match("kilka lotów Stacjonuj pasuje do FS")
    return None


def find_continuous_fs_flight(
    fleets: list[dict[str, Any]] | None,
    moons: dict[str, dict[str, Any]],
    expo_id: str,
    *,
    returning: bool = False,
    fleet_id: str = "",
    origin_id: str = "",
    dest_id: str = "",
    eta: float = 0.0,
    sent_at: float = 0.0,
    warn: bool = False,
) -> dict[str, Any] | None:
    """
    Lot FS w eventliście.
    Znane id → tylko ten wiersz. Bez id → zapas: start, cel, ETA, najwięcej statków.
    """
    want_id = str(fleet_id or "").strip()
    _set_fs_lookup("none")
    if want_id:
        for fleet in _own_stacjonuj_rows(fleets, returning=None):
            if str(fleet.get("fleet_id") or "").strip() != want_id:
                continue
            view = _fs_flight_view(fleet, moons)
            if view is not None:
                _set_fs_lookup("ok")
                return view
        if warn:
            _log_fs_match_miss(
                fleets,
                origin_id=origin_id,
                dest_id=dest_id,
                eta=eta,
                fleet_id=want_id,
            )
        return None

    expo = str(expo_id or "").strip()
    expo_coords = _norm_coords((moons.get(expo) or {}).get("coords"))
    want_origin = str(origin_id or "").strip()
    want_dest = str(dest_id or "").strip()
    want_origin_c = _moon_coords_of(moons, want_origin)
    want_dest_c = _moon_coords_of(moons, want_dest)
    want_eta = float(eta or 0)
    slack = fs_eta_slack_s(want_eta, sent_at=float(sent_at or 0))
    candidates: list[dict[str, Any]] = []
    views: list[dict[str, Any]] = []
    for fleet in _own_stacjonuj_moon_rows(fleets, returning=returning, moons=moons):
        view = _fs_flight_view(fleet, moons, returning=returning)
        if view is None:
            continue
        row_origin = str(view.get("origin_id") or "")
        row_dest = str(view.get("away_id") or "") if returning else str(view.get("dest_id") or "")
        pair = {row_origin, str(view.get("dest_id") or ""), str(view.get("away_id") or "")}
        pair.discard("")
        origin_c = _norm_coords(fleet.get("origin_coords"))
        dest_c = _norm_coords(fleet.get("dest_coords"))
        if returning:
            if want_origin and want_origin not in pair and want_origin_c not in {origin_c, dest_c}:
                continue
            if want_dest and want_dest not in pair and want_dest_c not in {origin_c, dest_c}:
                continue
        else:
            if want_origin and row_origin != want_origin and origin_c != want_origin_c:
                continue
            if want_dest and str(view.get("dest_id") or "") != want_dest and dest_c != want_dest_c:
                continue
        if expo and expo not in {row_origin, str(view.get("dest_id") or ""), str(view.get("away_id") or "")}:
            if expo_coords and expo_coords not in {origin_c, dest_c}:
                continue
        if want_eta > 0:
            got_eta = float(view.get("eta") or 0)
            if got_eta <= 0 or abs(got_eta - want_eta) > slack:
                continue
        candidates.append(fleet)
        views.append(view)

    has_route = bool(want_origin or want_dest or want_eta > 0)
    if not has_route:
        if len(views) == 1:
            _set_fs_lookup("ok")
            return views[0]
        if len(views) > 1:
            picked = _pick_fallback_fs_row(candidates, warn=warn)
            if picked is None:
                if warn:
                    _log_fs_match_miss(
                        fleets,
                        origin_id=want_origin,
                        dest_id=want_dest,
                        origin_coords=want_origin_c,
                        dest_coords=want_dest_c,
                        eta=want_eta,
                    )
                return None
            for view in views:
                if view.get("fleet") is picked:
                    return view
        _set_fs_lookup("none")
        return None

    picked = _pick_fallback_fs_row(candidates, warn=warn)
    if picked is None:
        if warn:
            _log_fs_match_miss(
                fleets,
                origin_id=want_origin,
                dest_id=want_dest,
                origin_coords=want_origin_c,
                dest_coords=want_dest_c,
                eta=want_eta,
            )
        return None
    for view in views:
        if view.get("fleet") is picked:
            _set_fs_lookup("ok")
            return view
    _set_fs_lookup("none")
    return None


def _movable_count(ships: Any) -> int:
    stock = movable_ships(ships)
    return sum(int(n or 0) for n in stock.values())


def moon_with_fs_fleet(
    moon_ships: dict[str, Any],
    expo_id: str,
) -> str:
    """Księżyc z największą ruchomą flotą — postój FS po restarcie."""
    best_id = ""
    best_n = -1
    expo = str(expo_id or "").strip()
    for mid, ships in (moon_ships or {}).items():
        n = _movable_count(ships)
        pid = str(mid or "").strip()
        if n > best_n or (n == best_n and pid == expo):
            best_n = n
            best_id = pid
    if best_n <= 0:
        return expo
    return best_id


def fs_match_from_state(state: dict[str, Any] | None) -> dict[str, Any]:
    """Kontekst dopasowania lotu FS z zapisanego cyklu."""
    st = state if isinstance(state, dict) else {}
    flying = str(st.get("phase") or "") == "flying"
    return {
        "fleet_id": saved_fs_fleet_id(st) if flying else "",
        "origin_id": str(st.get("standing_id") or "") if flying else "",
        "dest_id": str(st.get("sent_dest_id") or st.get("dest_id") or "") if flying else "",
        "eta": float(st.get("eta") or 0) if flying else 0.0,
        "sent_at": float(st.get("sent_at") or 0) if flying else 0.0,
    }


def restore_cycle(
    *,
    expo_id: str,
    moons: dict[str, dict[str, Any]],
    fleets: list[dict[str, Any]] | None,
    moon_ships: dict[str, Any] | None = None,
    partner_hint: str = "",
    dest_hint: str = "",
    now: float | None = None,
    fleet_id: str = "",
    origin_id: str = "",
    match_dest_id: str = "",
    eta: float = 0.0,
    sent_at: float = 0.0,
    detect_flight: bool = True,
    warn: bool = False,
) -> dict[str, Any]:
    """Odtwórz cykl z listy flot i statków na księżycach."""
    state = blank_cycle_state()
    expo = str(expo_id or "").strip()
    moment = time.time() if now is None else float(now)
    if not expo:
        return state
    match = {
        "fleet_id": str(fleet_id or ""),
        "origin_id": str(origin_id or ""),
        "dest_id": str(match_dest_id or ""),
        "eta": float(eta or 0),
        "sent_at": float(sent_at or 0),
        "warn": bool(warn),
    }
    # Bez własnego cyklu nie przejmujemy cudzych Stacjonuj z eventlisty.
    if detect_flight and not (
        str(fleet_id or "").strip()
        or str(origin_id or "").strip()
        or str(match_dest_id or "").strip()
        or float(eta or 0) > 0
    ):
        detect_flight = False
    flight = None
    back = None
    if detect_flight:
        flight = find_continuous_fs_flight(fleets, moons, expo, **match)
        if flight is None and not str(fleet_id or "").strip():
            # Zawrócony FS ma inną godzinę niż lot TAM — zapas bez starego ETA.
            back = find_continuous_fs_flight(
                fleets,
                moons,
                expo,
                returning=True,
                fleet_id="",
                origin_id=str(origin_id or ""),
                dest_id=str(match_dest_id or ""),
                eta=0.0,
                warn=warn,
            )
        elif flight is not None and bool(flight.get("returning")):
            back = flight
            flight = None
    if flight and float(flight.get("eta") or 0) > moment - 2:
        origin_id = str(flight.get("origin_id") or "")
        dest_id = str(flight.get("dest_id") or "")
        partner = dest_id if origin_id == expo else origin_id
        if dest_id == expo:
            partner = origin_id
        state["phase"] = "flying"
        state["standing_id"] = origin_id
        state["partner_id"] = partner or str(partner_hint or "")
        state["dest_id"] = dest_id
        state["sent_dest_id"] = dest_id
        state["eta"] = float(flight.get("eta") or 0)
        state["window_open"] = False
        state["ships_confirmed"] = False
        found_id = str(flight.get("fleet_id") or fleet_id or "")
        state["fleet_id"] = found_id
        state["cargo_fleet_id"] = found_id
        row = flight.get("fleet") if isinstance(flight.get("fleet"), dict) else {}
        state["origin_coords"] = _norm_coords((row or {}).get("origin_coords"))
        state["dest_coords"] = _norm_coords((row or {}).get("dest_coords"))
        state["sent_at"] = float(sent_at or 0)
        return state

    if back is None and detect_flight and str(fleet_id or "").strip():
        back = find_continuous_fs_flight(
            fleets, moons, expo, returning=True, fleet_id=str(fleet_id or ""), warn=warn
        )
    if back and float(back.get("eta") or 0) > moment - 2:
        home_id = str(back.get("dest_id") or back.get("origin_id") or "")
        away_id = str(back.get("away_id") or "")
        partner = home_id if home_id != expo else away_id
        if home_id == expo:
            partner = away_id
        state["phase"] = "flying"
        state["standing_id"] = home_id
        state["partner_id"] = partner or str(partner_hint or "")
        state["dest_id"] = home_id
        state["sent_dest_id"] = home_id
        state["eta"] = float(back.get("eta") or 0)
        state["window_open"] = False
        state["ships_confirmed"] = False
        found_id = str(back.get("fleet_id") or fleet_id or "")
        state["fleet_id"] = found_id
        state["cargo_fleet_id"] = found_id
        row = back.get("fleet") if isinstance(back.get("fleet"), dict) else {}
        state["origin_coords"] = _norm_coords((row or {}).get("origin_coords"))
        state["dest_coords"] = _norm_coords((row or {}).get("dest_coords"))
        return state

    hint = str(dest_hint or "").strip()
    if hint and hint in (moons or {}):
        standing = hint
    else:
        # Bez wskazówki postoju nie zgadujemy księżyca ekspo — wiodącego wybiera fs_lead.
        standing = moon_with_fs_fleet(moon_ships or {}, expo) if moon_ships else ""
    if not standing:
        return state
    partner = str(partner_hint or "").strip()
    if standing and standing != expo:
        partner = standing
    state["phase"] = "landed"
    state["standing_id"] = standing
    state["partner_id"] = partner
    state["dest_id"] = next_fs_dest_id(state["standing_id"], expo, partner)
    state["sent_dest_id"] = hint or state["standing_id"]
    state["window_open"] = True
    state["landed_at"] = 0.0
    state["confirmed_at"] = 0.0
    state["ships_confirmed"] = False
    return state


def _refresh_lead_ferry(
    prev: dict[str, Any],
    fleets: list | None,
    moons: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    """Hop 100% planeta→księżyc przy starcie wiodącego. None = to nie ferry."""
    if not bool(prev.get("lead_ferry")):
        return None
    kept = copy_cycle_state(prev)
    fid = saved_fs_fleet_id(kept)
    dest_id = str(kept.get("dest_id") or kept.get("sent_dest_id") or "")
    found = None
    for fleet in fleets or []:
        if not isinstance(fleet, dict):
            continue
        if fid and str(fleet.get("fleet_id") or "").strip() == fid:
            found = fleet
            break
    now = time.time()
    if found is not None:
        kept["phase"] = "flying"
        kept["window_open"] = False
        kept["ships_confirmed"] = False
        eta = float(found.get("arrival_time") or found.get("eta") or 0)
        if eta > 0:
            kept["eta"] = eta
        ships = copy_sent_ships(found.get("ships"))
        if ships:
            kept["sent_ships"] = ships
        return kept
    eta = float(kept.get("eta") or 0)
    if str(kept.get("phase") or "") == "flying" and (eta <= 0 or eta > now - 2):
        kept["window_open"] = False
        kept["ships_confirmed"] = False
        return kept
    kept["phase"] = "landed"
    kept["standing_id"] = dest_id
    kept["sent_dest_id"] = dest_id
    kept["lead_ferry"] = False
    kept["eta"] = 0.0
    kept["window_open"] = False
    kept["ships_confirmed"] = False
    kept["landed_at"] = eta if eta > 0 else now
    expo = expo_moon_id(settings)
    if dest_id and dest_id != expo:
        kept["partner_id"] = dest_id
    kept["dest_id"] = next_fs_dest_id(dest_id, expo, str(kept.get("partner_id") or ""))
    return kept


def eventlist_read_ok() -> bool:
    """True tylko po udanym odczycie eventlisty. Pamięć / pusto ≠ lądowanie."""
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        source = str(get_snapshot().get("source") or "empty")
    except Exception:
        return False
    return source == "live"


def _stock_from_body(standing_id: str) -> dict[int, int]:
    from backend.bot.game.account.fleet_stock import stock_by_id_from_body

    return stock_by_id_from_body(standing_id)


def fleet_stands_on_moon(scan: dict[str, Any] | None, standing_id: str) -> bool:
    """Po zapisie: jesteśmy na księżycu postoju i obiekt ma ruchome statki."""
    want = str(standing_id or "").strip()
    if not want:
        return False
    if isinstance(scan, dict):
        origin = str(scan.get("originPlanetId") or "").strip()
        if origin and origin != want:
            return False
    stock = _stock_from_body(want)
    return _movable_count(stock) > 0


def sent_ships_from_flight(
    fleets: list | None,
    moons: dict[str, dict[str, Any]],
    expo_id: str,
    *,
    state: dict[str, Any] | None = None,
) -> dict[str, int]:
    """MT/DT z żywego lotu FS, gdy tooltip eventlisty je pokazał."""
    match = fs_match_from_state(state if state is not None else _load_state())
    flight = find_continuous_fs_flight(fleets, moons, expo_id, **match)
    if flight is None:
        flight = find_continuous_fs_flight(fleets, moons, expo_id, returning=True, **match)
    raw = {}
    if isinstance(flight, dict):
        row = flight.get("fleet") if isinstance(flight.get("fleet"), dict) else {}
        raw = row.get("ships") if isinstance(row.get("ships"), dict) else {}
    return copy_sent_ships(raw)


def expected_fs_ships(state: dict[str, Any] | None = None) -> dict[str, int]:
    st = state if isinstance(state, dict) else _load_state()
    sent = copy_sent_ships(st.get("sent_ships"))
    if sent:
        return sent
    try:
        from backend.bot.game.account.store import load_account

        acc = load_account()
        return sent_ships_from_flight(
            _live_fleets(),
            _moon_index(acc),
            expo_moon_id(settings, acc),
            state=st,
        )
    except Exception:
        return {}


def fs_fleet_on_moon(
    scan: dict[str, Any] | None,
    standing_id: str,
    sent_ships: dict[str, Any] | None = None,
    away_ships: dict[str, Any] | None = None,
) -> bool:
    """Flota FS stoi, gdy na księżycu jest ~90% każdego typu z lotu.

    Ekspo zabierają statki z księżyca — doliczamy te, które jeszcze wracają.
    Bez zapamiętanego składu: większa ruchoma flota niż na drugim księżycu.
    """
    if not fleet_stands_on_moon(scan, standing_id):
        return False
    sent = movable_ships(copy_sent_ships(sent_ships if sent_ships is not None else expected_fs_ships()))
    origin = str((scan or {}).get("originPlanetId") or standing_id or "").strip()
    stock = _stock_from_body(origin) if origin else {}
    away = away_ships if isinstance(away_ships, dict) else {}
    if sent:
        for sid, need in sent.items():
            have = _ship_n(stock, int(sid)) + _ship_n(away, int(sid))
            if have < int(int(need) * FS_FLEET_RATIO):
                return False
        return True
    have_n = _movable_count(stock) + _movable_count(away)
    return have_n > 0 and have_n >= _partner_movable_count(standing_id)


def _partner_movable_count(standing_id: str) -> int:
    try:
        from backend.bot.game.account.store import load_account

        acc = load_account()
        expo = expo_moon_id(settings, acc)
        state = _load_state()
        partner = str(state.get("partner_id") or "")
        standing = str(standing_id or "")
        other = partner if partner and partner != standing else ""
        if not other:
            other = expo if standing != expo else str(state.get("partner_id") or "")
        moon = acc.moon(other) if other and hasattr(acc, "moon") else None
        ships = getattr(moon, "ships", None) if moon is not None else {}
        return _movable_count(ships)
    except Exception:
        return 0


def fs_flight_from_trips(
    trips: dict[str, Any] | list | None,
    moons: dict[str, dict[str, Any]],
    expo_id: str,
    *,
    now: float | None = None,
    origin_id: str = "",
    dest_id: str = "",
    eta: float = 0.0,
    fleet_id: str = "",
) -> dict[str, Any] | None:
    """Gdy eventlista zgubi FS, trzymaj lot z pamięci tras aż minie ETA."""
    moment = time.time() if now is None else float(now)
    rows = []
    if isinstance(trips, dict):
        rows = list(trips.values())
    elif isinstance(trips, list):
        rows = trips
    expo = str(expo_id or "").strip()
    want_origin = str(origin_id or "").strip()
    want_dest = str(dest_id or "").strip()
    want_eta = float(eta or 0)
    want_fid = str(fleet_id or "").strip()
    matched: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        if int(row.get("mission_type") or 0) != FS_MISSION:
            continue
        if want_fid:
            got_fid = str(row.get("fleet_id") or "").strip()
            if got_fid and got_fid != want_fid:
                continue
        origin_c = _norm_coords(row.get("origin_coords"))
        dest_c = _norm_coords(row.get("dest_coords"))
        row_origin = ""
        row_dest = ""
        for mid, moon in (moons or {}).items():
            coords = _norm_coords(moon.get("coords"))
            if coords and coords == origin_c:
                row_origin = str(mid)
            if coords and coords == dest_c:
                row_dest = str(mid)
        if not row_origin or not row_dest or row_origin == row_dest:
            continue
        if expo and expo not in {row_origin, row_dest}:
            continue
        if want_origin and row_origin != want_origin:
            continue
        if want_dest and row_dest != want_dest:
            continue
        row_eta = float(row.get("out_at") or 0)
        if row_eta <= moment:
            continue
        if want_eta > 0 and abs(row_eta - want_eta) > fs_eta_slack_s(want_eta, now=moment):
            continue
        matched.append(
            {
                "origin_id": row_origin,
                "dest_id": row_dest,
                "eta": row_eta,
            }
        )
    if not matched:
        return None
    if len(matched) == 1:
        return matched[0]
    if want_origin or want_dest or want_eta > 0 or want_fid:
        logger.warning("Ciągły FS: kilka tras Stacjonuj w pamięci — nie zgaduję lotu")
        return None
    return None


def _trip_rows() -> dict[str, Any]:
    try:
        from backend.bot.core.state.settings import test_settings_active

        if test_settings_active():
            return {}
    except Exception:
        pass
    try:
        from backend.bot.game.fleet_watch.trip_memory import _cache, _ensure_loaded, _lock

        with _lock:
            _ensure_loaded()
            return {k: dict(v) for k, v in _cache.items()}
    except Exception:
        return {}


def expeditions_must_wait_fs_confirm(*, now: float | None = None) -> bool:
    """
    Ekspo czekają tylko gdy FS ląduje albo stoi na księżycu ekspo
    i flota FS jeszcze nie jest potwierdzona.
    """
    if not continuous_fs_on():
        return False
    state = refresh_cycle_from_world()
    expo = expo_moon_id(settings)
    if not expo:
        return False
    phase = str(state.get("phase") or "")
    moment = time.time() if now is None else float(now)
    if phase == "flying":
        dest = str(state.get("sent_dest_id") or state.get("dest_id") or "")
        if dest != expo:
            return False
        eta = float(state.get("eta") or 0)
        if eta <= 0:
            return False
        return moment >= eta - LANDING_QUIET_S
    if phase == "landed":
        if str(state.get("standing_id") or "") != expo:
            return False
        return not bool(state.get("ships_confirmed"))
    return False


def fs_landing_quiet(*, now: float | None = None) -> bool:
    """Od ~1 min przed lądowaniem FS do kolejnego odlotu."""
    if not continuous_fs_on():
        return False
    state = _load_state()
    phase = str(state.get("phase") or "")
    moment = time.time() if now is None else float(now)
    if phase == "landed":
        return True
    if phase != "flying":
        return False
    eta = float(state.get("eta") or 0)
    if eta <= 0:
        return False
    return moment >= eta - LANDING_QUIET_S


def _load_state() -> dict[str, Any]:
    global _ram_state, _need_fresh_ships
    if _ram_state and has_own_fs_cycle(_ram_state):
        return copy_cycle_state(_ram_state)
    try:
        from backend.bot.game.account.store import load_account

        raw = getattr(load_account(), "continuous_fs_state", None)
        file_state = copy_cycle_state(raw)
        if has_own_fs_cycle(file_state):
            _ram_state = file_state
            # Po restarcie zostaw zapisane ships_confirmed — nie zeruj.
            _need_fresh_ships = not bool(_ram_state.get("ships_confirmed"))
            return copy_cycle_state(_ram_state)
        if _ram_state:
            return copy_cycle_state(_ram_state)
        _ram_state = file_state
        _need_fresh_ships = not bool(_ram_state.get("ships_confirmed"))
    except Exception:
        if not _ram_state:
            _ram_state = blank_cycle_state()
    return copy_cycle_state(_ram_state)


def _save_state(state: dict[str, Any]) -> None:
    global _ram_state
    from backend.bot.game.account.freshness import stamp_at_ver

    body = copy_cycle_state(state)
    stamp_at_ver(body, prev_ver=body.get("ver"))
    _ram_state = dict(body)
    try:
        from backend.bot.game.account.store import mutate_account

        def _apply(account: Any) -> bool:
            account.continuous_fs_state = copy_cycle_state(body)
            return True

        mutate_account(_apply, save=True)
    except Exception as exc:
        logger.error("ciągły FS zapis stanu: %s", exc)
    try:
        from backend.bot.game.fleet.fs_registry import sync_lead_from_cycle

        sync_lead_from_cycle(body)
    except Exception as exc:
        logger.debug("ciągły FS rejestr zbiórki: %s", exc)


def reset_continuous_fs_state() -> None:
    global _busy, _ram_state, _need_fresh_ships, _recall_scan_at, _confirm_scan_at, _last_confirm_scan
    global _fs_panel_message, _empty_fleet_next_at, _unidentified_log_at, _recall_next_is_dest
    _busy = False
    _need_fresh_ships = False
    _recall_scan_at = 0.0
    _confirm_scan_at = 0.0
    _last_confirm_scan = {}
    _fs_panel_message = ""
    _empty_fleet_next_at = 0.0
    _unidentified_log_at = 0.0
    _recall_next_is_dest = True
    _ram_state = blank_cycle_state()
    try:
        _save_state(_ram_state)
    except Exception:
        pass


def cycle_state() -> dict[str, Any]:
    return _load_state()


def _live_fleets() -> list[dict[str, Any]]:
    try:
        from backend.bot.game.fleet_watch.store import get_snapshot

        return list(get_snapshot().get("fleets") or [])
    except Exception:
        return []


def _moon_index(account: Any | None = None) -> dict[str, dict[str, Any]]:
    from backend.bot.game.account.hub_resolve import own_moon_index

    return own_moon_index(account)


def _moon_ships_map(account: Any) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for mid, moon in (getattr(account, "moons", None) or {}).items():
        out[str(mid)] = getattr(moon, "ships", None) or {}
    return out


def _keep_prev_until_eventlist(prev: dict[str, Any]) -> dict[str, Any]:
    """Nieudany odczyt eventlisty: zostaw poprzednią fazę, nie uznawaj lądowania."""
    kept = copy_cycle_state(prev)
    if str(kept.get("phase") or "") == "flying":
        kept["window_open"] = False
        kept["ships_confirmed"] = False
    return kept


def refresh_cycle_from_world(account: Any | None = None, fleets: list | None = None) -> dict[str, Any]:
    """Zawsze da się odtworzyć z gry; RAM tylko trzyma okno dosyłu / delay."""
    from backend.bot.game.account.store import load_account

    acc = account if account is not None else load_account()
    expo = expo_moon_id(settings, acc)
    moons = _moon_index(acc)
    prev = _load_state()
    if fleets is None and not eventlist_read_ok():
        kept = _keep_prev_until_eventlist(prev)
        _save_state(kept)
        return kept
    live = fleets if fleets is not None else _live_fleets()
    dest_hint = str(prev.get("sent_dest_id") or "")
    if not dest_hint and str(prev.get("phase") or "") == "flying":
        dest_hint = str(prev.get("dest_id") or "")
    if not dest_hint and str(prev.get("phase") or "") == "landed":
        dest_hint = str(prev.get("standing_id") or prev.get("dest_id") or "")
    own = has_own_fs_cycle(prev)
    if not own:
        kept = copy_cycle_state(prev)
        kept["phase"] = "idle"
        kept["window_open"] = False
        kept["ships_confirmed"] = False
        _save_state(kept)
        return kept
    if bool(prev.get("lead_ferry")):
        ferried = _refresh_lead_ferry(prev, live, moons)
        if ferried is not None:
            _save_state(ferried)
            return ferried
    match = fs_match_from_state(prev)
    detect_flight = own and str(prev.get("phase") or "") != "landed"
    restored = restore_cycle(
        expo_id=expo,
        moons=moons,
        fleets=live,
        moon_ships=_moon_ships_map(acc),
        partner_hint=str(prev.get("partner_id") or ""),
        dest_hint=dest_hint,
        fleet_id=str(match.get("fleet_id") or ""),
        origin_id=str(match.get("origin_id") or ""),
        match_dest_id=str(match.get("dest_id") or ""),
        eta=float(match.get("eta") or 0),
        sent_at=float(match.get("sent_at") or prev.get("sent_at") or 0),
        detect_flight=detect_flight,
        warn=str(prev.get("phase") or "") == "flying",
    )
    if restored.get("phase") != "flying" and str(prev.get("phase") or "") == "flying":
        trip = fs_flight_from_trips(
            _trip_rows(),
            moons,
            expo,
            origin_id=str(match.get("origin_id") or ""),
            dest_id=str(match.get("dest_id") or ""),
            eta=float(match.get("eta") or 0),
            fleet_id=str(match.get("fleet_id") or ""),
        )
        if trip:
            restored["phase"] = "flying"
            restored["standing_id"] = str(trip.get("origin_id") or "")
            restored["dest_id"] = str(trip.get("dest_id") or "")
            restored["sent_dest_id"] = str(trip.get("dest_id") or "")
            restored["eta"] = float(trip.get("eta") or 0)
            restored["fleet_id"] = str(prev.get("fleet_id") or match.get("fleet_id") or "")
            restored["cargo_fleet_id"] = str(prev.get("cargo_fleet_id") or restored["fleet_id"])
            restored["origin_coords"] = str(prev.get("origin_coords") or "")
            restored["dest_coords"] = str(prev.get("dest_coords") or "")
            restored["sent_at"] = float(prev.get("sent_at") or 0)
            restored["partner_id"] = (
                str(trip.get("origin_id") or "")
                if str(trip.get("dest_id") or "") == expo
                else str(trip.get("dest_id") or "")
            )

    if restored.get("phase") == "flying":
        restored["dispatch_idle"] = False
        restored["depart_at"] = 0.0
        restored["window_open"] = False
        restored["ships_confirmed"] = False
        restored["confirmed_at"] = 0.0
        restored["landed_at"] = 0.0
        restored["sent_dest_id"] = str(restored.get("dest_id") or dest_hint)
        live_sent = sent_ships_from_flight(live, moons, expo, state=prev)
        restored["sent_ships"] = live_sent or copy_sent_ships(prev.get("sent_ships"))
        restored["origin_coords"] = str(restored.get("origin_coords") or prev.get("origin_coords") or "")
        restored["dest_coords"] = str(restored.get("dest_coords") or prev.get("dest_coords") or "")
        restored["sent_at"] = float(restored.get("sent_at") or prev.get("sent_at") or 0)
        found_id = str(restored.get("fleet_id") or match.get("fleet_id") or "")
        if found_id:
            restored["fleet_id"] = found_id
            if not restored.get("cargo_fleet_id"):
                restored["cargo_fleet_id"] = found_id
        _keep_or_fill_fs_cargo(restored, prev, live, acc)
        _keep_recover_from_prev(restored, prev)
        _save_state(restored)
        return restored

    # Zapas niejednoznaczny: nie ląduj na podstawie cudzego Stacjonuj.
    if str(prev.get("phase") or "") == "flying" and last_fs_lookup_status() == "ambiguous":
        kept = _keep_prev_until_eventlist(prev)
        _save_state(kept)
        return kept

    # Lot zapisany, a eventlista jeszcze bez FS albo ETA jeszcze nie minęło → nie ląduj.
    if str(prev.get("phase") or "") == "flying":
        prev_eta = float(prev.get("eta") or 0)
        if prev_eta <= 0 or prev_eta > time.time() - 2:
            kept = _keep_prev_until_eventlist(prev)
            if not saved_fs_fleet_id(kept):
                _set_fs_lookup("unidentified")
            _save_state(kept)
            return kept

    same_stand = str(prev.get("standing_id") or "") == str(restored.get("standing_id") or "")
    was_flying = str(prev.get("phase") or "") == "flying"
    confirmed = bool(prev.get("ships_confirmed")) and not was_flying and not _need_fresh_ships
    restored["ships_confirmed"] = confirmed
    restored["sent_dest_id"] = dest_hint or str(restored.get("standing_id") or "")
    restored["sent_ships"] = copy_sent_ships(prev.get("sent_ships"))
    _copy_prev_cargo_if_empty(restored, prev)
    if restored.get("phase") == "landed" and same_stand and not was_flying and prev.get("window_open") and confirmed:
        restored["dispatch_idle"] = bool(prev.get("dispatch_idle"))
        restored["depart_at"] = float(prev.get("depart_at") or 0)
        restored["landed_at"] = float(prev.get("landed_at") or 0)
        restored["confirmed_at"] = float(prev.get("confirmed_at") or 0)
        restored["window_open"] = True
    elif restored.get("phase") == "landed":
        restored["dispatch_idle"] = not bool(settings.dispatch_enabled)
        restored["depart_at"] = 0.0
        restored["window_open"] = bool(confirmed)
        restored["confirmed_at"] = float(prev.get("confirmed_at") or 0) if confirmed else 0.0
        if same_stand and float(prev.get("landed_at") or 0) > 0 and not was_flying:
            restored["landed_at"] = float(prev.get("landed_at") or 0)
        else:
            _stamp_game_landing(restored, prev)
            if was_flying:
                logger.info("Ciągły FS: landed na %s", restored.get("standing_id") or "")
    _keep_recover_from_prev(restored, prev)
    _save_state(restored)
    return restored


def dispatch_window_open() -> bool:
    if not continuous_fs_on():
        return False
    state = refresh_cycle_from_world()
    if not bool(state.get("ships_confirmed")):
        return False
    return bool(state.get("window_open")) and str(state.get("phase") or "") == "landed"


def dispatch_origin_id() -> str:
    """Księżyc, z którego wolno słać dosył w tym trybie."""
    if not continuous_fs_on():
        return ""
    state = _load_state()
    if str(state.get("phase") or "") != "landed":
        return ""
    return str(state.get("standing_id") or "")


def cargo_mkd(raw: Any) -> dict[str, int]:
    """Ładunek M/K/D z zapisu FS albo z cargo eventlisty."""
    row = raw if isinstance(raw, dict) else {}
    metal = row.get("metal", row.get("Metal", row.get("cargo_metal", 0)))
    crystal = row.get(
        "crystal",
        row.get("Kryształ", row.get("Krysztal", row.get("cargo_crystal", 0))),
    )
    deuterium = row.get(
        "deuterium",
        row.get("Deuter", row.get("cargo_deuterium", 0)),
    )
    return {
        "metal": max(0, int(metal or 0)),
        "crystal": max(0, int(crystal or 0)),
        "deuterium": max(0, int(deuterium or 0)),
    }


def cargo_from_state(state: dict[str, Any] | None) -> dict[str, int]:
    row = state if isinstance(state, dict) else {}
    return {
        "metal": max(0, int(row.get("cargo_metal") or 0)),
        "crystal": max(0, int(row.get("cargo_crystal") or 0)),
        "deuterium": max(0, int(row.get("cargo_deuterium") or 0)),
    }


def stamp_fs_cargo(
    state: dict[str, Any],
    cargo: dict[str, int] | None,
    *,
    source: str,
    fleet_id: str = "",
    now: float | None = None,
) -> dict[str, Any]:
    """Zapisz ładunek lotu FS z godziną i numerem."""
    from backend.bot.game.account.freshness import stamp_at_ver

    body = cargo_mkd(cargo)
    state["cargo_metal"] = body["metal"]
    state["cargo_crystal"] = body["crystal"]
    state["cargo_deuterium"] = body["deuterium"]
    state["cargo_source"] = str(source or "")
    if fleet_id:
        state["cargo_fleet_id"] = str(fleet_id)
        state["fleet_id"] = str(fleet_id)
    stamp = {"at": 0.0, "ver": int(state.get("cargo_ver") or 0)}
    stamp_at_ver(stamp, prev_ver=stamp["ver"], now=now)
    state["cargo_at"] = float(stamp["at"])
    state["cargo_ver"] = int(stamp["ver"])
    return state


def fs_cargo_from_eventlist(
    fleets: list | None = None,
    account: Any | None = None,
) -> dict[str, Any]:
    """Ładunek bieżącego lotu FS z eventlisty. Pusty source = nie znaleziono."""
    empty = {"cargo": cargo_mkd({}), "fleet_id": "", "source": ""}
    try:
        from backend.bot.game.account.store import load_account

        acc = account if account is not None else load_account()
        live = fleets if fleets is not None else _live_fleets()
        expo = expo_moon_id(settings, acc)
        moons = _moon_index(acc)
        match = fs_match_from_state(_load_state())
        flight = find_continuous_fs_flight(live, moons, expo, **match)
        if flight is None:
            flight = find_continuous_fs_flight(live, moons, expo, returning=True, **match)
        if not isinstance(flight, dict):
            return empty
        row = flight.get("fleet") if isinstance(flight.get("fleet"), dict) else {}
        cargo = cargo_mkd(row.get("cargo"))
        if cargo["metal"] + cargo["crystal"] + cargo["deuterium"] <= 0:
            return empty
        return {
            "cargo": cargo,
            "fleet_id": str(row.get("fleet_id") or ""),
            "source": "eventlista",
        }
    except Exception:
        return empty


def resolve_fs_cargo(
    state: dict[str, Any] | None = None,
    *,
    fleets: list | None = None,
    account: Any | None = None,
) -> dict[str, Any]:
    """Formularz ma pierwszeństwo. Eventlista tylko gdy ładunek lotu nieznany."""
    st = state if isinstance(state, dict) else _load_state()
    if str(st.get("cargo_source") or "") == "formularz":
        return {
            "cargo": cargo_from_state(st),
            "fleet_id": str(st.get("cargo_fleet_id") or ""),
            "source": "formularz",
        }
    live = fs_cargo_from_eventlist(fleets, account)
    if live.get("source") == "eventlista":
        return live
    if str(st.get("cargo_source") or "") == "eventlista":
        return {
            "cargo": cargo_from_state(st),
            "fleet_id": str(st.get("cargo_fleet_id") or ""),
            "source": "eventlista",
        }
    return {"cargo": cargo_mkd({}), "fleet_id": "", "source": ""}


def _keep_or_fill_fs_cargo(
    restored: dict[str, Any],
    prev: dict[str, Any],
    fleets: list | None,
    account: Any | None,
) -> None:
    """W locie: zostaw ładunek z formularza, inaczej weź eventlistę."""
    if str(prev.get("cargo_source") or "") == "formularz":
        restored["cargo_metal"] = int(prev.get("cargo_metal") or 0)
        restored["cargo_crystal"] = int(prev.get("cargo_crystal") or 0)
        restored["cargo_deuterium"] = int(prev.get("cargo_deuterium") or 0)
        restored["cargo_source"] = "formularz"
        restored["cargo_fleet_id"] = str(prev.get("cargo_fleet_id") or prev.get("fleet_id") or "")
        restored["fleet_id"] = str(prev.get("fleet_id") or restored["cargo_fleet_id"] or "")
        restored["cargo_at"] = float(prev.get("cargo_at") or 0)
        restored["cargo_ver"] = int(prev.get("cargo_ver") or 0)
        live = fs_cargo_from_eventlist(fleets, account)
        if live.get("fleet_id") and not restored["cargo_fleet_id"]:
            restored["cargo_fleet_id"] = str(live.get("fleet_id") or "")
            restored["fleet_id"] = restored["cargo_fleet_id"]
        return
    live = fs_cargo_from_eventlist(fleets, account)
    if live.get("source") == "eventlista":
        stamp_fs_cargo(
            restored,
            live.get("cargo") or {},
            source="eventlista",
            fleet_id=str(live.get("fleet_id") or ""),
        )
        return
    if str(prev.get("cargo_source") or "") == "eventlista":
        restored["cargo_metal"] = int(prev.get("cargo_metal") or 0)
        restored["cargo_crystal"] = int(prev.get("cargo_crystal") or 0)
        restored["cargo_deuterium"] = int(prev.get("cargo_deuterium") or 0)
        restored["cargo_source"] = "eventlista"
        restored["cargo_fleet_id"] = str(prev.get("cargo_fleet_id") or prev.get("fleet_id") or "")
        restored["fleet_id"] = str(prev.get("fleet_id") or restored["cargo_fleet_id"] or "")
        restored["cargo_at"] = float(prev.get("cargo_at") or 0)
        restored["cargo_ver"] = int(prev.get("cargo_ver") or 0)


def flying_hub_dest_id(state: dict[str, Any] | None = None) -> str:
    """Księżyc, na który leci FS. Pusto = FS nie jest w drodze."""
    if not continuous_fs_on():
        return ""
    st = state if isinstance(state, dict) else _load_state()
    if str(st.get("phase") or "") != "flying":
        return ""
    return str(st.get("dest_id") or st.get("sent_dest_id") or "")


def peek_cycle(account: Any | None = None, fleets: list | None = None) -> dict[str, Any]:
    """Odczyt cyklu z flot i księżyców — bez zapisu."""
    from backend.bot.game.account.store import load_account

    acc = account if account is not None else load_account()
    expo = expo_moon_id(settings, acc)
    prev = _load_state()
    if fleets is None and not eventlist_read_ok():
        return copy_cycle_state(prev)
    match = fs_match_from_state(prev)
    dest_hint = str(prev.get("sent_dest_id") or "")
    if not dest_hint and str(prev.get("phase") or "") == "flying":
        dest_hint = str(prev.get("dest_id") or "")
    if not dest_hint and str(prev.get("phase") or "") == "landed":
        dest_hint = str(prev.get("standing_id") or prev.get("dest_id") or "")
    own = has_own_fs_cycle(prev)
    if not own:
        return copy_cycle_state(prev)
    if bool(prev.get("lead_ferry")):
        ferried = _refresh_lead_ferry(prev, fleets if fleets is not None else _live_fleets(), _moon_index(acc))
        if ferried is not None:
            return ferried
    return restore_cycle(
        expo_id=expo,
        moons=_moon_index(acc),
        fleets=fleets if fleets is not None else _live_fleets(),
        moon_ships=_moon_ships_map(acc),
        partner_hint=str(prev.get("partner_id") or ""),
        dest_hint=dest_hint,
        fleet_id=str(match.get("fleet_id") or ""),
        origin_id=str(match.get("origin_id") or ""),
        match_dest_id=str(match.get("dest_id") or ""),
        eta=float(match.get("eta") or 0),
        detect_flight=own and str(prev.get("phase") or "") != "landed",
    )


def current_fs_hub_id(account: Any | None = None) -> str:
    """
    Hub w ciągłym FS = księżyc, na którym FS właśnie ląduje albo już stoi.
    W locie: cel lotu. Po lądowaniu: księżyc postoju.
    """
    if not continuous_fs_on():
        return ""
    state = peek_cycle(account)
    phase = str(state.get("phase") or "")
    if phase == "flying":
        return str(state.get("dest_id") or state.get("standing_id") or "")
    if phase == "landed":
        return str(state.get("standing_id") or "")
    return expo_moon_id(settings, account)


def _copy_prev_cargo_if_empty(restored: dict[str, Any], prev: dict[str, Any]) -> None:
    """Po lądowaniu eventlista gubi ładunek — zostaw zapis z lotu."""
    now_cargo = cargo_from_state(restored)
    if int(now_cargo["metal"]) + int(now_cargo["crystal"]) + int(now_cargo["deuterium"]) > 0:
        return
    prev_cargo = cargo_from_state(prev)
    if int(prev_cargo["metal"]) + int(prev_cargo["crystal"]) + int(prev_cargo["deuterium"]) <= 0:
        return
    restored["cargo_metal"] = int(prev_cargo["metal"])
    restored["cargo_crystal"] = int(prev_cargo["crystal"])
    restored["cargo_deuterium"] = int(prev_cargo["deuterium"])
    restored["cargo_source"] = str(prev.get("cargo_source") or "")
    restored["cargo_fleet_id"] = str(prev.get("cargo_fleet_id") or prev.get("fleet_id") or "")
    restored["fleet_id"] = str(prev.get("fleet_id") or restored["cargo_fleet_id"] or "")
    restored["cargo_at"] = float(prev.get("cargo_at") or 0)
    restored["cargo_ver"] = int(prev.get("cargo_ver") or 0)


def game_arrival_at(state: dict[str, Any] | None, prev: dict[str, Any] | None = None) -> float:
    """Godzina przylotu z gry: ETA lotu, potem zapisane landed_at."""
    for row in (state, prev):
        if not isinstance(row, dict):
            continue
        eta = float(row.get("eta") or 0)
        if eta > 0:
            return eta
        landed = float(row.get("landed_at") or 0)
        if landed > 0:
            return landed
    return time.time()


def _stamp_game_landing(state: dict[str, Any], prev: dict[str, Any] | None = None) -> None:
    """Zapisz landed_at raz, z godziny przylotu z gry. Potem nie nadpisuj."""
    from backend.bot.game.account.freshness import format_hms

    from backend.bot.game.account.times import append_fs_leg

    if float(state.get("landed_at") or 0) <= 0:
        moment = game_arrival_at(state, prev)
        state["landed_at"] = moment
        logger.info("lądowanie (gra) %s", format_hms(moment))
    old = prev if isinstance(prev, dict) else (_ram_state if isinstance(_ram_state, dict) else {})
    append_fs_leg(state, old)


def hub_dispatch_data_fresh() -> tuple[bool, str]:
    """False gdy pula huba jest stara albo 0 przy niepustym ładunku FS."""
    if not continuous_fs_on():
        return True, ""
    state = _load_state()
    if str(state.get("phase") or "") != "landed":
        return False, "FS nie stoi"
    if not bool(state.get("ships_confirmed")):
        return False, "brak confirm"
    standing = str(state.get("standing_id") or "")
    if not standing:
        return False, "brak księżyca postoju"
    try:
        from backend.bot.game.account.freshness import entry_at, hub_entry_fresh
        from backend.bot.game.account.hub_queue import hub_pool, hub_stock
        from backend.bot.game.account.store import load_account

        account = load_account()
        moon = account.moon(standing) if hasattr(account, "moon") else None
        if moon is None:
            return False, "brak księżyca huba"
        at = entry_at(moon.to_stock_dict(), "scanned_at")
        if not hub_entry_fresh(standing, at, what="kupka"):
            return False, "pula huba odrzucona jako stara"
        hub = type("Hub", (), {"id": standing, "is_moon": True, "flying": False})()
        stock = hub_stock(account, hub)
        pool = hub_pool(account, hub)
        stock_sum = int(stock["metal"]) + int(stock["crystal"]) + int(stock["deuterium"])
        pool_sum = int(pool["metal"]) + int(pool["crystal"]) + int(pool["deuterium"])
        cargo = (resolve_fs_cargo(state, account=account) or {}).get("cargo") or {}
        cargo_sum = int(cargo.get("metal") or 0) + int(cargo.get("crystal") or 0) + int(
            cargo.get("deuterium") or 0
        )
        if (stock_sum <= 0 or pool_sum <= 0) and cargo_sum > 0:
            return False, "pula 0 przy ładunku FS"
    except Exception as exc:
        logger.debug("świeżość puli dosyłu: %s", exc)
        return False, "nie sprawdzono puli huba"
    return True, ""


def retry_hub_scan_for_dispatch(page, hub: Any | None) -> None:
    """Ponów pasek / skan Floty huba i przelicz plan."""
    if hub is None or page is None:
        return
    hid = str(getattr(hub, "id", "") or "")
    if not hid:
        return
    try:
        from backend.bot.game.account.hub_scan import save_from_bar, save_from_fleet_scan
        from backend.bot.game.expeditions.ui import read_resource_bar

        bar = read_resource_bar(page)
        if str((bar or {}).get("id") or "") == hid:
            save_from_bar(bar, source="dosył")
    except Exception as exc:
        logger.debug("ponowny pasek huba: %s", exc)
    try:
        scan = scan_fleetdispatch(page)
        if str((scan or {}).get("originPlanetId") or "") == hid:
            body = dict(scan or {})
            body["scanned_at"] = time.time()
            save_from_fleet_scan(body, hid, force=True, source="dosył")
            _remember_moon_ships(hid, body)
    except Exception as exc:
        logger.debug("ponowny skan Floty huba: %s", exc)
    _recompute_plan_after_confirm()


def _recompute_plan_after_confirm() -> None:
    """Po confirm plan dosyłu liczymy od nowa na świeżej puli."""
    try:
        from backend.bot.game.account.demand import refresh_planet_demand
        from backend.bot.game.account.store import load_account

        refresh_planet_demand(load_account())
        logger.info("plan przeliczony po confirm")
    except Exception as exc:
        logger.debug("plan po confirm: %s", exc)


def mark_dispatch_idle() -> None:
    if not continuous_fs_on():
        return
    state = _load_state()
    if str(state.get("phase") or "") != "landed":
        return
    if state.get("dispatch_idle"):
        return
    fresh, why = hub_dispatch_data_fresh()
    if not fresh:
        logger.info("dosył: brak paczek (%s)", why or "pula nieświeża")
        return
    state["dispatch_idle"] = True
    _save_state(state)


def expeditions_in_flight() -> bool:
    """True gdy własne ekspo jeszcze lecą."""
    try:
        from backend.bot.game.expeditions.compose import own_expedition_count
        from backend.bot.game.fleet_watch import get_live_snapshot

        snap = get_live_snapshot()
        return own_expedition_count(snap.get("trips") or []) > 0
    except Exception:
        return False


def _expo_wave_still_sending() -> bool:
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy, expedition_fill_remaining

        return bool(expeditions_busy() or expedition_fill_remaining())
    except Exception:
        return False


def expeditions_launch_blocked(expo_id: str | None = None) -> bool:
    """Ekspo nie mogą wylecieć — np. fuel_wait na księżycu ekspo."""
    oid = str(expo_id or "").strip() or expo_moon_id(settings)
    if not oid:
        return False
    try:
        from backend.bot.game.fleet.fuel_wait import fuel_wait_blocks, origin_deuterium

        return bool(fuel_wait_blocks(oid, deuterium=origin_deuterium(oid)))
    except Exception:
        return False


def expeditions_ready_now() -> bool:
    """
    True = na księżycu ekspo najpierw fala.
    Gdy ekspo już lecą albo nie mogą wylecieć — FS i dosył nie czekają.
    """
    if not bool(settings.expedition_enabled):
        return False
    if _expo_wave_still_sending():
        return True
    if expeditions_in_flight():
        return False
    if expeditions_launch_blocked():
        return False
    return True


def _moon_ship_stock(account: Any, origin_id: str) -> dict[int, int]:
    moon = account.moon(origin_id) if hasattr(account, "moon") else None
    raw = getattr(moon, "ships", None) if moon is not None else None
    if moon is not None:
        from backend.bot.game.account.freshness import hub_entry_fresh

        ships_at = float(getattr(moon, "ships_at", 0) or 0)
        if not hub_entry_fresh(origin_id, ships_at, what="statki"):
            return {}
    if not isinstance(raw, dict):
        return {}
    out: dict[int, int] = {}
    for key, value in raw.items():
        try:
            sid = int(key)
            n = int(value or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            out[sid] = n
    return out


def _formula_wave_deut(
    account: Any,
    origin_id: str,
    expo_slots: int,
    stock: dict[int, int] | dict[str, int] | None = None,
) -> int:
    """Koszt fali ze wzoru: paliwo 1 wyprawy na :16 × 1,5 × sloty."""
    from backend.bot.game.expeditions.compose import (
        resolve_ship_modes,
        expo_split_keep_dispatch,
    )

    stock_now = _moon_ship_stock(account, origin_id)
    if not stock_now and stock:
        stock_now = {}
        for key, value in (stock or {}).items():
            try:
                sid = int(key)
                n = int(value or 0)
            except (TypeError, ValueError):
                continue
            if sid > 0 and n > 0:
                stock_now[sid] = n
    stock = stock_now
    slots = max(1, int(expo_slots or 0) or 1)
    if not stock:
        return 0
    modes = resolve_ship_modes(
        expedition_ships=getattr(settings, "expedition_ships", None),
        allow_ships=getattr(settings, "expedition_allow_ships", None),
        send_probe=bool(getattr(settings, "expedition_send_probe", False)),
        send_explorer=bool(getattr(settings, "expedition_send_explorer", False)),
    )
    from backend.bot.game.expeditions.top1 import effective_top1_points as _top1

    fleets, _leftover = expo_split_keep_dispatch(
        expo_slots=slots,
        stock=stock,
        ship_modes=modes,
        use_cargo_cap=as_bool(settings.expedition_use_cargo_cap, True),
        hyperspace_tech=int(account.research(114)) if hasattr(account, "research") else 0,
        player_class=str(getattr(account, "player_class", "none") or "none"),
        economy_speed=float(getattr(account, "economy_speed", 0) or 0) or 1.0,
        top1_points=_top1(),
        lf_bonus_pct=float(settings.expedition_lf_resource_bonus_pct or 0.0),
    )
    if not fleets:
        return 0
    moon = account.moon(origin_id) if hasattr(account, "moon") else None
    galaxy, home_system, home_pos = parse_coords(getattr(moon, "coords", "") if moon is not None else "")
    if galaxy <= 0 or home_system <= 0 or home_pos <= 0:
        return 0
    one = _formula_one_expo_deut(
        fleets[0],
        galaxy=galaxy,
        home_system=home_system,
        home_pos=home_pos,
    )
    from backend.bot.game.fleet.fuel_wait import expo_wave_deut

    return expo_wave_deut(one, slots)


def _formula_one_expo_deut(
    composition: dict[int, int],
    *,
    galaxy: int,
    home_system: int,
    home_pos: int,
) -> int:
    """Paliwo jednej wyprawy z kalkulatora: lot na pozycję 16 w układzie domu."""
    try:
        from backend.bot.game.calc.account import flight_params
        from backend.bot.game.calc.flight import flight

        params = flight_params()
        info = flight(
            (int(galaxy), int(home_system), int(home_pos)),
            (int(galaxy), int(home_system), 16),
            {int(k): int(v) for k, v in (composition or {}).items()},
            uni=params["uni"],
            drives=params["drives"],
            percent=int(getattr(settings, "expedition_speed_percent", 100) or 100),
            mission="holding",
            player_class=str(params.get("player_class") or "none"),
            hyperspace_tech=int(params.get("hyperspace_tech") or 0),
        )
        return max(0, int(info.get("deuterium") or 0))
    except Exception:
        return 0


def estimate_wave_deut_info(account: Any, origin_id: str, expo_slots: int) -> tuple[int, str]:
    """Koszt jednej fali ekspo i skąd ta liczba: pamięć / wzór / awaryjny."""
    from backend.bot.game.fleet.fuel_wait import expo_wave_deut, last_expo_consumption

    remembered = last_expo_consumption(origin_id)
    slots = max(1, int(expo_slots or 0) or int(getattr(account, "fleet_slots", {}).get("expedition_max") or 0) or 1)
    if remembered > 0:
        return expo_wave_deut(remembered, slots), "pamięć"
    formula = _formula_wave_deut(account, origin_id, slots)
    if formula > 0:
        return formula, "wzór"
    return 0, "awaryjny"


def resolve_fs_wave_deut(
    account: Any,
    expo_id: str,
    expo_slots: int,
    stock: dict[int, int] | dict[str, int] | None,
) -> tuple[int, str, dict[int, int]]:
    """Deuter fali: expo_need, potem pamięć / wzór ze składu. 0 = awaryjny."""
    from backend.bot.game.expeditions.need import fs_need_from_file_or_fallback

    wave, src, keep = fs_need_from_file_or_fallback(account, expo_id, expo_slots, stock)
    if int(wave or 0) > 0:
        return int(wave), str(src or ""), keep
    formula = _formula_wave_deut(account, expo_id, expo_slots, stock)
    if formula > 0:
        logger.info("Ciągły FS: fala ze wzoru na aktualnym składzie — %s D", formula)
        return formula, "wzór", keep
    return 0, str(src or "awaryjny"), keep


def estimate_wave_deut(account: Any, origin_id: str, expo_slots: int) -> int:
    wave, _source = estimate_wave_deut_info(account, origin_id, expo_slots)
    return wave


def _expo_slots_max() -> int:
    try:
        from backend.bot.game.fleet_watch.store import get_slots

        n = int(get_slots().get("expedition_max") or 0)
        if n > 0:
            return n
    except Exception:
        pass
    try:
        from backend.bot.game.fleet_watch import get_live_snapshot

        n = int((get_live_snapshot().get("counts") or {}).get("expedition_max") or 0)
        if n > 0:
            return n
    except Exception:
        pass
    return max(1, int(settings.expedition_slots_limit or 1))


def _objects_moons() -> list[dict[str, Any]]:
    return [obj for obj in own_objects() if obj.get("is_moon")]


def _obj_by_id(objects: list[dict[str, Any]], oid: str) -> dict[str, Any] | None:
    want = str(oid or "").strip()
    for obj in objects or []:
        if str(obj.get("id") or "") == want:
            return obj
    return None


def _ensure_partner(state: dict[str, Any], moons: list[dict[str, Any]], expo_id: str) -> dict[str, Any]:
    partner = str(state.get("partner_id") or "").strip()
    standing = str(state.get("standing_id") or "").strip()
    if standing and standing != expo_id:
        state["partner_id"] = standing
        return state
    if partner and partner != expo_id and _obj_by_id(moons, partner):
        return state
    origin = _obj_by_id(moons, expo_id)
    if origin is None:
        return state
    picked = pick_partner_moon(origin, moons)
    if picked:
        state["partner_id"] = str(picked.get("id") or "")
    return state


def _can_depart(state: dict[str, Any], expo_id: str) -> tuple[bool, str]:
    if str(state.get("phase") or "") != "landed":
        return False, "fs w locie"
    standing = str(state.get("standing_id") or "")
    if standing == expo_id and expeditions_ready_now():
        return False, "najpierw ekspo"
    if bool(settings.dispatch_enabled) and not bool(state.get("dispatch_idle")):
        landed = float(state.get("landed_at") or 0)
        if landed > 0 and time.time() >= landed + DISPATCH_WAIT_LIMIT_S:
            logger.warning("ciągły FS: dosył nie skończył okna w 5 min — odlot")
        else:
            return False, "najpierw dosył"
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy

        if expeditions_busy():
            return False, "fala ekspo"
    except Exception:
        pass
    try:
        from backend.bot.game.fleet.tick import dispatch_busy

        if dispatch_busy():
            return False, "dosył w toku"
    except Exception:
        pass
    return True, ""


def _roll_depart_at(now: float, rng: random.Random | None = None) -> float:
    dice = rng if rng is not None else random.Random()
    return now + dice.uniform(DEPART_DELAY_MIN_S, DEPART_DELAY_MAX_S)


def _stock_from_scan(scan: dict[str, Any] | None) -> dict[int, int]:
    stock: dict[int, int] = {}
    for row in (scan or {}).get("shipsOnPlanet") or []:
        if not isinstance(row, dict):
            continue
        try:
            sid = int(row.get("id") or 0)
            n = int(row.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if sid > 0 and n > 0:
            stock[sid] = n
    return stock


def _remember_moon_ships(standing_id: str, scan: dict[str, Any] | None) -> None:
    from types import SimpleNamespace

    from backend.bot.game.account.hub_queue import remember_hub_ships

    remember_hub_ships(
        SimpleNamespace(id=str(standing_id or ""), is_moon=True),
        list((scan or {}).get("shipsOnPlanet") or []),
        scan_at=float((scan or {}).get("scanned_at") or 0) or None,
        source="FS",
    )


def _apply_confirm_scan(standing_id: str, scan: dict[str, Any] | None) -> None:
    """Po confirm pula huba idzie ze świeżego skanu: surowce i DT/MT."""
    from backend.bot.game.account.hub_scan import save_from_fleet_scan

    body = dict(scan or {})
    body["scanned_at"] = time.time()
    save_from_fleet_scan(body, standing_id, force=True, source="FS")
    _remember_moon_ships(standing_id, body)


def confirm_standing_on_moon(page, standing_id: str, *, save_scan: bool = True) -> bool:
    """Świeży odczyt Floty na księżycu postoju. Bez floty FS (~90% składu) nie ma confirm."""
    global _last_confirm_scan
    from backend.bot.game.expeditions.ui import refresh_fleet_page, switch_home_planet

    want = str(standing_id or "").strip()
    if not want or page is None:
        return False
    switch_home_planet(page, want)
    human_delay(0.6, 0.2)
    refresh_fleet_page(page)
    scan = scan_fleetdispatch(page)
    from backend.bot.game.account.fleet_stock import fleet_scan_saved

    if not fleet_scan_saved(scan):
        logger.info("Ciągły FS: nie zapisałem stanu %s — confirm wstrzymany", want)
        return False
    sent = expected_fs_ships()
    stock = _stock_from_body(want)
    have_n = _movable_count(stock)
    sent_n = _movable_count(sent)
    away: dict[str, Any] = {}
    try:
        from backend.bot.game.account.store import load_account
        from backend.bot.game.expeditions.need import returning_expo_ships

        away = returning_expo_ships(load_account(), want)
    except Exception:
        away = {}
    if not fs_fleet_on_moon(scan, want, sent, away):
        logger.info(
            "Ciągły FS: flota nie stoi na %s — czekam (statki %s, FS %s)",
            want,
            have_n,
            sent_n,
        )
        return False
    _last_confirm_scan = dict(scan or {})
    if save_scan:
        _apply_confirm_scan(want, scan)
    logger.info("Ciągły FS: flota FS potwierdzona (statki %s)", have_n)
    return True


def _mark_ships_confirmed(state: dict[str, Any]) -> dict[str, Any]:
    global _need_fresh_ships
    state["ships_confirmed"] = True
    state["window_open"] = True
    if float(state.get("confirmed_at") or 0) <= 0:
        state["confirmed_at"] = time.time()
    _need_fresh_ships = False
    _save_state(state)
    logger.info("Ciągły FS: okno otwarte")
    _recompute_plan_after_confirm()
    try:
        from backend.bot.game.expeditions.need import refresh_expo_need

        refresh_expo_need()
    except Exception as exc:
        logger.debug("ekspo need po lądowaniu FS — %s", exc)
    return state


def _land_recalled_fs(state: dict[str, Any], home_id: str, expo_id: str) -> dict[str, Any]:
    """Zawrócony FS wrócił na księżyc startu — otwórz okno jak po zwykłym lądowaniu."""
    home = str(home_id or "").strip()
    state["phase"] = "landed"
    state["standing_id"] = home
    state["sent_dest_id"] = home
    state["dest_id"] = next_fs_dest_id(home, expo_id, str(state.get("partner_id") or ""))
    state["depart_at"] = 0.0
    _stamp_game_landing(state)
    state["eta"] = 0.0
    state["dispatch_idle"] = not bool(settings.dispatch_enabled)
    try:
        from backend.bot.game.account.fleet_stock import add_ships_on_land
        from backend.bot.game.account.store import load_account

        home_moon = load_account().moon(home)
        ships_at = float(getattr(home_moon, "ships_at", 0) or 0) if home_moon is not None else 0.0
        landed_at = float(state.get("landed_at") or 0)
        sent = copy_sent_ships(state.get("sent_ships"))
        if home and sent and (landed_at <= 0 or ships_at + 0.001 < landed_at):
            add_ships_on_land(home, sent)
    except Exception as exc:
        logger.debug("FS: dopisanie floty po powrocie — %s", exc)
    logger.info("Ciągły FS: zawrócony — flota z powrotem na %s", home)
    return _mark_ships_confirmed(state)


def _land_missing_fs_on_dest(state: dict[str, Any], dest_id: str, expo_id: str) -> dict[str, Any]:
    """Lot zniknął z listy, a flota FS stoi już na celu."""
    dest = str(dest_id or "").strip()
    state["phase"] = "landed"
    state["standing_id"] = dest
    state["sent_dest_id"] = dest
    if dest and dest != str(expo_id or ""):
        state["partner_id"] = dest
    state["dest_id"] = next_fs_dest_id(dest, expo_id, str(state.get("partner_id") or ""))
    state["depart_at"] = 0.0
    _stamp_game_landing(state)
    state["eta"] = 0.0
    state["dispatch_idle"] = not bool(settings.dispatch_enabled)
    try:
        from backend.bot.game.account.fleet_stock import add_ships_on_land
        from backend.bot.game.account.store import load_account

        dest_moon = load_account().moon(dest)
        ships_at = float(getattr(dest_moon, "ships_at", 0) or 0) if dest_moon is not None else 0.0
        landed_at = float(state.get("landed_at") or 0)
        sent = copy_sent_ships(state.get("sent_ships"))
        if dest and sent and (landed_at <= 0 or ships_at + 0.001 < landed_at):
            add_ships_on_land(dest, sent)
    except Exception as exc:
        logger.debug("FS: dopisanie floty po lądowaniu — %s", exc)
    logger.info("Ciągły FS: landed na %s", dest)
    return _mark_ships_confirmed(state)


def _fs_ids_on_eventlist(fleets: list[dict[str, Any]] | None) -> set[str]:
    ids: set[str] = set()
    for fleet in _own_stacjonuj_rows(fleets, returning=None):
        fid = str(fleet.get("fleet_id") or "").strip()
        if fid:
            ids.add(fid)
    return ids


def _new_stacjonuj_start_dest(
    fleets: list[dict[str, Any]] | None,
    moons: dict[str, dict[str, Any]],
    *,
    origin_coords: str,
    dest_coords: str,
    before_ids: set[str],
) -> dict[str, Any] | None:
    """Nowy wiersz Stacjonuj start→cel po wysyłce. Kilka równych = bez zgadywania."""
    want_o = _norm_coords(origin_coords)
    want_d = _norm_coords(dest_coords)
    found: list[dict[str, Any]] = []
    for fleet in _own_stacjonuj_moon_rows(fleets, returning=False, moons=moons):
        if _norm_coords(fleet.get("origin_coords")) != want_o:
            continue
        if _norm_coords(fleet.get("dest_coords")) != want_d:
            continue
        fid = str(fleet.get("fleet_id") or "").strip()
        if fid and fid in before_ids:
            continue
        found.append(fleet)
    if not found:
        return None
    if len(found) == 1:
        return found[0]
    return _pick_fallback_fs_row(found, warn=False)


def _wait_for_sent_fs_row(
    page,
    *,
    expo_id: str,
    origin_id: str,
    dest_id: str,
    origin_coords: str,
    dest_coords: str,
    expect_eta: float,
    before_ids: set[str],
) -> tuple[dict[str, Any] | None, dict[str, Any]]:
    """Odświeżaj eventlistę co ~3 s do 30 s, aż pojawi się nowy Stacjonuj."""
    from backend.bot.game.account.store import load_account as _load_acc

    moons_now = _moon_index(_load_acc())
    deadline = time.time() + FS_SEND_LOOKUP_LIMIT_S
    last_flight = None
    last_row: dict[str, Any] = {}
    while True:
        try:
            from backend.bot.game.fleet_watch.watcher import refresh_eventlist_now

            refresh_eventlist_now(page)
        except Exception as exc:
            logger.debug("ciągły FS eventlist: %s", exc)
        live = _live_fleets()
        row = _new_stacjonuj_start_dest(
            live,
            moons_now,
            origin_coords=origin_coords,
            dest_coords=dest_coords,
            before_ids=before_ids,
        )
        if row is not None:
            view = _fs_flight_view(row, moons_now)
            if view is None:
                view = {
                    "origin_id": origin_id,
                    "dest_id": dest_id,
                    "away_id": origin_id,
                    "eta": float(row.get("arrival_time") or 0),
                    "fleet": row,
                    "returning": False,
                    "fleet_id": str(row.get("fleet_id") or ""),
                }
            return view, row
        flight = find_continuous_fs_flight(
            live,
            moons_now,
            expo_id,
            origin_id=origin_id,
            dest_id=dest_id,
            eta=expect_eta,
            warn=False,
        )
        if flight:
            last_flight = flight
            last_row = flight.get("fleet") if isinstance(flight.get("fleet"), dict) else {}
            return flight, last_row
        if time.time() >= deadline:
            break
        human_delay(FS_SEND_LOOKUP_GAP_S, 0.3)
    find_continuous_fs_flight(
        _live_fleets(),
        moons_now,
        expo_id,
        origin_id=origin_id,
        dest_id=dest_id,
        eta=expect_eta,
        warn=True,
    )
    return last_flight, last_row


def _check_recalled_fs(context, state: dict[str, Any], expo_id: str) -> None:
    """Po ETA + margines: confirm celu, potem startu. Przed ETA bez wizyt."""
    global _recall_scan_at, _unidentified_log_at, _recall_next_is_dest

    if not eventlist_read_ok():
        return
    live = _live_fleets()
    moons = _moon_index()
    match = fs_match_from_state(state)
    if find_continuous_fs_flight(live, moons, expo_id, **match):
        return
    if find_continuous_fs_flight(live, moons, expo_id, returning=True, **match):
        return
    if last_fs_lookup_status() == "ambiguous":
        return
    home_id = str(state.get("standing_id") or "").strip()
    dest_id = str(state.get("sent_dest_id") or state.get("dest_id") or "").strip()
    if not home_id:
        return
    now = time.time()
    eta = float(state.get("eta") or 0)
    identified = bool(saved_fs_fleet_id(state))
    if eta <= 0 or now < eta:
        if not identified:
            _set_fs_lookup("unidentified")
            if now - float(_unidentified_log_at or 0) >= 60.0:
                _unidentified_log_at = now
                logger.info("Ciągły FS: w locie (niezidentyfikowany) — czekam do ETA, bez wizyt na księżycach")
        return
    if now < eta + RECALL_AFTER_ETA_S:
        return
    if now - float(_recall_scan_at or 0) < RECALL_SCAN_GAP_S:
        return
    page = find_game_page(context)
    if page is None:
        return
    try:
        url = str(page.url or "")
    except Exception:
        return
    if not is_game_url(url):
        return
    _recall_scan_at = now
    check_dest = bool(_recall_next_is_dest) and bool(dest_id) and dest_id != home_id
    _recall_next_is_dest = not check_dest
    if check_dest:
        logger.info("Ciągły FS: po ETA sprawdzam księżyc celu %s", dest_id)
        if confirm_standing_on_moon(page, dest_id, save_scan=False):
            state["phase"] = "landed"
            state["standing_id"] = dest_id
            _stamp_game_landing(state)
            if _last_confirm_scan:
                _apply_confirm_scan(dest_id, _last_confirm_scan)
            _land_missing_fs_on_dest(state, dest_id, expo_id)
        return
    logger.info("Ciągły FS: po ETA sprawdzam księżyc startu %s", home_id)
    if confirm_standing_on_moon(page, home_id, save_scan=False):
        state["phase"] = "landed"
        state["standing_id"] = home_id
        _stamp_game_landing(state)
        if _last_confirm_scan:
            _apply_confirm_scan(home_id, _last_confirm_scan)
        _land_recalled_fs(state, home_id, expo_id)


def _send_continuous_fs(page, state: dict[str, Any], expo_id: str) -> bool:
    from backend.bot.game.account.store import load_account
    from backend.bot.game.expeditions.ui import refresh_fleet_page, switch_home_planet
    from backend.bot.game.fleet.fuel_wait import (
        copy_fuel_wait,
        fuel_wait_blocks,
        origin_deuterium,
        set_fuel_wait,
    )
    from backend.bot.game.fleet_watch.store import save_fleet_slots

    standing = str(state.get("standing_id") or "")
    dest_id = str(state.get("dest_id") or "")
    moons = _objects_moons()
    origin = _obj_by_id(moons, standing)
    dest = _obj_by_id(moons, dest_id)
    if origin is None or dest is None:
        logger.info("Ciągły FS: brak księżyca startu albo celu")
        return False
    if not route_is_moon_pair(origin, dest, expo_id=expo_id, partner_id=str(state.get("partner_id") or dest_id)):
        logger.info("Ciągły FS: trasa poza parą księżyców — pomijam")
        return False
    # fuel_wait od fali ekspo nie blokuje FS — lot 10% zużywa mniej deuteru.
    wait_row = {}
    try:
        wait_row = copy_fuel_wait(getattr(load_account(), "fuel_wait", None)).get(standing) or {}
    except Exception:
        wait_row = {}
    expo_wait = int(wait_row.get("wave_n") or 0) > 0
    if (not expo_wait) and fuel_wait_blocks(standing, deuterium=origin_deuterium(standing)):
        return False

    switch_home_planet(page, standing)
    human_delay(0.6, 0.2)
    refresh_fleet_page(page)
    scan = scan_fleetdispatch(page)
    save_fleet_slots(
        fleet_max=int(scan.get("maxFleetCount") or 0),
        expedition_max=int(scan.get("maxExpeditionCount") or 0),
    )
    from backend.bot.game.account.fleet_stock import fleet_scan_saved

    if not fleet_scan_saved(scan):
        logger.info("Ciągły FS: nie zapisałem stanu %s — wysyłka wstrzymana", standing)
        return False
    if not fleet_stands_on_moon(scan, standing):
        logger.info("Ciągły FS: przed odlotem flota nie stoi na %s", standing)
        if str(standing or "") == str(expo_id or ""):
            _set_fs_panel_message(FS_EMPTY_FLEET_MSG)
        return False
    stock = _stock_from_body(standing)
    wave_deut, wave_src, wave_ships = resolve_fs_wave_deut(
        load_account(),
        expo_id,
        _expo_slots_max(),
        stock,
    )
    if str(standing or "") != str(expo_id or ""):
        keep = {}
    else:
        keep = wave_ships
    ships = fs_ships_to_send(stock, origin_id=standing, expo_id=expo_id, keep_ships=keep)
    ships = leave_gather_reserve_on_fs(ships, origin_id=standing, expo_id=expo_id)
    if not ships:
        logger.info("Ciągły FS: brak statków do lotu z %s", standing)
        if str(standing or "") == str(expo_id or ""):
            _set_fs_panel_message(FS_EMPTY_FLEET_MSG)
        return False

    keep_d = deut_keep_for_origin(
        standing,
        expo_id,
        wave_deut=wave_deut,
        reason=str(wave_src or "brak danych fali"),
    )
    if str(standing or "") == str(expo_id or ""):
        logger.info(
            "Ciągły FS: fala %s D (%s), zapas %s D",
            wave_deut,
            wave_src,
            keep_d,
        )
    before_ids = _fs_ids_on_eventlist(_live_fleets())
    attempts = fs_send_speed_attempts(state)
    sent_speed = 0
    last_fuel_exc: NoDeuteriumError | None = None
    for index, speed in enumerate(attempts):
        try:
            send_fleet(
                page,
                origin_id=standing,
                ships=ships,
                galaxy=int(dest.get("galaxy") or 0),
                system=int(dest.get("system") or 0),
                position=int(dest.get("position") or 0),
                mission=FS_MISSION,
                target_type=FS_TARGET_MOON,
                speed_percent=int(speed),
                max_cargo_dkm=True,
                deuterium_reserve=keep_d,
                fs_send=True,
            )
            sent_speed = int(speed)
            break
        except NoDeuteriumError as exc:
            last_fuel_exc = exc
            if index == 0 and len(attempts) > 1:
                logger.error(
                    "Ciągły FS: skok 100%% nieudany — brak deuteru (trzeba %s, jest %s). Wysyłam normalny FS 10%%.",
                    fmt_thousands(exc.need or exc.consumption),
                    fmt_thousands(exc.have),
                )
                continue
            set_fuel_wait(
                standing,
                need_deut=int(exc.need or exc.consumption),
                have=int(exc.have or 0),
            )
            logger.info("Ciągły FS: brak deuteru na %s — fuel_wait", standing)
            if fs_speed_once_armed(state):
                clear_fs_speed_once(state)
                _save_state(state)
            return False
        except Exception as exc:
            if index == 0 and len(attempts) > 1:
                logger.error(
                    "Ciągły FS: skok 100%% nieudany — %s. Wysyłam normalny FS 10%%.",
                    exc,
                )
                continue
            raise
    if sent_speed <= 0:
        if last_fuel_exc is not None:
            set_fuel_wait(
                standing,
                need_deut=int(last_fuel_exc.need or last_fuel_exc.consumption),
                have=int(last_fuel_exc.have or 0),
            )
        return False

    try:
        from backend.bot.game.account.fleet_stock import note_own_depart
        from backend.bot.game.fleet.send import last_form_cargo, last_form_fuel

        note_own_depart(
            standing,
            ships,
            cargo=last_form_cargo(),
            fuel=last_form_fuel(),
        )
    except Exception as exc:
        logger.debug("FS: odjęcie floty z obiektu — %s", exc)

    sent_at = time.time()
    expect_eta = expected_fs_arrival(origin, dest, ships, sent_at=sent_at)
    eta = 0.0
    fleet_id = ""
    fleet_row: dict[str, Any] = {}
    origin_coords = _norm_coords(origin.get("coords"))
    dest_coords = _norm_coords(dest.get("coords"))
    try:
        flight, fleet_row = _wait_for_sent_fs_row(
            page,
            expo_id=expo_id,
            origin_id=standing,
            dest_id=dest_id,
            origin_coords=origin_coords,
            dest_coords=dest_coords,
            expect_eta=expect_eta,
            before_ids=before_ids,
        )
        if flight:
            eta = float(flight.get("eta") or 0)
            fleet_row = fleet_row or (
                flight.get("fleet") if isinstance(flight.get("fleet"), dict) else {}
            )
            fleet_id = str((fleet_row or {}).get("fleet_id") or flight.get("fleet_id") or "")
        elif expect_eta > 0:
            eta = expect_eta
            _set_fs_lookup("unidentified")
    except Exception:
        eta = expect_eta if expect_eta > 0 else 0.0
        fleet_id = ""
        fleet_row = {}
        _set_fs_lookup("unidentified")
    try:
        from backend.bot.game.account.hub_resolve import remember_hub_fs

        remember_hub_fs(dest_id, eta if eta > 0 else time.time() + 60.0)
    except Exception:
        pass
    state["phase"] = "flying"
    state["window_open"] = False
    state["dispatch_idle"] = False
    state["depart_at"] = 0.0
    state["dest_id"] = dest_id
    state["sent_dest_id"] = dest_id
    state["eta"] = eta
    state["ships_confirmed"] = False
    state["sent_ships"] = copy_sent_ships(ships)
    state["fleet_id"] = fleet_id
    state["origin_coords"] = origin_coords
    state["dest_coords"] = dest_coords
    state["sent_at"] = sent_at
    from backend.bot.game.fleet.send import last_form_cargo

    form_cargo = last_form_cargo()
    if form_cargo is not None:
        stamp_fs_cargo(state, form_cargo, source="formularz", fleet_id=fleet_id)
    else:
        state["cargo_source"] = ""
        state["cargo_metal"] = 0
        state["cargo_crystal"] = 0
        state["cargo_deuterium"] = 0
        state["cargo_fleet_id"] = fleet_id
        live_cargo = cargo_mkd((fleet_row or {}).get("cargo"))
        if live_cargo["metal"] + live_cargo["crystal"] + live_cargo["deuterium"] > 0:
            stamp_fs_cargo(state, live_cargo, source="eventlista", fleet_id=fleet_id)
    if fleet_id:
        logger.info(
            "Ciągły FS: zapisano lot %s start=%s cel=%s ETA=%s",
            fleet_id,
            origin_coords or standing,
            dest_coords or dest_id,
            int(eta or 0),
        )
    else:
        logger.info("Ciągły FS: w locie (niezidentyfikowany) — czekam do ETA")
        if last_fs_lookup_status() == "ambiguous":
            logger.warning("Ciągły FS: po wysyłce nie da się wskazać id lotu — dosył czeka")
    speed_now = int(sent_speed or fs_speed_percent())
    if fs_speed_once_armed(state) or int(state.get("recover_speed_once") or 0) > 0:
        from backend.bot.game.fleet.send import last_form_fuel

        fuel = last_form_fuel()
        land_clock = fs_hold_clock(eta) if eta else "—"
        if speed_now == 100:
            logger.info(
                "Ciągły FS: wysłany na 100%% lot %s %s → %s, lądowanie %s, deuter %s D. Kolejny FS na 10%%.",
                fleet_id or "—",
                origin.get("name") or standing,
                dest.get("name") or dest_id,
                land_clock,
                fmt_thousands(fuel),
            )
        clear_fs_speed_once(state)
    _save_state(state)
    try:
        from backend.bot.game.expeditions.found import on_fs_depart
        from backend.bot.game.expeditions.need import refresh_expo_need

        on_fs_depart(standing, expo_id, ships)
        refresh_expo_need()
    except Exception as exc:
        logger.debug("ekspo need po odlocie FS — %s", exc)
    logger.notify(
        "Ciągły FS: %s → %s (Stacjonuj %s%%)",
        origin.get("name") or standing,
        dest.get("name") or dest_id,
        speed_now,
        kind="dispatch",
        fields={"Z": str(origin.get("name") or standing), "Na": str(dest.get("name") or dest_id)},
    )
    return True


def _try_confirm_landed(context, state: dict[str, Any]) -> bool:
    """Confirm floty FS. True = już potwierdzone albo właśnie potwierdzone."""
    global _confirm_scan_at
    if str(state.get("phase") or "") != "landed":
        return False
    if bool(state.get("ships_confirmed")):
        return True
    now = time.time()
    if now - float(_confirm_scan_at or 0) < CONFIRM_SCAN_GAP_S:
        return False
    _confirm_scan_at = now
    page = find_game_page(context)
    if page is None:
        return False
    try:
        url = str(page.url or "")
    except Exception:
        return False
    if not is_game_url(url):
        return False
    standing = str(state.get("standing_id") or "")
    _stamp_game_landing(state)
    _save_state(state)
    if confirm_standing_on_moon(page, standing, save_scan=False):
        if _last_confirm_scan:
            _apply_confirm_scan(standing, _last_confirm_scan)
        _mark_ships_confirmed(state)
        return True
    return False


def _fs_start_blocked(account: Any, expo_id: str) -> bool:
    """True gdy ciągły FS nie może ruszyć: brak księżyca ekspo w ustawieniach."""
    expo = str(expo_id or "").strip()
    if not expo:
        moons_ready = bool(_objects_moons()) or bool(getattr(account, "moons", None))
        if not moons_ready:
            _set_fs_panel_message(FS_WAIT_MOONS_MSG)
        else:
            _set_fs_panel_message(FS_NO_EXPO_MOON_MSG)
        return True
    _set_fs_panel_message("")
    return False


def tick_fs_before_actions(context) -> None:
    """W obiegu lądowania: confirm przed ekspo i dosyłem."""
    if not continuous_fs_on():
        return
    if _busy:
        return
    from backend.bot.game.account.store import load_account

    account = load_account()
    expo = expo_moon_id(settings, account)
    if _fs_start_blocked(account, expo):
        return
    moons = _objects_moons()
    if not _obj_by_id(moons, expo):
        if not moons:
            _set_fs_panel_message(FS_WAIT_MOONS_MSG)
        else:
            _set_fs_panel_message(FS_NO_EXPO_MOON_MSG)
        return
    try:
        from backend.bot.game.fleet.fs_lead import tick_fs_lead

        if tick_fs_lead(context):
            return
    except Exception as exc:
        logger.debug("wybór wiodącego FS — %s", exc)
    state = refresh_cycle_from_world(account)
    state = _ensure_partner(state, moons, expo)
    if str(state.get("phase") or "") == "flying":
        _check_recalled_fs(context, state, expo)
        return
    _try_confirm_landed(context, state)


def tick_continuous_fs(context) -> None:
    """Po ekspo i dosyle: gdy okno puste — krótka pauza i kolejny lot FS."""
    global _busy

    if not continuous_fs_on():
        return
    if _busy:
        return

    from backend.bot.game.account.store import load_account

    account = load_account()
    expo = expo_moon_id(settings, account)
    if _fs_start_blocked(account, expo):
        return
    moons = _objects_moons()
    if not _obj_by_id(moons, expo):
        if not moons:
            _set_fs_panel_message(FS_WAIT_MOONS_MSG)
        else:
            _set_fs_panel_message(FS_NO_EXPO_MOON_MSG)
        return

    try:
        from backend.bot.game.fleet.fs_lead import tick_fs_lead

        if tick_fs_lead(context):
            return
    except Exception as exc:
        logger.debug("wybór wiodącego FS — %s", exc)

    state = refresh_cycle_from_world(account)
    state = _ensure_partner(state, moons, expo)
    if str(state.get("phase") or "") == "landed":
        state["dest_id"] = next_fs_dest_id(
            str(state.get("standing_id") or ""),
            expo,
            str(state.get("partner_id") or ""),
        )
        _save_state(state)

    if str(state.get("phase") or "") == "flying":
        _check_recalled_fs(context, state, expo)
        return

    if str(state.get("phase") or "") == "landed" and not bool(state.get("ships_confirmed")):
        _try_confirm_landed(context, state)
        return

    ok, _why = _can_depart(state, expo)
    if not ok:
        if state.get("depart_at"):
            state["depart_at"] = 0.0
            _save_state(state)
        return

    now = time.time()
    depart_at = float(state.get("depart_at") or 0)
    if depart_at <= 0:
        state["depart_at"] = _roll_depart_at(now)
        _save_state(state)
        logger.debug("ciągły FS: odlot za %.1fs", state["depart_at"] - now)
        return
    if now < depart_at:
        return

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = str(page.url or "")
    except Exception:
        return
    if not is_game_url(url):
        return

    _busy = True
    try:
        control.set_state(STATE_RUNNING, "ciągły FS")
        _send_continuous_fs(page, state, expo)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("Ciągły FS: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False


def continuous_fs_busy() -> bool:
    return bool(_busy)
