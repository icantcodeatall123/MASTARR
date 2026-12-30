"""Sonarr's decision engine fixtures for the episode-level specifications and the release comparer.

Ported from Sonarr src/NzbDrone.Core.Test/DecisionEngineTests/{PrioritizeDownloadDecision,AcceptableSizeSpecification,
FullSeasonSpecification,MultiSeasonSpecification,MonitoredEpisodeSpecification,SameEpisodesSpecification}Fixture.cs.
Size limits come from the quality definitions (`context.quality_sizes`) where Sonarr reads the profile items; Settings >
Quality sets both the same way. Air dates are days (TMDB has no air times), so "in 23 hours" is tomorrow.
"""

from __future__ import annotations

import copy
from datetime import UTC, datetime, timedelta

import pytest

from mastarr.decisions.context import QualitySize
from mastarr.decisions.core import DelayProfile, DownloadDecision, ProperDownloadTypes, ReleaseDecisionInformation, TvSearchCriteria, megabytes
from mastarr.decisions.tv.comparer import prioritize
from mastarr.decisions.tv.models import Episode, RemoteEpisode, Season
from mastarr.decisions.tv.specifications import (
    AcceptableSizeSpecification,
    FullSeasonSpecification,
    MonitoredEpisodeSpecification,
    MultiSeasonSpecification,
    SameEpisodesGrabSpecification,
)
from mastarr.indexers.release import DownloadProtocol

from .helpers import release
from .tv_helpers import TQ, days_from_today, episodes, remote, series, tqm, tv_context

INFO = ReleaseDecisionInformation()

# -- PrioritizeDownloadDecisionFixture ------------------------------------------------------------------------------


class Prioritize:
    def __init__(self) -> None:
        self.ctx = tv_context()
        self.series = series(runtime=60)
        self.given_preferred_download_protocol("usenet")

    def given_preferred_size(self, size: float | None) -> None:
        self.ctx.quality_sizes = {q.id: QualitySize(preferred_size=size) for q in TQ.All}

    def given_preferred_download_protocol(self, protocol: str) -> None:
        delay = DelayProfile(preferred_protocol=protocol)
        self.ctx.delay_profile_for_tags = lambda tags: delay

    @staticmethod
    def episode(number: int) -> Episode:
        return Episode(id=number, episode_number=number, season_number=1, runtime=0)

    def remote(self, numbers: list[int] | list[Episode], quality, age: int = 0, size: int = 0, protocol: str = "usenet", indexer_priority: int = 25) -> RemoteEpisode:  # type: ignore[no-untyped-def]
        eps = [n if isinstance(n, Episode) else self.episode(n) for n in numbers]
        r = remote(self.series, eps, quality)
        r.release = release(publish_date=datetime.now(UTC) - timedelta(days=age, seconds=1), size=size, download_protocol=protocol, indexer_priority=indexer_priority, title="Series.Title.S01E01")
        return r

    def ordered(self, *remotes: RemoteEpisode) -> list[RemoteEpisode]:
        return [d.subject for d in prioritize([DownloadDecision(r) for r in remotes], self.ctx)]

    def first(self, *remotes: RemoteEpisode) -> RemoteEpisode:
        return self.ordered(*remotes)[0]


@pytest.fixture
def prio() -> Prioritize:
    return Prioritize()


def test_prioritize_reals_before_non_reals(prio: Prioritize) -> None:
    assert prio.first(prio.remote([1], tqm(TQ.HDTV720p, 1, 0)), prio.remote([1], tqm(TQ.HDTV720p, 1, 1))).parsed.quality.revision.real == 1


def test_prioritize_propers_before_non_propers(prio: Prioritize) -> None:
    assert prio.first(prio.remote([1], tqm(TQ.HDTV720p, 1)), prio.remote([1], tqm(TQ.HDTV720p, 2))).parsed.quality.revision.version == 2


def test_prioritize_higher_quality_before_lower(prio: Prioritize) -> None:
    assert prio.first(prio.remote([1], tqm(TQ.SDTV)), prio.remote([1], tqm(TQ.HDTV720p))).parsed.quality.quality == TQ.HDTV720p


def test_prioritize_lowest_number_of_episodes(prio: Prioritize) -> None:
    assert prio.first(prio.remote([2], tqm(TQ.HDTV720p)), prio.remote([1], tqm(TQ.HDTV720p))).episodes[0].episode_number == 1


