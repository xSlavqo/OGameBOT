"""Restart / zamknięcie procesu panelu (main_ogamebot.py)."""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path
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
        global _pending
        time.sleep(0.35)
        try:
            if runner is not None and getattr(runner, "is_alive", False):
                logger.info("%s: hard-stop bota", "reset" if restart else "shutdown")
                try:
                    runner.hard_stop()
                except Exception as exc:
                    logger.warning("stop bota — %s", exc)
                deadline = time.time() + 5.0
                while getattr(runner, "is_alive", False) and time.time() < deadline:
                    time.sleep(0.2)
        except Exception as exc:
            logger.warning("stop bota — %s", exc)

        if server is not None:
            try:
                server.should_exit = True
            except Exception as exc:
                logger.warning("should_exit — %s", exc)

        try:
            app.state.do_restart = False
        except Exception:
            pass

        logger.info(
            "%s: zamykam serwer%s",
            "reset" if restart else "shutdown",
            f" ({reason})" if reason else "",
        )

        if restart:
            # Od razu nowy proces (opóźniony) + _exit — nie czekaj na uvicorn
            # (wątek daemon ginął razem z main zanim zdążył Popen).
            try:
                reexec_current_process()
            except Exception as exc:
                logger.error("reset: reexec nieudany — %s", exc)
                with _lock:
                    _pending = False
            return

    # NIE daemon: musi przeżyć wyjście uvicorn.run(), inaczej reset urywa się w połowie.
    threading.Thread(
        target=_run,
        name="panel-reset" if restart else "panel-shutdown",
        daemon=False,
    ).start()
    return True, ok_message


def _python_for_reexec() -> str:
    python = sys.executable
    if getattr(sys, "frozen", False):
        return python
    if os.name == "nt":
        pyw = Path(python).with_name("pythonw.exe")
        if pyw.is_file():
            return str(pyw)
    return python


def _main_script() -> Path | None:
    if getattr(sys, "frozen", False):
        return None
    try:
        from backend.bot.core.state.settings import PROJECT_DIR

        return Path(PROJECT_DIR) / "main_ogamebot.py"
    except Exception:
        return Path(__file__).resolve().parents[2] / "main_ogamebot.py"


def reexec_current_process() -> None:
    """
    Nowy proces (pythonw + main), potem twarde wyjście starego.

    Na Windows: start z krótkim opóźnieniem (ping), żeby port 8766
    zdążył się zwolnić po os._exit — bez wyścigu z bind().
    """
    python = _python_for_reexec()
    main = _main_script()
    from backend.bot.core.state.settings import PROJECT_DIR

    cwd = str(PROJECT_DIR)
    # Bez --no-bot: Reset ma wrócić do normalnego startu (autostart z settings).
    logger.info("reset: exec %s %s", python, main or "(exe)")

    if os.name == "nt":
        import subprocess

        # ping -n 3 ≈ ~2 s przerwy; DETACHED przeżyje śmierć rodzica.
        if main is None:
            cmdline = f'ping 127.0.0.1 -n 3 >nul & "{python}"'
        else:
            cmdline = f'ping 127.0.0.1 -n 3 >nul & "{python}" "{main}"'
        flags = 0
        flags |= getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        flags |= getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        flags |= getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
        subprocess.Popen(
            cmdline,
            cwd=cwd,
            shell=True,
            close_fds=False,
            creationflags=flags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os._exit(0)

    if main is None:
        os.execv(python, [python])
    os.execv(python, [python, str(main)])
