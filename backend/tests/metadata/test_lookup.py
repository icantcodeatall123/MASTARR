"""Add-new search: term parsing (Radarr/Sonarr SkyHookProxySearchFixture terms), enrichment and storage."""

from __future__ import annotations

from datetime import timedelta

import pytest

from mastarr.db import session_scope, utcnow
from mastarr.metadata import lookup, tmdb
from mastarr.metadata.lookup import Term, parse_movie_term, parse_series_term
from mastarr.models import ImdbRatingRow, MovieMetadataRow

from .conftest import set_metadata
from .fake_tmdb import FakeTmdb


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        # SkyHookProxySearchFixture.successful_search
        ("Prometheus", Term("title", "prometheus")),
        ("imdb:tt2527336", Term("imdb", id="tt2527336")),
        ("https://www.imdb.com/title/tt0033467/", Term("imdb", id="tt0033467")),
        ("https://www.themoviedb.org/movie/775-le-voyage-dans-la-lune", Term("tmdb", id=775)),
        # no_search_result: nothing to look up, or a lookup that finds nothing
        ("tmdbid:", Term("none")),
        ("tmdbid: 99999999999999999999", Term("none")),
        ("tmdbid: 0", Term("none")),
        ("tmdbid: -12", Term("none")),
        ("tmdbid:1", Term("tmdb", id=1)),
        ("imdb: tt9805708", Term("imdb", id="tt9805708")),
        ("https://www.themoviedb.org/MALFORMED/775-le-voyage-dans-la-lune", Term("title", "https://wwwthemoviedborg/malformed/775-le-voyage-dans-la-lune")),
        # the release parser: folder names and ids inside them
        ("Heat (1995)", Term("title", "heat", 1995)),
        ("Heat.1995.1080p.BluRay.x264-GRP", Term("title", "heat", 1995)),
        ("Heat (1995) {imdb-tt0113277}", Term("imdb", "heat", 1995, "tt0113277")),
        ("Matrix, The", Term("title", "matrix")),
        ("tt0113277", Term("imdb", id="tt0113277")),
    ],
)
def test_movie_terms(term: str, expected: Term) -> None:
    assert parse_movie_term(term) == expected


@pytest.mark.parametrize(
    ("term", "expected"),
    [
        ("The Simpsons", Term("title", "The Simpsons")),
        ("M*A*S*H", Term("title", "M*A*S*H")),
        ("tvdb:78804", Term("tvdb", id=78804)),
        ("tvdbid:78804", Term("tvdb", id=78804)),
        ("tvdbid: 78804 ", Term("tvdb", id=78804)),
        ("tt0496424", Term("imdb", id="tt0496424")),
        ("tvdbid:", Term("none")),
        ("tvdbid: 99999999999999999999", Term("none")),
        ("tvdbid: 0", Term("none")),
        ("tvdbid: -12", Term("none")),
        ("imdb:tt0903747", Term("imdb", id="tt0903747")),
        ("tmdb:1396", Term("tmdb", id=1396)),
        ("Breaking Bad (2008)", Term("title", "Breaking Bad", 2008)),
        # folder names: ids in Sonarr/Radarr's tag styles, extra tags and repeated years
        ("12 Monkeys (2015) [imdb-tt3148266]", Term("imdb", "12 Monkeys", 2015, "tt3148266")),
        ("Alice in Borderland (2020) (2020) [imdb-tt10795658]", Term("imdb", "Alice in Borderland", 2020, "tt10795658")),
        ("Alien - Earth (2025) [imdb-tt13623632]", Term("imdb", "Alien - Earth", 2025, "tt13623632")),
        ("Breaking Bad (2008) {tvdb-81189}", Term("tvdb", "Breaking Bad", 2008, 81189)),
        ("Breaking Bad [tmdbid-1396]", Term("tmdb", "Breaking Bad", None, 1396)),
        ("Adventure Time (2010) [1080p] [WEB]", Term("title", "Adventure Time", 2010)),
        ("1883 (2021)", Term("title", "1883", 2021)),
    ],
)
def test_series_terms(term: str, expected: Term) -> None:
    assert parse_series_term(term) == expected


def add_rating(tconst: str, rating: float, votes: int) -> None:
    with session_scope() as db:
        db.add(ImdbRatingRow(tconst=tconst, rating=rating, votes=votes))


async def test_movie_lookup_enriches_and_stores(fake_tmdb: FakeTmdb) -> None:
    add_rating("tt0113277", 8.3, 750123)
    [heat] = await lookup.lookup("movie", "Heat (1995)")
    assert heat["title"] == "Heat" and heat["year"] == 1995
    assert heat["certification"] == "R"
    assert heat["ratings"] == {"imdb": {"value": 8.3, "votes": 750123}, "tmdb": {"value": 7.9, "votes": 7200}}
    assert fake_tmdb.paths() == ["/search/movie", "/movie/949"]
    assert fake_tmdb.requests[0].url.params["primary_release_year"] == "1995"
    assert fake_tmdb.requests[1].url.params["append_to_response"] == tmdb.MOVIE_LOOKUP_APPEND
    with session_scope() as db:
        row = db.query(MovieMetadataRow).one()
        assert (row.tmdb_id, row.imdb_rating, row.certification_country) == (949, 8.3, "US")

    # Stored details are reused for a day.
    tmdb.clear_cache()
    await lookup.lookup("movie", "heat")
    assert fake_tmdb.paths()[-1] == "/search/movie"


