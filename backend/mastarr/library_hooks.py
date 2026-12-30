"""What follows a change to the library on disk (spec: "After every import or upgrade").

Imports and upgrades mark the title's availability and ask Plex to scan its folder (Radarr/Sonarr's Plex Media Server
connection, OnDownload/OnUpgrade); renames and moves ask Plex to scan (OnRename); disk scans only refresh availability.
Request updates join with requests (phase 12).
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from mastarr import availability
from mastarr.movies import rootfolders


def _sync(db: Session, media_type: str, title_id: int) -> None:
    if media_type == "movie":
        availability.sync_movie(db, title_id)
    else:
        availability.sync_series(db, title_id)


def imported(db: Session, media_type: str, title_id: int, path: str) -> None:
    from mastarr.jellyfin import service as jellyfin
    from mastarr.plex import service as plex
    from mastarr.posters import service as posters
    from mastarr.subtitles import service as subtitles

    from mastarr import achievements

    _sync(db, media_type, title_id)
    rootfolders.mark_stale(path)
    if media_type == "movie":
        from mastarr import missing

        missing.reset(db, title_id)  # a file arrived: its count of searches that found nothing starts again
    if media_type == "tv":
        from mastarr.tv import service as tv_service

        tv_service.unmonitor_if_finished(db, title_id)
    from mastarr import kodi

    kodi.queue(db, media_type, title_id)
    plex.queue_update(db, media_type, path)
    jellyfin.queue_update(db, media_type, path)
    subtitles.after_import(db, media_type, title_id)
    posters.note_new(media_type, title_id)
    achievements.soon()


def renamed(db: Session, media_type: str, path: str) -> None:
    from mastarr.jellyfin import service as jellyfin
    from mastarr.plex import service as plex

    plex.queue_update(db, media_type, path)
    jellyfin.queue_update(db, media_type, path)


def moved(db: Session, media_type: str, paths: list[str]) -> None:
    """Title folders moved to another place (Mastarr's addition): Plex and Jellyfin scan them where they are now."""
    from mastarr.jellyfin import service as jellyfin
    from mastarr.plex import service as plex

    for path in paths:
        rootfolders.mark_stale(path)
    plex.queue_update(db, media_type, paths)
    jellyfin.queue_update(db, media_type, paths)


def scanned(db: Session, media_type: str, title_id: int) -> None:
    _sync(db, media_type, title_id)
    if media_type == "movie":
        from mastarr import missing
        from mastarr.models import MovieRow

        row = db.get(MovieRow, title_id)
        if row is not None and row.movie_file_id:
            missing.reset(db, title_id)  # the scan found its file: the count of searches that found nothing starts again


def deleted(db: Session, media_type: str, title_id: int, path: str) -> None:
    """Files deleted on purpose (Mastarr's Downgrade): availability, and Plex and Jellyfin scan the folder so they let go."""
    from mastarr.jellyfin import service as jellyfin
    from mastarr.plex import service as plex

    _sync(db, media_type, title_id)
    plex.queue_update(db, media_type, path)
    jellyfin.queue_update(db, media_type, path)
