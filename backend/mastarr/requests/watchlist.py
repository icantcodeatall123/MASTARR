"""Watchlist auto-requests: each user's Plex watchlist, friends' watchlists read through the owner's Plex account, and
the admin's watchlist RSS feeds.

Ported from Seerr server/lib/watchlistsync.ts (users with a Plex token and an auto-request permission; items already
requested, available or blocklisted are left alone; MediaRequest.request with isAutoRequest; quota, duplicate and
season errors are expected and only logged). The spec adds: every item is processed once per user (watchlist_items)
until an admin resets it, skip reasons are kept for Settings > Plex, content rules apply, RSS feeds go through the same
pipeline as a chosen user with a chosen rule set, the seasons a watchlisted series requests are a setting, and a
removed item can cancel its still-pending request.

Mastarr's addition (after Pulsarr): people the server is shared with who never sign in to Mastarr, so it has no token
of theirs. The admin follows them in Settings > Requests (importing them as users when needed); their watchlists are
read with the owner's token through Plex's friends API and requested as them, under the same `user:<id>` owner a
sign-in would use, so an item is never processed twice.
"""

from __future__ import annotations

import logging
import random
from collections import Counter
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr import live, settings
from mastarr.auth.permissions import Permission, is_admin
from mastarr.core import crypto
from mastarr.db import utcnow
from mastarr.indexers.base import db_call
from mastarr.metadata import lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError, TmdbNotFoundError
from mastarr.models import User
from mastarr.models.media import MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus, WatchlistItemRow, WatchlistSyncRow
from mastarr.plex import service as plex
from mastarr.plex import watchlist as plex_watchlist
from mastarr.plex.watchlist import WatchlistItem, WatchlistError
from mastarr.requests import library
from mastarr.requests import service as requests
from mastarr.scheduler import scheduler
from mastarr.settings.sections import RequestSettings

log = logging.getLogger(__name__)

SYNC_TASK = "plex_watchlist_sync"
RSS_TASK = "plex_watchlist_rss_sync"
FRIENDS_TASK = "plex_friends_watchlist_sync"

# Skip reasons shown in Settings > Plex
REASONS = {
    "in_library": "Already in the library",
    "requested": "Already requested",
    "available": "Already available in Plex",
    "quota": "Over the user's quota",
    "content_rules": "Fails the content rules",
    "no_permission": "No permission to request",
    "blocklisted": "Blocklisted",
    "not_found": "Not found on TMDB",
    "failed": "Couldn't be requested",
}


def _reason(error: requests.RequestError) -> str:
    if isinstance(error, requests.QuotaRestrictedError):
        return "quota"
    if isinstance(error, requests.ContentRuleError):
        return "content_rules"
    if isinstance(error, requests.DuplicateMediaRequestError):
        return "requested"
    if isinstance(error, (requests.NoSeasonsAvailableError, requests.AlreadyAvailableError)):
        return "available"
    if isinstance(error, requests.BlocklistedMediaError):
        return "blocklisted"
    if isinstance(error, requests.RequestPermissionError):
        return "no_permission"
    return "failed"


async def _resolve(item: WatchlistItem) -> int | None:
    """A TMDB id for RSS items that only carry an IMDb or TVDB id."""
    if item.tmdb_id:
        return item.tmdb_id
    tmdb = await metadata_service.client()
    try:
        if item.imdb_id:
            found = await tmdb.find(item.imdb_id, "imdb_id")
        elif item.tvdb_id:
            found = await tmdb.find(str(item.tvdb_id), "tvdb_id")
        else:
            return None
    except TmdbError:
        return None
    hits = found.get("movie_results" if item.media_type == "movie" else "tv_results") or []
    return int(hits[0]["id"]) if hits else None


def _seasons(details: dict[str, Any], choice: str) -> list[int] | str:
    """Spec: a watchlisted series requests all seasons, the first, or the latest (default all)."""
    numbers = sorted(int(s["season_number"]) for s in details.get("seasons") or [] if (s.get("season_number") or 0) > 0 and (s.get("episode_count") or 0) > 0)
    if choice == "first" and numbers:
        return [numbers[0]]
    if choice == "latest" and numbers:
        return [numbers[-1]]
    return "all"