def test_prioritize_lowest_number_of_episodes_with_multiple_episodes(prio: Prioritize) -> None:
    assert prio.first(prio.remote([2, 3], tqm(TQ.HDTV720p)), prio.remote([1, 2], tqm(TQ.HDTV720p))).episodes[0].episode_number == 1


def test_prioritize_by_age_then_largest_rounded_to_200mb(prio: Prioritize) -> None:
    sd = prio.remote([1], tqm(TQ.SDTV), size=megabytes(100), age=1)
    hd_small_old = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(1200), age=1000)
    small_young = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(1250), age=10)
    hd_large_young = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(3000), age=1)
    assert prio.first(sd, hd_small_old, small_young, hd_large_young) is hd_large_young


def test_prioritize_closest_to_preferred_size_if_both_under(prio: Prioritize) -> None:
    # 200 MB/Min * 60 Min Runtime = 12000 MB
    prio.given_preferred_size(200)
    small = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(1200), age=1)
    large = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(10000), age=1)
    assert prio.first(small, large) is large


def test_prioritize_closest_to_preferred_size_if_preferred_is_in_between(prio: Prioritize) -> None:
    # 46 MB/Min * 60 Min Runtime = 2760 MB
    prio.given_preferred_size(46)
    remotes = [prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(mb), age=1) for mb in (500, 2000, 3000, 5000)]
    assert prio.first(*remotes) is remotes[2]


def test_prioritize_closest_to_preferred_size_of_the_whole_release(prio: Prioritize) -> None:
    # 46 MB/Min * (10 episodes * 60 Min Runtime) = 27600 MB
    prio.given_preferred_size(46)
    eps = episodes(10, runtime=60)
    small = prio.remote(eps, tqm(TQ.HDTV720p), size=megabytes(12000), age=1)
    large = prio.remote(eps, tqm(TQ.HDTV720p), size=megabytes(26000), age=1)
    assert prio.first(small, large) is large


def test_prioritize_youngest(prio: Prioritize) -> None:
    older, younger = prio.remote([1], tqm(TQ.HDTV720p), age=10), prio.remote([1], tqm(TQ.HDTV720p), age=5)
    assert prio.first(older, younger) is younger


def test_prioritize_does_not_throw_if_no_episodes_are_found(prio: Prioritize) -> None:
    remote1 = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(500))
    remote2 = prio.remote([1], tqm(TQ.HDTV720p), size=megabytes(500))
    remote1.episodes = []
    prio.ordered(remote1, remote2)


@pytest.mark.parametrize("preferred", ["usenet", DownloadProtocol.TORRENT])
def test_prioritize_preferred_protocol_first(prio: Prioritize, preferred: str) -> None:
    prio.given_preferred_download_protocol(preferred)
    torrent = prio.remote([1], tqm(TQ.HDTV720p), protocol=DownloadProtocol.TORRENT)
    usenet = prio.remote([1], tqm(TQ.HDTV720p), protocol="usenet")
    assert prio.first(torrent, usenet).release.download_protocol == preferred


def test_prioritize_season_pack_above_single_episode(prio: Prioritize) -> None:
    pack, single = prio.remote([1, 2], tqm(TQ.HDTV720p)), prio.remote([1], tqm(TQ.HDTV720p))
    pack.parsed.full_season = True
    assert prio.first(pack, single).parsed.full_season


def test_prioritize_multi_episode_over_single_episode_for_anime(prio: Prioritize) -> None:
    multi, single = prio.remote([1, 2], tqm(TQ.HDTV720p)), prio.remote([1], tqm(TQ.HDTV720p))
    prio.series.series_type = "anime"
    assert len(prio.first(multi, single).episodes) == 2


def test_prioritize_single_episode_over_multi_episode_for_non_anime(prio: Prioritize) -> None:
    multi, single = prio.remote([1, 2], tqm(TQ.HDTV720p)), prio.remote([1], tqm(TQ.HDTV720p))
    assert len(prio.first(multi, single).episodes) == 1


