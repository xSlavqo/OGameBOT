"""
Lobby OGame → logowanie → lista kont → Graj na wybrane uniwersum → karta gry.

West ≠ s278 z góry: host (s278-pl) poznajemy z URL po wejściu i zapisujemy.
"""

from __future__ import annotations

import re
import time
from urllib.parse import urlparse

from backend.bot.browser.chrome import (
    debug_open_urls,
    find_game_page,
    find_lobby_page,
    is_game_url,
    iter_all_pages,
)
from backend.bot.browser.human.delays import human_delay
from backend.bot.browser.input.click import human_click
from backend.bot.core.control import StopRequested, control
from backend.bot.core.state.settings import settings
from backend.bot.log import logger

_ACCOUNT_NAV = ".accountNavButton"
_PLAY_LOBBY = 'a[href*="/accounts"] button.button-primary, a[href*="accounts"] button'
_ACCOUNT_ROW = "#accountlist .rt-tbody .rt-tr-group .rt-tr"
_PLAYER_LINK = 'a.textBeefy[href*="component=playerprofile"]'


def bootstrap_game_session(context) -> tuple[object, bool]:
    """
    Chrome już podłączony. Zwraca (context, ok).
    Po sukcesie: karta uniwersum otwarta, lobby zamknięte gdy da się.
    """
    # Karta świata już otwarta i zalogowana → od razu OK (bez lobby).
    existing = _find_logged_in_game(context)
    if existing is not None:
        return _finish_game_session(context, existing)

    page = _ensure_lobby(context)
    if page is None:
        logger.error("Sesja: brak karty lobby")
        return context, False

    if not wait_until_logged_in(page):
        return context, False

    if not open_accounts(page):
        return context, False

    # Konserwacja: nie klikaj martwego „Graj”. 10 min, F5, próba od listy kont.
    while True:
        clicked = click_play_on_universe(page)
        if clicked == "maintenance":
            logger.notify(
                "Konserwacja serwera — czekam 10 min, potem odświeżam lobby",
                kind="system",
            )
            control.set_notice("Konserwacja serwera — czekam 10 min")
            _wait_with_stop(10 * 60)
            try:
                page.reload(wait_until="domcontentloaded")
            except Exception as exc:
                logger.warning("Sesja: F5 po konserwacji — %s", exc)
            human_delay(2.0, 0.7)
            if not open_accounts(page):
                return context, False
            continue
        if not clicked:
            return context, False
        break

    human_delay(2.0, 0.8)
    game = wait_for_game_tab(context, timeout_s=60.0)
    if game is None:
        logger.error("Sesja: nie otworzyła się karta uniwersum")
        control.set_notice("Brak karty gry po Graj")
        return context, False

    # Gdy mimo patcha wszedł popup: przenieś URL do głównego okna lobby.
    game = _prefer_main_chrome_tab(context, game)
    return _finish_game_session(context, game)


def _find_logged_in_game(context):
    """Istniejąca karta uniwersum z nickiem w #bar — albo None."""
    preferred = str(settings.preferred_player or "").strip()
    game = find_game_page(context)
    if game is None:
        for page in iter_all_pages(context):
            try:
                url = str(page.url or "")
            except Exception:
                continue
            if is_game_url(url):
                game = page
                break
    if game is None:
        return None
    if not verify_ingame_logged_in(game):
        return None
    if preferred:
        nick = read_ingame_player_name(game)
        if nick and nick.casefold() != preferred.casefold():
            logger.info(
                "Sesja: karta gry jest (%s), ale inny nick niż preferred (%s)",
                nick,
                preferred,
            )
            return None
    logger.info("Sesja: karta uniwersum już zalogowana — pomijam lobby")
    return game


def _finish_game_session(context, game) -> tuple[object, bool]:
    """Zamknij lobby, zapisz host, potwierdź nick."""
    _close_non_game_tabs(context, keep=game)

    try:
        url = str(game.url or "")
    except Exception:
        url = ""
    host = _host_from_url(url)
    if host:
        prefix = host.split(".")[0]  # s278-pl
        if prefix and prefix != str(settings.universe_host or ""):
            settings.universe_host = prefix
            logger.notify("Uniwersum host: %s (z URL)", prefix, kind="system")

    if not verify_ingame_logged_in(game):
        logger.error("Sesja: brak nicka w grze — niepewne logowanie")
        control.set_notice("W grze nie widać nicka gracza")
        return context, False

    nick = read_ingame_player_name(game) or "?"
    logger.notify("Zalogowany w grze jako %s (%s)", nick, host or "?", kind="system")
    control.clear_notice()
    # Bez bring_to_front — własne loty / zwykły start nie wyciągają okna na wierzch.
    return context, True


