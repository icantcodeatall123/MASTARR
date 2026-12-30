"""Radarr DecisionEngineTests: AcceptableSize, BlockedIndexer, CustomFormatAllowedByProfile, Language, MaximumSize, MinimumAge,
MonitoredMovie, Protocol, QualityAllowedByProfile and RawDisk specification fixtures.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.context import QualitySize
from mastarr.decisions.core import DelayProfile, RejectionType, ReleaseDecisionInformation, SearchCriteria, megabytes
from mastarr.decisions.movie.models import Movie, MovieMetadata, RemoteMovie
from mastarr.decisions.movie.specifications import (
    AcceptableSizeSpecification,
    BlockedIndexerSpecification,
    CustomFormatAllowedByProfileSpecification,
    LanguageSpecification,
    MinimumAgeSpecification,
    MonitoredMovieSpecification,
    ProtocolSpecification,
    QualityAllowedByProfileSpecification,
    RawDiskSpecification,
)
from mastarr.indexers.release import DownloadProtocol
from mastarr.parser.movie.languages import Language

from .context import context
from .helpers import Q, FormatHelper, default_qualities, parsed, profile, qm, release

INFO = ReleaseDecisionInformation()


# -- AcceptableSizeSpecificationFixture --------------------------------------------------------------------


class Size:
    def __init__(self) -> None:
        self.movie = Movie(metadata=MovieMetadata(title="Title1"))
        self.remote = RemoteMovie(movie=self.movie, release=release(size=0), parsed=parsed(qm(Q.SDTV, 2)))
        self.ctx = context(quality_sizes={Q.SDTV.id: QualitySize(min_size=2, max_size=10)})

    def sdtv(self, **kwargs: float | None) -> None:
        current = self.ctx.quality_sizes[Q.SDTV.id]
        self.ctx.quality_sizes[Q.SDTV.id] = QualitySize(**{"min_size": current.min_size, "max_size": current.max_size, **kwargs})

    def ok(self) -> bool:
        return AcceptableSizeSpecification(self.ctx).is_satisfied_by(self.remote, INFO).accepted


@pytest.fixture
def size() -> Size:
    return Size()


@pytest.mark.parametrize(
    ("runtime", "size_mb", "expected"),
    [(30, 50, False), (30, 250, True), (30, 500, False), (60, 100, False), (60, 500, True), (60, 1000, False)],
)
def test_size_single_episode(size: Size, runtime: int, size_mb: int, expected: bool) -> None:
    size.movie.metadata.runtime = runtime
    size.remote.release.size = megabytes(size_mb)
    assert size.ok() is expected


def test_size_true_if_size_is_zero(size: Size) -> None:
    size.movie.metadata.runtime = 120
    size.remote.release.size = 0
    size.sdtv(min_size=10, max_size=20)
    assert size.ok()


@pytest.mark.parametrize(("runtime", "release_size"), [(30, 18457280000), (60, 36857280000)])
def test_size_true_if_unlimited(size: Size, runtime: int, release_size: int) -> None:
    size.movie.metadata.runtime = runtime
    size.remote.release.size = release_size
    size.sdtv(max_size=None)
    assert size.ok()


def test_size_uses_110_minutes_if_runtime_is_0(size: Size, caplog: pytest.LogCaptureFixture) -> None:
    size.movie.metadata.runtime = 0
    size.remote.release.size = megabytes(1095)
    with caplog.at_level(logging.WARNING):
        assert size.ok()
    size.remote.release.size = megabytes(1105)
    assert not size.ok()
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


# -- BlockedIndexerSpecificationFixture --------------------------------------------------------------------


def test_blocked_indexer_true_if_no_blocked_indexer() -> None:
    remote = RemoteMovie(release=release(indexer_id=1))
    assert BlockedIndexerSpecification(context()).is_satisfied_by(remote, INFO).accepted


def test_blocked_indexer_false_if_blocked_indexer() -> None:
    remote = RemoteMovie(release=release(indexer_id=1))
    spec = BlockedIndexerSpecification(context(blocked_indexers={1: datetime.now(UTC)}))
    assert not spec.is_satisfied_by(remote, INFO).accepted
    assert spec.type == RejectionType.Temporary


# -- CustomFormatAllowedByProfileSpecificationFixture ------------------------------------------------------

FORMAT_1, FORMAT_2 = CustomFormat(1, "Awesome Format"), CustomFormat(2, "Cool Format")
CF_HELPER = FormatHelper(FORMAT_1, FORMAT_2)


@pytest.mark.parametrize(
    ("formats", "profile_formats", "min_score", "expected"),
    [
        ([FORMAT_1], [FORMAT_1.name], 1, True),  # format_score_greater_than_min
        ([FORMAT_2], [FORMAT_1.name], 1, False),  # format_score_not_greater_than_min
        ([FORMAT_2, FORMAT_1], [FORMAT_1.name], 1, False),  # format_score_not_greater_than_min_2
        ([FORMAT_2, FORMAT_1], [FORMAT_1.name, FORMAT_2.name], 1, True),  # all_format_is_defined_in_profile
        ([], [FORMAT_1.name, FORMAT_2.name], 1, False),  # no_format_was_parsed_and_min_score_positive
        ([], [FORMAT_1.name, FORMAT_2.name], 0, True),  # no_format_was_parsed_min_score_is_zero
    ],
)
def test_custom_format_allowed_by_profile(formats: list[CustomFormat], profile_formats: list[str], min_score: int, expected: bool) -> None:
    p = profile(cutoff=Q.Bluray1080p.id, min_format_score=min_score, format_items=CF_HELPER.sample_format_items(*profile_formats))
    remote = RemoteMovie(movie=Movie(quality_profile=p), parsed=parsed(qm(Q.DVD, 2)), custom_formats=formats)
    remote.custom_format_score = p.calculate_custom_format_score(formats)
    assert CustomFormatAllowedByProfileSpecification(context()).is_satisfied_by(remote, INFO).accepted is expected


# -- LanguageSpecificationFixture --------------------------------------------------------------------------


def language_remote(profile_language: Language, release_language: Language) -> RemoteMovie:
    movie = Movie(quality_profile=profile(language=profile_language), metadata=MovieMetadata(original_language=Language.French))
    return RemoteMovie(movie=movie, parsed=parsed(languages=[Language.English]), languages=[release_language])


@pytest.mark.parametrize(
    ("profile_language", "release_language", "expected"),
    [
        (Language.English, Language.English, True),  # language_is_english
        (Language.English, Language.German, False),  # language_is_german
        (Language.Original, Language.German, False),  # release_is_german_and_profile_original
        (Language.Original, Language.French, True),  # release_is_french_and_profile_original
        (Language.Any, Language.German, True),  # allowed_language_any
        (Language.Any, Language.English, True),
    ],
)
def test_language(profile_language: Language, release_language: Language, expected: bool) -> None:
    remote = language_remote(profile_language, release_language)
    assert LanguageSpecification(context()).is_satisfied_by(remote, INFO).accepted is expected




# -- MinimumAgeSpecificationFixture ------------------------------------------------------------------------


@pytest.mark.parametrize(("minimum", "age", "expected"), [(0, 100, True), (30, 100, True), (30, 10, False)])
def test_minimum_age(minimum: int, age: int, expected: bool) -> None:
    ctx = context()
    ctx.config.minimum_age = minimum
    remote = RemoteMovie(release=release(download_protocol="usenet", publish_date=datetime.now(UTC) - timedelta(minutes=age)))
    assert MinimumAgeSpecification(ctx).is_satisfied_by(remote, INFO).accepted is expected


# -- MonitoredMovieSpecificationFixture --------------------------------------------------------------------


def test_monitored_movie_true() -> None:
    remote = RemoteMovie(movie=Movie(monitored=True))
    assert MonitoredMovieSpecification(context()).is_satisfied_by(remote, INFO).accepted


def test_monitored_movie_not_monitored_should_be_skipped() -> None:
    remote = RemoteMovie(movie=Movie(monitored=False))
    assert not MonitoredMovieSpecification(context()).is_satisfied_by(remote, INFO).accepted


def test_monitored_movie_true_for_user_invoked_search() -> None:
    remote = RemoteMovie(movie=Movie(monitored=False))
    information = ReleaseDecisionInformation(False, SearchCriteria(user_invoked_search=True))
    assert MonitoredMovieSpecification(context()).is_satisfied_by(remote, information).accepted


# -- ProtocolSpecificationFixture --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("protocol", "enabled", "expected"),
    [("usenet", True, True), (DownloadProtocol.TORRENT, True, True), ("usenet", False, False), (DownloadProtocol.TORRENT, False, False)],
)
def test_protocol(protocol: str, enabled: bool, expected: bool) -> None:
    delay = DelayProfile(enable_usenet=enabled, enable_torrent=enabled)
    remote = RemoteMovie(movie=Movie(), release=release(download_protocol=protocol))
    spec = ProtocolSpecification(context(delay_profile_for_tags=lambda tags: delay))
    assert spec.is_satisfied_by(remote, INFO).accepted is expected


# -- QualityAllowedByProfileSpecificationFixture -----------------------------------------------------------


@pytest.mark.parametrize(
    ("quality", "expected"),
    [(Q.DVD, True), (Q.HDTV720p, True), (Q.Bluray1080p, True), (Q.SDTV, False), (Q.WEBDL720p, False), (Q.Bluray720p, False)],
)
def test_quality_allowed_by_profile(quality, expected: bool) -> None:  # type: ignore[no-untyped-def]
    p = profile(cutoff=Q.Bluray1080p.id, items=default_qualities(Q.DVD, Q.HDTV720p, Q.Bluray1080p))
    remote = RemoteMovie(movie=Movie(quality_profile=p), parsed=parsed(qm(quality, 2)))
    assert QualityAllowedByProfileSpecification(context()).is_satisfied_by(remote, INFO).accepted is expected


# -- RawDiskSpecificationFixture ---------------------------------------------------------------------------


def raw_disk_ok(title: str = "Movie.title.1998", container: str | None = None) -> bool:
    remote = RemoteMovie(release=release(title=title, download_protocol=DownloadProtocol.TORRENT, container=container))
    return RawDiskSpecification(context()).is_satisfied_by(remote, INFO).accepted


@pytest.mark.parametrize(("container", "expected"), [(None, True), ("MKV", True), ("VOB", False), ("ISO", False), ("M2TS", False), ("vob", False)])
def test_raw_disk_container(container: str | None, expected: bool) -> None:
    assert raw_disk_ok(container=container) is expected


@pytest.mark.parametrize(
    "title",
    [
        "Series Title S02 Disc 1 1080i Blu-ray DTS-HD MA 2.0 AVC-TrollHD",
        "Series Title S03 Disc 1 1080p Blu-ray LPCM 2.0 AVC-TrollHD",
        "SERIES TITLE S02 1080P FULL BLURAY AVC DTS-HD MA 5 1",
        "Series.Title.S06.2016.DISC.3.BluRay.1080p.AVC.Atmos.TrueHD7.1-MTeam",
        "Series Title S05 Disc 1 BluRay 1080p AVC Atmos TrueHD 7 1-MTeam",
        "Someone.the.Entertainer.Presents.S01.NTSC.3xDVD9.MPEG-2.DD2.0",
        "Series.Title.S00.The.Christmas.Special.2011.PAL.DVD5.DD2.0",
        "Series.of.Desire.2000.S1_D01.NTSC.DVD5",
    ],
)
def test_raw_disk_false_if_matches_disc_format(title: str) -> None:
    assert not raw_disk_ok(title)


@pytest.mark.parametrize("title", ["Series Title EP50 USLT NTSC DVDRemux DD2.0", "Series.Title.S01.NTSC.DVDRip.DD2.0.x264-PLAiD"])
def test_raw_disk_true_if_dvdrip(title: str) -> None:
    assert raw_disk_ok(title)
