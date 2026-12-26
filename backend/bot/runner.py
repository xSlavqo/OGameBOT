"""Uruchamianie bota w osobnym wątku (Playwright sync)."""

from __future__ import annotations

import threading
import traceback

from backend.bot.core.control import control
from backend.bot.core.control.flags import STATE_ERROR, STATE_IDLE, STATE_STOPPED
from backend.bot.log import logger


class BotRunner:
    def __init__(self) -> None:
        self._thread: threading.Thread | None = None

    @property
    def is_alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def start(self) -> tuple[bool, str]:
        if self.is_alive:
            return False, "Bot już działa"
        control.arm_for_start()

        def _target() -> None:
            try:
                from backend.bot.engine import run_bot

                run_bot()
            except Exception as exc:
                logger.error("wątek bota: %s", exc, ping=True)
                logger.error("wątek bota traceback:\n%s", traceback.format_exc())
                control.set_state(STATE_ERROR, str(exc))

        self._thread = threading.Thread(
            target=_target,
            name="ogame-bot",
            daemon=True,
        )
        self._thread.start()
        return True, "Start zlecony"

    def soft_stop(self) -> tuple[bool, str]:
        if not self.is_alive:
            control.set_state(STATE_STOPPED, "bot nie działał")
            return False, "Bot nie działa"
        control.request_soft_stop()
        return True, "Soft stop"

    def hard_stop(self) -> tuple[bool, str]:
        if not self.is_alive:
            control.set_state(STATE_IDLE, "bot nie działał")
            return False, "Bot nie działa"
        control.request_hard_stop()
        return True, "Hard stop"