def _ensure_lobby(context):
    page = find_lobby_page(context)
    if page is not None:
        return page
    # Otwórz lobby w pierwszej karcie / nowej
    try:
        pages = list(context.pages)
    except Exception:
        pages = []
    if pages:
        page = pages[0]
        page.goto(str(settings.lobby_url), wait_until="domcontentloaded")
        human_delay(2.0, 0.7)
        return page
    page = context.new_page()
    page.goto(str(settings.lobby_url), wait_until="domcontentloaded")
    human_delay(2.0, 0.7)
    return page


def is_lobby_logged_in(page) -> bool:
    """True gdy widać przycisk „Moje konto”."""
    loc = page.locator(_ACCOUNT_NAV).filter(has_text="Moje konto")
    try:
        return loc.count() > 0 and loc.first.is_visible()
    except Exception:
        return False


def wait_until_logged_in(page, *, poll_s: float = 2.0) -> bool:
    """Czeka na ręczne logowanie; panel dostaje komunikat „konto wylogowane”."""
    if is_lobby_logged_in(page):
        control.clear_notice()
        logger.info("Sesja: lobby — konto zalogowane")
        return True

    control.set_notice("Konto wylogowane — zaloguj się w Chrome")
    logger.notify("Konto wylogowane — czekam na „Moje konto”", kind="system")

    while True:
        control.raise_if_hard_stop()
        if control.should_stop_soft():
            raise StopRequested(hard=False, reason="stop podczas oczekiwania na login")
        try:
            page.bring_to_front()
        except Exception:
            pass
        if is_lobby_logged_in(page):
            control.clear_notice()
            logger.notify("Konto zalogowane w lobby", kind="system")
            human_delay(1.2, 0.4)
            return True
        time.sleep(max(0.5, float(poll_s)))


def open_accounts(page) -> bool:
    """Klik „Graj” → /accounts (albo już jesteśmy na liście)."""
    if _accounts_ready(page):
        return True

    btn = page.locator(_PLAY_LOBBY)
    try:
        visible = btn.count() > 0 and btn.first.is_visible()
    except Exception as exc:
        logger.warning("Sesja: open_accounts check — %s", exc)
        visible = False

    if not visible:
        base = str(settings.lobby_url).rstrip("/")
        if base.endswith("/pl_PL"):
            url = base + "/accounts"
        else:
            url = "https://lobby.ogame.gameforge.com/pl_PL/accounts"
        page.goto(url, wait_until="domcontentloaded")
        human_delay(2.0, 0.8)
        return _accounts_ready(page)

    human_delay(1.0, 0.4)
    human_click(btn.first, dismiss=False, scroll=False, checks=True)
    human_delay(2.2, 0.8)

    deadline = time.time() + 30.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        if _accounts_ready(page):
            return True
        time.sleep(0.5)
    logger.error("Sesja: lista kont (#accountlist) nie weszła")
    return False


def _accounts_ready(page) -> bool:
    try:
        if "accounts" not in (page.url or "").lower():
            # czasem SPA bez accounts w URL — wystarczy tabela
            pass
        rows = page.locator(_ACCOUNT_ROW)
        return rows.count() > 0
    except Exception:
        return False


