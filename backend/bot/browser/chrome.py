"""
browser/chrome.py — proces Chrome, CDP, karta gry.

Profil: chrome-ogame-profil, CDP domyślnie 9223.
"""

from __future__ import annotations

import subprocess
import sys
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from backend.bot.browser.human.delays import human_delay
from backend.bot.core.state.settings import resolve_path, settings
from backend.bot.log import logger

# Instancja Playwright z run_bot — do attach_cdp / bounce_cdp.
_playwright = None


def bind_playwright(playwright) -> None:
    """Zapamiętaj Playwright (reconnect CDP)."""
    global _playwright
    _playwright = playwright


def get_bound_playwright():
    """Instancja z bind_playwright() albo None."""
    return _playwright


class BrowserClosed(Exception):
    """Chrome lub karta gry została zamknięta podczas operacji CDP."""


def is_browser_closed_error(exc: BaseException) -> bool:
    name = type(exc).__name__
    if name in ("BrowserClosed", "TargetClosedError"):
        return True
    msg = str(exc).lower()
    needles = (
        "target closed",
        "browser has been closed",
        "connection closed",
        "browser closed",
    )
    return any(n in msg for n in needles)


def raise_if_browser_closed(exc: BaseException) -> None:
    if is_browser_closed_error(exc):
        raise BrowserClosed(str(exc) or type(exc).__name__) from exc


def is_cdp_ready() -> bool:
    """Czy Chrome nasłuchuje na porcie debug."""
    try:
        url = f"{settings.cdp_url}/json/version"
        with urllib.request.urlopen(url, timeout=1) as response:
            return response.status == 200
    except (urllib.error.URLError, TimeoutError, OSError):
        return False


