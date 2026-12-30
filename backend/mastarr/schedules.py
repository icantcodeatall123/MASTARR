"""System > Schedules: how often every automatic job runs, in one place (Seerr's Settings > Jobs lets each job's
schedule be changed; Mastarr offers a list of sensible intervals per job instead of a cron expression).

Each schedule is stored where it already lived (RSS sync in Indexer options, the download check in Download clients,
the VPN check in VPN) or in the `schedules` section, so the other settings pages stay in step. Changes apply at once.
A few housekeeping jobs (expired sessions, the image cache, Plex token refresh, library availability) stay daily.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import Any

from pydantic import BaseModel
from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.db import session_scope
from mastarr.scheduler import scheduler
from mastarr.settings.sections import DownloadClientsConfig, IndexerOptions, ScheduleSettings

MINUTE, HOUR, DAY = 60, 3600, 86400


class ScheduleError(ValueError):
    pass


@dataclass(frozen=True)
class Schedule:
    key: str
    group: str
    title: str
    description: str
    choices: tuple[int, ...]  # seconds; 0 = off
    model: type[BaseModel]
    field: str
    unit: int = 1  # seconds per stored unit (RSS sync is stored in minutes)
    tasks: tuple[str, ...] = ()  # scheduler tasks it drives (none: read by a loop on every pass)

    def read(self, db: Session) -> int:
        return int(getattr(settings.get(db, self.model), self.field)) * self.unit

    def write(self, db: Session, seconds: int) -> None:
        value = settings.get(db, self.model)
        settings.save(db, value.model_copy(update={self.field: seconds // self.unit}))


SCHEDULES: tuple[Schedule, ...] = (
    Schedule(
        "rss_sync", "Finding Downloads", "Look for new releases",
        "Checks your indexers' newest releases for anything you're waiting on. Off: Mastarr only searches when you "
        "add something or ask it to.",
        (0, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 2 * HOUR), IndexerOptions, "rss_sync_interval", unit=MINUTE, tasks=("rss_sync",),
    ),
    Schedule(
        "watchlist_sync", "Finding Downloads", "Check Plex watchlists",
        "Picks up what you (and Plex users allowed to auto-request) add to a Plex watchlist, requests it and downloads it.",
        (0, MINUTE, 3 * MINUTE, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "watchlist_sync",
        tasks=("plex_watchlist_sync", "plex_watchlist_rss_sync"),
    ),
    Schedule(
        "friend_watchlists", "Finding Downloads", "Check friends' Plex watchlists",
        "Reads the watchlists of the people followed in Settings > Requests > Friends' Watchlists through your Plex "
        "account, and requests what's new. Each check asks Plex once per friend (and once more per 100 titles, after a "
        "short pause).",
        (0, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 20 * MINUTE, 30 * MINUTE, HOUR, 3 * HOUR, 6 * HOUR), ScheduleSettings, "friend_watchlists",
        tasks=("plex_friends_watchlist_sync",),
    ),
    Schedule(
        "research_missing", "Finding Downloads", "Search again for released titles not downloaded yet",
        "Searches your indexers again for monitored movies and episodes that are out but haven't downloaded, once "
        "they're past the movie and episode delays. Which titles count is set in Settings > Indexers > Options.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "research_missing", tasks=("research_missing",),
    ),
    Schedule(
        "upgrade_search", "Finding Downloads", "Search Cutoff Unmet",
        "Searches your indexers for the monitored movies and episodes in Wanted > Cutoff Unmet (their file is below "
        "their quality profile's cutoff), a batch at a time, those searched longest ago first, for a better quality. "
        "After 3 searches without an upgrade a title is left alone: it stays in Cutoff Unmet, marked Stopped looking, "
        "for you to deal with (a lower quality profile, Look again). How many searches, and how big a batch, are set "
        "in Settings > Indexers > Options. Also set on the Cutoff Unmet page.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "upgrade_search", tasks=("upgrade_search",),
    ),
    Schedule(
        "queue_active", "Downloads", "Check qBittorrent while downloading",
        "How often progress is read while something is downloading. A finished download is imported at the next check.",
        (5, 10, 15, 30, MINUTE, 2 * MINUTE, 5 * MINUTE), DownloadClientsConfig, "queue_poll_interval",
    ),
    Schedule(
        "queue_idle", "Downloads", "Check the download client when nothing is downloading",
        "Catches torrents added or finished outside Mastarr and seeding goals being met. Anything Mastarr sends is "
        "checked right away.",
        (30, MINUTE, 2 * MINUTE, 5 * MINUTE, 10 * MINUTE, 30 * MINUTE), ScheduleSettings, "queue_idle",
    ),
    Schedule(
        "plex_recent_scan", "Media Servers and Library", "Scan Plex for recently added",
        "Marks titles available once Plex has them. Imports by Mastarr update this straight away.",
        (0, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "plex_recent_scan",
        tasks=("plex_recently_added_scan",),
    ),
    Schedule(
        "plex_full_scan", "Media Servers and Library", "Full Plex library scan",
        "Checks every title against Plex, catching anything the recent scan missed.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "plex_full_scan", tasks=("plex_full_scan",),
    ),
    Schedule(
        "jellyfin_recent_scan", "Media Servers and Library", "Scan Jellyfin for recently added",
        "Marks titles available once Jellyfin has them.",
        (0, 5 * MINUTE, 10 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "jellyfin_recent_scan", tasks=("jellyfin_recently_added_scan",),
    ),
    Schedule(
        "jellyfin_full_scan", "Media Servers and Library", "Full Jellyfin library scan",
        "Checks every title against Jellyfin, catching anything the recent scan missed.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "jellyfin_full_scan", tasks=("jellyfin_full_scan",),
    ),
    Schedule(
        "plex_activity", "Media Servers and Library", "Record Plex streams",
        "Viewers notes what's playing on Plex (the player, direct play or transcode, the quality). Plays are "
        "counted from Plex's own watch history either way.",
        (0, 15, 30, MINUTE, 2 * MINUTE, 5 * MINUTE), ScheduleSettings, "plex_activity", tasks=("record_plex_streams",),
    ),
    Schedule(
        "plex_history", "Media Servers and Library", "Import Plex watch history",
        "Copies new plays from Plex's watch history into Viewers.",
        (0, 5 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "plex_history", tasks=("import_plex_history",),
    ),
    Schedule(
        "recycle_cleanup", "Media Servers and Library", "Empty old files from the recycle bin",
        "Deletes for good what has been in File Management > Recycle Bin longer than it's kept.",
        (HOUR, 6 * HOUR, 12 * HOUR, DAY), ScheduleSettings, "recycle_cleanup", tasks=("recycle_bin_cleanup",),
    ),
    Schedule(
        "refresh_collections", "Media Servers and Library", "Add new movies from monitored collections",
        "Adds the movies of monitored collections once they're in theaters, with each collection's options. Movies you "
        "delete from a monitored collection aren't added again.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY), ScheduleSettings, "refresh_collections", tasks=("refresh_collections",),
    ),
    Schedule(
        "refresh_people", "Media Servers and Library", "Add new titles from monitored people and studios",
        "Adds the new movies and series of the actors, directors and studios you monitor, with each one's options. "
        "Titles you delete aren't added again.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 2 * DAY, 7 * DAY), ScheduleSettings, "refresh_people", tasks=("refresh_people",),
    ),
    Schedule(
        "subtitles", "Media Servers and Library", "Look for wanted subtitles",
        "Searches the subtitle sites for files still missing the languages in Settings > Subtitles, for the titles it "
        "says get them by themselves, a batch at a time. A file that found nothing waits longer each time.",
        (0, HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY), ScheduleSettings, "subtitles", tasks=("search_wanted_subtitles",),
    ),
    Schedule(
        "import_lists", "Finding Downloads", "Import lists",
        "Requests what's new on the Trakt, Letterboxd, TMDB, MDBList and Simkl lists in Following > Lists, each title "
        "once per list.",
        (0, HOUR, 3 * HOUR, 6 * HOUR, 12 * HOUR, DAY), ScheduleSettings, "import_lists", tasks=("import_lists_sync",),
    ),
    Schedule(
        "nas_check", "Downloads", "Check the NAS shares and root folders",
        "Reconnects a NAS share (Settings > NAS) that dropped, and tells you when one stays away. A root folder whose "
        "drive is gone pauses scans, imports and file changes there until it's back.",
        (30, MINUTE, 2 * MINUTE, 5 * MINUTE, 15 * MINUTE), ScheduleSettings, "nas_check", tasks=("check_nas",),
    ),
    Schedule(
        "media_info", "Media Servers and Library", "Read media info from video files",
        "Reads the codecs, resolution, HDR, audio and subtitles of files that haven't been read yet, a few minutes' "
        "worth at a time. New downloads are read as they're imported.",
        (0, 5 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "media_info", tasks=("read_media_info",),
    ),
    Schedule(
        "posters", "Media Servers and Library", "Make custom posters",
        "Makes the posters, backgrounds, season posters and title cards Library > Posters is set up for, for titles "
        "that don't have them yet, and uploads them to Plex.",
        (0, 6 * HOUR, 12 * HOUR, DAY, 7 * DAY), ScheduleSettings, "posters", tasks=("posters_run",),
    ),
    Schedule(
        "discover", "Media Servers and Library", "Prepare Discover",
        "Fetches Discover's rows from TMDB ahead, so Discover opens without waiting on TMDB.",
        (0, 15 * MINUTE, 30 * MINUTE, HOUR, 3 * HOUR), ScheduleSettings, "discover", tasks=("prepare_discover",),
    ),
    Schedule(
        "refresh_library", "Media Servers and Library", "Refresh movie and series details",
        "Updates details from TMDB (new episodes, release dates) and rescans the files.",
        (6 * HOUR, 12 * HOUR, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "refresh_library", tasks=("refresh_movies",),
    ),
    Schedule(
        "health_checks", "Maintenance", "Health checks",
        "Looks for problems (disk space, indexers, download client) and shows them under System.",
        (5 * MINUTE, 15 * MINUTE, 30 * MINUTE, HOUR, 6 * HOUR), ScheduleSettings, "health_checks", tasks=("check_health",),
    ),
    Schedule(
        "indexer_definitions", "Maintenance", "Update indexer definitions",
        "Downloads the latest Prowlarr indexer definitions, so sites that changed keep working.",
        (0, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "indexer_definitions", tasks=("update_indexer_definitions",),
    ),
    Schedule(
        "imdb_ratings", "Maintenance", "Refresh IMDb ratings",
        "Downloads IMDb's ratings for the ratings shown on titles.",
        (0, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "imdb_ratings", tasks=("refresh_imdb_ratings",),
    ),
    Schedule(
        "backups", "Maintenance", "Back up the database",
        "Keeps the last 7 copies in the backups folder (System > Backups).",
        (12 * HOUR, DAY, 3 * DAY, 7 * DAY), ScheduleSettings, "backups", tasks=("backup",),
    ),
    Schedule(
        "weekly_summary", "Maintenance", "Weekly summary",
        "Tells the admins in the app what the week brought: downloads, upgrades, failures, requests and plays.",
        (0, 7 * DAY), ScheduleSettings, "weekly_summary", tasks=("weekly_summary",),
    ),
    Schedule(
        "update_check", "Maintenance", "Check for a newer Mastarr",
        "Looks for a newer Mastarr (System > Updates) and tells you once when there is one. The Windows app downloads it "
        "too, ready for the next restart.",
        (0, HOUR, 6 * HOUR, 12 * HOUR, DAY, 7 * DAY), ScheduleSettings, "update_check", tasks=("check_for_updates",),
    ),
)  # fmt: skip

BY_KEY = {s.key: s for s in SCHEDULES}


def seconds(key: str, db: Session | None = None) -> int:
    if db is None:
        with session_scope() as session:
            return BY_KEY[key].read(session)
    return BY_KEY[key].read(db)


def interval(key: str, db: Session | None = None) -> timedelta | None:
    """The interval a job is registered with; None when it's switched off."""
    value = seconds(key, db)
    return timedelta(seconds=value) if value > 0 else None