def click_play_on_universe(page) -> bool:
    """
    Wybierz wiersz: universe_name (+ opcjonalnie preferred_player).
    Przy wielu trafieniach — najlepsza ranga (najmniejszy numer).
    """
    name = str(settings.universe_name or "").strip()
    preferred = str(settings.preferred_player or "").strip()
    if not name:
        logger.error("Sesja: ustaw universe_name w config/settings.json")
        control.set_notice("Brak universe_name w ustawieniach")
        return False

    rows = page.locator(_ACCOUNT_ROW)
    try:
        n = rows.count()
    except Exception:
        n = 0
    if n <= 0:
        logger.error("Sesja: pusta lista kont")
        return False

    matches: list[tuple[int, int, object]] = []  # (rank, index, row)
    for i in range(n):
        row = rows.nth(i)
        try:
            uni = row.locator(".server-name-cell").inner_text(timeout=2000).strip()
        except Exception:
            continue
        if uni.casefold() != name.casefold():
            continue
        try:
            player = row.locator(".player-cell").inner_text(timeout=1000).strip()
        except Exception:
            player = ""
        if preferred and player.casefold() != preferred.casefold():
            continue
        rank = _parse_rank(row)
        matches.append((rank, i, row))

    if not matches:
        msg = f"Brak konta uniwersum „{name}”"
        if preferred:
            msg += f" / gracz „{preferred}”"
        logger.error("Sesja: %s", msg)
        control.set_notice(msg)
        return False

    # lepsza ranga = mniejszy numer; brak rank → na koniec
    matches.sort(key=lambda t: (t[0] if t[0] > 0 else 10**9, t[1]))
    _rank, _idx, best = matches[0]
    if _row_in_maintenance(best):
        logger.info("Sesja: %s — konserwacja serwera, Graj wyłączone", name)
        return "maintenance"
    play_btn = best.locator(".action-cell button.btn-primary, .action-cell button")
    try:
        if play_btn.count() == 0:
            logger.error("Sesja: brak przycisku Graj w wierszu")
            return False
    except Exception:
        return False

    logger.info(
        "Sesja: klikam Graj — %s (ranga=%s, trafień=%d)",
        name,
        _rank if _rank > 0 else "?",
        len(matches),
    )
    # Lobby loading wymaga ORYGINALNEJ zakładki („Nie zamykaj oryginalnej zakładki!”).
    # window.open z features → okrojony popup; bez features → zwykła karta, lobby zostaje.
    _force_join_as_full_tab(page)
    _listen_for_new_pages(page)
    human_delay(1.0, 0.4)
    human_click(play_btn.first, dismiss=False, scroll=True, checks=True)
    return True


def _force_join_as_full_tab(page) -> None:
    """Graj: nowa pełna karta (nie popup i nie same-tab — loading wtedy wiszą)."""
    try:
        page.evaluate(
            """() => {
                if (window.__ogameOpenPatched) return;
                const orig = window.open.bind(window);
                window.open = function (url, target, features) {
                    if (url) {
                        window.__ogameJoinUrl = String(url);
                        // puste features = normalna karta; lobby zostaje otwarte
                        return orig(url, target || '_blank', '');
                    }
                    return orig(url, target, '');
                };
                window.__ogameOpenPatched = true;
            }"""
        )
        logger.debug("Sesja: window.open → nowa pełna karta (lobby zostaje)")
    except Exception as exc:
        logger.warning("Sesja: patch window.open — %s", exc)


def _listen_for_new_pages(page) -> None:
    """Gdy Graj i tak otworzy nowe okno — złap event page."""
    try:
        ctx = page.context
        browser = ctx.browser

        def _on_page(new_page) -> None:
            try:
                url = str(new_page.url or "")
            except Exception:
                url = "?"
            logger.info("Sesja: nowa karta CDP: %s", url[:120])

        ctx.on("page", _on_page)
        if browser is not None:
            def _on_context(new_ctx) -> None:
                logger.info("Sesja: nowy kontekst Chrome")
                new_ctx.on("page", _on_page)

            browser.on("context", _on_context)
    except Exception as exc:
        logger.debug("Sesja: listen pages — %s", exc)


def _row_in_maintenance(row) -> bool:
    """Wiersz z banerem „Konserwacja serwera” (klasa maintenanceOn)."""
    try:
        box = row.locator(".maintenanceOn")
        if box.count() <= 0:
            return False
        text = (box.first.inner_text(timeout=1500) or "").strip().casefold()
        return "konserwacja" in text
    except Exception:
        return False


def _wait_with_stop(seconds: float) -> None:
    """Sen w kawałkach — hard/soft stop przerywa czekanie."""
    deadline = time.time() + max(0.0, float(seconds))
    while time.time() < deadline:
        control.raise_if_hard_stop()
        if control.should_stop_soft():
            raise StopRequested(hard=False, reason="stop podczas konserwacji serwera")
        time.sleep(min(5.0, deadline - time.time()))


def _parse_rank(row) -> int:
    try:
        text = row.locator(".rank-cell").inner_text(timeout=1000)
        digits = re.sub(r"[^\d]", "", text or "")
        return int(digits) if digits else 0
    except Exception:
        return 0


