"""
Odkrycia Form Życia (misja 18): fala z Galaktyki, Pionier na pozycję.

Wysyłka tylko kliknięciem fioletowej ikony. Kursory układów żyją w Account.
"""

from __future__ import annotations

import random
import re
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_shortcut, type_text
from backend.bot.core.control import StopRequested, control
from backend.bot.core.control.flags import STATE_RUNNING
from backend.bot.core.state.settings import as_bool, settings
from backend.bot.game.account.hub_resolve import get_active_hub_id, hub_in_flight
from backend.bot.game.account.model import copy_lf_discovery_state
from backend.bot.game.expeditions.ui import switch_home_planet
from backend.bot.game.nav.left import go_to_galaxy
from backend.bot.game.fleet_watch.store import (
    count_own_fleet_used,
    count_own_mission,
    discovery_slot_limits,
    get_surplus_discovery_slots,
    own_mission_dest_coords,
)
from backend.bot.log import logger

_PATHFINDER = "219"
_MAX_SYSTEMS_PER_TICK = 5
_MAX_SYSTEM = 499
_COOLDOWN_S = 30.0 * 60.0
_WAVE_COOLDOWN_S = 180.0
_CURSOR_TTL_S = 24.0 * 3600.0
_DISCOVER_SEL = (
    'div.planetDiscoverIcons.planetDiscoverDefault '
    'a.planetDiscover[data-ipi-hint="ipiDiscoverLifeform"]'
)
_DISCOVER_SYSTEM_SEL = "#discoverSystemBtn"
_COUNT_RE = re.compile(r"(\d+)\s*/\s*(\d+)")

_busy = False
_next_at = 0.0
_skip_log_at = 0.0


def reset_lf_discovery_runtime() -> None:
    """Testy: wyczyść blokadę ticka."""
    global _busy, _next_at, _skip_log_at
    _busy = False
    _next_at = 0.0
    _skip_log_at = 0.0


def _log_skip(reason: str, *args: object) -> None:
    global _skip_log_at
    now = time.time()
    if now < _skip_log_at:
        return
    _skip_log_at = now + 20.0
    logger.debug("odkrycia FŻ: " + reason, *args)


def _ships_pathfinders(ships: Any) -> int:
    if not isinstance(ships, dict):
        return 0
    return max(0, int(ships.get(_PATHFINDER) or ships.get(219) or 0))


def pathfinders_on(account: Any, object_id: str) -> int:
    """Pioniery na planecie albo księżycu z Account."""
    oid = str(object_id or "").strip()
    if not oid or account is None:
        return 0
    moon = None
    if getattr(account, "moon", None):
        moon = account.moon(oid)
    if moon is None:
        moons = getattr(account, "moons", None) or {}
        moon = moons.get(oid)
    if moon is not None:
        return _ships_pathfinders(getattr(moon, "ships", None))
    planet = None
    if getattr(account, "planet", None):
        planet = account.planet(oid)
    if planet is None:
        planets = getattr(account, "planets", None) or {}
        planet = planets.get(oid)
    if planet is not None:
        return _ships_pathfinders(getattr(planet, "ships", None))
    return 0


def origin_galaxy_system(account: Any, object_id: str) -> tuple[int, int]:
    """Galaktyka i układ obiektu startowego."""
    oid = str(object_id or "").strip()
    if not oid or account is None:
        return 0, 0
    moon = None
    if getattr(account, "moon", None):
        moon = account.moon(oid)
    if moon is None:
        moons = getattr(account, "moons", None) or {}
        moon = moons.get(oid)
    if moon is not None:
        coords = str(getattr(moon, "coords", "") or "").strip().strip("[]").replace(" ", "")
        parts = coords.split(":")
        if len(parts) == 3:
            try:
                return int(parts[0]), int(parts[1])
            except ValueError:
                pass
        parent_id = str(getattr(moon, "parent_planet_id", "") or "").strip()
        if parent_id:
            return origin_galaxy_system(account, parent_id)
        return 0, 0
    planet = None
    if getattr(account, "planet", None):
        planet = account.planet(oid)
    if planet is None:
        planets = getattr(account, "planets", None) or {}
        planet = planets.get(oid)
    if planet is None:
        return 0, 0
    return int(getattr(planet, "galaxy", 0) or 0), int(getattr(planet, "system", 0) or 0)


def origin_label(account: Any, object_id: str) -> str:
    oid = str(object_id or "").strip()
    if not oid or account is None:
        return "—"
    moon = (getattr(account, "moons", None) or {}).get(oid)
    if moon is not None:
        name = str(getattr(moon, "name", "") or oid)
        coords = str(getattr(moon, "coords", "") or "")
        return f"{name} (k) [{coords}]" if coords else f"{name} (k)"
    planet = (getattr(account, "planets", None) or {}).get(oid)
    if planet is not None:
        name = str(getattr(planet, "name", "") or oid)
        g = int(getattr(planet, "galaxy", 0) or 0)
        s = int(getattr(planet, "system", 0) or 0)
        p = int(getattr(planet, "position", 0) or 0)
        if g and s and p:
            return f"{name} [{g}:{s}:{p}]"
        return name
    return oid


