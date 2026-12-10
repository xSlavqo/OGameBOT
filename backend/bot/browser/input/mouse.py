"""
Silnik myszy Playwright — ścieżka jak w EASY_TEST (Bézier, jitter, overshoot),
ale przez page.mouse (CDP), nie SendInput.
"""

from __future__ import annotations

import math
import random
import time

# Ostatnia znana pozycja kursora per strona (Playwright nie daje get_position)
_last_pos: dict[int, tuple[float, float]] = {}


def _page_key(page) -> int:
    return id(page)


def get_position(page) -> tuple[float, float]:
    """Ostatnia pozycja albo bezpieczny punkt startowy na viewport."""
    key = _page_key(page)
    if key in _last_pos:
        return _last_pos[key]
    try:
        size = page.viewport_size or {"width": 1280, "height": 800}
        x = random.uniform(size["width"] * 0.2, size["width"] * 0.5)
        y = random.uniform(size["height"] * 0.2, size["height"] * 0.5)
    except Exception:
        x, y = 400.0, 300.0
    _last_pos[key] = (x, y)
    return x, y


def set_position(page, x: float, y: float) -> None:
    _last_pos[_page_key(page)] = (x, y)


def clear_position(page) -> None:
    """Po reload / dużej nawigacji — nie startuj ścieżki ze starej pamięci."""
    _last_pos.pop(_page_key(page), None)


def move_to(page, target_x: float, target_y: float) -> None:
    """Porusz kursor na cel po krzywej Béziera (z jitter / overshoot)."""
    sx, sy = get_position(page)
    start = (float(sx), float(sy))
    end = (float(target_x), float(target_y))
    distance = math.hypot(end[0] - start[0], end[1] - start[1])

    if distance < 8:
        _move_short_path(page, start, end)
        return

    path = _build_path(start, end, overshoot=random.random() < 0.12)
    duration = max(0.2, random.gauss(0.15 + distance / 1500, 0.02))
    step_delay = duration / max(len(path) - 1, 1)

    for point in path[1:]:
        page.mouse.move(point[0], point[1])
        set_position(page, point[0], point[1])
        time.sleep(step_delay * random.uniform(0.85, 1.15))

    # lekka korekta na końcu (jak człowiek dogania cel)
    for _ in range(6):
        cx, cy = get_position(page)
        dx, dy = target_x - cx, target_y - cy
        if abs(dx) <= 1 and abs(dy) <= 1:
            break
        nx, ny = cx + dx * 0.5, cy + dy * 0.5
        page.mouse.move(nx, ny)
        set_position(page, nx, ny)
        time.sleep(random.uniform(0.01, 0.02))

    page.mouse.move(target_x, target_y)
    set_position(page, target_x, target_y)


def click_at(page, x: float, y: float, *, button: str = "left") -> None:
    """Ruch na (x, y) + hover + down/up (bez teleportu)."""
    move_to(page, x, y)
    time.sleep(max(0.05, random.gauss(0.15, 0.04)))
    page.mouse.down(button=button)
    time.sleep(random.uniform(0.05, 0.12))
    page.mouse.up(button=button)


def mouse_down(page, button: str = "left") -> None:
    page.mouse.down(button=button)


def mouse_up(page, button: str = "left") -> None:
    page.mouse.up(button=button)


def _move_short_path(page, start: tuple[float, float], end: tuple[float, float]) -> None:
    """Krótki łuk — nawet gdy cel jest tuż pod kursorem."""
    spread = max(4.0, random.uniform(4, 10))
    mid = (
        (start[0] + end[0]) / 2 + random.uniform(-spread, spread),
        (start[1] + end[1]) / 2 + random.uniform(-spread, spread),
    )
    steps = random.randint(6, 12)
    for i in range(1, steps + 1):
        t = _ease_in_out(i / steps)
        u = 1.0 - t
        x = u * u * start[0] + 2 * u * t * mid[0] + t * t * end[0]
        y = u * u * start[1] + 2 * u * t * mid[1] + t * t * end[1]
        page.mouse.move(x, y)
        set_position(page, x, y)
        time.sleep(random.uniform(0.015, 0.035))

    for _ in range(4):
        cx, cy = get_position(page)
        dx, dy = end[0] - cx, end[1] - cy
        if abs(dx) <= 1 and abs(dy) <= 1:
            break
        nx, ny = cx + dx * 0.5, cy + dy * 0.5
        page.mouse.move(nx, ny)
        set_position(page, nx, ny)
        time.sleep(random.uniform(0.01, 0.02))

    page.mouse.move(end[0], end[1])
    set_position(page, end[0], end[1])


def _build_path(start, end, *, overshoot: bool) -> list[tuple[float, float]]:
    """Ścieżka ruchu myszy z opcjonalnym overshoot."""
    c1, c2 = _random_control_points(start, end)
    steps = max(20, int(math.hypot(end[0] - start[0], end[1] - start[1]) / 8))
    points = []

    for i in range(steps + 1):
        t = _ease_in_out(i / steps)
        x, y = _bezier_point(t, start, c1, c2, end)
        if i == steps:
            points.append((x, y))
        else:
            points.append((x + random.uniform(-2, 2), y + random.uniform(-2, 2)))

    if overshoot:
        dx, dy = end[0] - start[0], end[1] - start[1]
        length = math.hypot(dx, dy) or 1.0
        over = (
            end[0] + dx / length * random.uniform(4, 12),
            end[1] + dy / length * random.uniform(4, 12),
        )
        points.extend([over, end])

    return points


def _random_control_points(start, end):
    """Losowe punkty kontrolne krzywej Béziera."""
    dx = end[0] - start[0]
    dy = end[1] - start[1]
    spread = math.hypot(dx, dy) * random.uniform(0.2, 0.45) or 1.0
    c1 = (
        start[0] + dx * random.uniform(0.15, 0.4) + random.uniform(-spread, spread),
        start[1] + dy * random.uniform(0.15, 0.4) + random.uniform(-spread, spread),
    )
    c2 = (
        start[0] + dx * random.uniform(0.6, 0.85) + random.uniform(-spread, spread),
        start[1] + dy * random.uniform(0.6, 0.85) + random.uniform(-spread, spread),
    )
    return c1, c2


def _bezier_point(t: float, p0, p1, p2, p3) -> tuple[float, float]:
    """Punkt na krzywej Béziera dla parametru t."""
    u = 1.0 - t
    x = u**3 * p0[0] + 3 * u**2 * t * p1[0] + 3 * u * t**2 * p2[0] + t**3 * p3[0]
    y = u**3 * p0[1] + 3 * u**2 * t * p1[1] + 3 * u * t**2 * p2[1] + t**3 * p3[1]
    return x, y


def _ease_in_out(t: float) -> float:
    """Wygładzenie prędkości (ease-in-out)."""
    return t * t * (3.0 - 2.0 * t)
