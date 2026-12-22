"""Parsowanie #planetList / #countColonies."""

from __future__ import annotations

import re
from typing import Any

_COORDS_RE = re.compile(r"\[(\d+):(\d+):(\d+)\]")
_LIMIT_RE = re.compile(r"(\d+)\s*/\s*(\d+)")
_CP_RE = re.compile(r"[?&]cp=(\d+)")


def parse_planets_from_page(page) -> dict[str, Any]:
    """Live z DOM — kolejność jak w #planetList."""
    raw = page.evaluate(
        """() => {
            const limitText = (
                document.querySelector('#countColonies span, #countColonies') || {}
            ).textContent || '';
            const nodes = Array.from(
                document.querySelectorAll('#planetList .smallplanet')
            );
            const planets = nodes.map((el, index) => {
                const link = el.querySelector('a.planetlink');
                const moonLink = el.querySelector('a.moonlink');
                const img = el.querySelector('img.planetPic, img');
                const nameEl = el.querySelector('.planet-name');
                const coordsEl = el.querySelector('.planet-koords');
                const idAttr = el.id || '';
                const href = link
                    ? (link.getAttribute('href') || link.getAttribute('data-link') || '')
                    : '';
                const tip = link
                    ? (link.getAttribute('data-tooltip-title') || '')
                    : '';
                const building = el.querySelector('.constructionIcon');
                const moonImg = moonLink
                    ? moonLink.querySelector('img')
                    : null;
                return {
                    index,
                    dom_id: idAttr,
                    name: nameEl ? nameEl.textContent : '',
                    coords: coordsEl ? coordsEl.textContent : '',
                    href,
                    img: img ? (img.getAttribute('src') || img.getAttribute('data-default-src') || '') : '',
                    active: !!(link && link.classList.contains('active')),
                    highlight: el.classList.contains('hightlightPlanet')
                        || el.classList.contains('highlightPlanet'),
                    building: building
                        ? (building.getAttribute('data-tooltip-title') || true)
                        : null,
                    tip,
                    moon: moonLink ? {
                        href: moonLink.getAttribute('href')
                            || moonLink.getAttribute('data-link')
                            || '',
                        img: moonImg
                            ? (moonImg.getAttribute('src')
                                || moonImg.getAttribute('data-default-src')
                                || '')
                            : '',
                        tip: moonLink.getAttribute('data-tooltip-title') || '',
                        active: moonLink.classList.contains('active'),
                        highlight: el.classList.contains('hightlightMoon')
                            || el.classList.contains('highlightMoon'),
                    } : null,
                };
            });
            return { limit_text: limitText, planets };
        }"""
    )
    if not isinstance(raw, dict):
        return {"used": 0, "max": 0, "planets": []}
    return _normalize(raw)


def _normalize(raw: dict[str, Any]) -> dict[str, Any]:
    used, maximum = _parse_limit(str(raw.get("limit_text") or ""))
    planets: list[dict[str, Any]] = []
    for item in raw.get("planets") or []:
        if not isinstance(item, dict):
            continue
        coords = _norm_coords(item.get("coords"))
        planet_id = _planet_id(str(item.get("dom_id") or ""), str(item.get("href") or ""))
        name = _clean(item.get("name"))
        moon_row = None
        moon = item.get("moon")
        if isinstance(moon, dict):
            moon_href = str(moon.get("href") or "").strip()
            moon_id = _id_from_href(moon_href)
            if moon_id:
                moon_row = {
                    "planet_id": moon_id,
                    "name": name,
                    "coords": coords,
                    "img": str(moon.get("img") or "").strip(),
                    "href": moon_href,
                    "active": bool(moon.get("active")),
                    "highlight": bool(moon.get("highlight")),
                    "is_moon": True,
                    "parent_id": planet_id,
                }
        planets.append(
            {
                "index": len(planets),
                "planet_id": planet_id,
                "name": name,
                "coords": coords,
                "img": str(item.get("img") or "").strip(),
                "href": str(item.get("href") or "").strip(),
                "active": bool(item.get("active")),
                "highlight": bool(item.get("highlight")),
                "building": item.get("building"),
                "is_moon": False,
                "parent_id": "",
                "moon": moon_row,
            }
        )
    if used <= 0:
        used = len(planets)
    if maximum <= 0:
        maximum = max(used, len(planets))
    return {"used": used, "max": maximum, "planets": planets}


def _parse_limit(text: str) -> tuple[int, int]:
    m = _LIMIT_RE.search(text.replace("\xa0", " "))
    if not m:
        return 0, 0
    return int(m.group(1)), int(m.group(2))


def _norm_coords(value: Any) -> str:
    text = str(value or "")
    m = _COORDS_RE.search(text)
    if not m:
        return _clean(text)
    return f"{m.group(1)}:{m.group(2)}:{m.group(3)}"


def _planet_id(dom_id: str, href: str) -> str:
    m = re.search(r"planet-(\d+)", dom_id)
    if m:
        return m.group(1)
    return _id_from_href(href)


def _id_from_href(href: str) -> str:
    m = _CP_RE.search(href)
    return m.group(1) if m else ""


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()
