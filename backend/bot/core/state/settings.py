"""
Ustawienia bota — config/settings.json (każdy odczyt ze świeżego pliku).

Użycie: settings.lobby_url  /  settings.cdp_port = 9223
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .json_io import load_file, save_file_atomic
from .store import get_data, save_data

# OGameBOT/: backend/bot/core/state/settings.py → parents[4]
PROJECT_DIR = Path(__file__).resolve().parents[4]
CONFIG_DIR = PROJECT_DIR / "config"
CONFIG_PATH = CONFIG_DIR / "settings.json"


_DEFAULTS: dict[str, Any] = {
    # Lobby OGame (start Chrome)
    "lobby_url": "https://lobby.ogame.gameforge.com/pl_PL/",
    # Chrome + CDP (osobny profil i port od Plemion)
    "chrome_path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    "chrome_profile_dir": "chrome-ogame-profil",
    "cdp_url": "http://127.0.0.1:9223",
    "cdp_port": 9223,
    # Wybór konta w lobby (nazwa uniwersum z listy, np. West)
    "universe_name": "",
    # Opcjonalnie: doprecyzuj gracza gdy kilka kont na tym samym uni
    "preferred_player": "",
    # Host po wejściu, np. s278-pl — uzupełniane automatycznie z URL
    "universe_host": "",
    # Ekspedycje
    "expedition_enabled": True,
    # Autobudowa (ROI + kliknięcie zielonych strzałek / satelit)
    "autobuild_enabled": False,
    # Formy Życia: budowa / badania już wybranych technologii
    "lf_build_enabled": False,
    # Limit budżetu FŻ z dostępnej puli huba (%)
    "lf_budget_pct": 20,
    # Autobadania: plan +1/+5, klik tylko przy wolnym labie
    "autoresearch_enabled": False,
    # Autobadanie 3:2:1, gdy ręczna kolejka badań jest pusta
    "auto_research_enabled": False,
    "auto_research_max_hours": 24.0,
    # 0 = wyłączone. Napędy domyślnie 0 (deuter). MSBN (123) nie ma ręcznego limitu.
    "auto_research_max_levels": {
        "106": 16,
        "108": 99,
        "109": 18,
        "110": 18,
        "111": 18,
        "113": 18,
        "114": 99,
        "115": 0,
        "117": 0,
        "118": 0,
        "120": 12,
        "121": 5,
        "122": 99,
        "124": 99,
        "199": 0,
    },
    # ROI: nanity twardo, gdy czas następnej kopalni > N minut (0 = tylko spłata)
    "roi_nanite_eco_min_m": 300,
    # Sufit zwrotu kopalń w dniach: następny poziom tylko gdy zwrot ≤ N
    "eco_roi_max_days": 60,
    # Oś: krok „czeka na dosył”, gdy planeta sama nie uzbiera w tylu godzinach
    "axis_wait_dosyl_h": 48,
    # Id planet: plan się liczy, bot nie dodaje do kolejki.
    "autobuild_paused_planets": [],
    "expedition_slots_limit": 1,
    "expedition_resend_min_m": 1.0,
    "expedition_resend_max_m": 2.0,
    "expedition_home_planet_id": "",
    # Dosył: włącznik. Hub zawsze z ciągłego FS (current_fs_hub_id).
    "dispatch_enabled": False,
    # Id planet: bez dosyłu (ptaszek na karcie Dosył).
    "dispatch_paused_planets": [],
    "dispatch_reserve_metal": 0,
    "dispatch_reserve_crystal": 0,
    "dispatch_reserve_deuterium": 0,
    # Pakowanie dosyłu: min. okno budowy (minuty) i próg magazynu (%)
    "dispatch_pack_horizon_m": 120,
    "dispatch_pack_storage_pct": 80,
    # Dosył może wylądować najwyżej tyle sekund przed końcem kolejki.
    "dispatch_early_arrival_max_s": 300,
    # skład ekspo: input name → off | one (×1) | split (stock÷sloty)
    "expedition_ships": {
        "transporterSmall": "split",
        "transporterLarge": "split",
        "fighterLight": "split",
        "espionageProbe": "one",
    },
    # legacy (migracja w resolve_ship_modes) — zostawione dla starych plików
    "expedition_allow_ships": {
        "small_cargo": True,
        "large_cargo": True,
        "light_fighter": True,
    },
    "expedition_send_probe": True,
    "expedition_send_explorer": False,
    "expedition_speed_percent": 100,
    "expedition_duration_h": 1,
    # max ekspo na ten sam układ :16 — potem najbliższy układ obok
    "expedition_per_system": 2,
    "expedition_wake_min_s": 3.0,
    "expedition_wake_max_s": 15.0,
    # pauza między kolejnymi flotami w tej samej fali (sekundy)
    "expedition_between_min_s": 2.0,
    "expedition_between_max_s": 2.0,
    # jednorazowy skan skrzynki ekspo (test / dogonienie historii) — po skanie bot wyłącza
    "expedition_scan_messages_now": False,
    # cap ładowni split MT/DT: baza z Top 1, bonus FŻ w %
    "expedition_use_cargo_cap": True,
    # zapas, gdy ranking TOP1 jeszcze nieodczytany
    "expedition_top1_points": 100000000,
    # Skan rankingu TOP1. Wyłączone = cel ładowni z najwyższego progu.
    "expedition_top1_scan": False,
    "expedition_lf_resource_bonus_pct": 0.0,
    # jednorazowy skan zakładki Badania — po skanie bot wyłącza
    "research_scan_now": False,
    # Dosył pod lab: hub wysyła surowce na badania, gdy klik badań jest włączony
    "research_hub_enabled": False,
    "research_lab_planet_id": "",
    # jednorazowy skan overlay Ustawienia serwera — po skanie bot wyłącza
    "universe_scan_now": False,
    # jednorazowy skan Form Życia wybranej planety — po skanie bot wyłącza
    "lf_scan_now": False,
    # Eventbox: cykliczne getAjaxEventbox (minuty)
    "eventbox_interval_min_m": 10.0,
    "eventbox_interval_max_m": 15.0,
    "eventbox_alert_min_m": 1.0,
    "eventbox_alert_max_m": 3.0,
    "attack_ping_repeat_m": 3.0,
    # Odkrycia Form Życia (misja 18) — domyślnie wyłączone
    "lf_discovery_enabled": False,
    "lf_discovery_origin_id": "auto",
    "lf_discovery_max_slots": 15,
    "lf_discovery_dispatch_reserve_pct": 50,
    # Ciągły FS: Stacjonuj 10% między księżycem ekspo a najbliższym księżycem
    "continuous_fs_enabled": False,
    "continuous_fs_expo_moon_id": "",
    "continuous_fs_speed_percent": 10,
    "continuous_fs_expo_waves": 4,
    "continuous_fs_partner_deut": 500000,
    # Zbiórka FS: rezerwa statków per miejsce {place_id: {ship_id: n}}. Puste = 200 sond.
    "fs_gather_reserves": {},
    # Zbiórka auto: plan zawsze, wysyłka tylko gdy włączone.
    "fs_gather_auto": True,
    # Alarmowy FS: ucieczka przed atakiem / ACS / niszcz
    "alarm_fs_enabled": True,
    "alarm_fs_lead_min_m": 3,
    "alarm_fs_lead_max_m": 7,
    "alarm_fs_max_flight_h": 5.0,
    # Autostart bota przy uruchomieniu panelu / tray
    "bot_autostart_on_gui_launch": True,
    "bot_autostart_delay_s": 1,
    # Discord: kategorie powiadomień (alert ATAK/FS zawsze włączony)
    "discord_notify_expeditions": True,
    "discord_notify_discovery": True,
    "discord_notify_dispatch": True,
    "discord_notify_system": True,
    "discord_notify_warnings": True,
    "discord_notify_errors": True,
}

_ensured = False
# Testy: kopia _DEFAULTS w pamięci. None = zwykły odczyt z settings.json.
_test_store: dict[str, Any] | None = None


def begin_test_settings() -> None:
    """Testy: własne ustawienia z wartości domyślnych, bez ruszania settings.json."""
    global _test_store
    _test_store = copy.deepcopy(_DEFAULTS)


def test_settings_active() -> bool:
    return _test_store is not None


def resolve_path(value: str | Path) -> Path:
    """Ścieżka absolutna albo względem PROJECT_DIR."""
    path = Path(value)
    if path.is_absolute():
        return path
    return PROJECT_DIR / path


def as_bool(value: Any, default: bool = False) -> bool:
    """Bool z configu (bool(\"false\") nie może stać się True)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("1", "true", "yes", "on", "tak"):
            return True
        if text in ("0", "false", "no", "off", "nie", ""):
            return False
    return bool(default)


def _ensure_config_file() -> Path:
    """Uzupełnij brakujące klucze w settings.json (bez kasowania Twoich wartości)."""
    global _ensured
    if _ensured and CONFIG_PATH.is_file():
        return CONFIG_PATH
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    raw = load_file(CONFIG_PATH)
    if not isinstance(raw, dict):
        raw = {}
    merged = dict(_DEFAULTS)
    for key in _DEFAULTS:
        if key in raw:
            merged[key] = raw[key]
    # pierwszy raz: zbuduj expedition_ships ze starych allow/probe/explorer
    if "expedition_ships" not in raw:
        from backend.bot.game.expeditions.compose import resolve_ship_modes

        merged["expedition_ships"] = resolve_ship_modes(
            expedition_ships=None,
            allow_ships=raw.get("expedition_allow_ships"),
            send_probe=bool(raw.get("expedition_send_probe", True)),
            send_explorer=bool(raw.get("expedition_send_explorer", False)),
        )
    levels = merged.get("auto_research_max_levels")
    if isinstance(levels, dict) and "123" in levels:
        levels = dict(levels)
        levels.pop("123", None)
        merged["auto_research_max_levels"] = levels
    cleaned = {k: v for k, v in merged.items() if k in _DEFAULTS}
    if raw != cleaned:
        save_file_atomic(CONFIG_PATH, cleaned)
    _ensured = True
    return CONFIG_PATH


class Settings:
    """Fasada: settings.name → świeży odczyt z settings.json."""

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_") or name not in _DEFAULTS:
            raise AttributeError(f"nieznane ustawienie: {name}")
        if _test_store is not None:
            value = _test_store.get(name, _DEFAULTS[name])
        else:
            path = _ensure_config_file()
            value = get_data(path, name, _DEFAULTS[name])
        if isinstance(_DEFAULTS[name], bool):
            return as_bool(value, bool(_DEFAULTS[name]))
        if isinstance(value, (dict, list)):
            return copy.deepcopy(value)
        return value

    def __setattr__(self, name: str, value: Any) -> None:
        if name.startswith("_"):
            object.__setattr__(self, name, value)
            return
        if name not in _DEFAULTS:
            raise AttributeError(f"nieznane ustawienie: {name}")
        if _test_store is not None:
            stored = copy.deepcopy(value) if isinstance(value, (dict, list)) else value
            _test_store[name] = stored
            return
        path = _ensure_config_file()
        save_data(path, name, value)


settings = Settings()
