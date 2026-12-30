"""Metadata service: the TMDB key (Settings > Metadata overrides TMDB_API_KEY), the shared client, tasks and health."""

from __future__ import annotations

import logging
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import health
from mastarr import settings as app_settings
from mastarr.core.config import get_env
from mastarr.health import HealthResult, HealthType
from mastarr.indexers.base import db_call
from mastarr.metadata import images, imdb
from mastarr.metadata.tmdb import Tmdb, TmdbAuthError
from mastarr.scheduler import scheduler
from mastarr.settings.sections import MetadataSettings

log = logging.getLogger(__name__)

IMDB_TASK = "refresh_imdb_ratings"
DETAILS_TASK = "complete_details"
DETAILS_BATCH = 300  # titles a run (TMDB allows plenty more; this keeps a run to a few minutes)
IMAGE_CACHE_TASK = "clean_image_cache"
POSTER_CACHE_TASK = "cache_library_posters"

# The last TMDB authentication failure, for the health check (cleared by the next successful call).
last_auth_error: str | None = None


def api_key(db: Session) -> str:
    return app_settings.get(db, MetadataSettings).tmdb_api_key.strip() or get_env().tmdb_api_key.strip()


def make_client(db: Session) -> Tmdb:
    config = app_settings.get(db, MetadataSettings)
    return Tmdb(api_key(db), language=config.language, region=config.certification_country.upper())


async def client() -> Tmdb:
    return await db_call(make_client)


def certification_country(db: Session) -> str:
    return app_settings.get(db, MetadataSettings).certification_country.upper()


def note_success() -> None:
    global last_auth_error
    last_auth_error = None


def note_failure(error: Exception) -> None:
    global last_auth_error
    if isinstance(error, TmdbAuthError):
        last_auth_error = str(error)


def register_tasks() -> None:
    """Called from the app lifespan (spec: refresh the IMDb ratings dataset daily)."""
    if get_env().imdb_refresh:
        from mastarr import schedules

        scheduler.register(IMDB_TASK, "Refresh IMDb ratings", schedules.interval("imdb_ratings"), imdb.refresh, live="Refreshing IMDb ratings")
    scheduler.register(IMAGE_CACHE_TASK, "Clean image cache", timedelta(days=1), images.clear_stale, live="Cleaning the image cache")
    from mastarr import schedules
    from mastarr.metadata import discover

    scheduler.register(discover.PREPARE_TASK, "Prepare Discover", schedules.interval("discover"), discover.prepare, persist=False, run_on_start=True, live=False)
    if get_env().image_prefetch:
        scheduler.register(POSTER_CACHE_TASK, "Cache library posters", timedelta(hours=6), cache_library_posters, run_on_start=True, live="Caching library posters")
    if get_env().complete_details:
        scheduler.register(DETAILS_TASK, "Fill in missing details", timedelta(hours=1), complete_details, persist=False, run_on_start=True, live="Filling in missing details")


def missing_details(db: Session, limit: int = DETAILS_BATCH) -> list[tuple[str, int]]:
    """Library titles stored before Mastarr kept their countries, spoken languages (and, for movies, their cast): old
    released titles are only refreshed every 180 days (Radarr's ShouldRefresh), so they'd go without for months."""
    from sqlalchemy import func

    from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow

    def unset(column: Any) -> Any:
        # SQL NULL (never stored) or JSON null
        return func.coalesce(func.json_type(column), "null") == "null"

    movies = (
        db.query(MovieMetadataRow.tmdb_id)
        .join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(unset(MovieMetadataRow.origin_countries) | unset(MovieMetadataRow.top_cast) | unset(MovieMetadataRow.spoken_languages))
        .limit(limit)
        .all()
    )
    out = [("movie", t) for (t,) in movies]
    if len(out) < limit:
        series = (
            db.query(SeriesMetadataRow.tmdb_id)
            .join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
            .filter(unset(SeriesMetadataRow.origin_countries) | unset(SeriesMetadataRow.spoken_languages))
            .limit(limit - len(out))
            .all()
        )
        out += [("tv", t) for (t,) in series]
    return out


async def complete_details() -> None:
    """The "complete_details" task: fetch the full details of a batch of titles missing countries, languages or cast."""
    import asyncio

    from mastarr.metadata import lookup
    from mastarr.metadata.tmdb import TmdbError

    todo = await db_call(missing_details)
    if not todo:
        return
    tmdb = await client()
    country = await db_call(certification_country)
    semaphore = asyncio.Semaphore(6)
    done = 0

    async def one(media_type: str, tmdb_id: int) -> None:
        nonlocal done
        async with semaphore:
            try:
                await lookup.fetch(tmdb, media_type, tmdb_id, country, full=True)  # type: ignore[arg-type]
                done += 1
            except TmdbError as e:
                log.debug("Details for %s %s: %s", media_type, tmdb_id, e)

    await asyncio.gather(*(one(m, t) for m, t in todo))
    log.info("Filled in the details of %d of %d titles", done, len(todo))


def _library_posters(db: Session) -> list[str]:
    from mastarr.models import MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow

    movies = db.query(MovieMetadataRow.poster_path).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
    series = db.query(SeriesMetadataRow.poster_path).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
    return [f"/t/p/{images.LIBRARY_POSTER_SIZE}/{p.lstrip('/')}" for (p,) in [*movies, *series] if p]


async def cache_library_posters() -> None:
    """The library's posters, fetched ahead of time so the poster grids load from the cache."""
    from mastarr.indexers.base import db_call

    await images.prefetch(await db_call(_library_posters))


@health.register
def tmdb_auth_check(_db: Session) -> list[HealthResult]:
    if last_auth_error:
        return [HealthResult("MetadataCheck", HealthType.ERROR, f"{last_auth_error}. Check the key in Settings > Metadata.", "/settings/metadata")]
    return []


@health.register
def imdb_ratings_check(db: Session) -> list[HealthResult]:
    if imdb.state.last_error:
        return [HealthResult("ImdbRatingsCheck", HealthType.WARNING, f"The IMDb ratings dataset couldn't be refreshed: {imdb.state.last_error}", "/system/schedules")]
    return []
