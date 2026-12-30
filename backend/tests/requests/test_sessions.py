"""Sliding a session's expiry mustn't hold SQLite's write lock while the request runs: Discover's rows await TMDB and
store what they fetch in sessions of their own, which used to wait on the request's own uncommitted update for the
whole busy timeout and fail with "database is locked" (and every row loading alongside failed with it)."""

from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta

from mastarr.db import session_scope
from mastarr.models import UserSession

from ..metadata.fake_tmdb import HEAT, FakeTmdb
from .conftest import Users


def test_a_stale_session_is_slid_without_blocking_the_request(users: Users, fake_tmdb: FakeTmdb) -> None:
    fake_tmdb.movies[5002] = {**HEAT, "id": 5002, "title": "Fresh Title", "imdb_id": "tt5002"}  # details still to fetch and store
    admin = users.ids["admin"]
    hour_ago = datetime.now(UTC) - timedelta(hours=1)
    with session_scope() as db:
        db.query(UserSession).filter(UserSession.user_id == admin).update({"last_seen_at": hour_ago})

    started = time.monotonic()
    r = users.use("admin").get("/api/v1/discover/row/trending")
    assert r.status_code == 200, r.text
    assert time.monotonic() - started < 10
    assert "Fresh Title" in {c["title"] for c in r.json()["results"]}
    with session_scope() as db:
        session = db.query(UserSession).filter(UserSession.user_id == admin).one()
        seen = session.last_seen_at if session.last_seen_at.tzinfo else session.last_seen_at.replace(tzinfo=UTC)
        expires = session.expires_at if session.expires_at.tzinfo else session.expires_at.replace(tzinfo=UTC)
    assert seen > hour_ago + timedelta(minutes=50)
    assert expires > datetime.now(UTC) + timedelta(days=29)
