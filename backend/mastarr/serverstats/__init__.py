"""Server Stats (Mastarr's addition, after Tautulli): what's playing on Plex, and who watched what. See activity.py
(Now Playing and the stream recorder), history.py (Plex's watch history) and stats.py (Overview, Users, History)."""

from __future__ import annotations

from mastarr.commands import commands
from mastarr.scheduler import scheduler
from mastarr.serverstats import activity, history

RECORD_TASK = "record_plex_streams"
IMPORT_TASK = history.COMMAND


def register() -> None:
    from mastarr import schedules

    scheduler.register(RECORD_TASK, "Record Plex streams", schedules.interval("plex_activity"), activity.poll_task, live=False)
    scheduler.register(IMPORT_TASK, "Import Plex watch history", schedules.interval("plex_history"), history.import_task, live="Importing Plex watch history")
    commands.register(history.COMMAND, "Import Plex watch history", history.import_history, live="Importing Plex watch history")
