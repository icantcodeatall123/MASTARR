"""Library > Posters (mastarr.posters): the library's images and their state, a title's images, picking or uploading
artwork, the style preview, runs (make, reset, back up, restore), fonts and overlays."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.models import PosterAssetRow
from mastarr.parser.movie.parser import normalize_title
from mastarr.plex.server import PlexServerError
from mastarr.posters import compose, fonts, service, sources
from mastarr.settings.sections import PosterStyle

router = APIRouter(prefix="/posters", tags=["posters"])

MediaType = Literal["movie", "tv"]
Kind = Literal["poster", "background", "season", "titlecard", "collection"]
MAX_UPLOAD = 40 * 1024 * 1024


@router.get("")
def overview(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return service.overview(db)


@router.get("/titles")
def titles(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Every library title Plex has, with its poster and background and how many season posters and title cards."""
    rows: dict[tuple[str, int], dict[str, Any]] = {}
    for r in db.query(PosterAssetRow).filter(PosterAssetRow.media_type != "collection"):
        entry = rows.setdefault((r.media_type, r.title_id), {"seasons": 0, "titlecards": 0, "errors": 0})
        if r.kind in ("poster", "background"):
            entry[r.kind] = service.resource(r)
        elif r.file_hash:
            entry["seasons" if r.kind == "season" else "titlecards"] += 1
        if r.error:
            entry["errors"] += 1
    out = []
    for t in service.library_titles(db):
        entry = rows.get((t.media_type, t.id), {})
        out.append(
            {
                "media_type": t.media_type,
                "id": t.id,
                "title": t.name,
                "sort_title": normalize_title(t.name),
                "year": t.year,
                "poster_path": t.poster_path,
                "in_plex": bool(t.rating_key),
                "poster": entry.get("poster"),
                "background": entry.get("background"),
                "seasons": entry.get("seasons", 0),
                "titlecards": entry.get("titlecards", 0),
                "errors": entry.get("errors", 0),
            }
        )
    return out


