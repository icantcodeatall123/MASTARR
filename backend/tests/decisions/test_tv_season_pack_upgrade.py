"""Settings > Media Management's season pack upgrades (Sonarr's SeasonPackUpgradeType: All, Threshold, Any) in
UpgradeDiskSpecification, and Mastarr's Any letting a pack with a missing episode past a profile without upgrades."""

from __future__ import annotations

import pytest

from mastarr.decisions.core import DecisionConfig, ReleaseDecisionInformation
from mastarr.decisions.profile import QualityProfile
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import EpisodeFile, RemoteEpisode
from mastarr.decisions.tv.specifications import UpgradeAllowedSpecification, UpgradeDiskSpecification

from .tv_helpers import TQ, default_qualities, episodes, remote, series, tqm

INFO = ReleaseDecisionInformation()


def context(mode: str, threshold: float = 100.0) -> SeriesDecisionContext:
    return SeriesDecisionContext(config=DecisionConfig(season_pack_upgrade=mode, season_pack_upgrade_threshold=threshold))


def pack(on_disk: int, missing: int, file_quality: TQ, upgrades: bool = True) -> RemoteEpisode:
    """A season pack at WEB-DL 1080p for a season with `on_disk` files at `file_quality` and `missing` episodes."""
    profile = QualityProfile(items=default_qualities(), cutoff=TQ.Bluray1080p.id, upgrade_allowed=upgrades)
    show = series(quality_profile=profile)
    eps = episodes(on_disk + missing, series_id=show.id)
    for i, e in enumerate(eps[:on_disk]):
        e.episode_file_id = i + 1
        e.episode_file = EpisodeFile(id=i + 1, series_id=show.id, season_number=1, quality=tqm(file_quality))
    return remote(show, eps, tqm(TQ.WEBDL1080p), full_season=True, season_numbers=[1])


@pytest.mark.parametrize(
    ("mode", "threshold", "accepted"),
    [("all", 100.0, False), ("threshold", 25.0, True), ("threshold", 50.0, False), ("any", 100.0, True)],
)
def test_one_missing_episode_of_four(mode: str, threshold: float, accepted: bool) -> None:
    # the files on disk are at the cutoff already: only the missing episode is an upgrade
    subject = pack(on_disk=3, missing=1, file_quality=TQ.Bluray1080p)
    decision = UpgradeDiskSpecification(context(mode, threshold)).is_satisfied_by(subject, INFO)
    assert decision.accepted is accepted
    if not accepted:
        assert "Upgradable: 1/4 (25%)" in decision.message


def test_any_needs_at_least_one_upgrade() -> None:
    subject = pack(on_disk=4, missing=0, file_quality=TQ.Bluray1080p)
    assert not UpgradeDiskSpecification(context("any")).is_satisfied_by(subject, INFO).accepted


def test_the_rejection_names_the_mode_and_threshold() -> None:
    subject = pack(on_disk=3, missing=1, file_quality=TQ.Bluray1080p)
    decision = UpgradeDiskSpecification(context("threshold", 75.0)).is_satisfied_by(subject, INFO)
    assert decision.message.endswith("Mode: Threshold, Threshold: 75%")


def test_any_lets_a_pack_with_a_missing_episode_past_a_profile_without_upgrades() -> None:
    subject = pack(on_disk=3, missing=1, file_quality=TQ.HDTV720p, upgrades=False)
    assert not UpgradeAllowedSpecification(context("all")).is_satisfied_by(subject, INFO).accepted
    assert UpgradeAllowedSpecification(context("any")).is_satisfied_by(subject, INFO).accepted
    assert UpgradeDiskSpecification(context("any")).is_satisfied_by(subject, INFO).accepted


def test_any_still_respects_a_profile_without_upgrades_when_nothing_is_missing() -> None:
    subject = pack(on_disk=4, missing=0, file_quality=TQ.HDTV720p, upgrades=False)
    assert not UpgradeAllowedSpecification(context("any")).is_satisfied_by(subject, INFO).accepted
