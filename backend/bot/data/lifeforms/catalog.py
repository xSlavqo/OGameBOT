"""Wczytanie lf_buildings.json i lf_technologies.json. Klucz = techId z gry."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

_DIR = Path(__file__).resolve().parent
_BUILDINGS_PATH = _DIR / "lf_buildings.json"
_TECH_PATH = _DIR / "lf_technologies.json"

# rasa planety = rasa jej budynków FŻ (111xx / 121xx / 131xx / 141xx)
RACES: dict[str, dict[str, Any]] = {
    "humans": {"id": 1, "name_pl": "Ludzie", "building_prefix": 111},
    "rocktal": {"id": 2, "name_pl": "Rock'talowie", "building_prefix": 121},
    "mecha": {"id": 3, "name_pl": "Mechy", "building_prefix": 131},
    "kaelesh": {"id": 4, "name_pl": "Kaeleshowie", "building_prefix": 141},
}

_PREFIX_TO_RACE = {int(row["building_prefix"]): key for key, row in RACES.items()}


def _load_json(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    return raw if isinstance(raw, dict) else {}


def _index_by_id(rows: Any) -> dict[int, dict[str, Any]]:
    out: dict[int, dict[str, Any]] = {}
    if not isinstance(rows, list):
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        try:
            tech_id = int(row.get("techId") or 0)
        except (TypeError, ValueError):
            continue
        if tech_id:
            out[tech_id] = row
    return out


_BUILDINGS_RAW = _load_json(_BUILDINGS_PATH)
_TECH_RAW = _load_json(_TECH_PATH)

BUILDINGS: dict[int, dict[str, Any]] = _index_by_id(_BUILDINGS_RAW.get("buildings"))
TECHNOLOGIES: dict[int, dict[str, Any]] = _index_by_id(_TECH_RAW.get("technologies"))


def building(tech_id: int) -> dict[str, Any] | None:
    return BUILDINGS.get(int(tech_id))


def technology(tech_id: int) -> dict[str, Any] | None:
    return TECHNOLOGIES.get(int(tech_id))


def building_name(tech_id: int) -> str:
    row = building(tech_id)
    if not row:
        return ""
    return str(row.get("name_pl") or row.get("name_en") or "")


def technology_name(tech_id: int) -> str:
    row = technology(tech_id)
    if not row:
        return ""
    return str(row.get("name_pl") or row.get("name_en") or "")


def race_name_pl(race: str | None) -> str:
    key = str(race or "").strip()
    row = RACES.get(key)
    return str(row["name_pl"]) if row else ""


def race_from_building_id(tech_id: int) -> str | None:
    """11101 → humans. ID spoza budynków FŻ → None."""
    try:
        tid = int(tech_id)
    except (TypeError, ValueError):
        return None
    prefix = tid // 100
    return _PREFIX_TO_RACE.get(prefix)


def building_id_for_slot(race: str | None, slot: int) -> int:
    """Slot 01–12 rasy → techId (humans + 1 → 11101)."""
    key = str(race or "").strip()
    row = RACES.get(key)
    if not row:
        return 0
    try:
        n = int(slot)
    except (TypeError, ValueError):
        return 0
    if n < 1 or n > 12:
        return 0
    return int(row["building_prefix"]) * 100 + n


def building_slot(tech_id: int) -> int:
    """11101 → 1. ID spoza budynków FŻ → 0."""
    if race_from_building_id(tech_id) is None:
        return 0
    try:
        slot = int(tech_id) % 100
    except (TypeError, ValueError):
        return 0
    if 1 <= slot <= 12:
        return slot
    return 0


_TECH_PREFIX_TO_RACE = {112: "humans", 122: "rocktal", 132: "mecha", 142: "kaelesh"}


def race_from_tech_id(tech_id: int) -> str | None:
    """11201 → humans, 13202 → mecha. Rasa samej technologii, nie planety."""
    try:
        tid = int(tech_id)
    except (TypeError, ValueError):
        return None
    return _TECH_PREFIX_TO_RACE.get(tid // 100)


def tech_slot(tech_id: int) -> int:
    """Slot 1–18 z katalogu. Technologia innej rasy też ma swój slot."""
    row = technology(tech_id)
    if not row:
        return 0
    try:
        slot = int(row.get("slot") or 0)
    except (TypeError, ValueError):
        return 0
    if 1 <= slot <= 18:
        return slot
    return 0


def effect_params(row: dict[str, Any] | None, effect_type: str) -> tuple[float, float]:
    """base + factor efektu budynku (populacja / magazyn / produkcja żywności)."""
    if not row:
        return 0.0, 0.0
    for effect in row.get("effects") or []:
        if not isinstance(effect, dict):
            continue
        if str(effect.get("type") or "") != effect_type:
            continue
        try:
            base = float(effect.get("base") or 0)
            factor = float(effect.get("factor") or 0)
        except (TypeError, ValueError):
            return 0.0, 0.0
        return base, factor
    return 0.0, 0.0