@router.get("/collections")
def collection_assets(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return [service.resource(r) for r in db.query(PosterAssetRow).filter_by(media_type="collection").order_by(PosterAssetRow.name)]


@router.get("/title/{media_type}/{title_id}")
def title_assets(media_type: MediaType, title_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return service.title_assets(db, media_type, title_id)


@router.get("/title/{media_type}/{title_id}/candidates")
async def candidates(media_type: MediaType, title_id: int, kind: Kind = "poster", season: int | None = None, episode: int | None = None, _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return await service.title_candidates(media_type, title_id, kind, season, episode)


class ArtIn(BaseModel):
    kind: Kind = "poster"
    url: str
    season: int | None = None
    episode: int | None = None
    styled: bool = True


def _bad(e: Exception) -> HTTPException:
    if isinstance(e, LookupError):
        return HTTPException(status.HTTP_404_NOT_FOUND, str(e))
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(e))


@router.post("/title/{media_type}/{title_id}/art")
async def choose_art(media_type: MediaType, title_id: int, body: ArtIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Make the image from a candidate (or any image URL) and keep it."""
    if not body.url.startswith(("https://", "http://")):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That isn't an image address")
    try:
        return await service.use_art(media_type, title_id, body.kind, url=body.url, season=body.season, episode=body.episode, styled=body.styled)
    except (LookupError, ValueError, sources.SourceError) as e:
        raise _bad(e) from e


@router.post("/title/{media_type}/{title_id}/upload")
async def upload_art(
    media_type: MediaType,
    title_id: int,
    request: Request,
    kind: Kind = "poster",
    season: int | None = None,
    episode: int | None = None,
    styled: bool = True,
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Your own image (the request body) as the title's image: styled like the rest, or used as it is."""
    data = await request.body()
    if not data:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose an image")
    if len(data) > MAX_UPLOAD:
        raise HTTPException(status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "Images up to 40 MB")
    try:
        return await service.use_art(media_type, title_id, kind, data=data, season=season, episode=episode, styled=styled)
    except (LookupError, ValueError) as e:
        raise _bad(e) from e


class RemakeIn(BaseModel):
    kinds: list[Kind] | None = None


@router.post("/title/{media_type}/{title_id}/remake")
async def remake(media_type: MediaType, title_id: int, body: RemakeIn | None = None, _: Principal = Depends(require_admin)) -> dict[str, str]:
    try:
        return {"message": await service.remake(media_type, title_id, list(body.kinds) if body and body.kinds else None)}
    except LookupError as e:
        raise _bad(e) from e


@router.post("/title/{media_type}/{title_id}/plex")
async def plex_own(media_type: MediaType, title_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Put the title back on Plex's own artwork now, and say whether it took."""
    try:
        return await service.reset_title(media_type, title_id)
    except LookupError as e:
        raise _bad(e) from e
    except PlexServerError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e


@router.get("/image/{asset_id}")
def image(asset_id: int, w: int | None = Query(None, ge=50, le=2000), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> FileResponse:
    """A made image, or (`w`) a small copy of it for grids."""
    path = service.asset_file(db, asset_id, w)
    if path is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such image")
    # the URL carries the image's version (?v=), so it can be cached for good
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=31536000, immutable"})


@router.get("/plex/{asset_id}")
async def plex_image(asset_id: int, w: int = Query(400, ge=50, le=1000), _: Principal = Depends(require_admin)) -> Response:
    """What Plex shows for an image Mastarr made but Plex shows its own artwork instead of."""
    try:
        content, content_type = await service.plex_image(asset_id, w)
    except (LookupError, PlexServerError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return Response(content, media_type=content_type, headers={"Cache-Control": "private, max-age=300"})


class PreviewIn(BaseModel):
    kind: Kind = "poster"
    style: PosterStyle
    media_type: MediaType | None = None
    title_id: int | None = None


@router.post("/preview")
async def preview(body: PreviewIn, _: Principal = Depends(require_admin)) -> Response:
    """How the (unsaved) style looks, on a library title's artwork or a test pattern."""
    data = await service.preview(body.style, body.kind, body.media_type, body.title_id)
    return Response(data, media_type="image/jpeg", headers={"Cache-Control": "no-store"})


class RunIn(BaseModel):
    titles: list[tuple[MediaType, int]] | None = None
    kinds: list[Kind] | None = None
    force: bool = False


@router.post("/run")
def run(body: RunIn | None = Body(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    body = body or RunIn()
    if not service.config(db).enabled:
        raise HTTPException(status.HTTP_409_CONFLICT, "Poster mode is off")
    command = commands.push(service.COMMAND, {"titles": [list(t) for t in body.titles or []], "kinds": list(body.kinds or []), "force": body.force})
    return {"id": command.id}


class TitlesIn(BaseModel):
    titles: list[tuple[MediaType, int]] | None = None


@router.post("/reset")
def reset(body: TitlesIn | None = Body(None), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    command = commands.push(service.RESET_COMMAND, {"titles": [list(t) for t in (body.titles if body else None) or []]})
    return {"id": command.id}


@router.post("/backup")
def backup(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"id": commands.push(service.BACKUP_COMMAND, {}).id}


@router.post("/restore")
def restore(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return {"id": commands.push(service.RESTORE_COMMAND, {}).id}


class ImportIn(BaseModel):
    path: str
    styled: bool = False


@router.post("/import")
def import_folder(body: ImportIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Ready-made images from a folder on the server, matched to library titles by their names."""
    if not body.path.strip() or not Path(body.path).is_dir():
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "That folder isn't there")
    return {"id": commands.push(service.IMPORT_COMMAND, {"path": body.path, "styled": body.styled}).id}


@router.get("/fonts")
def font_list(_: Principal = Depends(require_admin)) -> list[str]:
    return fonts.available()


@router.post("/fonts")
async def font_upload(request: Request, name: str = Query(..., min_length=1), _: Principal = Depends(require_admin)) -> dict[str, str]:
    data = await request.body()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a font file")
    try:
        return {"name": fonts.add(name, data)}
    except ValueError as e:
        raise _bad(e) from e


@router.get("/overlays")
def overlay_list(_: Principal = Depends(require_admin)) -> list[str]:
    return compose.overlay_files()


@router.post("/overlays")
async def overlay_upload(request: Request, name: str = Query(..., min_length=1), _: Principal = Depends(require_admin)) -> dict[str, str]:
    data = await request.body()
    if not data or len(data) > MAX_UPLOAD:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Choose a PNG")
    try:
        return {"name": compose.add_overlay(name, data)}
    except ValueError as e:
        raise _bad(e) from e
