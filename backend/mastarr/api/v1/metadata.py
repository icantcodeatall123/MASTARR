"""Metadata routes: add-new lookup (Radarr /movie/lookup, Sonarr /series/lookup), title details, certifications,
the TMDB key test, IMDb dataset status and the TMDB image cache (Seerr /imageproxy/tmdb/...)."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel

from mastarr import settings as app_settings
from mastarr.auth.deps import Principal, current_user, require_admin
from mastarr.core.crypto import MASK
from mastarr.indexers.base import db_call
from mastarr.metadata import images, imdb, lookup, service
from mastarr.metadata.tmdb import Tmdb, TmdbAuthError, TmdbError, TmdbNotFoundError, key_type
from mastarr.models import User
from mastarr.scheduler import scheduler
from mastarr.settings.sections import MetadataSettings

router = APIRouter(tags=["metadata"])


def _tmdb_error(e: TmdbError) -> HTTPException:
    if isinstance(e, TmdbAuthError) and "No TMDB API key" in str(e):
        return HTTPException(status.HTTP_409_CONFLICT, str(e))
    if isinstance(e, TmdbNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "TMDB has no such title")
    # Never 401: the UI would take it for an expired session.
    return HTTPException(status.HTTP_502_BAD_GATEWAY, str(e))


async def _lookup(media_type: Literal["movie", "tv"], term: str) -> list[dict[str, Any]]:
    try:
        return await lookup.lookup(media_type, term)
    except TmdbError as e:
        raise _tmdb_error(e) from e


async def _details(media_type: Literal["movie", "tv"], tmdb_id: int) -> dict[str, Any]:
    try:
        return await lookup.details(media_type, tmdb_id)
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.get("/movie/lookup")
async def movie_lookup(term: str = Query(min_length=1, max_length=500), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Radarr MovieLookupController.Search."""
    return await _lookup("movie", term)


@router.get("/movie/lookup/tmdb")
async def movie_lookup_tmdb(tmdb_id: int = Query(gt=0), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await _details("movie", tmdb_id)


@router.get("/series/lookup")
async def series_lookup(term: str = Query(min_length=1, max_length=500), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Sonarr SeriesLookupController.Search."""
    return await _lookup("tv", term)


@router.get("/series/lookup/tmdb")
async def series_lookup_tmdb(tmdb_id: int = Query(gt=0), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await _details("tv", tmdb_id)


@router.get("/metadata/certifications")
async def certifications(media_type: Literal["movie", "tv"] = "movie", _: User = Depends(current_user)) -> dict[str, Any]:
    """TMDB's certification list for the configured country, in rating order (for filters)."""
    country = await db_call(service.certification_country)
    try:
        tmdb = await service.client()
        data = await tmdb.certifications(media_type)
    except TmdbError as e:
        raise _tmdb_error(e) from e
    items = sorted(data.get(country, []), key=lambda c: c.get("order", 0))
    return {"country": country, "certifications": [{"certification": c["certification"], "meaning": c.get("meaning", "")} for c in items]}


class TmdbTestIn(BaseModel):
    # The unsaved key from the form; the mask (or nothing) means "use the stored key or TMDB_API_KEY".
    tmdb_api_key: str | None = None


@router.post("/metadata/test")
async def test_tmdb(body: TmdbTestIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    def load(db: Any) -> tuple[str, MetadataSettings]:
        return service.api_key(db), app_settings.get(db, MetadataSettings)

    stored, config = await db_call(load)
    key = body.tmdb_api_key if body.tmdb_api_key and body.tmdb_api_key != MASK else stored
    try:
        await Tmdb(key, config.language, config.certification_country).configuration()
    except TmdbError as e:
        raise _tmdb_error(e) from e
    service.note_success()
    return {"ok": True, "key_type": key_type(key)}


@router.get("/metadata/imdb")
async def imdb_status(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    result = await imdb.status()
    task = next((t for t in scheduler.status() if t["name"] == service.IMDB_TASK), None)
    result["next_run"] = task["next_run"].isoformat() if task and task.get("next_run") else None
    result["last_run"] = task["last_execution"].isoformat() if task and task.get("last_execution") else None
    result["running"] = result["running"] or bool(task and task["running"])
    result["images"] = images.stats()
    return result


@router.get("/imageproxy/tmdb/{path:path}", include_in_schema=False)
async def tmdb_image(path: str, _: User = Depends(current_user)) -> Response:
    try:
        image = await images.get_image("/" + path)
    except images.ImageError as e:
        code = status.HTTP_400_BAD_REQUEST if str(e) == "Invalid image path" else status.HTTP_502_BAD_GATEWAY
        raise HTTPException(code, str(e)) from e
    return Response(
        image.content,
        media_type=image.content_type,
        headers={
            # the path names one version of one image, so the browser may keep it (Seerr sends TMDB's max-age)
            "Cache-Control": f"private, max-age={images.BROWSER_MAX_AGE}, immutable",
            "X-Cache-Key": image.cache_key,
            "X-Cache-Status": "MISS" if image.cache_miss else "HIT",
        },
    )
