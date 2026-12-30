"""Server Stats (Mastarr's addition, after Tautulli): Now Playing, Overview, Users, History, and Plex's images."""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from mastarr import memo
from mastarr.auth.deps import Principal, require_admin
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.indexers.base import db_call
from mastarr.models import SeriesMetadataRow, SeriesRow
from mastarr.parser.common import net_regex
from mastarr.plex import service as plex_service
from mastarr.plex.server import PlexServerError
from mastarr.serverstats import activity, extras, history, stats
from mastarr.serverstats.links import Links

router = APIRouter(prefix="/serverstats", tags=["serverstats"])

# Library images only (posters, art, album covers): the token never leaves Mastarr, and nothing else can be fetched.
_IMAGE_PATH = net_regex(r"^/library/(?:metadata|music|parts)/[\w./:-]+$")


def _summary(sessions: list[dict[str, Any]]) -> dict[str, Any]:
    bandwidth = [(s["player"]["location"], s["bandwidth"] or 0) for s in sessions]
    return {
        "streams": len(sessions),
        "direct_plays": sum(1 for s in sessions if s["decision"] == "direct play"),
        "direct_streams": sum(1 for s in sessions if s["decision"] == "copy"),
        "transcodes": sum(1 for s in sessions if s["decision"] == "transcode"),
        "bandwidth": sum(b for _, b in bandwidth),  # kbps
        "lan_bandwidth": sum(b for loc, b in bandwidth if loc == "lan"),
        "wan_bandwidth": sum(b for loc, b in bandwidth if loc != "lan"),
    }


@router.get("/activity")
async def now_playing(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """What's playing on Plex now (also records the streams that just stopped)."""
    try:
        sessions = await activity.recent()
    except plex_service.PlexNotConfigured as e:
        return {"configured": False, "error": str(e), "sessions": [], "summary": _summary([])}
    except PlexServerError as e:
        return {"configured": True, "error": str(e), "sessions": [], "summary": _summary([])}
    binges = await db_call(extras.binges, sessions)
    links = await db_call(Links)
    for s in sessions:  # "Are you still watching?" from the sixth episode of a sitting
        s["binge"] = binges.get(s["session_key"])
        s["link"] = links.play(s["media_type"], s["title"], s["grandparent_title"], s["rating_key"], s.get("grandparent_rating_key"))
    return {"configured": True, "error": None, "sessions": sessions, "summary": _summary(sessions)}


class StopIn(BaseModel):
    message: str = Field("", max_length=200)


@router.post("/activity/{session_id}/stop", status_code=status.HTTP_204_NO_CONTENT)
async def stop_stream(session_id: str, body: StopIn, _: Principal = Depends(require_admin)) -> Response:
    """terminate_session: stop a Plex stream, with a message for the viewer."""
    try:
        server = await db_call(plex_service.server_for)
        await server.terminate(session_id, body.message.strip() or "The server owner has ended the stream.")
    except plex_service.PlexNotConfigured as e:
        raise HTTPException(status.HTTP_409_CONFLICT, str(e)) from e
    except PlexServerError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(e)) from e
    return Response(status_code=status.HTTP_204_NO_CONTENT)


class NicknameIn(BaseModel):
    name: str | None = Field(None, max_length=64)


@router.put("/accounts/{account_id}/name")
def rename_account(account_id: int, body: NicknameIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Show a Plex account under a name of your choosing everywhere (blank: back to its Plex name)."""
    history.set_nickname(db, account_id, body.name)
    memo.forget(*memo.PLAYS)
    info = history.lookup(db, history.ACCOUNTS_KEY).get(str(account_id)) or {}
    return {"id": account_id, "name": history.nicknames(db).get(str(account_id)) or info.get("plex_name") or "", "plex_name": info.get("plex_name") or ""}


Days = Query(30, ge=0, le=3650, description="The period in days; 0 = all time.")


@router.get("/overview")
def overview(days: int = Days, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return stats.overview(db, days)


@router.get("/users")
def users(days: int = Days, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return stats.users(db, days)


@router.get("/history")
def play_history(
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    user: int | None = Query(None),
    category: Literal["movies", "tv", "music", "other"] | None = Query(None),
    search: str | None = Query(None, max_length=200),
    stream: Literal["direct play", "copy", "transcode"] | None = Query(None, description="How it streamed (plays Mastarr recorded the stream of)."),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    return stats.history(db, page, page_size, user, category, search, stream)


@router.get("/wrapped")
def wrapped(year: int | None = Query(None, ge=1990, le=2200), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Mastarr Wrapped: the server's year in numbers and each Plex user's (default: the latest year with plays)."""
    if year is None:
        year = next(iter(extras.wrapped_years(db)), datetime.now().year)
    return memo.cached(f"wrapped:{year}", lambda: extras.wrapped(db, year), 600, library=False)


@router.get("/superlatives")
def superlatives(days: int = Days, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return memo.cached(f"superlatives:{days}", lambda: extras.superlatives(db, days), 300, library=False)


@router.get("/gave-up")
def gave_up(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return memo.cached("gave_up", lambda: extras.gave_up(db), 300, library=False)


@router.get("/quality-snob")
def quality_snob(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return extras.quality_snob(db)


@router.get("/asked-for-it")
def asked_for_it(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return extras.asked_for_it(db)


@router.get("/library-clock")
def library_clock(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return extras.library_clock(db)


@router.get("/rewatches/{series_id}")
def rewatches(series_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Who has been through a library series more than once."""
    row = db.query(SeriesMetadataRow.title).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id == series_id).first()
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Series not found")
    return extras.rewatches(db, row[0])


@router.get("/status")
def import_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return stats.status(db)


@router.post("/import")
def import_now(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Import new plays from Plex's watch history now."""
    return commands.push(history.COMMAND).to_dict()


@router.get("/image")
async def image(
    path: str = Query(..., max_length=512),
    width: int = Query(150, ge=16, le=1000),
    height: int = Query(225, ge=16, le=1500),
    _: Principal = Depends(require_admin),
) -> Response:
    """A Plex library image, resized by Plex (the browser caches it for a day; the path carries a version)."""
    if not _IMAGE_PATH.match(path):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not a Plex library image")
    try:
        server = await db_call(plex_service.server_for)
        content, content_type = await server.image(path, width, height)
    except (plex_service.PlexNotConfigured, PlexServerError) as e:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(e)) from e
    return Response(content, media_type=content_type, headers={"Cache-Control": "private, max-age=86400"})
