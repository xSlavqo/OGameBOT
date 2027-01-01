"""Punkty gracza TOP1 z rankingu gry. Zapas: expedition_top1_points."""

from __future__ import annotations

import re
import time
from datetime import date
from pathlib import Path
from typing import Any

from backend.bot.core.state.json_io import load_file, save_file_atomic
from backend.bot.core.state.settings import settings
from backend.bot.log import logger

PROJECT_DIR = Path(__file__).resolve().parents[4]
TOP1_PATH = PROJECT_DIR / "runtime" / "expo_top1.json"

_POS1_RE = re.compile(
    r'highscorePositionIcon\s+position1(?!\d).*?<td class="score[^"]*"[^>]*>\s*([0-9.\s]+)',
    re.I | re.S,
)
_SCORE_RE = re.compile(
    r'<td class="score[^"]*"[^>]*>\s*([0-9][0-9.\s]*)\s*</td>',
    re.I | re.S,
)
_NAME_RE = re.compile(
    r'highscorePositionIcon\s+position1(?!\d).*?playername[^>]*>\s*([^<]+)',
    re.I | re.S,
)

_retry_at = 0.0
# Najwyższy próg cargo_base_from_top1 (znaleziska 5 mln).
TOP1_MAX_POINTS = 100_000_000


def top1_path() -> Path:
    from backend.bot.game.account.store import ACCOUNT_PATH

    return Path(ACCOUNT_PATH).resolve().parent / "expo_top1.json"


def parse_top1_from_html(html: str) -> dict[str, Any]:
    """Wyciągnij punkty gracza nr 1 z HTML rankingu."""
    text = str(html or "")
    points = 0
    match = _POS1_RE.search(text)
    if match:
        points = _parse_points(match.group(1))
    if points <= 0:
        for raw in _SCORE_RE.findall(text):
            n = _parse_points(raw)
            if n > 0:
                points = n
                break
    name = ""
    nm = _NAME_RE.search(text)
    if nm:
        name = re.sub(r"\s+", " ", nm.group(1)).strip()
    return {"points": points, "name": name}


def _parse_points(raw: str) -> int:
    digits = re.sub(r"[^\d]", "", str(raw or ""))
    if not digits:
        return 0
    try:
        return int(digits)
    except ValueError:
        return 0


def load_top1() -> dict[str, Any]:
    data = load_file(top1_path())
    return data if isinstance(data, dict) else {}


def save_top1(data: dict[str, Any]) -> None:
    save_file_atomic(top1_path(), data)


def fallback_top1_points() -> int:
    try:
        return max(0, int(settings.expedition_top1_points or 0))
    except (TypeError, ValueError):
        return 0


def top1_scan_enabled() -> bool:
    from backend.bot.core.state.settings import as_bool

    return as_bool(getattr(settings, "expedition_top1_scan", False), False)


def effective_top1() -> dict[str, Any]:
    """Ranking z pliku; gdy skan wyłączony — najwyższy próg."""
    if not top1_scan_enabled():
        return {
            "points": TOP1_MAX_POINTS,
            "at": 0.0,
            "date": "",
            "name": "",
            "source": "najwyższy próg (ręcznie)",
        }
    row = load_top1()
    points = 0
    try:
        points = int(row.get("points") or 0)
    except (TypeError, ValueError):
        points = 0
    if points > 0:
        return {
            "points": points,
            "at": float(row.get("at") or 0),
            "date": str(row.get("date") or ""),
            "name": str(row.get("name") or ""),
            "source": str(row.get("source") or "ranking"),
        }
    return {
        "points": fallback_top1_points(),
        "at": 0.0,
        "date": "",
        "name": "",
        "source": "settings",
    }


def effective_top1_points() -> int:
    return int(effective_top1().get("points") or 0)


def top1_fresh_today(*, today: str | None = None) -> bool:
    row = load_top1()
    day = today or date.today().isoformat()
    try:
        points = int(row.get("points") or 0)
    except (TypeError, ValueError):
        points = 0
    return points > 0 and str(row.get("date") or "") == day


def remember_top1(points: int, *, name: str = "", now: float | None = None) -> dict[str, Any]:
    moment = time.time() if now is None else float(now)
    data = {
        "points": max(0, int(points or 0)),
        "name": str(name or ""),
        "at": moment,
        "date": date.fromtimestamp(moment).isoformat(),
        "source": "ranking",
    }
    save_top1(data)
    return data


def tick_top1_scan(context) -> dict[str, Any]:
    """Raz na dobę: Statystyki → punkty gracza nr 1."""
    global _retry_at
    if not top1_scan_enabled():
        return {"ok": True, "reason": "off"}
    now = time.time()
    if top1_fresh_today():
        return {"ok": True, "reason": "fresh"}
    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}

    from backend.bot.browser.chrome import find_game_page, is_game_url
    from backend.bot.browser.human.delays import human_delay
    from backend.bot.game.expeditions.tick import expeditions_busy
    from backend.bot.game.nav.left import go_to_highscore, go_to_overview

    if expeditions_busy():
        return {"ok": True, "reason": "busy"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}

    if not go_to_highscore(page):
        _retry_at = now + 60
        logger.info("TOP1: nie otworzyłem rankingu — ponowię")
        return {"ok": False, "reason": "nav"}
    human_delay(0.8, 0.25)
    html = ""
    try:
        html = str(page.content() or "")
    except Exception as exc:
        logger.debug("TOP1 content: %s", exc)
    parsed = parse_top1_from_html(html)
    points = int(parsed.get("points") or 0)
    try:
        go_to_overview(page)
    except Exception:
        pass
    if points <= 0:
        _retry_at = time.time() + 120
        logger.info("TOP1: ranking bez punktów — zapas z ustawień")
        return {"ok": False, "reason": "unread"}
    saved = remember_top1(points, name=str(parsed.get("name") or ""), now=time.time())
    logger.info("TOP1: %s pkt (%s)", saved["points"], saved.get("name") or "?")
    try:
        from backend.bot.game.expeditions.need import refresh_expo_need

        refresh_expo_need()
    except Exception as exc:
        logger.debug("TOP1 expo_need: %s", exc)
    return {"ok": True, "points": points}
