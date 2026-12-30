"""Server Stats' titles link to their pages (`mastarr.serverstats.links`): a library movie by Plex's rating key or its
title, nothing for what Mastarr can't place."""

from __future__ import annotations

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import MediaRow
from mastarr.serverstats.links import Links

from .test_api import add_heat, api, fakes, settle  # noqa: F401 (fixtures)


def test_plays_link_to_the_library_page(api: TestClient) -> None:  # noqa: F811
    heat = add_heat(api)
    settle(api)
    with session_scope() as db:
        row = db.query(MediaRow).filter_by(media_type="movie", tmdb_id=949).one_or_none() or MediaRow(media_type="movie", tmdb_id=949)
        row.rating_key = "4242"
        db.add(row)
    with session_scope() as db:
        links = Links(db)
        expected = {"media_type": "movie", "tmdb_id": 949, "library_id": heat["id"]}
        assert links.movie("heat ") == expected  # by title, however Plex cased it
        assert links.movie("Something Else", "4242") == expected  # Plex's rating key first
        assert links.play("movie", "Heat") == expected
        assert links.play("episode", "Pilot", "No Such Show") is None
        assert links.play("track", "Heat") is None
        assert links.link("tv", 1396) == {"media_type": "tv", "tmdb_id": 1396, "library_id": None}  # not in the library: its title page


def test_an_episode_links_to_its_show_by_rating_key_or_bare_title(api: TestClient) -> None:  # noqa: F811
    from mastarr.models import SeriesMetadataRow, SeriesRow

    with session_scope() as db:
        meta = SeriesMetadataRow(tmdb_id=95480, title="The Diplomat", year=2023, status="continuing")
        db.add(meta)
        db.flush()
        series = SeriesRow(series_metadata_id=meta.id, path="/tv/The Diplomat", root_folder_path="/tv")
        db.add(series)
        db.add(MediaRow(media_type="tv", tmdb_id=95480, rating_key="77"))
        db.flush()
        series_id = series.id
    with session_scope() as db:
        links = Links(db)
        expected = {"media_type": "tv", "tmdb_id": 95480, "library_id": series_id}
        assert links.play("episode", "The Typo", "Something Plex Renamed", "1001", "77") == expected  # the show's rating key
        assert links.play("episode", "The Typo", "The Diplomat (US)") == expected  # Plex's "(US)" left off
        assert links.show("The Diplomat (2023)") == expected
        assert links.show("Diplomat") is None