def _off(db: Session, s: Schedule) -> str | None:
    """Why a job has nothing to do whatever its schedule (shown struck through), or None."""
    from mastarr.settings.sections import StorageSettings

    if s.key == "recycle_cleanup" and settings.get(db, StorageSettings).recycle_days <= 0:
        return "Recycle Bin off"
    return None


def items(db: Session) -> list[dict[str, Any]]:
    result = []
    for s in SCHEDULES:
        value = s.read(db)
        # A value saved on another settings page (RSS sync allows any 10-120 minutes) is offered too.
        choices = sorted({*s.choices, value})
        # the scheduler tasks it drives: System > Schedules' Run now runs them
        result.append(
            {"key": s.key, "group": s.group, "title": s.title, "description": s.description, "seconds": value, "choices": choices, "tasks": list(s.tasks), "off": _off(db, s)}
        )
    return result


def update(db: Session, values: dict[str, int]) -> list[dict[str, Any]]:
    """Save new intervals (each one of its choices, or its current value) and apply them to the running jobs."""
    for key, value in values.items():
        schedule = BY_KEY.get(key)
        if schedule is None:
            raise ScheduleError(f"Unknown schedule {key}")
        if value not in schedule.choices and value != schedule.read(db):
            raise ScheduleError(f"{schedule.title}: choose one of the listed intervals")
    for key, value in values.items():
        BY_KEY[key].write(db, value)
    apply(db, values)
    return items(db)


def apply(db: Session, keys: Any = None) -> None:
    """Reschedule the jobs behind these schedules (all by default) to their saved intervals."""
    for key in keys if keys is not None else BY_KEY:
        schedule = BY_KEY[key]
        for task in schedule.tasks:
            if scheduler.get(task) is not None:
                scheduler.reschedule(task, interval(key, db))
    _wake_queue_monitor()


def _wake_queue_monitor() -> None:
    from mastarr.downloadclients.monitor import monitor

    monitor.wake()

