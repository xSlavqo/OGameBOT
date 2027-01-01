"""Etap 1: rotacja logów, cisza w ui.log, raporty :16, trwałe wave_started_at."""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

from backend.bot.log.logger import begin_test_logs

begin_test_logs()

from backend.bot.game.account import store
from backend.bot.game.account.hub_resolve import (
    _notify_hub_switch,
    reset_hub_notify_state,
)
from backend.bot.game.account.model import Account
from backend.bot.game.account.research_auto import _log_research_blocked
from backend.bot.game.expeditions import lf_reports
from backend.bot.game.expeditions import messages as expo_msg
from backend.bot.game.expeditions import reports as expo_reports
from backend.bot.game.expeditions import tick as expo_tick
from backend.bot.log.logger import attach_file_handlers, logger

PLANET_A = "11"


class _Loc:
    def __init__(self, n: int = 1) -> None:
        self._n = n

    def count(self) -> int:
        return self._n

    @property
    def first(self) -> "_Loc":
        return self


class _FakePage:
    url = "https://s285-pl.ogame.gameforge.com/game/index.php?page=ingame&component=messages"

    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def wait_for_selector(self, *args, **kwargs) -> None:
        return None

    def locator(self, _sel: str) -> _Loc:
        return _Loc(1)

    def evaluate(self, _script: str) -> list[dict]:
        return list(self._rows)


def _read(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8", errors="replace")


def _flush_logger() -> None:
    for handler in list(logger._logger.handlers):
        try:
            handler.flush()
        except Exception:
            pass


def _swap_log_dir(folder: Path):
    saved = list(logger._logger.handlers)
    for handler in saved:
        logger._logger.removeHandler(handler)
    handlers = attach_file_handlers(logger._logger, folder)
    return saved, handlers


def _restore_log_dir(saved, handlers) -> None:
    for handler in handlers.values():
        logger._logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass
    for handler in saved:
        logger._logger.addHandler(handler)


def _planet() -> dict:
    return {
        "id": PLANET_A,
        "name": "Dom",
        "galaxy": 1,
        "system": 10,
        "position": 8,
        "buildings": {"1": 30, "2": 28, "3": 24, "4": 22, "12": 8},
        "resources": {"metal": 1000, "crystal": 800, "deuterium": 400, "energy": 50},
        "temperature_max": 20,
        "resources_at": time.time(),
        "build_goals": [],
    }


def _use_temp_account() -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-log-wave-"))
    path = folder / "account.json"
    body = {
        "player_name": "Tester",
        "planets": {PLANET_A: _planet()},
        "pending_transports": {"transports": {}, "needs_sync": []},
        "moons": {},
    }
    path.write_text(json.dumps(body, indent=2), encoding="utf-8")
    store.ACCOUNT_PATH = path
    store.HUB_STOCK_LEGACY_PATH = folder / "hub_stock.json"
    store.PENDING_LEGACY_PATH = folder / "pending_transports.json"
    store.FLEET_SLOTS_LEGACY_PATH = folder / "fleet_slots.json"
    store.DISPATCH_LAST_LEGACY_PATH = folder / "dispatch_last.json"
    store.reset_account_memory()
    expo_tick._wave_state_loaded = False
    expo_tick._last_wave_saved = None
    expo_tick._blank_wave_globals()
    return path


def _use_temp_reports(rows: list[dict] | None = None) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="ogame-log-reports-"))
    path = folder / "expo_reports.json"
    path.write_text(json.dumps({"reports": rows or []}, indent=2), encoding="utf-8")
    expo_reports.REPORTS_PATH = path
    expo_reports._loaded = False
    expo_reports._reports.clear()
    expo_reports._by_id.clear()
    lf_path = folder / "lf_discovery_reports.json"
    lf_path.write_text(json.dumps({"reports": []}, indent=2), encoding="utf-8")
    lf_reports.REPORTS_PATH = lf_path
    lf_reports._loaded = False
    lf_reports._reports.clear()
    lf_reports._by_id.clear()
    return path


def _raw_msg(msg_id: str, coords: str, result: str) -> dict:
    return {
        "msg_id": msg_id,
        "result": result,
        "resources_json": "",
        "ships_json": "",
        "navigation_json": "",
        "coords": coords,
        "timestamp": str(int(time.time())),
        "date": "",
        "depletion": "0",
        "size": "0",
        "messagetype": "18" if not coords.endswith(":16") else "41",
    }