def ensure_chrome_process() -> None:
    """Uruchom Chrome z chrome-ogame-profil, jeśli CDP nie działa."""
    if is_cdp_ready():
        return

    chrome_path = resolve_path(settings.chrome_path)
    if not chrome_path.is_file():
        raise FileNotFoundError(f"Nie znaleziono Chrome: {chrome_path}")

    profile_dir = resolve_path(settings.chrome_profile_dir)
    profile_dir.mkdir(parents=True, exist_ok=True)
    cdp_port = int(settings.cdp_port)

    # Pełne Chrome (nie popup/app): max okno, bez first-run.
    subprocess.Popen(
        [
            str(chrome_path),
            f"--remote-debugging-port={cdp_port}",
            "--remote-allow-origins=*",
            f"--user-data-dir={profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-infobars",
            "--start-maximized",
            "--disable-backgrounding-occluded-windows",
            "--disable-renderer-backgrounding",
            "--disable-background-timer-throttling",
            "--disable-features=CalculateNativeWinOcclusion,IntensiveWakeUpThrottling",
            str(settings.lobby_url),
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    for _ in range(40):
        if is_cdp_ready():
            return
        time.sleep(0.25)

    raise TimeoutError(
        f"Chrome nie otworzył portu {cdp_port}. "
        "Zamknij inne Chrome z tym samym profilem i spróbuj ponownie."
    )


def start_chrome(playwright):
    """Upewnij się, że Chrome działa; podłącz Playwright przez CDP."""
    ensure_chrome_process()
    browser = playwright.chromium.connect_over_cdp(str(settings.cdp_url))
    if not browser.contexts:
        raise RuntimeError("Połączono z Chrome, ale brak kontekstu (okna).")
    context = browser.contexts[0]
    _maximize_chrome_windows(browser)
    return browser, context


def _maximize_chrome_windows(browser) -> None:
    """Pełny ekran tylko gdy okno nie jest już maximized — bez zbędnego „pingu” fokusu."""
    try:
        contexts = list(browser.contexts)
        if not contexts:
            return
        pages = list(contexts[0].pages)
        if not pages:
            return
        cdp = pages[0].context.new_cdp_session(pages[0])
        targets = cdp.send("Browser.getWindowForTarget")
        window_id = targets.get("windowId")
        if window_id is None:
            return
        bounds = cdp.send("Browser.getWindowBounds", {"windowId": window_id}) or {}
        state = str((bounds.get("bounds") or bounds).get("windowState") or "")
        if state == "maximized":
            return
        cdp.send(
            "Browser.setWindowBounds",
            {"windowId": window_id, "bounds": {"windowState": "maximized"}},
        )
        logger.debug("Chrome: okno zmaksymalizowane")
    except Exception as exc:
        logger.debug("Chrome: maximize pominięte — %s", exc)


def detach_cdp(*, page=None, context=None, browser=None) -> None:
    """Odepnij Playwright od Chrome (Chrome zostaje włączony)."""
    if browser is None and page is not None:
        try:
            browser = page.context.browser
        except Exception:
            browser = None
    if browser is None and context is not None:
        try:
            browser = context.browser
        except Exception:
            browser = None
    if browser is None:
        logger.debug("CDP: detach — brak browser (już odpięty?)")
        return
    try:
        browser.close()
    except Exception as exc:
        logger.warning("CDP: close przy detach — %s", exc)
    logger.info("CDP: odpięty (Chrome zostaje)")


def attach_cdp():
    """Podłącz Playwright z powrotem przez CDP."""
    pw = get_bound_playwright()
    if pw is None:
        raise RuntimeError("attach_cdp: brak bind_playwright() — nie podłączę CDP")
    browser, context = start_chrome(pw)
    logger.info("CDP: podłączony ponownie")
    return browser, context


def bounce_cdp(*, page=None, browser=None, wait_s: float = 5.0):
    """Odepnij CDP, poczekaj, podłącz znowu (np. przy logowaniu)."""
    if browser is None and page is not None:
        try:
            browser = page.context.browser
        except Exception:
            browser = None
    if browser is None:
        raise RuntimeError("bounce_cdp: brak browser — nie odepnę CDP")

    detach_cdp(browser=browser)
    wait = max(1.0, float(wait_s))
    logger.info("CDP: odpięty na ~%.0fs…", wait)
    time.sleep(wait)
    browser, context = attach_cdp()
    logger.info("CDP: podłączony ponownie po bounce")
    return browser, context


def _safe_page_url(page) -> str:
    try:
        return str(page.url or "")
    except Exception:
        return ""


def is_game_url(url: str) -> bool:
    """True = karta uniwersum (nie lobby, nie page=standalone gry)."""
    u = (url or "").lower()
    if "ogame.gameforge.com" not in u:
        return False
    if "lobby.ogame" in u:
        return False
    # OGame standalone (np. widok Imperium w grze) — bez eventlisty
    if "page=standalone" in u:
        return False
    # s278-pl…/game/… albo page=ingame
    if "/game/" in u or "page=ingame" in u or "component=overview" in u:
        return True
    # host świata bez ścieżki jeszcze
    host = urlparse(u).netloc
    if host.startswith("s") and "-pl.ogame" in host:
        return True
    return False


def is_lobby_url(url: str) -> bool:
    u = (url or "").lower()
    return "lobby.ogame.gameforge.com" in u


def find_lobby_page(context):
    """Karta lobby Gameforge (nie uniwersum sNNN-…)."""
    candidates = []
    for page in iter_all_pages(context):
        url = _safe_page_url(page)
        if is_lobby_url(url):
            candidates.append(page)
        elif "ogame.gameforge.com" in url.lower() and not is_game_url(url):
            candidates.append(page)
    return candidates[0] if candidates else None


def find_game_page(context):
    """Karta uniwersum OGame (sNNN-…/game/)."""
    host_pref = str(settings.universe_host or "").strip().lower()
    candidates = []
    for page in iter_all_pages(context):
        url = _safe_page_url(page)
        if not is_game_url(url):
            continue
        candidates.append(page)

    if host_pref:
        for page in candidates:
            host = urlparse(_safe_page_url(page)).netloc.lower()
            if host.startswith(host_pref):
                return page

    return candidates[0] if candidates else None


def iter_all_pages(context):
    """Wszystkie karty ze wszystkich kontekstów CDP (odświeżane na żywo)."""
    seen: set[int] = set()
    contexts = []
    try:
        contexts.append(context)
    except Exception:
        pass
    try:
        browser = context.browser
        if browser is not None:
            for ctx in list(browser.contexts):
                if ctx not in contexts:
                    contexts.append(ctx)
    except Exception:
        pass

    for ctx in contexts:
        try:
            pages = list(ctx.pages)
        except Exception:
            continue
        for page in pages:
            key = id(page)
            if key in seen:
                continue
            seen.add(key)
            yield page


def debug_open_urls(context) -> str:
    """Krótki dump URL-i (do logów przy timeout)."""
    parts = []
    for page in iter_all_pages(context):
        parts.append(_safe_page_url(page) or "(puste)")
    return " | ".join(parts) if parts else "(brak kart)"


def reload_page(page) -> None:
    """Odśwież stronę i zresetuj pamięć kursora."""
    from backend.bot.browser.input.mouse import clear_position
    from backend.bot.core.session.activity import mark_activity

    page.reload(wait_until="domcontentloaded")
    clear_position(page)
    human_delay(3.0, 1.0)
    mark_activity()


def kill_chrome_cdp() -> None:
    """Zabij proces Chrome nasłuchujący na porcie CDP OGame."""
    port = int(settings.cdp_port)
    pids = _pids_listening_on_port(port)
    if not pids:
        logger.info("Chrome: kill — brak procesu na porcie %s", port)
        return

    for pid in sorted(pids):
        logger.notify("Chrome: zabijam PID %s (port %s)", pid, port, kind="system")
        try:
            if sys.platform == "win32":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid), "/T"],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
            else:
                subprocess.run(
                    ["kill", "-9", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    check=False,
                )
        except Exception as exc:
            logger.warning("Chrome: kill PID %s — %s", pid, exc)

    for _ in range(40):
        if not is_cdp_ready():
            return
        time.sleep(0.25)
    logger.warning("Chrome: po kill nadal coś słucha na %s", port)


def _pids_listening_on_port(port: int) -> set[int]:
    """PID-y LISTENING na danym porcie TCP."""
    pids: set[int] = set()
    if sys.platform == "win32":
        try:
            out = subprocess.check_output(
                ["netstat", "-ano", "-p", "tcp"],
                text=True,
                errors="replace",
            )
        except Exception as exc:
            logger.warning("Chrome: netstat — %s", exc)
            return pids
        needle = f":{port}"
        for line in out.splitlines():
            if needle not in line or "LISTENING" not in line.upper():
                continue
            parts = line.split()
            if not parts:
                continue
            # lokalny adres musi kończyć się :port
            local = parts[1] if len(parts) > 1 else ""
            if not local.endswith(needle):
                continue
            try:
                pids.add(int(parts[-1]))
            except ValueError:
                continue
        return pids

    # Linux / macOS
    try:
        out = subprocess.check_output(
            ["lsof", "-t", f"-iTCP:{port}", "-sTCP:LISTEN"],
            text=True,
            errors="replace",
        )
        for line in out.splitlines():
            line = line.strip()
            if line.isdigit():
                pids.add(int(line))
    except Exception as exc:
        logger.warning("Chrome: lsof — %s", exc)
    return pids


def recover_closed_browser(*, old_context=None) -> tuple[object, bool]:
    """Po BrowserClosed: attach CDP. (context, ok)."""
    _ = old_context
    try:
        _browser, context = attach_cdp()
    except Exception as exc:
        logger.error("Chrome: recover attach_cdp — %s", exc)
        return old_context, False
    return context, True
