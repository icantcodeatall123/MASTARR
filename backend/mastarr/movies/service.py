"""Adding, editing and deleting library movies, and their API resources.

Ported from Radarr src/NzbDrone.Core/Movies/{AddMovieService,AddMovieValidator,MoviePathBuilder,MovieService,
MoveMovieService}.cs and Radarr.Api.V3 MovieController/MovieResourceMapper (the fields Mastarr's UI uses).
Validation: the movie isn't already in the library (MovieExistsValidator), its path isn't a root folder
(RootFolderValidator), used by another movie (MoviePathValidator) or the parent of one (MovieAncestorValidator),
and the quality profile exists.
"""

from __future__ import annotations

import logging
import os
from typing import Any

from sqlalchemy.orm import Session, defer

from mastarr import live, settings
from mastarr.parser.movie import parser as movie_parser
from mastarr.core import disk
from mastarr.core.paths import is_parent_path, join, path_equals
from mastarr.decisions.movie.models import Movie
from mastarr.mediafiles import mediainfo
from mastarr.metadata import mapping
from mastarr.db import utcnow
from mastarr.models import MovieMetadataRow, MovieRow, QualityDefinitionRow, QualityProfileRow, RootFolderRow
from mastarr.movies import rootfolders
from mastarr.movies.library import MINIMUM_AVAILABILITY, MovieLibrary, metadata_from_row
from mastarr.organizer.naming import FileNameBuilder, NamingConfig
from mastarr.realtime import broker
from mastarr.settings.sections import NamingSettings

log = logging.getLogger(__name__)


class MovieValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def _error(field: str, message: str) -> dict[str, str]:
    return {"field": field, "message": message}


def naming_config(db: Session) -> NamingConfig:
    return NamingConfig.from_settings(settings.get(db, NamingSettings))


def quality_titles(db: Session) -> dict[int, str]:
    return {r.quality_id: r.title for r in db.query(QualityDefinitionRow).filter_by(media_type="movie")}


def file_name_builder(db: Session) -> FileNameBuilder:
    return FileNameBuilder(naming_config(db), quality_titles(db))


def movie_folder(db: Session, metadata: MovieMetadataRow) -> str:
    """FileNameBuilder.GetMovieFolder for a movie that isn't in the library yet."""
    return file_name_builder(db).get_movie_folder(Movie(metadata=metadata_from_row(metadata)))


def _validate_path(db: Session, path: str, movie_id: int | None) -> list[dict[str, str]]:
    errors = []
    if any(path_equals(r.path, path) for r in db.query(RootFolderRow).filter_by(media_type="movie")):
        errors.append(_error("path", f"Path '{path}' is already configured as a root folder"))
    others = [(i, p) for i, p in db.query(MovieRow.id, MovieRow.path) if i != movie_id]
    if any(path_equals(p, path) for _, p in others):
        errors.append(_error("path", f"Path '{path}' is already configured for an existing movie"))
    elif any(is_parent_path(path, p) for _, p in others):
        errors.append(_error("path", f"Path '{path}' is an ancestor of an existing movie"))
    return errors


def add_movie(
    db: Session,
    tmdb_id: int,
    quality_profile_id: int | None,
    root_folder_path: str | None = None,
    path: str | None = None,
    monitored: bool = True,
    minimum_availability: str = "released",
    tags: list[int] | None = None,
    search_for_movie: bool = False,
) -> MovieRow:
    """AddMovieService.AddMovie. The metadata must already be stored (the API fetches it from TMDB first)."""
    metadata = db.query(MovieMetadataRow).filter_by(tmdb_id=tmdb_id).one_or_none()
    if metadata is None:
        raise MovieValidationError([_error("tmdb_id", "A movie with this ID was not found.")])
    errors = []
    if db.query(MovieRow).filter_by(movie_metadata_id=metadata.id).first() is not None:
        errors.append(_error("tmdb_id", "This movie has already been added"))
    profile = db.get(QualityProfileRow, quality_profile_id) if quality_profile_id is not None else None
    if quality_profile_id is not None and (profile is None or profile.media_type != "movie"):  # None: no profile, managed by hand
        errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if minimum_availability not in MINIMUM_AVAILABILITY:
        errors.append(_error("minimum_availability", "Unknown minimum availability"))
    if not path:
        if not root_folder_path or not root_folder_path.strip():
            errors.append(_error("root_folder_path", "Root folder was not provided"))
        else:
            path = join(root_folder_path.rstrip("\\/"), movie_folder(db, metadata))
    if path:
        errors += _validate_path(db, path, None)
    if errors:
        raise MovieValidationError(errors)
    assert path is not None
    root = root_folder_path or os.path.dirname(path.rstrip("\\/"))
    row = MovieRow(
        movie_metadata_id=metadata.id,
        monitored=monitored,
        minimum_availability=minimum_availability,
        quality_profile_id=quality_profile_id,
        path=path,
        root_folder_path=root.rstrip("\\/") or root,
        added=utcnow(),
        tags=sorted(set(tags or [])),
        add_options={"search_for_movie": search_for_movie},
        movie_file_id=0,
    )
    db.add(row)
    db.flush()
    from mastarr import people
    from mastarr.movies import collections

    collections.note_added(db, metadata)
    people.note_added(db, "movie", metadata.tmdb_id)
    log.info("Adding Movie [%s][%s (%s)] Path: [%s]", metadata.tmdb_id, metadata.title, metadata.year, path)
    broker.publish("movie.updated", {"id": row.id}, audience="admin")
    live.note(f"Added {metadata.title} ({metadata.year})" if metadata.year else f"Added {metadata.title}")
    return row


