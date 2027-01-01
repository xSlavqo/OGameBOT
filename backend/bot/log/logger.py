"""
Logger bota — plik + panel (Discord później).

  debug / info  → bot.log
  notify        → bot.log + ui.log + panel (notice)
  warning       → bot.log + errors.log; user=True → też panel
  error         → bot.log + errors.log + ui.log + panel
"""

from __future__ import annotations

import logging
import os
import re
import sys
import tempfile
import threading
import time
from datetime import datetime, timedelta
from logging.handlers import RotatingFileHandler
from pathlib import Path

from backend.bot.core.state.settings import PROJECT_DIR

_LIVE_LOG_DIR = PROJECT_DIR / "logs"
_TEST_LOG_DIR: Path | None = None
_LOG_DIR = _LIVE_LOG_DIR
_LOG_FILE = _LOG_DIR / "bot.log"
_ERRORS_FILE = _LOG_DIR / "errors.log"
_UI_FILE = _LOG_DIR / "ui.log"

_FORMAT = "[%(asctime)s] %(levelname)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
_TS_RE = re.compile(r"^\[(\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2})\]")

_BOT_MAX_BYTES = 10 * 1024 * 1024
_BOT_BACKUPS = 5
_ERRORS_MAX_BYTES = 10 * 1024 * 1024
_ERRORS_BACKUPS = 5
_UI_MAX_BYTES = 5 * 1024 * 1024
_UI_BACKUPS = 3

# dispatch_audit.log nadal używa starej retencji 48 h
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
    """Stary handler z retencją 48 h — zostaje dla dispatch_audit.log."""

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


class _MinLevelFilter(logging.Filter):
    def __init__(self, min_level: int) -> None:
        super().__init__()
        self._min_level = int(min_level)

    def filter(self, record: logging.LogRecord) -> bool:
        return record.levelno >= self._min_level


def make_rotating_handler(
    path: Path,
    *,
    level: int,
    max_bytes: int,
    backup_count: int,
) -> RotatingFileHandler:
    path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        path,
        maxBytes=int(max_bytes),
        backupCount=int(backup_count),
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT))
    return handler


def attach_file_handlers(target: logging.Logger, log_dir: Path) -> dict[str, RotatingFileHandler]:
    """Trzy pliki: bot.log (DEBUG+), errors.log (WARNING+), ui.log (INFO+)."""
    log_dir.mkdir(parents=True, exist_ok=True)
    bot = make_rotating_handler(
        log_dir / "bot.log",
        level=logging.DEBUG,
        max_bytes=_BOT_MAX_BYTES,
        backup_count=_BOT_BACKUPS,
    )
    errors = make_rotating_handler(
        log_dir / "errors.log",
        level=logging.WARNING,
        max_bytes=_ERRORS_MAX_BYTES,
        backup_count=_ERRORS_BACKUPS,
    )
    ui = make_rotating_handler(
        log_dir / "ui.log",
        level=logging.INFO,
        max_bytes=_UI_MAX_BYTES,
        backup_count=_UI_BACKUPS,
    )
    ui.addFilter(_MinLevelFilter(logging.INFO))
    target.addHandler(bot)
    target.addHandler(errors)
    target.addHandler(ui)
    return {"bot": bot, "errors": errors, "ui": ui}


def _exc_info_if_active() -> bool:
    return sys.exc_info()[0] is not None


def current_log_dir() -> Path:
    if _TEST_LOG_DIR is not None:
        return _TEST_LOG_DIR
    return _LIVE_LOG_DIR


def begin_test_logs(folder: Path | str | None = None) -> Path:
    """Testy: logi w katalogu tymczasowym. Żywy logs/ zostaje nietknięty."""
    global _TEST_LOG_DIR, _LOG_DIR, _LOG_FILE, _ERRORS_FILE, _UI_FILE
    if folder is None:
        path = Path(tempfile.mkdtemp(prefix="ogame-test-logs-"))
    else:
        path = Path(folder)
        path.mkdir(parents=True, exist_ok=True)
    _TEST_LOG_DIR = path
    _LOG_DIR = path
    _LOG_FILE = path / "bot.log"
    _ERRORS_FILE = path / "errors.log"
    _UI_FILE = path / "ui.log"
    logger.rebind_log_dir(path)
    return path


