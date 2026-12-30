"""Importing the people the Plex server is shared with, and their watchlists turned into requests: theirs read through
the owner's Plex account (they never sign in to Mastarr), the admin's own, and watchlist RSS feeds."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest

from mastarr import settings
from mastarr.auth.permissions import Permission
from mastarr.core import crypto
from mastarr.db import session_scope
from mastarr.models import MediaRequestRow, Notification, User
from mastarr.models.request import MediaRequestStatus
from mastarr.plex import watchlist as plex_watchlist
from mastarr.settings.sections import RequestSettings, WatchlistFeed

from ..plex.fakes import OWNER_TOKEN, FakePlexTv
from .conftest import REQUESTER, Users, link_owner, settle

FRIEND_TOKEN = "plex-friend-token"


class FakeDiscover:
    """discover.provider.plex.tv (the watchlist and its metadata) and an RSS feed host."""

    def __init__(self) -> None:
        self.watchlist = [("w1", "movie", ["imdb://tt0113277", "tmdb://949"], "Heat"), ("w2", "show", ["tvdb://81189", "tmdb://1396"], "Breaking Bad")]
        self.rss = ""
        self.tokens = {FRIEND_TOKEN}
        self.friends = [{"user": {"id": "friend-uuid", "username": "friend", "displayName": "Friend", "avatar": None}, "createdAt": "2024-01-01T00:00:00Z"}]
        self.graphql: list[dict[str, Any]] = []

    def community(self, request: httpx.Request) -> httpx.Response:
        """community.plex.tv's GraphQL: the owner's friends and a friend's watchlist, `first` at a time."""
        body = json.loads(request.content)
        self.graphql.append(body)
        if "allFriendsV2" in body["query"]:
            return httpx.Response(200, json={"data": {"allFriendsV2": self.friends}})
        variables = body["variables"]
        if variables["user"]["id"] != "friend-uuid":
            return httpx.Response(200, json={"errors": [{"message": "User not found"}], "data": None})
        start = int(variables["after"] or 0)
        nodes = [{"id": k, "title": t, "type": kind.upper()} for k, kind, _, t in self.watchlist][start : start + variables["first"]]
        more = start + variables["first"] < len(self.watchlist)
        info = {"hasNextPage": more, "endCursor": str(start + variables["first"]) if more else None}
        return httpx.Response(200, json={"data": {"userV2": {"watchlist": {"nodes": nodes, "pageInfo": info}}}})

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "rss.plex.tv":
            return httpx.Response(200, text=self.rss)
        if request.headers.get("X-Plex-Token") not in self.tokens:
            return httpx.Response(401)
        if request.url.host == "community.plex.tv":
            return self.community(request)
        path = request.url.path
        if path == "/library/sections/watchlist/all":
            start = int(request.url.params.get("X-Plex-Container-Start", 0))
            page = [{"ratingKey": k} for k, *_ in self.watchlist][start : start + 20]
            return httpx.Response(200, json={"MediaContainer": {"totalSize": len(self.watchlist), "Metadata": page}})
        key = path.rsplit("/", 1)[-1]
        item = next((w for w in self.watchlist if w[0] == key), None)
        if item is None:
            return httpx.Response(404)
        return httpx.Response(200, json={"MediaContainer": {"Metadata": [{"ratingKey": key, "type": item[1], "title": item[3], "Guid": [{"id": g} for g in item[2]]}]}})


@pytest.fixture
def discover_fake(monkeypatch: pytest.MonkeyPatch) -> FakeDiscover:
    fake = FakeDiscover()
    monkeypatch.setattr(plex_watchlist, "transport", httpx.MockTransport(fake))
    return fake


class PlexTvWithFriends(FakePlexTv):
    """The owner's account plus two other Plex accounts: one the server is shared with, one it isn't."""

    def __call__(self, request: httpx.Request) -> httpx.Response:
        token = request.headers.get("X-Plex-Token")
        if request.url.path == "/users/account.json" and token in (FRIEND_TOKEN, "stranger-token"):
            friend = token == FRIEND_TOKEN
            user = {"id": 2002 if friend else 3003, "uuid": "u", "username": "friend" if friend else "other", "email": "friend@example.com" if friend else "other@example.com", "title": "", "thumb": "https://plex.tv/a.png", "authToken": token}
            return httpx.Response(200, json={"user": user})
        return super().__call__(request)