def _best_pathfinder_body(account: Any) -> str:
    """Obiekt z największą liczbą Pionierów (> 0). Najpierw księżyce, potem planety."""
    best_id = ""
    best_n = 0
    moons = getattr(account, "moons", None) or {}
    for mid, moon in moons.items():
        n = _ships_pathfinders(getattr(moon, "ships", None))
        if n > best_n:
            best_n = n
            best_id = str(mid)
    planets = getattr(account, "planets", None) or {}
    for pid, planet in planets.items():
        n = _ships_pathfinders(getattr(planet, "ships", None))
        if n > best_n:
            best_n = n
            best_id = str(pid)
    return best_id if best_n > 0 else ""


def resolve_discovery_origin(account: Any, settings_obj: Any) -> str:
    """
    Źródło fali: ręczne planet_id albo auto (hub z Pionierami, potem max).
    Pusty string = nigdzie nie ma Pionierów.
    """
    want = str(getattr(settings_obj, "lf_discovery_origin_id", "auto") or "auto").strip()
    if want and want != "auto":
        return want
    hub_id = ""
    try:
        hub_id = str(get_active_hub_id(account, settings_obj) or "").strip()
    except Exception:
        hub_id = str(getattr(account, "active_hub_id", "") or "").strip()
    if hub_id and not hub_in_flight(account):
        if pathfinders_on(account, hub_id) > 0:
            return hub_id
    return _best_pathfinder_body(account)


def alarm_fs_active() -> bool:
    """Aktywny Alarm FS: atak, plan ucieczki albo trwająca ewakuacja."""
    from backend.bot.game.fleet.continuous_fs import alarm_fs_runtime_on

    if not alarm_fs_runtime_on(settings):
        return False
    try:
        from backend.bot.game.fleet import alarm_fs as alarm_mod

        if bool(getattr(alarm_mod, "_busy", False)):
            return True
        if alarm_mod.attacked_object_ids():
            return True
        if alarm_mod.alarm_fs_plans():
            return True
    except Exception:
        return False
    return False


def init_cursors(state: dict[str, Any], galaxy: int, system: int, now: float) -> dict[str, Any]:
    """Nowe kursory od układu bazy: prawo = S, lewo = max(1, S-1)."""
    out = copy_lf_discovery_state(state)
    s = max(1, min(_MAX_SYSTEM, int(system or 1)))
    out["origin_galaxy"] = int(galaxy or 0)
    out["origin_system"] = s
    out["right_system"] = s
    out["left_system"] = max(1, s - 1)
    out["next_dir"] = "right"
    out["cursors_started_at"] = float(now)
    return out


def reset_cursors_to_base() -> dict[str, Any]:
    """Cofnij kursory na układ aktywnej bazy i zdejmij cooldown fali."""
    from backend.bot.game.account.store import load_account

    account = load_account()
    state = load_state()
    origin_id = resolve_discovery_origin(account, settings)
    if not origin_id:
        origin_id = str(state.get("last_origin_id") or "").strip()
    galaxy, system = origin_galaxy_system(account, origin_id)
    if galaxy <= 0 or system <= 0:
        galaxy = int(state.get("origin_galaxy") or 0)
        system = int(state.get("origin_system") or 0)
    if galaxy <= 0 or system <= 0:
        return {"ok": False, "message": "brak układu bazy", "state": state}

    now = time.time()
    fresh = init_cursors(state, galaxy, system, now)
    fresh["cooldown_until"] = 0.0
    fresh["last_origin_id"] = origin_id
    if str(fresh.get("status") or "") == "czeka_na_powrot":
        fresh["status"] = "ok"
    saved = save_state(fresh)
    logger.info(
        "Odkrycia FŻ: reset kursorów → G%s P%s/L%s",
        galaxy,
        saved.get("right_system"),
        saved.get("left_system"),
    )
    return {"ok": True, "state": saved}


def cursors_need_reset(
    state: dict[str, Any],
    galaxy: int,
    system: int,
    now: float,
) -> bool:
    """Zmiana bazy, 24 h albo oba kursory na granicach 1 / 499."""
    data = copy_lf_discovery_state(state)
    started = float(data.get("cursors_started_at") or 0)
    if started <= 0:
        return True
    if int(data.get("origin_galaxy") or 0) != int(galaxy or 0):
        return True
    if int(data.get("origin_system") or 0) != int(system or 0):
        return True
    if now - started >= _CURSOR_TTL_S:
        return True
    right = int(data.get("right_system") or 0)
    left = int(data.get("left_system") or 0)
    if right >= _MAX_SYSTEM and left <= 1:
        return True
    return False