def torrent_pair(prio: Prioritize, quality1=None, quality2=None, **first: int) -> tuple[RemoteEpisode, RemoteEpisode]:  # type: ignore[no-untyped-def]
    remote1, remote2 = prio.remote([1], quality1 or tqm(TQ.HDTV720p)), prio.remote([1], quality2 or tqm(TQ.HDTV720p))
    fields: dict[str, int] = {"size": 0, **first}
    info1 = release(publish_date=datetime.now(UTC), download_protocol=DownloadProtocol.TORRENT, title="Series.Title.S01E01", **fields)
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
    remote1, remote2 = prio.remote([1], tqm(TQ.HDTV720p)), prio.remote([1], tqm(TQ.HDTV720p))
    remote1.release.publish_date, remote1.release.size = datetime.now(UTC) - timedelta(days=100), megabytes(200)
    remote2.release.publish_date, remote2.release.size = datetime.now(UTC) - timedelta(days=150), megabytes(250)
    assert prio.first(remote1, remote2).release is remote1.release


def test_prioritize_quality_over_the_number_of_peers(prio: Prioritize) -> None:
    remote1, remote2 = torrent_pair(prio, tqm(TQ.Bluray1080p), tqm(TQ.SDTV), seeders=100, peers=10, size=megabytes(200))
    remote2.release.seeders = 1100
    remote1.release.size = megabytes(250)
    assert prio.first(remote1, remote2).release is remote1.release


def test_prioritize_higher_quality_before_lower_always(prio: Prioritize) -> None:
    # Sonarr gives the releases different languages; the comparer doesn't look at them.
    assert prio.first(prio.remote([1], tqm(TQ.SDTV)), prio.remote([1], tqm(TQ.HDTV720p))).parsed.quality.quality == TQ.HDTV720p


def test_prioritize_higher_score_over_lower_score(prio: Prioritize) -> None:
    remote1, remote2 = prio.remote([1], tqm(TQ.WEBDL1080p)), prio.remote([1], tqm(TQ.WEBDL1080p))
    remote1.custom_format_score, remote2.custom_format_score = 10, 0
    assert prio.first(remote1, remote2).custom_format_score == 10


@pytest.mark.parametrize("propers", [ProperDownloadTypes.PreferAndUpgrade, ProperDownloadTypes.DoNotUpgrade])
def test_prioritize_proper_over_score(prio: Prioritize, propers: ProperDownloadTypes) -> None:
    prio.ctx.config.download_propers_and_repacks = propers
    remote1, remote2 = prio.remote([1], tqm(TQ.WEBDL1080p, 1)), prio.remote([1], tqm(TQ.WEBDL1080p, 2))
    remote1.custom_format_score, remote2.custom_format_score = 10, 0
    assert prio.first(remote1, remote2).parsed.quality.revision.version == 2


@pytest.mark.parametrize(("version", "real"), [(2, 0), (1, 1)])
def test_prioritize_score_over_proper_or_real_when_propers_are_not_preferred(prio: Prioritize, version: int, real: int) -> None:
    prio.ctx.config.download_propers_and_repacks = ProperDownloadTypes.DoNotPrefer
    remote1, remote2 = prio.remote([1], tqm(TQ.WEBDL1080p, 1, 0)), prio.remote([1], tqm(TQ.WEBDL1080p, version, real))
    remote1.custom_format_score, remote2.custom_format_score = 10, 0
    first = prio.first(remote1, remote2)
    assert (first.parsed.quality.revision.version, first.parsed.quality.revision.real, first.custom_format_score) == (1, 0, 10)


def test_prioritize_by_indexer_priority(prio: Prioritize) -> None:
    remotes = [prio.remote([1], tqm(TQ.WEBDL1080p), indexer_priority=p) for p in (25, 50, 1)]
    assert prio.ordered(*remotes) == [remotes[2], remotes[0], remotes[1]]


def test_prioritize_indexer_priority_is_not_preferred_over_quality(prio: Prioritize) -> None:
    r1 = prio.remote([1], tqm(TQ.HDTV720p), indexer_priority=25)
    r2 = prio.remote([1], tqm(TQ.WEBDL1080p), indexer_priority=50)
    r3 = prio.remote([1], tqm(TQ.SDTV), indexer_priority=1)
    r4 = prio.remote([1], tqm(TQ.WEBDL1080p), indexer_priority=25)
    assert prio.ordered(r1, r2, r3, r4) == [r4, r2, r1, r3]


