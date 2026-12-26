"""Budowa specyfikacji embedów Discord — bez wysyłki, łatwe do testów."""

from __future__ import annotations

from datetime import datetime
from typing import Any

KIND_META: dict[str, dict[str, Any]] = {
    "wave": {
        "title": "Ekspedycje — wysłano falę",
        "icon": "🚀",
        "color": 0x3B82F6,
        "setting": "discord_notify_expeditions",
    },
    "loot": {
        "title": "Łup fali",
        "icon": "💰",
        "color": 0x22C55E,
        "setting": "discord_notify_expeditions",
    },
    "daily": {
        "title": "Podsumowanie dnia",
        "icon": "📅",
        "color": 0xEAB308,
        "setting": "discord_notify_expeditions",
    },
    "discovery": {
        "title": "Odkrycia Form Życia",
        "icon": "🧬",
        "color": 0xA855F7,
        "setting": "discord_notify_discovery",
    },
    "dispatch": {
        "title": "Dosył / Zwózka / Hub",
        "icon": "📦",
        "color": 0x06B6D4,
        "setting": "discord_notify_dispatch",
    },
    "system": {
        "title": "System",
        "icon": "⚙️",
        "color": 0x64748B,
        "setting": "discord_notify_system",
    },
    "warn": {
        "title": "Ostrzeżenie",
        "icon": "⚠️",
        "color": 0xF59E0B,
        "setting": "discord_notify_warnings",
    },
    "alert": {
        "title": "ALARM / ATAK / Alarmowy FS",
        "icon": "🚨",
        "color": 0xEF4444,
        "setting": None,
    },
    "error": {
        "title": "Błąd bota",
        "icon": "❌",
        "color": 0xDC2626,
        "setting": "discord_notify_errors",
    },
}

NOTIFY_SETTING_KEYS: tuple[str, ...] = (
    "discord_notify_expeditions",
    "discord_notify_discovery",
    "discord_notify_dispatch",
    "discord_notify_system",
    "discord_notify_warnings",
    "discord_notify_errors",
)


def normalize_kind(kind: str, *, is_error: bool = False) -> str:
    key = str(kind or "").strip().lower()
    if is_error:
        return "error"
    if key in KIND_META:
        return key
    return "system"


def clean_discord_text(message: str) -> str:
    text = str(message or "").strip()
    if text.startswith("[USER]"):
        text = text[6:].strip()
    text = text.replace("[USER]", "").strip()
    return text.replace("**", "").strip()


def discord_kind_allowed(kind: str, flags: dict[str, Any] | None = None) -> bool:
    """alert zawsze przechodzi. Pozostałe kategorie wg discord_notify_*."""
    resolved = normalize_kind(kind)
    if resolved == "alert":
        return True
    setting = KIND_META[resolved]["setting"]
    if not setting:
        return True
    if flags is not None:
        if setting not in flags:
            return True
        return bool(flags.get(setting))
    try:
        from backend.bot.core.state.settings import settings

        return bool(getattr(settings, setting, True))
    except Exception:
        return True


def build_embed_spec(
    kind: str,
    message: str,
    *,
    fields: dict[str, Any] | None = None,
    ping: bool = False,
    is_error: bool = False,
    when: datetime | None = None,
) -> dict[str, Any]:
    """Słownik embeda: tytuł, kolor, opis, pola, stopka. Nigdy surowy [USER]."""
    resolved = normalize_kind(kind, is_error=is_error)
    meta = KIND_META[resolved]
    stamp = (when or datetime.now()).strftime("%H:%M:%S")
    footer = stamp
    if resolved == "error":
        footer = f"{stamp} · Szczegóły w logs/errors.log"

    field_rows: list[dict[str, Any]] = []
    raw_fields = fields if isinstance(fields, dict) else {}
    for name, value in raw_fields.items():
        label = str(name or "").strip()
        body = clean_discord_text(str(value if value is not None else ""))
        if not label or not body:
            continue
        field_rows.append({"name": label[:256], "value": body[:1024], "inline": True})

    want_ping = bool(ping) and resolved in ("alert", "error")
    description = clean_discord_text(message)[:3900] or "—"
    return {
        "kind": resolved,
        "title": f"{meta['icon']} {meta['title']}",
        "color": int(meta["color"]),
        "description": description,
        "fields": field_rows,
        "footer": footer,
        "ping": want_ping,
    }
