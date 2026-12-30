"""Movie collections (Mastarr's addition): the Collections page, one collection's movies, and monitoring one (Radarr's
CollectionController.UpdateCollection)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.metadata import collections
from mastarr.metadata.tmdb import TmdbError
from mastarr.movies import collections as monitoring
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

router = APIRouter(prefix="/collections", tags=["collections"])


class CollectionIn(BaseModel):
    title: str = Field("", max_length=512)
    monitored: bool
    quality_profile_id: int | None = None
    root_folder_path: str = ""
    minimum_availability: str = "released"
    search_on_add: bool = True
    tags: list[int] = Field(default_factory=list)
    # the collection's movies monitoring leaves out (you removed them, or unticked them); None keeps the list
    excluded: list[int] | None = None


@router.get("")
async def list_collections(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return await collections.overview()


@router.get("/{collection_id}")
async def get_collection(collection_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    try:
        value = await collections.detail(collection_id)
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e
    if value is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Collection not found")
    return value


@router.put("/{collection_id}")
def update_collection(collection_id: int, body: CollectionIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Monitor a collection (and set what its movies are added with), or stop. Monitoring adds the movies it's missing
    straight away, in the background."""
    try:
        row = monitoring.save(db, collection_id, **body.model_dump())
    except monitoring.CollectionValidationError as e:
        raise HTTPException(422, e.errors) from e
    out = monitoring.resource(row)
    db.commit()  # before the sync reads it
    if row.monitored:
        commands.push(monitoring.TASK, {"collection_ids": [collection_id]})
    return out  # type: ignore[return-value]
