"""Reading a user's Plex watchlist.

Ported from Seerr server/api/plextv.test.ts (PlexTvAPI.getWatchlist). The ETag cache cases are skipped: Mastarr doesn't
cache watchlists (each item is processed once instead). Where Seerr returns an empty watchlist for a failed fetch,
Mastarr fails the sync, because an empty watchlist would cancel the user's pending requests.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Iterator

import httpx
import pytest

from mastarr.plex import watchlist
from mastarr.plex.watchlist import WATCHLIST_METADATA_CONCURRENCY, WatchlistError


@pytest.fixture
def mock_plex() -> Iterator[Callable[[Callable[[httpx.Request], object]], None]]:
    def install(handler: Callable[[httpx.Request], object]) -> None:
        async def respond(request: httpx.Request) -> httpx.Response:
            result = handler(request)
            if asyncio.iscoroutine(result):
                result = await result
            return result if isinstance(result, httpx.Response) else httpx.Response(200, json=result)

        watchlist.transport = httpx.MockTransport(respond)

    yield install
    watchlist.transport = None


def watchlist_response(count: int) -> dict:
    return {"MediaContainer": {"totalSize": count, "Metadata": [{"ratingKey": f"rk-{i + 1}"} for i in range(count)]}}


def metadata_response(rating_key: str) -> dict:
    n = rating_key.replace("rk-", "")
    return {"MediaContainer": {"Metadata": [{"ratingKey": rating_key, "type": "movie", "title": f"Movie {n}", "Guid": [{"id": f"tmdb://{n}"}]}]}}


def rating_key(request: httpx.Request) -> str | None:
    path = request.url.path
    return path.split("/library/metadata/")[1] if "/library/metadata/" in path else None


def read() -> list[watchlist.WatchlistItem]:
    return asyncio.run(watchlist.user_watchlist("client", "token"))


def test_a_body_without_media_container_fails_the_sync(mock_plex) -> None:
    mock_plex(lambda request: {"errors": [{"code": 1001, "message": "Unavailable"}]})
    with pytest.raises(WatchlistError):
        read()


def test_a_failed_watchlist_fetch_fails_the_sync(mock_plex) -> None:
    def handler(request: httpx.Request) -> object:
        raise httpx.ConnectError("network down", request=request)

    mock_plex(handler)
    with pytest.raises(httpx.ConnectError):
        read()


def test_limits_concurrent_metadata_requests(mock_plex) -> None:
    in_flight = 0
    max_in_flight = 0

    async def handler(request: httpx.Request) -> object:
        nonlocal in_flight, max_in_flight
        key = rating_key(request)
        if key is None:
            return watchlist_response(12)
        in_flight += 1
        max_in_flight = max(max_in_flight, in_flight)
        await asyncio.sleep(0.02)
        in_flight -= 1
        return metadata_response(key)

    mock_plex(handler)
    assert len(read()) == 12
    assert max_in_flight <= WATCHLIST_METADATA_CONCURRENCY


def test_returns_partial_results_when_individual_metadata_requests_fail(mock_plex) -> None:
    def handler(request: httpx.Request) -> object:
        key = rating_key(request)
        if key is None:
            return watchlist_response(8)
        if int(key.replace("rk-", "")) % 2 == 0:
            raise httpx.ConnectTimeout("connect ETIMEDOUT", request=request)
        return metadata_response(key)

    mock_plex(handler)
    items = read()
    assert len(items) == 4
    assert all(item.tmdb_id % 2 == 1 for item in items)


def test_fails_the_sync_when_metadata_requests_return_auth_errors(mock_plex) -> None:
    mock_plex(lambda request: watchlist_response(3) if rating_key(request) is None else httpx.Response(401))
    with pytest.raises(WatchlistError):
        read()


def test_skips_items_whose_metadata_request_returns_404(mock_plex) -> None:
    mock_plex(lambda request: {"MediaContainer": {"totalSize": 1, "Metadata": [{"ratingKey": "abc"}]}} if rating_key(request) is None else httpx.Response(404))
    assert read() == []


def test_skips_items_whose_metadata_response_contains_no_metadata(mock_plex) -> None:
    def handler(request: httpx.Request) -> object:
        key = rating_key(request)
        if key is None:
            return {"MediaContainer": {"totalSize": 2, "Metadata": [{"ratingKey": "empty"}, {"ratingKey": "good"}]}}
        if key == "empty":
            return {"MediaContainer": {}}
        return {"MediaContainer": {"Metadata": [{"ratingKey": "good", "type": "movie", "title": "Good Movie", "Guid": [{"id": "tmdb://550"}]}]}}

    mock_plex(handler)
    assert read() == [watchlist.WatchlistItem(key="good", media_type="movie", title="Good Movie", tmdb_id=550)]
