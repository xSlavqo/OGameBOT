"""Restart / zamknięcie procesu panelu (main_ogamebot.py)."""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any

from backend.bot.log import logger

_lock = threading.Lock()
_pending = False
_shutdown_pending = False


def request_process_shutdown(app: Any, *, reason: str = "") -> tuple[bool, str]:
    """Zaplanuj czyste zamknięcie serwera (tray / panel)."""
    return _request_process_stop(
        app,
        reason=reason,
        restart=False,
        ok_message="Zamykam panel — za chwilę serwer się zatrzyma.",
    )


def request_process_restart(app: Any, *, reason: str = "") -> tuple[bool, str]:
    """Hard-stop + restart procesu (świeży kod)."""
    return _request_process_stop(
        app,
        reason=reason,
        restart=True,
        ok_message="Resetuję panel — za chwilę odśwież stronę (F5).",
    )


def _request_process_stop(
    app: Any,
    *,
    reason: str = "",
    restart: bool,
    ok_message: str,
) -> tuple[bool, str]:
    global _pending
    global _shutdown_pending
    with _lock:
        if _pending or _shutdown_pending:
            action = "Reset" if _pending else "Zamknięcie"
            return True, f"{action} już zaplanowane…"
        if restart:
            _pending = True
        else:
            _shutdown_pending = True

    server = getattr(getattr(app, "state", None), "uvicorn_server", None)
    runner = getattr(getattr(app, "state", None), "runner", None)

    def _run() -> None:
        time.sleep(0.5)
        try:
            if runner is not None and getattr(runner, "is_alive", False):
                logger.info("%s: hard-stop bota", "reset" if restart else "shutdown")
                try:
                    runner.hard_stop()
                except Exception as exc:
                    logger.warning("stop bota — %s", exc)
                deadline = time.time() + 10.0
                while getattr(runner, "is_alive", False) and time.time() < deadline:
                    time.sleep(0.25)
        except Exception as exc:
            logger.warning("stop bota — %s", exc)

        if server is not None:
            try:
                server.should_exit = True
            except Exception as exc:
                logger.warning("should_exit — %s", exc)
        try:
            app.state.do_restart = bool(restart)
        except Exception:
            pass
        logger.info(
            "%s: zamykam serwer%s",
            "reset" if restart else "shutdown",
            f" ({reason})" if reason else "",
        )

    threading.Thread(
        target=_run,
        name="panel-reset" if restart else "panel-shutdown",
        daemon=True,
    ).start()
    return True, ok_message


def reexec_current_process() -> None:
    """Nowy proces: ten sam python + argv."""
    python = sys.executable
    args = [python, *sys.argv]
    logger.info("reset: exec %s", " ".join(args))
    if os.name == "nt":
        import subprocess

        subprocess.Popen(args, cwd=os.getcwd(), close_fds=False)
        os._exit(0)
    os.execv(python, args)
