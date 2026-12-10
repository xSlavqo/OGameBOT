"""
human_click — jedyna dozwolona ścieżka kliknięcia.
"""

from __future__ import annotations

import random
import time

from backend.bot.browser.input import mouse as mouse_engine
from backend.bot.browser.input.checks import checks_after_action, checks_before_action
from backend.bot.browser.input.popups import dismiss_chats, dismiss_popups

DEFAULT_MARGIN = 0.15


def _point_in_box(box: dict, margin: float) -> tuple[float, float]:
    w = box["width"]
    h = box["height"]
    mx = w * margin
    my = h * margin

    if w - 2 * mx < 2:
        mx = max(0.0, w * 0.1)
    if h - 2 * my < 2:
        my = max(0.0, h * 0.1)

    x_min = box["x"] + mx
    x_max = box["x"] + w - mx
    y_min = box["y"] + my
    y_max = box["y"] + h - my

    if x_max < x_min:
        x_min = x_max = box["x"] + w / 2
    if y_max < y_min:
        y_min = y_max = box["y"] + h / 2

    return random.uniform(x_min, x_max), random.uniform(y_min, y_max)


def _resolve_box(locator, *, attempts: int = 3, scroll: bool = True) -> dict:
    last_err: Exception | None = None
    page = locator.page

    for _ in range(attempts):
        if scroll:
            try:
                locator.evaluate(
                    "el => el.scrollIntoView({block: 'center', inline: 'nearest'})"
                )
            except Exception as exc:
                last_err = exc
        box = locator.bounding_box()
        if box is not None and box["width"] > 0 and box["height"] > 0:
            return box
        time.sleep(random.uniform(0.15, 0.35))

    msg = "Element bez bounding_box — nie teleportuję kliknięciem"
    if last_err is not None:
        raise RuntimeError(msg) from last_err
    raise RuntimeError(msg)


def human_click(
    locator,
    *,
    margin: float = DEFAULT_MARGIN,
    dismiss: bool = True,
    scroll: bool = True,
    checks: bool = True,
    checks_after: bool | None = None,
) -> None:
    """Jedyna dozwolona ścieżka kliknięcia (ludzki ruch myszy)."""
    page = locator.page
    after = checks if checks_after is None else checks_after

    if checks:
        checks_before_action(page)

    if dismiss:
        dismiss_popups(page)
        dismiss_chats(page)
        if checks:
            checks_before_action(page)

    box = _resolve_box(locator, scroll=scroll)
    x, y = _point_in_box(box, margin)
    mouse_engine.click_at(page, x, y)

    if after:
        checks_after_action(page)


def human_hover(
    locator,
    *,
    margin: float = DEFAULT_MARGIN,
    dismiss: bool = True,
    scroll: bool = True,
    checks: bool = True,
) -> None:
    """Ludzki najazd myszą (bez kliknięcia)."""
    page = locator.page

    if checks:
        checks_before_action(page)

    if dismiss:
        dismiss_popups(page)
        dismiss_chats(page)
        if checks:
            checks_before_action(page)

    box = _resolve_box(locator, scroll=scroll)
    x, y = _point_in_box(box, margin)
    mouse_engine.move_to(page, x, y)
    time.sleep(max(0.08, random.gauss(0.18, 0.05)))

    if checks:
        checks_after_action(page)
