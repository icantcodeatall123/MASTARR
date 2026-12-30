"""Ported from Sonarr src/NzbDrone.Core.Test/OrganizerTests/FileNameBuilderTests/MultiEpisodeFixture.cs (the non-anime
cases), plus folders, daily and specials from FileNameBuilderFixture."""

from __future__ import annotations

from datetime import date

import pytest

from mastarr.decisions.tv.models import Episode, EpisodeFile, Series
from mastarr.organizer.tv_naming import EpisodeFileNameBuilder, TvNamingConfig
from mastarr.parser.tv.qualities import Quality, QualityModel, Revision

SERIES = Series(title="South Park", year=1997, path="/tv/South Park")
E1 = Episode(title="City Sushi", season_number=15, episode_number=6)
E2 = Episode(title="City Sushi", season_number=15, episode_number=7)
E3 = Episode(title="City Sushi", season_number=15, episode_number=8)
FILE = EpisodeFile(quality=QualityModel(Quality.HDTV720p, Revision()), release_group="SonarrTest")
PATTERN = "{Series Title} - S{season:00}E{episode:00} - {Episode Title}"


def build(fmt: str, style: str, episodes: list[Episode], **config: object) -> str:
    builder = EpisodeFileNameBuilder(TvNamingConfig(rename_episodes=True, standard_episode_format=fmt, multi_episode_style=style, **config))  # type: ignore[arg-type]
    return builder.build_file_name(episodes, SERIES, FILE)


def test_should_replace_series_space_title() -> None:
    assert build("{Series Title}", "prefixedRange", [E1]) == "South Park"


@pytest.mark.parametrize(
    ("style", "episodes", "expected"),
    [
        ("extend", [E1, E2], "South Park - S15E06-07 - City Sushi"),
        ("duplicate", [E1, E2], "South Park - S15E06 - S15E07 - City Sushi"),
        ("repeat", [E1, E2], "South Park - S15E06E07 - City Sushi"),
        ("scene", [E1, E2], "South Park - S15E06-E07 - City Sushi"),
        ("range", [E1, E2, E3], "South Park - S15E06-08 - City Sushi"),
        ("range", [E1], "South Park - S15E06 - City Sushi"),
        ("prefixedRange", [E1, E2, E3], "South Park - S15E06-E08 - City Sushi"),
        ("prefixedRange", [E1], "South Park - S15E06 - City Sushi"),
    ],
)
def test_multi_episode_styles(style: str, episodes: list[Episode], expected: str) -> None:
    assert build(PATTERN, style, episodes) == expected


def test_should_get_proper_filename_when_multi_episode_is_duplicated_and_bracket_follows_pattern() -> None:
    fmt = "{Series Title} - S{season:00}E{episode:00} - ({Quality Title}, {MediaInfo Full}, {Release Group}) - {Episode Title}"
    assert build(fmt, "duplicate", [E1, E2]) == "South Park - S15E06 - S15E07 - (HDTV-720p, , SonarrTest) - City Sushi"


def test_should_format_prefixed_range_multi_episode_using_episode_separator() -> None:
    assert build("{Series Title} - {season:0}x{episode:00} - {Episode Title}", "prefixedRange", [E1, E2, E3]) == "South Park - 15x06-x08 - City Sushi"


def test_should_format_range_multi_episode_wrapped_in_brackets() -> None:
    assert build("{Series Title} (S{season:00}E{episode:00}) {Episode Title}", "range", [E1, E2, E3]) == "South Park (S15E06-08) City Sushi"


def test_multi_part_titles_are_collapsed() -> None:
    """MultiEpisodeTitleFixture: "(1)"/"(2)" suffixes collapse into one title."""
    first = Episode(title="Hell Week (1)", season_number=1, episode_number=1)
    second = Episode(title="Hell Week (2)", season_number=1, episode_number=2)
    assert build(PATTERN, "extend", [first, second]) == "South Park - S01E01-02 - Hell Week"


def test_folders_daily_and_rename_off() -> None:
    builder = EpisodeFileNameBuilder(TvNamingConfig(rename_episodes=True))
    assert builder.get_series_folder(SERIES) == "South Park"
    assert builder.get_season_folder(SERIES, 15) == "Season 15"
    assert builder.get_season_folder(SERIES, 0) == "Specials"
    daily = Series(title="The Daily Show", series_type="daily", path="/tv/The Daily Show")
    episode = Episode(title="Bill Murray", season_number=2024, episode_number=12, air_date=date(2024, 3, 1))
    assert builder.build_file_name([episode], daily, FILE) == "The Daily Show - 2024-03-01 - Bill Murray HDTV-720p"
    renamed_off = EpisodeFileNameBuilder(TvNamingConfig(rename_episodes=False))
    named = EpisodeFile(quality=FILE.quality, relative_path="Season 15/south.park.s15e06.720p.hdtv-lol.mkv", id=3)
    assert renamed_off.build_file_name([E1], SERIES, named, ".mkv") == "south.park.s15e06.720p.hdtv-lol.mkv"


def test_tv_naming_examples() -> None:
    """FileNameSampleService with Sonarr's default formats (the examples Settings > Media Management shows)."""
    from mastarr.organizer import samples

    examples = samples.tv_examples(TvNamingConfig())
    assert examples["single_episode_example"] == "The Series Title's! - S01E01 - Episode Title (1) WEBDL-1080p Proper"
    assert examples["multi_episode_example"] == "The Series Title's! - S01E01-E03 - Episode Title WEBDL-1080p Proper"
    assert examples["daily_episode_example"] == "The Series Title's! - 2013-10-30 - Episode Title (1) WEBDL-1080p Proper"
    assert (examples["series_folder_example"], examples["season_folder_example"], examples["specials_folder_example"]) == ("The Series Title's!", "Season 1", "Specials")
    assert samples.tv_examples(TvNamingConfig(daily_episode_format=" "))["daily_episode_example"] is None
