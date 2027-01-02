"""Aplikacja WWW: panel + API start/stop/status."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"


def _expo_need_payload() -> dict[str, Any]:
    try:
        from backend.bot.game.expeditions.need import expo_panel_payload

        from backend.bot.game.account.store import load_account
        from backend.web.tab_payloads import expo_tab_payload

        try:
            return expo_tab_payload(load_account(), expo_panel_payload())
        except Exception:
            return expo_panel_payload()
    except Exception:
        return {}


def create_app(runner: Any) -> FastAPI:
    app = FastAPI(title="OGameBOT", docs_url=None, redoc_url=None)
    app.state.runner = runner

    @app.get("/api/status")
    def status(request: Request) -> dict[str, Any]:
        from backend.bot.core.control import control
        from backend.bot.core.state.version import read_version

        from backend.web.status_view import (
            clean_notice,
            fleet_status_payload,
            live_upcoming_payload,
            notice_kind_of,
        )

        snap = control.get_snapshot()
        expedition_timer: dict[str, Any] = {"phase": "idle", "next_at": None}
        eventbox: dict[str, Any] = {
            "hostile": 0,
            "neutral": 0,
            "friendly": 0,
            "updated_at": 0,
            "next_at": 0,
            "alert_mode": False,
        }
        live: dict[str, Any] = {}
        try:
            from backend.bot.game.expeditions import get_expedition_timer

            expedition_timer = get_expedition_timer()
        except Exception:
            pass
        try:
            from backend.bot.game.fleet_watch import get_eventbox_timer

            eventbox = get_eventbox_timer()
        except Exception:
            pass
        try:
            from backend.bot.game.fleet_watch import get_live_snapshot

            live = get_live_snapshot() or {}
        except Exception:
            live = {}
        notice_raw = snap.get("notice")
        upcoming: list[dict[str, Any]] = []
        fleet: dict[str, Any] = {}
        try:
            upcoming = live_upcoming_payload(
                expedition_timer=expedition_timer,
                live=live,
            )
        except Exception:
            upcoming = []
        try:
            fleet = fleet_status_payload(
                live=live,
                expedition_timer=expedition_timer,
            )
        except Exception:
            fleet = {}
        return {
            "alive": bool(request.app.state.runner.is_alive),
            "state": snap.get("state"),
            "message": snap.get("message"),
            "notice": clean_notice(notice_raw),
            "notice_kind": notice_kind_of(notice_raw, snap.get("notice_kind")),
            "soft_stop": snap.get("soft_stop"),
            "hard_stop": snap.get("hard_stop"),
            "version": read_version(),
            "expedition_timer": expedition_timer,
            "eventbox": eventbox,
            "fleet": fleet,
            "upcoming": upcoming,
            "expo_need": _expo_need_payload(),
        }

    @app.get("/api/logs")
    def logs(tail: int = 400, mode: str = "events") -> dict[str, Any]:
        """Ogon logu do zakładki Logi. mode: events | errors | debug."""
        from backend.bot.core.state.settings import PROJECT_DIR

        kind = str(mode or "events").strip().lower()
        files = {
            "events": "ui.log",
            "errors": "errors.log",
            "debug": "bot.log",
        }
        if kind not in files:
            kind = "events"
        path = PROJECT_DIR / "logs" / files[kind]
        limit = max(50, min(int(tail or 400), 2000))
        if not path.is_file():
            return {
                "ok": True,
                "lines": [],
                "text": "",
                "path": str(path),
                "mode": kind,
            }
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return {
                "ok": False,
                "lines": [],
                "text": "",
                "error": str(exc),
                "mode": kind,
            }
        lines = text.splitlines()
        if len(lines) > limit:
            lines = lines[-limit:]
        return {
            "ok": True,
            "lines": lines,
            "text": "\n".join(lines),
            "path": str(path),
            "mode": kind,
        }

    @app.post("/api/logs/send")
    def logs_send() -> dict[str, Any]:
        """ZIP logów na Discord — kanał albo prywatna wiadomość."""
        from backend.integrations.discord import send_logs_to_discord

        return send_logs_to_discord()

    @app.post("/api/control/start")
    def start(request: Request) -> dict[str, Any]:
        ok, message = request.app.state.runner.start()
        return {"ok": ok, "message": message}

    @app.post("/api/control/soft-stop")
    def soft_stop(request: Request) -> dict[str, Any]:
        ok, message = request.app.state.runner.soft_stop()
        return {"ok": ok, "message": message}

    @app.post("/api/control/hard-stop")
    def hard_stop(request: Request) -> dict[str, Any]:
        ok, message = request.app.state.runner.hard_stop()
        return {"ok": ok, "message": message}

    @app.post("/api/control/reset")
    def reset(request: Request) -> dict[str, Any]:
        """Hard-stop + restart procesu (świeży kod)."""
        from backend.web.restart import request_process_restart

        ok, message = request_process_restart(request.app, reason="panel")
        return {"ok": ok, "message": message}

    @app.get("/api/control/update/check")
    def update_check() -> dict[str, Any]:
        """Lokalny commit i main na GitHubie. Nic nie podmienia."""
        from backend.web.github_update import check_github_update

        return check_github_update()

    @app.post("/api/control/update/cancel")
    def update_cancel() -> dict[str, Any]:
        """Zapis w logu: użytkownik anulował aktualizację."""
        from backend.web.github_update import log_update_cancelled

        log_update_cancelled()
        return {"ok": True, "message": "Aktualizacja anulowana"}

    @app.post("/api/control/update")
    def update_from_github(request: Request) -> dict[str, Any]:
        """Sprawdź ochronę, pobierz kod (git albo ZIP), zrestartuj panel."""
        from backend.web.github_update import apply_github_update
        from backend.web.restart import request_process_restart

        result = apply_github_update()
        if not result.get("ok"):
            return result
        request_process_restart(request.app, reason="update")
        return result

    @app.post("/api/control/shutdown")
    def shutdown(request: Request) -> dict[str, Any]:
        """Zamknij panel (tray / czyste wyjście)."""
        from backend.web.restart import request_process_shutdown

        ok, message = request_process_shutdown(request.app, reason="tray")
        return {"ok": ok, "message": message}

    @app.get("/api/stats")
    def stats(days: int = 7, period: str = "") -> dict[str, Any]:
        """Statystyki wypraw z pełnej historii. days: 7 albo 30."""
        from backend.web.stats_payload import build_stats

        span = 30 if int(days or 7) >= 30 or str(period or "") in ("month", "30") else 7
        if str(period or "") in ("week", "7"):
            span = 7
        return build_stats(span)

    @app.post("/api/stats/clear")
    def stats_clear() -> dict[str, Any]:
        """Wyzeruj raporty ekspo i FŻ (statystyki) — np. po zmianie świata."""
        from backend.bot.game.expeditions.lf_reports import clear_reports as clear_lf_reports
        from backend.bot.game.expeditions.reports import clear_reports

        n = clear_reports()
        n_lf = clear_lf_reports()
        return {"ok": True, "cleared": n, "cleared_lf": n_lf}

    @app.get("/api/fleets")
    def fleets() -> dict[str, Any]:
        """Podgląd flot (live lub z pamięci — ETA z arrival_time)."""
        from backend.bot.game.fleet_watch import get_live_snapshot

        return get_live_snapshot()

    @app.post("/api/lf-discovery/reset-cursors")
    def lf_discovery_reset_cursors() -> dict[str, Any]:
        """Cofnij kursory odkryć FŻ na układ aktywnej bazy."""
        from backend.bot.game.fleet.lf_discovery import reset_cursors_to_base

        return reset_cursors_to_base()

    @app.get("/api/planets")
    def planets() -> dict[str, Any]:
        """Pasek planet (kolejność jak w grze)."""
        from backend.bot.game.planet_watch import get_planets_snapshot

        return get_planets_snapshot()

    @app.get("/api/account")
    def account_view() -> dict[str, Any]:
        """Obiekty planet: poziomy, surowce, kolejka, data importu."""
        from backend.bot.game.account.model import copy_hub_stock, moon_stocks_view
        from backend.bot.game.account.store import apply_landed_cargo

        live = apply_landed_cargo()
        data = live.to_dict()
        data["moon_stocks"] = moon_stocks_view(live)
        data["hub_stock"] = copy_hub_stock(live.hub_stock)
        try:
            from backend.bot.core.state.settings import settings
            from backend.bot.game.account.times import build_dispatch_packs, stamp_queue

            lab_id = str(getattr(settings, "research_lab_planet_id", "") or "")
            planets = data.get("planets") if isinstance(data.get("planets"), dict) else {}
            if lab_id and lab_id in planets and isinstance(planets[lab_id], dict):
                planets[lab_id]["research_queue"] = stamp_queue(live.research_queue)
            data["dispatch_packs"] = build_dispatch_packs(live)
            state = data.get("expedition_state") if isinstance(data.get("expedition_state"), dict) else {}
            data["expedition_state"] = state
        except Exception:
            data["dispatch_packs"] = []
        try:
            from backend.web.tab_payloads import attach_planet_panel

            attach_planet_panel(data, live)
        except Exception:
            data["planet_panel"] = {}
            data["moon_panel"] = {}
        try:
            from backend.bot.game.account.eco_roi import attach_mines_max

            attach_mines_max(data, live)
        except Exception:
            pass
        return data

    @app.get("/api/account/timeline")
    def account_timeline() -> dict[str, Any]:
        """Oś surowców: 2. przebieg orkiestratora (floty + zaplanowany dosył)."""
        from backend.bot.game.account.orchestrator import timeline_view
        from backend.bot.game.account.store import apply_landed_cargo
        from backend.bot.game.fleet_watch import get_live_snapshot

        trips = (get_live_snapshot() or {}).get("trips") or []
        return timeline_view(apply_landed_cargo(), trips=trips)

    @app.get("/api/account/schedule")
    def account_schedule(limit: int = 10, include_lf: bool = True) -> dict[str, Any]:
        """Plan budów / oś 24 h z 2. przebiegu (planned_arrivals na osi)."""
        from backend.bot.game.account.orchestrator import plan_with_hub
        from backend.bot.game.account.store import apply_landed_cargo
        from backend.bot.game.fleet_watch import get_live_snapshot

        account = apply_landed_cargo()
        trips = (get_live_snapshot() or {}).get("trips") or []
        painted = plan_with_hub(
            account,
            limit=max(1, int(limit)),
            trips=trips,
            include_lf=bool(include_lf),
        )
        if painted.get("plan_computing"):
            return painted
        try:
            from backend.bot.game.account.plan_list import attach_plan_lists
            from backend.bot.game.account.times import build_dispatch_packs

            attach_plan_lists(
                painted,
                account,
                packs=build_dispatch_packs(account, painted),
                include_lf=bool(include_lf),
            )
        except Exception:
            pass
        return painted

    @app.get("/api/events")
    def events_view(limit: int = 30) -> dict[str, Any]:
        """Najbliższe zdarzenia: FS, zbiórka, dosył, ekspo, budowy, magazyn."""
        from backend.web.events import events_payload

        return events_payload(limit=max(1, min(int(limit or 30), 60)))

    @app.get("/api/fs")
    def fs_card() -> dict[str, Any]:
        """Karta FS: wiodący lot, plan, rejestr, ustawienia."""
        from backend.bot.game.account.store import load_account
        from backend.bot.game.fleet.fs_registry import fs_card_payload
        from backend.web.tab_payloads import fs_tab_extra

        payload = fs_card_payload()
        try:
            return fs_tab_extra(payload, load_account())
        except Exception:
            return payload

    @app.post("/api/fs/speed-once")
    async def fs_speed_once(request: Request) -> dict[str, Any]:
        """Uzbrój albo anuluj jeden następny odlot FS na 100%."""
        from backend.bot.game.fleet.continuous_fs import (
            arm_fs_speed_once,
            cancel_fs_speed_once,
            fs_speed_once_payload,
        )

        body = {}
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            body = {}
        action = str(body.get("action") or "arm").strip().lower()
        if action in {"cancel", "anuluj"}:
            cancel_fs_speed_once()
        else:
            arm_fs_speed_once()
        return {"ok": True, "speed_once": fs_speed_once_payload()}

    @app.post("/api/fs/scan")
    def fs_scan_fleets() -> dict[str, Any]:
        """Kolejka żywego skanu flot — bot zrobi to w wolnej chwili."""
        from backend.bot.game.fleet.fleet_scan import request_fleet_scan

        return request_fleet_scan()

    @app.post("/api/fs/reserves")
    async def fs_save_reserves(request: Request) -> dict[str, Any]:
        """Zapis rezerw zbiórki z karty FS."""
        from backend.bot.game.fleet.fs_gather import save_reserves

        body = await request.json()
        raw = body.get("reserves") if isinstance(body, dict) else {}
        saved = save_reserves(raw if isinstance(raw, dict) else {})
        return {"ok": True, "reserves": saved}

    @app.get("/api/account/dispatch")
    def account_dispatch() -> dict[str, Any]:
        """Karta Dosył: hub, ranking, paczki i powód skip."""
        from backend.bot.game.account.orchestrator import dispatch_board_view
        from backend.bot.game.account.store import apply_landed_cargo
        from backend.bot.game.fleet_watch import get_live_snapshot

        trips = (get_live_snapshot() or {}).get("trips") or []
        live = apply_landed_cargo()
        data = dispatch_board_view(live, trips)
        try:
            from backend.bot.game.account.times import build_dispatch_packs

            data["packs"] = build_dispatch_packs(live)
        except Exception:
            data["packs"] = []
        try:
            from backend.bot.game.account.orchestrator import plan_for_readers
            from backend.web.tab_payloads import dispatch_groups

            painted = plan_for_readers(live, who="panel", trips=trips)
            data["plan_computing"] = bool(painted.get("plan_computing"))
            data["groups"] = dispatch_groups(live, data, painted)
        except Exception:
            data["groups"] = {"flying": [], "planned": [], "arrived": [], "uncovered": []}
        return data

    @app.post("/api/account/research-scan-now")
    def account_research_scan_now() -> dict[str, Any]:
        """W następnej wolnej chwili: wejście w Badania i skan poziomów + kolejki."""
        from backend.bot.game.account.research import request_research_scan

        return request_research_scan()

    @app.post("/api/account/universe-scan-now")
    def account_universe_scan_now() -> dict[str, Any]:
        """W następnej wolnej chwili: overlay Ustawienia serwera → skan → zamknięcie."""
        from backend.bot.game.account.universe import request_universe_scan

        return request_universe_scan()

    @app.post("/api/account/lf-scan-now")
    async def account_lf_scan_now(request: Request) -> dict[str, Any]:
        """W następnej wolnej chwili: odczyt Form Życia wybranej planety (bez budowy)."""
        from backend.bot.game.account.lifeforms import request_lf_scan

        body: dict[str, Any] = {}
        try:
            raw = await request.json()
            if isinstance(raw, dict):
                body = raw
        except Exception:
            body = {}
        return request_lf_scan(str(body.get("planet_id") or ""))

    @app.get("/api/account/research")
    def account_research() -> dict[str, Any]:
        """Badania konta: poziomy + koszt 5 kolejnych poziomów (ten poziom i suma)."""
        from backend.bot.game.account.store import load_account
        from backend.web.calc_api import research_board
        from backend.web.tab_payloads import research_tab_extra

        board = research_board()
        try:
            return research_tab_extra(load_account(), board)
        except Exception:
            return board

    @app.post("/api/account/research-plan")
    async def account_research_plan(request: Request) -> dict[str, Any]:
        """Dodaj +1 / +5 albo zdejmij zlecenie z planu badań."""
        from backend.bot.game.account.research_plan import add_job, plan_view, remove_job
        from backend.bot.game.account.store import load_account, mutate_account

        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        action = str(body.get("action") or "")

        def _apply(account) -> None:
            if action == "add":
                add_job(account, int(body.get("id") or 0), str(body.get("kind") or "one"))
            elif action == "remove":
                remove_job(account, int(body.get("index") or 0))
            elif action == "clear":
                account.research_plan = []

        mutate_account(_apply)
        return {"ok": True, **plan_view(load_account())}

    @app.post("/api/account/lf-goals")
    async def account_lf_goals(request: Request) -> dict[str, Any]:
        """Cele FŻ, sufity i Autobudowa FŻ na planecie."""
        from backend.bot.game.account.store import mutate_account, persist_account
        from backend.bot.game.lifeforms.goals import (
            add_lf_goal,
            move_lf_goal,
            prune_lf_goals,
            remove_lf_goal,
        )

        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        action = str(body.get("action") or "")
        planet_id = str(body.get("planet_id") or "")

        def _cap(raw: Any, default: int) -> int:
            try:
                return max(0, min(99, int(raw)))
            except (TypeError, ValueError):
                return default

        def _apply(account) -> dict[str, Any]:
            from backend.bot.game.lifeforms.presets import effective_lf_caps, normalize_lf_tier

            planet = account.planet(planet_id)
            if planet is None:
                return {"ok": False, "error": "brak planety"}
            prune_lf_goals(planet)
            if action == "save":
                if "lf_autobuild" in body:
                    planet.lf_autobuild = bool(body.get("lf_autobuild"))
                if "lf_target_housing" in body:
                    planet.lf_target_housing = _cap(body.get("lf_target_housing"), 50)
                if "lf_target_lab" in body:
                    planet.lf_target_lab = _cap(body.get("lf_target_lab"), 5)
                if "lf_target_t2" in body:
                    planet.lf_target_t2 = _cap(body.get("lf_target_t2"), 7)
                if "lf_target_tier" in body:
                    planet.lf_target_tier = normalize_lf_tier(body.get("lf_target_tier"))
                if "lf_caps_override" in body:
                    planet.lf_caps_override = bool(body.get("lf_caps_override"))
                if "lf_auto_research_target" in body:
                    planet.lf_auto_research_target = _cap(body.get("lf_auto_research_target"), 0)
            elif action == "add":
                add_lf_goal(
                    planet,
                    str(body.get("kind") or "building"),
                    int(body.get("id") or 0),
                    int(body.get("to") or 0),
                )
            elif action == "remove":
                remove_lf_goal(planet, int(body.get("index") or 0))
            elif action == "move":
                move_lf_goal(planet, int(body.get("index") or 0), int(body.get("delta") or 0))
            elif action == "clear":
                planet.lf_goals = []
            prune_lf_goals(planet)
            return {
                "ok": True,
                "planet_id": planet.id,
                "lf_autobuild": bool(planet.lf_autobuild),
                "lf_target_housing": int(planet.lf_target_housing),
                "lf_target_lab": int(planet.lf_target_lab),
                "lf_target_t2": int(planet.lf_target_t2),
                "lf_target_tier": str(planet.lf_target_tier or ""),
                "lf_caps_override": bool(planet.lf_caps_override),
                "lf_caps_effective": effective_lf_caps(planet),
                "lf_auto_research_target": int(planet.lf_auto_research_target),
                "lf_goals": [dict(row) for row in (planet.lf_goals or [])],
            }

        result = mutate_account(_apply, save=False)
        if result.get("ok"):
            persist_account()
        return result

    @app.post("/api/account/build-goals")
    async def account_build_goals(request: Request) -> dict[str, Any]:
        """Cele budowy na planecie: dodaj / zdejmij / przesuń. Kolejność = priorytet."""
        from backend.bot.game.account.build_goals import add_goal, move_goal, prune_done, remove_goal
        from backend.bot.game.account.store import mutate_account

        body = await request.json()
        if not isinstance(body, dict):
            body = {}
        action = str(body.get("action") or "")
        planet_id = str(body.get("planet_id") or "")

        def _apply(account) -> dict[str, Any]:
            planet = account.planet(planet_id)
            if planet is None:
                return {"ok": False, "error": "brak planety"}
            prune_done(planet)
            if action == "add":
                add_goal(planet, int(body.get("id") or 0), int(body.get("to") or 0))
            elif action == "remove":
                remove_goal(planet, int(body.get("index") or 0))
            elif action == "move":
                move_goal(planet, int(body.get("index") or 0), int(body.get("delta") or 0))
            elif action == "clear":
                planet.build_goals = []
            return {
                "ok": True,
                "planet_id": planet.id,
                "build_goals": [dict(row) for row in (planet.build_goals or [])],
            }

        result = mutate_account(_apply, save=False)
        if result.get("ok"):
            from backend.bot.game.account.store import persist_account

            persist_account()
        return result

    @app.get("/api/calc/meta")
    def calc_meta() -> dict[str, Any]:
        """Dane do kalkulatora: planety (poziomy, statki), napędy, prędkości świata."""
        from backend.web.calc_api import calc_meta

        return calc_meta()

    @app.post("/api/calc/flight")
    async def calc_flight(request: Request) -> dict[str, Any]:
        from backend.web.calc_api import calc_flight

        body = await request.json()
        return calc_flight(body if isinstance(body, dict) else {})

    @app.post("/api/calc/build")
    async def calc_build(request: Request) -> dict[str, Any]:
        from backend.web.calc_api import calc_build

        body = await request.json()
        return calc_build(body if isinstance(body, dict) else {})

    @app.get("/api/settings")
    def get_settings() -> dict[str, Any]:
        from backend.web.settings_api import get_settings_payload

        return get_settings_payload()

    @app.post("/api/settings")
    async def save_settings(request: Request) -> dict[str, Any]:
        from backend.web.settings_api import apply_settings_patch

        body = await request.json()
        return apply_settings_patch(body if isinstance(body, dict) else {})

    @app.get("/api/settings/expeditions")
    def get_expedition_settings() -> dict[str, Any]:
        """Kompatybilność — pełne ustawienia: GET /api/settings."""
        from backend.web.settings_api import get_settings_payload

        data = get_settings_payload()
        values = data.get("values") or {}
        return {
            "expedition_enabled": values.get("expedition_enabled"),
            "expedition_home_planet_id": values.get("expedition_home_planet_id"),
            "expedition_ships": values.get("expedition_ships"),
            "ship_catalog": data.get("ship_catalog"),
            "expedition_speed_percent": values.get("expedition_speed_percent"),
            "expedition_duration_h": values.get("expedition_duration_h"),
            "expedition_per_system": values.get("expedition_per_system"),
            "expedition_wake_min_s": values.get("expedition_wake_min_s"),
            "expedition_wake_max_s": values.get("expedition_wake_max_s"),
            "expedition_resend_min_m": values.get("expedition_resend_min_m"),
            "expedition_resend_max_m": values.get("expedition_resend_max_m"),
        }

    @app.post("/api/settings/expeditions")
    async def save_expedition_settings(request: Request) -> dict[str, Any]:
        from backend.web.settings_api import apply_settings_patch

        body = await request.json()
        result = apply_settings_patch(body if isinstance(body, dict) else {})
        if result.get("ok"):
            result["message"] = "zapisano ekspo"
        return result

    @app.post("/api/settings/expedition-home")
    async def save_expedition_home(request: Request) -> dict[str, Any]:
        from backend.web.settings_api import apply_settings_patch

        body = await request.json()
        planet_id = str((body or {}).get("planet_id") or "").strip()
        result = apply_settings_patch({"expedition_home_planet_id": planet_id})
        return {"ok": bool(result.get("ok")), "planet_id": planet_id}

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(
            FRONTEND_DIR / "index.html",
            headers={"Cache-Control": "no-store"},
        )



    css = FRONTEND_DIR / "css"
    js = FRONTEND_DIR / "js"
    if css.is_dir():
        app.mount("/css", StaticFiles(directory=css), name="css")
    if js.is_dir():
        app.mount("/js", StaticFiles(directory=js), name="js")

    return app
