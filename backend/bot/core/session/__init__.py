"""Sesja lobby / wejście do uniwersum / odzysk."""

from backend.bot.core.session.activity import last_activity_at, mark_activity
from backend.bot.core.session.errors import SessionLost

__all__ = [
    "SessionLost",
    "bootstrap_game_session",
    "last_activity_at",
    "mark_activity",
    "recover_lost_session",
]


def __getattr__(name: str):
    # Lazy: lobby/recover ciągną human_click — nie importuj przy mark_activity.
    if name == "bootstrap_game_session":
        from backend.bot.core.session.lobby import bootstrap_game_session

        return bootstrap_game_session
    if name == "recover_lost_session":
        from backend.bot.core.session.recover import recover_lost_session

        return recover_lost_session
    raise AttributeError(name)
