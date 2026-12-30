"""Mastarr's UnwantedVersionSpecification (upscaled and 3D releases) and hardcoded subs for episodes (after
Mediarium's "skip bad releases")."""

from __future__ import annotations

from dataclasses import replace

import pytest

from mastarr.decisions.core import DecisionConfig, ReleaseDecisionInformation
from mastarr.decisions.movie.models import Movie, MovieMetadata, RemoteMovie
from mastarr.decisions.movie.specifications import UnwantedVersionSpecification
from mastarr.decisions.tv.specifications import TvHardcodeSubsSpecification, TvUnwantedVersionSpecification

from .context import context
from .helpers import parsed, release
from .tv_helpers import episodes, remote, series, tv_context

INFO = ReleaseDecisionInformation()


def movie_ok(title: str, **config: bool) -> bool:
    subject = RemoteMovie(movie=Movie(metadata=MovieMetadata(title="Avatar")), release=release(title=title), parsed=parsed())
    return UnwantedVersionSpecification(context(config=DecisionConfig(**config))).is_satisfied_by(subject, INFO).accepted


@pytest.mark.parametrize(
    ("title", "ok"),
    [
        ("Avatar.2009.1080p.BluRay.x264-GRP", True),
        ("Avatar.2009.2160p.Upscaled.SDR.x265-GRP", False),
        ("Avatar.2009.2160p.AI.Upscale.HDR-GRP", False),
        ("Avatar.2009.1080p.UPS.x264-GRP", False),
        ("Ups.and.Downs.2010.1080p.WEB-DL-GRP", True),  # "Ups" in a title isn't UPS
        ("Avatar.2009.1080p.3D.HSBS.BluRay-GRP", False),
        ("Avatar.2009.1080p.BluRay.Half-OU-GRP", False),
        ("Step.Up.3D.2010.1080p.BluRay.x264-GRP", True),  # 3D before the year is the film's name
    ],
)
def test_movie_versions(title: str, ok: bool) -> None:
    assert movie_ok(title) is ok


def test_each_can_be_turned_off() -> None:
    assert movie_ok("Avatar.2009.2160p.Upscaled.SDR.x265-GRP", reject_upscaled=False)
    assert movie_ok("Avatar.2009.1080p.3D.HSBS.BluRay-GRP", reject_3d=False)


def test_episodes() -> None:
    show = series()
    subject = remote(show, episodes(1))
    ctx = tv_context()
    subject.release = replace(subject.release, title="Show.S01E01.1080p.3D.SBS.WEB-GRP")
    assert not TvUnwantedVersionSpecification(ctx).is_satisfied_by(subject, INFO).accepted
    subject.release = replace(subject.release, title="Show.S01E01.1080p.WEB.HC.KORSUB-GRP")
    assert not TvHardcodeSubsSpecification(ctx).is_satisfied_by(subject, INFO).accepted
    subject.release = replace(subject.release, title="Show.S01E01.1080p.WEB-GRP")
    assert TvHardcodeSubsSpecification(ctx).is_satisfied_by(subject, INFO).accepted
    assert TvUnwantedVersionSpecification(ctx).is_satisfied_by(subject, INFO).accepted