def test_log_files_split_levels_and_traceback() -> None:
    begin_test_settings()
    folder = Path(tempfile.mkdtemp(prefix="ogame-logs-"))
    saved, handlers = _swap_log_dir(folder)
    try:
        logger.debug("tylko-debug-stage1")
        logger.info("zwykle-info-stage1")
        logger.notify("zdarzenie-panelu-stage1")
        logger.warning("ostrzezenie-stage1")
        try:
            raise ValueError("boom-stage1")
        except ValueError:
            logger.error("blad-z-wyjatkiem-stage1")
        try:
            raise RuntimeError("exc-stage1")
        except RuntimeError:
            logger.exception("exception-stage1")
        _flush_logger()

        bot = _read(folder / "bot.log")
        ui = _read(folder / "ui.log")
        err = _read(folder / "errors.log")

        assert "tylko-debug-stage1" in bot, bot
        assert "zwykle-info-stage1" in bot, bot
        assert "DEBUG" in bot

        assert "tylko-debug-stage1" not in ui, ui
        assert "zwykle-info-stage1" in ui, ui
        assert "[USER] zdarzenie-panelu-stage1" in ui, ui
        assert "ostrzezenie-stage1" in ui, ui
        assert "blad-z-wyjatkiem-stage1" in ui, ui

        assert "zwykle-info-stage1" not in err, err
        assert "tylko-debug-stage1" not in err, err
        assert "ostrzezenie-stage1" in err, err
        assert "blad-z-wyjatkiem-stage1" in err, err
        assert "Traceback" in err, err
        assert "ValueError: boom-stage1" in err, err
        assert "RuntimeError: exc-stage1" in err, err
        assert "Traceback" in bot, bot
        assert "ValueError: boom-stage1" in bot, bot
    finally:
        _restore_log_dir(saved, handlers)


def test_hub_notify_dedup_and_quiet_ui() -> None:
    begin_test_settings()
    folder = Path(tempfile.mkdtemp(prefix="ogame-hub-logs-"))
    saved, handlers = _swap_log_dir(folder)
    reset_hub_notify_state()
    try:
        for _ in range(4):
            _notify_hub_switch("moon-a", "moon-b")
        _notify_hub_switch("moon-b", "moon-b")
        logger.debug("pasek-sync-debug-stage1")
        _log_research_blocked("budowa labu", time.time() + 600, time.time())
        _log_research_blocked("budowa labu", time.time() + 600, time.time())
        _flush_logger()

        ui = _read(folder / "ui.log")
        bot = _read(folder / "bot.log")
        hits = ui.count("Hub: aktywny księżyc moon-b")
        assert hits == 1, ui
        assert "pasek-sync-debug-stage1" not in ui, ui
        assert "Autobadanie: start wstrzymany" not in ui, ui
        assert "Autobadanie: start wstrzymany" in bot, bot
        assert bot.count("Autobadanie: start wstrzymany") == 1, bot
        assert "pasek-sync-debug-stage1" in bot, bot
    finally:
        reset_hub_notify_state()
        _restore_log_dir(saved, handlers)


def test_lf_reports_ignored_keep_position_16() -> None:
    begin_test_settings()
    junk = [
        {
            "msg_id": "lf-1",
            "ts": int(time.time()),
            "coords": "3:99:1",
            "result": "unknown",
            "resources": {"metal": 0, "crystal": 0, "deuterium": 0},
            "dark_matter": 0,
            "ships": {},
        },
        {
            "msg_id": "lf-8",
            "ts": int(time.time()),
            "coords": "3:99:8",
            "result": "unknown",
            "resources": {"metal": 0, "crystal": 0, "deuterium": 0},
            "dark_matter": 0,
            "ships": {},
        },
    ]
    expo = {
        "msg_id": "ex-16",
        "ts": int(time.time()),
        "coords": "3:99:16",
        "result": "resources",
        "resources": {"metal": 1000, "crystal": 0, "deuterium": 0},
        "dark_matter": 0,
        "ships": {},
    }
    path = _use_temp_reports(junk + [expo])
    loaded = expo_reports.get_all_reports()
    ids = {str(r.get("msg_id")) for r in loaded}
    assert ids == {"ex-16"}, ids
    disk = json.loads(path.read_text(encoding="utf-8"))
    disk_ids = {str(r.get("msg_id")) for r in (disk.get("reports") or [])}
    assert disk_ids == {"ex-16"}, disk_ids

    stats = expo_reports.aggregate_stats(junk + [expo], period="all")
    assert int(stats.get("reports") or 0) == 1, stats
    assert "unknown" not in (stats.get("by_result") or {}), stats

    _use_temp_reports([])
    expo_msg.human_delay = lambda *a, **k: None
    page = _FakePage(
        [
            _raw_msg("scan-lf", "3:99:4", ""),
            _raw_msg("scan-ex", "3:99:16", "nothing"),
        ]
    )
    added, _lf_added = expo_msg.scan_expedition_reports(page)
    added_ids = {str(r.get("msg_id")) for r in added}
    assert added_ids == {"scan-ex"}, added_ids
    kept = expo_reports.get_all_reports()
    kept_ids = {str(r.get("msg_id")) for r in kept}
    assert kept_ids == {"scan-ex"}, kept_ids
    assert all(str(r.get("coords") or "").endswith(":16") for r in kept)


