"""Radarr and Sonarr IndexerTests/NewznabTests/NewznabRequestGeneratorFixture.

Assertions are made on the rendered Torznab URL, as the C# tests check `Url.Query`/`Url.FullUri`.
Sonarr's anime tests are skipped: anime search is deferred (spec), see docs/PORTING.md.
"""

from __future__ import annotations

from datetime import date

import pytest

from mastarr.indexers.generators import (
    DailyEpisodeSearchCriteria,
    GeneratorSettings,
    IndexerPageableRequestChain,
    MovieInfo,
    MovieSearchCriteria,
    NewznabCapabilities,
    NewznabRequestGenerator,
    SeasonSearchCriteria,
    SeriesInfo,
    SingleEpisodeSearchCriteria,
)
from mastarr.indexers.settings import TorznabSettings
from mastarr.indexers.torznab import render_url

TORZNAB = TorznabSettings(base_url="http://127.0.0.1:1234/", api_key="abcd")


def url(chain: IndexerPageableRequestChain, tier: int = 0, index: int = 0) -> str:
    request = chain.get_tier(tier)[index].first()
    assert request is not None
    return render_url(TORZNAB, request)


def first(chain: IndexerPageableRequestChain) -> str:
    request = chain.get_all_tiers()[0].first()
    assert request is not None
    return render_url(TORZNAB, request)


# -- Radarr --------------------------------------------------------------------------------------------


@pytest.fixture
def caps() -> NewznabCapabilities:
    return NewznabCapabilities()


@pytest.fixture
def movie_settings() -> GeneratorSettings:
    return GeneratorSettings(movie_categories=[1, 2])


@pytest.fixture
def movie_subject(movie_settings: GeneratorSettings, caps: NewznabCapabilities) -> NewznabRequestGenerator:
    return NewznabRequestGenerator(movie_settings, lambda: caps)


@pytest.fixture
def movie_criteria() -> MovieSearchCriteria:
    return MovieSearchCriteria(MovieInfo(imdb_id="tt0076759", title="Star Wars", year=1977, tmdb_id=11), scene_titles=["Star Wars"])


def test_movie_should_use_all_categories_for_feed(movie_subject: NewznabRequestGenerator) -> None:
    results = movie_subject.get_recent_movie_requests()
    assert len(results.get_all_tiers()) == 1
    assert "&cat=1,2&" in first(results)


def test_movie_should_not_have_duplicate_categories(movie_subject: NewznabRequestGenerator, movie_settings: GeneratorSettings) -> None:
    movie_settings.movie_categories = [1, 2, 2, 3]
    results = movie_subject.get_recent_movie_requests()
    assert len(results.get_all_tiers()) == 1
    assert "&cat=1,2,3&" in first(results)


def test_movie_should_return_subsequent_pages(movie_subject: NewznabRequestGenerator, movie_criteria: MovieSearchCriteria) -> None:
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_all_tiers()) == 2
    pages = [render_url(TORZNAB, r) for r in list(results.get_all_tiers()[0])[:3]]
    assert "&offset=0&" in pages[0]
    assert "&offset=100&" in pages[1]
    assert "&offset=200&" in pages[2]


def test_movie_should_not_get_unlimited_pages(movie_subject: NewznabRequestGenerator, movie_criteria: MovieSearchCriteria) -> None:
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_all_tiers()) == 2
    assert len(list(results.get_all_tiers()[0])) < 500


def test_movie_should_not_search_by_imdbid_if_not_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q"]
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_all_tiers()) == 1
    page = first(results)
    assert "imdbid=0076759" not in page
    assert "q=Star" in page


def test_movie_should_search_by_imdbid_if_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "imdbid"]
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_tier(0)) == 1
    assert "imdbid=0076759" in first(results)


def test_movie_should_search_by_tmdbid_if_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "tmdbid"]
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_tier(0)) == 1
    assert "tmdbid=11" in first(results)


def test_movie_should_prefer_search_by_tmdbid_if_rid_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "tmdbid", "imdbid"]
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_tier(0)) == 1
    page = first(results)
    assert "tmdbid=11" in page
    assert "imdbid=0076759" not in page


def test_movie_should_use_aggregrated_id_search_if_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "tmdbid", "imdbid"]
    caps.movie_aggregate_id_search = True
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert len(results.get_tier(0)) == 1
    page = url(results)
    assert "tmdbid=11" in page
    assert "imdbid=0076759" in page


