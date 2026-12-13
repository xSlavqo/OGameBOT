"""
Dane Imperium z HTML strony page=standalone&component=empire.

Gra wkleja je w inline script: createImperiumHtml(dest, loading, {...}, isMoon).
Obiekt ma: planets (lista), groups ({grupa: [klucze]}), translations (nazwy PL).

Strona deklaruje UTF-8, ale polskie znaki bywają w Windows-1250 (w przeglądarce widać „�”).
"""

from __future__ import annotations

import codecs
import json
import re
from typing import Any

_CALL = "createImperiumHtml("
_TAG_RE = re.compile(r"<[^>]+>")
_NUM_RE = re.compile(r"-?[\d.]+")
_SKIP_GROUPS = {"items"}
_RESOURCES = ("metal", "crystal", "deuterium")
_CLASSES = {"1": "Kolekcjoner", "2": "Generał", "3": "Odkrywca"}


def _cp1250_fallback(err: UnicodeDecodeError) -> tuple[str, int]:
    return err.object[err.start : err.end].decode("cp1250", errors="replace"), err.end


codecs.register_error("ogame_cp1250", _cp1250_fallback)


def decode_html(body: bytes) -> str:
    """UTF-8, a pojedyncze złe bajty jako Windows-1250 (ł, ś, ó, °…)."""
    return body.decode("utf-8", errors="ogame_cp1250")


def normalize_universe(meta: dict[str, Any]) -> dict[str, Any]:
    """Tagi <meta name="ogame-*"> z karty gry → prędkości świata, konto, sojusz."""

    def num(key: str) -> int:
        try:
            return int(meta.get(key) or 0)
        except (TypeError, ValueError):
            return 0

    class_id = str(meta.get("ogame-player-characterclass-id") or "")
    return {
        "name": _clean(meta.get("ogame-universe-name")),
        "host": _clean(meta.get("ogame-universe")),
        "language": _clean(meta.get("ogame-language")),
        "version": _clean(meta.get("ogame-version")),
        "speed_economy": num("ogame-universe-speed"),
        "speed_fleet_peaceful": num("ogame-universe-speed-fleet-peaceful"),
        "speed_fleet_war": num("ogame-universe-speed-fleet-war"),
        "speed_fleet_holding": num("ogame-universe-speed-fleet-holding"),
        "donut_galaxy": num("ogame-donut-galaxy") == 1,
        "donut_system": num("ogame-donut-system") == 1,
        "player_name": _clean(meta.get("ogame-player-name")),
        "player_id": _clean(meta.get("ogame-player-id")),
        "player_class": _CLASSES.get(class_id, class_id),
        "probe_quantity": num("ogame-player-espionage-probe-quantity"),
        "alliance_name": _clean(meta.get("ogame-alliance-name")),
        "alliance_tag": _clean(meta.get("ogame-alliance-tag")),
    }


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
        energy_used, energy_produced = _energy_parts(raw.get("energyTooltip"))
        planet: dict[str, Any] = {
            "id": str(raw.get("id") or ""),
            "name": _clean(raw.get("name")),
            "type": raw.get("type"),
            "coordinates": _clean(raw.get("coordinates")).strip("[]"),
            "fieldUsed": _int(raw.get("fieldUsed")),
            "fieldMax": _int(raw.get("fieldMax")),
            "temperature": _clean(raw.get("temperature")),
            "diameter": _clean(raw.get("diameter")),
            "energy": _clean(_TAG_RE.sub(" ", str(raw.get("energy") or ""))),
            "energy_used": energy_used,
            "energy_produced": energy_produced,
            "moon_id": str(raw.get("moonID") or "") if raw.get("moonID") else "",
            "moving": bool(raw.get("moveInProgress")),
            "protected": {res: _int(raw.get(res + "Hide")) for res in _RESOURCES},
            "production": {
                period: _per_resource(raw.get("production"), period) for period in ("hourly", "daily", "weekly")
            },
        }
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


def _per_resource(production: Any, period: str) -> list[float]:
    """[metal, kryształ, deuter] za okres; gra daje słownik {"0": …, "1": …, "2": …}."""
    values = production.get(period) if isinstance(production, dict) else None
    if isinstance(values, list):
        values = dict(enumerate(values))
    if not isinstance(values, dict):
        return [0, 0, 0]
    return [values.get(str(i), values.get(i)) or 0 for i in range(3)]


def _energy_parts(tooltip: Any) -> tuple[int, int]:
    """Tooltip „zużycie / produkcja”, np. „6.205 / 6.145”."""
    numbers = _NUM_RE.findall(_TAG_RE.sub(" ", str(tooltip or "")))
    if len(numbers) < 2:
        return 0, 0
    return _int(numbers[0]), _int(numbers[1])


def _int(value: Any) -> int:
    try:
        return int(str(value or "0").replace(".", "").strip() or 0)
    except ValueError:
        return 0


def _clean(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()
