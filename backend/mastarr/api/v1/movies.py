"""Movies (admin): the library, files, renaming, searching, wanted lists and commands.

Mirrors Radarr's /api/v3/movie, /movie/import, /moviefile, /rename, /release?movieId=, /wanted/{missing,cutoff} and
/command. Adding a movie stores its TMDB details first, then queues a refresh (which scans the folder and runs the
"search on add" option, like Radarr's MovieAddedHandler).
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import library_cache, upgrades
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.core.aio import prefetch
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.mediafiles import move
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow
from mastarr.movies import search, wanted
from mastarr.movies import service as movies
from mastarr.movies.library import MovieLibrary
from mastarr.realtime import broker

router = APIRouter(tags=["movies"])

Availability = Literal["tba", "announced", "inCinemas", "released"]


class MovieIn(BaseModel):
    tmdb_id: int = Field(ge=1)
    quality_profile_id: int | None  # None: no profile (Mastarr: Library Import can leave it unset), managed by hand
    root_folder_path: str | None = None
    path: str | None = None
    monitored: bool = True
    minimum_availability: Availability = "released"
    tags: list[int] = []
    search_for_movie: bool = False


class MovieUpdate(BaseModel):
    monitored: bool | None = None
    quality_profile_id: int | None = None
    minimum_availability: Availability | None = None
    tags: list[int] | None = None
    path: str | None = None
    root_folder_path: str | None = None


def _load(db: Session, movie_id: int) -> MovieRow:
    row = db.get(MovieRow, movie_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie not found")
    return row


def _invalid(e: movies.MovieValidationError) -> HTTPException:
    return HTTPException(422, e.errors)


# Library import: titles whose TMDB details are fetched at the same time.
IMPORT_FETCHES = 6


async def _store_metadata(tmdb_id: int) -> None:
    """Full TMDB details into movie_metadata (MovieInfo.GetMovieInfo)."""
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    try:
        await lookup.fetch(tmdb, "movie", tmdb_id, country, full=True)
    except TmdbNotFoundError as e:
        raise HTTPException(422, [{"field": "tmdb_id", "message": "A movie with this ID was not found."}]) from e
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e


@router.get("/movie", response_model=None)
def list_movies(request: Request, tmdb_id: int | None = Query(None), since: str | None = Query(None, max_length=64), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Any:
    if tmdb_id is not None:
        library = MovieLibrary(db)
        row = db.query(MovieRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id == tmdb_id).first()
        return [movies.movie_resource(db, library, row)] if row is not None else []
    # the whole library: kept until it changes, or what changed since the browser's copy (library_cache)
    if since:
        return library_cache.changes("movie", db, request, movies.list_resources, since)
    return library_cache.respond("movie", db, request, movies.list_resources)


@router.get("/movie/{movie_id}")
def get_movie(movie_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return movies.movie_resource(db, MovieLibrary(db), _load(db, movie_id))


async def _add(body: MovieIn, *, stored: bool = False) -> dict[str, Any]:
    if not stored:
        await _store_metadata(body.tmdb_id)

    def add(db: Session) -> dict[str, Any]:
        try:
            row = movies.add_movie(db, **body.model_dump())
        except movies.MovieValidationError as e:
            raise _invalid(e) from e
        return movies.movie_resource(db, MovieLibrary(db), row)

    return await db_call(add)


@router.post("/movie", status_code=201)
async def add_movie(body: MovieIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    resource = await _add(body)
    commands.push("refresh_movie", {"movie_ids": [resource["id"]]}, trigger="system")
    return resource


@router.post("/movie/import", status_code=201)
async def import_movies(body: list[MovieIn] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Library import: add existing folders as movies (MovieImportController). Each one is scanned in place.
    The details of the next few are fetched from TMDB while one is added."""
    added, errors = [], []

    async def store(item: MovieIn) -> HTTPException | None:
        try:
            await _store_metadata(item.tmdb_id)
        except HTTPException as e:
            return e
        return None

    async for item, failed in prefetch(body, store, IMPORT_FETCHES):
        try:
            if failed is not None:
                raise failed
            added.append(await _add(item, stored=True))
        except HTTPException as e:
            errors.append({"tmdb_id": item.tmdb_id, "path": item.path, "errors": e.detail})
    if added:
        commands.push("refresh_movie", {"movie_ids": [m["id"] for m in added]}, trigger="system")
    return {"added": added, "errors": errors}


