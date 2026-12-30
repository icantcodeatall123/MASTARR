"""Monitored collections: a monitored collection adds its movies to the library once they're in cinemas, the ones you
don't have when you monitor it and new ones as TMDB adds them; an unmonitored one is left to you (the Collections page
adds movies by hand).

Ported from Radarr Movies/RefreshCollectionService.cs (SyncCollectionMovies: the collection's movies that are in
cinemas or released, not in the library and not excluded, added monitored with the collection's quality profile, root
folder, minimum availability, tags and search on add), Movies/Collections/MovieCollection.cs, the daily
RefreshCollectionsCommand (Jobs/TaskManager.cs; Settings > Schedules here) and
HealthCheck/Checks/MovieCollectionRootFolderCheck.cs. Radarr keeps a row for every collection in the library; Mastarr
keeps one only for collections you set up, and remembers the movies you delete from a monitored collection where Radarr
offers an import list exclusion.
TODO(ref): Radarr's "Movie and Collection" monitor option when adding a movie, and the collection editor (bulk changes).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from mastarr import health, notifications
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.core.paths import path_equals
from mastarr.db import utcnow
from mastarr.health import HealthResult, HealthType
from mastarr.indexers.base import db_call
from mastarr.metadata import collections as catalogue
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError
from mastarr.models import (
    MovieCollectionRow,
    MovieMetadataRow,
    MovieRow,
    QualityProfileRow,
)
from mastarr.movies import rootfolders
from mastarr.movies import service as movies
from mastarr.movies.library import MINIMUM_AVAILABILITY
from mastarr.realtime import broker

log = logging.getLogger(__name__)

TASK = "refresh_collections"
ALERT_KIND = "collections"


class CollectionValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def resource(row: MovieCollectionRow | None) -> dict[str, Any] | None:
    """What a collection is set to; None for one never set up (not monitored)."""
    if row is None:
        return None
    return {
        "monitored": row.monitored,
        "quality_profile_id": row.quality_profile_id,
        "root_folder_path": row.root_folder_path,
        "minimum_availability": row.minimum_availability,
        "search_on_add": row.search_on_add,
        "tags": list(row.tags or []),
        "excluded": list(row.excluded or []),
        "last_sync": row.last_sync.isoformat() if row.last_sync else None,
    }


def rows(db: Session, tmdb_ids: list[int] | None = None) -> dict[int, MovieCollectionRow]:
    query = db.query(MovieCollectionRow)
    if tmdb_ids is not None:
        query = query.filter(MovieCollectionRow.tmdb_id.in_(tmdb_ids))
    return {row.tmdb_id: row for row in query}


def save(
    db: Session,
    tmdb_id: int,
    *,
    title: str,
    monitored: bool,
    quality_profile_id: int | None,
    root_folder_path: str,
    minimum_availability: str,
    search_on_add: bool,
    tags: list[int],
    excluded: list[int] | None = None,
) -> MovieCollectionRow:
    """CollectionController.UpdateCollection (MovieCollection.ApplyChanges). A monitored collection needs a movie root
    folder; the profile may be None (its movies are added without one: managed by hand)."""
    errors = []
    if quality_profile_id is not None:
        profile = db.get(QualityProfileRow, quality_profile_id)
        if profile is None or profile.media_type != "movie":
            errors.append({"field": "quality_profile_id", "message": "Quality profile does not exist"})
    root = root_folder_path.strip().rstrip("\\/")
    if monitored:
        if not root:
            errors.append({"field": "root_folder_path", "message": "Root folder was not provided"})
        elif not any(path_equals(r.path, root) for r in rootfolders.all_rows(db)):
            errors.append({"field": "root_folder_path", "message": "Root folder does not exist"})
    if minimum_availability not in MINIMUM_AVAILABILITY:
        errors.append({"field": "minimum_availability", "message": "Unknown minimum availability"})
    if errors:
        raise CollectionValidationError(errors)
    row = db.query(MovieCollectionRow).filter_by(tmdb_id=tmdb_id).one_or_none()
    if row is None:
        row = MovieCollectionRow(tmdb_id=tmdb_id, added=utcnow(), excluded=[])
        db.add(row)
    row.title = title or row.title or ""
    row.monitored = monitored
    row.quality_profile_id = quality_profile_id
    row.root_folder_path = root
    row.minimum_availability = minimum_availability
    row.search_on_add = search_on_add
    row.tags = sorted(set(tags))
    if excluded is not None:
        row.excluded = sorted(set(excluded))
    db.flush()
    log.info("Collection %s [%s] is %s", row.title, tmdb_id, "monitored" if monitored else "not monitored")
    broker.publish("collections.updated", {}, audience="admin")
    return row


def note_added(db: Session, metadata: MovieMetadataRow) -> None:
    """A movie you add yourself comes off its collection's excluded list."""
    if metadata.collection_tmdb_id is None:
        return
    row = db.query(MovieCollectionRow).filter_by(tmdb_id=metadata.collection_tmdb_id).one_or_none()
    if row is not None and metadata.tmdb_id in (row.excluded or []):
        row.excluded = [i for i in row.excluded if i != metadata.tmdb_id]


