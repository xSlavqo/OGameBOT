"""Most Discord — każde powiadomienie jako kolorowy Embed."""

from __future__ import annotations

import asyncio
import io
import logging
import queue
import shutil
import threading
from pathlib import Path
from typing import Any

import discord

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.log import logger
from backend.bot.log.logger import is_user_facing
from backend.integrations.discord.embeds import (
    build_embed_spec,
    discord_kind_allowed,
    normalize_kind,
)

_DIR = Path(__file__).resolve().parent
_CONFIG_PATH = _DIR / "config.json"
_EXAMPLE_PATH = _DIR / "config.example.json"

_DEFAULTS: dict[str, Any] = {
    "enabled": False,
    "token": "",
    "log_channel_id": 0,
    "mail_channel_id": 0,
    "min_level": "INFO",
    "allowed_user_ids": [],
    "logs_target": "channel",
    "logs_dm_user_id": 0,
}

_LEVELS = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
}

_ALLOW_EVERYONE = discord.AllowedMentions(everyone=True)
_NO_MENTIONS = discord.AllowedMentions.none()

_started = False
_client: discord.Client | None = None
_loop: asyncio.AbstractEventLoop | None = None
_ready = threading.Event()
_send_lock = threading.Lock()


def _ensure_config() -> None:
    if _CONFIG_PATH.is_file():
        return
    if _EXAMPLE_PATH.is_file():
        shutil.copyfile(_EXAMPLE_PATH, _CONFIG_PATH)
        return
    _CONFIG_PATH.write_text(
        '{\n  "enabled": false,\n  "token": "",\n  "log_channel_id": 0,\n'
        '  "mail_channel_id": 0,\n  "min_level": "INFO",\n'
        '  "allowed_user_ids": [],\n  "logs_target": "channel",\n'
        '  "logs_dm_user_id": 0\n}\n',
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


def _id_or_zero(raw: Any) -> int:
    try:
        n = int(raw or 0)
    except (TypeError, ValueError):
        return 0
    return n if n > 0 else 0


def _logs_target(cfg: dict[str, Any]) -> str:
    target = str(cfg.get("logs_target") or "channel").strip().lower()
    return "dm" if target == "dm" else "channel"


def get_discord_settings() -> dict[str, str]:
    """Token i kanał dla panelu. Kanał jako tekst — ID Discorda nie mieści się w JS Number."""
    cfg = _load_config()
    channel_id = _id_or_zero(cfg.get("log_channel_id"))
    dm_id = _id_or_zero(cfg.get("logs_dm_user_id"))
    return {
        "discord_token": str(cfg.get("token") or ""),
        "discord_log_channel_id": str(channel_id) if channel_id > 0 else "",
        "discord_logs_target": _logs_target(cfg),
        "discord_logs_dm_user_id": str(dm_id) if dm_id > 0 else "",
    }


def save_discord_settings(
    *,
    token: str | None = None,
    channel_id: str | None = None,
    logs_target: str | None = None,
    logs_dm_user_id: str | None = None,
) -> None:
    """Zapisz token, kanał albo cel logów. Reszta config.json zostaje."""
    _ensure_config()
    raw = load_file(_CONFIG_PATH)
    cfg = dict(_DEFAULTS)
    for key in _DEFAULTS:
        if key in raw:
            cfg[key] = raw[key]
    if token is not None:
        cfg["token"] = str(token).strip()
    if channel_id is not None:
        text = str(channel_id).strip()
        if not text:
            cfg["log_channel_id"] = 0
        else:
            if not text.isdigit():
                raise ValueError("kanał musi być liczbą (ID Discorda)")
            cfg["log_channel_id"] = int(text)
    if logs_target is not None:
        want = str(logs_target or "channel").strip().lower()
        if want not in ("channel", "dm"):
            raise ValueError("cel logów: channel albo dm")
        cfg["logs_target"] = want
    if logs_dm_user_id is not None:
        text = str(logs_dm_user_id).strip()
        if not text:
            cfg["logs_dm_user_id"] = 0
        else:
            if not text.isdigit():
                raise ValueError("użytkownik musi być liczbą (ID Discorda)")
            cfg["logs_dm_user_id"] = int(text)
    saved_channel = _id_or_zero(cfg.get("log_channel_id"))
    saved_dm = _id_or_zero(cfg.get("logs_dm_user_id"))
    cfg["enabled"] = bool(str(cfg.get("token") or "").strip() and (saved_channel > 0 or saved_dm > 0))
    save_file_atomic(_CONFIG_PATH, cfg)


def spec_to_embed(spec: dict[str, Any]) -> discord.Embed:
    embed = discord.Embed(
        title=str(spec.get("title") or "System"),
        description=str(spec.get("description") or "—"),
        color=int(spec.get("color") or 0x64748B),
    )
    for field in spec.get("fields") or []:
        if not isinstance(field, dict):
            continue
        embed.add_field(
            name=str(field.get("name") or "—")[:256],
            value=str(field.get("value") or "—")[:1024],
            inline=bool(field.get("inline", True)),
        )
    footer = str(spec.get("footer") or "").strip()
    if footer:
        embed.set_footer(text=footer[:2048])
    return embed


def record_to_embed_spec(record: logging.LogRecord) -> dict[str, Any] | None:
    """LogRecord → spec embeda. None = nie wysyłaj na Discord."""
    if not is_user_facing(record):
        return None
    raw_kind = str(getattr(record, "discord_kind", "") or "")
    is_error = record.levelno >= logging.ERROR
    kind = normalize_kind(raw_kind, is_error=is_error)
    if record.levelno >= logging.WARNING and not raw_kind and not is_error:
        kind = "warn"
    if not discord_kind_allowed(kind):
        return None
    ping = bool(getattr(record, "discord_ping", False))
    fields = getattr(record, "discord_fields", None)
    if not isinstance(fields, dict):
        fields = {}
    return build_embed_spec(
        kind,
        record.getMessage(),
        fields=fields,
        ping=ping,
        is_error=is_error,
    )


def start_discord_bot() -> bool:
    """Uruchom Discord w tle + handler logów. False = wyłączony / zły config."""
    global _started
    if _started:
        return True

    cfg = _load_config()
    token = str(cfg.get("token") or "").strip()
    channel_id = _id_or_zero(cfg.get("log_channel_id"))
    dm_id = _id_or_zero(cfg.get("logs_dm_user_id"))

    if not token or (channel_id <= 0 and dm_id <= 0):
        if cfg.get("enabled"):
            logger.warning(
                "discord: uzupełnij token i kanał albo ID użytkownika w "
                "backend/integrations/discord/config.json"
            )
        return False

    min_level = _LEVELS.get(str(cfg.get("min_level") or "INFO").upper(), logging.INFO)
    if min_level > logging.INFO:
        min_level = logging.INFO
    msg_queue: queue.Queue[dict[str, Any]] = queue.Queue()

    class _DiscordLogHandler(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            try:
                spec = record_to_embed_spec(record)
                if spec is None:
                    return
                msg_queue.put_nowait(spec)
            except Exception:
                self.handleError(record)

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
        global _client, _loop
        _client = client
        _loop = asyncio.get_running_loop()
        _ready.set()
        if channel_id <= 0:
            logger.debug("discord | ready (bez kanału powiadomień)")
            return
        log_channel = await _resolve_channel(channel_id)
        if log_channel is None:
            logger.error("discord: nie znaleziono kanału logów id=%s", channel_id)
            return

        logger.debug("discord | ready channel=%s", channel_id)

        while not client.is_closed():
            try:
                spec = msg_queue.get_nowait()
            except queue.Empty:
                await asyncio.sleep(0.4)
                continue
            try:
                ping = bool(spec.get("ping"))
                await log_channel.send(
                    content="@everyone" if ping else None,
                    embed=spec_to_embed(spec),
                    allowed_mentions=_ALLOW_EVERYONE if ping else _NO_MENTIONS,
                )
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

    threading.Thread(target=_run, name="discord-ogame", daemon=True).start()
    _started = True
    if channel_id > 0:
        logger.info("discord: start (kanał %s)", channel_id)
    else:
        logger.info("discord: start (prywatna wiadomość)")
    return True


def _upload_limit(dest: Any) -> int:
    from backend.bot.log.share import DEFAULT_LIMIT

    guild = getattr(dest, "guild", None)
    raw = 0
    if guild is not None:
        try:
            raw = int(getattr(guild, "filesize_limit", 0) or 0)
        except (TypeError, ValueError):
            raw = 0
    if raw <= 0:
        return DEFAULT_LIMIT
    return max(256 * 1024, raw - 32 * 1024)


def send_logs_to_discord() -> dict[str, Any]:
    """ZIP logów na kanał albo PW. Mieści tyle, ile pozwala limit Discorda."""
    from backend.bot.log.share import pack_logs

    if not _send_lock.acquire(blocking=False):
        return {"ok": False, "message": "wysyłka już trwa"}
    try:
        cfg = _load_config()
        token = str(cfg.get("token") or "").strip()
        if not token:
            return {"ok": False, "message": "uzupełnij token Discorda w Ustawieniach"}
        target = _logs_target(cfg)
        channel_id = _id_or_zero(cfg.get("log_channel_id"))
        dm_id = _id_or_zero(cfg.get("logs_dm_user_id"))
        if target == "dm":
            if dm_id <= 0:
                return {"ok": False, "message": "wpisz ID użytkownika do prywatnej wiadomości"}
        elif channel_id <= 0:
            return {"ok": False, "message": "wpisz ID kanału powiadomień"}

        if not start_discord_bot():
            return {"ok": False, "message": "Discord nie wystartował — sprawdź token i cel"}
        if not _ready.wait(25):
            return {"ok": False, "message": "Discord jeszcze się nie połączył"}
        loop = _loop
        client = _client
        if loop is None or client is None:
            return {"ok": False, "message": "Discord nie jest gotowy"}

        async def _send() -> str:
            if target == "dm":
                dest = await client.fetch_user(dm_id)
                where = "prywatną wiadomość"
            else:
                dest = client.get_channel(channel_id)
                if dest is None:
                    dest = await client.fetch_channel(channel_id)
                where = "kanał"
            limit = _upload_limit(dest)
            data, note = pack_logs(limit)
            if not data:
                raise RuntimeError(note)
            mb = len(data) / (1024 * 1024)
            payload = discord.File(io.BytesIO(data), filename="ogamebot-logi.zip")
            await dest.send(
                content=f"Logi OGameBOT · {mb:.1f} MB · {note}",
                file=payload,
            )
            return f"wysłano {mb:.1f} MB na {where}"

        fut = asyncio.run_coroutine_threadsafe(_send(), loop)
        try:
            message = fut.result(timeout=90)
        except discord.Forbidden:
            if target == "dm":
                return {
                    "ok": False,
                    "message": "Discord odmówił PW. Bot i Ty musicie być na wspólnym serwerze, a prywatne wiadomości włączone.",
                }
            return {"ok": False, "message": "Discord odmówił wysyłki na kanał"}
        except Exception as exc:
            text = str(exc).strip() or "nie udało się wysłać logów"
            return {"ok": False, "message": text}
        return {"ok": True, "message": message}
    finally:
        _send_lock.release()
