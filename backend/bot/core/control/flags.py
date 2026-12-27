"""
Flagi sterowania botem.

Soft stop  — dokończ bieżącą RUNDĘ (wszystkie fazy + finish_cycle),
             potem wyjdź; nie startuj kolejnej rundy.
Hard stop  — przerwij przy następnej akcji (klik / delay) albo w odliczaniu.

Status zapisujemy do bot_control.json (GUI odświeża co sekundę).

Pomiń pauzę: tylko skrócenie pause_until w progress (bez Eventu).
"""

from __future__ import annotations

import threading
import time
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import PROJECT_DIR

CONTROL_PATH = PROJECT_DIR / "config" / "control.json"

STATE_IDLE = "idle"
STATE_STARTING = "starting"
STATE_RUNNING = "running"
STATE_STOPPING = "stopping"
STATE_STOPPED = "stopped"
STATE_ERROR = "error"


class StopRequested(Exception):
    """Pętla ma się zakończyć (soft lub hard)."""

    def __init__(self, *, hard: bool = False, reason: str = ""):
        self.hard = hard
        self.reason = reason or ("hard stop" if hard else "soft stop")
        super().__init__(self.reason)


class BotControl:
    """Jedna globalna fasada: Eventy w pamięci + snapshot w JSON."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._soft_stop = threading.Event()
        self._hard_stop = threading.Event()
        self._pause_logout = threading.Event()
        self._state = STATE_IDLE
        self._message = ""
        self._notice = ""
        self._notice_kind = ""
        self._updated_at = 0.0
        self._write_status()

    # --- komendy z GUI ---

    def request_soft_stop(self) -> None:
        with self._lock:
            self._soft_stop.set()
            self._state = STATE_STOPPING
            self._message = "soft stop — kończę bieżącą rundę"
            self._write_status()

    def request_hard_stop(self) -> None:
        with self._lock:
            self._hard_stop.set()
            self._soft_stop.set()
            self._state = STATE_STOPPING
            self._message = "hard stop — przerywam przy następnej akcji"
            self._write_status()

    def request_pause_logout(self) -> None:
        """Pauza online → natychmiastowe Wyloguj + flaga pause_logged_out."""
        with self._lock:
            self._pause_logout.set()
            self._write_status()

    def clear_stops(self) -> None:
        with self._lock:
            self._soft_stop.clear()
            self._hard_stop.clear()
            self._pause_logout.clear()
            self._write_status()

    def arm_for_start(self) -> None:
        """Przed startem wątku: wyczyść stare flagi stop."""
        with self._lock:
            self._soft_stop.clear()
            self._hard_stop.clear()
            self._pause_logout.clear()
            self._state = STATE_STARTING
            self._message = "startuję…"
            self._notice = ""
            self._notice_kind = ""
            self._write_status()

    # --- odczyt z pętli ---

    def should_stop_hard(self) -> bool:
        return self._hard_stop.is_set()

    def should_stop_soft(self) -> bool:
        return self._soft_stop.is_set()

    def should_stop(self) -> bool:
        return self._hard_stop.is_set() or self._soft_stop.is_set()

    def should_pause_logout(self) -> bool:
        return self._pause_logout.is_set()

    def consume_pause_logout(self) -> bool:
        """True = było zlecenie; czyści Event (jednorazowo)."""
        with self._lock:
            if not self._pause_logout.is_set():
                return False
            self._pause_logout.clear()
            self._write_status()
            return True

    def raise_if_hard_stop(self) -> None:
        """Hard: natychmiast przy checku (klik, delay, odliczanie)."""
        if self._hard_stop.is_set():
            raise StopRequested(hard=True)

    def raise_if_soft_stop(self) -> None:
        """
        Soft: tylko na granicy rundy (po finish_cycle / przed nową rundą
        / w pauzie między rundami). Nie wołać w środku fazy.
        """
        if self._hard_stop.is_set():
            raise StopRequested(hard=True)
        if self._soft_stop.is_set():
            raise StopRequested(hard=False)

    def raise_if_any_stop(self) -> None:
        """
        Soft lub hard — tylko poza środkiem rundy
        (pauza, giełda, Instant Free, start pętli między rundami).
        """
        self.raise_if_soft_stop()

    # --- status ---

    def set_state(self, state: str, message: str = "") -> None:
        with self._lock:
            self._state = state
            if message:
                self._message = message
            self._write_status()

    def set_notice(self, message: str, kind: str = "warn") -> None:
        """Ostatni komunikat dla GUI. kind: ok | warn | error."""
        with self._lock:
            self._notice = str(message or "").strip()
            if self._notice:
                want = str(kind or "warn").strip().lower()
                self._notice_kind = want if want in ("ok", "warn", "error") else "warn"
            else:
                self._notice_kind = ""
            self._write_status()

    def clear_notice(self) -> None:
        self.set_notice("")

    def get_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "state": self._state,
                "message": self._message,
                "notice": self._notice,
                "notice_kind": self._notice_kind,
                "soft_stop": self._soft_stop.is_set(),
                "hard_stop": self._hard_stop.is_set(),
                "pause_logout": self._pause_logout.is_set(),
                "updated_at": self._updated_at,
            }

    def read_file_snapshot(self) -> dict[str, Any]:
        """Odczyt z dysku (GUI może odświeżać nawet bez tego samego obiektu)."""
        raw = load_file(CONTROL_PATH)
        if not isinstance(raw, dict):
            return self.get_snapshot()
        return {
            "state": str(raw.get("state") or STATE_IDLE),
            "message": str(raw.get("message") or ""),
            "notice": str(raw.get("notice") or ""),
            "notice_kind": str(raw.get("notice_kind") or ""),
            "soft_stop": bool(raw.get("soft_stop")),
            "hard_stop": bool(raw.get("hard_stop")),
            "pause_logout": bool(raw.get("pause_logout")),
            "updated_at": float(raw.get("updated_at") or 0),
        }

    def _write_status(self) -> None:
        self._updated_at = time.time()
        save_file_atomic(
            CONTROL_PATH,
            {
                "state": self._state,
                "message": self._message,
                "notice": self._notice,
                "notice_kind": self._notice_kind,
                "soft_stop": self._soft_stop.is_set(),
                "hard_stop": self._hard_stop.is_set(),
                "pause_logout": self._pause_logout.is_set(),
                "updated_at": self._updated_at,
            },
        )


control = BotControl()
