"""Ludzki scroll kółkiem. Stub."""

from __future__ import annotations


def scroll_by(page, dy: float, *, checks: bool = True) -> None:
    raise NotImplementedError


def scroll_into_view(page, locator, **kwargs) -> None:
    raise NotImplementedError


def scroll_in_container(page, locator, container, **kwargs) -> None:
    raise NotImplementedError
