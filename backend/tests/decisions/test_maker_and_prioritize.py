"""Radarr DecisionEngineTests: DownloadDecisionMakerFixture and PrioritizeDownloadDecisionFixture."""

from __future__ import annotations

import copy
import logging
from datetime import UTC, datetime, timedelta

import pytest

from mastarr.customformats import specifications as cf
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.context import QualitySize
from mastarr.decisions.core import DelayProfile, DownloadDecision, DownloadSpecDecision, ProperDownloadTypes, SearchCriteria, megabytes
from mastarr.decisions.movie.comparer import prioritize
from mastarr.decisions.movie.maker import DownloadDecisionMaker
from mastarr.decisions.movie.models import DownloadRejectionReason, Movie, MovieMetadata, RemoteMovie
from mastarr.decisions.movie.specifications import Specification
from mastarr.indexers.release import DownloadProtocol
from mastarr.parser.movie.languages import Language

from .context import context
from .helpers import Q, FormatHelper, default_qualities, parsed, profile, qm, release

# -- DownloadDecisionMakerFixture --------------------------------------------------------------------------


class FakeSpec(Specification):
    """A mocked IDownloadDecisionEngineSpecification that records what it was asked."""

    def __init__(self, message: str | None) -> None:
        super().__init__(context())
        self.message = message
        self.calls: list[RemoteMovie] = []

    def is_satisfied_by(self, subject, information):  # type: ignore[no-untyped-def]
        self.calls.append(subject)
        return DownloadSpecDecision.accept() if self.message is None else DownloadSpecDecision.reject(DownloadRejectionReason.Unknown, self.message)


class Maker:
    def __init__(self) -> None:
        self.pass1, self.pass2, self.pass3 = FakeSpec(None), FakeSpec(None), FakeSpec(None)
        self.fail1, self.fail2, self.fail3 = FakeSpec("fail1"), FakeSpec("fail2"), FakeSpec("fail3")
        self.reports = [release(title="Trolls.2016.720p.WEB-DL.DD5.1.H264-FGT")]
        self.movie: Movie | None = Movie()
        self.map_calls = 0
        self.map_error: Exception | None = None
        self.specs: list[Specification] = []

    def mapper(self, parsed_info, report, criteria):  # type: ignore[no-untyped-def]
        self.map_calls += 1
        if self.map_error is not None:
            raise self.map_error
        return self.movie

    def given_specifications(self, *specs: FakeSpec) -> None:
        self.specs = list(specs)

    @property
    def subject(self) -> DownloadDecisionMaker:
        return DownloadDecisionMaker(context(), self.mapper, self.specs)


@pytest.fixture
def maker() -> Maker:
    return Maker()


def test_maker_calls_all_specifications(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3, maker.fail1, maker.fail2, maker.fail3)
    maker.subject.get_rss_decision(maker.reports)
    for spec in (maker.fail1, maker.fail2, maker.fail3, maker.pass1, maker.pass2, maker.pass3):
        assert len(spec.calls) == 1
        assert spec.calls[0].movie is maker.movie


def test_maker_rejected_if_single_specs_fail(maker: Maker) -> None:
    maker.given_specifications(maker.fail1)
    (result,) = maker.subject.get_rss_decision(maker.reports)
    assert not result.approved


def test_maker_rejected_if_one_of_specs_fail(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.fail1, maker.pass2, maker.pass3)
    (result,) = maker.subject.get_rss_decision(maker.reports)
    assert not result.approved


def test_maker_pass_if_all_specs_pass(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3)
    (result,) = maker.subject.get_rss_decision(maker.reports)
    assert result.approved


def test_maker_same_number_of_rejections_as_specs_that_failed(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3, maker.fail1, maker.fail2, maker.fail3)
    (result,) = maker.subject.get_rss_decision(maker.reports)
    assert len(result.rejections) == 3


def test_maker_does_not_map_if_not_parsable(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3)
    maker.reports[0].title = "Not parsable"
    maker.subject.get_rss_decision(maker.reports)
    assert maker.map_calls == 0
    assert not maker.pass1.calls and not maker.pass2.calls and not maker.pass3.calls


def test_maker_rejected_result_for_unparsable_search(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3)
    maker.reports[0].title = "1937 - Snow White and the Seven Dwarves"
    (result,) = maker.subject.get_search_decision(maker.reports, SearchCriteria())
    assert maker.map_calls == 0
    assert not maker.pass1.calls and not maker.pass2.calls and not maker.pass3.calls
    assert result.rejections[0].reason == DownloadRejectionReason.UnableToParse


