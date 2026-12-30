"""Radarr DecisionEngineTests: UpgradeAllowedSpecificationFixture, UpgradeDiskSpecificationFixture, QueueSpecificationFixture."""

from __future__ import annotations

from datetime import datetime

import pytest

from mastarr.customformats.calculation import CustomFormat
from mastarr.customformats.specifications import Resolution
from mastarr.decisions.core import ProperDownloadTypes, ReleaseDecisionInformation
from mastarr.decisions.movie.models import Movie, MovieFile, QueueItem, RemoteMovie
from mastarr.decisions.movie.specifications import QueueSpecification, UpgradeDiskSpecification
from mastarr.decisions.profile import FormatItem
from mastarr.decisions.upgradable import UpgradableSpecification
from mastarr.decisions.core import DecisionConfig

from .context import context
from .helpers import Q, FormatHelper, parsed, profile, qm, release, resolution_format

INFO = ReleaseDecisionInformation()


# -- UpgradeAllowedSpecificationFixture --------------------------------------------------------------------

ONE, TWO = CustomFormat(1, "One"), CustomFormat(2, "Two")


def allowed_profile(upgrade_allowed: bool):  # type: ignore[no-untyped-def]
    return profile(cutoff=Q.Bluray1080p.id, upgrade_allowed=upgrade_allowed, cutoff_format_score=100, format_items=[FormatItem(ONE, 50), FormatItem(TWO, 100)])


@pytest.mark.parametrize(
    ("upgrade_allowed", "current", "current_formats", "new", "new_formats", "expected"),
    [
        (False, qm(Q.DVD), [], qm(Q.Bluray1080p), [], False),  # quality better, formats same, upgrades off
        (False, qm(Q.DVD), [ONE], qm(Q.DVD), [TWO], False),  # custom format upgrade, upgrades off
        (True, qm(Q.DVD), [ONE], qm(Q.DVD), [TWO], True),
        (False, qm(Q.DVD), [ONE], qm(Q.DVD), [ONE], True),  # same score
        (True, qm(Q.DVD), [TWO], qm(Q.DVD), [ONE], True),  # lower score, upgrades on
        (False, qm(Q.DVD), [TWO], qm(Q.DVD), [ONE], True),  # lower score, upgrades off
        (True, qm(Q.DVD), [], qm(Q.Bluray1080p), [], True),
        (True, qm(Q.DVD), [], qm(Q.DVD), [], True),
        (False, qm(Q.DVD), [], qm(Q.DVD), [], True),
        (True, qm(Q.DVD), [], qm(Q.SDTV), [], True),
        (False, qm(Q.DVD), [], qm(Q.SDTV), [], True),
        (False, qm(Q.DVD, 1), [ONE], qm(Q.DVD, 2), [ONE], True),  # revision upgrade
    ],
)
def test_upgrade_allowed(upgrade_allowed, current, current_formats, new, new_formats, expected) -> None:  # type: ignore[no-untyped-def]
    assert UpgradableSpecification(DecisionConfig()).is_upgrade_allowed(allowed_profile(upgrade_allowed), current, current_formats, new, new_formats) is expected


# -- UpgradeDiskSpecificationFixture -----------------------------------------------------------------------


class Disk:
    def __init__(self) -> None:
        self.ctx = context(file_formats=[])
        self.first_file = MovieFile(id=1, quality=qm(Q.Bluray1080p, 2), date_added=datetime.now())
        p = profile(upgrade_allowed=True, cutoff=Q.Bluray1080p.id, format_items=FormatHelper().sample_format_items("None"), min_format_score=0)
        self.remote = RemoteMovie(movie=Movie(id=1, movie_file_id=1, movie_file=self.first_file, quality_profile=p), parsed=parsed(qm(Q.DVD, 2)), custom_formats=[])

    def given_profile(self, **kwargs) -> None:  # type: ignore[no-untyped-def]
        self.remote.movie.quality_profile = profile(format_items=[], min_format_score=0, **kwargs)  # type: ignore[union-attr]

    def ok(self) -> bool:
        return UpgradeDiskSpecification(self.ctx).is_satisfied_by(self.remote, INFO).accepted


@pytest.fixture
def disk() -> Disk:
    return Disk()