class BotLogger:
    def __init__(self) -> None:
        self._logger = logging.getLogger("ogamebot")
        self._logger.setLevel(logging.DEBUG)
        self._logger.propagate = False
        self._file_handlers: dict[str, RotatingFileHandler] = {}
        self._files_ready = False

        if not self._logger.handlers:
            console = _SafeStreamHandler(sys.stdout)
            console.setLevel(logging.INFO)
            console.addFilter(_UserFacingFilter())
            console.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT))
            self._logger.addHandler(console)

    def _ensure_files(self) -> None:
        if self._files_ready:
            return
        log_dir = current_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        self._file_handlers = attach_file_handlers(self._logger, log_dir)
        self._files_ready = True
        if _TEST_LOG_DIR is None:
            try:
                self.prune_logs()
            except Exception:
                pass

    def rebind_log_dir(self, log_dir: Path) -> None:
        """Przepnij pliki logu (testy). Zamyka poprzednie handlery plików."""
        for handler in list(self._file_handlers.values()):
            self._logger.removeHandler(handler)
            try:
                handler.close()
            except Exception:
                pass
        self._file_handlers = {}
        self._files_ready = False
        log_dir.mkdir(parents=True, exist_ok=True)
        self._file_handlers = attach_file_handlers(self._logger, log_dir)
        self._files_ready = True

    def attach_handler(self, handler: logging.Handler) -> None:
        if handler.level == logging.NOTSET:
            handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(_FORMAT, datefmt=_DATE_FORMAT))
        self._logger.addHandler(handler)

    def detach_handler(self, handler: logging.Handler) -> None:
        self._logger.removeHandler(handler)

    def prune_logs(self) -> None:
        for handler in self._file_handlers.values():
            try:
                handler.flush()
            except Exception:
                pass

    def debug(self, message: str, *args: object) -> None:
        self._ensure_files()
        self._logger.debug(message, *args)

    def info(self, message: str, *args: object, ping: bool = False) -> None:
        self._ensure_files()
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
        fields: dict | None = None,
    ) -> None:
        """kind → kolorowy embed na Discordzie. Pliki i panel zapisują zawsze."""
        self._ensure_files()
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
                "discord_fields": dict(fields or {}),
            },
        )
        try:
            text = msg % args if args else msg
        except Exception:
            text = msg
        try:
            from backend.bot.core.control import control

            panel = str(text)
            if panel.startswith("[USER]"):
                panel = panel[6:].strip()
            control.set_notice(panel[:160], kind="ok")
        except Exception:
            pass

    def warning(self, message: str, *args: object, user: bool = False) -> None:
        self._ensure_files()
        extra = None
        if user:
            extra = {"user_facing": True, "discord_kind": "warn"}
        self._logger.warning(
            message,
            *args,
            extra=extra,
            exc_info=_exc_info_if_active(),
        )
        if user:
            try:
                text = str(message) % args if args else str(message)
            except Exception:
                text = str(message)
            try:
                from backend.bot.core.control import control

                control.set_notice(text[:160], kind="warn")
            except Exception:
                pass

    def error(self, message: str, *args: object, ping: bool = False) -> None:
        self._ensure_files()
        self._logger.error(
            message,
            *args,
            extra={
                "discord_kind": "error",
                "discord_ping": bool(ping),
            },
            exc_info=_exc_info_if_active(),
        )
        try:
            text = str(message) % args if args else str(message)
        except Exception:
            text = str(message)
        try:
            from backend.bot.core.control import control

            control.set_notice(text[:160], kind="error")
        except Exception:
            pass

    def exception(self, message: str, *args: object, ping: bool = False) -> None:
        self._ensure_files()
        self._logger.error(
            message,
            *args,
            extra={
                "discord_kind": "error",
                "discord_ping": bool(ping),
            },
            exc_info=True,
        )
        try:
            text = str(message) % args if args else str(message)
        except Exception:
            text = str(message)
        try:
            from backend.bot.core.control import control

            control.set_notice(text[:160], kind="error")
        except Exception:
            pass


logger = BotLogger()

# Pliki otwieramy przy pierwszym logu albo w begin_test_logs().
# Dzięki temu import w teście nie rusza żywego logs/ui.log.
if str(os.environ.get("OGAMEBOT_TEST_LOGS") or "").strip() in ("1", "true", "yes"):
    begin_test_logs()