def update_movie(db: Session, row: MovieRow, changes: dict[str, Any]) -> MovieRow:
    """MovieController.UpdateMovie. Moving the files to a new path is the route's MoveMovieCommand (`mediafiles.move`)."""
    errors = []
    if changes.get("quality_profile_id") is not None:
        profile = db.get(QualityProfileRow, changes["quality_profile_id"])
        if profile is None or profile.media_type != "movie":
            errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if "minimum_availability" in changes and changes["minimum_availability"] not in MINIMUM_AVAILABILITY:
        errors.append(_error("minimum_availability", "Unknown minimum availability"))
    new_path = changes.get("path")
    if new_path and not path_equals(new_path, row.path):
        errors += _validate_path(db, new_path, row.id)
    if errors:
        raise MovieValidationError(errors)
    if new_path and not path_equals(new_path, row.path):
        row.path = new_path
        root = changes.get("root_folder_path")
        row.root_folder_path = root if root and is_parent_path(root, new_path) else rootfolders.best_root_folder_path(db, new_path, "movie")
    for key in ("monitored", "quality_profile_id", "minimum_availability"):
        if key in changes and changes[key] is not None:
            setattr(row, key, changes[key])
    if "quality_profile_id" in changes and changes["quality_profile_id"] is None:
        row.quality_profile_id = None  # Mastarr: no profile, managed by hand
    if "tags" in changes and changes["tags"] is not None:
        row.tags = sorted(set(changes["tags"]))
    db.flush()
    broker.publish("movie.updated", {"id": row.id}, audience="admin")
    return row


def edit_movies(db: Session, ids: list[int], changes: dict[str, Any], move_files: bool) -> list[tuple[int, str, str]]:
    """MovieEditorController.SaveAll: the same changes to many movies (monitored, quality profile, minimum
    availability, root folder, tags added/removed/replaced). A new root folder keeps each movie's folder unless the
    files move, when the folder is built from the naming settings (MovieService.UpdateMovie(movies,
    !MoveFiles)). Returns the moves (movie id, old path, new path) for the route to queue once this is committed."""
    rows = db.query(MovieRow).filter(MovieRow.id.in_(ids)).all()
    errors = []
    if changes.get("quality_profile_id") is not None:
        profile = db.get(QualityProfileRow, changes["quality_profile_id"])
        if profile is None or profile.media_type != "movie":
            errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if changes.get("minimum_availability") is not None and changes["minimum_availability"] not in MINIMUM_AVAILABILITY:
        errors.append(_error("minimum_availability", "Unknown minimum availability"))
    root = (changes.get("root_folder_path") or "").strip()
    if root and not any(path_equals(r.path, root) for r in rootfolders.all_rows(db, "movie")):
        errors.append(_error("root_folder_path", "Root folder does not exist"))
    new_paths: dict[int, str] = {}
    if root and not errors:
        metas = {m.id: m for m in db.query(MovieMetadataRow).filter(MovieMetadataRow.id.in_({r.movie_metadata_id for r in rows}))}
        titles = [(r.id, r.path, movie_folder(db, metas[r.movie_metadata_id]) if move_files and r.movie_metadata_id in metas else None) for r in rows]
        new_paths, clashes = rootfolders.paths_in_root(db, "movie", root, titles, list(db.query(MovieRow.id, MovieRow.path)))
        if clashes:
            errors.append(_error("root_folder_path", f"Path '{clashes[0]}' is already configured for an existing movie" + (f" (and {len(clashes) - 1} more)" if len(clashes) > 1 else "")))
    if errors:
        raise MovieValidationError(errors)
    moves = []
    for row in rows:
        if row.id in new_paths and not path_equals(new_paths[row.id], row.path):
            moves.append((row.id, row.path, new_paths[row.id]))
            row.path = new_paths[row.id]
            row.root_folder_path = root.rstrip("\\/") or root
        for key in ("monitored", "quality_profile_id", "minimum_availability"):
            if changes.get(key) is not None:
                setattr(row, key, changes[key])
        if changes.get("no_quality_profile"):
            row.quality_profile_id = None
        if changes.get("tags") is not None:
            row.tags = rootfolders.apply_tags(row.tags, changes["tags"], changes.get("apply_tags") or "add")
    db.flush()
    if rows:
        broker.publish("movie.updated", {"ids": [r.id for r in rows]}, audience="admin")
    return moves


