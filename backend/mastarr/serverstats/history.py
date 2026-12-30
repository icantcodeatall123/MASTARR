"""Server Stats' play history: Plex's own (/status/sessions/history/all), imported so the stats cover every account and
every kind of media from the start, plus the server's accounts and devices to name them. Mastarr's addition: Tautulli
only knows the plays it watched happen.

Each import reads newest first until a page has nothing new. Plex's history doesn't say how long a play was, so each
new play takes its item's length from the library (gone items stay unknown); watch time is that length. Nor how it
streamed: each play is matched with the streams Mastarr recorded (`match_streams`), for direct play or transcode.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, insert, or_
from sqlalchemy.orm import Session

from mastarr import memo
from mastarr import settings as app_settings
from mastarr.indexers.base import db_call
from mastarr.models import PlexPlayRow, PlexStreamRow, Setting, User
from mastarr.plex import service as plex_service
from mastarr.realtime import broker

log = logging.getLogger(__name__)

COMMAND = "import_plex_history"
PAGE = 500
METADATA_BATCH = 40  # items per /library/metadata/1,2,3 call
INSERT_BATCH = 1000
ACCOUNTS_KEY = "plex_accounts"  # settings rows (not sections): id -> name and avatar, id -> device
NICKNAMES_KEY = "plex_nicknames"  # id -> the name you gave someone (Server Stats > Users), shown instead of Plex's
DEVICES_KEY = "plex_devices"
SECTIONS_KEY = "plex_sections"
STREAM_SLACK = timedelta(minutes=5)  # Plex marks a play watched while it still streams; the recorder sees a stop a poll late
STREAM_WINDOW = timedelta(days=30)  # a stream counts for a play at most this long before it was marked watched
STREAMS_SETTLE = timedelta(days=2)  # plays older than this keep the stream they were matched with
# which stream stands for a play watched in several: the one that changed the most
STREAM_RANK = {"direct play": 0, "copy": 1, "transcode": 2}


def _history_id(item: dict[str, Any]) -> int:
    key = str(item.get("historyKey") or "")
    tail = key.rstrip("/").rsplit("/", 1)[-1]
    return int(tail) if tail.isdigit() else 0


def _int(value: Any) -> int | None:
    try:
        return int(value) if value is not None and value != "" else None
    except (TypeError, ValueError):
        return None


def _row(item: dict[str, Any]) -> dict[str, Any]:
    media_type = str(item.get("type") or "")
    if media_type == "episode":
        thumb = item.get("grandparentThumb") or item.get("thumb")
    elif media_type == "track":
        thumb = item.get("parentThumb") or item.get("grandparentThumb") or item.get("thumb")
    else:
        thumb = item.get("thumb")
    return {
        "id": _history_id(item),
        "viewed_at": datetime.fromtimestamp(int(item.get("viewedAt") or 0), UTC),
        "account_id": _int(item.get("accountID")) or 0,
        "device_id": _int(item.get("deviceID")),
        "media_type": media_type,
        "rating_key": str(item["ratingKey"]) if item.get("ratingKey") else None,
        "title": item.get("title") or "",
        "grandparent_title": item.get("grandparentTitle"),
        "parent_title": item.get("parentTitle"),
        "season": _int(item.get("parentIndex")) if media_type == "episode" else None,
        "episode": _int(item.get("index")) if media_type == "episode" else None,
        "library_section_id": _int(item.get("librarySectionID")),
        "thumb": thumb,
        "duration": None,
    }


def _save_lookup(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(Setting, key)
    if row is None:
        db.add(Setting(key=key, value=value))
    elif row.value != value:
        row.value = value


def lookup(db: Session, key: str) -> dict[str, Any]:
    """A stored lookup; the accounts' come with the names you gave them (`plex_name` keeps Plex's)."""
    row = db.get(Setting, key)
    value = dict(row.value) if row is not None else {}
    if key == ACCOUNTS_KEY:
        names = nicknames(db)
        value = {i: {**info, "plex_name": info.get("name") or "", "name": names.get(i) or info.get("name") or ""} for i, info in value.items()}
    return value


def users_by_account(db: Session) -> dict[str, User]:
    """The Mastarr users behind Plex accounts: by their Plex id, and account 1 (Plex's history calls the server's owner
    that) for the linked admin."""
    from mastarr.settings.sections import PlexSettings

    out = {str(u.plex_id): u for u in db.query(User).filter(User.plex_id.is_not(None))}
    owner_id = app_settings.get(db, PlexSettings).owner_user_id
    owner = db.get(User, owner_id) if owner_id else None
    if owner is not None:
        out["1"] = owner
    return out


def nicknames(db: Session) -> dict[str, str]:
    """The names you gave Plex accounts, by account id (as text): a Mastarr user's name from Settings > Users first,
    then one given in Server Stats to someone who isn't a user."""
    row = db.get(Setting, NICKNAMES_KEY)
    names = dict(row.value) if row is not None else {}
    for account, user in users_by_account(db).items():
        if user.display_name and user.display_name.strip():
            names[account] = user.display_name.strip()
    return names


def set_nickname(db: Session, account_id: int, name: str | None) -> None:
    """Show a Plex account under another name everywhere in Mastarr; blank goes back to Plex's. For a Mastarr user it's
    their name in Settings > Users, so the two never disagree."""
    row = db.get(Setting, NICKNAMES_KEY)
    names = dict(row.value) if row is not None else {}
    value = name.strip() if name and name.strip() else None
    user = users_by_account(db).get(str(account_id))
    if user is not None:
        user.display_name = value
        names.pop(str(account_id), None)
    elif value:
        names[str(account_id)] = value
    else:
        names.pop(str(account_id), None)
    _save_lookup(db, NICKNAMES_KEY, names)


