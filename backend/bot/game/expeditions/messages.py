"""
Skan wiadomości ekspo (Floty → Ekspedycje).

Klik tylko gdy trzeba zmienić zakładkę; parse z rawMessageData.
"""

from __future__ import annotations

import json
import time
from typing import Any

from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.core.control import control
from backend.bot.game.expeditions.compose import SHIP_META
from backend.bot.game.expeditions.lf_reports import add_many as add_lf_many
from backend.bot.game.expeditions.lf_reports import parse_raw_item as parse_lf_raw_item
from backend.bot.game.expeditions.reports import add_many, is_expedition_coords
from backend.bot.log import logger

_SHIP_SHORT = {sid: meta["short"] for sid, meta in SHIP_META.items()}


def open_expedition_messages(page) -> None:
    """Wiadomości → Floty → Ekspedycje — bez zbędnych klików."""
    if not _already_on_messages(page):
        _click_messages_entry(page)
        human_delay(1.5, 0.5)
        page.wait_for_selector("#messagescomponent, #messages", timeout=15000)

    if not _fleets_tab_active(page):
        tab = page.locator('.mainTabs .singleTab[data-category-id="2"]').first
        if tab.count() > 0:
            human_click(tab, dismiss=False, scroll=True)
            human_delay(1.2, 0.4)
        else:
            logger.debug("ekspo msg: brak zakładki Floty")

    if not _expeditions_subtab_active(page):
        sub = page.locator('.innerTabItem[data-subtab-id="22"]').first
        if sub.count() > 0:
            human_click(sub, dismiss=False, scroll=True)
            human_delay(1.2, 0.4)
        else:
            # czasem AJAX — spróbuj JS jak w grze
            try:
                page.evaluate("() => { if (window.ogame && ogame.messages) ogame.messages.loadSubTab(22); }")
                human_delay(1.0, 0.35)
            except Exception as exc:
                logger.debug("ekspo msg: loadSubTab 22: %s", exc)


def scan_expedition_reports(page) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """
    Otwórz skrzynkę ekspo i odczytaj .msg.
    41 + :16 → expo_reports.json; 61 → lf_discovery_reports.json.
    Zwraca (nowe ekspo, nowe FŻ).
    """
    control.raise_if_hard_stop()
    open_expedition_messages(page)
    human_delay(0.6, 0.25)
    control.raise_if_hard_stop()

    raw_list = page.evaluate(
        """() => {
            const out = [];
            const nodes = document.querySelectorAll('#messages .msg[data-msg-id], .messagesHolder .msg[data-msg-id]');
            for (const msg of nodes) {
                const id = msg.getAttribute('data-msg-id') || '';
                if (!id) continue;
                const raw = msg.querySelector('.rawMessageData');
                const g = (name) => raw ? (raw.getAttribute(name) || '') : '';
                out.push({
                    msg_id: id,
                    result: g('data-raw-expeditionresult'),
                    resources_json: g('data-raw-resourcesgained'),
                    ships_json: g('data-raw-technologiesgained'),
                    navigation_json: g('data-raw-navigation'),
                    coords: g('data-raw-coords'),
                    timestamp: g('data-raw-timestamp'),
                    date: g('data-raw-date'),
                    depletion: g('data-raw-depletion'),
                    size: g('data-raw-size'),
                    messagetype: g('data-raw-messagetype'),
                    discoverytype: g('data-raw-discoverytype'),
                    artifactsfound: g('data-raw-artifactsfound'),
                    artifactssize: g('data-raw-artifactssize'),
                    lifeform: g('data-raw-lifeform'),
                    lifeformdiscovered: g('data-raw-lifeformdiscovered'),
                    lifeformgainedexperience: g('data-raw-lifeformgainedexperience'),
                    lifeformalreadyowned: g('data-raw-lifeformalreadyowned'),
                });
            }
            return out;
        }"""
    )
    if not isinstance(raw_list, list):
        logger.warning("ekspo msg: pusty odczyt DOM")
        return [], []

    parsed: list[dict[str, Any]] = []
    parsed_lf: list[dict[str, Any]] = []
    skipped_other = 0
    for item in raw_list:
        if not isinstance(item, dict):
            continue
        mtype = str(item.get("messagetype") or "").strip()
        if mtype == "61":
            lf_row = parse_lf_raw_item(item)
            if lf_row:
                parsed_lf.append(lf_row)
            continue
        row = _parse_raw_item(item)
        if not row:
            continue
        if mtype and mtype != "41":
            skipped_other += 1
            continue
        if not is_expedition_coords(row.get("coords")):
            skipped_other += 1
            continue
        parsed.append(row)

    added = add_many(parsed)
    added_lf = add_lf_many(parsed_lf)
    logger.debug(
        "ekspo msg: %s ekspo / %s FŻ na stronie, +%s / +%s nowych, pominięte: %s",
        len(parsed),
        len(parsed_lf),
        len(added),
        len(added_lf),
        skipped_other,
    )
    return added, added_lf


