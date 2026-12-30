"""Series of the same name get folders of their own: the default series folder carries the year and TMDB's id."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mastarr.decisions.tv.models import Series
from mastarr.organizer.tv_naming import EpisodeFileNameBuilder, TvNamingConfig
from mastarr.settings import sections

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import tv_root
from .test_api import add_series

DEFAULT = "{Series TitleYear} {tmdb-{TmdbId}}"


def test_same_titles_get_their_own_folders() -> None:
    builder = EpisodeFileNameBuilder(TvNamingConfig(series_folder_format=DEFAULT))
    folders = {
        builder.get_series_folder(Series(title="Battlestar Galactica", year=year, tmdb_id=tmdb_id))
        for year, tmdb_id in ((1978, 501), (2003, 71365), (2004, 1972))
    }
    assert folders == {"Battlestar Galactica (1978) {tmdb-501}", "Battlestar Galactica (2003) {tmdb-71365}", "Battlestar Galactica (2004) {tmdb-1972}"}
    ids = EpisodeFileNameBuilder(TvNamingConfig(series_folder_format="{Series Title} [imdbid-{ImdbId}] [tvdbid-{TvdbId}]"))
    assert ids.get_series_folder(Series(title="Battlestar Galactica", year=2004, tvdb_id=73545, imdb_id="tt0407362")) == "Battlestar Galactica [imdbid-tt0407362] [tvdbid-73545]"


def test_a_new_series_gets_the_default_folder(api: TestClient, qbit: FakeQBittorrent, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sections, "SERIES_FOLDER_FORMAT", DEFAULT)
    assert sections.TvNamingSettings().series_folder_format == DEFAULT
    series = add_series(api)
    assert series["path"] == str(tv_root(api) / "Breaking Bad (2008) {tmdb-1396}")