def clamp_system(value: int) -> int:
    return max(1, min(_MAX_SYSTEM, int(value or 1)))


def step_system(system: int, direction: str) -> int:
    """Następny układ w danym kierunku, bez wyjścia poza 1..499."""
    cur = clamp_system(system)
    if str(direction) == "left":
        return max(1, cur - 1)
    return min(_MAX_SYSTEM, cur + 1)


def cursor_after_wave(system: int, direction: str, remaining_buttons: int) -> int:
    """Zostaw układ, gdy zostały fioletowe ikony; +1 / -1 dopiero gdy czysty."""
    cur = clamp_system(system)
    if int(remaining_buttons or 0) > 0:
        return cur
    return step_system(cur, direction)


def flip_dir(direction: str) -> str:
    return "left" if str(direction) != "left" else "right"


def live_slots_block_send(live_used: int, live_max: int, cap_used: int) -> bool:
    """True gdy Galaktyka pokazuje za dużo zajętych slotów albo brak odczytu."""
    if int(live_used) < 0 or int(live_max) <= 0:
        return True
    return int(live_used) >= int(cap_used)


def live_surplus_slots(live_used: int, cap_used: int) -> int:
    """Wolne sloty na żywo: limit fali minus zajęte z #slotUsed."""
    if int(live_used) < 0:
        return 0
    return max(0, int(cap_used) - int(live_used))


def live_allowed_sends(remaining_to_send: int, live_surplus: int) -> int:
    """Ile lotów wolno jeszcze puścić w tej chwili."""
    return max(0, min(int(remaining_to_send or 0), int(live_surplus or 0)))


def system_has_own_mission_18(galaxy: int, system: int, flying_dests: set[str]) -> bool:
    """Czy na którąś pozycję układu leci już własna misja 18."""
    prefix = f"{int(galaxy)}:{int(system)}:"
    for dest in flying_dests or []:
        text = str(dest or "").replace("[", "").replace("]", "").replace(" ", "")
        if text.startswith(prefix):
            return True
    return False


def should_use_discover_system_btn(
    purple_count: int,
    live_allowed: int,
    system_btn_active: bool,
    own_mission_18_in_system: bool,
) -> bool:
    """1 klik #discoverSystemBtn tylko gdy cały układ mieści się w wolnych slotach."""
    if int(purple_count or 0) <= 0:
        return False
    if int(purple_count) > int(live_allowed or 0):
        return False
    if not system_btn_active:
        return False
    if own_mission_18_in_system:
        return False
    return True


def discover_system_btn_is_active(class_name: str, *, visible: bool, disabled_attr: str | None = None) -> bool:
    """Przycisk układu jest klikalny: widoczny, bez disabled/off."""
    if not visible:
        return False
    if disabled_attr is not None:
        return False
    tokens = str(class_name or "").lower().split()
    if "disabled" in tokens or "off" in tokens:
        return False
    blob = str(class_name or "").lower()
    if "disabled" in blob:
        return False
    return True


def parse_discovery_count(text: str) -> tuple[int, int]:
    """Z napisu 'Odkrycia: 108 / 400' albo tooltipa '(108 / 400)'."""
    match = _COUNT_RE.search(str(text or ""))
    if not match:
        return 0, 0
    return int(match.group(1)), int(match.group(2))


def load_state() -> dict[str, Any]:
    from backend.bot.game.account.store import load_account

    return copy_lf_discovery_state(load_account().lf_discovery_state)


def save_state(patch: dict[str, Any]) -> dict[str, Any]:
    """Dopisz pola do Account.lf_discovery_state i zapisz account.json."""
    from backend.bot.game.account.store import mutate_account

    def _apply(account) -> dict[str, Any]:
        state = copy_lf_discovery_state(account.lf_discovery_state)
        state.update(patch or {})
        account.lf_discovery_state = copy_lf_discovery_state(state)
        return copy_lf_discovery_state(account.lf_discovery_state)

    return mutate_account(_apply, save=True)