def test_bar_storage_and_small_drift_stay_out_of_events() -> None:
    from unittest.mock import patch

    begin_test_settings()
    _use_temp_account()
    live = store.load_account()
    planet = live.planet(PLANET_A)
    assert planet is not None
    planet.recalc()
    info_logs: list[str] = []
    debug_logs: list[str] = []

    def _info(message, *args, **_kwargs):
        info_logs.append(str(message) % args if args else str(message))

    def _debug(message, *args, **_kwargs):
        debug_logs.append(str(message) % args if args else str(message))

    now = time.time()
    metal = int(planet.metal)
    crystal = int(planet.crystal)
    deuterium = int(planet.deuterium)
    cap_m = int((planet.storage or {}).get("metal") or 10_000)
    cap_k = int((planet.storage or {}).get("crystal") or 10_000)
    cap_d = int((planet.storage or {}).get("deuterium") or 10_000)

    store.correct_planet_stocks(
        PLANET_A,
        metal,
        crystal,
        deuterium,
        now=now,
        storage_metal=cap_m,
        storage_crystal=cap_k,
        storage_deuterium=cap_d,
    )
    with patch("backend.bot.game.account.store.logger.info", side_effect=_info), patch(
        "backend.bot.game.account.store.logger.debug", side_effect=_debug
    ):
        store.correct_planet_stocks(
            PLANET_A,
            metal,
            crystal,
            deuterium,
            now=now,
            storage_metal=cap_m,
            storage_crystal=cap_k,
            storage_deuterium=cap_d,
        )
    assert not any("mag." in row for row in info_logs), info_logs
    assert any("mag." in row for row in debug_logs), debug_logs

    info_logs.clear()
    debug_logs.clear()
    live = store.load_account()
    planet = live.planet(PLANET_A)
    assert planet is not None
    planet.recalc()
    hourly_m = int((planet.potential_hourly() or {}).get("metal") or 0)
    small = max(1, int(hourly_m / 60.0) - 1) if hourly_m > 60 else 50
    with patch("backend.bot.game.account.store.logger.info", side_effect=_info), patch(
        "backend.bot.game.account.store.logger.debug", side_effect=_debug
    ):
        store.correct_planet_stocks(
            PLANET_A,
            int(planet.metal) + small,
            int(planet.crystal),
            int(planet.deuterium),
            now=now,
            storage_metal=cap_m,
            storage_crystal=cap_k,
            storage_deuterium=cap_d,
        )
    assert not any("rozbieżność" in row for row in info_logs), info_logs
    assert any("rozbieżność" in row for row in debug_logs), debug_logs
    after = store.load_account().planet(PLANET_A)
    assert after is not None
    assert int(after.metal) == metal + small

    info_logs.clear()
    debug_logs.clear()
    live = store.load_account()
    planet = live.planet(PLANET_A)
    assert planet is not None
    planet.recalc()
    hourly_m = int((planet.potential_hourly() or {}).get("metal") or 0)
    big = int(hourly_m / 60.0) + 50 if hourly_m > 0 else 2_000
    with patch("backend.bot.game.account.store.logger.info", side_effect=_info), patch(
        "backend.bot.game.account.store.logger.debug", side_effect=_debug
    ):
        store.correct_planet_stocks(
            PLANET_A,
            int(planet.metal) + big,
            int(planet.crystal),
            int(planet.deuterium),
            now=now,
            storage_metal=cap_m,
            storage_crystal=cap_k,
            storage_deuterium=cap_d,
        )
        store.correct_planet_stocks(
            PLANET_A,
            int(store.load_account().planet(PLANET_A).metal),
            int(planet.crystal),
            int(planet.deuterium),
            now=now,
            storage_metal=cap_m * 2,
            storage_crystal=cap_k,
            storage_deuterium=cap_d,
        )
    assert any("rozbieżność" in row for row in info_logs), info_logs
    assert any("mag." in row for row in info_logs), info_logs


def test_wave_started_at_survives_account_roundtrip() -> None:
    begin_test_settings()
    path = _use_temp_account()
    store.load_account()
    started = time.time() - 90
    expo_tick._wave_started_at = started
    expo_tick.persist_wave_state_to_account()

    disk = json.loads(path.read_text(encoding="utf-8"))
    saved = float((disk.get("expedition_state") or {}).get("wave_started_at") or 0)
    assert abs(saved - started) < 1.0, saved

    store.reset_account_memory()
    expo_tick._wave_state_loaded = False
    expo_tick._blank_wave_globals()
    assert expo_tick._wave_started_at == 0.0
    expo_tick.load_wave_state_from_account()
    assert abs(float(expo_tick._wave_started_at) - started) < 1.0

    live = store.load_account()
    again = Account.from_dict(live.to_dict())
    assert abs(float(again.expedition_state.get("wave_started_at") or 0) - started) < 1.0

    expo_tick._wave_started_at = 0.0
    label = expo_tick.wave_started_label()
    assert label != "?", label
    assert label == time.strftime("%H:%M", time.localtime(started)), label


def main() -> None:
    test_log_files_split_levels_and_traceback()
    test_hub_notify_dedup_and_quiet_ui()
    test_lf_reports_ignored_keep_position_16()
    test_bar_storage_and_small_drift_stay_out_of_events()
    test_wave_started_at_survives_account_roundtrip()
    print("OK: logi bot/ui/errors, hub bez spamu, raporty :16, wave_started_at")


if __name__ == "__main__":
    main()