def note_deleted(db: Session, metadata: MovieMetadataRow | None) -> None:
    """Radarr asks whether to add an import list exclusion when you delete a movie; here a movie deleted from a monitored
    collection is remembered, so the collection doesn't add it back."""
    if metadata is None or metadata.collection_tmdb_id is None:
        return
    row = db.query(MovieCollectionRow).filter_by(tmdb_id=metadata.collection_tmdb_id, monitored=True).one_or_none()
    if row is not None and metadata.tmdb_id not in (row.excluded or []):
        row.excluded = sorted([*(row.excluded or []), metadata.tmdb_id])


def _add(db: Session, collection_id: int, tmdb_id: int) -> tuple[int, str] | str | None:
    """One movie, with the collection's options: (movie id, its name), a reason it couldn't be added, or None when
    there's nothing to do (the collection was turned off meanwhile, or the movie is already in the library)."""
    row = db.query(MovieCollectionRow).filter_by(tmdb_id=collection_id).one_or_none()
    metadata = db.query(MovieMetadataRow).filter_by(tmdb_id=tmdb_id).one_or_none()
    if row is None or not row.monitored or metadata is None or tmdb_id in (row.excluded or []):
        return None
    if db.query(MovieRow.id).filter_by(movie_metadata_id=metadata.id).first() is not None:
        return None
    name = f"{metadata.title} ({metadata.year})" if metadata.year else metadata.title
    try:
        movie = movies.add_movie(
            db,
            tmdb_id=tmdb_id,
            quality_profile_id=row.quality_profile_id,
            root_folder_path=row.root_folder_path,
            monitored=True,
            minimum_availability=row.minimum_availability,
            tags=list(row.tags or []),
            search_for_movie=row.search_on_add,
        )
    except movies.MovieValidationError as e:
        return f"{name}: " + "; ".join(err.get("message", "") for err in e.errors)
    return movie.id, name


def _monitored(db: Session, wanted: list[int]) -> list[tuple[int, str, set[int]]]:
    query = db.query(MovieCollectionRow).filter(MovieCollectionRow.monitored.is_(True)).order_by(MovieCollectionRow.title)
    return [(r.tmdb_id, r.title, set(r.excluded or [])) for r in query if not wanted or r.tmdb_id in wanted]


def _synced(db: Session, collection_id: int, title: str) -> None:
    row = db.query(MovieCollectionRow).filter_by(tmdb_id=collection_id).one_or_none()
    if row is not None:
        row.last_sync = utcnow()
        row.title = title or row.title


