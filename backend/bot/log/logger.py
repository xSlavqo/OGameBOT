"""
Logger bota — plik + panel (Discord później).

  debug / info  → plik
  notify        → plik + panel (notice)
  warning       → plik; user=True → też panel
  error         → plik + panel
"""

from __future__ import annotations

import logging
import re
import sys
import threading
import time
from collections.abc import Callable
from datetime import datetime, timedelta
from pathlib import Path

from backend.bot.core.state.settings import PROJECT_DIR

_LOG_DIR = PROJECT_DIR / "logs"
_LOG_FILE = _LOG_DIR / "bot.log"

_FORMAT = "[%(asctime)s] %(levelname)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")

_RETENTION = timedelta(hours=48)
_PRUNE_EVERY_RECORDS = 40
_PRUNE_EVERY_SEC = 120.0


class _SafeStreamHandler(logging.StreamHandler):
    def emit(self, record: logging.LogRecord) -> None:
        try:
            super().emit(record)
        except (OSError, UnicodeEncodeError):
            pass


class RetentionFileHandler(logging.Handler):
    def __init__(self, path: Path, level: int = logging.DEBUG) -> None:
        super().__init__(level=level)
        self._path = path
        self._lock_io = threading.Lock()
        self._since_prune = 0
        self._last_prune = 0.0
        self._path.parent.mkdir(parents=True, exist_ok=True)
        if not self._path.is_file():
            self._path.write_text("", encoding="utf-8")

    def emit(self, record: logging.LogRecord) -> None:
        try:
            line = self.format(record).rstrip("\n") + "\n"
            with self._lock_io:
                with self._path.open("a", encoding="utf-8") as f:
                    f.write(line)
                self._since_prune += 1
                now = time.time()
                if (
                    self._since_prune >= _PRUNE_EVERY_RECORDS
                    or (now - self._last_prune) >= _PRUNE_EVERY_SEC
                ):
                    self._prune_unlocked()
        except Exception:
            self.handleError(record)

    def prune_now(self) -> None:
        with self._lock_io:
            self._prune_unlocked()

    def _prune_unlocked(self) -> None:
        self._since_prune = 0
        self._last_prune = time.time()
        try:
            text = self._path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return
        if not text.strip():
            return
        cutoff = datetime.now() - _RETENTION
        kept: list[str] = []
        for line in text.splitlines():
            m = _TS_RE.match(line)
            if not m:
                if kept:
                    kept.append(line)
                continue
            try:
                ts = datetime.strptime(m.group(1), _DATE_FORMAT)
            except ValueError:
                kept.append(line)
                continue
            if ts >= cutoff:
                kept.append(line)
        new_text = ("\n".join(kept) + "\n") if kept else ""
        try:
            self._path.write_text(new_text, encoding="utf-8")
        except OSError:
            pass


def is_user_facing(record: logging.LogRecord) -> bool:
    if record.levelno >= logging.ERROR:
        return True
    if bool(getattr(record, "user_notify", False)):
        return True
    if record.levelno >= logging.WARNING and bool(
        getattr(record, "user_facing", False)
    ):
        return True
    return False


def safe_print(msg: str) -> None:
    try:
        print(msg, flush=True)
    except OSError:
        pass
    except UnicodeEncodeError:
        enc = getattr(sys.stdout, "encoding", None) or "ascii"
        try:
            print(
                msg.encode(enc, errors="replace").decode(enc, errors="replace"),
                flush=True,
            )
        except OSError:
            pass


class _UserFacingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return is_user_facing(record)


class BotLogger:
    def __init__(self) -> None:
        _LOG_DIR.mkdir(parents=True, exist_ok=True)
        self._logger = logging.getLogger("ogamebot")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False
        self._error_screenshot_hooks: list[Callable[..., None]] = []
        self._file_handler: RetentionFileHandler | None = None

        if not self._logger.handlers:
            formatter = logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT)

            file_handler = RetentionFileHandler(_LOG_FILE, level=logging.DEBUG)
            file_handler.setFormatter(formatter)
            self._logger.addHandler(file_handler)
            self._file_handler = file_handler

            console = _SafeStreamHandler(sys.stdout)
            console.setLevel(logging.INFO)
            console.addFilter(_UserFacingFilter())
            console.setFormatter(formatter)
            self._logger.addHandler(console)

    def attach_handler(self, handler: logging.Handler) -> None:
        if handler.level == logging.NOTSET:
            handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT))
        self._logger.addHandler(handler)

    def detach_handler(self, handler: logging.Handler) -> None:
        self._logger.removeHandler(handler)

    def on_error_screenshot(self, hook: Callable[..., None]) -> None:
        self._error_screenshot_hooks.append(hook)

    def prune_logs(self) -> None:
        if self._file_handler is not None:
            self._file_handler.prune_now()

    def debug(self, message: str, *args: object) -> None:
        self._logger.debug(message, *args)

    def info(self, message: str, *args: object, ping: bool = False) -> None:
        if ping:
            self.notify(message, *args, ping=True)
            return
        self._logger.info(message, *args)

    def notify(
        self,
        message: str,
        *args: object,
        ping: bool = False,
        kind: str = "",
    ) -> None:
        """kind (wave / loot / daily / warn / alert) → kolorowy embed na Discordzie."""
        prefix = "[USER] "
        msg = str(message)
        if not msg.startswith("[USER]"):
            msg = prefix + msg
        self._logger.info(
            msg,
            *args,
            extra={
                "user_notify": True,
                "discord_ping": bool(ping),
                "discord_kind": str(kind or ""),
            },
        )
        try:
            text = msg % args if args else msg
        except Exception:
            text = msg
        try:
            from backend.bot.core.control import control

            control.set_notice(text[:160])
        except Exception:
            pass

    def warning(self, message: str, *args: object, user: bool = False) -> None:
        if user:
            self._logger.warning(message, *args, extra={"user_facing": True})
            return
        self._logger.warning(message, *args)

    def error(self, message: str, *args: object) -> None:
        self._logger.error(message, *args)

    def notify_screenshot(self, path: Path, caption: str = "") -> None:
        for hook in self._error_screenshot_hooks:
            try:
                hook(path, caption)
            except TypeError:
                try:
                    hook(path)
                except Exception:
                    pass
            except Exception:
                pass


logger = BotLogger()

try:
    logger.prune_logs()
except Exception:
    pass
