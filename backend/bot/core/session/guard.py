"""Flaga: nie sprawdzaj nicka w trakcie recovery / F5."""

from __future__ import annotations

from contextlib import contextmanager

_suppress_session_check = False
_recovering = False


def is_session_check_suppressed() -> bool:
    return bool(_suppress_session_check or _recovering)


def is_recovering() -> bool:
    return bool(_recovering)


def set_recovering(value: bool) -> None:
    global _recovering
    _recovering = bool(value)


@contextmanager
def session_check_suppressed():
    global _suppress_session_check
    prev = _suppress_session_check
    _suppress_session_check = True
    try:
        yield
    finally:
        _suppress_session_check = prev
