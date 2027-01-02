"""Wysyłka floty: scan JS/DOM + klik fleet1 → fleet2 → Wyślij."""

from __future__ import annotations

import random
import re
import time
from typing import Any

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.browser.input.keyboard import press_key, press_shortcut, type_text
from backend.bot.core.control import control
from backend.bot.game.expeditions.compose import SHIP_META
from backend.bot.log import logger

_RES = ("metal", "crystal", "deuterium")
_MT = 202
_DT = 203

_LAST_FORM_CARGO: dict[str, int] | None = None
_LAST_FORM_FUEL: int = 0

_SCAN_EMPTY: dict[str, Any] = {
    "shipsOnPlanet": [],
    "shipsData": {},
    "currentPlanet": None,
    "originPlanetId": "",
    "planets": [],
    "expeditionCount": 0,
    "maxExpeditionCount": 0,
    "fleetCount": 0,
    "maxFleetCount": 0,
    "maxSystem": 499,
    "maxGalaxy": 9,
    "donutGalaxy": False,
    "donutSystem": False,
    "speedPeaceful": 1,
    "metalOnPlanet": 0,
    "crystalOnPlanet": 0,
    "deuteriumOnPlanet": 0,
    "slbox": [],
    "events": [],
    "maxresources": 0,
    "storage": 0,
    "duration": "",
    "consumption": 0,
    "consumptionText": "",
    "consumptionOvermark": False,
    "sendFleetOff": False,
    "playerClassId": 0,
    "playerClassName": "",
}


class NoDeuteriumError(RuntimeError):
    """Brak deuteru na lot — nie klikać #sendFleet w kółko."""

    def __init__(self, *, consumption: int, have: int, need: int) -> None:
        self.consumption = max(0, int(consumption or 0))
        self.have = max(0, int(have or 0))
        self.need = max(0, int(need or 0))
        super().__init__("no_deuterium")


def parse_consumption_text(text: Any) -> int:
    """`38.934` (kropka tysięcy) → 38934."""
    raw = str(text or "").replace("\u00a0", "").replace(" ", "")
    match = re.search(r"(\d[\d.]*)", raw)
    if not match:
        return 0
    digits = match.group(1).replace(".", "")
    try:
        return max(0, int(digits))
    except (TypeError, ValueError):
        return 0


def consumption_has_overmark(class_name: Any = "", html: Any = "") -> bool:
    blob = f"{class_name or ''} {html or ''}".lower()
    return "overmark" in blob


def fuel_shortage(
    *,
    consumption: int,
    have: int,
    overmark: bool = False,
    send_off: bool = False,
    need: int | None = None,
) -> bool:
    del send_off
    want = int(need) if need is not None else max(0, int(consumption or 0))
    if overmark:
        return True
    if want > 0 and int(have or 0) < want:
        return True
    return False


