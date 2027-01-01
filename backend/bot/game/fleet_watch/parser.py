"""Parsowanie #eventContent tr.eventFleet z DOM / HTML."""

from __future__ import annotations

import re
import time
from html.parser import HTMLParser
from typing import Any

_COORDS_RE = re.compile(r"\[(\d+):(\d+):(\d+)\]")
_MISSION_LABELS = {
    1: "Atak",
    2: "ACS Atak",
    3: "Transport",
    4: "Stacjonuj",
    5: "ACS Obrona",
    6: "Szpieguj",
    7: "Kolonizuj",
    8: "Zbieraj",
    9: "Niszcz",
    15: "Ekspedycja",
    18: "Odkrycie",
}
# kanoniczne nazwy w panelu + aliasy z tipa (PL/EN, bez ogonków)
_RESOURCE_CANON: dict[str, str] = {
    "metal": "Metal",
    "kryształ": "Kryształ",
    "krysztal": "Kryształ",
    "crystal": "Kryształ",
    "deuter": "Deuter",
    "deuterium": "Deuter",
    "pożywienie": "Pożywienie",
    "pozywienie": "Pożywienie",
    "food": "Pożywienie",
}
_TIP_ROW_RE = re.compile(
    r"<td[^>]*>([^<:]+):</td>\s*<td[^>]*class=(['\"])([^'\"]*\bvalue\b[^'\"]*)\2[^>]*>\s*([\d.]+)",
    flags=re.I,
)


def parse_event_fleets_from_page(page) -> dict[str, Any]:
    """
    Odczyt live z karty gry.
    Zwraca {ready, fleets} — ready=False gdy eventlista jeszcze nie w DOM.
    """
    raw = page.evaluate(
        """() => {
            const box = document.querySelector(
                '#eventContent, #eventboxContent, #eventboxFilled, #eventbox'
            );
            const rows = Array.from(
                document.querySelectorAll('#eventContent tr.eventFleet, tr.eventFleet')
            );
            const mapped = rows.map((tr) => {
                const tip = tr.querySelector(
                    '.icon_movement .tooltip, .icon_movement_reserve .tooltip'
                );
                const tipHtml = tip
                    ? (tip.getAttribute('data-tooltip-title') || '')
                    : '';
                const missionImg = tr.querySelector('.missionFleet img');
                const missionTitle = missionImg
                    ? (missionImg.getAttribute('data-tooltip-title') || '')
                    : '';
                const originA = tr.querySelector('.coordsOrigin a');
                const destA = tr.querySelector('.destCoords a');
                const recall = tr.querySelector('a.recallFleet');
                const originFleet = tr.querySelector('.originFleet');
                const destFleet = tr.querySelector('.destFleet');
                const moveTip = tr.querySelector(
                    'td.icon_movement span.tooltip, .icon_movement span.tooltip'
                );
                const moveTipHtml = moveTip
                    ? (moveTip.getAttribute('data-tooltip-title') || '')
                    : '';
                const destSpan = destFleet
                    ? destFleet.querySelector('span.tooltip[data-tooltip-title]')
                    : null;
                const destNameFull = destSpan
                    ? (destSpan.getAttribute('data-tooltip-title') || '')
                    : '';
                const cellMoon = (td) => {
                    if (!td) return false;
                    if (td.querySelector('.planetIcon.moon, figure.moon, img[src*="moon"]')) {
                        return true;
                    }
                    const t = String(td.textContent || '').toLowerCase();
                    return t.includes('księżyc') || t.includes('ksiezyc') || t.includes('moon');
                };
                const cd = tr.querySelector('.countDown span');
                const mail = tr.querySelector('a.js_openChat, a.sendMail.js_openChat');
                return {
                    id: tr.id || '',
                    mission_type: tr.getAttribute('data-mission-type') || '',
                    return_flight: tr.getAttribute('data-return-flight') || '',
                    arrival_time: tr.getAttribute('data-arrival-time') || '',
                    arrival_label: (tr.querySelector('.arrivalTime') || {}).textContent || '',
                    origin_name: originFleet ? originFleet.textContent : '',
                    origin_coords: originA ? originA.textContent : '',
                    origin_moon: cellMoon(originFleet),
                    dest_name: destFleet ? destFleet.textContent : '',
                    dest_name_full: destNameFull,
                    dest_coords: destA ? destA.textContent : '',
                    dest_moon: cellMoon(destFleet),
                    ships_total: (tr.querySelector('.detailsFleet span') || {}).textContent || '',
                    mission_title: missionTitle,
                    tip_html: moveTipHtml || tipHtml,
                    countdown_class: cd ? (cd.className || '') : '',
                    player_id: mail ? (mail.getAttribute('data-playerid') || '') : '',
                    player_name: mail ? (mail.getAttribute('data-tooltip-title') || '') : '',
                    fleet_id: recall ? (recall.getAttribute('data-fleet-id') || '') : '',
                };
            });
            let timeDeltaMs = 0;
            try {
                if (typeof timeDelta !== 'undefined' && timeDelta !== null) {
                    timeDeltaMs = Number(timeDelta) || 0;
                } else if (typeof window.timeDelta !== 'undefined' && window.timeDelta !== null) {
                    timeDeltaMs = Number(window.timeDelta) || 0;
                }
            } catch (e) {
                timeDeltaMs = 0;
            }
            return {
                ready: Boolean(box) || mapped.length > 0,
                rows: mapped,
                time_delta_ms: timeDeltaMs,
            };
        }"""
    )
    if not isinstance(raw, dict):
        return {"ready": False, "fleets": [], "time_delta_ms": 0}
    rows = raw.get("rows")
    if not isinstance(rows, list):
        rows = []
    fleets = [_normalize_row(item) for item in rows if isinstance(item, dict)]
    return {
        "ready": bool(raw.get("ready")),
        "fleets": fleets,
        "time_delta_ms": _to_int(raw.get("time_delta_ms"), 0),
    }