def _precheck(db: Session, item: WatchlistItem, tmdb_id: int) -> str | None:
    """The spec's skips before a request is tried: in the library, requested, available in Plex."""
    if requests.library_title(db, item.media_type, tmdb_id) is not None:
        return "in_library"
    media = requests.media_row(db, tmdb_id, item.media_type)
    if media is None:
        return None
    if media.status == MediaStatus.BLOCKLISTED:
        return "blocklisted"
    active = db.query(MediaRequestRow).filter(MediaRequestRow.media_id == media.id, MediaRequestRow.status.notin_([MediaRequestStatus.DECLINED])).first()
    if active is not None:
        return "requested"
    # Seerr: a movie that isn't unknown or deleted, or a fully available series
    if (item.media_type == "movie" and media.status not in (MediaStatus.UNKNOWN, MediaStatus.DELETED)) or (item.media_type == "tv" and media.status == MediaStatus.AVAILABLE):
        return "available"
    return None


async def process(owner: str, user_id: int, rules_user_id: int | None, items: list[WatchlistItem], source: str) -> dict[str, Any]:
    """Request each new item once; record what happened. Returns the counts for this run."""
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    done = await db_call(lambda db: {(r.media_type, r.tmdb_id) for r in db.query(WatchlistItemRow).filter_by(owner=owner)})
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    counts: Counter[str] = Counter()
    seen: set[tuple[str, int]] = set()
    approved: list[int] = []
    for item in items:
        tmdb_id = await _resolve(item)
        if tmdb_id is None:
            log.debug("Watchlist item %s has no TMDB id", item.title)
            continue
        key = (item.media_type, tmdb_id)
        seen.add(key)
        if key in done:
            continue
        reason: str | None = None
        request_id: int | None = None
        title = item.title
        try:
            meta, details = await lookup.fetch(tmdb, item.media_type, tmdb_id, country)  # type: ignore[arg-type]
            title = meta.get("title") or title
        except TmdbNotFoundError:
            reason = "not_found"
        except TmdbError as e:
            log.warning("TMDB lookup for watchlist item %s failed: %s", item.title, e)
            continue  # try again next sync

        if reason is None:

            def request(db: Session) -> tuple[str | None, int | None, bool]:
                skip = _precheck(db, item, tmdb_id)
                if skip:
                    return skip, None, False
                user = db.get(User, user_id)
                if user is None:
                    return "no_permission", None, False
                rules_user = db.get(User, rules_user_id) if rules_user_id else None
                body = requests.RequestBody(item.media_type, tmdb_id, seasons=_seasons(details, config.watchlist_tv_seasons) if item.media_type == "tv" else None)
                try:
                    row = requests.create(db, user, body, meta, details, source=source, rules_user=rules_user)
                except requests.RequestError as e:
                    log.debug("Watchlist item %s for %s not requested: %s", item.title, user.name, e)
                    return _reason(e), None, False
                return None, row.id, row.status == MediaRequestStatus.APPROVED

            reason, request_id, is_approved = await db_call(request)
            if is_approved and request_id:
                approved.append(request_id)

        def record(db: Session, reason: str | None = reason, request_id: int | None = request_id, title: str = title) -> None:
            db.add(WatchlistItemRow(owner=owner, user_id=user_id, media_type=item.media_type, tmdb_id=tmdb_id, title=title[:512], result="skipped" if reason else "requested", reason=reason, request_id=request_id))

        await db_call(record)
        counts["requested" if reason is None else f"skipped:{reason}"] += 1

    for request_id in approved:
        await library.send(request_id)
    if config.watchlist_cancel_removed:
        counts["cancelled"] += await db_call(lambda db: _cancel_removed(db, owner, seen))
    return dict(counts)


def _cancel_removed(db: Session, owner: str, current: set[tuple[str, int]]) -> int:
    """Spec: an item removed from the watchlist cancels its request while that is still pending."""
    cancelled = 0
    for item in db.query(WatchlistItemRow).filter_by(owner=owner, result="requested"):
        if (item.media_type, item.tmdb_id) in current or item.request_id is None:
            continue
        request = db.get(MediaRequestRow, item.request_id)
        if request is not None and request.status == MediaRequestStatus.PENDING:
            media_id, seasons = request.media_id, {s.season_number for s in request.seasons}
            db.delete(request)
            db.flush()
            requests.handle_remove_parent_update(db, media_id, seasons)
            item.reason = "cancelled"
            cancelled += 1
    return cancelled


