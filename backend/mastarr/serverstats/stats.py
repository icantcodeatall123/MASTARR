"""Server Stats > Overview, Users and History: what Tautulli's datafactory (home stats: top movies, shows, music, users,
platforms, libraries) and graphs (plays per day or month, by weekday and hour, by stream type) show, read from Plex's
history (plex_plays) and the streams Mastarr recorded (plex_streams). Days, weekdays and hours are the server's local
time, as Tautulli's.

Watch time is the played items' lengths (Plex's history doesn't record how long a play was).
TODO(ref): Tautulli's "most popular" (by distinct users), "last watched" and "most concurrent" cards aren't ported.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.models import PlexPlayRow, PlexStreamRow, User
from mastarr.serverstats.activity import CATEGORIES
from mastarr.serverstats.history import ACCOUNTS_KEY, DEVICES_KEY, SECTIONS_KEY, lookup
from mastarr.serverstats.links import Links
from mastarr.settings.sections import PlexSettings

TOP = 10
DAILY_UP_TO = 90  # periods up to this many days chart by day, longer ones by month

CATEGORY = case(
    (PlexPlayRow.media_type == "movie", "movies"),
    (PlexPlayRow.media_type == "episode", "tv"),
    (PlexPlayRow.media_type == "track", "music"),
    else_="other",
)
_MEDIA_TYPES = {"movies": ["movie"], "tv": ["episode"], "music": ["track"]}
CATEGORY_OF = {"movie": "movies", "episode": "tv", "track": "music"}


def _since(days: int) -> datetime | None:
    return datetime.now(UTC) - timedelta(days=days) if days > 0 else None


def _plays(db: Session, days: int) -> Any:
    query = db.query(PlexPlayRow)
    since = _since(days)
    return query.filter(PlexPlayRow.viewed_at >= since) if since else query


def _local(column: Any, fmt: str) -> Any:
    return func.strftime(fmt, column, "localtime")


def _names(db: Session) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    return lookup(db, ACCOUNTS_KEY), lookup(db, DEVICES_KEY), lookup(db, SECTIONS_KEY)


def _user(accounts: dict[str, Any], account_id: int, fallback: str = "") -> dict[str, Any]:
    info = accounts.get(str(account_id)) or {}
    return {"id": account_id, "name": info.get("name") or fallback or f"User {account_id}", "plex_name": info.get("plex_name") or fallback, "thumb": info.get("thumb")}


def _timeline(db: Session, days: int) -> dict[str, Any]:
    """get_total_plays_per_day (or per month for long periods), split by category, every day or month shown."""
    monthly = days == 0 or days > DAILY_UP_TO
    bucket = _local(PlexPlayRow.viewed_at, "%Y-%m" if monthly else "%Y-%m-%d")
    counts: dict[str, dict[str, int]] = {}
    for key, cat, plays in _plays(db, days).with_entities(bucket, CATEGORY, func.count()).group_by(bucket, CATEGORY):
        counts.setdefault(key, {})[cat] = plays
    today = date.today()
    if monthly:
        first = min(counts) if counts else today.strftime("%Y-%m")
        if days:
            first = max(first, (today - timedelta(days=days)).strftime("%Y-%m"))
        keys, (year, month) = [], map(int, first.split("-"))
        while f"{year:04d}-{month:02d}" <= today.strftime("%Y-%m"):
            keys.append(f"{year:04d}-{month:02d}")
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    else:
        keys = [(today - timedelta(days=n)).isoformat() for n in range(days - 1, -1, -1)]
    return {"unit": "month" if monthly else "day", "buckets": [{"key": k, **{c: counts.get(k, {}).get(c, 0) for c in CATEGORIES}} for k in keys]}


def _top(db: Session, days: int, media_types: list[str] | None, group: Any, links: Links | None = None) -> list[dict[str, Any]]:
    """Most played (get_home_stats' top_movies, top_tv, top_music): plays, distinct users and watch time per title,
    show or artist. `media_types` None: everything that isn't a movie, episode or track. `links`: movies and shows get
    their page (Mastarr)."""
    query = _plays(db, days)
    if media_types is None:
        query = query.filter(PlexPlayRow.media_type.notin_(["movie", "episode", "track"]))
    else:
        query = query.filter(PlexPlayRow.media_type.in_(media_types))
    rows = (
        query.with_entities(
            group, func.count(), func.count(func.distinct(PlexPlayRow.account_id)), func.sum(PlexPlayRow.duration), func.max(PlexPlayRow.thumb), func.max(PlexPlayRow.viewed_at), func.max(PlexPlayRow.rating_key)
        )
        .filter(group.is_not(None))
        .group_by(group)
        .order_by(func.count().desc(), func.max(PlexPlayRow.viewed_at).desc())
        .limit(TOP)
    )
    def link(title: str, rating_key: str | None) -> dict[str, Any] | None:
        if links is None or media_types is None:
            return None
        return links.movie(title, rating_key) if media_types == ["movie"] else links.show(title) if media_types == ["episode"] else None

    return [{"title": title, "plays": plays, "users": users, "watch_ms": ms or 0, "thumb": thumb, "last_played": last, "link": link(title, key)} for title, plays, users, ms, thumb, last, key in rows]


def overview(db: Session, days: int) -> dict[str, Any]:
    accounts, devices, sections = _names(db)
    totals = {c: {"plays": 0, "watch_ms": 0} for c in CATEGORIES}
    for cat, plays, ms in _plays(db, days).with_entities(CATEGORY, func.count(), func.sum(PlexPlayRow.duration)).group_by(CATEGORY):
        totals[cat] = {"plays": plays, "watch_ms": ms or 0}
    streams = db.query(PlexStreamRow)
    since = _since(days)
    if since:
        streams = streams.filter(PlexStreamRow.started >= since)
    live = streams.filter(PlexStreamRow.live.is_(True)).with_entities(func.count(), func.sum(PlexStreamRow.duration)).one()
    totals["live"] = {"plays": live[0] or 0, "watch_ms": live[1] or 0}

    weekday = [0] * 7
    for day, plays in _plays(db, days).with_entities(_local(PlexPlayRow.viewed_at, "%w"), func.count()).group_by(_local(PlexPlayRow.viewed_at, "%w")):
        weekday[int(day)] = plays
    hours = [0] * 24
    for hour, plays in _plays(db, days).with_entities(_local(PlexPlayRow.viewed_at, "%H"), func.count()).group_by(_local(PlexPlayRow.viewed_at, "%H")):
        hours[int(hour)] = plays

    users = [
        {**_user(accounts, account_id), "plays": plays, "watch_ms": ms or 0}
        for account_id, plays, ms in _plays(db, days)
        .with_entities(PlexPlayRow.account_id, func.count(), func.sum(PlexPlayRow.duration))
        .group_by(PlexPlayRow.account_id)
        .order_by(func.count().desc())
        .limit(TOP)
    ]
    platforms: dict[str, int] = {}
    for device_id, plays in _plays(db, days).with_entities(PlexPlayRow.device_id, func.count()).group_by(PlexPlayRow.device_id):
        name = (devices.get(str(device_id)) or {}).get("platform") or "Unknown"
        platforms[name] = platforms.get(name, 0) + plays
    libraries = [
        {"id": section_id, "name": (sections.get(str(section_id)) or {}).get("name") or "Unknown library", "type": (sections.get(str(section_id)) or {}).get("type"), "plays": plays, "watch_ms": ms or 0}
        for section_id, plays, ms in _plays(db, days)
        .with_entities(PlexPlayRow.library_section_id, func.count(), func.sum(PlexPlayRow.duration))
        .group_by(PlexPlayRow.library_section_id)
        .order_by(func.count().desc())
    ]
    decisions = dict.fromkeys(("direct play", "copy", "transcode"), 0)
    for decision, count in streams.with_entities(PlexStreamRow.decision, func.count()).group_by(PlexStreamRow.decision):
        if decision in decisions:
            decisions[decision] = count
    first = db.query(func.min(PlexPlayRow.viewed_at)).scalar()
    links = Links(db)
    return {
        "days": days,
        "totals": totals,
        "plays": sum(t["plays"] for c, t in totals.items() if c != "live"),
        "watch_ms": sum(t["watch_ms"] for c, t in totals.items() if c != "live"),
        "users_active": _plays(db, days).with_entities(func.count(func.distinct(PlexPlayRow.account_id))).scalar() or 0,
        "timeline": _timeline(db, days),
        "weekdays": weekday,  # Sunday first, as strftime's %w
        "hours": hours,
        "top_movies": _top(db, days, ["movie"], PlexPlayRow.title, links),
        "top_shows": _top(db, days, ["episode"], PlexPlayRow.grandparent_title, links),
        "top_artists": _top(db, days, ["track"], PlexPlayRow.grandparent_title),
        "top_other": _top(db, days, None, PlexPlayRow.title),
        "top_users": users,
        "platforms": [{"name": k, "plays": v} for k, v in sorted(platforms.items(), key=lambda kv: -kv[1])[:TOP]],
        "libraries": libraries,
        "stream_types": decisions,  # from the streams Mastarr saw
        "streams_recorded": sum(decisions.values()),
        "history_since": first,
    }


def mastarr_users(db: Session) -> dict[int, int]:
    """Plex account id -> Mastarr user id: the users imported from Plex, and account 1 (the server's owner in Plex's
    history) for the admin Plex is linked to."""
    out = {plex_id: user_id for user_id, plex_id in db.query(User.id, User.plex_id).filter(User.plex_id.is_not(None))}
    owner = settings.get(db, PlexSettings).owner_user_id
    if owner:
        out.setdefault(1, owner)
    return out


def users(db: Session, days: int) -> list[dict[str, Any]]:
    """Every account that has played something: plays and watch time in the period (and per category), the last play
    and the platform it uses most."""
    accounts, devices, _ = _names(db)
    people = mastarr_users(db)
    out: dict[int, dict[str, Any]] = {}
    for account_id, total_all in db.query(PlexPlayRow.account_id, func.count()).group_by(PlexPlayRow.account_id):
        out[account_id] = {
            **_user(accounts, account_id),
            "user_id": people.get(account_id),  # the Mastarr user (their requests), when there is one
            "plays": 0,
            "watch_ms": 0,
            "plays_all_time": total_all,
            "categories": dict.fromkeys(CATEGORIES, 0),
            "last": None,
            "platform": None,
            "streams": dict.fromkeys(("direct play", "copy", "transcode"), 0),
        }
    for account_id, cat, plays, ms in _plays(db, days).with_entities(PlexPlayRow.account_id, CATEGORY, func.count(), func.sum(PlexPlayRow.duration)).group_by(PlexPlayRow.account_id, CATEGORY):
        row = out[account_id]
        row["plays"] += plays
        row["watch_ms"] += ms or 0
        row["categories"][cat] = plays
    last_ids = db.query(func.max(PlexPlayRow.id)).group_by(PlexPlayRow.account_id).subquery()
    links = Links(db)
    for play in db.query(PlexPlayRow).filter(PlexPlayRow.id.in_(db.query(last_ids))):
        out[play.account_id]["last"] = _play(play, accounts, devices, None, links)
    device_counts: dict[int, dict[str, int]] = {}
    for account_id, device_id, plays in _plays(db, days).with_entities(PlexPlayRow.account_id, PlexPlayRow.device_id, func.count()).group_by(PlexPlayRow.account_id, PlexPlayRow.device_id):
        name = (devices.get(str(device_id)) or {}).get("platform") or "Unknown"
        device_counts.setdefault(account_id, {})[name] = device_counts.setdefault(account_id, {}).get(name, 0) + plays
    for account_id, counts in device_counts.items():
        out[account_id]["platform"] = max(counts, key=lambda k: counts[k])
    # how their plays streamed, the ones Mastarr recorded the stream of
    streamed = _plays(db, days).join(PlexStreamRow, PlexStreamRow.id == PlexPlayRow.stream_id)
    for account_id, decision, plays in streamed.with_entities(PlexPlayRow.account_id, PlexStreamRow.decision, func.count()).group_by(PlexPlayRow.account_id, PlexStreamRow.decision):
        if decision in out[account_id]["streams"]:
            out[account_id]["streams"][decision] += plays
    return sorted(out.values(), key=lambda u: (-u["plays"], -u["plays_all_time"], u["name"].casefold()))


def _play(row: PlexPlayRow, accounts: dict[str, Any], devices: dict[str, Any], sections: dict[str, Any] | None, links: Links | None = None) -> dict[str, Any]:
    device = devices.get(str(row.device_id)) or {}
    return {
        "id": row.id,
        "viewed_at": row.viewed_at,
        "user": _user(accounts, row.account_id),
        "media_type": row.media_type,
        "category": CATEGORY_OF.get(row.media_type, "other"),
        "title": row.title,
        "grandparent_title": row.grandparent_title,
        "parent_title": row.parent_title,
        "season": row.season,
        "episode": row.episode,
        "thumb": row.thumb,
        "duration": row.duration,
        "device": device.get("name") or None,
        "platform": device.get("platform") or None,
        "library": ((sections or {}).get(str(row.library_section_id)) or {}).get("name"),
        "link": links.play(row.media_type, row.title, row.grandparent_title, row.rating_key) if links is not None else None,
    }



def history(db: Session, page: int, size: int, account_id: int | None, category: str | None, search: str | None, stream: str | None = None) -> dict[str, Any]:
    accounts, devices, sections = _names(db)
    query = db.query(PlexPlayRow)
    if stream is not None:
        query = query.join(PlexStreamRow, PlexStreamRow.id == PlexPlayRow.stream_id).filter(PlexStreamRow.decision == stream)
    if account_id is not None:
        query = query.filter(PlexPlayRow.account_id == account_id)
    if category in _MEDIA_TYPES:
        query = query.filter(PlexPlayRow.media_type.in_(_MEDIA_TYPES[category]))
    elif category == "other":
        query = query.filter(PlexPlayRow.media_type.notin_(["movie", "episode", "track"]))
    if search and search.strip():
        like = f"%{search.strip()}%"
        query = query.filter(or_(PlexPlayRow.title.ilike(like), PlexPlayRow.grandparent_title.ilike(like), PlexPlayRow.parent_title.ilike(like)))
    total = query.count()
    rows = query.order_by(PlexPlayRow.viewed_at.desc(), PlexPlayRow.id.desc()).offset((page - 1) * size).limit(size).all()
    links = Links(db)
    streams = {s.id: s for s in db.query(PlexStreamRow).filter(PlexStreamRow.id.in_({r.stream_id for r in rows if r.stream_id}))}
    return {"page": page, "page_size": size, "total": total, "records": [{**_play(r, accounts, devices, sections, links), "stream": _stream(r, streams)} for r in rows]}


def _stream(play: PlexPlayRow, streams: dict[int, PlexStreamRow]) -> dict[str, Any] | None:
    """How a play streamed, from the stream Mastarr recorded for it (`history.match_streams`); None when it didn't."""
    s = streams.get(play.stream_id or 0)
    if s is None:
        return None
    return {
        "decision": s.decision,
        "video_decision": s.video_decision,
        "audio_decision": s.audio_decision,
        "source_resolution": s.source_resolution,
        "stream_resolution": s.stream_resolution,
        "bandwidth": s.bandwidth,
        "player": s.player,
        "product": s.product,
        "location": s.location,
    }


def status(db: Session) -> dict[str, Any]:
    accounts = lookup(db, ACCOUNTS_KEY)
    return {
        "plays": db.query(func.count(PlexPlayRow.id)).scalar() or 0,
        "streams": db.query(func.count(PlexStreamRow.id)).scalar() or 0,
        "since": db.query(func.min(PlexPlayRow.viewed_at)).scalar(),
        "latest": db.query(func.max(PlexPlayRow.viewed_at)).scalar(),
        "accounts": [_user(accounts, int(i)) for i in accounts if i.isdigit() and int(i) > 0],
    }
