"""TMDB client (auth, cache, retries) and the details -> metadata mapping."""

from __future__ import annotations

from datetime import date

import httpx
import pytest

from mastarr.metadata import mapping, tmdb
from mastarr.metadata.tmdb import Tmdb, TmdbAuthError, key_type

from .fake_tmdb import BREAKING_BAD, HEAT, V3_KEY, V4_TOKEN, FakeTmdb


def test_key_type_detection() -> None:
    assert key_type(V3_KEY) == "v3"
    assert key_type(V4_TOKEN) == "v4"
    assert key_type(f"  {V4_TOKEN}\n") == "v4"


async def test_v3_key_goes_in_the_query_and_v4_in_a_bearer_header() -> None:
    v3 = FakeTmdb(V3_KEY)
    tmdb.transport = httpx.MockTransport(v3)
    await Tmdb(V3_KEY).configuration()
    assert v3.requests[0].url.params["api_key"] == V3_KEY and "authorization" not in v3.requests[0].headers

    v4 = FakeTmdb(V4_TOKEN)
    tmdb.transport = httpx.MockTransport(v4)
    await Tmdb(V4_TOKEN).configuration()
    assert v4.requests[0].headers["authorization"] == f"Bearer {V4_TOKEN}" and "api_key" not in v4.requests[0].url.params


async def test_bad_key_and_missing_key() -> None:
    tmdb.transport = httpx.MockTransport(FakeTmdb(V3_KEY))
    with pytest.raises(TmdbAuthError, match="rejected the API key"):
        await Tmdb("f" * 32).configuration()
    with pytest.raises(TmdbAuthError, match="No TMDB API key"):
        Tmdb("  ")


async def test_responses_are_cached_and_429_is_retried() -> None:
    fake = FakeTmdb()
    tmdb.transport = httpx.MockTransport(fake)
    client = Tmdb(V3_KEY)
    fake.throttle_once = True
    first = await client.movie(949)
    second = await client.movie(949)
    assert first == second
    assert fake.paths() == ["/movie/949", "/movie/949"]  # the 429, then the retry; the second call came from the cache


async def test_errors_never_contain_the_key() -> None:
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    tmdb.transport = httpx.MockTransport(boom)
    with pytest.raises(tmdb.TmdbError) as e:
        await Tmdb(V3_KEY).search_movies("heat")
    assert V3_KEY not in str(e.value)


def test_movie_mapping() -> None:
    values = mapping.movie_values(HEAT, "US")
    assert values["imdb_id"] == "tt0113277"
    assert values["certification"] == "R"  # the first US release date with a certification (Seerr)
    assert values["in_cinemas"] == date(1995, 12, 15)
    assert values["physical_release"] == date(1996, 6, 4)
    assert values["digital_release"] == date(2010, 1, 1)  # none in the US: the earliest anywhere
    assert values["status"] == "released"
    assert values["year"] == 1995 and values["runtime"] == 170
    assert values["genres"] == ["Action", "Crime", "Drama"]
    assert values["youtube_trailer_id"] == "2GfZl4kuVNI"  # official trailer first
    assert values["studio"] == "Regency Enterprises"
    assert values["keywords"] == ["heist"] and "recommendations" not in values  # Similar fetches them when asked
    assert values["clean_title"] == "heat"
    assert mapping.movie_values(HEAT, "GB")["certification"] == "15"
    assert mapping.movie_values(HEAT, "FR")["certification"] is None


def test_lookup_payload_leaves_keywords_alone() -> None:
    lookup_payload = {k: v for k, v in HEAT.items() if k not in ("keywords", "recommendations")}
    assert "keywords" not in mapping.movie_values(lookup_payload, "US")


@pytest.mark.parametrize(
    ("in_cinemas", "digital", "physical", "expected"),
    [
        (None, None, None, "announced"),
        (date(2026, 12, 1), None, None, "announced"),
        (date(2026, 10, 1), None, None, "inCinemas"),
        (date(2026, 1, 1), None, None, "released"),  # more than 90 days in cinemas without other dates
        (date(2026, 10, 1), date(2026, 10, 20), None, "released"),
        (date(2026, 10, 1), date(2026, 11, 20), None, "inCinemas"),
        (None, None, date(2026, 10, 22), "released"),
    ],
)
def test_movie_status_follows_radarr(in_cinemas: date | None, digital: date | None, physical: date | None, expected: str) -> None:
    assert mapping.movie_status(in_cinemas, digital, physical, today=date(2026, 10, 22)) == expected


def test_series_mapping() -> None:
    values = mapping.series_values(BREAKING_BAD, "US")
    assert (values["tvdb_id"], values["imdb_id"]) == (81189, "tt0903747")
    assert values["certification"] == "TV-MA"
    assert values["status"] == "ended"
    assert values["runtime"] == 55  # no episode_run_time: the last episode's
    assert values["network"] == "AMC"
    assert [s["season_number"] for s in values["seasons"]] == [0, 1, 2]
    assert values["first_aired"] == date(2008, 1, 20)


@pytest.mark.parametrize(
    ("status", "first", "expected"),
    [("Returning Series", "2020-01-01", "continuing"), ("Canceled", "2020-01-01", "ended"), ("In Production", None, "upcoming"), ("Planned", "2027-03-01", "upcoming")],
)
def test_series_status(status: str, first: str | None, expected: str) -> None:
    assert mapping.series_status({"status": status, "first_air_date": first}, today=date(2026, 10, 22)) == expected
