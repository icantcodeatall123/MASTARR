"""Library > Watch Now (Mastarr's addition): shelves, the matchmaker and the roulette wheel. See `mastarr.watchnow`."""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import memo, watchnow
from mastarr.auth.deps import Principal, require_admin
from mastarr.db import get_db

router = APIRouter(prefix="/watchnow", tags=["watchnow"])


class WishesIn(BaseModel):
    moods: list[Literal["laugh", "feel", "thrill", "scared", "swoon", "think", "escape", "cozy", "learn"]] = Field(default_factory=list)
    minutes: int | None = Field(None, ge=30, le=600)
    eras: list[Literal["classic", "1970", "1980", "1990", "2000", "2010", "2020"]] = Field(default_factory=list)
    company: Literal["solo", "date", "friends", "family", "kids"] | None = None
    seen: Literal["new", "again", "any"] = "any"
    min_rating: float | None = Field(None, ge=0, le=10)


@router.get("")
def shelves(db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)) -> dict[str, Any]:
    return memo.cached(f"watchnow:{principal.user.id if principal.user else 0}", lambda: watchnow.shelves(db, principal.user), 120)


@router.post("/match")
def match(body: WishesIn, db: Session = Depends(get_db, scope="function"), principal: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return watchnow.match(db, principal.user, watchnow.Wishes(**body.model_dump()))


@router.get("/roulette")
def roulette(
    genre: str | None = Query(None, max_length=64),
    minutes: int | None = Query(None, ge=30, le=600),
    unwatched: bool = Query(True),
    db: Session = Depends(get_db, scope="function"),
    principal: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """"What should I watch?": the wheel's slots and where it stops."""
    return watchnow.roulette(db, principal.user, genre or None, minutes, unwatched)
