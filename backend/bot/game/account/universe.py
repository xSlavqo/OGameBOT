"""Skan overlay „Ustawienia serwera”: otwórz → odczyt → zamknij."""

from __future__ import annotations

import re
import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.core.state.settings import settings
from backend.bot.game.account.store import load_account, mutate_account
from backend.bot.log import logger

_LINK = (
    'a.overlay[data-overlay-class="serversettingsoverlay"], '
    'a.overlay[href*="component=serversettings"], '
    'a[data-overlay-title="Ustawienia serwera"]'
)
_OVERLAY = (
    ".overlayDiv.serversettingsoverlay, "
    ".ui-dialog .serversettingsoverlay, "
    ".serversettingsoverlay"
)
_CLOSE = (
    ".ui-dialog:has(.serversettingsoverlay) button.ui-dialog-titlebar-close",
    ".ui-dialog.ui-front button.ui-dialog-titlebar-close",
)

_READ_JS = """() => {
    const root = document.querySelector(
        '.overlayDiv.serversettingsoverlay, .serversettingsoverlay'
    );
    if (!root) return null;
    const dlg = root.closest('.ui-dialog');
    const titleEl = dlg && dlg.querySelector('.ui-dialog-title');
    const header = root.querySelector('thick-headline-header p, thick-headline-header');
    const rows = [];
    root.querySelectorAll('.technology-fullrow').forEach((row) => {
        const icon = row.querySelector('server-settings-icon');
        let key = '';
        if (icon) {
            const cls = String(icon.getAttribute('class') || '').trim().split(/\\s+/);
            key = cls.find((c) => c && c !== 'bordered') || '';
        }
        const span = row.querySelector('span');
        const text = (span ? span.textContent : row.textContent || '')
            .replace(/\\s+/g, ' ').trim();
        const emoji = row.querySelector('.emoji');
        let on = null;
        if (emoji) on = emoji.classList.contains('activated');
        rows.push({ key, text, on });
    });
    const title = ((header && header.textContent) || (titleEl && titleEl.textContent) || '')
        .replace(/\\s+/g, ' ').trim();
    return { title, rows };
}"""

# ikona overlay → pole w account.universe
_KEYS = {
    "acs_active": ("acs", "bool"),
    "darkmatter_bonus": ("darkmatter_bonus", "int"),
    "debris_defense": ("debris_defense", "pct"),
    "debris_fleet": ("debris_fleet", "pct"),
    "debris_deuterium": ("debris_deuterium", "bool"),
    "deuterium_save": ("deuterium_factor", "save"),
    "fleetspeed_holding": ("fleet_speed_holding", "mul"),
    "fleetspeed_peace": ("fleet_speed_peaceful", "mul"),
    "fleetspeed_war": ("fleet_speed_war", "mul"),
    "ignore_empty": ("ignore_empty", "bool"),
    "ignore_inactive": ("ignore_inactive", "bool"),
    "number_galaxies": ("galaxies", "int"),
    "planetfield_bonus": ("planet_fields_bonus", "int"),
    "speedfactor": ("economy_speed", "mul"),
    "speedfactor_research": ("research_speed", "mul"),
}

_retry_at = 0.0


def _num(text: str) -> float | None:
    match = re.search(r"(\d+(?:[.,]\d+)?)", str(text or "").replace("\xa0", " "))
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", "."))
    except ValueError:
        return None


def _mul(text: str) -> float | None:
    match = re.search(r"x\s*(\d+(?:[.,]\d+)?)", str(text or ""), re.I)
    if match:
        try:
            return float(match.group(1).replace(",", "."))
        except ValueError:
            return None
    return _num(text)


def _pct(text: str) -> float | None:
    match = re.search(r"([+-]?\d+(?:[.,]\d+)?)\s*%", str(text or ""))
    if match:
        try:
            return float(match.group(1).replace(",", "."))
        except ValueError:
            return None
    return _num(text)


def _save_factor(text: str) -> float | None:
    pct = _pct(text)
    if pct is None:
        return None
    return max(0.0, (100.0 - pct) / 100.0)


def _parse_value(kind: str, text: str, on: Any) -> Any:
    if kind == "bool":
        if on is True:
            return True
        if on is False:
            return False
        return None
    if kind == "mul":
        return _mul(text)
    if kind == "pct":
        return _pct(text)
    if kind == "save":
        return _save_factor(text)
    if kind == "int":
        n = _num(text)
        return int(n) if n is not None else None
    return None


def detect_overlay(page) -> bool:
    return _visible(page, _OVERLAY)


def read_overlay(page) -> dict[str, Any] | None:
    try:
        data = page.evaluate(_READ_JS)
    except Exception:
        return None
    return data if isinstance(data, dict) and data.get("rows") else None