def test_movie_should_not_use_aggregrated_id_search_if_no_ids_supported(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q"]
    caps.movie_aggregate_id_search = True  # Turns true if indexer supplies supportedParams.
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert results.tiers == 1
    assert len(results.get_tier(0)) == 1
    assert "q=" in url(results)


def test_movie_should_not_use_aggregrated_id_search_if_no_ids_are_known(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "imdbid"]
    caps.movie_aggregate_id_search = True
    movie_criteria.movie.imdb_id = None
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert "q=" in url(results)


def test_movie_should_fallback_to_q(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q", "tmdbid", "imdbid"]
    caps.movie_aggregate_id_search = True
    results = movie_subject.get_movie_search_requests(movie_criteria)
    assert results.tiers == 2
    page = url(results, tier=1)
    assert "tmdbid=11" not in page
    assert "imdbid=0076759" not in page
    assert "q=" in page


def test_movie_should_encode_raw_title(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities) -> None:
    caps.supported_movie_search_parameters = ["q"]
    caps.text_search_engine = "raw"
    criteria = MovieSearchCriteria(MovieInfo(title="Some Movie & Title: Words", year=2021, tmdb_id=123), scene_titles=["Some Movie & Title: Words"])
    page = url(movie_subject.get_movie_search_requests(criteria))
    assert "q=Some%20Movie%20%26%20Title%3A%20Words" in page
    assert " & " not in page
    assert "%26" in page


def test_movie_should_use_clean_title_and_encode(movie_subject: NewznabRequestGenerator, caps: NewznabCapabilities) -> None:
    caps.supported_movie_search_parameters = ["q"]
    caps.text_search_engine = "sphinx"
    criteria = MovieSearchCriteria(MovieInfo(title="Some Movie & Title: Words", year=2021, tmdb_id=123), scene_titles=["Some Movie & Title: Words"])
    page = url(movie_subject.get_movie_search_requests(criteria))
    assert "q=Some%20Movie%20and%20Title%20Words%202021" in page
    assert "and" in page
    assert " & " not in page
    assert "%26" not in page


def test_movie_remove_year_setting(movie_subject: NewznabRequestGenerator, movie_settings: GeneratorSettings, caps: NewznabCapabilities, movie_criteria: MovieSearchCriteria) -> None:
    caps.supported_movie_search_parameters = ["q"]
    movie_settings.remove_year = True
    assert url(movie_subject.get_movie_search_requests(movie_criteria)).endswith("&q=Star%20Wars")


# -- Sonarr --------------------------------------------------------------------------------------------


@pytest.fixture
def tv_settings() -> GeneratorSettings:
    return GeneratorSettings(tv_categories=[1, 2], anime_categories=[3, 4])


@pytest.fixture
def tv_subject(tv_settings: GeneratorSettings, caps: NewznabCapabilities) -> NewznabRequestGenerator:
    return NewznabRequestGenerator(tv_settings, lambda: caps)


def _series() -> SeriesInfo:
    return SeriesInfo(title="Monkey Island", tv_rage_id=10, tvdb_id=20, tv_maze_id=30, imdb_id="t40", tmdb_id=50)


@pytest.fixture
def episode() -> SingleEpisodeSearchCriteria:
    return SingleEpisodeSearchCriteria(_series(), ["Monkey Island"], season_number=1, episode_number=2)


@pytest.fixture
def season() -> SeasonSearchCriteria:
    return SeasonSearchCriteria(_series(), ["Monkey Island"], season_number=1)


def test_tv_should_use_all_categories_for_feed(tv_subject: NewznabRequestGenerator) -> None:
    results = tv_subject.get_recent_tv_requests()
    assert len(results.get_all_tiers()) == 1
    assert "&cat=1,2,3,4&" in first(results)


def test_tv_should_not_have_duplicate_categories(tv_subject: NewznabRequestGenerator, tv_settings: GeneratorSettings) -> None:
    tv_settings.tv_categories = [1, 2, 3]
    results = tv_subject.get_recent_tv_requests()
    assert len(results.get_all_tiers()) == 1
    assert "&cat=1,2,3,4&" in first(results)


def test_tv_should_not_search_by_rid_if_not_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_all_tiers()) == 1
    page = first(results)
    assert "rid=10" not in page
    assert "q=Monkey" in page


def test_tv_should_search_by_rid_if_supported(tv_subject: NewznabRequestGenerator, episode: SingleEpisodeSearchCriteria) -> None:
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_tier(0)) == 1
    assert "rid=10" in first(results)


def test_tv_should_not_search_by_tvdbid_if_not_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_tier(0)) == 1
    page = first(results)
    assert "rid=10" not in page
    assert "q=Monkey" in page


@pytest.mark.parametrize(
    ("param", "expected"),
    [("tvdbid", "tvdbid=20"), ("tvmazeid", "tvmazeid=30"), ("imdbid", "imdbid=t40"), ("tmdbid", "tmdbid=50")],
)
def test_tv_should_search_by_id_if_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria, param: str, expected: str) -> None:
    caps.supported_tv_search_parameters = ["q", param, "season", "ep"]
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_tier(0)) == 1
    assert expected in first(results)


def test_tv_should_prefer_search_by_tvdbid_if_rid_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "tvdbid", "rid", "season", "ep"]
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_tier(0)) == 1
    page = first(results)
    assert "tvdbid=20" in page
    assert "rid=10" not in page


def test_tv_should_use_aggregrated_id_search_if_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "tvdbid", "rid", "season", "ep"]
    caps.tv_aggregate_id_search = True
    results = tv_subject.get_episode_search_requests(episode)
    assert len(results.get_tier(0)) == 1
    page = url(results)
    assert "tvdbid=20" in page
    assert "rid=10" in page


