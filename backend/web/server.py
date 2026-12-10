"""Uruchomienie panelu WWW + bota w jednym procesie."""

from __future__ import annotations

import time

import uvicorn

from backend.bot.runner import BotRunner
from backend.web.app import create_app

HOST = "127.0.0.1"
PORT = 8766


def run_web(*, autostart: bool = False) -> None:
    runner = BotRunner()
    app = create_app(runner)
    app.state.do_restart = False

    print(f"Panel OGameBOT: http://{HOST}:{PORT}/")

    if autostart:
        def _auto() -> None:
            time.sleep(1.0)
            runner.start()

        import threading

        threading.Thread(target=_auto, name="ogame-autostart", daemon=True).start()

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