def test_maker_no_decision_specs_if_movie_is_unknown(maker: Maker) -> None:
    maker.given_specifications(maker.pass1, maker.pass2, maker.pass3)
    maker.movie = None
    result = maker.subject.get_rss_decision(maker.reports)
    assert not maker.pass1.calls and not maker.pass2.calls and not maker.pass3.calls
    # should_return_unknown_series_rejection_if_series_is_unknown / should_not_allow_download_if_series_is_unknown
    assert len(result) == 1
    assert result[0].rejections[0].reason == DownloadRejectionReason.UnknownMovie
    assert not result[0].subject.download_allowed


def test_maker_broken_report_shouldnt_blowup_the_process(maker: Maker, caplog: pytest.LogCaptureFixture) -> None:
    maker.given_specifications(maker.pass1)
    maker.map_error = RuntimeError("TestException")
    maker.reports = [release(title="Trolls.2016.720p.WEB-DL.DD5.1.H264-FGT") for _ in range(3)]
    with caplog.at_level(logging.ERROR):
        result = maker.subject.get_rss_decision(maker.reports)
    assert maker.map_calls == 3
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 3
    assert [d.rejections[0].reason for d in result] == [DownloadRejectionReason.Error] * 3


def test_maker_returns_a_decision_when_exception_is_caught(maker: Maker, caplog: pytest.LogCaptureFixture) -> None:
    maker.given_specifications(maker.pass1)
    maker.map_error = RuntimeError("TestException")
    with caplog.at_level(logging.ERROR):
        assert len(maker.subject.get_rss_decision(maker.reports)) == 1
    assert len([r for r in caplog.records if r.levelno == logging.ERROR]) == 1


# -- PrioritizeDownloadDecisionFixture ---------------------------------------------------------------------

FORMAT_1 = CustomFormat(1, "My Format 1", [cf.MovieLanguageSpecification(value=Language.English.id)])
FORMAT_2 = CustomFormat(2, "My Format 2", [cf.MovieLanguageSpecification(value=Language.French.id)])
FORMATS = FormatHelper(FORMAT_1, FORMAT_2)


class Prioritize:
    def __init__(self) -> None:
        self.ctx = context()
        self.given_preferred_download_protocol("usenet")

    def given_preferred_size(self, size: float | None) -> None:
        self.ctx.quality_sizes = {item.quality.id: QualitySize(preferred_size=size) for item in default_qualities()}

    def given_preferred_download_protocol(self, protocol: str) -> None:
        delay = DelayProfile(preferred_protocol=protocol)
        self.ctx.delay_profile_for_tags = lambda tags: delay

    def given_remote_movie(self, quality, age: int = 0, size: int = 0, protocol: str = "usenet", runtime: int = 150, indexer_priority: int = 25) -> RemoteMovie:  # type: ignore[no-untyped-def]
        p = profile(items=default_qualities(), format_items=FORMATS.sample_format_items(FORMAT_1.name, FORMAT_2.name), min_format_score=0)
        # Builder<Movie>.CreateNew() gives every movie Id 1, so they are prioritized as one movie.
        movie = Movie(id=1, quality_profile=p, metadata=MovieMetadata(title="A Movie", runtime=runtime))
        # a second more, or releases exactly a day old land on both sides of the 24-hour step
        report = release(publish_date=datetime.now(UTC) - timedelta(days=age, seconds=1), size=size, download_protocol=protocol, title="A Movie 1998", indexer_priority=indexer_priority)
        return RemoteMovie(movie=movie, parsed=parsed(quality), release=report, custom_formats=[], custom_format_score=0)

    def first(self, *remotes: RemoteMovie) -> RemoteMovie:
        return self.ordered(*remotes)[0]

    def ordered(self, *remotes: RemoteMovie) -> list[RemoteMovie]:
        return [d.subject for d in prioritize([DownloadDecision(r) for r in remotes], self.ctx)]


@pytest.fixture
def prio() -> Prioritize:
    return Prioritize()


def test_prioritize_reals_before_non_reals(prio: Prioritize) -> None:
    first = prio.first(prio.given_remote_movie(qm(Q.HDTV720p, 1, 0)), prio.given_remote_movie(qm(Q.HDTV720p, 1, 1)))
    assert first.parsed.quality.revision.real == 1


def test_prioritize_propers_before_non_propers(prio: Prioritize) -> None:
    first = prio.first(prio.given_remote_movie(qm(Q.HDTV720p, 1)), prio.given_remote_movie(qm(Q.HDTV720p, 2)))
    assert first.parsed.quality.revision.version == 2


