"""Wykres surowców: długi skok poza okno ~8 dni dostaje punkt na krawędzi."""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.bot.core.state.settings import begin_test_settings

begin_test_settings()

PANEL_JS = ROOT / "frontend" / "js" / "panel.js"


def _extract_fn(src: str, name: str) -> str:
    needle = f"function {name}("
    start = src.find(needle)
    if start < 0:
        raise AssertionError(f"brak funkcji {name} w panel.js")
    brace = src.find("{", start)
    depth = 0
    for i in range(brace, len(src)):
        ch = src[i]
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return src[start : i + 1]
    raise AssertionError(f"nie domknięto funkcji {name}")


def _clip_js() -> str:
    src = PANEL_JS.read_text(encoding="utf-8")
    marker = "const TIMELINE_MAX_MS = 7 * 24 * 3600 * 1000;"
    if marker not in src:
        raise AssertionError("brak TIMELINE_MAX_MS w panel.js")
    parts = [
        marker,
        _extract_fn(src, "clipCapAmount"),
        _extract_fn(src, "interpolateTimelineCapPoint"),
        _extract_fn(src, "clipTimelinePoints"),
        _extract_fn(src, "densifyTimelinePoints"),
    ]
    return "\n".join(parts)


def _eval_clip(points: list[dict], from_sec: float) -> list[dict]:
    from playwright.sync_api import sync_playwright

    js = _clip_js()
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page()
        page.set_content("<html><body></body></html>")
        page.add_script_tag(content=js)
        clipped = page.evaluate(
            """([pts, fromSec]) => clipTimelinePoints(pts, fromSec)""",
            [points, from_sec],
        )
        densified = page.evaluate(
            """(pts) => densifyTimelinePoints(pts)""",
            points,
        )
        browser.close()
    return clipped, densified


def _point(t: float, metal: int, *, cap: int = 1_000_000) -> dict:
    return {
        "t": t,
        "h": 0,
        "metal": metal,
        "crystal": metal // 2,
        "deuterium": metal // 4,
        "rate_metal": 100,
        "rate_crystal": 50,
        "rate_deuterium": 10,
        "cap_metal": cap,
        "cap_crystal": cap,
        "cap_deuterium": cap,
    }


def test_long_wait_adds_window_edge_point() -> None:
    begin_test_settings()
    start = 1_700_000_000.0
    later = start + 400.41 * 3600
    raw = [_point(start, 1000), _point(later, 5000)]
    clipped, densified = _eval_clip(raw, start)
    cap = start + 8 * 24 * 3600
    assert len(clipped) == 2, clipped
    assert abs(float(clipped[0]["t"]) - start) < 0.01
    assert abs(float(clipped[1]["t"]) - cap) < 0.01
    # Linia ma iść przez całe okno, nie zostać przy jednym punkcie.
    assert len(densified) >= 2, densified
    assert abs(float(densified[-1]["t"]) - cap) < 0.01


def test_edge_point_clamps_to_storage() -> None:
    begin_test_settings()
    start = 1_700_000_000.0
    later = start + 400.41 * 3600
    raw = [
        _point(start, 900, cap=1000),
        _point(later, 5000, cap=1000),
    ]
    clipped, _densified = _eval_clip(raw, start)
    assert len(clipped) == 2, clipped
    assert clipped[1]["metal"] == 1000, clipped[1]
    assert clipped[1]["crystal"] <= 1000, clipped[1]
    assert clipped[1]["deuterium"] <= 1000, clipped[1]


def test_two_in_window_points_stay_unchanged() -> None:
    begin_test_settings()
    start = 1_700_000_000.0
    raw = [_point(start, 1000), _point(start + 3600, 1100), _point(start + 400 * 3600, 9000)]
    clipped, _densified = _eval_clip(raw, start)
    assert len(clipped) == 2, clipped
    assert clipped[1]["metal"] == 1100


def main() -> None:
    test_long_wait_adds_window_edge_point()
    test_edge_point_clamps_to_storage()
    test_two_in_window_points_stay_unchanged()
    src = PANEL_JS.read_text(encoding="utf-8")
    assert "function orderOutsideChart(" in src
    assert "function chartEdgeLabel(" in src
    assert "poza oknem" in src
    print("OK: wykres surowców — punkt na krawędzi okna przy długim skoku")


if __name__ == "__main__":
    main()