def note(db: Session, owner: str, error: str | None, detail: dict[str, Any] | None = None) -> None:
    row = db.query(WatchlistSyncRow).filter_by(owner=owner).one_or_none()
    if row is None:
        row = WatchlistSyncRow(owner=owner)
        db.add(row)
    row.synced_at, row.error, row.detail = utcnow(), error, detail


# -- the scheduled syncs -----------------------------------------------------------------------------------------------


def _auto_users(db: Session) -> list[tuple[int, str]]:
    """The admins with a linked Plex account: their own watchlists, read with their own token. Everyone else's is read
    through the owner's account (Friends' Watchlists): nobody else signs in to Mastarr."""
    return [(u.id, u.plex_token) for u in db.query(User).filter(User.plex_token.is_not(None)) if u.plex_token and is_admin(u.permissions)]


async def sync_users() -> None:
    """syncWatchlist: the admins' own Plex watchlists."""
    client_id = await db_call(lambda db: plex.plex_settings(db).client_id)
    users = await db_call(_auto_users)
    requested = 0
    for at, (user_id, encrypted) in enumerate(users, start=1):
        if len(users) > 1:
            live.progress(at, len(users))
        requested += (await sync_user(user_id, client_id, crypto.decrypt(encrypted) or "")).get("requested", 0)
    if users:
        live.outcome(_requested(requested))


def _requested(count: int) -> str:
    """A watchlist sync's line on the live line."""
    if count == 0:
        return "Nothing new to request"
    return "1 new request" if count == 1 else f"{count} new requests"


async def sync_user(user_id: int, client_id: str, token: str) -> dict[str, Any]:
    owner = f"user:{user_id}"
    live.step("Reading the watchlist from Plex")
    try:
        items = await plex_watchlist.user_watchlist(client_id, token)
    except Exception as e:  # noqa: BLE001 (one user's failure must not stop the others)
        log.warning("Watchlist sync for user %s failed: %s", user_id, e)
        message = str(e)
        await db_call(lambda db: note(db, owner, message))
        return {}

    def allowed(db: Session) -> list[WatchlistItem]:
        user = db.get(User, user_id)
        if user is None:
            return []
        movies = requests.can(user, Permission.AUTO_REQUEST, Permission.AUTO_REQUEST_MOVIE)
        series = requests.can(user, Permission.AUTO_REQUEST, Permission.AUTO_REQUEST_TV)
        return [i for i in items if (i.media_type == "movie" and movies) or (i.media_type == "tv" and series)]

    counts = await process(owner, user_id, user_id, await db_call(allowed), "watchlist")
    await db_call(lambda db: note(db, owner, None, {"items": len(items), **counts}))
    return counts


# -- friends' watchlists (read through the owner's Plex account) --------------------------------------------------------


class FriendsError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


_AVATAR_ID = regex.compile(r"/users/([^/?#]+)/avatar", regex.IGNORECASE)


def plex_uuid(avatar: str | None) -> str | None:
    """A Plex account's id, from its avatar link (plex.tv/users/<id>/avatar): what the friends list calls the user's
    id, and unlike the username it doesn't change when they rename themselves."""
    match = _AVATAR_ID.search(avatar or "")
    return match.group(1).lower() if match else None


def _followed(db: Session) -> list[tuple[int, str, str | None]]:
    """The followed users, their Plex usernames and ids."""
    ids = settings.get(db, RequestSettings).friend_watchlists
    if not ids:
        return []
    return [(u.id, (u.plex_username or "").lower(), plex_uuid(u.avatar)) for u in db.query(User).filter(User.id.in_(ids))]


def _renamed(db: Session, user_id: int, username: str) -> None:
    """A friend who changed their Plex username: keep the new one."""
    user = db.get(User, user_id)
    if user is not None and user.plex_username != username:
        log.info("Plex user %s is now %s", user.plex_username, username)
        user.plex_username = username