def test_tv_should_not_use_aggregrated_id_search_if_no_ids_supported(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    caps.tv_aggregate_id_search = True
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 1
    assert len(results.get_tier(0)) == 1
    assert "q=" in url(results)


def test_tv_should_not_use_aggregrated_id_search_if_no_ids_are_known(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "rid", "season", "ep"]
    caps.tv_aggregate_id_search = True
    episode.series.tv_rage_id = 0
    assert "q=" in url(tv_subject.get_episode_search_requests(episode))


def test_tv_should_fallback_to_title(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "title", "tvdbid", "rid", "season", "ep"]
    caps.tv_aggregate_id_search = True
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 2
    page = url(results, tier=1)
    assert "tvdbid=20" not in page
    assert "rid=10" not in page
    assert "q=" not in page
    assert "title=Monkey%20Island" in page


def test_tv_should_url_encode_title(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "title", "tvdbid", "rid", "season", "ep"]
    caps.tv_aggregate_id_search = True
    episode.scene_titles[0] = "Elith & Little"
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 2
    page = url(results, tier=1)
    assert "tvdbid=20" not in page
    assert "rid=10" not in page
    assert "q=" not in page
    assert "title=Elith%20%26%20Little" in page


def test_tv_should_fallback_to_q(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "tvdbid", "rid", "season", "ep"]
    caps.tv_aggregate_id_search = True
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 2
    page = url(results, tier=1)
    assert "tvdbid=20" not in page
    assert "rid=10" not in page
    assert "q=" in page


def test_tv_should_encode_raw_title(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    caps.tv_text_search_engine = "raw"
    episode.scene_titles[0] = "Edith & Little"
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 1
    page = url(results)
    assert "q=Edith%20%26%20Little" in page
    assert " & " not in page
    assert "%26" in page


def test_tv_should_use_clean_title_and_encode(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    caps.tv_text_search_engine = "sphinx"
    episode.scene_titles[0] = "Edith & Little"
    results = tv_subject.get_episode_search_requests(episode)
    assert results.tiers == 1
    page = url(results)
    assert "q=Edith%20and%20Little" in page
    assert "and" in page
    assert " & " not in page
    assert "%26" not in page


def test_tv_should_allow_season_search_even_if_episode_search_is_not_allowed(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, season: SeasonSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "tvdbid", "season"]
    results = tv_subject.get_season_search_requests(season)
    assert len(results.get_tier(0)) == 1
    assert "tvdbid=20" in first(results)


def test_tv_should_not_allow_season_search_if_season_param_is_not_allowed(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, season: SeasonSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "tvdbid"]
    results = tv_subject.get_season_search_requests(season)
    assert len(results.get_tier(0)) == 0


def test_tv_episode_parameters_and_season_zero(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, episode: SingleEpisodeSearchCriteria) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    episode.season_number = 0
    assert url(tv_subject.get_episode_search_requests(episode)).endswith("&q=Monkey%20Island&season=00&ep=2")


def test_tv_daily_parameters(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities) -> None:
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    criteria = DailyEpisodeSearchCriteria(_series(), ["The Daily Show"], air_date=date(2024, 3, 7))
    assert url(tv_subject.get_daily_search_requests(criteria)).endswith("&q=Daily%20Show&season=2024&ep=03/07")


def test_tv_season_search_also_asks_for_tv_itself(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, season: SeasonSearchCriteria) -> None:
    """Mastarr: season packs sit in categories mapped to plain TV (TorrentLeech's TV Boxsets), so a season search adds
    5000 to the TV categories; episode searches don't."""
    from mastarr.indexers.torrentleech import CATEGORIES

    caps.supported_tv_search_parameters = ["q", "tvdbid", "season", "ep"]
    assert "cat=1,2,5000" in first(tv_subject.get_season_search_requests(season))  # the fixture's TV categories are 1 and 2
    assert "27" in CATEGORIES.map_torznab_caps_to_trackers([5030, 5040, 5000])  # TV Boxsets
    assert "27" not in CATEGORIES.map_torznab_caps_to_trackers([5030, 5040])


def test_tv_season_title_searches_ask_for_tv_itself_too(tv_subject: NewznabRequestGenerator, caps: NewznabCapabilities, season: SeasonSearchCriteria) -> None:
    """A tracker that only searches by title (TorrentLeech) gets title requests alone, which Sonarr builds from the
    settings' categories: those keep 5000 on a season search, or season packs never come back."""
    caps.supported_tv_search_parameters = ["q", "season", "ep"]
    requests = [r for p in tv_subject.get_season_search_requests(season).get_all_tiers() for r in p]
    assert requests and all(r.categories == (1, 2, 5000) for r in requests)
    episode = SingleEpisodeSearchCriteria(_series(), ["Monkey Island"], season_number=1, episode_number=2)
    assert all(r.categories == (1, 2) for p in tv_subject.get_episode_search_requests(episode).get_all_tiers() for r in p)
