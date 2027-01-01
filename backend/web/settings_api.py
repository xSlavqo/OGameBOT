"""Odczyt / zapis ustawień dla panelu WWW (wpis = zapis)."""

from __future__ import annotations

from typing import Any

from backend.bot.core.state.settings import as_bool, settings

# Klucze widoczne w panelu (bez legacy allow/probe/explorer).
EDITABLE_KEYS: tuple[str, ...] = (
    "lobby_url",
    "chrome_path",
    "chrome_profile_dir",
    "cdp_url",
    "cdp_port",
    "account_user",
    "account_password",
    "universe_name",
    "preferred_player",
    "universe_host",
    "expedition_enabled",
    "autobuild_enabled",
    "lf_build_enabled",
    "lf_budget_pct",
    "autoresearch_enabled",
    "auto_research_enabled",
    "auto_research_max_hours",
    "auto_research_max_levels",
    "autobuild_paused_planets",
    "roi_nanite_eco_min_m",
    "expedition_slots_limit",
    "expedition_resend_min_m",
    "expedition_resend_max_m",
    "expedition_home_planet_id",
    "dispatch_enabled",
    "dispatch_hub_id",
    "hub_mode",
    "hub_auto_sweep_enabled",
    "dispatch_paused_planets",
    "dispatch_reserve_metal",
    "dispatch_reserve_crystal",
    "dispatch_reserve_deuterium",
    "dispatch_pack_horizon_m",
    "expedition_ships",
    "expedition_speed_percent",
    "expedition_duration_h",
    "expedition_per_system",
    "expedition_wake_min_s",
    "expedition_wake_max_s",
    "expedition_between_min_s",
    "expedition_between_max_s",
    "expedition_scan_messages_now",
    "expedition_top1_scan",
    "research_scan_now",
    "research_hub_enabled",
    "research_lab_planet_id",
    "universe_scan_now",
    "eventbox_interval_min_m",
    "eventbox_interval_max_m",
    "eventbox_alert_min_m",
    "eventbox_alert_max_m",
    "attack_ping_repeat_m",
    "lf_discovery_enabled",
    "lf_discovery_origin_id",
    "lf_discovery_max_slots",
    "lf_discovery_dispatch_reserve_pct",
    "continuous_fs_enabled",
    "continuous_fs_expo_moon_id",
    "continuous_fs_speed_percent",
    "continuous_fs_expo_waves",
    "continuous_fs_partner_deut",
    "fs_gather_reserves",
    "fs_gather_auto",
    "alarm_fs_enabled",
    "alarm_fs_lead_min_m",
    "alarm_fs_lead_max_m",
    "alarm_fs_max_flight_h",
    "bot_autostart_on_gui_launch",
    "bot_autostart_delay_s",
    "discord_notify_expeditions",
    "discord_notify_discovery",
    "discord_notify_dispatch",
    "discord_notify_system",
    "discord_notify_warnings",
    "discord_notify_errors",
    "discord_token",
    "discord_log_channel_id",
)


def _auto_research_levels_payload() -> dict[str, int]:
    from backend.bot.game.account.research_plan import auto_max_levels

    return {str(key): int(val) for key, val in auto_max_levels().items()}


def _roi_nanite_eco_min_m() -> int:
    from backend.bot.game.calc.roi import clamp_nanite_eco_min_m

    return clamp_nanite_eco_min_m(settings.roi_nanite_eco_min_m)


