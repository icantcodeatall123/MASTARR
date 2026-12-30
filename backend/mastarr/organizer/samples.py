"""Naming examples for Settings > Media Management.

Ported from Radarr and Sonarr src/NzbDrone.Core/Organizer/FileNameSampleService.cs and the examples part of their
Api.V3/Config/NamingConfigController.GetExamples: the same sample movie, series, episodes, files and custom formats.
TODO(ref): the sample MediaInfo isn't used; MediaInfo tokens are empty until ffprobe is available. Sonarr's anime
samples are left out (anime numbering isn't ported).
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.movie.models import Movie, MovieFile, MovieMetadata
from mastarr.decisions.tv import models as tv
from mastarr.organizer.naming import FileNameBuilder, NamingConfig
from mastarr.organizer.tv_naming import EpisodeFileNameBuilder, TvNamingConfig
from mastarr.parser.movie.qualities import Quality, QualityModel, Revision
from mastarr.parser.tv import qualities as tvq

_MOVIE_FILE = MovieFile(
    quality=QualityModel(Quality.Bluray1080p, Revision(version=2)),
    relative_path="The.Movie.Title.2010.1080p.BluRay.DTS.x264-EVOLVE.mkv",
    scene_name="The.Movie.Title.2010.1080p.BluRay.DTS.x264-EVOLVE",
    release_group="EVOLVE",
    edition="Ultimate extended edition",
)

_MOVIE = Movie(
    metadata=MovieMetadata(
        title="The Movie: Title",
        original_title="The Original Movie Title",
        collection_title="The Movie Collection",
        certification="R",
        year=2010,
        imdb_id="tt0066921",
        tmdb_id=345691,
    ),
    movie_metadata_id=1,
)

_CUSTOM_FORMATS = [CustomFormat(0, "Surround Sound", include_when_renaming=True), CustomFormat(0, "x264", include_when_renaming=True)]


def examples(config: NamingConfig, quality_titles: dict[int, str] | None = None) -> dict[str, str | None]:
    """Example file and folder names. Renaming is assumed on: the examples show what the formats produce."""
    builder = FileNameBuilder(replace(config, rename_movies=True), quality_titles)
    try:
        movie_example: str | None = builder.build_file_name(_MOVIE, _MOVIE_FILE, _CUSTOM_FORMATS)
    except ValueError:  # NamingFormatException
        movie_example = ""
    return {
        "movie_example": movie_example if config.standard_movie_format.strip() else None,
        "movie_folder_example": builder.get_movie_folder(_MOVIE) if config.movie_folder_format.strip() else None,
    }


def _series(series_type: str) -> tv.Series:
    return tv.Series(title="The Series Title's!", year=2010, imdb_id="tt12345", tvdb_id=12345, tmdb_id=11223, series_type=series_type, seasons=[tv.Season(1)])


_EPISODES = [
    tv.Episode(season_number=1, episode_number=1, title="Episode Title (1)", air_date=date(2013, 10, 30), absolute_episode_number=1),
    tv.Episode(season_number=1, episode_number=2, title="Episode Title (2)", absolute_episode_number=2),
    tv.Episode(season_number=1, episode_number=3, title="Episode Title (3)", absolute_episode_number=3),
]


def _episode_file(relative_path: str) -> tv.EpisodeFile:
    name = relative_path.rsplit(".", 1)[0]
    return tv.EpisodeFile(quality=tvq.QualityModel(tvq.Quality.WEBDL1080p, tvq.Revision(version=2)), relative_path=relative_path, scene_name=name, release_group="RlsGrp")


def tv_examples(config: TvNamingConfig, quality_titles: dict[int, str] | None = None) -> dict[str, str | None]:
    """Sonarr's GetExamples: standard, multi-episode and daily file names, then the folders."""
    builder = EpisodeFileNameBuilder(replace(config, rename_episodes=True), quality_titles)

    def sample(episodes: list[tv.Episode], series: tv.Series, file: tv.EpisodeFile) -> str:
        try:
            return builder.build_file_name(episodes, series, file, "", _CUSTOM_FORMATS)
        except ValueError:  # NamingFormatException
            return ""

    standard, daily = _series("standard"), _series("daily")
    return {
        "single_episode_example": sample(_EPISODES[:1], standard, _episode_file("The.Series.Title's!.S01E01.1080p.WEBDL.x264-EVOLVE.mkv")) if config.standard_episode_format.strip() else None,
        "multi_episode_example": sample(_EPISODES, standard, _episode_file("The.Series.Title's!.S01E01-E03.1080p.WEBDL.x264-EVOLVE.mkv")) if config.standard_episode_format.strip() else None,
        "daily_episode_example": sample(_EPISODES[:1], daily, _episode_file("The.Series.Title's!.2013.10.30.1080p.WEBDL.x264-EVOLVE.mkv")) if config.daily_episode_format.strip() else None,
        "series_folder_example": builder.get_series_folder(standard) if config.series_folder_format.strip() else None,
        "season_folder_example": builder.get_season_folder(standard, 1) if config.season_folder_format.strip() else None,
        "specials_folder_example": builder.get_season_folder(standard, 0) if config.specials_folder_format.strip() else None,
    }