# -- AcceptableSizeSpecificationFixture -----------------------------------------------------------------------------


class Size:
    def __init__(self) -> None:
        self.series = series(seasons=[Season(1), Season(2)])
        self.season = episodes(10, runtime=30)
        self.ctx = tv_context(episodes_in_season=lambda series_id, number: self.season if number == 1 else [])
        self.ctx.quality_sizes = {
            TQ.SDTV.id: QualitySize(min_size=2, max_size=10),
            TQ.RAWHD.id: QualitySize(min_size=2, max_size=None),
            TQ.WEBDL720p.id: QualitySize(min_size=2, max_size=20),
            TQ.WEBRip720p.id: QualitySize(min_size=2, max_size=20),
        }
        self.single = remote(self.series, [Episode(id=1, season_number=1, episode_number=1, runtime=30)], tqm(TQ.SDTV, 2))
        self.multi = remote(self.series, episodes(2, runtime=30), tqm(TQ.SDTV, 2))
        self.multi_set = remote(self.series, episodes(6, runtime=30), tqm(TQ.SDTV, 2))

    def with_size(self, min_size: float | None, max_size: float | None) -> None:
        self.ctx.quality_sizes[TQ.SDTV.id] = QualitySize(min_size=min_size, max_size=max_size)

    def accepted(self, subject: RemoteEpisode, size_mb: float | None = None, size: int | None = None) -> bool:
        subject.release.size = size if size is not None else megabytes(size_mb or 0)
        return AcceptableSizeSpecification(self.ctx).is_satisfied_by(subject, INFO).accepted


@pytest.fixture
def size() -> Size:
    return Size()


@pytest.mark.parametrize(("runtime", "mb", "expected"), [(30, 50, False), (30, 250, True), (30, 500, False), (60, 100, False), (60, 500, True), (60, 1000, False)])
def test_size_single_episode(size: Size, runtime: int, mb: int, expected: bool) -> None:
    size.series.runtime = runtime
    size.single.episodes[0].id, size.single.episodes[0].runtime = 5, runtime
    assert size.accepted(size.single, mb) is expected


@pytest.mark.parametrize(("runtime", "mb", "expected"), [(30, 250, True), (30, 1000, False), (60, 250, True), (60, 2000, False)])
@pytest.mark.parametrize("which", [0, -1])
def test_size_first_and_last_episode_of_season(size: Size, runtime: int, mb: int, expected: bool, which: int) -> None:
    size.series.runtime = runtime
    size.single.episodes[0].id, size.single.episodes[0].runtime = size.season[which].id, size.season[0].runtime
    assert size.accepted(size.single, mb) is expected


@pytest.mark.parametrize(("runtime", "mb", "expected"), [(30, 50, False), (30, 250, True), (30, 500, False), (60, 100, False), (60, 500, True), (60, 1000, False)])
@pytest.mark.parametrize(("which", "count"), [("multi", 2), ("multi_set", 6)])
def test_size_multi_episode(size: Size, runtime: int, mb: int, expected: bool, which: str, count: int) -> None:
    subject: RemoteEpisode = getattr(size, which)
    size.series.runtime = runtime
    for e in subject.episodes:
        e.runtime = runtime
    assert size.accepted(subject, mb * count) is expected


def test_size_true_if_size_is_zero(size: Size) -> None:
    size.with_size(10, 20)
    size.series.runtime = 30
    assert size.accepted(size.single, size=0)


@pytest.mark.parametrize(("runtime", "bytes_"), [(30, 18457280000), (60, 36857280000)])
def test_size_true_if_unlimited(size: Size, runtime: int, bytes_: int) -> None:
    size.with_size(2, None)
    size.series.runtime = runtime
    size.single.episodes[0].runtime = runtime
    assert size.accepted(size.single, size=bytes_)


def test_size_treats_daily_series_as_single_episode(size: Size) -> None:
    size.series.runtime, size.series.series_type = 60, "daily"
    size.single.episodes[0].runtime = 60
    assert size.accepted(size.single, 300)


def test_size_uses_grouped_quality_limits(size: Size) -> None:
    size.single.parsed.quality = tqm(TQ.WEBDL720p)
    size.series.runtime, size.series.series_type = 30, "daily"
    assert size.accepted(size.single, 500)