def test_disk_no_existing_file(disk: Disk) -> None:
    disk.remote.movie.movie_file = None  # type: ignore[union-attr]
    assert disk.ok()


def test_disk_upgradable_if_only_movie_is_upgradable(disk: Disk) -> None:
    disk.first_file.quality = qm(Q.SDTV)
    assert disk.ok()


def test_disk_not_upgradable_if_qualities_are_the_same(disk: Disk) -> None:
    disk.first_file.quality = qm(Q.WEBDL1080p)
    disk.remote.parsed.quality = qm(Q.WEBDL1080p)
    assert not disk.ok()


def test_disk_not_upgradable_if_revision_downgrade_if_propers_are_preferred(disk: Disk) -> None:
    disk.first_file.quality = qm(Q.WEBDL1080p, 2)
    disk.remote.parsed.quality = qm(Q.WEBDL1080p)
    assert not disk.ok()


@pytest.mark.parametrize(
    ("file_quality", "new_quality", "expected"),
    [
        (qm(Q.HDTV720p, 2), None, False),  # equal to cutoff
        (qm(Q.Bluray1080p, 2), None, False),  # greater than cutoff
        (qm(Q.HDTV720p, 1), qm(Q.HDTV720p, 2), True),  # new is proper, existing isn't
        (qm(Q.HDTV720p, 2), qm(Q.Bluray1080p, 2), False),  # cutoff met, quality higher
        (qm(Q.SDTV, 2), qm(Q.Bluray1080p, 2), True),  # cutoff not met, new higher
        (qm(Q.SDTV, 2), None, True),  # cutoff not met
    ],
)
def test_disk_cutoff_hdtv720p(disk: Disk, file_quality, new_quality, expected) -> None:  # type: ignore[no-untyped-def]
    disk.given_profile(cutoff=Q.HDTV720p.id, upgrade_allowed=True)
    disk.first_file.quality = file_quality
    if new_quality is not None:
        disk.remote.parsed.quality = new_quality
    assert disk.ok() is expected


def test_disk_false_if_custom_formats_is_met_and_quality_and_format_higher(disk: Disk) -> None:
    my_format = resolution_format(1, "My Format", Resolution.R1080p)
    disk.given_profile(cutoff=Q.HDTV720p.id, upgrade_allowed=True)
    disk.remote.movie.quality_profile.format_items = FormatHelper(my_format).sample_format_items("My Format")  # type: ignore[union-attr]
    disk.first_file.quality = qm(Q.HDTV720p)
    disk.remote.parsed.quality = qm(Q.Bluray1080p)
    disk.ctx.file_formats = []
    disk.remote.custom_formats = [my_format]
    assert not disk.ok()


def test_disk_true_if_cutoffs_are_met_but_is_a_revision_upgrade(disk: Disk) -> None:
    disk.given_profile(cutoff=Q.HDTV1080p.id, upgrade_allowed=True)
    disk.first_file.quality = qm(Q.WEBDL1080p, 1)
    disk.remote.parsed.quality = qm(Q.WEBDL1080p, 2)
    assert disk.ok()


def test_disk_false_if_profile_does_not_allow_upgrades_but_cutoff_is_set_to_highest_quality(disk: Disk) -> None:
    disk.given_profile(cutoff=Q.RAWHD.id, upgrade_allowed=False)
    disk.first_file.quality = qm(Q.WEBDL1080p)
    disk.remote.parsed.quality = qm(Q.Bluray1080p)
    assert not disk.ok()


@pytest.mark.parametrize("revision_upgrade", [False, True])
def test_disk_false_if_upgrades_off_but_format_cutoff_is_above_current_score(disk: Disk, revision_upgrade: bool) -> None:
    my_format = resolution_format(1, "My Format", Resolution.R1080p)
    if revision_upgrade:
        disk.ctx.config.download_propers_and_repacks = ProperDownloadTypes.DoNotPrefer
    disk.given_profile(cutoff=Q.SDTV.id, cutoff_format_score=10000, upgrade_allowed=False)
    disk.remote.movie.quality_profile.format_items = [FormatItem(my_format, 50)]  # type: ignore[union-attr]
    disk.first_file.quality = qm(Q.WEBDL1080p, 1)
    disk.remote.parsed.quality = qm(Q.WEBDL1080p, 2 if revision_upgrade else 1)
    disk.ctx.file_formats = []
    disk.remote.custom_formats = [my_format]
    assert not disk.ok()


