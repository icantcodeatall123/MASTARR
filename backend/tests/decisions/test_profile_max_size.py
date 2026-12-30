"""Mastarr's quality profile maximum file size: a release bigger than the profile allows is rejected whatever its
quality (a series: per episode, so a season pack by its size per episode)."""

from __future__ import annotations

import pytest

from mastarr.decisions.core import ReleaseDecisionInformation
from mastarr.decisions.movie.models import DownloadRejectionReason, Movie, MovieMetadata, RemoteMovie
from mastarr.decisions.movie.specifications import ProfileMaximumSizeSpecification
from mastarr.decisions.tv.specifications import ProfileMaximumSizeSpecification as TvProfileMaximumSizeSpecification

from .context import context
from .helpers import profile, release
from .tv_helpers import episodes, remote, series, tv_context

GiB = 1024**3
INFO = ReleaseDecisionInformation()


@pytest.mark.parametrize(
    ("limit", "size", "expected"),
    [(None, 80 * GiB, True), (0, 80 * GiB, True), (25, 24 * GiB, True), (25, 25 * GiB, True), (25, 25 * GiB + 1, False), (25, 0, True), (12.5, 13 * GiB, False)],
)
def test_movie_profile_maximum(limit: float | None, size: int, expected: bool) -> None:
    movie = Movie(metadata=MovieMetadata(title="Heat"), quality_profile=profile(name="HD-1080p", max_file_size=limit))
    decision = ProfileMaximumSizeSpecification(context()).is_satisfied_by(RemoteMovie(movie=movie, release=release(size=size)), INFO)
    assert decision.accepted is expected
    if not expected:
        assert decision.reason == DownloadRejectionReason.ProfileMaximumSizeExceeded
        assert "HD-1080p" in decision.message


@pytest.mark.parametrize(
    ("count", "size", "expected"),
    [(1, 3 * GiB, True), (1, 5 * GiB, False), (10, 30 * GiB, True), (10, 45 * GiB, False)],  # limit 4 GiB an episode
)
def test_episode_profile_maximum(count: int, size: int, expected: bool) -> None:
    show = series(quality_profile=profile(name="HD-720p", max_file_size=4))
    subject = remote(show, episodes(count))
    subject.release.size = size
    assert TvProfileMaximumSizeSpecification(tv_context()).is_satisfied_by(subject, INFO).accepted is expected



def test_a_season_pack_may_be_the_episode_limit_times_its_episodes() -> None:
    show = series(quality_profile=profile(name="HD-720p", max_file_size=4))
    subject = remote(show, episodes(10))
    subject.release.size = 40 * GiB  # 4 GiB x 10 episodes: allowed
    assert TvProfileMaximumSizeSpecification(tv_context()).is_satisfied_by(subject, INFO).accepted
    subject.release.size = 40 * GiB + 1
    decision = TvProfileMaximumSizeSpecification(tv_context()).is_satisfied_by(subject, INFO)
    assert decision.message == "40.0 GB is larger than 40.0 GB, the most the HD-720p profile grabs for 10 episodes (4.0 GB an episode)"
