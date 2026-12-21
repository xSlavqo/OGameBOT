"""Most Discord — powiadomienia (notify / error) na kanał OGame."""

from __future__ import annotations

import asyncio
import logging
import queue
import shutil
import sys
import threading
from pathlib import Path
from typing import Any

import discord

from backend.bot.core.state.json_io import load_file
from backend.bot.core.state.settings import BUNDLE_DIR, PROJECT_DIR
from backend.bot.log import logger
from backend.bot.log.logger import is_user_facing

_DIR = Path(__file__).resolve().parent
_SOURCE_CONFIG = _DIR / "config.json"
_LEGACY_PROJECT_CONFIG = PROJECT_DIR / "backend" / "integrations" / "discord" / "config.json"
_CONFIG_PATH = (
    PROJECT_DIR / "config" / "discord.json"
    if getattr(sys, "frozen", False)
    else _SOURCE_CONFIG
)
_EXAMPLE_PATH = BUNDLE_DIR / "backend" / "integrations" / "discord" / "config.example.json"
if not _EXAMPLE_PATH.is_file():
    _EXAMPLE_PATH = _DIR / "config.example.json"

_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "token": "",
    "log_channel_id": 0,
    "mail_channel_id": 0,
    "min_level": "INFO",
    "allowed_user_ids": [],
}

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}

_QueueItem = tuple[str, str | Path]

_ALLOW_EVERYONE = discord.AllowedMentions(everyone=True)
_NO_MENTIONS = discord.AllowedMentions.none()

# notify(kind=...) → kolor paska embeda
_KIND_COLORS = {
    "wave": 0x3498DB,
    "loot": 0x2ECC71,
    "daily": 0xF1C40F,
    "warn": 0xE67E22,
    "alert": 0xE74C3C,
}

_started = False
_mail_queue: queue.Queue[_QueueItem] | None = None


def _ensure_config() -> None:
    if _CONFIG_PATH.is_file():
        return
    _CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
    if _LEGACY_PROJECT_CONFIG.is_file() and _LEGACY_PROJECT_CONFIG != _CONFIG_PATH:
        shutil.copyfile(_LEGACY_PROJECT_CONFIG, _CONFIG_PATH)
        return
    if _EXAMPLE_PATH.is_file():
        shutil.copyfile(_EXAMPLE_PATH, _CONFIG_PATH)
        return
    _CONFIG_PATH.write_text(
        '{\n  "enabled": false,\n  "token": "",\n  "log_channel_id": 0,\n'
        '  "mail_channel_id": 0,\n  "min_level": "INFO",\n'
        '  "allowed_user_ids": []\n}\n',
        encoding="utf-8",
    )


def _load_config() -> dict[str, Any]:
    _ensure_config()
    raw = load_file(_CONFIG_PATH)
    cfg = dict(_DEFAULTS)
    for key in _DEFAULTS:
        if key in raw:
            cfg[key] = raw[key]
    return cfg


def send_game_mail(text: str, *, ping: bool = True) -> bool:
    """Wyślij na kanał mail (albo logi, gdy brak mail_channel_id)."""
    global _mail_queue
    if _mail_queue is None:
        logger.warning("discord: mail — bot jeszcze nie wystartował / wyłączony")
        return False
    body = str(text or "").strip()
    if not body:
        return False
    if ping:
        body = f"@everyone\n{body}"
    try:
        _mail_queue.put_nowait(("mail", body[:1900]))
        return True
    except Exception:
        logger.warning("discord: mail — nie udało się dodać do kolejki")
        return False