@pytest.fixture
def plex_tv() -> FakePlexTv:
    return PlexTvWithFriends()


def test_import_plex_users(users: Users, plex_tv: FakePlexTv) -> None:
    admin = users.use("admin")
    assert admin.get("/api/v1/users/plex").status_code == 409
    link_owner(users)
    shared = admin.get("/api/v1/users/plex").json()
    assert [(u["id"], u["imported"]) for u in shared] == [(2002, False)]  # 3003 shares another server
    assert admin.post("/api/v1/users/plex/import", json={"plex_ids": [2002, 3003]}).json() == {"imported": 1}
    assert admin.get("/api/v1/users/plex").json()[0]["imported"] is True


# -- watchlists -----------------------------------------------------------------------------------------------------


def follow_friend(users: Users, permissions: int) -> int:
    """Someone the server is shared with, followed in Friends' Watchlists (read through the owner's account)."""
    user_id = users.add("friend", permissions, plex_id=2002)
    with session_scope() as db:
        settings.save(db, settings.get(db, RequestSettings).model_copy(update={"friend_watchlists": [user_id]}))
    return user_id


def run_task(users: Users, name: str) -> None:
    import time

    client = users.use("admin")
    client.post(f"/api/v1/system/tasks/{name}/run")
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        task = next(t for t in client.get("/api/v1/system/tasks").json() if t["name"] == name)
        if not task["running"] and task.get("last_execution"):
            return
        time.sleep(0.05)
    raise AssertionError(f"{name} didn't finish")


def owner_stats(users: Users, owner: str) -> dict[str, Any]:
    return next(s for s in users.use("admin").get("/api/v1/plex/watchlist").json() if s["owner"] == owner)


def test_only_the_admins_own_token_is_used(users: Users, discover_fake: FakeDiscover) -> None:
    """A Plex token kept from before Mastarr became the owner's alone is never used: only the admin's own watchlist is
    read with its own token, everyone else's through Friends' Watchlists."""
    link_owner(users)
    users.add("watcher", REQUESTER | int(Permission.AUTO_REQUEST_MOVIE), plex_id=2002, plex_token=crypto.encrypt(FRIEND_TOKEN))
    run_task(users, "plex_watchlist_sync")
    with session_scope() as db:
        assert db.query(MediaRequestRow).count() == 0


def test_a_friends_watchlist_is_processed_once(users: Users, discover_fake: FakeDiscover) -> None:
    link_owner(users)
    discover_fake.tokens = {OWNER_TOKEN}
    user_id = follow_friend(users, REQUESTER)
    run_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        found = {r.media_type: (r.id, r.source, r.requested_by_id) for r in db.query(MediaRequestRow)}
        assert "request.pending" in [n.kind for n in db.query(Notification).filter_by(user_id=users.ids["admin"])]
    assert {k: v[1:] for k, v in found.items()} == {"movie": ("watchlist", user_id), "tv": ("watchlist", user_id)}
    assert owner_stats(users, f"user:{user_id}")["requested"] == 2

    # processed once: a second sync changes nothing, even after a request is declined
    users.use("admin").post(f"/api/v1/request/{found['movie'][0]}/decline")
    run_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        assert db.query(MediaRequestRow).count() == 2

    # a reset makes every item count again, but Seerr still won't request what was declined for this user
    assert users.use("admin").delete(f"/api/v1/plex/watchlist/user:{user_id}").json()["reset"] == 2
    run_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        assert db.query(MediaRequestRow).count() == 2
    assert {s["reason"] for s in owner_stats(users, f"user:{user_id}")["skipped"]} == {"requested"}


def wait_for_task(users: Users, name: str) -> None:
    """A run started by the app (run_now), not by this test."""
    import time

    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        task = next(t for t in users.use("admin").get("/api/v1/system/tasks").json() if t["name"] == name)
        if not task["running"] and task.get("last_execution"):
            return
        time.sleep(0.05)
    raise AssertionError(f"{name} didn't finish")