async def test_stale_or_other_country_details_are_fetched_again(fake_tmdb: FakeTmdb) -> None:
    await lookup.lookup("movie", "heat")
    tmdb.clear_cache()
    set_metadata(certification_country="GB")
    [heat] = await lookup.lookup("movie", "heat")
    assert heat["certification"] == "15"
    with session_scope() as db:
        db.query(MovieMetadataRow).update({MovieMetadataRow.last_info_sync: utcnow() - timedelta(days=2)})
    tmdb.clear_cache()
    await lookup.lookup("movie", "heat")
    assert fake_tmdb.paths().count("/movie/949") == 3


async def test_lookup_by_ids(fake_tmdb: FakeTmdb) -> None:
    assert [m["tmdb_id"] for m in await lookup.lookup("movie", "imdb:tt0113277")] == [949]
    assert [m["tmdb_id"] for m in await lookup.lookup("movie", "tmdb:949")] == [949]
    assert await lookup.lookup("movie", "tmdb:12345") == []
    assert await lookup.lookup("movie", "tmdbid:") == []
    [show] = await lookup.lookup("tv", "tvdb:81189")
    assert (show["tmdb_id"], show["tvdb_id"], show["certification"], show["season_count"]) == (1396, 81189, "TV-MA", 2)
    assert [s["tmdb_id"] for s in await lookup.lookup("tv", "imdb:tt0903747")] == [1396]
    assert "/find/tt0113277" in fake_tmdb.paths() and "/find/81189" in fake_tmdb.paths()


async def test_folder_names_with_ids(fake_tmdb: FakeTmdb) -> None:
    """Library import folders: the id finds the title; an id TMDB doesn't know falls back to the folder's title."""
    assert [s["tmdb_id"] for s in await lookup.lookup("tv", "Breaking Bad (2008) [imdb-tt0903747]")] == [1396]
    assert [s["tmdb_id"] for s in await lookup.lookup("tv", "Breaking Bad (2008) {tvdb-81189}")] == [1396]
    assert [s["tmdb_id"] for s in await lookup.lookup("tv", "Breaking Bad (2008) (2008) [imdb-tt9999999]")] == [1396]
    assert [m["tmdb_id"] for m in await lookup.lookup("movie", "Heat (1995) [imdb-tt9999999]")] == [949]


async def test_year_that_matches_nothing_falls_back_to_the_title(fake_tmdb: FakeTmdb) -> None:
    [heat] = await lookup.lookup("movie", "Heat (1996)")
    assert heat["tmdb_id"] == 949
    assert [r.url.params.get("primary_release_year") for r in fake_tmdb.requests if r.url.path.endswith("/search/movie")] == ["1996", None]


async def test_details_add_cast_and_crew(fake_tmdb: FakeTmdb) -> None:
    heat = await lookup.details("movie", 949)
    assert heat["cast"][0] == {"id": 1158, "name": "Al Pacino", "character": "Lt. Vincent Hanna", "profile_path": "/a.jpg"}
    assert heat["directors"] == ["Michael Mann"]
    # with their TMDB ids, for their pages
    assert heat["director_people"] == [{"id": 638, "name": "Michael Mann"}] and heat["companies"] == [{"id": 508, "name": "Regency Enterprises"}]
    assert heat["tagline"] == "A Los Angeles crime saga"
    assert heat["editor_people"] == [{"id": 1, "name": "Someone"}] and heat["highlights"] == []
    show = await lookup.details("tv", 1396)
    assert show["creators"] == ["Vince Gilligan"] and show["network"] == "AMC"


def test_film_facts_from_the_details_tmdb_sent() -> None:
    raw = {
        "original_language": "fr",
        "spoken_languages": [{"iso_639_1": "fr"}, {"iso_639_1": "en"}, {"iso_639_1": "xx"}],
        "origin_country": ["FR"],
        "production_countries": [{"iso_3166_1": "FR"}, {"iso_3166_1": "DE"}],
        "budget": 10_000_000,
        "revenue": 174_000_000,
        "credits": {
            "crew": [
                {"id": 1, "name": "Bruno Delbonnel", "job": "Director of Photography"},
                {"id": 2, "name": "Yann Tiersen", "job": "Original Music Composer"},
                {"id": 2, "name": "Yann Tiersen", "job": "Music"},
                {"id": 3, "name": "Hervé Schneid", "job": "Editor"},
            ]
        },
        "keywords": {"keywords": [{"name": "aftercreditsstinger"}, {"name": "paris, france"}, {"name": "Based on novel or book"}]},
        "release_dates": {
            "results": [
                {"iso_3166_1": "FR", "release_dates": [{"type": 3, "release_date": "2001-04-25T00:00:00.000Z"}]},
                {"iso_3166_1": "DE", "release_dates": [{"type": 1, "release_date": "2001-04-16T00:00:00.000Z", "note": "Berlin Film Festival "}]},
            ]
        },
    }
    facts = lookup.film_facts("movie", raw)
    assert (facts["original_language"], facts["spoken_languages"], facts["countries"]) == ("fr", ["fr", "en"], ["FR"])
    assert facts["cinematographer_people"] == [{"id": 1, "name": "Bruno Delbonnel"}]
    assert facts["composer_people"] == [{"id": 2, "name": "Yann Tiersen"}] and facts["editor_people"] == [{"id": 3, "name": "Hervé Schneid"}]
    assert (facts["budget"], facts["revenue"]) == (10_000_000, 174_000_000)
    assert facts["premiere"] == {"date": "2001-04-16", "country": "DE", "note": "Berlin Film Festival"}
    assert facts["highlights"] == ["Based on a book", "Post-credits scene"]
    show = lookup.film_facts("tv", {"original_language": "en", "production_countries": [{"iso_3166_1": "US"}], "number_of_episodes": 62, "type": "Scripted", "episode_run_time": [47]})
    assert (show["countries"], show["episode_count"], show["series_kind"], show["episode_runtime"]) == (["US"], 62, "Scripted", 47)