def lf_discovery_panel_status() -> dict[str, Any]:
    """Żywy status karty w zakładce Floty."""
    from backend.bot.game.account.store import load_account

    account = load_account()
    state = copy_lf_discovery_state(account.lf_discovery_state)
    origin_id = str(state.get("last_origin_id") or "")
    want = str(getattr(settings, "lf_discovery_origin_id", "auto") or "auto")
    if want and want != "auto":
        origin_id = want
    elif not origin_id:
        origin_id = resolve_discovery_origin(account, settings)
    flying = count_own_mission(18)
    status = str(state.get("status") or "")
    if not as_bool(getattr(settings, "lf_discovery_enabled", False), False):
        status = status or "wyłączone"
    elif flying > 0:
        status = "czeka_na_powrot"
    direction = str(state.get("next_dir") or "right")
    arrow = "◀" if direction == "left" else "▶"
    done = int(state.get("done_count") or 0)
    limit = int(state.get("limit_count") or 0)
    return {
        "enabled": as_bool(getattr(settings, "lf_discovery_enabled", False), False),
        "done_count": done,
        "limit_count": limit,
        "count_label": f"{done} / {limit}" if limit else "—",
        "flying": flying,
        "origin_id": origin_id,
        "origin_label": origin_label(account, origin_id) if origin_id else "—",
        "next_dir": direction,
        "next_arrow": arrow,
        "right_system": int(state.get("right_system") or 0),
        "left_system": int(state.get("left_system") or 0),
        "pathfinders": int(state.get("available_pathfinders") or 0),
        "status": status or "ok",
        "cooldown_until": float(state.get("cooldown_until") or 0),
    }


def tick_lf_discovery(context) -> None:
    """Koniec kolejki floty: fala odkryć, gdy są sloty i Pioniery."""
    global _busy, _next_at

    if not as_bool(getattr(settings, "lf_discovery_enabled", False), False):
        return
    if _busy:
        return
    now = time.time()
    if now < _next_at:
        return

    from backend.bot.game.account.store import load_account

    account = load_account()
    state = copy_lf_discovery_state(account.lf_discovery_state)
    if float(state.get("cooldown_until") or 0) > now:
        _log_skip("cooldown do %s", int(state.get("cooldown_until") or 0))
        return

    if alarm_fs_active():
        save_state({"status": "alarm_fs", "last_run_at": now})
        _log_skip("aktywny alarm FS")
        return

    flying = count_own_mission(18)
    if flying > 0:
        save_state({"status": "czeka_na_powrot", "last_run_at": now})
        _log_skip("fala misji 18 jeszcze w locie (%s)", flying)
        _next_at = now + random.uniform(8.0, 14.0)
        return

    to_send = get_surplus_discovery_slots(account, settings)
    if to_send <= 0:
        save_state({"status": "brak_slotow", "last_run_at": now})
        _log_skip("brak nadwyżki slotów")
        _next_at = now + random.uniform(10.0, 18.0)
        return

    origin_id = resolve_discovery_origin(account, settings)
    if not origin_id:
        save_state(
            {
                "status": "brak_pionierow",
                "available_pathfinders": 0,
                "cooldown_until": now + _COOLDOWN_S,
                "last_run_at": now,
            }
        )
        logger.notify("Odkrycia FŻ: brak Pionierów — pauza 30 min", kind="warn")
        return

    page = find_game_page(context)
    if page is None:
        return
    try:
        url = page.url or ""
    except Exception:
        return
    if not is_game_url(url):
        return

    _busy = True
    try:
        control.set_state(STATE_RUNNING, "odkrycia Form Życia")
        _run_wave(page, account, origin_id, to_send, settings)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    except StopRequested:
        raise
    except Exception as exc:
        logger.error("odkrycia FŻ: %s", exc)
        control.set_state(STATE_RUNNING, "w grze — podgląd flot")
    finally:
        _busy = False
        _next_at = time.time() + random.uniform(6.0, 12.0)