# -- QueueSpecificationFixture -----------------------------------------------------------------------------


class Queue:
    def __init__(self) -> None:
        self.movie = Movie(id=1, quality_profile=profile(format_items=[], min_format_score=0, upgrade_allowed=True))
        self.other_movie = Movie(id=2)
        self.release = release()
        self.remote = RemoteMovie(movie=self.movie, parsed=parsed(qm(Q.DVD)), custom_formats=[])
        self.items: list[QueueItem] = []
        self.ctx = context(remote_formats=[], queue=lambda: self.items)

    def given_queue(self, remotes: list[RemoteMovie], state: str = "downloading") -> None:
        self.items = [QueueItem(r, tracked_download_state=state) for r in remotes]

    def queued(self, quality, movie=None) -> RemoteMovie:  # type: ignore[no-untyped-def]
        return RemoteMovie(movie=movie or self.movie, parsed=parsed(quality), custom_formats=[], release=self.release)

    def ok(self) -> bool:
        return QueueSpecification(self.ctx).is_satisfied_by(self.remote, INFO).accepted


@pytest.fixture
def queue() -> Queue:
    return Queue()


def test_queue_empty(queue: Queue) -> None:
    assert queue.ok()


def test_queue_movie_doesnt_match(queue: Queue) -> None:
    queue.given_queue([RemoteMovie(movie=queue.other_movie)])
    assert queue.ok()


def test_queue_quality_in_queue_is_lower(queue: Queue) -> None:
    queue.movie.quality_profile.cutoff = Q.Bluray1080p.id
    queue.given_queue([queue.queued(qm(Q.SDTV))])
    assert queue.ok()


def test_queue_qualities_are_the_same(queue: Queue) -> None:
    queue.given_queue([queue.queued(qm(Q.DVD))])
    assert not queue.ok()


def test_queue_quality_in_queue_is_better(queue: Queue) -> None:
    queue.movie.quality_profile.cutoff = Q.Bluray1080p.id
    queue.given_queue([queue.queued(qm(Q.HDTV720p))])
    assert not queue.ok()


def test_queue_quality_in_queue_meets_cutoff(queue: Queue) -> None:
    queue.movie.quality_profile.cutoff = queue.remote.parsed.quality.quality.id
    queue.given_queue([queue.queued(qm(Q.HDTV720p))])
    assert not queue.ok()


def test_queue_rejection_names_the_queued_release(queue: Queue) -> None:
    """Mastarr: the download that blocks the release is named (it may be waiting unstarted in the client's queue)."""
    queue.movie.quality_profile.cutoff = queue.remote.parsed.quality.quality.id
    queue.given_queue([queue.queued(qm(Q.HDTV720p))])
    decision = QueueSpecification(queue.ctx).is_satisfied_by(queue.remote, INFO)
    assert decision.message == f"Quality for release in queue already meets cutoff: HDTV-720p v1 ({queue.release.title})"


def test_queue_better_quality_and_upgrades_not_allowed(queue: Queue) -> None:
    queue.movie.quality_profile.cutoff = Q.Bluray1080p.id
    queue.movie.quality_profile.upgrade_allowed = False
    queue.given_queue([queue.queued(qm(Q.Bluray1080p))])
    assert not queue.ok()


def test_queue_true_if_everything_is_the_same_for_failed_pending(queue: Queue) -> None:
    queue.movie.quality_profile.cutoff = Q.Bluray1080p.id
    queue.given_queue([queue.queued(qm(Q.DVD))], state="failedPending")
    assert queue.ok()


def test_queue_false_if_same_quality_non_proper_in_queue_and_propers_do_not_upgrade(queue: Queue) -> None:
    queue.remote.parsed.quality = qm(Q.HDTV720p, 2)
    queue.movie.quality_profile.cutoff = Q.HDTV720p.id
    queue.ctx.config.download_propers_and_repacks = ProperDownloadTypes.DoNotUpgrade
    queue.given_queue([queue.queued(qm(Q.HDTV720p))])
    assert not queue.ok()
