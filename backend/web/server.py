"""Uruchomienie panelu WWW + bota w jednym procesie."""

from __future__ import annotations

import threading
import time

import uvicorn

from backend.bot.core.state.settings import settings
from backend.bot.runner import BotRunner
from backend.web.app import create_app

HOST = "127.0.0.1"
PORT = 8766


def run_web(*, autostart: bool = True) -> None:
    """Start panelu. `autostart=False` = nigdy nie startuj bota sam."""
    runner = BotRunner()
    app = create_app(runner)
    app.state.do_restart = False

    print(f"Panel OGameBOT: http://{HOST}:{PORT}/")

    from backend.web.services.tray_ensure import schedule_ensure_tray

    schedule_ensure_tray(delay_s=1.0)

    if autostart:
        _schedule_autostart(runner)

    config = uvicorn.Config(
        app,
        host=HOST,
        port=PORT,
        log_level="warning",
        access_log=False,
    )
    server = uvicorn.Server(config)
    app.state.uvicorn_server = server

    try:
        server.run()
    finally:
        if runner.is_alive:
            runner.hard_stop()
            deadline = time.time() + 10
            while runner.is_alive and time.time() < deadline:
                time.sleep(0.2)

    if getattr(app.state, "do_restart", False):
        time.sleep(0.4)
        print("Reset — startuję proces od nowa…")
        from backend.web.restart import reexec_current_process

        reexec_current_process()


def _schedule_autostart(runner: BotRunner) -> None:
    """Jeśli w ustawieniach włączono autostart: wystartuj bota po kilku sekundach."""
    if not bool(settings.bot_autostart_on_gui_launch):
        return
    delay_s = max(1, min(600, int(settings.bot_autostart_delay_s or 5)))

    def _auto() -> None:
        time.sleep(delay_s)
        runner.start()

    threading.Thread(target=_auto, name="ogame-autostart", daemon=True).start()
