"""ZIP logów pod limit Discorda. Zostaje najnowszy koniec bot.log."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from backend.bot.log.logger import current_log_dir

# Najpierw najważniejsze. Jak brakuje miejsca, odpadają od końca listy.
SHARE_NAMES = (
    "bot.log",
    "errors.log",
    "dispatch_audit.log",
    "ui.log",
    "bot.log.1",
    "errors.log.1",
)

DEFAULT_LIMIT = 10 * 1024 * 1024 - 32 * 1024


def _tail(data: bytes, n: int) -> bytes:
    if n <= 0 or not data:
        return b""
    if n >= len(data):
        return data
    chunk = data[-n:]
    cut = chunk.find(b"\n")
    if cut >= 0 and cut + 1 < len(chunk):
        chunk = chunk[cut + 1 :]
    return chunk


def _zip(parts: list[tuple[str, bytes]]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, data in parts:
            if data:
                zf.writestr(name, data)
    return buf.getvalue()


def pack_logs(limit_bytes: int, folder: Path | None = None) -> tuple[bytes, str]:
    """ZIP nie większy niż limit. Pusty ZIP = brak logów albo nic się nie mieści."""
    limit = max(1024, int(limit_bytes or DEFAULT_LIMIT))
    root = folder if folder is not None else current_log_dir()
    loaded: list[tuple[str, bytes]] = []
    for name in SHARE_NAMES:
        path = root / name
        if not path.is_file():
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if data:
            loaded.append((name, data))
    if not loaded:
        return b"", "brak plików logów"

    bot = b""
    rest: list[tuple[str, bytes]] = []
    for name, data in loaded:
        if name == "bot.log":
            bot = data
        else:
            rest.append((name, data))

    def build(bot_chunk: bytes, extras: list[tuple[str, bytes]]) -> bytes:
        parts: list[tuple[str, bytes]] = []
        if bot_chunk:
            parts.append(("bot.log", bot_chunk))
        parts.extend(extras)
        return _zip(parts)

    extras = list(rest)
    while extras and len(build(b"", extras)) > limit:
        extras.pop()

    full = build(bot, extras)
    if len(full) <= limit:
        names = [name for name, _data in (("bot.log", bot),) if bot] + [n for n, _d in extras]
        return full, "wysłano " + ", ".join(names)

    lo = 0
    hi = len(bot)
    best = build(b"", extras) if extras and len(build(b"", extras)) <= limit else b""
    while lo <= hi:
        mid = (lo + hi) // 2
        blob = build(_tail(bot, mid), extras)
        if blob and len(blob) <= limit:
            best = blob
            lo = mid + 1
        else:
            hi = mid - 1
    if not best:
        return b"", "log nie mieści się w limicie Discorda"
    return best, "przycięto do limitu Discorda — najnowszy koniec bot.log"
