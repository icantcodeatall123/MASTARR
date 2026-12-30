"""Giving up on missing movies that never turn up (Mastarr's addition, at the owner's request).

Every search for a movie that has no file and grabs nothing (the scheduled search for missing titles, the re-search
after a failed download, one you start from a title or Wanted > Missing) adds one to `movies.missing_searches`. A grab,
or a file arriving (an import, or a disk scan that finds one: `library_hooks`), starts the count again. Interactive
Search doesn't count: you pick the release there yourself, and neither do Cutoff Unmet searches (the movie has a file).

A movie released before the current year that reaches `IndexerOptions.missing_search_limit` searches (0: never) is
removed from the library through `movies.service.delete_movie`, without its folder (it has no file), so a monitored
collection or a followed person remembers it and doesn't add it back. The admins get one alert per batch naming what
was removed. This year's movies, and ones not out yet, are only ever counted.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from sqlalchemy.orm import Session

from mastarr import notifications, settings
from mastarr.models import MovieMetadataRow, MovieRow
from mastarr.settings.sections import IndexerOptions

log = logging.getLogger(__name__)

ALERT_KIND = "missing"


def this_year() -> int:
    return datetime.now(UTC).year


def record(db: Session, searched: list[int], grabbed: set[int]) -> list[str]:
    """Count a search for each searched movie still without a file that grabbed nothing (and start again for one that
    grabbed), then remove the ones that reached the limit. Returns the removed movies' names."""
    from mastarr.movies import service as movie_service

    limit = settings.get(db, IndexerOptions).missing_search_limit
    removed: list[str] = []
    year = this_year()
    for movie_id in searched:
        row = db.get(MovieRow, movie_id)
        if row is None:
            continue
        if movie_id in grabbed or row.movie_file_id:
            row.missing_searches = 0
            continue
        row.missing_searches = (row.missing_searches or 0) + 1
        if not limit or row.missing_searches < limit:
            continue
        meta = db.get(MovieMetadataRow, row.movie_metadata_id)
        if meta is None or not meta.year or meta.year >= year:
            continue  # this year's (or not dated yet): counted, never removed
        name = f"{meta.title} ({meta.year})"
        log.info("Removing %s: %s searches found nothing to grab", name, row.missing_searches)
        movie_service.delete_movie(db, row, delete_files=False)
        removed.append(name)
    db.flush()
    return removed


def reset(db: Session, movie_id: int) -> None:
    """A file arrived: the count starts again."""
    row = db.get(MovieRow, movie_id)
    if row is not None and row.missing_searches:
        row.missing_searches = 0


def alert(db: Session, removed: list[str]) -> None:
    """One alert for a batch's removals."""
    if not removed:
        return
    limit = settings.get(db, IndexerOptions).missing_search_limit
    shown = ", ".join(removed[:5]) + (f" and {len(removed) - 5} more" if len(removed) > 5 else "")
    title = f"Removed {len(removed)} missing movie{'s' if len(removed) != 1 else ''}"
    body = f"{shown}: {limit} searches found nothing to grab. Settings > Indexers sets how many."
    try:
        notifications.notify_admins(db, ALERT_KIND, title, body, "/wanted/missing")
    except Exception:  # an alert must not break the search
        log.exception("Couldn't alert the admins about removed movies")
