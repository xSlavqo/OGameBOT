"""Jedno źródło id aktywnego huba dosyłu. Bez schedule / dispatch / autobuild."""

from __future__ import annotations

from typing import Any


def get_active_hub_id(account: Any, settings: Any) -> str:
    """
    Id huba do planu i wysyłki.
    Na razie: ustawiony dispatch_hub_id. Auto-wybór po FS — osobny krok później.
    """
    del account
    return str(getattr(settings, "dispatch_hub_id", "") or "").strip()
