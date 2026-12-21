"""Lokalna wersja z pliku VERSION."""

from __future__ import annotations

from pathlib import Path

from backend.bot.core.state.settings import BUNDLE_DIR, PROJECT_DIR


def read_version() -> str:
    path = BUNDLE_DIR / "VERSION"
    if not path.is_file():
        path = PROJECT_DIR / "VERSION"
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"
    if not text:
        return "0.0.0"
    return text.splitlines()[0].strip().lstrip("v") or "0.0.0"
