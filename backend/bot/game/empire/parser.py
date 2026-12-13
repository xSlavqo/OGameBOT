"""
Dane Imperium z HTML strony page=standalone&component=empire.

Gra wkleja je w inline script: createImperiumHtml(dest, loading, {...}, isMoon).
Obiekt ma: planets (lista), groups ({grupa: [klucze]}), translations (nazwy PL).
"""

from __future__ import annotations

import json
import re
from typing import Any

_CALL = "createImperiumHtml("
_TAG_RE = re.compile(r"<[^>]+>")
_SKIP_GROUPS = {"items"}
_PLANET_META = (
    "id",
    "name",
    "coordinates",
    "type",
    "fieldUsed",
    "fieldMax",
    "temperature",
    "energy",
    "diameter",
)


def extract_empire_data(html: str) -> dict[str, Any]:
    """Znajdź obiekt z danymi w HTML. Brak → {}."""
    decoder = json.JSONDecoder()
    start = html.find(_CALL)
    while start != -1:
        brace = html.find("{", start)
        if brace == -1:
            break
        try:
            data, _ = decoder.raw_decode(html, brace)
        except json.JSONDecodeError:
            data = None
        if isinstance(data, dict) and isinstance(data.get("planets"), list):
            return data
        start = html.find(_CALL, start + len(_CALL))
    return {}


def normalize_empire(data: dict[str, Any]) -> dict[str, Any]:
    """Grupy z polskimi nazwami + planety z wartościami po kluczu."""
    translations = data.get("translations") or {}
    names = translations.get("planets") or {}
    group_names = translations.get("groups") or {}

    groups: list[dict[str, Any]] = []
    for group, keys in (data.get("groups") or {}).items():
        if group in _SKIP_GROUPS or not isinstance(keys, list):
            continue
        items = [
            {"key": str(key), "label": _clean(names.get(str(key)))}
            for key in keys
            if str(key) != "name" and names.get(str(key)) is not None
        ]
        if items:
            groups.append({"key": group, "label": _clean(group_names.get(group) or group), "items": items})

    planets: list[dict[str, Any]] = []
    for raw in data.get("planets") or []:
        if not isinstance(raw, dict):
            continue
        planet = {key: raw.get(key) for key in _PLANET_META}
        planet["id"] = str(raw.get("id") or "")
        planet["name"] = _clean(raw.get("name"))
        planet["coordinates"] = _clean(raw.get("coordinates")).strip("[]")
        planet["energy"] = _clean(_TAG_RE.sub(" ", str(raw.get("energy") or "")))
        planet["production_hourly"] = _hourly(raw.get("production"))
        values: dict[str, Any] = {}
        texts: dict[str, str] = {}
        for group in groups:
            for item in group["items"]:
                key = item["key"]
                values[key] = raw.get(key)
                html = raw.get(key + "_html")
                if html is not None:
                    texts[key] = _clean(_TAG_RE.sub(" ", str(html)))
        planet["values"] = values
        planet["texts"] = texts
        planets.append(planet)

    return {"groups": groups, "planets": planets}


def _hourly(production: Any) -> list[float]:
    """[metal, kryształ, deuter] na godzinę; gra daje słownik {"0": …, "1": …, "2": …}."""
    hourly = (production or {}).get("hourly") if isinstance(production, dict) else None
    if isinstance(hourly, list):
        hourly = dict(enumerate(hourly))
    if not isinstance(hourly, dict):
        return [0, 0, 0]
    return [hourly.get(str(i), hourly.get(i)) or 0 for i in range(3)]


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()
