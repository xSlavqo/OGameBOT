"""Etap 2: embedy Discord — kind → tytuł/kolor, filtry kategorii, alert zawsze."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.integrations.discord.embeds import (
    KIND_META,
    build_embed_spec,
    clean_discord_text,
    discord_kind_allowed,
    normalize_kind,
)

EXPECTED = {
    "wave": ("Ekspedycje — wysłano falę", 0x3B82F6),
    "loot": ("Łup fali", 0x22C55E),
    "daily": ("Podsumowanie dnia", 0xEAB308),
    "discovery": ("Odkrycia Form Życia", 0xA855F7),
    "dispatch": ("Dosył / Zwózka / Hub", 0x06B6D4),
    "system": ("System", 0x64748B),
    "warn": ("Ostrzeżenie", 0xF59E0B),
    "alert": ("ALARM / ATAK / Alarmowy FS", 0xEF4444),
    "error": ("Błąd bota", 0xDC2626),
}


def test_each_kind_maps_to_embed() -> None:
    begin_test_settings()
    for kind, (title, color) in EXPECTED.items():
        spec = build_embed_spec(
            kind,
            "[USER] treść testowa",
            fields={"Pole": "wartość"},
            ping=(kind in ("alert", "error")),
            is_error=(kind == "error"),
        )
        assert spec["kind"] == kind, spec
        assert title in spec["title"], spec
        assert spec["color"] == color, spec
        assert spec["description"] == "treść testowa", spec
        assert "[USER]" not in spec["description"]
        assert "[USER]" not in spec["title"]
        assert spec["fields"] and spec["fields"][0]["name"] == "Pole"
        assert spec["footer"]
        if kind == "error":
            assert "logs/errors.log" in spec["footer"], spec
            assert spec["ping"] is True
        if kind == "alert":
            assert spec["ping"] is True
        if kind not in ("alert", "error"):
            assert spec["ping"] is False


def test_unknown_kind_fallback_no_raw_user() -> None:
    begin_test_settings()
    spec = build_embed_spec("nieznany", "[USER] coś poszło")
    assert spec["kind"] == "system", spec
    assert "System" in spec["title"]
    assert spec["description"] == "coś poszło"
    assert "[USER]" not in spec["title"]
    assert "[USER]" not in spec["description"]
    assert clean_discord_text("[USER] abc") == "abc"
    assert normalize_kind("") == "system"
    assert normalize_kind("wave") == "wave"


def test_filters_and_alert_always_on() -> None:
    begin_test_settings()
    flags_off = {
        "discord_notify_expeditions": False,
        "discord_notify_discovery": False,
        "discord_notify_dispatch": False,
        "discord_notify_system": False,
        "discord_notify_warnings": False,
        "discord_notify_errors": False,
    }
    for kind in ("wave", "loot", "daily"):
        assert discord_kind_allowed(kind, flags_off) is False, kind
    assert discord_kind_allowed("discovery", flags_off) is False
    assert discord_kind_allowed("dispatch", flags_off) is False
    assert discord_kind_allowed("system", flags_off) is False
    assert discord_kind_allowed("warn", flags_off) is False
    assert discord_kind_allowed("error", flags_off) is False
    assert discord_kind_allowed("alert", flags_off) is True
    assert discord_kind_allowed("alert", {}) is True

    flags_one = dict(flags_off)
    flags_one["discord_notify_expeditions"] = True
    assert discord_kind_allowed("wave", flags_one) is True
    assert discord_kind_allowed("loot", flags_one) is True
    assert discord_kind_allowed("daily", flags_one) is True
    assert discord_kind_allowed("discovery", flags_one) is False

    flags_disc = dict(flags_off)
    flags_disc["discord_notify_discovery"] = True
    assert discord_kind_allowed("discovery", flags_disc) is True

    flags_disp = dict(flags_off)
    flags_disp["discord_notify_dispatch"] = True
    assert discord_kind_allowed("dispatch", flags_disp) is True

    flags_sys = dict(flags_off)
    flags_sys["discord_notify_system"] = True
    assert discord_kind_allowed("system", flags_sys) is True
    assert discord_kind_allowed("nieznany", flags_sys) is True

    flags_warn = dict(flags_off)
    flags_warn["discord_notify_warnings"] = True
    assert discord_kind_allowed("warn", flags_warn) is True

    flags_err = dict(flags_off)
    flags_err["discord_notify_errors"] = True
    assert discord_kind_allowed("error", flags_err) is True

    for key in KIND_META:
        meta = KIND_META[key]
        assert meta["title"]
        assert meta["color"]


def main() -> None:
    test_each_kind_maps_to_embed()
    test_unknown_kind_fallback_no_raw_user()
    test_filters_and_alert_always_on()
    print("OK: embedy Discord — kind, fallback, filtry, alert zawsze")


if __name__ == "__main__":
    main()