def apply_universe_scan(account, data: dict[str, Any], *, now: float | None = None) -> None:
    moment = time.time() if now is None else float(now)
    uni = dict(account.universe or {})
    rows_out: list[dict[str, Any]] = []
    for raw in data.get("rows") or []:
        if not isinstance(raw, dict):
            continue
        key = str(raw.get("key") or "").strip()
        text = str(raw.get("text") or "").strip()
        on = raw.get("on")
        if on is not True and on is not False:
            on = None
        mapped = _KEYS.get(key)
        number = None
        if mapped:
            number = _parse_value(mapped[1], text, on)
            if number is not None:
                uni[mapped[0]] = number
        rows_out.append({"key": key, "text": text, "on": on, "value": number})
    title = str(data.get("title") or "").strip()
    if title:
        uni["title"] = title
    uni["rows"] = rows_out
    account.universe = uni
    account.universe_scanned_at = moment
    eco = uni.get("economy_speed")
    try:
        eco_f = float(eco) if eco is not None else 0.0
    except (TypeError, ValueError):
        eco_f = 0.0
    if eco_f > 0:
        account.economy_speed = eco_f


def _visible(page, selector: str) -> bool:
    loc = page.locator(selector).first
    try:
        return loc.count() > 0 and loc.is_visible()
    except Exception:
        return False


def _open_overlay(page) -> bool:
    if detect_overlay(page):
        return True
    link = page.locator(_LINK).first
    try:
        if link.count() < 1:
            return False
    except Exception:
        return False
    human_click(link, dismiss=False, scroll=True)
    deadline = time.time() + 10
    while time.time() < deadline:
        if detect_overlay(page):
            return True
        time.sleep(0.25)
    return False


def _close_overlay(page) -> None:
    loc = None
    for sel in _CLOSE:
        cand = page.locator(sel).first
        try:
            if cand.count() > 0:
                loc = cand
                break
        except Exception:
            continue
    if loc is None:
        return
    try:
        human_click(loc, dismiss=False, scroll=False)
        human_delay(0.4, 0.12)
    except Exception:
        pass


def _save_scan(data: dict[str, Any], *, now: float | None = None) -> dict[str, Any]:
    def _apply(account) -> dict[str, Any]:
        apply_universe_scan(account, data, now=now)
        return {
            "eco": account.universe.get("economy_speed"),
            "research": account.universe.get("research_speed"),
            "title": account.universe.get("title") or "",
        }

    saved = mutate_account(_apply)
    logger.info(
        "Skan serwera: %s wierszy, eco=x%s badania=x%s",
        len(data.get("rows") or []),
        saved.get("eco"),
        saved.get("research"),
    )
    return {
        "ok": True,
        "reason": "scanned",
        "n": len(data.get("rows") or []),
        "title": saved.get("title") or "",
    }


def _expo_busy() -> bool:
    try:
        from backend.bot.game.expeditions.tick import expeditions_busy

        return bool(expeditions_busy())
    except Exception:
        return False


def _planets_need_onboard() -> bool:
    try:
        from backend.bot.game.account.autobuild import planet_needs_onboard
    except Exception:
        return False
    account = load_account()
    return any(planet_needs_onboard(row) for row in account.planets.values())


def request_universe_scan() -> dict[str, Any]:
    settings.universe_scan_now = True
    logger.info("Skan ustawień serwera: w kolejce (przycisk WWW)")
    return {"ok": True, "queued": True}


def tick_universe_scan(context) -> dict[str, Any]:
    """Flaga universe_scan_now → overlay, odczyt, zamknięcie (gdy ekspo/onboard nie klikają)."""
    global _retry_at
    now = time.time()
    if not settings.universe_scan_now:
        return {"ok": True, "reason": "idle"}
    if settings.research_scan_now:
        return {"ok": True, "reason": "other_scan"}
    if now < _retry_at:
        return {"ok": True, "reason": "retry_wait"}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page"}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game"}
    if _expo_busy() or _planets_need_onboard():
        return {"ok": True, "reason": "busy"}

    if not _open_overlay(page):
        _retry_at = now + 20
        logger.info("Skan serwera: nie otworzyło overlay — ponowie")
        return {"ok": False, "reason": "nav"}
    human_delay(0.7, 0.2)
    data = None
    deadline = time.time() + 8
    while time.time() < deadline:
        data = read_overlay(page)
        if data:
            break
        time.sleep(0.25)
    result = _save_scan(data, now=now) if data else {"ok": False, "reason": "unread"}
    _close_overlay(page)
    if result.get("ok"):
        settings.universe_scan_now = False
    else:
        _retry_at = time.time() + 20
    return result