def test_friends_watchlist_read_through_the_owners_account(users: Users, discover_fake: FakeDiscover, monkeypatch: pytest.MonkeyPatch) -> None:
    """Someone the server is shared with who never signs in: following them imports them as a user, and their
    watchlist is read with the owner's token (Plex's friends API, a page at a time) and requested in their name."""

    async def no_pause(_: float) -> None:
        return None

    monkeypatch.setattr(plex_watchlist, "sleep", no_pause)
    monkeypatch.setattr(plex_watchlist, "FRIEND_PAGE_SIZE", 1)
    plex_watchlist._resolved.clear()
    discover_fake.tokens = {OWNER_TOKEN}  # the friend's own token is never used
    admin = users.use("admin")
    assert admin.get("/api/v1/plex/friends").status_code == 409  # Plex isn't linked yet
    link_owner(users)
    rows = admin.get("/api/v1/plex/friends").json()
    assert [(r["plex_id"], r["name"], r["friend"], r["following"], r["user_id"]) for r in rows] == [(2002, "friend", True, False, None)]

    user_id = admin.put("/api/v1/plex/friends/2002", json={"following": True}).json()["user_id"]
    wait_for_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        friend = db.get(User, user_id)
        assert friend is not None and (friend.plex_id, friend.plex_username, friend.plex_token) == (2002, "friend", None)
        found = sorted((r.media_type, r.source, r.requested_by_id, r.status) for r in db.query(MediaRequestRow))
        assert found == [("movie", "watchlist", user_id, 1), ("tv", "watchlist", user_id, 1)]  # pending: no auto-approve
        assert settings.get(db, RequestSettings).friend_watchlists == [user_id]
    pages = [b for b in discover_fake.graphql if "userV2" in b["query"]]
    assert [p["variables"]["after"] for p in pages] == [None, "1"]
    stats = owner_stats(users, f"user:{user_id}")
    assert (stats["label"], stats["requested"], stats["error"]) == ("friend", 2, None)
    assert admin.get("/api/v1/plex/friends").json()[0]["following"] is True

    # renamed in Settings > Users: the friends list and the watchlist stats use the new name
    assert admin.put(f"/api/v1/users/{user_id}", json={"display_name": "Alex"}).status_code == 200
    assert admin.get("/api/v1/plex/friends").json()[0]["name"] == "Alex"
    assert owner_stats(users, f"user:{user_id}")["label"] == "Alex"

    # renamed on Plex: still their friend, found by their Plex id (in their avatar link), and the new name is kept
    with session_scope() as db:
        renamed = db.get(User, user_id)
        assert renamed is not None
        renamed.avatar = "https://plex.tv/users/friend-uuid/avatar?c=1"
    discover_fake.friends = [{"user": {"id": "friend-uuid", "username": "friend.new", "displayName": "Friend", "avatar": None}, "createdAt": "2024-01-01T00:00:00Z"}]
    run_task(users, "plex_friends_watchlist_sync")
    assert owner_stats(users, f"user:{user_id}")["error"] is None
    assert admin.get("/api/v1/plex/friends").json()[0]["friend"] is True
    with session_scope() as db:
        renamed = db.get(User, user_id)
        assert renamed is not None and renamed.plex_username == "friend.new"

    # the Requests settings form can't clear the list (it's read-only there)
    assert admin.put("/api/v1/settings/requests", json={"friend_watchlists": []}).status_code == 200
    with session_scope() as db:
        assert settings.get(db, RequestSettings).friend_watchlists == [user_id]

    # someone who's no longer a friend gets a note, not an error for everyone
    discover_fake.friends = []
    run_task(users, "plex_friends_watchlist_sync")
    assert owner_stats(users, f"user:{user_id}")["error"] == "Not on your Plex friends list"
    assert admin.get("/api/v1/plex/friends").json()[0]["friend"] is False

    assert admin.put("/api/v1/plex/friends/2002", json={"following": False}).json()["user_id"] == user_id
    with session_scope() as db:
        assert settings.get(db, RequestSettings).friend_watchlists == []
    assert admin.put("/api/v1/plex/friends/3003", json={"following": True}).status_code == 404  # shares another server