def wait_for_game_tab(context, *, timeout_s: float = 60.0):
    """Czekaj aż pojawi się karta świata (ta sama lub nowa)."""
    deadline = time.time() + timeout_s
    last_dump = 0.0
    while time.time() < deadline:
        control.raise_if_hard_stop()

        # 1) znana karta gry
        game = find_game_page(context)
        if game is not None:
            return _settle_game_page(game)

        # 2) lobby / accounts właśnie stało się grą (same-tab join)
        for page in iter_all_pages(context):
            url = ""
            try:
                url = str(page.url or "")
            except Exception:
                continue
            if is_game_url(url):
                return _settle_game_page(page)
            # join URL zapisany przez patch
            try:
                join = page.evaluate("() => window.__ogameJoinUrl || ''")
            except Exception:
                join = ""
            if join and is_game_url(join):
                try:
                    page.goto(str(join), wait_until="domcontentloaded")
                    return _settle_game_page(page)
                except Exception:
                    pass

        now = time.time()
        if now - last_dump >= 5.0:
            last_dump = now
            logger.info("Sesja: czekam na grę… karty: %s", debug_open_urls(context))

        time.sleep(0.35)

    logger.error("Sesja: timeout — karty: %s", debug_open_urls(context))
    return None


def _settle_game_page(page):
    try:
        page.wait_for_load_state("domcontentloaded", timeout=20000)
    except Exception:
        pass
    # nick w topbarze — pewniejszy sygnał niż sam URL
    deadline = time.time() + 25.0
    while time.time() < deadline:
        control.raise_if_hard_stop()
        if verify_ingame_logged_in(page):
            break
        time.sleep(0.4)
    human_delay(1.5, 0.5)
    try:
        page.bring_to_front()
    except Exception:
        pass
    return page


def _prefer_main_chrome_tab(context, game):
    """
    Jeśli gra weszła w osobne/okrojone okno, otwórz ten sam URL
    w karcie lobby (pełne Chrome) i zamknij popup.
    """
    lobby = find_lobby_page(context)
    if lobby is None or lobby is game:
        return game
    try:
        url = str(game.url or "")
    except Exception:
        url = ""
    if "/game/" not in url.lower():
        return game

    # Ta sama karta / to samo okno — nic nie rób
    try:
        if lobby.context is game.context and len(list(context.pages)) <= 2:
            # często: lobby + game jako dwie karty w jednym oknie → OK
            pass
    except Exception:
        pass

    # Popup zwykle ma małe „okrojone” UI — przenieś do lobby
    try:
        is_popup = bool(
            game.evaluate(
                """() => {
                    // popup: brak pełnego chrome UI (toolbar itd.)
                    try {
                        return !!(window.toolbar && window.toolbar.visible === false)
                            || !!(window.menubar && window.menubar.visible === false);
                    } catch (e) {
                        return false;
                    }
                }"""
            )
        )
    except Exception:
        is_popup = False

    if not is_popup:
        return game

    logger.info("Sesja: gra w popupie — przenoszę do pełnego Chrome")
    try:
        lobby.bring_to_front()
        lobby.goto(url, wait_until="domcontentloaded")
        human_delay(2.0, 0.7)
        try:
            game.close()
        except Exception:
            pass
        return lobby
    except Exception as exc:
        logger.warning("Sesja: transfer z popup — %s", exc)
        return game


def _close_non_game_tabs(context, *, keep) -> None:
    """Zamknij lobby / stare karty — zostaw uniwersum."""
    try:
        pages = list(context.pages)
    except Exception:
        return
    for page in pages:
        if page is keep:
            continue
        url = ""
        try:
            url = str(page.url or "")
        except Exception:
            pass
        # nie zamykaj innych kart gry
        if "/game/" in url.lower() and "ogame.gameforge.com" in url.lower():
            continue
        try:
            page.close()
            logger.info("Sesja: zamknięto kartę %s", url[:80] or "?")
        except Exception as exc:
            logger.debug("Sesja: close tab — %s", exc)
    try:
        keep.bring_to_front()
    except Exception:
        pass


def verify_ingame_logged_in(page) -> bool:
    """Nick w topbarze (link playerprofile)."""
    loc = page.locator(_PLAYER_LINK)
    try:
        if loc.count() > 0 and loc.first.is_visible():
            return True
    except Exception:
        pass
    # czasem klasa textBeefy bez href w DOM-ie jeszcze
    alt = page.locator("a.textBeefy")
    try:
        return alt.count() > 0 and alt.first.is_visible()
    except Exception:
        return False


def read_ingame_player_name(page) -> str:
    loc = page.locator(_PLAYER_LINK).first
    try:
        return (loc.inner_text(timeout=3000) or "").strip()
    except Exception:
        try:
            return (page.locator("a.textBeefy").first.inner_text(timeout=2000) or "").strip()
        except Exception:
            return ""


def _host_from_url(url: str) -> str:
    try:
        return urlparse(url or "").netloc.lower()
    except Exception:
        return ""