def parse_time_delta_ms_from_html(html: str) -> int:
    """timeDelta z HTML eventlisty: serverMs - localMs."""
    text = str(html or "")
    hit = re.search(r"timeDelta\s*=\s*(-?\d+)\s*-", text)
    if hit:
        server_ms = _to_int(hit.group(1), 0)
        if server_ms > 0:
            return server_ms - int(time.time() * 1000)
        return 0
    hit = re.search(r"timeDelta\s*=\s*(-?\d+)", text)
    if not hit:
        return 0
    return _to_int(hit.group(1), 0)


def parse_event_fleets_from_html(html: str) -> list[dict[str, Any]]:
    """Fallback: prosty odczyt z HTML string (testy / dump)."""
    fleets: list[dict[str, Any]] = []
    for m in re.finditer(
        r'<tr[^>]*class="[^"]*eventFleet[^"]*"[^>]*>.*?</tr>',
        html,
        flags=re.I | re.S,
    ):
        chunk = m.group(0)
        fleets.append(
            _normalize_row(
                {
                    "id": _attr(chunk, "id"),
                    "mission_type": _attr(chunk, "data-mission-type"),
                    "return_flight": _attr(chunk, "data-return-flight"),
                    "arrival_time": _attr(chunk, "data-arrival-time"),
                    "origin_coords": _first_coords(chunk, "coordsOrigin"),
                    "dest_coords": _first_coords(chunk, "destCoords"),
                    "ships_total": _tag_text(chunk, "detailsFleet"),
                    "origin_name": _tag_text(chunk, "originFleet"),
                    "dest_name": _tag_text(chunk, "destFleet"),
                    "dest_name_full": "",
                    "origin_moon": _chunk_cell_moon(chunk, "originFleet"),
                    "dest_moon": _chunk_cell_moon(chunk, "destFleet"),
                    "mission_title": _mission_title_from_chunk(chunk),
                    "tip_html": _tip_html_from_chunk(chunk),
                    "countdown_class": _countdown_class_from_chunk(chunk),
                    "player_id": "",
                    "player_name": "",
                    "fleet_id": _fleet_id_from_chunk(chunk),
                    "arrival_label": "",
                }
            )
        )
    return fleets


def _normalize_row(raw: dict[str, Any]) -> dict[str, Any]:
    mission = _to_int(raw.get("mission_type"), 0)
    returning = str(raw.get("return_flight") or "").lower() in ("true", "1", "yes")
    arrival = _to_int(raw.get("arrival_time"), 0)
    tip = str(raw.get("tip_html") or "")
    ships = _parse_ships_from_tip(tip)
    cargo = _parse_cargo_from_tip(tip)
    delivery = parse_fs_delivery_cargo(tip)
    if delivery:
        cargo = delivery
    title = str(raw.get("mission_title") or "")
    relation = _parse_relation(title, str(raw.get("countdown_class") or ""))
    # OGame: własne odkrycia FŻ mają tytuł „Przyjazna flota | Wyszukaj formy życia”.
    if mission == 18:
        relation = "own"
    label = _mission_label(mission, returning, title, relation)
    event_id = str(raw.get("id") or "").replace("eventRow-", "")
    dest_name = _best_name(raw.get("dest_name"), raw.get("dest_name_full"))
    origin_name = _clean(raw.get("origin_name"))
    origin_moon = _truthy(raw.get("origin_moon")) or is_moon_label(origin_name)
    dest_moon = _truthy(raw.get("dest_moon")) or is_moon_label(dest_name) or is_moon_label(
        raw.get("dest_name_full")
    )
    return {
        "event_id": event_id,
        "mission_type": mission,
        "return_flight": returning,
        "arrival_time": arrival,
        "arrival_label": _clean(raw.get("arrival_label")),
        "mission_label": label,
        "mission_title": _clean(title),
        "relation": relation,
        "is_own": relation == "own",
        "player_id": str(raw.get("player_id") or "").strip(),
        "player_name": _clean(raw.get("player_name")),
        "origin_name": origin_name,
        "origin_coords": _norm_coords(raw.get("origin_coords")),
        "origin_moon": origin_moon,
        "dest_name": dest_name,
        "dest_coords": _norm_coords(raw.get("dest_coords")),
        "dest_moon": dest_moon,
        "ships_total": _to_int(raw.get("ships_total"), 0),
        "ships": ships,
        "cargo": cargo,
        "fleet_id": str(raw.get("fleet_id") or "").strip(),
    }


