"""Restart całego procesu panelu (main_ogamebot.py) — świeży kod."""

from __future__ import annotations

import os
import sys
import threading
import time
from typing import Any

from backend.bot.log import logger

_lock = threading.Lock()
_pending = False


def request_process_restart(app: Any, *, reason: str = "") -> tuple[bool, str]:
    global _pending
    with _lock:
        if _pending:
            return True, "Reset już zaplanowany…"
        _pending = True

    server = getattr(getattr(app, "state", None), "uvicorn_server", None)
    runner = getattr(getattr(app, "state", None), "runner", None)

    def _run() -> None:
        time.sleep(0.5)
        try:
            if runner is not None and getattr(runner, "is_alive", False):
                logger.info("reset: hard-stop bota")
                try:
                    runner.hard_stop()
                except Exception as exc:
                    logger.warning("reset: hard-stop — %s", exc)
                deadline = time.time() + 10.0
                while getattr(runner, "is_alive", False) and time.time() < deadline:
                    time.sleep(0.25)
        except Exception as exc:
            logger.warning("reset: stop bota — %s", exc)

        if server is not None:
            try:
                server.should_exit = True
            except Exception as exc:
                logger.warning("reset: should_exit — %s", exc)
        try:
            app.state.do_restart = True
        except Exception:
            pass
        logger.info("reset: zamykam serwer%s", f" ({reason})" if reason else "")

    threading.Thread(target=_run, name="panel-reset", daemon=True).start()
    return True, "Resetuję panel — za chwilę odśwież stronę (F5)."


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
