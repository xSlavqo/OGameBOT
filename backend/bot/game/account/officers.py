"""Oficerowie z paska gry (#officers) → account.officers + recalc."""

from __future__ import annotations

import time
from typing import Any

from backend.bot.browser.chrome import find_game_page, is_game_url
from backend.bot.game.account.store import mutate_account, persist_account
from backend.bot.log import logger

_NAMES = ("commander", "admiral", "engineer", "geologist", "technocrat")

# Pierwszy skan zaraz po wejściu w uniwersum; potem kontrolnie co pół godziny.
OFFICERS_GAP_S = 30 * 60
_last_scan_at = 0.0


def read_officers_from_page(page) -> dict[str, bool] | None:
    """#officers a.<rola>.on → True. Brak paska → None."""
    try:
        data = page.evaluate(
            """() => {
                const root = document.querySelector('#officers');
                if (!root) return null;
                const names = ['commander', 'admiral', 'engineer', 'geologist', 'technocrat'];
                const out = {};
                for (const name of names) {
                    const a = root.querySelector('a.' + name);
                    out[name] = !!(a && a.classList.contains('on'));
                }
                return out;
            }"""
        )
    except Exception as exc:
        logger.debug("officers: evaluate — %s", exc)
        return None
    if not isinstance(data, dict):
        return None
    return {name: bool(data.get(name)) for name in _NAMES}


def apply_officers(flags: dict[str, bool]) -> bool:
    """Zapisz flagi gdy się zmieniły; recalc planet. True = zapisano zmianę."""
    info: dict[str, Any] = {"changed": False, "active": [], "staff": False}

    def _apply(account) -> bool:
        changed = False
        for name in _NAMES:
            want = bool(flags.get(name))
            if bool(account.officers.get(name)) != want:
                account.officers[name] = want
                changed = True
        if not changed:
            return False
        for planet in account.planets.values():
            planet.recalc()
        info["changed"] = True
        info["active"] = [name for name in _NAMES if account.officers.get(name)]
        info["staff"] = account.commanding_staff
        return True

    changed = bool(mutate_account(_apply, save=False))
    if not changed:
        return False
    persist_account()
    active = list(info["active"] or [])
    logger.info(
        "Oficerowie z paska: %s (sztab=%s)",
        ", ".join(active) if active else "brak",
        info["staff"],
    )
    return True


def tick_officers(context, *, force: bool = False) -> dict[str, Any]:
    """Odczyt #officers. force=True = od razu (start sesji); inaczej co OFFICERS_GAP_S."""
    global _last_scan_at
    now = time.time()
    if not force and _last_scan_at > 0 and now - _last_scan_at < OFFICERS_GAP_S:
        return {"ok": True, "reason": "throttle", "changed": False}

    page = find_game_page(context)
    if page is None:
        return {"ok": False, "reason": "no_game_page", "changed": False}
    try:
        url = str(page.url or "")
    except Exception:
        url = ""
    if not is_game_url(url):
        return {"ok": False, "reason": "not_on_game", "changed": False}

    flags = read_officers_from_page(page)
    if flags is None:
        return {"ok": False, "reason": "no_officers_bar", "changed": False}

    _last_scan_at = now
    changed = apply_officers(flags)
    return {"ok": True, "reason": "scanned", "changed": changed, "officers": flags}