def _run_wave(page, account, origin_id: str, to_send: int, settings) -> None:
    now = time.time()
    galaxy, system = origin_galaxy_system(account, origin_id)
    if galaxy <= 0 or system <= 0:
        logger.info("Odkrycia FŻ: brak koordów źródła %s", origin_id)
        save_state({"status": "brak_zrodla", "last_run_at": now})
        return

    state = load_state()
    if cursors_need_reset(state, galaxy, system, now):
        state = init_cursors(state, galaxy, system, now)
        state["last_origin_id"] = origin_id
        save_state(state)

    switch_home_planet(page, origin_id)
    human_delay(0.8, 0.25)
    header = _open_galaxy_and_read(page)
    done = int(header.get("done") or 0)
    limit = int(header.get("limit") or 0)
    pathfinders = int(header.get("pathfinders") or 0)
    save_state(
        {
            "done_count": done,
            "limit_count": limit,
            "available_pathfinders": pathfinders,
            "last_origin_id": origin_id,
            "origin_galaxy": galaxy,
            "origin_system": system,
            "last_run_at": time.time(),
        }
    )
    if limit > 0 and done >= limit:
        save_state(
            {
                "status": "limit_osiagniety",
                "cooldown_until": time.time() + _COOLDOWN_S,
            }
        )
        logger.info("Odkrycia FŻ: limit %s / %s — pauza 30 min", done, limit)
        return
    if pathfinders < 1:
        pathfinders = pathfinders_on(account, origin_id)
        save_state({"available_pathfinders": pathfinders})
    if pathfinders < 1:
        save_state(
            {
                "status": "brak_pionierow",
                "cooldown_until": time.time() + _COOLDOWN_S,
            }
        )
        logger.notify(
            "Odkrycia FŻ: 0 Pionierów na %s — pauza 30 min",
            origin_id,
            kind="warn",
        )
        return

    state = load_state()
    direction = str(state.get("next_dir") or "right")
    cursor = int(state.get("right_system") or system)
    if direction == "left":
        cursor = int(state.get("left_system") or max(1, system - 1))
    cursor = clamp_system(cursor)

    flying_dests = own_mission_dest_coords(18)
    limits = discovery_slot_limits(account, settings)
    sent = 0
    visited: list[int] = []
    current = cursor

    for step in range(_MAX_SYSTEMS_PER_TICK):
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()
        if alarm_fs_active():
            logger.info("Odkrycia FŻ: przerwane — alarm FS")
            break
        from backend.bot.game.fleet.alarm_fs import poll_alarm_from_page, tick_alarm_fs_on_page

        if poll_alarm_from_page(page):
            logger.info("Odkrycia FŻ: przerwane — alarm FS")
            tick_alarm_fs_on_page(page)
            break

        if not _goto_system(page, galaxy, current, direction, first=(step == 0)):
            logger.debug("odkrycia FŻ: nie wszedłem w układ %s", current)
            break
        visited.append(current)
        header = _read_galaxy_header(page)
        done = int(header.get("done") or done)
        limit = int(header.get("limit") or limit)
        seen_pf = int(header.get("pathfinders") or 0)
        if seen_pf > 0:
            pathfinders = seen_pf
        if limit > 0 and done >= limit:
            break
        if pathfinders < 1:
            break

        live_used, live_max = _read_galaxy_slots(page)
        cap_used = live_max - 1 - int(limits["unsent_expo_slots"]) - int(limits["dispatch_reserve"])
        if live_slots_block_send(live_used, live_max, cap_used):
            logger.info(
                "Odkrycia FŻ: sloty Galaktyki %s/%s (limit %s) — stop",
                live_used,
                live_max,
                cap_used,
            )
            break

        sent_here, exhausted = _send_in_system(
            page,
            galaxy=galaxy,
            system=current,
            want=to_send - sent,
            flying_dests=flying_dests,
            cap_used=cap_used,
        )
        sent += sent_here
        pathfinders = max(0, pathfinders - sent_here)
        if sent >= to_send or pathfinders < 1:
            break
        if not exhausted:
            break
        nxt = step_system(current, direction)
        if nxt == current:
            break
        current = nxt

    last = visited[-1] if visited else cursor
    remaining = 1
    if visited:
        remaining = _count_discover_buttons(page)
    saved = cursor_after_wave(last, direction, remaining)

    state = load_state()
    if direction == "right":
        state["right_system"] = saved
    else:
        state["left_system"] = saved
    if sent > 0:
        try:
            from backend.bot.game.fleet_watch import refresh_eventlist_now

            refresh_eventlist_now(page)
        except Exception as exc:
            logger.debug("odkrycia FŻ eventlista: %s", exc)
        state["next_dir"] = flip_dir(direction)
        state["status"] = "czeka_na_powrot"
        state["cooldown_until"] = time.time() + _WAVE_COOLDOWN_S
        live_used, _live_max = _read_galaxy_slots(page)
        snap_used = count_own_fleet_used()
        if live_used >= 0:
            state["wave_fleet_used"] = max(live_used, snap_used)
        else:
            state["wave_fleet_used"] = snap_used
    elif limit > 0 and done >= limit:
        state["status"] = "limit_osiagniety"
        state["cooldown_until"] = time.time() + _COOLDOWN_S
    elif pathfinders < 1:
        state["status"] = "brak_pionierow"
        state["cooldown_until"] = time.time() + _COOLDOWN_S
    else:
        state["status"] = "ok"
    state["done_count"] = done
    state["limit_count"] = limit
    state["available_pathfinders"] = pathfinders
    state["last_run_at"] = time.time()
    save_state(state)

    if sent:
        arrow = "▶" if direction == "right" else "◀"
        systems_txt = ", ".join(str(s) for s in visited) or "—"
        logger.notify(
            "Odkrycia FŻ: wysłano %s z %s %s układy %s",
            sent,
            origin_label(account, origin_id),
            arrow,
            systems_txt,
            kind="discovery",
            fields={
                "Źródło": origin_label(account, origin_id),
                "Loty": str(sent),
                "Kierunek": arrow,
                "Układy": systems_txt,
                "Licznik": f"{done} / {limit}" if limit else str(done),
            },
        )
    else:
        logger.info(
            "Odkrycia FŻ: 0 lotów z %s, kierunek %s, układy %s",
            origin_label(account, origin_id),
            direction,
            ", ".join(str(s) for s in visited) or "—",
        )