def test_size_true_if_rawhd(size: Size) -> None:
    size.single.parsed.quality = tqm(TQ.RAWHD)
    size.series.runtime, size.series.series_type = 45, "daily"
    assert size.accepted(size.single, 8000)


def test_size_true_for_special(size: Size) -> None:
    size.single.parsed.special = True
    assert size.accepted(size.single, 1)


def test_size_series_runtime_zero_single_episode_not_from_first_season(size: Size) -> None:
    size.series.runtime = 0
    episode = size.single.episodes[0]
    episode.id, episode.season_number, episode.runtime = 5, 2, 0
    assert not size.accepted(size.single, 200)


@pytest.mark.parametrize(("days", "expected"), [(7, False), (0, True)])
def test_size_series_runtime_zero_single_episode_aired_relative_to_pilot(size: Size, days: int, expected: bool) -> None:
    """More than 24 hours after the season's first episode aired: no 45 minute fallback (Sonarr adds 7 days or 1 hour)."""
    size.series.runtime = 0
    episode = size.single.episodes[0]
    episode.id, episode.season_number, episode.episode_number, episode.runtime = 5, 1, 2, 0
    assert size.season[0].air_date is not None
    episode.air_date = size.season[0].air_date + timedelta(days=days)
    assert size.accepted(size.single, 200) is expected


def test_size_series_runtime_zero_multi_episode_not_from_first_season(size: Size) -> None:
    size.series.runtime = 0
    for e in size.multi.episodes:
        e.season_number, e.runtime = 2, 0
    assert not size.accepted(size.multi, 200)


@pytest.mark.parametrize(("days", "expected"), [(7, False), (0, True)])
def test_size_series_runtime_zero_multi_episode_aired_relative_to_pilot(size: Size, days: int, expected: bool) -> None:
    size.series.runtime = 0
    assert size.season[0].air_date is not None
    for e in size.multi.episodes:
        e.season_number, e.runtime, e.air_date = 1, 0, size.season[0].air_date + timedelta(days=days)
    assert size.accepted(size.multi, 200) is expected


def test_size_uses_series_runtime_if_episode_runtime_is_not_set(size: Size) -> None:
    size.series.runtime = 30
    for e in size.single.episodes:
        e.season_number, e.runtime, e.air_date = 1, 0, size.season[0].air_date
    assert size.accepted(size.single, 200)


# -- FullSeason / MultiSeason ---------------------------------------------------------------------------------------


@pytest.fixture
def season_pack() -> RemoteEpisode:
    show = series(id=1234)
    pack = remote(show, episodes(3, series_id=show.id, air_date=days_from_today(-8)), full_season=True)
    pack.release.title = "Series.Title.S01.720p.BluRay.X264-RlsGrp"
    return pack


def full_season_ok(subject: RemoteEpisode) -> bool:
    return FullSeasonSpecification(tv_context()).is_satisfied_by(subject, INFO).accepted


def test_full_season_true_if_is_not_a_full_season(season_pack: RemoteEpisode) -> None:
    season_pack.parsed.full_season = False
    season_pack.episodes[-1].air_date = days_from_today(2)
    assert full_season_ok(season_pack)


def test_full_season_true_if_all_episodes_have_aired(season_pack: RemoteEpisode) -> None:
    assert full_season_ok(season_pack)


def test_full_season_true_if_all_episodes_will_have_aired_in_the_next_24_hours(season_pack: RemoteEpisode) -> None:
    season_pack.episodes[-1].air_date = days_from_today(1)
    assert full_season_ok(season_pack)


def test_full_season_false_if_one_episode_has_not_aired(season_pack: RemoteEpisode) -> None:
    season_pack.episodes[-1].air_date = days_from_today(2)
    assert not full_season_ok(season_pack)


def test_full_season_false_if_an_episode_does_not_have_an_air_date(season_pack: RemoteEpisode) -> None:
    season_pack.episodes[-1].air_date = None
    assert not full_season_ok(season_pack)


@pytest.mark.parametrize(("seasons", "expected"), [([1], True), ([1, 2, 3, 4, 5], False)])
def test_multi_season(season_pack: RemoteEpisode, seasons: list[int], expected: bool) -> None:
    season_pack.parsed.season_numbers = seasons
    season_pack.release.title = "Series.Title.S01-05.720p.BluRay.X264-RlsGrp"
    assert MultiSeasonSpecification(tv_context()).is_satisfied_by(season_pack, INFO).accepted is expected