async def sync(body: dict[str, Any]) -> str:
    """RefreshCollectionService.Execute + SyncCollectionMovies for the monitored collections (`collection_ids`: TMDB
    collection ids, else all of them). The scheduled run (`scheduled`) tells the admins what it added."""
    wanted = [int(i) for i in body.get("collection_ids") or []]
    collections = await db_call(lambda db: _monitored(db, wanted))
    if not collections:
        return "No monitored collections"
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    added: list[tuple[int, str]] = []
    failures: list[str] = []
    for collection_id, title, excluded in collections:
        try:
            value = await catalogue.summary(tmdb, collection_id)  # TMDB's list, kept up to 12 hours
        except TmdbError as e:
            failures.append(f"{title}: TMDB: {e}")
            continue
        if value is None:
            log.error("Collection '%s' (TMDb %s) was not found, it may have been removed from The Movie Database.", title, collection_id)
            continue
        out = [p for p in value["parts"] if catalogue.released(p["release_date"]) and p["tmdb_id"] not in excluded]  # in cinemas or released
        have = await db_call(lambda db, ids=[p["tmdb_id"] for p in out]: catalogue.library_status(db, ids)) if out else {}
        for part in (p for p in out if p["tmdb_id"] not in have):
            try:
                await lookup.fetch(tmdb, "movie", part["tmdb_id"], country, full=True)  # the library needs the full metadata stored
            except TmdbError as e:
                failures.append(f"{part['title']}: TMDB: {e}")
                continue
            result = await db_call(lambda db, collection=collection_id, movie=part["tmdb_id"]: _add(db, collection, movie))
            if isinstance(result, str):
                failures.append(result)
            elif result is not None:
                log.info("Added %s from the collection %s", result[1], value["title"] or title)
                added.append(result)
        await db_call(lambda db, collection=collection_id, name=value["title"]: _synced(db, collection, name))
    if added:
        commands.push("refresh_movie", {"movie_ids": [movie_id for movie_id, _ in added]}, trigger="system")
    broker.publish("collections.updated", {}, audience="admin")
    names = ", ".join(name for _, name in added[:10]) + (f" and {len(added) - 10} more" if len(added) > 10 else "")
    if added and body.get("scheduled"):
        await notifications.alert(ALERT_KIND, "Added movies from your collections", f"New in monitored collections: {names}.", level="info", link="/movies")
    if failures:
        log.warning("Couldn't add movies from collections: %s", "; ".join(failures))
        await notifications.alert(ALERT_KIND, "Couldn't add movies from collections", "; ".join(failures[:10]), link="/collections")
    counted = f"{len(added)} movie{'' if len(added) == 1 else 's'} added from {len(collections)} collection{'' if len(collections) == 1 else 's'}"
    return counted + (f", {len(failures)} couldn't be" if failures else "")


async def _task() -> None:
    await sync({"scheduled": True})


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    commands.register(TASK, "Add movies from monitored collections", sync, live="Adding movies from monitored collections")
    scheduler.register(TASK, "Add new movies from monitored collections", schedules.interval(TASK), _task, live="Adding movies from monitored collections")


@health.register
def collection_root_folder_check(db: Session) -> list[HealthResult]:
    """MovieCollectionRootFolderCheck: a monitored collection's root folder must be a movie root folder that exists."""
    roots = rootfolders.all_rows(db)
    missing: dict[str, list[str]] = {}
    for row in db.query(MovieCollectionRow).filter(MovieCollectionRow.monitored.is_(True)).order_by(MovieCollectionRow.title):
        path = row.root_folder_path
        if path in missing:
            missing[path].append(row.title)
        elif not path.strip() or not any(path_equals(r.path, path) for r in roots) or not disk.folder_exists(path):
            missing[path] = [row.title]
    if not missing:
        return []
    info = [f"{path} ({', '.join(titles)})" for path, titles in missing.items()]
    if len(info) == 1:
        return [HealthResult("MovieCollectionRootFolderCheck", HealthType.ERROR, f"Missing root folder for movie collection: {info[0]}", "/collections")]
    return [HealthResult("MovieCollectionRootFolderCheck", HealthType.ERROR, f"Multiple root folders are missing for movie collections: {' | '.join(info)}", "/collections")]
