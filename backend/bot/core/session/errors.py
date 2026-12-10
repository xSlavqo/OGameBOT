"""Błędy sesji gry."""

from __future__ import annotations


class SessionLost(Exception):
    """Nick zniknął / karta gry padła — trzeba wrócić przez lobby."""

    def __init__(self, reason: str = "sesja utracona") -> None:
        self.reason = reason
        super().__init__(reason)