async def import_history(_body: dict[str, Any] | None = None) -> str:
    """Read Plex's history down to the newest play already here; name the accounts, devices and libraries."""
    server = await db_call(plex_service.server_for)
    newest = await db_call(lambda db: db.query(func.max(PlexPlayRow.id)).scalar() or 0)
    rows: dict[int, dict[str, Any]] = {}
    offset = 0
    while True:
        total, items = await server.history(offset, PAGE)
        fresh = [i for i in items if _history_id(i) > newest]
        for item in fresh:
            row = _row(item)
            if row["id"]:
                rows[row["id"]] = row
        offset += len(items)
        if not items or not fresh or offset >= total:
            break

    keys = sorted({r["rating_key"] for r in rows.values() if r["rating_key"]})
    durations: dict[str, int] = {}
    for start in range(0, len(keys), METADATA_BATCH):
        try:
            for meta in await server.metadata_many(keys[start : start + METADATA_BATCH]):
                if meta.get("duration"):
                    durations[str(meta.get("ratingKey"))] = int(meta["duration"])
        except Exception as e:  # noqa: BLE001 - an item gone from the library: its length stays unknown
            log.debug("Plex metadata for history: %s", e)
    for row in rows.values():
        row["duration"] = durations.get(row["rating_key"] or "")

    accounts = {str(a.get("id")): {"name": a.get("name") or "", "thumb": a.get("thumb")} for a in await server.accounts() if a.get("id") is not None}
    devices = {str(d.get("id")): {"name": d.get("name") or "", "platform": d.get("platform") or "", "product": d.get("product") or ""} for d in await server.devices() if d.get("id") is not None}
    sections = {s.id: {"name": s.title, "type": s.type} for s in await server.sections()}

    def save(db: Session) -> None:
        batch = list(rows.values())
        for start in range(0, len(batch), INSERT_BATCH):
            db.execute(insert(PlexPlayRow), batch[start : start + INSERT_BATCH])
        _save_lookup(db, ACCOUNTS_KEY, accounts)
        _save_lookup(db, DEVICES_KEY, devices)
        _save_lookup(db, SECTIONS_KEY, sections)
        match_streams(db)

    await db_call(save)
    if rows:
        memo.forget(*memo.PLAYS)
        broker.publish("serverstats.updated", {"new_plays": len(rows)}, audience="admin")
    return f"{len(rows)} new play{'s' if len(rows) != 1 else ''}"


async def import_task() -> None:
    """The scheduled import (Settings > Schedules: Import Plex watch history)."""
    try:
        await import_history()
    except plex_service.PlexNotConfigured:
        return
    except Exception as e:  # noqa: BLE001 - Plex down: the next import picks up from the same place
        log.warning("Couldn't import Plex watch history: %s", e)


def match_streams(db: Session) -> None:
    """Each play's stream (`stream_id`) from the streams Mastarr recorded: the ones of the same item by the same account
    that started after its play of it before and by the time this one was marked watched, or still played then (give or
    take a poll); the one that changed the most stands for the play (a transcode, then a direct stream, then a direct
    play). 0 when none was recorded; plays from before the first recorded stream stay None (not known). Recent plays are
    matched again, since the stream that finished one can be recorded after it's imported."""
    first = db.query(func.min(PlexStreamRow.started)).scalar()
    if first is None:
        return
    settled = datetime.now(UTC) - STREAMS_SETTLE
    plays = db.query(PlexPlayRow).filter(PlexPlayRow.viewed_at >= first, or_(PlexPlayRow.stream_id.is_(None), PlexPlayRow.viewed_at >= settled)).all()
    if not plays:
        return
    since = min(p.viewed_at for p in plays) - STREAM_WINDOW
    items = {(p.account_id, p.rating_key) for p in plays if p.rating_key}
    keys = {key for _, key in items}
    # every play of those items since then, the ones already matched too: a stream goes to the first one after it
    plays_of: dict[tuple[int, str | None], list[PlexPlayRow]] = defaultdict(list)
    for play in db.query(PlexPlayRow).filter(PlexPlayRow.viewed_at >= since, PlexPlayRow.rating_key.in_(keys)).order_by(PlexPlayRow.viewed_at):
        plays_of[(play.account_id, play.rating_key)].append(play)
    chosen: dict[int, PlexStreamRow] = {}
    for stream in db.query(PlexStreamRow).filter(PlexStreamRow.started >= since, PlexStreamRow.rating_key.in_(keys)):
        if (stream.account_id, stream.rating_key) not in items:
            continue
        after = [p for p in plays_of[(stream.account_id, stream.rating_key)] if p.viewed_at + STREAM_SLACK >= stream.started]
        if not after or after[0].viewed_at - stream.started > STREAM_WINDOW:
            continue
        # the first play after it started, and any other Plex marked while it still played (Plex can log one twice)
        for owner in [after[0], *(p for p in after[1:] if p.viewed_at <= stream.stopped + STREAM_SLACK)]:
            best = chosen.get(owner.id)
            if best is None or (STREAM_RANK.get(stream.decision, 0), stream.started) > (STREAM_RANK.get(best.decision, 0), best.started):
                chosen[owner.id] = stream
    for play in plays:
        play.stream_id = chosen[play.id].id if play.id in chosen else 0