def get_settings_payload() -> dict[str, Any]:
    from backend.bot.game.expeditions.compose import resolve_ship_modes, ship_catalog

    modes = resolve_ship_modes(
        expedition_ships=settings.expedition_ships,
        allow_ships=settings.expedition_allow_ships,
        send_probe=bool(settings.expedition_send_probe),
        send_explorer=bool(settings.expedition_send_explorer),
    )
    values: dict[str, Any] = {
        "lobby_url": str(settings.lobby_url or ""),
        "chrome_path": str(settings.chrome_path or ""),
        "chrome_profile_dir": str(settings.chrome_profile_dir or ""),
        "cdp_url": str(settings.cdp_url or ""),
        "cdp_port": int(settings.cdp_port or 9223),
        "account_user": str(settings.account_user or ""),
        "account_password": str(settings.account_password or ""),
        "universe_name": str(settings.universe_name or ""),
        "preferred_player": str(settings.preferred_player or ""),
        "universe_host": str(settings.universe_host or ""),
        "expedition_enabled": bool(settings.expedition_enabled),
        "autobuild_enabled": bool(settings.autobuild_enabled),
        "lf_build_enabled": bool(getattr(settings, "lf_build_enabled", False)),
        "lf_budget_pct": int(getattr(settings, "lf_budget_pct", 20) or 20),
        "autoresearch_enabled": bool(getattr(settings, "autoresearch_enabled", False)),
        "auto_research_enabled": bool(getattr(settings, "auto_research_enabled", False)),
        "auto_research_max_hours": float(getattr(settings, "auto_research_max_hours", 24.0) or 0),
        "auto_research_max_levels": _auto_research_levels_payload(),
        "roi_nanite_eco_min_m": _roi_nanite_eco_min_m(),
        "autobuild_paused_planets": [
            str(x) for x in (settings.autobuild_paused_planets or []) if str(x).strip()
        ],
        "expedition_slots_limit": int(settings.expedition_slots_limit or 0),
        "expedition_resend_min_m": float(settings.expedition_resend_min_m or 1),
        "expedition_resend_max_m": float(settings.expedition_resend_max_m or 2),
        "expedition_home_planet_id": str(settings.expedition_home_planet_id or ""),
        "dispatch_enabled": bool(settings.dispatch_enabled),
        "dispatch_hub_id": str(settings.dispatch_hub_id or ""),
        "hub_mode": str(getattr(settings, "hub_mode", "auto") or "auto"),
        "hub_auto_sweep_enabled": bool(getattr(settings, "hub_auto_sweep_enabled", True)),
        "dispatch_paused_planets": [
            str(x) for x in (settings.dispatch_paused_planets or []) if str(x).strip()
        ],
        "dispatch_reserve_metal": int(getattr(settings, "dispatch_reserve_metal", 0) or 0),
        "dispatch_reserve_crystal": int(getattr(settings, "dispatch_reserve_crystal", 0) or 0),
        "dispatch_reserve_deuterium": int(getattr(settings, "dispatch_reserve_deuterium", 0) or 0),
        "dispatch_pack_horizon_m": int(getattr(settings, "dispatch_pack_horizon_m", 120) or 120),
        "expedition_ships": modes,
        "expedition_speed_percent": int(settings.expedition_speed_percent or 100),
        "expedition_duration_h": int(settings.expedition_duration_h or 1),
        "expedition_per_system": int(settings.expedition_per_system or 2),
        "expedition_wake_min_s": float(settings.expedition_wake_min_s or 3),
        "expedition_wake_max_s": float(settings.expedition_wake_max_s or 15),
        "expedition_between_min_s": float(settings.expedition_between_min_s or 2),
        "expedition_between_max_s": float(settings.expedition_between_max_s or 2),
        "expedition_scan_messages_now": bool(settings.expedition_scan_messages_now),
        "expedition_top1_scan": bool(getattr(settings, "expedition_top1_scan", False)),
        "research_scan_now": bool(settings.research_scan_now),
        "research_hub_enabled": bool(getattr(settings, "research_hub_enabled", False)),
        "research_lab_planet_id": str(getattr(settings, "research_lab_planet_id", "") or ""),
        "universe_scan_now": bool(settings.universe_scan_now),
        "eventbox_interval_min_m": float(settings.eventbox_interval_min_m or 10),
        "eventbox_interval_max_m": float(settings.eventbox_interval_max_m or 15),
        "eventbox_alert_min_m": float(settings.eventbox_alert_min_m or 1),
        "eventbox_alert_max_m": float(settings.eventbox_alert_max_m or 3),
        "attack_ping_repeat_m": float(settings.attack_ping_repeat_m or 3),
        "lf_discovery_enabled": bool(getattr(settings, "lf_discovery_enabled", False)),
        "lf_discovery_origin_id": str(getattr(settings, "lf_discovery_origin_id", "auto") or "auto"),
        "lf_discovery_max_slots": int(getattr(settings, "lf_discovery_max_slots", 15) or 15),
        "lf_discovery_dispatch_reserve_pct": int(
            getattr(settings, "lf_discovery_dispatch_reserve_pct", 50) or 50
        ),
        "continuous_fs_enabled": bool(getattr(settings, "continuous_fs_enabled", False)),
        "continuous_fs_expo_moon_id": str(getattr(settings, "continuous_fs_expo_moon_id", "") or ""),
        "continuous_fs_speed_percent": int(getattr(settings, "continuous_fs_speed_percent", 10) or 10),
        "continuous_fs_expo_waves": int(getattr(settings, "continuous_fs_expo_waves", 4) or 4),
        "continuous_fs_partner_deut": int(getattr(settings, "continuous_fs_partner_deut", 500000) or 500000),
        "fs_gather_reserves": dict(getattr(settings, "fs_gather_reserves", None) or {}),
        "fs_gather_auto": bool(getattr(settings, "fs_gather_auto", True)),
        "alarm_fs_enabled": bool(settings.alarm_fs_enabled),
        "alarm_fs_lead_min_m": float(settings.alarm_fs_lead_min_m or 3),
        "alarm_fs_lead_max_m": float(settings.alarm_fs_lead_max_m or 7),
        "alarm_fs_max_flight_h": float(settings.alarm_fs_max_flight_h or 5.0),
        "bot_autostart_on_gui_launch": bool(settings.bot_autostart_on_gui_launch),
        "bot_autostart_delay_s": int(settings.bot_autostart_delay_s or 1),
        "discord_notify_expeditions": bool(getattr(settings, "discord_notify_expeditions", True)),
        "discord_notify_discovery": bool(getattr(settings, "discord_notify_discovery", True)),
        "discord_notify_dispatch": bool(getattr(settings, "discord_notify_dispatch", True)),
        "discord_notify_system": bool(getattr(settings, "discord_notify_system", True)),
        "discord_notify_warnings": bool(getattr(settings, "discord_notify_warnings", True)),
        "discord_notify_errors": bool(getattr(settings, "discord_notify_errors", True)),
    }
    from backend.integrations.discord import get_discord_settings

    values.update(get_discord_settings())
    return {
        "ok": True,
        "values": values,
        "ship_catalog": ship_catalog(),
    }