def test_prioritize_higher_quality_before_lower(prio: Prioritize) -> None:
    first = prio.first(prio.given_remote_movie(qm(Q.SDTV)), prio.given_remote_movie(qm(Q.HDTV720p)))
    assert first.parsed.quality.quality == Q.HDTV720p


def test_prioritize_by_age_then_largest_rounded_to_200mb(prio: Prioritize) -> None:
    sd = prio.given_remote_movie(qm(Q.SDTV), size=megabytes(100), age=1)
    hd_small_old = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(1200), age=1000)
    small_young = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(1250), age=10)
    hd_large_young = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(3000), age=1)
    assert prio.first(sd, hd_small_old, small_young, hd_large_young) is hd_large_young


def test_prioritize_closest_to_preferred_size_if_both_over(prio: Prioritize) -> None:
    # 2 MB/Min * 150 Min Runtime = 300 MB
    prio.given_preferred_size(2)
    small = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(400), age=1)
    large = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(15000), age=1)
    assert prio.first(small, large) is small


def test_prioritize_largest_if_zero_runtime(prio: Prioritize) -> None:
    prio.given_preferred_size(2)
    small = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(400), age=1, runtime=0)
    large = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(15000), age=1, runtime=0)
    assert prio.first(small, large) is large


def test_prioritize_closest_to_preferred_size_if_both_under(prio: Prioritize) -> None:
    # 390 MB/Min * 150 Min Runtime = 58,500 MB
    prio.given_preferred_size(390)
    small = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(100), age=1)
    large = prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(15000), age=1)
    assert prio.first(small, large) is large


def test_prioritize_closest_to_preferred_size_if_preferred_is_in_between(prio: Prioritize) -> None:
    # 46 MB/Min * 150 Min Runtime = 6900 MB
    prio.given_preferred_size(46)
    remotes = [prio.given_remote_movie(qm(Q.HDTV720p), size=megabytes(mb), age=1) for mb in (100, 500, 7000, 15000)]
    assert prio.first(*remotes) is remotes[2]


def test_prioritize_youngest(prio: Prioritize) -> None:
    older, younger = prio.given_remote_movie(qm(Q.HDTV720p), age=10), prio.given_remote_movie(qm(Q.HDTV720p), age=5)
    assert prio.first(older, younger) is younger


@pytest.mark.parametrize("preferred", ["usenet", DownloadProtocol.TORRENT])
def test_prioritize_preferred_protocol_first(prio: Prioritize, preferred: str) -> None:
    prio.given_preferred_download_protocol(preferred)
    torrent = prio.given_remote_movie(qm(Q.HDTV720p), protocol=DownloadProtocol.TORRENT)
    usenet = prio.given_remote_movie(qm(Q.HDTV720p), protocol="usenet")
    assert prio.first(torrent, usenet).release.download_protocol == preferred


def torrent_pair(prio: Prioritize, **first: int) -> tuple[RemoteMovie, RemoteMovie]:
    """Two HDTV-720p torrents whose releases differ only in what the test changes on the clone."""
    remote1, remote2 = prio.given_remote_movie(qm(Q.HDTV720p)), prio.given_remote_movie(qm(Q.HDTV720p))
    fields: dict[str, int] = {"size": 0, **first}
    info1 = release(publish_date=datetime.now(UTC), download_protocol=DownloadProtocol.TORRENT, title="A Movie 1998", **fields)
    remote1.release, remote2.release = info1, copy.deepcopy(info1)
    return remote1, remote2


def test_prioritize_more_seeders(prio: Prioritize) -> None:
    remote1, remote2 = torrent_pair(prio, seeders=10)
    remote2.release.seeders = 100
    assert prio.first(remote1, remote2).release.seeders == 100


def test_prioritize_more_peers_given_equal_number_of_seeds(prio: Prioritize) -> None:
    remote1, remote2 = torrent_pair(prio, seeders=10, peers=10)
    remote2.release.peers = 100
    assert prio.first(remote1, remote2).release.peers == 100


def test_prioritize_more_peers_no_seeds(prio: Prioritize) -> None:
    remote1, remote2 = torrent_pair(prio, seeders=0, peers=10)
    remote2.release.peers = 100
    assert prio.first(remote1, remote2).release.peers == 100


def test_prioritize_first_release_if_peers_and_size_are_too_similar(prio: Prioritize) -> None:
    remote1, remote2 = torrent_pair(prio, seeders=1000, peers=10, size=megabytes(200))
    remote2.release.seeders = 1100
    remote1.release.size = megabytes(250)
    assert prio.first(remote1, remote2).release is remote1.release