def _parse_relation(title: str, countdown_class: str) -> str:
    t = title.lower()
    if "własna" in t or "wlasna" in t:
        return "own"
    if "przyjazna" in t:
        return "friendly"
    # OGame PL: „Nieprzyjacielska flota | Atakuj”
    if (
        "nieprzyjaciel" in t
        or "wroga" in t
        or "hostile" in t
    ):
        return "hostile"
    cd = (countdown_class or "").lower()
    if "hostile" in cd:
        return "hostile"
    if "neutral" in cd:
        return "friendly"
    return "own"


def _mission_label(mission: int, returning: bool, title: str, relation: str) -> str:
    # wrogi atak: krótko i wyraźnie w panelu
    if relation == "hostile" and mission in (1, 2, 6, 9):
        base = {1: "ATAK", 2: "ACS ATAK", 6: "SZPIEG", 9: "NISZCZ"}.get(
            mission, "ATAK"
        )
        if returning or "(R)" in title:
            return f"{base} (R)"
        return base

    if "Ekspedycja" in title or mission == 15:
        base = "Ekspedycja"
    elif "|" in title:
        base = title.split("|", 1)[1].strip()
        base = base.replace(" (R)", "").strip() or _MISSION_LABELS.get(
            mission, f"Misja {mission}"
        )
    else:
        base = _MISSION_LABELS.get(mission, f"Misja {mission}")

    if relation == "friendly":
        base = f"{base} · przyjazny"
    elif relation == "hostile":
        base = f"{base} · wrogi"

    if returning or "(R)" in title:
        return f"{base} (R)"
    return base


def is_moon_label(value: Any) -> bool:
    text = _clean(value).casefold()
    if not text:
        return False
    compact = (
        text.replace("ę", "e")
        .replace("ż", "z")
        .replace("ą", "a")
        .replace("ć", "c")
        .replace("ń", "n")
        .replace("ó", "o")
        .replace("ś", "s")
        .replace("ź", "z")
    )
    return compact == "ksiezyc" or compact == "moon" or compact.startswith("ksiezyc")