def _open_galaxy_and_read(page) -> dict[str, int]:
    """Wejdź w Galaktykę i złap availablePathfinders z odpowiedzi układu."""
    captured: dict[str, Any] = {"data": None}

    def _on_response(response) -> None:
        try:
            url = str(response.url or "")
        except Exception:
            return
        if "fetchSolarSystemData" not in url:
            return
        try:
            captured["data"] = response.json()
        except Exception:
            pass

    page.on("response", _on_response)
    try:
        if not go_to_galaxy(page):
            logger.debug("odkrycia FŻ: nie otwarto Galaktyki")
        try:
            page.wait_for_selector("#galaxyHeader, #galaxyContent", timeout=12000)
        except Exception:
            pass
        human_delay(0.7, 0.25)
        header = _read_galaxy_header(page)
        payload = captured.get("data")
        if isinstance(payload, dict):
            system = payload.get("system") if isinstance(payload.get("system"), dict) else payload
            if isinstance(system, dict) and "availablePathfinders" in system:
                header["pathfinders"] = max(0, int(system.get("availablePathfinders") or 0))
        if header.get("pathfinders", 0) <= 0:
            header["pathfinders"] = _pathfinders_from_page_fetch(page)
        return header
    finally:
        try:
            page.remove_listener("response", _on_response)
        except Exception:
            pass


def _pathfinders_from_page_fetch(page) -> int:
    """Odczyt availablePathfinders z tego samego AJAX co widok Galaktyki."""
    try:
        data = page.evaluate(
            """async () => {
                const token = (typeof window.token !== 'undefined') ? window.token : '';
                const galaxy = (document.querySelector('#galaxy_input') || {}).value || '1';
                const system = (document.querySelector('#system_input') || {}).value || '1';
                const body = new URLSearchParams();
                body.set('galaxy', String(galaxy));
                body.set('system', String(system));
                body.set('token', String(token));
                const r = await fetch(
                    '/game/index.php?page=ingame&component=galaxy&action=fetchSolarSystemData&asJson=1',
                    {
                        method: 'POST',
                        credentials: 'include',
                        headers: {
                            'Content-Type': 'application/x-www-form-urlencoded; charset=UTF-8',
                            'X-Requested-With': 'XMLHttpRequest',
                        },
                        body: body.toString(),
                    }
                );
                return await r.json();
            }"""
        )
    except Exception:
        return 0
    if not isinstance(data, dict):
        return 0
    system = data.get("system") if isinstance(data.get("system"), dict) else {}
    return max(0, int((system or {}).get("availablePathfinders") or 0))


def _read_galaxy_header(page) -> dict[str, int]:
    done, limit = 0, 0
    try:
        text = page.locator("#galaxyHeaderDiscoveryCount").inner_text(timeout=4000)
        done, limit = parse_discovery_count(text)
    except Exception:
        text = ""
    if limit <= 0:
        try:
            tip = page.locator(_DISCOVER_SEL).first.get_attribute("data-tooltip-title") or ""
            if not tip:
                tip = page.locator(_DISCOVER_SEL).first.get_attribute("title") or ""
            done, limit = parse_discovery_count(tip)
        except Exception:
            pass
    pathfinders = 0
    try:
        pathfinders = max(0, int(page.evaluate("() => window.__ogameLfPathfinders || 0") or 0))
    except Exception:
        pathfinders = 0
    slot_used, slot_max = _read_galaxy_slots(page)
    return {
        "done": done,
        "limit": limit,
        "pathfinders": pathfinders,
        "slot_used": slot_used,
        "slot_max": slot_max,
    }


def _read_galaxy_slots(page) -> tuple[int, int]:
    """Żywe sloty z nagłówka Galaktyki: #slotUsed / #slotValue."""
    used = -1
    maximum = 0
    deadline = time.time() + 4.0
    while time.time() < deadline:
        try:
            used_txt = str(page.locator("#slotUsed").inner_text(timeout=1000) or "")
            max_txt = str(page.locator("#slotValue").inner_text(timeout=1000) or "")
            used_digits = re.sub(r"[^\d]", "", used_txt)
            max_digits = re.sub(r"[^\d]", "", max_txt)
            used = int(used_digits) if used_digits != "" else -1
            maximum = int(max_digits) if max_digits != "" else 0
        except Exception:
            used, maximum = -1, 0
        if used >= 0 and maximum > 0:
            return used, maximum
        time.sleep(0.2)
    return used, maximum