# -- MonitoredEpisodeSpecificationFixture ----------------------------------------------------------------------------


class Monitored:
    def __init__(self) -> None:
        self.series = series(monitored=True)
        self.first = Episode(id=1, monitored=True)
        self.second = Episode(id=2, monitored=True)
        self.single = remote(self.series, [self.first])
        self.multi = remote(self.series, [self.first, self.second])

    def ok(self, subject: RemoteEpisode, criteria: TvSearchCriteria | None = None) -> bool:
        return MonitoredEpisodeSpecification(tv_context()).is_satisfied_by(subject, ReleaseDecisionInformation(search_criteria=criteria)).accepted


@pytest.fixture
def mon() -> Monitored:
    return Monitored()


def test_monitored_episode_true(mon: Monitored) -> None:
    assert mon.ok(mon.single) and mon.ok(mon.multi)


def test_monitored_unmonitored_series_is_skipped(mon: Monitored) -> None:
    mon.series.monitored = False
    assert not mon.ok(mon.multi)


@pytest.mark.parametrize(("first", "second", "subject"), [(False, True, "single"), (False, False, "multi"), (False, True, "multi"), (True, False, "multi")])
def test_monitored_unmonitored_episodes_return_false(mon: Monitored, first: bool, second: bool, subject: str) -> None:
    mon.first.monitored, mon.second.monitored = first, second
    assert not mon.ok(getattr(mon, subject))


def test_monitored_true_for_single_episode_search(mon: Monitored) -> None:
    mon.series.monitored = False
    assert mon.ok(mon.single, TvSearchCriteria(kind="episode"))


def test_monitored_true_if_episode_is_monitored_for_season_search(mon: Monitored) -> None:
    assert mon.ok(mon.single, TvSearchCriteria(kind="season"))


def test_monitored_false_if_episode_is_not_monitored_for_season_search(mon: Monitored) -> None:
    mon.first.monitored = False
    assert not mon.ok(mon.single, TvSearchCriteria(kind="season", monitored_episodes_only=True))


@pytest.mark.parametrize(("monitored_only", "expected"), [(False, True), (True, False)])
def test_monitored_episodes_only_flag(mon: Monitored, monitored_only: bool, expected: bool) -> None:
    mon.first.monitored = False
    assert mon.ok(mon.single, TvSearchCriteria(kind="episode", monitored_episodes_only=monitored_only)) is expected


def test_monitored_false_if_not_all_episodes_are_monitored_for_season_pack_release(mon: Monitored) -> None:
    mon.second.monitored = False
    mon.multi.parsed.full_season = True
    assert not mon.ok(mon.multi)


# -- SameEpisodesSpecificationFixture --------------------------------------------------------------------------------


def same_episodes_ok(release_episodes: list[Episode], in_file: dict[int, list[Episode]]) -> bool:
    ctx = tv_context(episodes_in_file=lambda file_id: in_file.get(file_id, []))
    return SameEpisodesGrabSpecification(ctx).is_satisfied_by(remote(series(), release_episodes), INFO).accepted


def test_same_episodes_no_upgrade_when_new_release_contains_less_episodes() -> None:
    eps = episodes(2, episode_file_id=1)
    assert not same_episodes_ok([eps[0]], {1: eps})


def test_same_episodes_upgrade_when_new_release_contains_more_episodes() -> None:
    eps = episodes(2, episode_file_id=1)
    assert same_episodes_ok(eps, {1: [eps[0]]})


def test_same_episodes_upgrade_when_new_release_contains_the_same_episodes() -> None:
    eps = episodes(2, episode_file_id=1)
    assert same_episodes_ok(eps, {1: eps})


def test_same_episodes_upgrade_when_release_contains_the_same_episodes_as_multiple_files() -> None:
    # Builder<Episode>.CreateListOfSize(2) numbers EpisodeFileId 1 and 2
    eps = [Episode(id=1, episode_number=1, episode_file_id=1), Episode(id=2, episode_number=2, episode_file_id=2)]
    assert same_episodes_ok(eps, {1: [eps[0]], 2: [eps[1]]})