async def sync_friends() -> None:
    def load(db: Session) -> tuple[str, str | None, list[tuple[int, str]]]:
        return plex.plex_settings(db).client_id, plex.owner_token(db), _followed(db)

    client_id, token, followed = await db_call(load)
    if not followed:
        return

    async def fail(message: str) -> None:
        for user_id, _ in followed:
            await db_call(lambda db, o=f"user:{user_id}": note(db, o, message))

    if not token:
        await fail("Link your Plex account in Settings › Plex")
        return
    try:
        found = await plex_watchlist.friends(client_id, token)
    except WatchlistError as e:
        log.warning("Reading the Plex friends list failed: %s", e)
        await fail(str(e))
        return
    by_name = {f.username.lower(): f for f in found if f.username}
    by_id = {f.uuid.lower(): f for f in found if f.uuid}
    for n, (user_id, username, uuid) in enumerate(followed):
        owner = f"user:{user_id}"
        # Mastarr: by their Plex id first, so a friend who renamed themselves is still found (Pulsarr goes by username)
        friend = (by_id.get(uuid) if uuid else None) or by_name.get(username)
        if friend is None:
            await db_call(lambda db, o=owner: note(db, o, "Not on your Plex friends list"))
            continue
        if friend.username and friend.username.lower() != username:
            await db_call(lambda db, u=user_id, name=friend.username: _renamed(db, u, name))
        if n:
            await plex_watchlist.sleep(1 + random.random() * 4)  # noqa: S311 (Pulsarr's pause between friends)
        try:
            items = await plex_watchlist.friend_watchlist(client_id, token, friend.uuid)
        except Exception as e:  # noqa: BLE001 (one friend's failure must not stop the others)
            log.warning("Watchlist sync for %s failed: %s", friend.username, e)
            await db_call(lambda db, o=owner, msg=str(e): note(db, o, msg))
            continue
        counts = await process(owner, user_id, user_id, items, "watchlist")
        await db_call(lambda db, o=owner, k=len(items), c=counts: note(db, o, None, {"items": k, **c}))


async def friend_rows() -> list[dict[str, Any]]:
    """Settings > Requests' Friends' Watchlists: the people the server is shared with, whether Mastarr can read their
    watchlist (they're the owner's Plex friends) and whether it does."""
    from mastarr.auth import plex as plex_auth

    try:
        shared = await plex_auth.importable()
    except plex_auth.SignInError as e:
        raise FriendsError(e.status, str(e)) from e
    client_id, token = await db_call(lambda db: (plex.plex_settings(db).client_id, plex.owner_token(db)))
    try:
        found = await plex_watchlist.friends(client_id, token or "")
    except WatchlistError as e:
        raise FriendsError(502, str(e)) from e
    names = {f.username.lower() for f in found if f.username}
    friend_ids = {f.uuid.lower() for f in found if f.uuid}

    def local(db: Session) -> list[dict[str, Any]]:
        followed = set(settings.get(db, RequestSettings).friend_watchlists)
        known = {u.plex_id: u for u in db.query(User).filter(User.plex_id.in_([s["id"] for s in shared]))}
        out = []
        for s in shared:
            user = known.get(s["id"])
            uuid = plex_uuid(s["thumb"]) or (plex_uuid(user.avatar) if user is not None else None)
            out.append(
                {
                    "plex_id": s["id"],
                    "name": user.name if user is not None else (s["title"] or s["username"]),  # renamed in Settings > Users
                    "username": s["username"],
                    "thumb": s["thumb"],
                    "user_id": user.id if user else None,
                    "following": user is not None and user.id in followed,
                    "friend": (s["username"] or "").lower() in names or (uuid is not None and uuid in friend_ids),
                }
            )
        return sorted(out, key=lambda r: r["name"].lower())

    return await db_call(local)