def _current_galaxy_system(page) -> tuple[int, int]:
    try:
        g = int(str(page.locator("#galaxy_input").input_value() or "0").strip() or 0)
    except Exception:
        g = 0
    try:
        s = int(str(page.locator("#system_input").input_value() or "0").strip() or 0)
    except Exception:
        s = 0
    return g, s


def _fill_galaxy_input(page, selector: str, value: str) -> None:
    loc = page.locator(selector).first
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.25, 0.1)
    press_shortcut(page, "Control", "a")
    type_text(page, str(value))
    human_delay(0.3, 0.1)


def _goto_system(page, galaxy: int, system: int, direction: str, *, first: bool) -> bool:
    """Pierwszy układ fali: pole + Start!. Kolejne: zielona strzałka."""
    cur_g, cur_s = _current_galaxy_system(page)
    if first or cur_g != int(galaxy) or (first and cur_s != int(system)):
        if cur_g != int(galaxy):
            _fill_galaxy_input(page, "#galaxy_input", str(int(galaxy)))
        if cur_s != int(system) or cur_g != int(galaxy):
            _fill_galaxy_input(page, "#system_input", str(int(system)))
            start = page.locator("#galaxyHeader .btn_blue").first
            human_click(start, dismiss=False, scroll=True)
            human_delay(1.1, 0.35)
        return _wait_system(page, system)
    if cur_s == int(system):
        return _wait_rows(page)
    arrow_sel = (
        "#galaxyHeader span.galaxy_icons.prev.ipiHintable"
        if direction == "left"
        else "#galaxyHeader span.galaxy_icons.next.ipiHintable"
    )
    arrow = page.locator(arrow_sel).first
    human_click(arrow, dismiss=False, scroll=True)
    human_delay(1.0, 0.3)
    return _wait_system(page, system)


def _wait_system(page, system: int) -> bool:
    deadline = time.time() + 10.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        _g, cur = _current_galaxy_system(page)
        if cur == int(system) and _wait_rows(page, timeout_s=1.5):
            return True
        time.sleep(0.2)
    return False


def _wait_rows(page, timeout_s: float = 8.0) -> bool:
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            if page.locator("#galaxyRow1, #galaxyContent .galaxyRow").count() > 0:
                return True
        except Exception:
            pass
        time.sleep(0.2)
    return False


def _send_in_system(
    page,
    *,
    galaxy: int,
    system: int,
    want: int,
    flying_dests: set[str],
    cap_used: int,
) -> tuple[int, bool]:
    """Kliknij cały układ albo pojedyncze ikony. Zwraca (wysłane, czy układ wyczerpany)."""
    sent = 0
    skipped_flying = False
    while sent < want:
        control.raise_if_hard_stop()
        control.raise_if_soft_stop()
        live_used, live_max = _read_galaxy_slots(page)
        if live_slots_block_send(live_used, live_max, cap_used):
            logger.info(
                "Odkrycia FŻ: przed klikiem sloty %s/%s (limit %s) — stop",
                live_used,
                live_max,
                cap_used,
            )
            return sent, False
        remaining = want - sent
        live_allowed = live_allowed_sends(
            remaining,
            live_surplus_slots(live_used, cap_used),
        )
        if live_allowed <= 0:
            return sent, False
        targets, skipped_here = _active_discover_targets(page, galaxy, system, flying_dests)
        if skipped_here:
            skipped_flying = True
        purple_count = len(targets)
        if purple_count <= 0:
            exhausted = not skipped_flying
            return sent, exhausted
        own_in_system = skipped_here or system_has_own_mission_18(galaxy, system, flying_dests)
        btn_active = _discover_system_btn_ready(page)
        if should_use_discover_system_btn(
            purple_count,
            live_allowed,
            btn_active,
            own_in_system,
        ):
            sent_now = _click_discover_system(
                page,
                galaxy=galaxy,
                system=system,
                targets=targets,
                flying_dests=flying_dests,
                live_used_before=live_used,
            )
            if sent_now <= 0:
                return sent, False
            sent += sent_now
            header = _read_galaxy_header(page)
            done = int(header.get("done") or 0)
            limit = int(header.get("limit") or 0)
            leftover = _count_discover_buttons(page)
            if limit > 0 and done >= limit:
                return sent, leftover <= 0
            return sent, leftover <= 0
        target, _target_pos, dest = targets[0]
        try:
            human_click(target, dismiss=False, scroll=True)
        except Exception as exc:
            logger.debug("odkrycia FŻ klik: %s", exc)
            return sent, False
        human_delay(0.45, 0.15)
        if not _confirm_discovery_if_needed(page):
            logger.debug("odkrycia FŻ: brak potwierdzenia wysyłki")
            return sent, False
        if dest:
            flying_dests.add(dest)
        sent += 1
        lo, hi = 0.4, 1.0
        deadline = time.time() + random.uniform(lo, hi)
        while time.time() < deadline:
            control.raise_if_hard_stop()
            time.sleep(0.15)
        header = _read_galaxy_header(page)
        done = int(header.get("done") or 0)
        limit = int(header.get("limit") or 0)
        if limit > 0 and done >= limit:
            leftover = _count_discover_buttons(page)
            return sent, leftover <= 0
    leftover = _count_discover_buttons(page)
    return sent, leftover <= 0


