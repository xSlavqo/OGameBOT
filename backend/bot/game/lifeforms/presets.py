"""Presety sufitów FŻ per planeta i rasa.

lf_target_tier:
  off    — automat wyłączony
  start  — Posłańcy / slot 1 (21/22/1/0)
  tier1  — pełny T1
  tier2  — pełny T2
Pusty tier = stary zapis: bierzemy ręczne lf_target_*.
Ręczne Cele FŻ (lista celów) zostają przed automatem.
lf_caps_override = ręczne liczby ponad preset.
"""

from __future__ import annotations

from typing import Any

TIERS = ("off", "start", "tier1", "tier2")

# housing, food, lab, t2 — food zawsze housing+1 w presetach
_START = (21, 22, 1, 0)

_TIER1: dict[str, tuple[int, int, int, int]] = {
    "humans": (27, 28, 1, 0),
    "rocktal": (28, 29, 1, 0),
    "mecha": (24, 25, 1, 0),
    "kaelesh": (27, 28, 1, 0),
}

_TIER2: dict[str, tuple[int, int, int, int]] = {
    "humans": (50, 51, 5, 8),
    "rocktal": (51, 52, 5, 7),
    "mecha": (48, 49, 5, 6),
    "kaelesh": (49, 50, 5, 8),
}


def _int(value: Any, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def normalize_lf_tier(raw: Any) -> str:
    text = str(raw or "").strip().lower()
    if text in TIERS:
        return text
    return ""


def preset_caps(tier: str, race: str | None) -> dict[str, int] | None:
    """Sufity z presetu. None gdy tier pusty / nieznany."""
    key = normalize_lf_tier(tier)
    if key == "off":
        return {"housing": 0, "food": 0, "lab": 0, "t2": 0}
    if key == "start":
        h, f, lab, t2 = _START
        return {"housing": h, "food": f, "lab": lab, "t2": t2}
    table = _TIER1 if key == "tier1" else _TIER2 if key == "tier2" else None
    if table is None:
        return None
    row = table.get(str(race or "").strip().lower())
    if row is None:
        # Bez rasy nie da się dobrać T1/T2 — startowe 21/22 jako zapas.
        h, f, lab, t2 = _START
        return {"housing": h, "food": f, "lab": lab, "t2": t2}
    h, f, lab, t2 = row
    return {"housing": h, "food": f, "lab": lab, "t2": t2}


def _manual_caps(planet: Any) -> dict[str, int]:
    housing = max(0, _int(getattr(planet, "lf_target_housing", 50), 50))
    lab = max(0, _int(getattr(planet, "lf_target_lab", 5), 5))
    t2 = max(0, _int(getattr(planet, "lf_target_t2", 7), 7))
    return {"housing": housing, "food": housing + 1, "lab": lab, "t2": t2}


def effective_lf_caps(planet: Any) -> dict[str, Any]:
    """
    Sufity, których używa planer.
    enabled=False przy off albo gdy nie ma nic do budowania.
    """
    tier = normalize_lf_tier(getattr(planet, "lf_target_tier", ""))
    override = bool(getattr(planet, "lf_caps_override", False))
    race = getattr(planet, "lf_race", None)
    if tier == "off" and not override:
        return {
            "tier": "off",
            "enabled": False,
            "override": False,
            "housing": 0,
            "food": 0,
            "lab": 0,
            "t2": 0,
        }
    if override or not tier:
        caps = _manual_caps(planet)
        enabled = True
        if tier == "off" and override:
            enabled = True
        return {
            "tier": tier,
            "enabled": enabled,
            "override": override or not tier,
            **caps,
        }
    preset = preset_caps(tier, race) or _manual_caps(planet)
    return {
        "tier": tier,
        "enabled": True,
        "override": False,
        **preset,
    }


def lf_auto_enabled(planet: Any) -> bool:
    caps = effective_lf_caps(planet)
    return bool(caps.get("enabled"))