def test_the_admins_own_watchlist_is_downloaded(users: Users, discover_fake: FakeDiscover) -> None:
    """Seerr's hasPermission: the admin has every permission, auto-request included, so adding to your own Plex
    watchlist requests it, approves it and adds it to the library (which searches for it)."""
    from mastarr.models import MovieRow

    link_owner(users)
    discover_fake.tokens.add(OWNER_TOKEN)
    run_task(users, "plex_watchlist_sync")
    settle(users.use("admin"))
    with session_scope() as db:
        requests = {r.media_type: r for r in db.query(MediaRequestRow)}
        assert set(requests) == {"movie", "tv"}
        assert all(r.requested_by_id == users.ids["admin"] and r.status == MediaRequestStatus.APPROVED for r in requests.values())
        assert [m.movie_metadata_id for m in db.query(MovieRow)] != []  # Heat is in the library, searched on add


def test_watchlist_skips_and_cancels(users: Users, discover_fake: FakeDiscover) -> None:
    link_owner(users)
    discover_fake.tokens = {OWNER_TOKEN}
    user_id = follow_friend(users, REQUESTER)
    with session_scope() as db:
        settings.save(db, settings.get(db, RequestSettings).model_copy(update={"watchlist_tv_seasons": "latest", "watchlist_cancel_removed": True}))
        db.get(User, user_id).allowed_certifications = ["TV-MA"]  # the movie (R) fails the content rules
    run_task(users, "plex_friends_watchlist_sync")
    stats = owner_stats(users, f"user:{user_id}")
    assert stats["requested"] == 1 and stats["skipped"] == [{"reason": "content_rules", "label": "Fails the content rules", "count": 1}]
    with session_scope() as db:
        [request] = db.query(MediaRequestRow).all()
        assert [s.season_number for s in request.seasons] == [2]  # the latest season

    discover_fake.watchlist = discover_fake.watchlist[:1]  # the series leaves the watchlist
    run_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        assert db.query(MediaRequestRow).count() == 0  # its pending request was cancelled
    assert owner_stats(users, f"user:{user_id}")["cancelled"] == 1

    # after the rules change, a reset lets the skipped movie through
    with session_scope() as db:
        db.get(User, user_id).allowed_certifications = None
    users.use("admin").delete(f"/api/v1/plex/watchlist/user:{user_id}")
    run_task(users, "plex_friends_watchlist_sync")
    with session_scope() as db:
        assert [r.media_type for r in db.query(MediaRequestRow)] == ["movie"]


RSS = """<?xml version="1.0"?><rss><channel>
<item><title>Heat</title><category>movie</category><guid>imdb://tt0113277</guid></item>
<item><title>Breaking Bad</title><category>show</category><guid>tvdb://81189</guid></item>
<item><title>Nothing</title><category>show</category><guid>plex://show/1</guid></item>
<item><title>A song</title><category>track</category><guid>tmdb://1</guid></item>
</channel></rss>"""


def test_parse_watchlist_rss() -> None:
    items = plex_watchlist.parse_rss(RSS)
    assert [(i.media_type, i.title, i.imdb_id, i.tvdb_id) for i in items] == [("movie", "Heat", "tt0113277", None), ("tv", "Breaking Bad", None, 81189)]


def test_rss_feed_sync_with_a_rule_set(users: Users, discover_fake: FakeDiscover) -> None:
    discover_fake.rss = RSS
    kid = users.add("kid", REQUESTER, allowed_certifications=["PG"])
    me = users.ids["admin"]
    with session_scope() as db:
        feed = WatchlistFeed(id="friends", name="Friends", url="https://rss.plex.tv/abc", user_id=me, rules_user_id=kid)
        settings.save(db, settings.get(db, RequestSettings).model_copy(update={"rss_feeds": [feed]}))
    run_task(users, "plex_watchlist_rss_sync")
    stats = owner_stats(users, "rss:friends")
    # requested as the admin but judged by the kid's rules: both titles are rated above PG
    assert stats["label"] == "Friends" and stats["requested"] == 0 and stats["skipped"][0]["count"] == 2

