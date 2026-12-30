"""Radarr DecisionEngineTests: HistorySpecificationFixture, AlreadyImportedSpecificationFixture, RepackSpecificationFixture,
RssSync/{ProperSpecificationFixture,IndexerTagSpecificationFixture}, Search/{MovieSpecificationFixture,TorrentSeedingSpecificationFixture}.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from mastarr.decisions.context import IndexerInfo
from mastarr.decisions.core import ProperDownloadTypes, ReleaseDecisionInformation, SearchCriteria
from mastarr.decisions.movie.models import Movie, MovieFile, MovieHistory, MovieHistoryEventType, RemoteMovie
from mastarr.decisions.movie.specifications import (
    AlreadyImportedSpecification,
    HistorySpecification,
    IndexerTagSpecification,
    MovieSpecification,
    ProperSpecification,
    RepackSpecification,
    TorrentSeedingSpecification,
)
from mastarr.indexers.release import DownloadProtocol

from .context import context
from .helpers import Q, FormatHelper, parsed, profile, qm, release

INFO = ReleaseDecisionInformation()
SEARCH = ReleaseDecisionInformation(False, SearchCriteria())
E = MovieHistoryEventType


def now() -> datetime:
    return datetime.now(UTC)


# -- HistorySpecificationFixture ---------------------------------------------------------------------------


class History:
    UPGRADABLE = qm(Q.SDTV, 1)
    NOT_UPGRADABLE = qm(Q.HDTV1080p, 2)

    def __init__(self) -> None:
        p = profile(cutoff=Q.Bluray1080p.id, format_items=FormatHelper().sample_format_items("None"), min_format_score=0, upgrade_allowed=True)
        self.movie = Movie(id=1, quality_profile=p)
        self.remote = RemoteMovie(movie=self.movie, parsed=parsed(qm(Q.DVD, 2)), custom_formats=[], release=release())
        self.history: list[MovieHistory] = []
        self.ctx = context(history_formats=[], history_for_movie=lambda movie_id: self.history if movie_id == 1 else [])
        self.ctx.config.enable_completed_download_handling = True

    def given_most_recent(self, download_id: str | None, quality, date: datetime, event_type: MovieHistoryEventType) -> None:  # type: ignore[no-untyped-def]
        self.history = [MovieHistory(event_type=event_type, quality=quality, date=date, download_id=download_id)]

    def given_cdh_disabled(self) -> None:
        self.ctx.config.enable_completed_download_handling = False

    def ok(self, information: ReleaseDecisionInformation = INFO) -> bool:
        return HistorySpecification(self.ctx).is_satisfied_by(self.remote, information).accepted


@pytest.fixture
def history() -> History:
    return History()


def test_history_true_if_it_is_a_search(history: History) -> None:
    assert history.ok(SEARCH)


def test_history_true_if_latest_history_item_is_null(history: History) -> None:
    assert history.ok()


def test_history_true_if_latest_history_item_is_not_grabbed(history: History) -> None:
    history.given_most_recent("", History.NOT_UPGRADABLE, now(), E.DownloadFailed)
    assert history.ok()


def test_history_true_if_latest_history_item_is_older_than_twelve_hours(history: History) -> None:
    history.given_most_recent("", History.NOT_UPGRADABLE, now() - timedelta(hours=13), E.Grabbed)
    assert history.ok()


def test_history_be_upgradable_if_only_movie_is_upgradable(history: History) -> None:
    history.given_most_recent("", History.UPGRADABLE, now(), E.Grabbed)
    assert history.ok()


def test_history_not_be_upgradable_if_movie_is_of_same_quality_as_existing(history: History) -> None:
    history.movie.quality_profile = profile(cutoff=Q.Bluray1080p.id, upgrade_allowed=False)
    history.remote.parsed.quality = qm(Q.WEBDL1080p, 1)
    history.given_most_recent("", qm(Q.WEBDL1080p, 1), now(), E.Grabbed)
    assert not history.ok()


def test_history_not_be_upgradable_if_cutoff_already_met(history: History) -> None:
    history.movie.quality_profile = profile(cutoff=Q.WEBDL1080p.id)
    history.remote.parsed.quality = qm(Q.WEBDL1080p, 1)
    history.given_most_recent("", qm(Q.Bluray1080p, 1), now(), E.Grabbed)
    assert not history.ok()


def test_history_false_if_latest_history_item_is_only_one_hour_old(history: History) -> None:
    history.given_most_recent("", History.NOT_UPGRADABLE, now() - timedelta(hours=1), E.Grabbed)
    assert not history.ok()


def test_history_false_if_latest_history_has_a_download_id_and_cdh_is_disabled(history: History) -> None:
    history.given_cdh_disabled()
    history.given_most_recent("test", History.UPGRADABLE, now() - timedelta(days=100), E.Grabbed)
    assert history.ok()


def test_history_false_if_cutoff_already_met_and_cdh_is_disabled(history: History) -> None:
    history.given_cdh_disabled()
    history.movie.quality_profile = profile(cutoff=Q.WEBDL1080p.id)
    history.remote.parsed.quality = qm(Q.Bluray1080p, 1)
    history.given_most_recent("test", qm(Q.WEBDL1080p, 1), now() - timedelta(days=100), E.Grabbed)
    assert not history.ok()


def test_history_false_if_only_movie_is_not_upgradable_and_cdh_is_disabled(history: History) -> None:
    history.given_cdh_disabled()
    history.given_most_recent("test", History.NOT_UPGRADABLE, now() - timedelta(days=100), E.Grabbed)
    assert not history.ok()


# -- AlreadyImportedSpecificationFixture -------------------------------------------------------------------

TITLE = "Movie.Title.2018.720p.HDTV.x264-Radarr"
HDTV720P, HDTV1080P = qm(Q.HDTV720p), qm(Q.HDTV1080p)


class Imported:
    def __init__(self) -> None:
        self.movie = Movie(id=1, movie_file_id=1)
        self.remote = RemoteMovie(movie=self.movie, parsed=parsed(HDTV720P), release=release(title="Title1"))
        self.history: list[MovieHistory] = []
        self.ctx = context(history_for_movie=lambda movie_id: self.history)

    def given_history_item(self, download_id: str | None, source_title: str, quality, event_type: MovieHistoryEventType) -> None:  # type: ignore[no-untyped-def]
        self.history.append(MovieHistory(event_type=event_type, quality=quality, date=now(), download_id=download_id, source_title=source_title))

    def given_torrent(self, info_hash: str | None) -> None:
        self.remote.release = release(title="Title1", download_protocol=DownloadProtocol.TORRENT, info_hash=info_hash)

    def ok(self) -> bool:
        return AlreadyImportedSpecification(self.ctx).is_satisfied_by(self.remote, INFO).accepted


@pytest.fixture
def imported() -> Imported:
    return Imported()


def new_id() -> str:
    return str(uuid.uuid4()).upper()


def test_imported_accepted_if_cdh_is_disabled(imported: Imported) -> None:
    imported.ctx.config.enable_completed_download_handling = False
    assert imported.ok()


def test_imported_accepted_if_movie_does_not_have_a_file(imported: Imported) -> None:
    imported.movie.movie_file_id = 0
    assert imported.ok()


def test_imported_accepted_if_movie_does_not_have_grabbed_event(imported: Imported) -> None:
    assert imported.ok()


def test_imported_accepted_if_movie_does_not_have_imported_event(imported: Imported) -> None:
    imported.given_history_item(new_id(), TITLE, HDTV720P, E.Grabbed)
    assert imported.ok()


def test_imported_accepted_if_grabbed_and_imported_quality_is_the_same(imported: Imported) -> None:
    download_id = new_id()
    imported.given_history_item(download_id, TITLE, HDTV720P, E.Grabbed)
    imported.given_history_item(download_id, TITLE, HDTV720P, E.DownloadFolderImported)
    assert imported.ok()


def test_imported_accepted_if_grabbed_download_id_and_release_torrent_hash_is_unknown(imported: Imported) -> None:
    download_id = new_id()
    imported.given_history_item(download_id, TITLE, HDTV720P, E.Grabbed)
    imported.given_history_item(download_id, TITLE, HDTV1080P, E.DownloadFolderImported)
    imported.given_torrent(None)
    assert imported.ok()


def test_imported_accepted_if_grabbed_download_does_not_have_an_id(imported: Imported) -> None:
    download_id = new_id()
    imported.given_history_item(None, TITLE, HDTV720P, E.Grabbed)
    imported.given_history_item(download_id, TITLE, HDTV1080P, E.DownloadFolderImported)
    imported.given_torrent(download_id)
    assert imported.ok()


def test_imported_rejected_if_grabbed_download_id_matches_release_torrent_hash(imported: Imported) -> None:
    download_id = new_id()
    imported.given_history_item(download_id, TITLE, HDTV720P, E.Grabbed)
    imported.given_history_item(download_id, TITLE, HDTV1080P, E.DownloadFolderImported)
    imported.given_torrent(download_id)
    assert not imported.ok()


def test_imported_rejected_if_release_title_matches_grabbed_event_source_title(imported: Imported) -> None:
    # Radarr's test sets the matching hash too; this one checks the title branch on its own as well.
    download_id = new_id()
    imported.given_history_item(download_id, TITLE, HDTV720P, E.Grabbed)
    imported.given_history_item(download_id, TITLE, HDTV1080P, E.DownloadFolderImported)
    imported.given_torrent(download_id)
    assert not imported.ok()
    imported.remote.release = release(title=TITLE.lower(), download_protocol=DownloadProtocol.TORRENT, info_hash=None)
    assert not imported.ok()


# -- RepackSpecificationFixture ----------------------------------------------------------------------------


class Repack:
    def __init__(self) -> None:
        self.parsed = parsed(qm(Q.SDTV, 2), release_group="Radarr")
        self.movie = Movie(movie_file_id=0)
        self.ctx = context()

    def given_file(self, quality, release_group: str) -> None:  # type: ignore[no-untyped-def]
        self.movie.movie_file_id = 1
        self.movie.movie_file = MovieFile(quality=quality, release_group=release_group)

    def ok(self) -> bool:
        remote = RemoteMovie(movie=self.movie, parsed=self.parsed, release=release())
        return RepackSpecification(self.ctx).is_satisfied_by(remote, INFO).accepted


@pytest.fixture
def repack() -> Repack:
    return Repack()


def test_repack_true_if_it_is_not_a_repack(repack: Repack) -> None:
    assert repack.ok()


def test_repack_true_if_there_are_is_no_movie_file(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    assert repack.ok()


def test_repack_true_if_is_a_repack_for_a_different_quality(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    repack.given_file(qm(Q.DVD), "Radarr")
    assert repack.ok()


def test_repack_true_if_is_a_repack_for_existing_file(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    repack.given_file(qm(Q.SDTV), "Radarr")
    assert repack.ok()


def test_repack_false_if_is_a_repack_for_a_different_file(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    repack.given_file(qm(Q.SDTV), "NotRadarr")
    assert not repack.ok()


def test_repack_false_if_release_group_for_existing_file_is_unknown(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    repack.given_file(qm(Q.SDTV), "")
    assert not repack.ok()


def test_repack_false_if_release_group_for_release_is_unknown(repack: Repack) -> None:
    repack.parsed.quality.revision.is_repack = True
    repack.parsed.release_group = None
    repack.given_file(qm(Q.SDTV), "Radarr")
    assert not repack.ok()


@pytest.mark.parametrize(
    ("propers", "expected"),
    [(ProperDownloadTypes.DoNotUpgrade, False), (ProperDownloadTypes.PreferAndUpgrade, True), (ProperDownloadTypes.DoNotPrefer, True)],
)
def test_repack_download_propers_and_repacks(repack: Repack, propers: ProperDownloadTypes, expected: bool) -> None:
    repack.ctx.config.download_propers_and_repacks = propers
    repack.parsed.quality.revision.is_repack = True
    repack.given_file(qm(Q.SDTV), "Radarr")
    assert repack.ok() is expected


# -- RssSync/ProperSpecificationFixture --------------------------------------------------------------------


class Proper:
    def __init__(self) -> None:
        self.first_file = MovieFile(quality=qm(Q.Bluray1080p, 1), date_added=now())
        movie = Movie(quality_profile=profile(cutoff=Q.Bluray1080p.id), movie_file=self.first_file)
        self.remote = RemoteMovie(movie=movie, parsed=parsed(qm(Q.DVD, 2)), release=release())
        self.ctx = context()

    def with_first_file_upgradable(self) -> None:
        self.first_file.quality = qm(Q.SDTV)

    def ok(self, information: ReleaseDecisionInformation = INFO) -> bool:
        return ProperSpecification(self.ctx).is_satisfied_by(self.remote, information).accepted


@pytest.fixture
def proper() -> Proper:
    return Proper()


def today() -> datetime:
    return now().replace(hour=0, minute=0, second=0, microsecond=0)


def test_proper_false_when_movie_file_was_added_more_than_7_days_ago(proper: Proper) -> None:
    proper.first_file.quality.quality = Q.DVD
    proper.first_file.date_added = today() - timedelta(days=30)
    assert not proper.ok()


def test_proper_true_when_movie_file_was_added_more_than_7_days_ago_but_proper_is_for_better_quality(proper: Proper) -> None:
    proper.with_first_file_upgradable()
    proper.first_file.date_added = today() - timedelta(days=30)
    assert proper.ok()


def test_proper_true_when_file_was_added_more_than_7_days_ago_but_is_for_search(proper: Proper) -> None:
    proper.with_first_file_upgradable()
    proper.first_file.date_added = today() - timedelta(days=30)
    assert proper.ok(SEARCH)


@pytest.mark.parametrize(
    ("propers", "expected"),
    [(ProperDownloadTypes.DoNotUpgrade, False), (ProperDownloadTypes.PreferAndUpgrade, True), (ProperDownloadTypes.DoNotPrefer, True)],
)
def test_proper_added_today(proper: Proper, propers: ProperDownloadTypes, expected: bool) -> None:
    proper.ctx.config.download_propers_and_repacks = propers
    proper.first_file.quality.quality = Q.DVD
    proper.first_file.date_added = today()
    assert proper.ok() is expected


# -- RssSync/IndexerTagSpecificationFixture ----------------------------------------------------------------


@pytest.mark.parametrize(
    ("indexer_tags", "movie_tags", "indexer_id", "expected"),
    [
        (set(), set(), 1, True),  # indexer_and_movie_without_tags
        ({123}, set(), 1, False),  # indexer_with_tags_movie_without_tags
        (set(), {123}, 1, True),  # indexer_without_tags_movie_with_tags
        ({123, 456}, {123, 789}, 1, True),  # indexer_with_tags_movie_with_matching_tags
        ({456}, {123, 789}, 1, False),  # indexer_with_tags_movie_with_different_tags
        ({456}, {123, 789}, 0, True),  # release_without_indexerid
        ({456}, {123, 789}, 2, True),  # release_with_invalid_indexerid
    ],
)
def test_indexer_tags(indexer_tags: set[int], movie_tags: set[int], indexer_id: int, expected: bool) -> None:
    ctx = context(indexers={1: IndexerInfo(1, tags=frozenset(indexer_tags))})
    remote = RemoteMovie(movie=Movie(monitored=True, tags=movie_tags), release=release(indexer_id=indexer_id))
    assert IndexerTagSpecification(ctx).is_satisfied_by(remote, SEARCH).accepted is expected


# -- Search/MovieSpecificationFixture ----------------------------------------------------------------------


@pytest.mark.parametrize(("criteria_movie_id", "expected"), [(2, False), (1, True)])
def test_search_movie_matches(criteria_movie_id: int, expected: bool) -> None:
    remote = RemoteMovie(movie=Movie(id=1))
    information = ReleaseDecisionInformation(False, SearchCriteria(movie=Movie(id=criteria_movie_id)))
    assert MovieSpecification(context()).is_satisfied_by(remote, information).accepted is expected


# -- Search/TorrentSeedingSpecificationFixture -------------------------------------------------------------


class Seeding:
    def __init__(self) -> None:
        self.remote = RemoteMovie(movie=Movie(id=1), release=release(indexer_id=1, title="Series.Title.S01.720p.BluRay.X264-RlsGrp", seeders=0))
        self.ctx = context(indexers={1: IndexerInfo(1, minimum_seeders=5)})

    def ok(self) -> bool:
        return TorrentSeedingSpecification(self.ctx).is_satisfied_by(self.remote, INFO).accepted


@pytest.fixture
def seeding() -> Seeding:
    return Seeding()


def test_seeding_true_if_not_torrent(seeding: Seeding) -> None:
    seeding.remote.release = release(indexer_id=1, title="Series.Title.S01.720p.BluRay.X264-RlsGrp", download_protocol="unknown")
    assert seeding.ok()


def test_seeding_true_if_indexer_not_specified(seeding: Seeding) -> None:
    seeding.remote.release.indexer_id = 0
    assert seeding.ok()


def test_seeding_true_if_indexer_no_longer_exists(seeding: Seeding) -> None:
    seeding.ctx.indexers = {}
    assert seeding.ok()


def test_seeding_true_if_seeds_unknown(seeding: Seeding) -> None:
    seeding.remote.release.seeders = None
    assert seeding.ok()


@pytest.mark.parametrize(("seeders", "expected"), [(5, True), (6, True), (0, False), (4, False)])
def test_seeding_limit(seeding: Seeding, seeders: int, expected: bool) -> None:
    seeding.remote.release.seeders = seeders
    assert seeding.ok() is expected