def start_discord_bot() -> bool:
    """Uruchom Discord w tle + handler logów. False = wyłączony / zły config."""
    global _started, _mail_queue
    if _started:
        return True

    cfg = _load_config()
    if not cfg["enabled"]:
        return False

    token = str(cfg["token"] or "").strip()
    try:
        channel_id = int(cfg["log_channel_id"] or 0)
    except (TypeError, ValueError):
        channel_id = 0
    try:
        mail_channel_id = int(cfg["mail_channel_id"] or 0)
    except (TypeError, ValueError):
        mail_channel_id = 0

    if not token or channel_id <= 0:
        logger.warning(
            "discord: uzupełnij token i log_channel_id w %s",
            _CONFIG_PATH,
        )
        return False

    min_level = _LEVELS.get(str(cfg.get("min_level") or "INFO").upper(), logging.INFO)
    if min_level > logging.INFO:
        min_level = logging.INFO
    msg_queue: queue.Queue[_QueueItem] = queue.Queue()
    _mail_queue = msg_queue

    class _DiscordLogHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                if not is_user_facing(record):
                    return
                text = self.format(record)
                if record.levelno >= logging.ERROR and "screenshot:" in text:
                    return
                if getattr(record, "discord_mail", False):
                    return
                want_ping = record.levelno >= logging.ERROR or bool(
                    getattr(record, "discord_ping", False)
                )
                kind = str(getattr(record, "discord_kind", "") or "")
                if kind in _KIND_COLORS:
                    body = record.getMessage().replace("[USER] ", "", 1)
                    msg_queue.put_nowait(("embed", (body[:3900], kind, want_ping)))
                    return
                if want_ping:
                    text = f"@everyone\n{text}"
                msg_queue.put_nowait(("log", text[:1900]))
            except Exception:
                self.handleError(record)

    def _enqueue_screenshot(path: Path, caption: str = "") -> None:
        try:
            msg_queue.put_nowait(("screen", (path, str(caption or ""))))
        except Exception:
            pass

    intents = discord.Intents.default()
    intents.message_content = True
    client = discord.Client(intents=intents)

    async def _resolve_channel(cid: int):
        if cid <= 0:
            return None
        ch = client.get_channel(cid)
        if ch is not None:
            return ch
        try:
            return await client.fetch_channel(cid)
        except Exception:
            return None

    @client.event
    async def on_ready() -> None:
        log_channel = await _resolve_channel(channel_id)
        if log_channel is None:
            logger.error("discord: nie znaleziono kanału logów id=%s", channel_id)
            return

        mail_channel = None
        if mail_channel_id > 0:
            mail_channel = await _resolve_channel(mail_channel_id)
            if mail_channel is None:
                logger.warning(
                    "discord: brak kanału mail id=%s — maile → logi",
                    mail_channel_id,
                )

        logger.debug("discord | ready channel=%s", channel_id)

        while not client.is_closed():
            try:
                kind, item = msg_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.4)
                continue
            try:
                if kind == "screen":
                    path: Path | None = None
                    caption = ""
                    if isinstance(item, tuple) and item:
                        path = item[0] if isinstance(item[0], Path) else None
                        if len(item) > 1:
                            caption = str(item[1] or "")
                    elif isinstance(item, Path):
                        path = item
                    if path is not None and path.is_file():
                        text = caption.strip() or f"screenshot: {path.stem}"
                        await log_channel.send(
                            content=text[:1900],
                            file=discord.File(path),
                            allowed_mentions=_NO_MENTIONS,
                        )
                    continue

                if kind == "embed":
                    body, color_kind, ping = item
                    await log_channel.send(
                        content="@everyone" if ping else None,
                        embed=discord.Embed(
                            description=body,
                            color=_KIND_COLORS[color_kind],
                        ),
                        allowed_mentions=_ALLOW_EVERYONE if ping else _NO_MENTIONS,
                    )
                    continue

                text = str(item)
                target = log_channel
                if kind == "mail":
                    target = mail_channel or log_channel
                mentions = (
                    _ALLOW_EVERYONE if "@everyone" in text else _NO_MENTIONS
                )
                await target.send(text, allowed_mentions=mentions)
            except Exception:
                logger.warning("discord: nie udało się wysłać wiadomości na kanał")

    def _run() -> None:
        try:
            client.run(token, log_handler=None)
        except Exception:
            logger.error("discord: połączenie zerwane lub nieprawidłowy token")

    handler = _DiscordLogHandler()
    handler.setLevel(min_level)
    logger.attach_handler(handler)
    logger.on_error_screenshot(_enqueue_screenshot)

    threading.Thread(target=_run, name="discord-ogame", daemon=True).start()
    _started = True
    logger.info("discord: start (kanał %s)", channel_id)
    return True