def _eval_fleetdispatch(page) -> dict[str, Any]:
    """Sam odczyt JS/DOM. Zapis na obiekt robi scan_fleetdispatch."""
    raw = page.evaluate(
        """() => {
            const num = (v) => {
                const n = Number(v);
                return Number.isFinite(n) ? n : 0;
            };
            const parseAmt = (sel) => {
                const el = document.querySelector(sel);
                if (!el) return 0;
                const raw = el.getAttribute('data-raw');
                const src = (raw != null && raw !== '') ? raw : (el.textContent || '');
                const t = String(src).replace(/\\s/g, '').replace(/\\./g, '').replace(',', '.');
                const v = Number(t);
                return Number.isFinite(v) ? Math.floor(v) : 0;
            };
            const fuelEl = document.querySelector('#consumption');
            const parseFuel = () => {
                if (!fuelEl) return 0;
                const t = String(fuelEl.textContent || '').replace(/\\s/g, '');
                const m = t.match(/(\\d[\\d.]*)/);
                if (!m) return 0;
                const v = Number(String(m[1]).replace(/\\./g, ''));
                return Number.isFinite(v) ? Math.floor(v) : 0;
            };
            const fuelOvermark = !!(
                fuelEl && (
                    fuelEl.classList.contains('overmark')
                    || fuelEl.querySelector('.overmark')
                )
            );
            const sendBtn = document.querySelector('#sendFleet');
            const sendOff = !sendBtn || String(sendBtn.className || '').split(/\\s+/).includes('off');
            const meta = (name) => {
                const el = document.querySelector('head meta[name=\"' + name + '\"]');
                return el ? String(el.getAttribute('content') || '').trim() : '';
            };
            const ships = (typeof shipsOnPlanet !== 'undefined' && Array.isArray(shipsOnPlanet))
                ? shipsOnPlanet : [];
            const data = (typeof shipsData !== 'undefined' && shipsData) ? shipsData : {};
            const cur = (typeof currentPlanet !== 'undefined' && currentPlanet)
                ? currentPlanet : null;
            const own = (typeof planets !== 'undefined' && Array.isArray(planets))
                ? planets : [];
            const slbox = [];
            document.querySelectorAll('#slbox option').forEach((opt) => {
                const val = String(opt.value || '').trim();
                if (!val || val === '-') return;
                const parts = val.split('#');
                if (parts.length < 4) return;
                slbox.push({
                    value: val,
                    galaxy: num(parts[0]),
                    system: num(parts[1]),
                    position: num(parts[2]),
                    type: num(parts[3]),
                    name: parts.slice(4).join('#'),
                });
            });
            const events = [];
            document.querySelectorAll('#eventContent tr.eventFleet, tr.eventFleet').forEach((tr) => {
                const originA = tr.querySelector('.coordsOrigin a');
                const destA = tr.querySelector('.destCoords a');
                events.push({
                    mission_type: num(tr.getAttribute('data-mission-type')),
                    return_flight: String(tr.getAttribute('data-return-flight') || '').toLowerCase() === 'true',
                    arrival_time: num(tr.getAttribute('data-arrival-time')),
                    origin_coords: originA ? String(originA.textContent || '').trim() : '',
                    dest_coords: destA ? String(destA.textContent || '').trim() : '',
                });
            });
            return {
                shipsOnPlanet: ships,
                shipsData: data,
                currentPlanet: cur,
                originPlanetId: meta('ogame-planet-id'),
                playerClassId: num(
                    meta('ogame-character-class-id')
                    || meta('ogame-player-class')
                    || (typeof playerClass !== 'undefined' ? playerClass : 0)
                ),
                playerClassName: (() => {
                    const root = document.querySelector('#characterclass, #characterClass');
                    const blob = (
                        (root ? (root.className + ' ' + root.innerHTML) : '')
                        + ' ' + (document.body ? document.body.className : '')
                    ).toLowerCase();
                    if (blob.includes('discoverer') || blob.includes('explorer')) return 'discoverer';
                    if (blob.includes('collector')) return 'collector';
                    if (blob.includes('general')) return 'general';
                    return '';
                })(),
                planets: own,
                expeditionCount: typeof expeditionCount !== 'undefined' ? expeditionCount : 0,
                maxExpeditionCount: typeof maxExpeditionCount !== 'undefined' ? maxExpeditionCount : 0,
                fleetCount: typeof fleetCount !== 'undefined' ? fleetCount : 0,
                maxFleetCount: typeof maxFleetCount !== 'undefined' ? maxFleetCount : 0,
                maxSystem: typeof MAX_SYSTEM !== 'undefined' ? MAX_SYSTEM : 499,
                maxGalaxy: typeof MAX_GALAXY !== 'undefined' ? MAX_GALAXY : 9,
                donutGalaxy: typeof DONUT_GALAXY !== 'undefined' ? !!DONUT_GALAXY : false,
                donutSystem: typeof DONUT_SYSTEM !== 'undefined' ? !!DONUT_SYSTEM : false,
                speedPeaceful: typeof SPEEDFAKTOR_FLEET_PEACEFUL !== 'undefined'
                    ? SPEEDFAKTOR_FLEET_PEACEFUL : 1,
                metalOnPlanet: typeof metalOnPlanet !== 'undefined' ? metalOnPlanet : 0,
                crystalOnPlanet: typeof crystalOnPlanet !== 'undefined' ? crystalOnPlanet : 0,
                deuteriumOnPlanet: typeof deuteriumOnPlanet !== 'undefined' ? deuteriumOnPlanet : 0,
                slbox: slbox,
                events: events,
                maxresources: parseAmt('#maxresources'),
                storage: parseAmt('#storage'),
                duration: (document.querySelector('#duration') || {}).textContent || '',
                consumption: parseFuel(),
                consumptionText: fuelEl ? String(fuelEl.textContent || '') : '',
                consumptionOvermark: fuelOvermark,
                sendFleetOff: sendOff,
            };
        }"""
    )
    if not isinstance(raw, dict):
        return dict(_SCAN_EMPTY)
    out = dict(_SCAN_EMPTY)
    out.update(raw)
    return out


