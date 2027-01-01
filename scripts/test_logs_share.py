"""ZIP logów mieści się w limicie i zostawia najnowszy koniec bot.log."""

from __future__ import annotations

import os
import sys
import tempfile
import zipfile
from io import BytesIO
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.log.share import pack_logs


def test_pack_keeps_newest_under_limit() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-share-"))
    old_lines = [f"stara-{i:05d}-{os.urandom(24).hex()}\n" for i in range(800)]
    new_lines = [f"nowa-{i:05d}-{os.urandom(24).hex()}\n" for i in range(20)]
    (folder / "bot.log").write_text("".join(old_lines + new_lines), encoding="utf-8")
    (folder / "errors.log").write_text("blad testowy\n", encoding="utf-8")

    limit = 8 * 1024
    blob, note = pack_logs(limit, folder)
    assert blob, note
    assert len(blob) <= limit, (len(blob), limit, note)
    with zipfile.ZipFile(BytesIO(blob)) as zf:
        names = set(zf.namelist())
        assert "bot.log" in names
        text = zf.read("bot.log").decode("utf-8")
    assert "nowa-00019" in text
    assert "stara-00000" not in text


def test_pack_full_when_small() -> None:
    folder = Path(tempfile.mkdtemp(prefix="ogame-share-"))
    (folder / "bot.log").write_bytes(b"krotki log\n")
    blob, note = pack_logs(64 * 1024, folder)
    assert blob, note
    with zipfile.ZipFile(BytesIO(blob)) as zf:
        assert zf.read("bot.log") == b"krotki log\n"


if __name__ == "__main__":
    test_pack_keeps_newest_under_limit()
    test_pack_full_when_small()
    print("ok")
