"""Wanted: missing movies and movies whose file is below the profile's cutoff.

Ported from Radarr src/NzbDrone.Core/Movies/MovieCutoffService.cs (qualities below each profile's cutoff, the first
allowed quality when upgrades are off) and Radarr.Api.V3 Wanted/{MissingController,CutoffController}.
"""

from __future__ import annotations

from datetime import UTC, datetime, time, timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import upgrades
from mastarr.decisions import profile as profiles
from mastarr.metadata import mapping
from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow, QualityProfileRow
from mastarr.movies.library import MovieLibrary
from mastarr.movies.service import movie_resource
from mastarr.parser.movie import parser as movie_parser
from mastarr.posters import service as posters


def qualities_below_cutoff(db: Session, media_type: str = "movie") -> dict[int, set[int]]:
    """Per profile, the quality ids that sit below its cutoff (Sonarr's EpisodeCutoffService does the same for TV)."""
    out: dict[int, set[int]] = {}
    for row in db.query(QualityProfileRow).filter_by(media_type=media_type):
        profile = profiles.from_row(row, [])
        if not any(i.allowed for i in profile.items):
            continue
        cutoff = profile.cutoff if profile.upgrade_allowed else profile.first_allowed_quality().id
        index = profile.get_index(cutoff).index
        below = profile.items[:index]
        if below:
            out[row.id] = {q.id for item in below for q in item.get_qualities()}
    return out


def cutoff_unmet_ids(db: Session, monitored_only: bool = True) -> list[int]:
    """Below their profile's cutoff, less those at the best a size limit allows (`upgrades.capped`) and (Mastarr) those
    not out at home yet: a movie only in theatres has nothing better to download until its digital or disc release."""
    below = qualities_below_cutoff(db)
    capped = upgrades.capped(db, "movie")
    query = (  # columns, not whole rows: thousands of movies
        db.query(MovieRow.id, MovieRow.quality_profile_id, MovieFileRow.quality, MovieMetadataRow.in_cinemas, MovieMetadataRow.digital_release, MovieMetadataRow.physical_release)
        .join(MovieFileRow, MovieRow.movie_file_id == MovieFileRow.id)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
    )
    if monitored_only:
        query = query.filter(MovieRow.monitored.is_(True))
    return [
        movie_id
        for movie_id, profile_id, quality, cinemas, digital, physical in query.order_by(MovieRow.id)
        if (quality or {}).get("quality", {}).get("id") in below.get(profile_id, set()) and movie_id not in capped and mapping.out_at_home(cinemas, digital, physical)
    ]


def missing_ids(db: Session, monitored_only: bool = True) -> list[int]:
    query = db.query(MovieRow.id).filter(MovieRow.movie_file_id == 0)
    if monitored_only:
        query = query.filter(MovieRow.monitored.is_(True))
    return [i for (i,) in query.order_by(MovieRow.id)]


def out_at_home(db: Session, ids: list[int]) -> list[int]:
    """Mastarr: the ones out on digital or disc (`mapping.out_at_home`), so there's something to download; in order."""
    dates = {
        m: (cinemas, digital, physical)
        for m, cinemas, digital, physical in db.query(MovieRow.id, MovieMetadataRow.in_cinemas, MovieMetadataRow.digital_release, MovieMetadataRow.physical_release)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieRow.id.in_(ids))
    }
    return [i for i in ids if i in dates and mapping.out_at_home(*dates[i])]


def page(db: Session, kind: str, page: int, page_size: int, monitored_only: bool = True, stuck: bool = False, available: bool = False, not_queued: bool = False) -> dict[str, Any]:
    """`stuck` (Cutoff Unmet): only the movies that are not upgrading (`upgrades.not_upgrading`). `available`
    (Missing): only the ones out to download, on digital or disc. `not_queued` (Missing, Mastarr): only the ones
    without a download in the queue (as Search all leaves those out)."""
    ids = missing_ids(db, monitored_only) if kind == "missing" else cutoff_unmet_ids(db, monitored_only)
    if kind == "missing":
        at_home = out_at_home(db, ids)
        available_total = len(at_home)
        if available:
            ids = at_home
        from mastarr.movies.search import queue_items

        queued = {q.remote_movie.movie.id for q in queue_items(db) if q.remote_movie and q.remote_movie.movie}
        waiting = [i for i in ids if i not in queued]
        if not_queued:
            ids = waiting
    counts = upgrades.searches(db, "movie") if kind == "cutoff" else {}
    not_upgrading = upgrades.not_upgrading(db, "movie", counts) if kind == "cutoff" else set()
    stuck_total = sum(1 for i in ids if i in not_upgrading)
    if stuck:
        ids = [i for i in ids if i in not_upgrading]
    rows = (
        db.query(MovieRow, MovieMetadataRow)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieRow.id.in_(ids))
        .all()
    )
    if kind == "cutoff":
        # Mastarr: by the year the movie first came out (Radarr's Year), newest first, then by title as the Movies page
        # sorts them; TBA last
        rows.sort(key=lambda r: (-(r[1].year or 0), movie_parser.normalize_title(r[1].title or "")))
    else:
        # Newest release first, like Radarr's default sort (by in-cinemas / release date, descending)
        rows.sort(key=lambda r: str(r[1].physical_release or r[1].digital_release or r[1].in_cinemas or r[1].year), reverse=True)
    total = len(rows)
    selected = rows[(page - 1) * page_size : page * page_size]
    library = MovieLibrary(db)
    stopped = upgrades.stopped(db, "movie")
    # looked up once for the page, not once per movie
    capped = upgrades.capped(db, "movie")
    art = posters.library_art(db, "movie", [m.id for m, _ in selected])
    profile_names = {p.id: p.name for p in db.query(QualityProfileRow)}
    records = [movie_resource(db, library, m, meta, stopped=stopped, capped=capped, art=art, profile_names=profile_names) for m, meta in selected]
    out: dict[str, Any] = {"page": page, "page_size": page_size, "total": total, "records": records}
    if kind == "cutoff":
        out["stopped_total"] = len(stopped & set(ids))  # Mastarr: the ones the scheduled upgrade search gave up on
        out["stuck_total"] = stuck_total
        for record in records:
            record["upgrade_searches"] = counts.get(record["id"], (0, False))[0]
            record["not_upgrading"] = record["id"] in not_upgrading
    else:
        out["godot"] = godot(rows)
        out["available_total"] = available_total
        out["not_queued_total"] = len(waiting)
    return out


GODOT_WAIT = timedelta(days=180)  # a movie has to be missing this long to be Godot


def _out_since(movie: MovieRow, meta: MovieMetadataRow) -> datetime:
    """When a missing movie could first have been downloaded: its first home release, or when it was added if later."""
    home = [d for d in (meta.digital_release, meta.physical_release) if d]
    out = datetime.combine(min(home), time(), UTC) if home else movie.added
    return max(out, movie.added)


def godot(rows: list[tuple[MovieRow, MovieMetadataRow]], now: datetime | None = None) -> dict[str, Any] | None:
    """Waiting for Godot (Mastarr's easter egg): the released movie that has been missing the longest since it was out
    to download, once that's half a year."""
    released = [(m, _out_since(m, meta)) for m, meta in rows if meta.status == "released"]
    if not released:
        return None
    movie, since = min(released, key=lambda r: r[1])
    if (now or datetime.now(UTC)) - since < GODOT_WAIT:
        return None
    return {"movie_id": movie.id, "since": since}