def delete_movie(db: Session, row: MovieRow, delete_files: bool = False) -> None:
    """MovieService.DeleteMovie + MediaFileDeletionService.Handle(MoviesDeletedEvent): its folder goes to the Recycle Bin.
    A movie of a monitored collection is remembered so the collection doesn't add it back."""
    from mastarr import recyclebin
    from mastarr.movies import collections

    path = row.path
    movie_id = row.id
    meta = db.get(MovieMetadataRow, row.movie_metadata_id)
    title = f"{meta.title} ({meta.year})" if meta is not None and meta.year else (meta.title if meta is not None else os.path.basename(path))
    collections.note_deleted(db, meta)
    if meta is not None:
        from mastarr import people

        people.note_deleted(db, "movie", meta.tmdb_id)
    db.delete(row)
    db.flush()
    if delete_files and disk.folder_exists(path):
        others = [p for (p,) in db.query(MovieRow.path)]
        if any(is_parent_path(path, p) or path_equals(path, p) for p in others):
            log.warning("Movie folder %s contains another movie's folder, not deleting it", path)
        else:
            recyclebin.discard(db, [path], recyclebin.Origin("Deleted in Mastarr", "movie", movie_id, title))
    broker.publish("movie.deleted", {"id": movie_id}, audience="admin")


# -- resources ------------------------------------------------------------------------------------------


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def movie_file_resource(library: MovieLibrary, movie: Movie, capped: bool = False, waiting: bool = False) -> dict[str, Any] | None:
    """`capped`: every better release was over a size limit, so the cutoff counts as met (`mastarr.upgrades`).
    `waiting` (Mastarr): the movie isn't out at home yet (in theatres), so neither is anything better: the cutoff counts
    as met until it is."""
    f = movie.movie_file
    if f is None:
        return None
    from mastarr.decisions.context import MovieDecisionContext

    context = MovieDecisionContext(formats=library.formats())
    formats = context.formats_for_file(f, movie)
    profile = movie.quality_profile
    from mastarr.decisions.upgradable import UpgradableSpecification

    from mastarr.decisions.profile import cutoff_tier

    cutoff_not_met = UpgradableSpecification(context.config).cutoff_not_met(profile, f.quality, formats) if f.quality is not None else False
    return {
        "id": f.id,
        "movie_id": movie.id,
        "relative_path": f.relative_path,
        "path": f.path,
        "size": f.size,
        "date_added": _iso(f.date_added),
        "scene_name": f.scene_name,
        "release_group": f.release_group,
        "edition": f.edition,
        "quality": f.quality.to_dict() if f.quality is not None else None,
        "languages": [lang.name for lang in f.languages],
        "custom_formats": [x.name for x in formats],
        "custom_format_score": profile.calculate_custom_format_score(formats),
        "quality_cutoff_not_met": cutoff_not_met and not capped and not waiting,
        "cutoff_met_by_size": cutoff_not_met and capped,
        "cutoff_waits_for_release": cutoff_not_met and waiting and not capped,
        "cutoff_tier": (
            cutoff_tier(capped or profile.reaches_cutoff(f.quality.quality.id), f.quality.quality.resolution, profile.cutoff_resolution())
            if movie.has_profile and f.quality is not None
            else None
        ),
        "original_file_path": f.original_file_path,
        "media_info": mediainfo.resource(f.media_info, f.get_scene_or_file_name()),
        "subtitle_languages": library.subtitle_languages(f.id),
    }


