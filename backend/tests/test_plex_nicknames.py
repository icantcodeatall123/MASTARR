"""Names for Plex users (Server Stats > Users): shown instead of Plex's everywhere stats name people."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import PlexPlayRow, Setting
from mastarr.serverstats.history import ACCOUNTS_KEY


def test_a_plex_user_can_be_renamed_and_named_back(admin_client: TestClient) -> None:
    with session_scope() as db:
        db.add(Setting(key=ACCOUNTS_KEY, value={"7": {"name": "xX_gamer_Xx", "thumb": None}}))
        db.add(PlexPlayRow(id=1, account_id=7, media_type="movie", title="Heat", viewed_at=datetime.now(UTC) - timedelta(days=1)))

    def names() -> list[tuple[str, str]]:
        return [(u["name"], u["plex_name"]) for u in admin_client.get("/api/v1/serverstats/users").json()]

    assert names() == [("xX_gamer_Xx", "xX_gamer_Xx")]
    r = admin_client.put("/api/v1/serverstats/accounts/7/name", json={"name": "  Uncle Bob "})
    assert r.json() == {"id": 7, "name": "Uncle Bob", "plex_name": "xX_gamer_Xx"}
    assert names() == [("Uncle Bob", "xX_gamer_Xx")]
    [play] = admin_client.get("/api/v1/serverstats/history").json()["records"]
    assert play["user"]["name"] == "Uncle Bob"
    admin_client.put("/api/v1/serverstats/accounts/7/name", json={"name": ""})
    assert names() == [("xX_gamer_Xx", "xX_gamer_Xx")]