def _active_discover_targets(
    page,
    galaxy: int,
    system: int,
    flying_dests: set[str],
) -> tuple[list[tuple[Any, int, str]], bool]:
    """Aktywne fioletowe ikony w układzie, bez pozycji z własną misją 18."""
    buttons = page.locator(_DISCOVER_SEL)
    try:
        total = buttons.count()
    except Exception:
        total = 0
    targets: list[tuple[Any, int, str]] = []
    skipped_flying = False
    for i in range(total):
        btn = buttons.nth(i)
        pos = _button_position(btn)
        dest = f"{int(galaxy)}:{int(system)}:{int(pos)}" if pos else ""
        if dest and dest in flying_dests:
            skipped_flying = True
            continue
        targets.append((btn, pos, dest))
    return targets, skipped_flying


def _discover_system_btn_ready(page) -> bool:
    """Czy na stronie widać aktywny #discoverSystemBtn."""
    loc = page.locator(_DISCOVER_SYSTEM_SEL)
    try:
        if loc.count() <= 0:
            return False
        btn = loc.first
        visible = bool(btn.is_visible())
        cls = str(btn.get_attribute("class") or "")
        disabled_attr = btn.get_attribute("disabled")
        aria = str(btn.get_attribute("aria-disabled") or "").strip().lower()
        if aria in ("true", "1"):
            return False
        return discover_system_btn_is_active(cls, visible=visible, disabled_attr=disabled_attr)
    except Exception:
        return False


def _click_discover_system(
    page,
    *,
    galaxy: int,
    system: int,
    targets: list[tuple[Any, int, str]],
    flying_dests: set[str],
    live_used_before: int,
) -> int:
    """Jeden klik #discoverSystemBtn = cały układ. Zwraca liczbę zaliczonych lotów."""
    btn = page.locator(_DISCOVER_SYSTEM_SEL).first
    try:
        human_click(btn, dismiss=False, scroll=True)
    except Exception as exc:
        logger.debug("odkrycia FŻ układ: %s", exc)
        return 0
    human_delay(0.55, 0.2)
    if not _confirm_discovery_if_needed(page):
        logger.debug("odkrycia FŻ: brak potwierdzenia wysyłki układu")
        return 0
    purple_count = len(targets)
    after_used = live_used_before
    deadline = time.time() + 3.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        used, _maximum = _read_galaxy_slots(page)
        if used >= 0:
            after_used = used
            if live_used_before >= 0 and used > live_used_before:
                break
        time.sleep(0.2)
    sent_now = purple_count
    if live_used_before >= 0 and after_used > live_used_before:
        sent_now = after_used - live_used_before
    elif _count_discover_buttons(page) >= purple_count:
        logger.debug("odkrycia FŻ: #discoverSystemBtn nie ruszył slotów")
        return 0
    for _btn, pos, dest in targets:
        if dest:
            flying_dests.add(dest)
        elif pos:
            flying_dests.add(f"{int(galaxy)}:{int(system)}:{int(pos)}")
    logger.info(
        "Odkrycia FŻ: 1 klik układu %s:%s — %s lotów",
        galaxy,
        system,
        sent_now,
    )
    return max(0, int(sent_now))


def _count_discover_buttons(page) -> int:
    """Ile aktywnych fioletowych ikon odkryć jest jeszcze w układzie."""
    try:
        return int(page.locator(_DISCOVER_SEL).count() or 0)
    except Exception:
        return 1


def _button_position(btn) -> int:
    try:
        cls = str(btn.get_attribute("class") or "")
    except Exception:
        return 0
    match = re.search(r"position(\d+)", cls)
    if not match:
        return 0
    return int(match.group(1))


def _confirm_discovery_if_needed(page) -> bool:
    """Gdy gra pyta o koszt — klik Tak. Potem czekaj aż okienko zniknie."""
    deadline = time.time() + 6.0
    clicked_yes = False
    while time.time() < deadline:
        control.raise_if_hard_stop()
        box = page.locator("#errorBoxDecision")
        try:
            visible = box.count() > 0 and box.first.is_visible()
        except Exception:
            visible = False
        if visible and not clicked_yes:
            yes = page.locator("#errorBoxDecision .yes").first
            human_click(yes, dismiss=False, scroll=False)
            human_delay(0.7, 0.2)
            clicked_yes = True
            continue
        if clicked_yes and not visible:
            return True
        time.sleep(0.15)
    return True