def scan_fleetdispatch(page) -> dict[str, Any]:
    """Odczyt Floty, ewentualny ponowny odczyt przy pustym skanie, zapis na obiekt."""
    from backend.bot.game.account.fleet_stock import (
        note_save_failed,
        save_body_fleet,
        scan_looks_empty_vs_object,
    )

    out = _eval_fleetdispatch(page)
    if scan_looks_empty_vs_object(out):
        logger.info(
            "Flota: pusty skan przy dużej flocie na %s — ponawiam odczyt",
            out.get("originPlanetId") or "?",
        )
        human_delay(0.8, 0.2)
        out = _eval_fleetdispatch(page)
    origin = str(out.get("originPlanetId") or "").strip()
    out["scanned_at"] = time.time()
    if not origin:
        out["_save_ok"] = False
        return out
    try:
        ok = save_body_fleet(out, source="flota")
    except Exception as exc:
        logger.error("zapis stanu Floty %s: %s", origin, exc)
        note_save_failed(origin)
        out["_save_ok"] = False
        return out
    if not ok:
        note_save_failed(origin)
        out["_save_ok"] = False
        return out
    out["_save_ok"] = True
    return out


def pack_transports(
    need: dict[str, int],
    ships_on_planet: list | None,
    ships_data: dict | None,
) -> dict[int, int]:
    """DT potem MT. Pusty dict gdy ładownia nie uniesie całej paczki — bez części."""
    total = 0
    for key in _RES:
        total += max(0, int((need or {}).get(key) or 0))
    if total <= 0:
        return {}
    stock = _stock_by_id(ships_on_planet)
    cargo = ships_data if isinstance(ships_data, dict) else {}
    left = total
    picked: dict[int, int] = {}
    for sid in (_DT, _MT):
        have = int(stock.get(sid) or 0)
        cap = _ship_cargo(cargo, sid)
        if have <= 0 or cap <= 0:
            continue
        n = min(have, (left + cap - 1) // cap)
        if n <= 0:
            continue
        picked[sid] = n
        left -= n * cap
        if left <= 0:
            return picked
    return {}


def send_fleet(
    page,
    *,
    origin_id: str | None,
    ships: dict[int, int],
    galaxy: int,
    system: int,
    position: int,
    mission: int,
    target_type: int = 1,
    speed_percent: int = 100,
    cargo: dict[str, int] | None = None,
    expedition_hours: int | None = None,
    max_cargo_dkm: bool = False,
    send_all_ships: bool = False,
    wave_count: int = 0,
    deuterium_reserve: int = 0,
    fs_send: bool = False,
) -> None:
    """Jedna flota. Po Wyślij gra wraca na fleet1."""
    from backend.bot.game.expeditions.ui import open_fleet_page, switch_home_planet
    from backend.bot.game.fleet.continuous_fs import non_fs_take_blocked

    oid = str(origin_id or "").strip()
    blocked, why = non_fs_take_blocked(
        oid,
        ships,
        send_all=bool(send_all_ships),
        fs_send=bool(fs_send),
    )
    if blocked:
        raise RuntimeError(why or "fs_hold_50")
    if oid:
        switch_home_planet(page, oid)
        human_delay(0.6, 0.2)

    _ensure_fleet1(page, open_fleet_page)
    _reset_fleet_form(page)

    if send_all_ships:
        _click_send_all(page)
        if _continue_to_fleet2_off(page):
            raise RuntimeError("brak_statkow")
    else:
        fill_ships(page, ships)
        human_delay(0.6, 0.2)
    click_continue_to_fleet2(page)

    ensure_mission(page, int(mission))
    set_speed_percent(page, speed_percent)
    if expedition_hours is not None:
        set_expedition_hours(page, expedition_hours)

    # Jeden odczyt fleet2: cel, ładunek i paliwo z tej samej strony.
    scan = scan_fleetdispatch(page)

    if not _pick_slbox(page, galaxy, system, position, target_type, scan=scan):
        set_target_coords(page, galaxy, system, position)
        set_target_type(page, target_type)
    else:
        human_delay(0.8, 0.25)

    if max_cargo_dkm:
        fill_max_cargo_dkm(page, deuterium_reserve=deuterium_reserve, scan=scan)
    elif cargo:
        _fill_cargo(page, cargo, scan=scan)
    status = read_fuel_status(page, scan=scan)
    if int(mission) == 15:
        try:
            from backend.bot.game.fleet.fuel_wait import remember_expo_consumption

            remember_expo_consumption(
                str(status.get("origin_id") or origin_id or ""),
                int(status.get("consumption") or 0),
            )
        except Exception:
            pass
    _raise_if_no_deuterium(page, wave_count=wave_count, scan=scan)
    remember_form_cargo(read_form_cargo(page))
    remember_form_fuel(int(status.get("consumption") or 0))
    click_send_fleet(page, scan=scan)
    _wait_fleet1(page)


def _reset_fleet_form(page) -> None:
    """Wyczyść fleet1 przez #resetall (retry i start wysyłki)."""
    reset = page.locator("a#resetall")
    if reset.count() == 0:
        reset = page.locator("#resetall")
    if reset.count() and reset.first.is_visible():
        human_click(reset.first, dismiss=False, scroll=True)
        human_delay(0.45, 0.15)


def _click_send_all(page) -> None:
    """Klik „Wybierz wszystkie statki” zamiast wpisywania każdego typu."""
    loc = page.locator("a#sendall")
    if loc.count() == 0:
        loc = page.locator("#sendall")
    if loc.count() == 0 or not loc.first.is_visible():
        raise RuntimeError("brak #sendall")
    human_click(loc.first, dismiss=False, scroll=True)
    human_delay(0.6, 0.2)
    deadline = time.time() + 8.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        if not _continue_to_fleet2_off(page):
            return
        time.sleep(0.2)


def _continue_to_fleet2_off(page) -> bool:
    """True gdy Dalej nadal ma klasę off (brak wybranych statków)."""
    btn = page.locator("#continueToFleet2")
    if btn.count() == 0:
        return True
    cls = btn.first.get_attribute("class") or ""
    return "off" in cls.split()


def fill_ships(page, composition: dict[int, int]) -> None:
    """Wpisz ilości na fleet1. Tab = blur, żeby gra zaliczyła jeden typ statku."""
    filled = False
    for ship_id, amount in composition.items():
        meta = SHIP_META.get(int(ship_id))
        if not meta or amount <= 0:
            continue
        name = meta["input"]
        sel = f"#shipsChosen input[name='{name}'], input[name='{name}']"
        _fill_input(page, sel, str(int(amount)))
        filled = True
    if filled:
        press_key(page, "Tab")
        human_delay(0.45, 0.15)


def click_continue_to_fleet2(page) -> None:
    """Klik Dalej dopiero gdy przycisk ma .on (wpis statków zatwierdzony)."""
    deadline = time.time() + 8.0
    btn = page.locator("#continueToFleet2.on")
    while time.time() < deadline:
        control.raise_if_hard_stop()
        if btn.count() and btn.first.is_visible():
            break
        time.sleep(0.2)
    else:
        raise RuntimeError("#continueToFleet2 nie jest aktywny (statki?)")
    human_click(btn.first, dismiss=False, scroll=True)
    human_delay(1.2, 0.4)
    page.wait_for_selector("#fleet2:visible", timeout=12000)


def set_target_coords(page, galaxy: int, system: int, position: int = 16) -> None:
    """Wpisz tylko te pola G/S/pos, które nie mają już dobrej wartości."""
    want = {
        "#galaxy": str(int(galaxy)),
        "#system": str(int(system)),
        "#position": str(int(position)),
    }
    changed = False
    for sel, value in want.items():
        current = _input_value(page, sel)
        if current == value:
            continue
        _fill_input(page, sel, value)
        changed = True
    if changed:
        human_delay(1.0, 0.35)
    else:
        human_delay(0.35, 0.12)


def set_target_type(page, target_type: int) -> None:
    """Planeta / księżyc / pole zniszczeń na celu."""
    kind = int(target_type or 1)
    if kind == 3:
        sel, on_cls = "#mbutton", "moon_selected"
    elif kind == 2:
        sel, on_cls = "#dbutton", "debris_selected"
    else:
        sel, on_cls = "#pbutton", "planet_selected"
    loc = page.locator(sel)
    if loc.count() == 0:
        return
    cls = loc.first.get_attribute("class") or ""
    if on_cls in cls:
        return
    human_click(loc.first, dismiss=False, scroll=True)
    human_delay(0.8, 0.25)


def ensure_mission(page, mission: int) -> None:
    """Czekaj aż misja jest dostępna (AJAX checkTarget), potem klik gdy nie selected."""
    mid = int(mission)
    deadline = time.time() + 12.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        btn = page.locator(f"#button{mid}")
        if btn.count() and "on" in (btn.first.get_attribute("class") or ""):
            break
        time.sleep(0.25)
    else:
        raise RuntimeError(f"misja {mid} niedostępna (#button{mid})")

    link = page.locator(f"#missionButton{mid}").first
    cls = link.get_attribute("class") or ""
    if "selected" not in cls:
        human_click(link, dismiss=False, scroll=True)
        human_delay(0.7, 0.25)


def ensure_mission_expedition(page) -> None:
    """Upewnij się, że misja 15 jest selected."""
    ensure_mission(page, 15)


def set_speed_percent(page, percent: int) -> None:
    """Klik paska prędkości (10…100 → data-step 1…10)."""
    pct = max(10, min(100, (int(percent) // 10) * 10))
    step = pct // 10
    current = page.evaluate(
        """() => {
            const el = document.querySelector('#speedPercentage');
            if (!el) return null;
            const v = el.getAttribute('value');
            return v == null ? null : Number(v);
        }"""
    )
    if current is not None and int(current) == step:
        return
    loc = page.locator(f"#speedPercentage .step[data-step='{step}']").first
    if loc.count() == 0:
        logger.debug("flota: brak stepu prędkości %s", step)
        return
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.55, 0.2)


def set_expedition_hours(page, hours: int) -> None:
    """Dropdown długości ekspo (1–4 h) — custom OGame dropdown."""
    h = max(1, min(4, int(hours)))
    page.evaluate(
        """(hours) => {
            const sel = document.querySelector('#expeditiontime');
            if (sel) {
                sel.value = String(hours);
                sel.dispatchEvent(new Event('change', {bubbles: true}));
            }
        }""",
        h,
    )
    drop = page.locator(
        "#expeditiontimeline .dropdown.currentlySelected a, "
        "#expeditiontimeline span.dropdown.currentlySelected"
    ).first
    if drop.count() == 0:
        human_delay(0.3, 0.1)
        return
    current_txt = (drop.inner_text() or "").strip()
    if current_txt == str(h):
        return
    human_click(drop, dismiss=False, scroll=True)
    human_delay(0.45, 0.15)
    opt = page.locator(
        f".dropdownList a[data-value='{h}'], "
        f"ul.dropdownList a[data-value='{h}'], "
        f"a[rel][data-value='{h}']"
    ).first
    if opt.count() == 0:
        opt = page.locator(f"a[data-value='{h}']").filter(has_text=str(h)).first
    if opt.count() == 0:
        logger.debug("flota: nie znalazłem opcji długości %sh", h)
        return
    human_click(opt, dismiss=False, scroll=False)
    human_delay(0.5, 0.18)


def read_fuel_status(page, scan: dict[str, Any] | None = None) -> dict[str, Any]:
    """Odczyt #consumption, .overmark, #sendFleet.off i deuteru z obiektu po zapisie."""
    from backend.bot.game.account.fleet_stock import fleet_scan_saved, resources_on_body

    if scan is None:
        scan = scan_fleetdispatch(page)
    text = str(scan.get("consumptionText") or "")
    consumption = int(scan.get("consumption") or 0)
    if consumption <= 0 and text:
        consumption = parse_consumption_text(text)
    origin = str(scan.get("originPlanetId") or "")
    have = 0
    if fleet_scan_saved(scan) and origin:
        have = int(resources_on_body(origin).get("deuterium") or 0)
    return {
        "consumption": consumption,
        "have": have,
        "overmark": bool(scan.get("consumptionOvermark"))
        or consumption_has_overmark(html=text),
        "send_off": bool(scan.get("sendFleetOff")),
        "origin_id": origin,
        "save_ok": fleet_scan_saved(scan),
    }


def _raise_if_no_deuterium(
    page,
    *,
    wave_count: int = 0,
    scan: dict[str, Any] | None = None,
) -> None:
    status = read_fuel_status(page, scan=scan)
    if not bool(status.get("save_ok", True)):
        raise RuntimeError("nie zapisałem stanu, wysyłka wstrzymana")
    consumption = int(status.get("consumption") or 0)
    have = int(status.get("have") or 0)
    n = max(0, int(wave_count or 0))
    need = n * consumption if n > 1 and consumption > 0 else consumption
    if fuel_shortage(
        consumption=consumption,
        have=have,
        overmark=bool(status.get("overmark")),
        send_off=bool(status.get("send_off")),
        need=need if need > 0 else None,
    ):
        raise NoDeuteriumError(consumption=consumption, have=have, need=max(need, consumption))
    if bool(status.get("send_off")):
        raise RuntimeError("#sendFleet nie jest aktywny")


def click_send_fleet(page, scan: dict[str, Any] | None = None) -> None:
    _raise_if_no_deuterium(page, scan=scan)
    btn = page.locator("#sendFleet.on, #sendFleet").first
    cls = btn.get_attribute("class") or ""
    if "on" not in cls.split():
        raise RuntimeError("#sendFleet nie jest aktywny")
    human_click(btn, dismiss=False, scroll=True)
    human_delay(1.5, 0.5)


def _ensure_fleet1(page, open_fleet_page) -> None:
    fleet1 = page.locator("#fleet1")
    if fleet1.count() and fleet1.first.is_visible():
        return
    back = page.locator("#backToFleet1")
    if back.count() and back.first.is_visible():
        human_click(back.first, dismiss=False, scroll=True)
        human_delay(1.0, 0.35)
        return
    open_fleet_page(page)


def _wait_fleet1(page) -> None:
    try:
        page.wait_for_selector("#fleet1", timeout=15000)
    except Exception:
        pass
    human_delay(0.6, 0.2)


def _pick_slbox(
    page,
    galaxy: int,
    system: int,
    position: int,
    target_type: int,
    scan: dict[str, Any] | None = None,
) -> bool:
    """Własna planeta/księżyc z Pomocnych linków. False = wpis ręczny."""
    prefix = f"{int(galaxy)}#{int(system)}#{int(position)}#{int(target_type)}#"
    if scan is None:
        scan = scan_fleetdispatch(page)
    match = None
    for row in scan.get("slbox") or []:
        val = str(row.get("value") or "")
        if val.startswith(prefix):
            match = val
            break
    if not match:
        return False
    drop = page.locator(
        "#shortcuts span.dropdown.currentlySelected.planets, "
        "#slbox + span.dropdown"
    ).first
    if drop.count() == 0:
        return False
    human_click(drop, dismiss=False, scroll=True)
    human_delay(0.45, 0.15)
    opt = page.locator(
        f".dropdownList a[data-value='{match}'], "
        f"ul.dropdownList a[data-value='{match}'], "
        f"a[data-value='{match}']"
    ).first
    if opt.count() == 0:
        logger.debug("flota: brak opcji slbox %s", match)
        return False
    human_click(opt, dismiss=False, scroll=False)
    human_delay(1.0, 0.3)
    return True


def fill_max_cargo_dkm(
    page,
    *,
    deuterium_reserve: int = 0,
    scan: dict[str, Any] | None = None,
) -> None:
    """
    Max ładunek D → K → M. Bez #allresources (Formy Życia dają Pożywienie).
    Gra przy max deuteru zostawia paliwo na lot.
    Przy zapasie deuteru nie klikamy max D — zostaje paliwo na kolejne fale.
    """
    reserve = max(0, int(deuterium_reserve or 0))
    if reserve <= 0:
        clicked = True
        for sel in ("#selectMaxDeuterium", "#selectMaxCrystal", "#selectMaxMetal"):
            loc = page.locator(sel)
            if loc.count() == 0 or not loc.first.is_visible():
                clicked = False
                break
            human_click(loc.first, dismiss=False, scroll=True)
            human_delay(0.35, 0.12)
        if clicked:
            return
    from backend.bot.game.account.fleet_stock import fleet_scan_saved, resources_on_body

    if scan is None:
        scan = scan_fleetdispatch(page)
    if not fleet_scan_saved(scan):
        raise RuntimeError("nie zapisałem stanu, wysyłka wstrzymana")
    origin = str(scan.get("originPlanetId") or "")
    stock = resources_on_body(origin)
    cargo = plan_load_dkm(
        {
            "metal": int(stock.get("metal") or 0),
            "crystal": int(stock.get("crystal") or 0),
            "deuterium": int(stock.get("deuterium") or 0),
        },
        cargo_cap=int(scan.get("maxresources") or 0),
        fuel=int(scan.get("consumption") or 0),
        deuterium_reserve=reserve,
    )
    _fill_cargo(page, cargo, scan=scan)


def plan_load_dkm(
    stock: dict[str, int] | None,
    *,
    cargo_cap: int,
    fuel: int = 0,
    deuterium_reserve: int = 0,
) -> dict[str, int]:
    """Ładownia: najpierw deuter (po paliwie), potem kryształ, na końcu metal. Bez Pożywienia."""
    have = stock if isinstance(stock, dict) else {}
    left = max(0, int(cargo_cap or 0))
    fuel_n = max(0, int(fuel or 0))
    reserve_n = max(0, int(deuterium_reserve or 0))
    out = {"metal": 0, "crystal": 0, "deuterium": 0}
    avail_d = max(0, int(have.get("deuterium") or 0) - fuel_n)
    take_d = min(max(0, avail_d - reserve_n), left)
    out["deuterium"] = take_d
    left -= take_d
    take_c = min(max(0, int(have.get("crystal") or 0)), left)
    out["crystal"] = take_c
    left -= take_c
    take_m = min(max(0, int(have.get("metal") or 0)), left)
    out["metal"] = take_m
    return out


def _fill_cargo(
    page,
    cargo: dict[str, int],
    scan: dict[str, Any] | None = None,
) -> None:
    """Ładunek M/K/D. Deuter zostawia zapas na paliwo z #consumption."""
    from backend.bot.game.account.fleet_stock import fleet_scan_saved, resources_on_body

    if scan is None:
        scan = scan_fleetdispatch(page)
    if not fleet_scan_saved(scan):
        raise RuntimeError("nie zapisałem stanu, wysyłka wstrzymana")
    fuel = int(scan.get("consumption") or 0)
    origin = str(scan.get("originPlanetId") or "")
    stock_d = int(resources_on_body(origin).get("deuterium") or 0)
    want = {key: max(0, int(cargo.get(key) or 0)) for key in _RES}
    max_d = max(0, stock_d - fuel)
    if want["deuterium"] > max_d:
        raise RuntimeError("za mało deuteru na ładunek + paliwo")
    room = int(scan.get("maxresources") or 0)
    total = want["metal"] + want["crystal"] + want["deuterium"]
    if room > 0 and total > room:
        raise RuntimeError("ładunek większy niż ładownia")
    selectors = {"metal": "#metal", "crystal": "#crystal", "deuterium": "#deuterium"}
    for key in _RES:
        amount = int(want[key])
        sel = selectors[key]
        if not cargo_field_needs_fill(amount, _input_value(page, sel)):
            continue
        _fill_input(page, sel, str(amount))


def parse_form_amount(text: Any) -> int:
    """Pole formularza Floty: `1.254.293.186` → 1254293186."""
    raw = str(text or "").replace("\u00a0", "").replace(" ", "").replace(".", "")
    if not raw:
        return 0
    try:
        return max(0, int(raw))
    except (TypeError, ValueError):
        return 0


def read_form_cargo(page) -> dict[str, int] | None:
    """M/K/D z formularza Floty po załadowaniu, przed Wyślij. None = pól nie ma."""
    selectors = {"metal": "#metal", "crystal": "#crystal", "deuterium": "#deuterium"}
    found = False
    out = {"metal": 0, "crystal": 0, "deuterium": 0}
    for key, sel in selectors.items():
        loc = page.locator(sel)
        try:
            n = int(loc.count() or 0)
        except Exception:
            n = 0
        if n <= 0:
            continue
        found = True
        out[key] = parse_form_amount(_input_value(page, sel))
    if not found:
        return None
    return out


def remember_form_cargo(cargo: dict[str, int] | None) -> None:
    global _LAST_FORM_CARGO
    if cargo is None:
        _LAST_FORM_CARGO = None
        return
    _LAST_FORM_CARGO = {
        "metal": max(0, int(cargo.get("metal") or 0)),
        "crystal": max(0, int(cargo.get("crystal") or 0)),
        "deuterium": max(0, int(cargo.get("deuterium") or 0)),
    }


def last_form_cargo() -> dict[str, int] | None:
    if _LAST_FORM_CARGO is None:
        return None
    return dict(_LAST_FORM_CARGO)


def remember_form_fuel(fuel: int) -> None:
    global _LAST_FORM_FUEL
    _LAST_FORM_FUEL = max(0, int(fuel or 0))


def last_form_fuel() -> int:
    return max(0, int(_LAST_FORM_FUEL or 0))


def cargo_field_needs_fill(amount: int, current: str) -> bool:
    """True gdy pole trzeba kliknąć i wpisać. Zero w pustym albo zerowym polu pomijamy."""
    if int(amount or 0) > 0:
        return True
    return not _cargo_shown_zero(current)


def _cargo_shown_zero(current: str) -> bool:
    raw = str(current or "").strip().replace("\u00a0", "").replace(" ", "").replace(".", "")
    if raw == "":
        return True
    return raw.isdigit() and int(raw) == 0


def _fill_input(page, selector: str, value: str) -> None:
    loc = page.locator(selector).first
    human_click(loc, dismiss=False, scroll=True)
    human_delay(0.25, 0.1)
    press_shortcut(page, "Control", "a")
    time.sleep(random.uniform(0.05, 0.12))
    type_text(page, str(value))
    loc.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")
    human_delay(0.35, 0.12)


def _input_value(page, selector: str) -> str:
    loc = page.locator(selector).first
    if loc.count() == 0:
        return ""
    try:
        return str(loc.input_value() or "").strip()
    except Exception:
        return ""


def _stock_by_id(ships_on_planet: list | None) -> dict[int, int]:
    out: dict[int, int] = {}
    for row in ships_on_planet or []:
        if not isinstance(row, dict):
            continue
        try:
            sid = int(row.get("id") or 0)
            n = int(row.get("number") or 0)
        except (TypeError, ValueError):
            continue
        if sid:
            out[sid] = n
    return out


def _ship_cargo(ships_data: dict, ship_id: int) -> int:
    row = ships_data.get(str(ship_id)) or ships_data.get(ship_id) or {}
    if not isinstance(row, dict):
        return 0
    try:
        return max(0, int(row.get("baseCargoCapacity") or 0))
    except (TypeError, ValueError):
        return 0