class MovieEditorIn(BaseModel):
    """Radarr's MovieEditorResource (PUT): what to change on every movie in `movie_ids`; None leaves it as it is."""

    movie_ids: list[int] = Field(min_length=1)
    monitored: bool | None = None
    quality_profile_id: int | None = None
    minimum_availability: Availability | None = None
    no_quality_profile: bool = False  # Mastarr: take the profile away (managed by hand)
    root_folder_path: str | None = None
    tags: list[int] | None = None
    apply_tags: Literal["add", "remove", "replace"] = "add"
    move_files: bool = False
    move_at: Literal["now", "late"] = "now"  # Mastarr: "late", the late-night slot (Settings > Media Management)


class MovieEditorDelete(BaseModel):
    movie_ids: list[int] = Field(min_length=1)
    delete_files: bool = False


@router.put("/movie/editor")
def edit_movies(body: MovieEditorIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """MovieEditorController.SaveAll (the movie list's select mode)."""
    before = dict(db.query(MovieRow.id, MovieRow.quality_profile_id).filter(MovieRow.id.in_(body.movie_ids)))
    try:
        moves = movies.edit_movies(db, body.movie_ids, body.model_dump(exclude={"movie_ids", "move_files", "move_at"}), body.move_files)
    except movies.MovieValidationError as e:
        raise _invalid(e) from e
    late = move.schedule(db, "movie", moves) if body.move_files and body.move_at == "late" else None  # they keep their folders till then
    db.commit()  # saved before the searches and moves below read it
    upgrades.after_profile_change(db, "movie", before)
    if body.move_files and moves and late is None:
        move.queue("movie", moves)
    moving = len(moves) if body.move_files else 0
    if late:
        return {"updated": len(body.movie_ids), "moving": 0, "scheduled": moving, "scheduled_at": late}
    return {"updated": len(body.movie_ids), "moving": moving}


@router.delete("/movie/editor")
def delete_movies(body: MovieEditorDelete = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """MovieEditorController.DeleteMovies: their folders go to the Recycle Bin when the files are deleted too."""
    rows = db.query(MovieRow).filter(MovieRow.id.in_(body.movie_ids)).all()
    for row in rows:
        movies.delete_movie(db, row, body.delete_files)
    return {"deleted": len(rows)}


@router.put("/movie/{movie_id}")
def update_movie(
    movie_id: int,
    body: MovieUpdate,
    move_files: bool = Query(False),
    move_at: Literal["now", "late"] = Query("now"),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    row = _load(db, movie_id)
    old_path, old_profile = row.path, row.quality_profile_id
    try:
        movies.update_movie(db, row, body.model_dump(exclude_unset=True))
    except movies.MovieValidationError as e:
        raise _invalid(e) from e
    if row.quality_profile_id != old_profile:
        db.commit()
        upgrades.after_profile_change(db, "movie", {movie_id: old_profile})
    resource = movies.movie_resource(db, MovieLibrary(db), row)
    if move_files and move_at == "late":
        # Mastarr: moved at the late-night slot; the movie keeps its folder till then
        move.schedule(db, "movie", [(movie_id, old_path, resource["path"])])
        db.commit()
        return movies.movie_resource(db, MovieLibrary(db), row)
    if move_files:
        db.commit()  # the move reverts the path on failure, so it must run after this change is saved
        move.queue("movie", [(movie_id, old_path, resource["path"])])
    return resource


@router.delete("/movie/{movie_id}", status_code=204)
def delete_movie(movie_id: int, delete_files: bool = Query(False), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    movies.delete_movie(db, _load(db, movie_id), delete_files)
    return Response(status_code=204)


# -- movie files -------------------------------------------------------------------------------------------


@router.get("/moviefile")
def movie_files(movie_id: int = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    library = MovieLibrary(db)
    movie = library.get(_load(db, movie_id).id)
    assert movie is not None
    resource = movies.movie_file_resource(library, movie, movie.id in upgrades.capped(db, "movie"))
    return [resource] if resource else []


@router.delete("/moviefile/{file_id}", status_code=204)
def delete_movie_file(file_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    """MovieFileController.DeleteMovieFile (+ unmonitor when deleted movies should be unmonitored)."""
    from mastarr import settings
    from mastarr.mediafiles import importer
    from mastarr.settings.sections import MediaManagementSettings

    row = db.get(MovieFileRow, file_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie file not found")
    movie = MovieLibrary(db).get(row.movie_id)
    assert movie is not None
    from mastarr import recyclebin

    title = f"{movie.title} ({movie.year})" if movie.year else movie.title
    importer.delete_movie_file(db, movie, row, "manual", recycle=recyclebin.Origin("Deleted in Mastarr", "movie", movie.id, title))
    if settings.get(db, MediaManagementSettings).auto_unmonitor_previously_downloaded_movies:
        movie_row = db.get(MovieRow, movie.id)
        if movie_row is not None:
            movie_row.monitored = False
    return Response(status_code=204)


@router.get("/rename")
def rename_preview(movie_id: int = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    from mastarr.mediafiles import rename

    _load(db, movie_id)
    return rename.previews(db, movie_id)


@router.post("/naming/examples")
def naming_examples(body: dict[str, Any] = Body(default_factory=dict), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """NamingConfigController.GetExamples for the (unsaved) naming settings in the body."""
    from pydantic import ValidationError

    from mastarr import settings
    from mastarr.organizer import samples
    from mastarr.organizer.naming import NamingConfig
    from mastarr.settings.sections import NamingSettings

    try:
        value = NamingSettings.model_validate({**settings.get(db, NamingSettings).model_dump(), **body})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_url=False, include_context=False)) from exc
    return samples.examples(NamingConfig.from_settings(value), movies.quality_titles(db))


# -- interactive search for a library movie --------------------------------------------------------------------


@router.get("/release")
async def movie_releases(movie_id: int = Query(...), replace: bool = Query(False), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """ReleaseController.GetReleases(movieId): every release with the full decision engine and the comparer's order.
    Same shape as GET /search, plus the movie each release mapped to. `replace`: a search for Replace file, without
    the rejections the file on disk causes."""
    from mastarr import replace as replacing
    from mastarr.api.v1.indexers import release_out
    from mastarr.decisions.movie.comparer import prioritize

    try:
        outcome = await search.movie_search(movie_id, True, True)
    except LookupError as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e

    def present(db: Session) -> dict[str, Any]:
        mapped = [d for d in outcome.decisions if d.subject.movie is not None]
        ranked = prioritize(mapped, search.library_context(db))
        search.store_search(db, ranked, "interactiveSearch")
        profile_id = db.get(MovieRow, movie_id).quality_profile_id  # type: ignore[union-attr]
        out = []
        for weight, decision in enumerate([*ranked, *(d for d in outcome.decisions if d.subject.movie is None)], start=1):
            remote = decision.subject
            rejections, temporarily = replacing.evaluation(decision) if replace else ([r.message for r in decision.rejections], decision.temporarily_rejected)
            evaluation = {
                "custom_formats": [f.name for f in remote.custom_formats],
                "custom_format_score": remote.custom_format_score,
                "rejections": rejections,
                "temporarily_rejected": temporarily,
                "release_weight": weight,
                "profile_id": profile_id,
            }
            data = release_out(remote.release, "movie", evaluation)
            data.update(movie_id=remote.movie.id if remote.movie is not None else None, languages=[lang.name for lang in remote.languages] or data["languages"])
            out.append(data)
        return {"releases": out, "indexers": [o.__dict__ for o in outcome.indexers], "profiles": {"movie": profile_id}}

    return await db_call(present)


# -- wanted ----------------------------------------------------------------------------------------------------


@router.get("/wanted/{kind}")
def wanted_movies(
    kind: Literal["missing", "cutoff"],
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    monitored: bool = Query(True),
    stuck: bool = Query(False),
    available: bool = Query(False),
    not_queued: bool = Query(False),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """`available` (Missing): only the movies out on digital or disc; `not_queued`: only those without a download in
    the queue."""
    return wanted.page(db, kind, page, page_size, monitored, stuck, available, not_queued)


class LookAgainIn(BaseModel):
    media_type: Literal["movie", "tv"]
    ids: list[int] | None = None  # movies or episodes; none: every one of the media type


@router.post("/wanted/cutoff/look-again")
def look_again(body: LookAgainIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, int]:
    """Mastarr: forget the scheduled upgrade searches that found nothing (`mastarr.upgrades`), so it searches again."""
    count = upgrades.reset(db, body.media_type, body.ids)
    broker.publish("movie.updated" if body.media_type == "movie" else "series.updated", {"ids": body.ids or []}, audience="admin")
    return {"reset": count}


class LowerProfilesIn(BaseModel):
    media_type: Literal["movie", "tv"]
    ids: list[int] | None = None  # movies or episodes; none: every one not upgrading
    monitored: bool = True


@router.post("/wanted/cutoff/lower-profiles")
def lower_profiles(body: LowerProfilesIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Mastarr: the lower quality profiles each title (series for episodes) can move to, and the one suggested
    (`upgrades.lower_profiles`). The change itself goes through /movie/editor or /series/editor."""
    ids = body.ids if body.ids is not None else upgrades.not_upgrading_ids(db, body.media_type, body.monitored)
    return upgrades.lower_profiles(db, body.media_type, ids)


# -- commands ----------------------------------------------------------------------------------------------------

CommandName = Literal[
    "movies_search",
    "missing_movies_search",
    "cutoff_unmet_movies_search",
    "refresh_movie",
    "rescan_movie",
    "rename_movie",
    "rss_sync",
    "research_missing",
    "upgrade_search",
    "refresh_collections",
    "refresh_series",
    "rescan_series",
    "episode_search",
    "missing_episode_search",
    "cutoff_unmet_episode_search",
    "rename_series",
    "subtitles_search",
    "search_wanted_subtitles",
    "read_media_info",
    "refresh_people",
]


class CommandIn(BaseModel):
    name: CommandName
    movie_ids: list[int] = []
    series_ids: list[int] = []
    series_id: int | None = None
    season_number: int | None = None
    episode_ids: list[int] = []
    # searches from Wanted > Cutoff Unmet: only a better quality than the file
    quality_upgrades_only: bool = False
    # Wanted > Missing's Search all with Available to download on: only the movies out on digital or disc
    available_only: bool = False


@router.post("/command", status_code=201)
def run_command(body: CommandIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    payload: dict[str, Any] = {"movie_ids": body.movie_ids} if body.movie_ids else {}
    for key in ("series_ids", "series_id", "season_number", "episode_ids"):
        value = getattr(body, key)
        if value not in (None, []):
            payload[key] = value
    if body.name == "episode_search" and body.series_id is None and not body.series_ids:
        raise HTTPException(422, [{"field": "series_id", "message": "Choose a series"}])
    if body.name.endswith("_search"):
        payload["user_invoked"] = True
        if body.quality_upgrades_only:
            payload["quality_upgrades_only"] = True
        if body.available_only:
            payload["available_only"] = True
    if body.name == "rss_sync":
        payload["manual"] = True
    return commands.push(body.name, payload).to_dict()


@router.get("/command")
def list_commands(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return [c.to_dict() for c in commands.recent()]


@router.get("/command/{command_id}")
def get_command(command_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    command = commands.get(command_id)
    if command is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Command not found")
    return command.to_dict()
