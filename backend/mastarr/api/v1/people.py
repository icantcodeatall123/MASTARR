"""People and studios (mastarr.people): search, their pages for everyone, and monitoring them for admins."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import people
from mastarr.auth.deps import Principal, current_principal, require_admin
from mastarr.auth.permissions import Permission, has_permission
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError

router = APIRouter(prefix="/people", tags=["people"])

Kind = Literal["person", "company"]


def _tmdb_error(e: TmdbError) -> HTTPException:
    if isinstance(e, TmdbNotFoundError):
        return HTTPException(status.HTTP_404_NOT_FOUND, "Not found on TMDB")
    return HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}")


@router.get("/search")
async def search(term: str = Query(..., min_length=1, max_length=200), _: Principal = Depends(current_principal)) -> dict[str, list[dict[str, Any]]]:
    """People and studios by name, or a person by IMDb id."""
    try:
        return await people.search(term)
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.get("")
def monitored(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return people.monitored(db)


@router.get("/{kind}/{tmdb_id}")
async def page(kind: Kind, tmdb_id: int, principal: Principal = Depends(current_principal)) -> dict[str, Any]:
    """A person's filmography or a studio's films, with how monitoring is set up (admins)."""
    admin = has_permission(Permission.ADMIN, principal.permissions)
    try:
        return await (people.person_page(tmdb_id, admin) if kind == "person" else people.company_page(tmdb_id, admin))
    except TmdbError as e:
        raise _tmdb_error(e) from e


class MonitorIn(BaseModel):
    name: str = Field("", max_length=512)
    image_path: str | None = Field(None, max_length=256)
    monitored: bool = True
    departments: list[str] = Field(default_factory=list, max_length=20)
    movies: bool = True
    series: bool = False
    movie_quality_profile_id: int | None = None
    movie_root_folder_path: str = Field("", max_length=1024)
    minimum_availability: str = "released"
    tv_quality_profile_id: int | None = None
    tv_root_folder_path: str = Field("", max_length=1024)
    search_on_add: bool = True
    tags: list[int] = Field(default_factory=list)
    min_year: int | None = None
    min_rating: float | None = None
    appearances: bool = False
    excluded: list[str] | None = None
    add_now: bool = True  # add what's out straight away


@router.put("/{kind}/{tmdb_id}")
def save(kind: Kind, tmdb_id: int, body: MonitorIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any] | None:
    try:
        row = people.save(db, kind, tmdb_id, body.model_dump(exclude={"add_now"}))
    except people.PeopleValidationError as e:
        raise HTTPException(422, e.errors) from e
    resource = people.resource(row)
    db.commit()
    if (row.monitored and body.add_now) or (not row.monitored and row.notified_titles is None):
        # monitored: add what's out now; followed only: note what's out now, so only what comes out later is news
        commands.push(people.TASK, {"ids": [row.id]}, trigger="manual")
    return resource


@router.delete("/{kind}/{tmdb_id}", status_code=204)
def delete(kind: Kind, tmdb_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> None:
    people.delete(db, kind, tmdb_id)


class PreviewIn(BaseModel):
    departments: list[str] = Field(default_factory=list, max_length=20)
    movies: bool = True
    series: bool = False
    min_year: int | None = None
    min_rating: float | None = None
    appearances: bool = False


@router.post("/{kind}/{tmdb_id}/preview")
async def preview(kind: Kind, tmdb_id: int, body: PreviewIn, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What monitoring with these options would add now."""
    options = people.Options(departments=body.departments if kind == "person" else ["Production"], movies=body.movies, series=body.series, min_year=body.min_year, min_rating=body.min_rating, appearances=body.appearances)
    try:
        return await people.preview(kind, tmdb_id, options)
    except TmdbError as e:
        raise _tmdb_error(e) from e


@router.post("/sync", status_code=202)
async def sync(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    command = commands.push(people.TASK, {}, trigger="manual")
    return {"id": command.id}

