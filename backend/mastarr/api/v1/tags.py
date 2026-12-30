"""Tags. Validation copied from Radarr: src/Radarr.Api.V3/Tags/TagController.cs (^[a-z0-9-]+$, case-insensitive)."""

from __future__ import annotations

import regex
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import func
from sqlalchemy.orm import Session

from mastarr.api.v1.schemas import Message
from mastarr.auth.deps import Principal, current_principal, require_admin
from mastarr.db import get_db
from mastarr.models import Tag

router = APIRouter(prefix="/tags", tags=["tags"])

_LABEL = regex.compile(r"^[a-z0-9-]+$", regex.IGNORECASE)


class TagIn(BaseModel):
    label: str = Field(min_length=1, max_length=128)

    @field_validator("label")
    @classmethod
    def _valid_label(cls, v: str) -> str:
        v = v.strip()
        if not _LABEL.match(v):
            raise ValueError("Allowed characters a-z, 0-9 and -")
        # Radarr's TagService stores labels lowercased.
        return v.lower()


class TagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    label: str


@router.get("", response_model=list[TagOut])
def list_tags(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(current_principal)) -> list[Tag]:
    return db.query(Tag).order_by(Tag.label).all()


def _ensure_unique(db: Session, label: str, exclude_id: int | None = None) -> None:
    q = db.query(Tag).filter(func.lower(Tag.label) == label)
    if exclude_id is not None:
        q = q.filter(Tag.id != exclude_id)
    if q.first() is not None:
        raise HTTPException(status.HTTP_409_CONFLICT, "A tag with that label already exists")


@router.post("", response_model=TagOut, status_code=status.HTTP_201_CREATED)
def create_tag(body: TagIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Tag:
    _ensure_unique(db, body.label)
    tag = Tag(label=body.label)
    db.add(tag)
    db.flush()
    return tag


@router.put("/{tag_id}", response_model=TagOut)
def update_tag(tag_id: int, body: TagIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Tag:
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
    _ensure_unique(db, body.label, exclude_id=tag_id)
    tag.label = body.label
    return tag


@router.delete("/{tag_id}", response_model=Message)
def delete_tag(tag_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Message:
    tag = db.get(Tag, tag_id)
    if tag is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Tag not found")
    # TODO(ref): Radarr refuses to delete tags in use (TagDetails); add once movies/series carry tags.
    db.delete(tag)
    return Message(message="Tag deleted")