def test_prioritize_first_release_if_age_and_size_are_too_similar(prio: Prioritize) -> None:
    remote1, remote2 = prio.given_remote_movie(qm(Q.HDTV720p)), prio.given_remote_movie(qm(Q.HDTV720p))
    remote1.release.publish_date, remote1.release.size = datetime.now(UTC) - timedelta(days=100), megabytes(200)
    remote2.release.publish_date, remote2.release.size = datetime.now(UTC) - timedelta(days=150), megabytes(250)
    assert prio.first(remote1, remote2).release is remote1.release


def with_formats(remote: RemoteMovie, *formats: CustomFormat) -> RemoteMovie:
    remote.custom_formats.extend(formats)
    remote.custom_format_score = remote.movie.quality_profile.calculate_custom_format_score(remote.custom_formats)  # type: ignore[union-attr]
    return remote


def test_prioritize_better_custom_format(prio: Prioritize) -> None:
    remote1 = prio.given_remote_movie(qm(Q.Bluray720p))
    remote2 = with_formats(prio.given_remote_movie(qm(Q.Bluray720p)), FORMAT_1)
    assert prio.first(remote1, remote2).release is remote2.release


def test_prioritize_better_custom_format2(prio: Prioritize) -> None:
    remote1 = with_formats(prio.given_remote_movie(qm(Q.Bluray720p)), FORMAT_1)
    remote2 = with_formats(prio.given_remote_movie(qm(Q.Bluray720p)), FORMAT_2)
    assert prio.first(remote1, remote2).release is remote2.release


def test_prioritize_2_custom_formats(prio: Prioritize) -> None:
    remote1 = with_formats(prio.given_remote_movie(qm(Q.Bluray720p)), FORMAT_1)
    remote2 = with_formats(prio.given_remote_movie(qm(Q.Bluray720p)), FORMAT_1, FORMAT_2)
    assert prio.first(remote1, remote2).release is remote2.release


@pytest.mark.parametrize("propers", [ProperDownloadTypes.PreferAndUpgrade, ProperDownloadTypes.DoNotUpgrade])
def test_prioritize_proper_over_score(prio: Prioritize, propers: ProperDownloadTypes) -> None:
    prio.ctx.config.download_propers_and_repacks = propers
    remote1, remote2 = prio.given_remote_movie(qm(Q.WEBDL1080p, 1)), prio.given_remote_movie(qm(Q.WEBDL1080p, 2))
    remote1.custom_format_score, remote2.custom_format_score = 10, 0
    assert prio.first(remote1, remote2).parsed.quality.revision.version == 2


@pytest.mark.parametrize(("version", "real"), [(2, 0), (1, 1)])
def test_prioritize_score_over_proper_or_real_when_propers_are_not_preferred(prio: Prioritize, version: int, real: int) -> None:
    prio.ctx.config.download_propers_and_repacks = ProperDownloadTypes.DoNotPrefer
    remote1, remote2 = prio.given_remote_movie(qm(Q.WEBDL1080p, 1, 0)), prio.given_remote_movie(qm(Q.WEBDL1080p, version, real))
    remote1.custom_format_score, remote2.custom_format_score = 10, 0
    first = prio.first(remote1, remote2)
    assert first.parsed.quality.quality == Q.WEBDL1080p
    assert (first.parsed.quality.revision.version, first.parsed.quality.revision.real) == (1, 0)
    assert first.custom_format_score == 10


def test_prioritize_by_indexer_priority(prio: Prioritize) -> None:
    remote1, remote2, remote3 = (prio.given_remote_movie(qm(Q.WEBDL1080p), indexer_priority=p) for p in (25, 50, 1))
    assert [id(r) for r in prio.ordered(remote1, remote2, remote3)] == [id(remote3), id(remote1), id(remote2)]


def test_prioritize_indexer_priority_is_not_preferred_over_quality(prio: Prioritize) -> None:
    remote1 = prio.given_remote_movie(qm(Q.HDTV720p), indexer_priority=25)
    remote2 = prio.given_remote_movie(qm(Q.WEBDL1080p), indexer_priority=50)
    remote3 = prio.given_remote_movie(qm(Q.SDTV), indexer_priority=1)
    remote4 = prio.given_remote_movie(qm(Q.WEBDL1080p), indexer_priority=25)
    assert [id(r) for r in prio.ordered(remote1, remote2, remote3, remote4)] == [id(remote4), id(remote2), id(remote1), id(remote3)]
