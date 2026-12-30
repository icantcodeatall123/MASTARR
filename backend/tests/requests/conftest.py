from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr.auth.deps import Principal, current_principal
from mastarr.auth.permissions import Permission
from mastarr.core import crypto
from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.metadata import tmdb
from mastarr.models import User
from mastarr.plex import plextv, server, watchlist
from mastarr.plex import service as plex

from ..metadata.fake_tmdb import V3_KEY, FakeTmdb
from ..plex.fakes import OWNER_TOKEN, FakePlexServer, FakePlexTv


class Users:
    """One TestClient as the signed-in admin, or acting as another user. Nobody but the admin signs in to Mastarr: the
    others' requests come from their Plex watchlists, under their own permissions, quotas and content rules, which
    `use(name)` exercises through the API by standing in for that user (as a watchlist sync acts for them)."""

    def __init__(self, client: TestClient) -> None:
        self.client = client
        self.ids: dict[str, int] = {}
        with session_scope() as db:
            self.ids["admin"] = db.query(User).filter_by(username="admin").one().id

    def add(self, name: str, permissions: int, plex_id: int | None = None, **fields: Any) -> int:
        with session_scope() as db:
            user = User(user_type="plex", plex_id=plex_id, plex_username=name, permissions=permissions, **fields)
            db.add(user)
            db.flush()
            self.ids[name] = user.id
        return self.ids[name]

    def use(self, name: str) -> TestClient:
        overrides = self.client.app.dependency_overrides
        if name == "admin":
            overrides.pop(current_principal, None)
            return self.client
        user_id = self.ids[name]

        def acting() -> Principal:
            with session_scope() as db:
                user = db.get(User, user_id)
                assert user is not None
                db.expunge(user)
            return Principal(user=user, permissions=user.permissions)

        overrides[current_principal] = acting
        return self.client


@pytest.fixture
def fake_tmdb() -> FakeTmdb:
    return FakeTmdb()


@pytest.fixture
def plex_tv() -> FakePlexTv:
    return FakePlexTv()


@pytest.fixture
def users(admin_client: TestClient, config_dir: Path, monkeypatch: pytest.MonkeyPatch, fake_tmdb: FakeTmdb, plex_tv: FakePlexTv, tmp_path: Path) -> Iterator[Users]:
    monkeypatch.setenv("TMDB_API_KEY", V3_KEY)
    get_env.cache_clear()
    tmdb.clear_cache()
    tmdb.reset_rate_limiter()
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(fake_tmdb))
    monkeypatch.setattr(plextv, "transport", httpx.MockTransport(plex_tv))
    monkeypatch.setattr(server, "transport", httpx.MockTransport(FakePlexServer()))
    for media_type in ("movie", "tv"):
        root = tmp_path / "media" / media_type
        root.mkdir(parents=True)
        assert admin_client.post("/api/v1/rootfolder", json={"path": str(root), "media_type": media_type}).status_code == 201
    yield Users(admin_client)
    admin_client.app.dependency_overrides.pop(current_principal, None)
    monkeypatch.setattr(watchlist, "transport", None)


def link_owner(users: Users) -> None:
    """The admin's Plex account and server, as Settings > Plex leaves them."""
    with session_scope() as db:
        admin = db.get(User, users.ids["admin"])
        assert admin is not None
        admin.plex_id, admin.plex_username, admin.plex_token, admin.email = 1001, "owner", crypto.encrypt(OWNER_TOKEN), "owner@example.com"
        value = plex.plex_settings(db)
        plex.save(db, value.model_copy(update={"owner_user_id": admin.id, "machine_id": "machine-1", "server_url": "http://192.168.1.10:32400", "name": "Home Server"}))


def settle(client: TestClient, timeout: float = 20) -> None:
    deadline = time.monotonic() + timeout
    while any(c["status"] in ("queued", "started") for c in client.get("/api/v1/command").json()):
        if time.monotonic() > deadline:
            raise AssertionError("Commands still running")
        time.sleep(0.05)


REQUESTER = int(Permission.REQUEST_MOVIE | Permission.REQUEST_TV)