def movie_resource(
    db: Session,
    library: MovieLibrary,
    row: MovieRow,
    metadata: MovieMetadataRow | None = None,
    include_file: bool = True,
    profile_names: dict[int, str] | None = None,
    stopped: set[int] | None = None,
    art: dict[int, dict[str, Any]] | None = None,
    capped: set[int] | None = None,
) -> dict[str, Any]:
    """`stopped` (list views): the movies the scheduled upgrade search gave up on, `capped` those at the best a size
    limit allows (`mastarr.upgrades`); `art`: the library's posters made in Library > Posters
    (`posters.service.library_art`)."""
    from mastarr import upgrades
    from mastarr.posters import service as posters

    metadata = metadata or db.get(MovieMetadataRow, row.movie_metadata_id)
    assert metadata is not None
    movie = library.to_domain(row, metadata)
    if profile_names is None:
        profile = db.get(QualityProfileRow, row.quality_profile_id) if row.quality_profile_id is not None else None
        profile_names = {profile.id: profile.name} if profile else {}
    if stopped is None:
        stopped = upgrades.stopped(db, "movie") if row.movie_file_id else set()
    if capped is None:
        capped = upgrades.capped(db, "movie") if row.movie_file_id else set()
    out = mapping.out_at_home(metadata.in_cinemas, metadata.digital_release, metadata.physical_release)
    file_resource = movie_file_resource(library, movie, row.id in capped, waiting=not out) if include_file else None
    return {
        "id": row.id,
        "tmdb_id": metadata.tmdb_id,
        "imdb_id": metadata.imdb_id,
        "title": metadata.title,
        "original_title": metadata.original_title,
        "sort_title": movie_parser.normalize_title(metadata.title or ""),  # MovieTitleNormalizer: "the matrix" -> "matrix"
        "year": metadata.year,
        "overview": metadata.overview,
        "runtime": metadata.runtime,
        # from the release dates today (the stored one is as of the last refresh): released is out at home
        "status": mapping.movie_status(metadata.in_cinemas, metadata.digital_release, metadata.physical_release),
        "certification": metadata.certification,
        "genres": metadata.genres or [],
        "studio": metadata.studio,
        "collection_title": metadata.collection_title,
        "in_cinemas": _iso(metadata.in_cinemas),
        "digital_release": _iso(metadata.digital_release),
        "physical_release": _iso(metadata.physical_release),
        "poster_path": metadata.poster_path,
        "poster_art": (art if art is not None else posters.library_art(db, "movie", [row.id])).get(row.id),
        "backdrop_path": metadata.backdrop_path,
        "youtube_trailer_id": metadata.youtube_trailer_id,
        "ratings": {
            "imdb": {"value": metadata.imdb_rating, "votes": metadata.imdb_votes},
            "tmdb": {"value": metadata.tmdb_rating, "votes": metadata.tmdb_votes},
        },
        "monitored": row.monitored,
        "minimum_availability": row.minimum_availability,
        "is_available": movie.is_available(),
        "quality_profile_id": row.quality_profile_id,
        "quality_profile_name": profile_names.get(row.quality_profile_id),
        "path": row.path,
        "root_folder_path": row.root_folder_path,
        "folder_name": os.path.basename(row.path.rstrip("\\/")),
        "added": _iso(row.added),
        "last_search_time": _iso(row.last_search_time),
        # searches that found nothing while it had no file (mastarr.missing): Wanted > Missing shows it with the limit
        "missing_searches": row.missing_searches or 0,
        "tags": row.tags or [],
        "has_file": movie.has_file,
        "size_on_disk": movie.movie_file.size if movie.movie_file else 0,
        "movie_file": file_resource,
        "upgrade_stopped": row.id in stopped,
    }


def all_resources(db: Session) -> list[dict[str, Any]]:
    from mastarr import upgrades
    from mastarr.posters import service as posters

    library = MovieLibrary(db).preload()
    names = {p.id: p.name for p in db.query(QualityProfileRow)}
    stopped = upgrades.stopped(db, "movie")
    capped = upgrades.capped(db, "movie")
    art = posters.library_art(db, "movie")
    rows = (
        db.query(MovieRow, MovieMetadataRow)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .options(*(defer(c) for c in LIST_DEFERRED))
        .all()
    )
    return [movie_resource(db, library, row, meta, profile_names=names, stopped=stopped, art=art, capped=capped) for row, meta in rows]


# what the list doesn't show: not read for it (thousands of keyword and cast lists to decode)
LIST_DEFERRED = (MovieMetadataRow.keywords, MovieMetadataRow.top_cast, MovieMetadataRow.origin_countries)

# What the Movies page's list leaves to the movie's own page (trailer, backdrop, the file's custom formats and the
# notes under its quality): a smaller list to send and read. The page placeholds with the list's row meanwhile.
LIST_LEFT_OUT = ("youtube_trailer_id", "backdrop_path")
LIST_FILE_LEFT_OUT = ("path", "original_file_path", "scene_name", "custom_formats", "custom_format_score", "cutoff_met_by_size", "cutoff_waits_for_release")
# the media info the list's filters and poster lines don't read
LIST_MEDIA_LEFT_OUT = ("width", "height", "video_fps", "video_dynamic_range", "audio_stream_count", "run_time", "scan_type")


def list_resources(db: Session) -> list[dict[str, Any]]:
    """The Movies page's list (GET /movie): `all_resources` without LIST_LEFT_OUT."""
    rows = all_resources(db)
    for row in rows:
        for key in LIST_LEFT_OUT:
            row.pop(key, None)
        if file := row["movie_file"]:
            for key in LIST_FILE_LEFT_OUT:
                file.pop(key, None)
            if media := file.get("media_info"):
                for key in LIST_MEDIA_LEFT_OUT:
                    media.pop(key, None)
    return rows