def apply_settings_patch(body: dict[str, Any]) -> dict[str, Any]:
    """Zapisz podane klucze. Zwraca {ok, message, values?}."""
    if not isinstance(body, dict):
        return {"ok": False, "message": "zły JSON"}

    # UI czasem wysyła {patch: {...}}
    if "patch" in body and isinstance(body.get("patch"), dict):
        body = body["patch"]

    changed: list[str] = []
    for key, raw in body.items():
        if key not in EDITABLE_KEYS:
            continue
        try:
            _apply_one(key, raw)
            changed.append(key)
        except (TypeError, ValueError) as exc:
            return {"ok": False, "message": f"{key}: {exc}"}

    if not changed:
        return {"ok": False, "message": "brak znanych kluczy"}
    if any(str(key).startswith("expedition_") or key == "continuous_fs_expo_moon_id" for key in changed):
        try:
            from backend.bot.game.expeditions.need import refresh_expo_need

            refresh_expo_need()
        except Exception:
            pass
    return {"ok": True, "message": "zapisano", "changed": changed}


def _apply_one(key: str, raw: Any) -> None:
    if key == "cdp_port":
        settings.cdp_port = max(1, min(65535, int(raw or 9223)))
        return
    if key == "expedition_enabled":
        settings.expedition_enabled = as_bool(raw, True)
        return
    if key == "dispatch_enabled":
        settings.dispatch_enabled = as_bool(raw, False)
        return
    if key == "autobuild_enabled":
        settings.autobuild_enabled = as_bool(raw, False)
        return
    if key == "lf_build_enabled":
        settings.lf_build_enabled = as_bool(raw, False)
        return
    if key == "lf_budget_pct":
        settings.lf_budget_pct = max(0, min(100, int(raw or 20)))
        return
    if key == "autoresearch_enabled":
        settings.autoresearch_enabled = as_bool(raw, False)
        return
    if key == "auto_research_enabled":
        settings.auto_research_enabled = as_bool(raw, False)
        return
    if key == "auto_research_max_hours":
        settings.auto_research_max_hours = max(0.0, float(raw or 0))
        return
    if key == "auto_research_max_levels":
        from backend.bot.game.account.research_plan import auto_max_levels, default_auto_levels
        from backend.bot.game.calc.data import RESEARCH

        merged = default_auto_levels()
        current = auto_max_levels()
        for item_id, value in current.items():
            merged[str(item_id)] = int(value)
        rows = raw if isinstance(raw, dict) else {}
        for key_id, value in rows.items():
            try:
                item_id = int(key_id)
            except (TypeError, ValueError):
                continue
            if item_id not in RESEARCH:
                continue
            try:
                merged[str(item_id)] = max(0, int(value))
            except (TypeError, ValueError):
                continue
        settings.auto_research_max_levels = merged
        return
    if key == "roi_nanite_eco_min_m":
        from backend.bot.game.calc.roi import clamp_nanite_eco_min_m

        settings.roi_nanite_eco_min_m = clamp_nanite_eco_min_m(raw)
        return
    if key == "autobuild_paused_planets":
        ids: list[str] = []
        seen: set[str] = set()
        rows = raw if isinstance(raw, (list, tuple)) else []
        for item in rows:
            pid = str(item or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            ids.append(pid)
        settings.autobuild_paused_planets = ids
        return
    if key == "dispatch_paused_planets":
        ids: list[str] = []
        seen: set[str] = set()
        rows = raw if isinstance(raw, (list, tuple)) else []
        for item in rows:
            pid = str(item or "").strip()
            if not pid or pid in seen:
                continue
            seen.add(pid)
            ids.append(pid)
        settings.dispatch_paused_planets = ids
        return
    if key == "expedition_scan_messages_now":
        settings.expedition_scan_messages_now = as_bool(raw, False)
        return
    if key == "expedition_top1_scan":
        settings.expedition_top1_scan = as_bool(raw, False)
        return
    if key == "research_scan_now":
        settings.research_scan_now = as_bool(raw, False)
        return
    if key == "research_hub_enabled":
        settings.research_hub_enabled = as_bool(raw, False)
        return
    if key == "universe_scan_now":
        settings.universe_scan_now = as_bool(raw, False)
        return
    if key == "lf_discovery_enabled":
        settings.lf_discovery_enabled = as_bool(raw, False)
        return
    if key == "lf_discovery_origin_id":
        text = str(raw if raw is not None else "auto").strip() or "auto"
        settings.lf_discovery_origin_id = text
        return
    if key == "lf_discovery_max_slots":
        settings.lf_discovery_max_slots = max(1, min(25, int(raw or 15)))
        return
    if key == "lf_discovery_dispatch_reserve_pct":
        settings.lf_discovery_dispatch_reserve_pct = max(0, min(100, int(raw or 50)))
        return
    if key == "continuous_fs_enabled":
        settings.continuous_fs_enabled = as_bool(raw, False)
        return
    if key == "continuous_fs_expo_moon_id":
        settings.continuous_fs_expo_moon_id = str(raw if raw is not None else "")
        return
    if key == "continuous_fs_speed_percent":
        n = int(raw or 10)
        n = max(10, min(100, n))
        settings.continuous_fs_speed_percent = (n // 10) * 10 or 10
        return
    if key == "continuous_fs_expo_waves":
        settings.continuous_fs_expo_waves = max(1, min(20, int(raw or 4)))
        return
    if key == "continuous_fs_partner_deut":
        settings.continuous_fs_partner_deut = max(0, int(raw or 0))
        return
    if key == "fs_gather_reserves":
        from backend.bot.game.fleet.fs_gather import save_reserves

        save_reserves(raw if isinstance(raw, dict) else {})
        return
    if key == "fs_gather_auto":
        settings.fs_gather_auto = as_bool(raw, True)
        return
    if key == "alarm_fs_enabled":
        settings.alarm_fs_enabled = as_bool(raw, True)
        return
    if key == "bot_autostart_on_gui_launch":
        settings.bot_autostart_on_gui_launch = as_bool(raw, True)
        return
    if key == "bot_autostart_delay_s":
        settings.bot_autostart_delay_s = max(1, min(600, int(raw or 1)))
        return
    if key == "expedition_slots_limit":
        settings.expedition_slots_limit = max(0, int(raw or 0))
        return
    if key in (
        "dispatch_reserve_metal",
        "dispatch_reserve_crystal",
        "dispatch_reserve_deuterium",
    ):
        setattr(settings, key, max(0, int(raw or 0)))
        return
    if key == "dispatch_pack_horizon_m":
        settings.dispatch_pack_horizon_m = max(15, min(1440, int(raw or 120)))
        return
    if key == "expedition_speed_percent":
        pct = int(raw or 100)
        settings.expedition_speed_percent = max(10, min(100, (pct // 10) * 10))
        return
    if key == "expedition_duration_h":
        settings.expedition_duration_h = max(1, min(4, int(raw or 1)))
        return
    if key == "expedition_per_system":
        settings.expedition_per_system = max(1, min(20, int(raw or 2)))
        return
    if key == "expedition_ships":
        from backend.bot.game.expeditions.compose import normalize_ship_modes

        settings.expedition_ships = normalize_ship_modes(raw)
        return
    if key in (
        "expedition_resend_min_m",
        "expedition_resend_max_m",
        "expedition_wake_min_s",
        "expedition_wake_max_s",
        "expedition_between_min_s",
        "expedition_between_max_s",
        "eventbox_interval_min_m",
        "eventbox_interval_max_m",
        "eventbox_alert_min_m",
        "eventbox_alert_max_m",
        "attack_ping_repeat_m",
        "alarm_fs_lead_min_m",
        "alarm_fs_lead_max_m",
        "alarm_fs_max_flight_h",
    ):
        setattr(settings, key, max(0.0, float(raw or 0)))
        return
    if key in (
        "lobby_url",
        "chrome_path",
        "chrome_profile_dir",
        "cdp_url",
        "account_user",
        "account_password",
        "universe_name",
        "preferred_player",
        "universe_host",
        "expedition_home_planet_id",
        "dispatch_hub_id",
        "research_lab_planet_id",
    ):
        setattr(settings, key, str(raw if raw is not None else ""))
        return
    if key == "hub_mode":
        mode = str(raw if raw is not None else "auto").strip().lower()
        settings.hub_mode = "manual" if mode == "manual" else "auto"
        return
    if key == "hub_auto_sweep_enabled":
        settings.hub_auto_sweep_enabled = as_bool(raw, True)
        return
    if key in (
        "discord_notify_expeditions",
        "discord_notify_discovery",
        "discord_notify_dispatch",
        "discord_notify_system",
        "discord_notify_warnings",
        "discord_notify_errors",
    ):
        setattr(settings, key, as_bool(raw, True))
        return
    if key == "discord_token":
        from backend.integrations.discord import save_discord_settings

        save_discord_settings(token=str(raw if raw is not None else ""))
        return
    if key == "discord_log_channel_id":
        from backend.integrations.discord import save_discord_settings

        save_discord_settings(channel_id=str(raw if raw is not None else ""))
        return
    raise ValueError("nieobsługiwany klucz")
