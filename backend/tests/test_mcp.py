"""The MCP server at /mcp (mastarr/mcp.py): auth, the JSON-RPC handshake, and tools going through the API."""

from __future__ import annotations

import json
from typing import Any

import pytest
from fastapi.testclient import TestClient
from mastarr import settings
from mastarr.db import session_scope
from mastarr.settings.sections import GeneralSettings


@pytest.fixture
def key(admin_client: TestClient) -> str:
    with session_scope() as db:
        return settings.get(db, GeneralSettings).api_key


def rpc(
    client: TestClient,
    key: str,
    method: str,
    params: dict[str, Any] | None = None,
    msg_id: int = 1,
) -> dict[str, Any]:
    r = client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": msg_id, "method": method, "params": params or {}},
        headers={"X-Api-Key": key},
    )
    assert r.status_code == 200, r.text
    return r.json()


def call(client: TestClient, key: str, tool: str, **arguments: Any) -> tuple[bool, Any]:
    result = rpc(client, key, "tools/call", {"name": tool, "arguments": arguments})[
        "result"
    ]
    text = result["content"][0]["text"]
    try:
        return result["isError"], json.loads(text)
    except ValueError:
        return result["isError"], text


def test_needs_the_api_key(admin_client: TestClient, key: str) -> None:
    assert (
        admin_client.post(
            "/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"}
        ).status_code
        == 401
    )
    assert (
        admin_client.post(
            "/mcp",
            json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
            headers={"X-Api-Key": "wrong"},
        ).status_code
        == 401
    )
    bearer = admin_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "id": 1, "method": "ping"},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert bearer.status_code == 200 and bearer.json() == {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {},
    }


def test_handshake(admin_client: TestClient, key: str) -> None:
    r = admin_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "test", "version": "1"},
            },
        },
        headers={"X-Api-Key": key},
    )
    assert r.status_code == 200
    assert r.headers.get("Mcp-Session-Id")
    result = r.json()["result"]
    assert result["protocolVersion"] == "2025-06-18"
    assert result["serverInfo"]["name"] == "mastarr"
    assert "tools" in result["capabilities"]
    # an unknown version gets the newest one; a notification gets 202 and no body
    assert (
        rpc(admin_client, key, "initialize", {"protocolVersion": "1999-01-01"})[
            "result"
        ]["protocolVersion"]
        == "2025-06-18"
    )
    note = admin_client.post(
        "/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"X-Api-Key": key},
    )
    assert note.status_code == 202
    assert admin_client.get("/mcp", headers={"X-Api-Key": key}).status_code == 405
    assert rpc(admin_client, key, "no/such/method")["error"]["code"] == -32601


def test_tools_list(admin_client: TestClient, key: str) -> None:
    tools = {
        t["name"]: t for t in rpc(admin_client, key, "tools/list")["result"]["tools"]
    }
    for name in (
        "library_search",
        "get_title",
        "lookup",
        "add_title",
        "edit_titles",
        "title_action",
        "delete_titles",
        "queue",
        "wanted",
        "status",
        "api_routes",
        "api_request",
    ):
        assert name in tools
        assert tools[name]["inputSchema"]["type"] == "object"
    assert tools["delete_titles"]["annotations"]["destructiveHint"] is True
    assert tools["library_search"]["annotations"]["readOnlyHint"] is True


def test_tools_go_through_the_api(admin_client: TestClient, key: str) -> None:
    failed, found = call(admin_client, key, "library_search", query="anything")
    assert not failed
    assert found["movies"]["total_in_library"] == 0 and found["series"]["matched"] == 0

    failed, options = call(admin_client, key, "library_options", media_type="movie")
    assert not failed and options["quality_profiles"], options

    failed, routes = call(admin_client, key, "api_routes", filter="qualityprofile")
    assert not failed and any(
        r.startswith("GET /qualityprofile") for r in routes["routes"]
    )
    failed, route = call(admin_client, key, "api_routes", path="/movie/editor")
    assert not failed and set(route["methods"]) == {"put", "delete"}
    assert "movie_ids" in json.dumps(route["methods"]["put"]["body"])

    failed, profiles = call(
        admin_client,
        key,
        "api_request",
        method="GET",
        path="/qualityprofile",
        query={"media_type": "movie"},
    )
    assert not failed and profiles[0]["id"] == options["quality_profiles"][0]["id"]

    failed, status = call(admin_client, key, "status")
    assert not failed and status["system"]["version"]


def test_errors_come_back_as_tool_errors(admin_client: TestClient, key: str) -> None:
    failed, text = call(admin_client, key, "get_title", media_type="movie", id=999)
    assert failed and "404" in text
    failed, text = call(admin_client, key, "api_request", method="GET", path="/events")
    assert failed and "can't be called" in text
    failed, text = call(admin_client, key, "edit_titles", media_type="movie", ids=[1])
    assert failed and "Say what to change" in text
    failed, text = call(admin_client, key, "library_search", media_type="music")
    assert failed and "media_type" in text
    assert (
        rpc(admin_client, key, "tools/call", {"name": "nope"})["error"]["code"]
        == -32602
    )


def test_title_matching() -> None:
    from mastarr.mcp import _matches

    films = [{"id": i + 1, "title": f"Sample Film {i}", "year": 1980 + i % 40, "tmdb_id": 900000 + i} for i in range(60)]
    assert [f["title"] for f in films if _matches(f, "sample film 1")] == ["Sample Film 1"]
    assert [f["title"] for f in films if _matches(f, "film 1985")] == ["Sample Film 5", "Sample Film 45"]
    assert _matches({"title": "The Lord of the Rings: The Two Towers", "year": 2002}, "two tow")
    assert not _matches({"title": "Alien", "year": 1979}, "aliens")
    assert _matches({"title": "Alien", "year": 1979, "tmdb_id": 348}, "348")
    assert _matches({"title": "Alien", "imdb_id": "tt0078748"}, "TT0078748")