async def follow(plex_id: int, on: bool) -> int:
    """Follow (importing them as a user first, with the default permissions) or stop following someone the server is
    shared with. Returns their user id."""
    from mastarr.auth import plex as plex_auth

    def existing(db: Session) -> int | None:
        user = db.query(User).filter(User.plex_id == plex_id).one_or_none()
        return user.id if user else None

    user_id = await db_call(existing)
    if user_id is None:
        if not on:
            raise FriendsError(404, "Not followed")
        try:
            created = await plex_auth.import_users([plex_id])
        except plex_auth.SignInError as e:
            raise FriendsError(e.status, str(e)) from e
        if not created:
            raise FriendsError(404, "The server isn't shared with that Plex account")
        user_id = created[0]

    def save(db: Session, user_id: int = user_id) -> None:
        value = settings.get(db, RequestSettings)
        ids = [i for i in value.friend_watchlists if i != user_id] + ([user_id] if on else [])
        settings.save(db, value.model_copy(update={"friend_watchlists": ids}))

    await db_call(save)
    if on:
        scheduler.run_now(FRIENDS_TASK)
    return user_id


async def sync_feeds() -> None:
    config = await db_call(lambda db: settings.get(db, RequestSettings))
    requested, read = 0, False
    for feed in config.rss_feeds:
        if not feed.enabled or not feed.user_id:
            continue
        read = True
        owner = f"rss:{feed.id}"
        try:
            items = await plex_watchlist.rss_watchlist(feed.url)
        except WatchlistError as e:
            log.warning("Watchlist feed %s failed: %s", feed.name or feed.id, e)
            await db_call(lambda db, o=owner, msg=str(e): note(db, o, msg))
            continue
        counts = await process(owner, feed.user_id, feed.rules_user_id, items, "rss")
        requested += counts.get("requested", 0)
        await db_call(lambda db, o=owner, n=len(items), c=counts: note(db, o, None, {"items": n, **c}))
    if read:
        live.outcome(_requested(requested))


def stats(db: Session) -> list[dict[str, Any]]:
    """Settings > Plex: the last sync and the counts (added, skipped with reasons) per user, feed and import list."""
    rows = {r.owner: r for r in db.query(WatchlistSyncRow)}
    owners = set(rows) | {o for (o,) in db.query(WatchlistItemRow.owner).distinct()}
    config = settings.get(db, RequestSettings)
    feeds = {f"rss:{f.id}": f for f in config.rss_feeds}
    lists = {f"list:{x.id}": x for x in config.import_lists}
    out = []
    for owner in sorted(owners):
        items = db.query(WatchlistItemRow).filter_by(owner=owner).all()
        skipped = Counter(i.reason or "failed" for i in items if i.result == "skipped")
        label = owner
        if owner.startswith("user:"):
            user = db.get(User, int(owner.split(":", 1)[1]))
            label = user.name if user is not None else owner
        elif owner in feeds:
            label = feeds[owner].name or "Watchlist feed"
        elif owner in lists:
            label = lists[owner].name or "Import list"
        sync = rows.get(owner)
        out.append(
            {
                "owner": owner,
                "label": label,
                "synced_at": sync.synced_at.isoformat() if sync else None,
                "error": sync.error if sync else None,
                "requested": sum(1 for i in items if i.result == "requested"),
                "cancelled": sum(1 for i in items if i.reason == "cancelled"),
                "skipped": [{"reason": r, "label": REASONS.get(r, r), "count": n} for r, n in skipped.most_common()],
            }
        )
    return out


def reset(db: Session, owner: str) -> int:
    """Spec: "unless I manually reset it" — forget what was processed so every item is looked at again."""
    count = db.query(WatchlistItemRow).filter_by(owner=owner).delete()
    db.query(WatchlistSyncRow).filter_by(owner=owner).delete()
    return count


def register() -> None:
    from mastarr import schedules

    every = schedules.interval("watchlist_sync")  # Settings > Schedules (Seerr: every 3 minutes)
    scheduler.register(SYNC_TASK, "Plex watchlist sync", every, sync_users, live="Syncing Plex watchlists")
    scheduler.register(RSS_TASK, "Plex watchlist RSS sync", every, sync_feeds, live="Syncing Plex watchlist feeds")
    scheduler.register(FRIENDS_TASK, "Plex friends' watchlist sync", schedules.interval("friend_watchlists"), sync_friends, live="Syncing friends' Plex watchlists")
