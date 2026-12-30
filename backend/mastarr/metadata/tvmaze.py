"""Episode air times from TVmaze (spec: episodes appear at their air time).

TMDB only has air dates, so the calendar would show every episode as an all-day event. TVmaze's free API (no key) has
each episode's `airstamp` (UTC); Sonarr's own metadata service mixes TVmaze data in the same way (Series.TvMazeId).
Shows are found by TVDB id, then IMDb id (/lookup/shows), and the id is kept on series_metadata.tvmaze_id.
TODO(ref): Sonarr gets air times from SkyHook (TVDB + TVmaze); only the air time is taken from TVmaze here.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, date, datetime
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.httpclient import SharedClient
from mastarr.core.tls import ssl_context

log = logging.getLogger(__name__)

BASE_URL = "https://api.tvmaze.com"
# TVmaze allows 20 calls per 10 seconds per IP.
MIN_INTERVAL = 0.5

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None
sleep = asyncio.sleep

_next_slot = 0.0


class TvMazeError(Exception):
    pass


async def _get(client: httpx.AsyncClient, path: str, params: dict[str, Any] | None = None) -> Any:
    global _next_slot
    # Each call takes the next free slot before awaiting, so concurrent refreshes stay spaced out without a lock.
    now = time.monotonic()
    start = max(now, _next_slot)
    _next_slot = start + MIN_INTERVAL
    if start > now:
        await sleep(start - now)
    response = await client.get(path, params=params)
    if response.status_code == 404:
        return None
    if response.status_code == 429:
        raise TvMazeError("TVmaze rate limit reached")
    response.raise_for_status()
    return response.json()


_clients = SharedClient(
    lambda: httpx.AsyncClient(
        base_url=BASE_URL,
        transport=transport,
        verify=ssl_context(),
        timeout=20.0,
        follow_redirects=True,
        headers={"User-Agent": f"Mastarr/{__version__}"},
    )
)


def _airstamp(value: Any) -> datetime | None:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(UTC) if parsed.tzinfo else parsed.replace(tzinfo=UTC)


async def air_times(tvmaze_id: int | None, tvdb_id: int | None, imdb_id: str | None) -> tuple[int | None, dict[tuple[int, int], tuple[date | None, datetime]]]:
    """The show's TVmaze id and (season, episode) -> (TVmaze air date, air time in UTC). Never raises."""
    try:
        client = _clients.get(transport)
        show_id = tvmaze_id
        if show_id is None:
            lookups = [("thetvdb", tvdb_id), ("imdb", imdb_id)]
            for key, value in lookups:
                if value:
                    show = await _get(client, "/lookup/shows", {key: value})
                    if show and show.get("id"):
                        show_id = int(show["id"])
                        break
        if show_id is None:
            return None, {}
        episodes = await _get(client, f"/shows/{show_id}/episodes", {"specials": 1}) or []
    except (httpx.HTTPError, TvMazeError, ValueError) as e:
        log.warning("Couldn't get air times from TVmaze: %s", e)
        return tvmaze_id, {}
    out: dict[tuple[int, int], tuple[date | None, datetime]] = {}
    for e in episodes:
        season, number, stamp = e.get("season"), e.get("number"), _airstamp(e.get("airstamp"))
        if season is None or number is None or stamp is None:
            continue
        airdate = e.get("airdate")
        out[(int(season), int(number))] = (date.fromisoformat(airdate) if airdate else None, stamp)
    return show_id, out
