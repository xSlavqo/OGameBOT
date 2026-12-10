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
        planets.append(
            {
                "index": int(item.get("index") or 0),
                "planet_id": planet_id,
                "name": _clean(item.get("name")),
                "coords": coords,
                "img": str(item.get("img") or "").strip(),
                "href": str(item.get("href") or "").strip(),
                "active": bool(item.get("active")),
                "highlight": bool(item.get("highlight")),
                "building": item.get("building"),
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
    m = _CP_RE.search(href)
    return m.group(1) if m else ""


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()