def _truthy(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    return str(value or "").strip().lower() in ("1", "true", "yes")


def _best_name(short: Any, full: Any) -> str:
    s = _clean(short)
    f = _clean(full)
    if f and f.lower() not in ("planeta", "księżyc", "moon", "planet"):
        if not s or s.endswith("...") or "…" in s or len(f) >= len(s):
            return f
    return s


def _canon_resource_name(name: str) -> str | None:
    key = str(name or "").strip().casefold()
    return _RESOURCE_CANON.get(key)


def _iter_tip_rows(tip_html: str):
    text = _decode_tip(tip_html)
    if not text:
        return
    for m in _TIP_ROW_RE.finditer(text):
        yield m.group(1).strip(), _to_int(m.group(4), 0)


def _parse_ships_from_tip(tip_html: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, amount in _iter_tip_rows(tip_html):
        if _canon_resource_name(name) is not None:
            continue
        out[name] = amount
    return out


def _parse_cargo_from_tip(tip_html: str) -> dict[str, int]:
    out: dict[str, int] = {}
    for name, amount in _iter_tip_rows(tip_html):
        canon = _canon_resource_name(name)
        if canon is None or amount <= 0:
            continue
        out[canon] = out.get(canon, 0) + amount
    return out


def parse_fs_delivery_cargo(tip_html: str) -> dict[str, int]:
    """Ładunek FS z sekcji „Dostawa:” w tooltipie eventlisty. Pusto = brak sekcji."""
    text = _decode_tip(tip_html)
    if not text:
        return {}
    mark = re.search(r"Dostawa\s*:", text, flags=re.I)
    if not mark:
        return {}
    section = text[mark.end() :]
    out = {"Metal": 0, "Kryształ": 0, "Deuter": 0}
    found = False
    for name, amount in _iter_tip_rows(section):
        canon = _canon_resource_name(name)
        if canon not in out:
            continue
        out[canon] = amount
        found = True
    if found:
        return {key: int(val) for key, val in out.items() if int(val) > 0}
    for label, canon in (
        ("Metal", "Metal"),
        ("Kryształ", "Kryształ"),
        ("Krysztal", "Kryształ"),
        ("Crystal", "Kryształ"),
        ("Deuter", "Deuter"),
        ("Deuterium", "Deuter"),
    ):
        m = re.search(
            rf"{label}\s*:?\s*(?:</t[dh]>\s*<t[dh][^>]*>)?\s*([\d.\s]+)",
            section,
            flags=re.I,
        )
        if not m:
            continue
        amount = _to_int(m.group(1), 0)
        if amount > 0:
            out[canon] = amount
            found = True
    if not found:
        return {}
    return {key: int(val) for key, val in out.items() if int(val) > 0}


def _decode_tip(tip_html: str) -> str:
    if not tip_html:
        return ""
    return (
        tip_html.replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&quot;", '"')
        .replace("&amp;", "&")
    )


def _norm_coords(value: Any) -> str:
    text = str(value or "")
    m = _COORDS_RE.search(text)
    if not m:
        return _clean(text)
    return f"{m.group(1)}:{m.group(2)}:{m.group(3)}"


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _to_int(value: Any, default: int = 0) -> int:
    try:
        return int(re.sub(r"[^\d-]", "", str(value)))
    except (TypeError, ValueError):
        return default


def _attr(chunk: str, name: str) -> str:
    m = re.search(rf'{name}="([^"]*)"', chunk, flags=re.I)
    return m.group(1) if m else ""


def _first_coords(chunk: str, cls: str) -> str:
    m = re.search(
        rf'class="[^"]*{cls}[^"]*"[\s\S]*?(\[\d+:\d+:\d+\])',
        chunk,
        flags=re.I,
    )
    return m.group(1) if m else ""


def _tag_text(chunk: str, cls: str) -> str:
    m = re.search(
        rf'class="[^"]*{cls}[^"]*"[^>]*>([\s\S]*?)</td>',
        chunk,
        flags=re.I,
    )
    if not m:
        return ""
    return re.sub(r"<[^>]+>", "", m.group(1))


def _tip_html_from_chunk(chunk: str) -> str:
    m = re.search(
        r'<(?:td)[^>]*class="[^"]*icon_movement[^"]*"[^>]*>[\s\S]*?'
        r'<span[^>]*class="[^"]*tooltip[^"]*"[^>]*data-tooltip-title="([^"]*)"',
        chunk,
        flags=re.I,
    )
    if m:
        return m.group(1)
    m = re.search(
        r'<span[^>]*class="[^"]*tooltip[^"]*"[^>]*data-tooltip-title="([^"]*)"',
        chunk,
        flags=re.I,
    )
    return m.group(1) if m else ""


def _fleet_id_from_chunk(chunk: str) -> str:
    m = re.search(
        r'<a[^>]*class="[^"]*recallFleet[^"]*"[^>]*data-fleet-id="([^"]*)"',
        chunk,
        flags=re.I,
    )
    if m:
        return m.group(1).strip()
    m = re.search(
        r'data-fleet-id="([^"]*)"[^>]*class="[^"]*recallFleet[^"]*"',
        chunk,
        flags=re.I,
    )
    return m.group(1).strip() if m else ""


def _chunk_cell_moon(chunk: str, cls: str) -> bool:
    m = re.search(
        rf'class="[^"]*{cls}[^"]*"[^>]*>([\s\S]*?)</td>',
        chunk,
        flags=re.I,
    )
    if not m:
        return False
    cell = m.group(1)
    if re.search(r'planetIcon[^"\']*moon|figure[^>]*moon|img[^>]*moon', cell, flags=re.I):
        return True
    text = re.sub(r"<[^>]+>", "", cell)
    if is_moon_label(text):
        return True
    compact = text.casefold().replace("ę", "e").replace("ż", "z")
    return "ksiezyc" in compact or "moon" in compact


def _mission_title_from_chunk(chunk: str) -> str:
    m = re.search(
        r'data-tooltip-title="([^"]*(?:flota|Flota)[^"]*)"',
        chunk,
        flags=re.I,
    )
    return m.group(1) if m else ""


def _countdown_class_from_chunk(chunk: str) -> str:
    m = re.search(
        r'class="[^"]*countDown[^"]*"[\s\S]*?<span[^>]*class="([^"]*)"',
        chunk,
        flags=re.I,
    )
    return m.group(1) if m else ""


_ = HTMLParser