def all_own_expos_returning(trips: list[dict[str, Any]] | None) -> bool:
    """True gdy są własne ekspo i żadna nie jest w outbound/hold (wszystkie return)."""
    expos: list[dict[str, Any]] = []
    for t in trips or []:
        if not t.get("is_own", True):
            continue
        if int(t.get("mission_type") or 0) != 15:
            continue
        phase = str(t.get("phase") or "")
        if phase == "done":
            continue
        expos.append(t)
    if not expos:
        return False
    for t in expos:
        if str(t.get("phase") or "") != "return":
            return False
    return True


def _click_messages_entry(page) -> None:
    loc = page.locator(
        "#newmessagesindicatorcomponent .messagesIndicator, "
        ".messagesIndicator"
    ).first
    if loc.count() == 0:
        # fallback: link w menu / URL
        link = page.locator("a[href*='component=messages']").first
        if link.count() > 0:
            human_click(link, dismiss=False, scroll=True)
            return
        raise RuntimeError("brak przycisku Wiadomości")
    human_click(loc, dismiss=False, scroll=True)


def _already_on_messages(page) -> bool:
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if "component=messages" in url:
        return True
    root = page.locator("#messagescomponent, #messages").first
    try:
        if root.count() > 0 and root.is_visible():
            return True
    except Exception:
        pass
    return False


def _fleets_tab_active(page) -> bool:
    tab = page.locator('.mainTabs .singleTab.marker[data-category-id="2"]')
    try:
        return tab.count() > 0
    except Exception:
        return False


def _expeditions_subtab_active(page) -> bool:
    sub = page.locator('.innerTabItem.active[data-subtab-id="22"]')
    try:
        return sub.count() > 0
    except Exception:
        return False


def _parse_raw_item(item: dict[str, Any]) -> dict[str, Any] | None:
    msg_id = str(item.get("msg_id") or "").strip()
    if not msg_id:
        return None

    result = str(item.get("result") or "").strip() or "unknown"
    resources = _parse_json_dict(item.get("resources_json"))
    ships_block = _parse_json_dict(item.get("ships_json"))
    navigation = _parse_json_dict(item.get("navigation_json"))

    metal = crystal = deuterium = dark_matter = 0
    for key, val in resources.items():
        try:
            n = int(val or 0)
        except (TypeError, ValueError):
            continue
        low = str(key).lower()
        if low in ("metal",):
            metal += n
        elif low in ("crystal", "krysztal", "kryształ"):
            crystal += n
        elif low in ("deuterium", "deuter"):
            deuterium += n
        elif low in ("darkmatter", "dark_matter"):
            dark_matter += n

    ships: dict[str, int] = {}
    ship_names: dict[str, str] = {}
    for sid, meta in ships_block.items():
        if isinstance(meta, dict):
            amount = int(meta.get("amount") or 0)
            name = str(meta.get("name") or "").strip()
        else:
            try:
                amount = int(meta or 0)
            except (TypeError, ValueError):
                amount = 0
            name = ""
        if amount:
            key = str(sid)
            ships[key] = amount
            short = ""
            try:
                short = _SHIP_SHORT.get(int(sid), "")
            except (TypeError, ValueError):
                short = ""
            ship_names[key] = short or name or key

    ts = 0
    try:
        ts = int(float(item.get("timestamp") or 0))
    except (TypeError, ValueError):
        ts = 0
    if ts <= 0:
        date_s = str(item.get("date") or "").strip()
        if date_s:
            try:
                # 2026-12-10T21:09:16.000Z
                from datetime import datetime

                dt = datetime.fromisoformat(date_s.replace("Z", "+00:00"))
                ts = int(dt.timestamp())
            except Exception:
                ts = int(time.time())

    try:
        depletion = int(item.get("depletion") or 0)
    except (TypeError, ValueError):
        depletion = 0
    try:
        size = int(item.get("size") or 0)
    except (TypeError, ValueError):
        size = 0

    return {
        "msg_id": msg_id,
        "ts": ts,
        "coords": str(item.get("coords") or "").strip(),
        "result": result,
        "resources": {
            "metal": metal,
            "crystal": crystal,
            "deuterium": deuterium,
        },
        "dark_matter": dark_matter,
        "ships": ships,
        "ship_names": ship_names,
        "navigation": navigation if navigation else None,
        "depletion": depletion,
        "size": size,
    }


def _parse_json_dict(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    text = str(raw or "").strip()
    if not text:
        return {}
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}
