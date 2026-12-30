"""Kodi metadata files (mastarr/kodi.py, after Radarr's and Sonarr's XbmcMetadata)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import kodi
from mastarr.db import session_scope
from mastarr.metadata import images
from mastarr.models import EpisodeFileRow, EpisodeRow, MovieFileRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow


@pytest.fixture
def tmdb_images(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    asked: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        asked.append(request.url.path)
        return httpx.Response(200, content=b"JFIF", headers={"content-type": "image/jpeg"})

    monkeypatch.setattr(images, "transport", httpx.MockTransport(handler))
    return asked


def test_a_movie(admin_client: TestClient, tmp_path: Path, tmdb_images: list[str]) -> None:
    folder = tmp_path / "Heat (1995)"
    folder.mkdir()
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=949, imdb_id="tt0113277", title="Heat", original_title="Heat", year=1995, status="released", runtime=170,
                                genres=["Crime", "Drama"], imdb_rating=8.3, imdb_votes=700000, tmdb_rating=7.9, tmdb_votes=6000, poster_path="/p.jpg",
                                backdrop_path="/b.jpg", certification="R", in_cinemas=date(1995, 12, 15), collection_title=None,
                                top_cast=[{"name": "Al Pacino", "character": "Vincent Hanna", "profile_path": "/al.jpg"}])  # fmt: skip
        db.add(meta)
        db.flush()
        movie = MovieRow(movie_metadata_id=meta.id, path=str(folder), root_folder_path=str(tmp_path), quality_profile_id=None, added=datetime.now(UTC))
        db.add(movie)
        db.flush()
        file = MovieFileRow(movie_id=movie.id, relative_path="Heat (1995).mkv", size=1, quality={"quality": {"id": 7, "name": "Bluray-1080p"}})
        db.add(file)
        db.flush()
        movie.movie_file_id = file.id
        movie_id = movie.id
    assert asyncio.run(kodi.write_movie(movie_id))
    nfo = (folder / "Heat (1995).nfo").read_text(encoding="utf-8")
    assert "<title>Heat</title>" in nfo and '<uniqueid type="tmdb" default="true">949</uniqueid>' in nfo and '<uniqueid type="imdb">tt0113277</uniqueid>' in nfo
    assert '<rating name="imdb" max="10" default="true">' in nfo and "<mpaa>R</mpaa>" in nfo and "<premiered>1995-12-15</premiered>" in nfo
    assert "<name>Al Pacino</name>" in nfo and "<watched>false</watched>" in nfo
    assert (folder / "poster.jpg").read_bytes() == b"JFIF" and (folder / "fanart.jpg").exists()
    assert tmdb_images == ["/t/p/original/p.jpg", "/t/p/original/b.jpg"]

    # Kodi's watched mark survives a rewrite; artwork already there isn't fetched again
    (folder / "Heat (1995).nfo").write_text(nfo.replace("<watched>false</watched>", "<watched>true</watched>"), encoding="utf-8")
    asyncio.run(kodi.write_movie(movie_id))
    assert "<watched>true</watched>" in (folder / "Heat (1995).nfo").read_text(encoding="utf-8")
    assert len(tmdb_images) == 2


def test_a_series(admin_client: TestClient, tmp_path: Path, tmdb_images: list[str]) -> None:
    folder = tmp_path / "Breaking Bad"
    with session_scope() as db:
        meta = SeriesMetadataRow(tmdb_id=1396, tvdb_id=81189, imdb_id="tt0903747", title="Breaking Bad", year=2008, status="ended", runtime=47,
                                 genres=["Drama"], network="AMC", first_aired=date(2008, 1, 20), last_aired=date(2013, 9, 29), poster_path="/p.jpg",
                                 seasons=[{"season_number": 0, "poster_path": "/s0.jpg"}, {"season_number": 1, "poster_path": "/s1.jpg"}])  # fmt: skip
        db.add(meta)
        db.flush()
        series = SeriesRow(series_metadata_id=meta.id, path=str(folder), root_folder_path=str(tmp_path), added=datetime.now(UTC))
        db.add(series)
        db.flush()
        file = EpisodeFileRow(series_id=series.id, season_number=1, relative_path="Season 1/S01E01E02.mkv", size=1, quality={"quality": {"id": 4, "name": "HDTV-720p"}})
        db.add(file)
        db.flush()
        db.add_all([EpisodeRow(series_id=series.id, season_number=1, episode_number=n, title=f"Ep {n}", air_date=date(2008, 1, 20), episode_file_id=file.id) for n in (1, 2)])
        series_id = series.id
    assert asyncio.run(kodi.write_series(series_id))
    show = (folder / "tvshow.nfo").read_text(encoding="utf-8")
    assert '<uniqueid type="tvdb" default="true">81189</uniqueid>' in show and "<enddate>2013-09-29</enddate>" in show and "<studio>AMC</studio>" in show
    episode = (folder / "Season 1" / "S01E01E02.nfo").read_text(encoding="utf-8")
    assert episode.count("<episodedetails>") == 2 and "<title>Ep 2</title>" in episode
    assert (folder / "season01-poster.jpg").exists() and (folder / "season-specials-poster.jpg").exists() and (folder / "poster.jpg").exists()
    assert not (folder / "fanart.jpg").exists()  # no backdrop on TMDB


def test_off_by_default(admin_client: TestClient) -> None:
    with session_scope() as db:
        assert kodi.enabled(db) is False
