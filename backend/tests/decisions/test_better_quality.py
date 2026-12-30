"""Mastarr: Cutoff Unmet searches (and the scheduled search for upgrades) grab only a better quality than the file."""

from __future__ import annotations

from datetime import datetime

from mastarr.decisions.core import ReleaseDecisionInformation, SearchCriteria, TvSearchCriteria
from mastarr.decisions.movie.models import DownloadRejectionReason as R
from mastarr.decisions.movie.models import Movie, MovieFile, RemoteMovie
from mastarr.decisions.movie.specifications import BetterQualitySpecification
from mastarr.decisions.tv.models import EpisodeFile
from mastarr.decisions.tv.specifications import BetterQualitySpecification as TvBetterQuality

from .context import context
from .helpers import Q, parsed, profile, qm
from .tv_helpers import TQ, episodes, remote, series, tqm, tv_context


def movie_decision(file_quality, new_quality, quality_only: bool = True, has_file: bool = True):  # type: ignore[no-untyped-def]
    file = MovieFile(id=1, quality=file_quality, date_added=datetime.now()) if has_file else None
    movie = Movie(id=1, movie_file_id=1 if has_file else 0, movie_file=file, quality_profile=profile(cutoff=Q.Bluray2160p.id, upgrade_allowed=True))
    subject = RemoteMovie(movie=movie, parsed=parsed(new_quality), custom_formats=[])
    info = ReleaseDecisionInformation(search_criteria=SearchCriteria(movie=movie, quality_upgrades_only=quality_only))
    return BetterQualitySpecification(context()).is_satisfied_by(subject, info)


def test_a_better_quality_is_grabbed() -> None:
    assert movie_decision(qm(Q.WEBDL1080p), qm(Q.Bluray1080p)).accepted


def test_the_same_quality_is_not_even_as_a_proper() -> None:
    decision = movie_decision(qm(Q.Bluray1080p), qm(Q.Bluray1080p, 2))
    assert not decision.accepted and decision.reason == R.NotBetterQuality
    assert "Bluray-1080p" in (decision.message or "")


def test_a_lower_quality_is_not() -> None:
    assert not movie_decision(qm(Q.Bluray1080p), qm(Q.WEBDL720p)).accepted


def test_no_file_anything_goes() -> None:
    assert movie_decision(None, qm(Q.WEBDL720p), has_file=False).accepted


def test_other_searches_and_rss_keep_radarrs_rules() -> None:
    assert movie_decision(qm(Q.Bluray1080p), qm(Q.Bluray1080p, 2), quality_only=False).accepted
    file = MovieFile(id=1, quality=qm(Q.Bluray1080p), date_added=datetime.now())
    movie = Movie(id=1, movie_file_id=1, movie_file=file, quality_profile=profile(cutoff=Q.Bluray2160p.id))
    rss = ReleaseDecisionInformation()
    assert BetterQualitySpecification(context()).is_satisfied_by(RemoteMovie(movie=movie, parsed=parsed(qm(Q.Bluray1080p, 2))), rss).accepted


def tv_decision(file_qualities: list, new_quality, quality_only: bool = True):  # type: ignore[no-untyped-def]
    show = series()
    eps = episodes(len(file_qualities))
    for i, (episode, quality) in enumerate(zip(eps, file_qualities, strict=True), 1):
        if quality is not None:
            episode.episode_file_id = i
            episode.episode_file = EpisodeFile(id=i, series_id=show.id, season_number=1, quality=quality)
    subject = remote(show, eps, new_quality)
    info = ReleaseDecisionInformation(search_criteria=TvSearchCriteria(series=show, episodes=eps, quality_upgrades_only=quality_only))
    return TvBetterQuality(tv_context()).is_satisfied_by(subject, info)


def test_tv_better_than_every_file_it_replaces() -> None:
    assert tv_decision([tqm(TQ.HDTV720p), tqm(TQ.WEBDL720p)], tqm(TQ.WEBDL1080p)).accepted


def test_tv_not_when_one_file_is_as_good() -> None:
    decision = tv_decision([tqm(TQ.HDTV720p), tqm(TQ.WEBDL1080p)], tqm(TQ.WEBDL1080p, 2))
    assert not decision.accepted and decision.reason == R.NotBetterQuality


def test_tv_episodes_without_files_are_fine() -> None:
    assert tv_decision([None, tqm(TQ.HDTV720p)], tqm(TQ.WEBDL1080p)).accepted


def test_tv_ordinary_searches_keep_sonarrs_rules() -> None:
    assert tv_decision([tqm(TQ.WEBDL1080p)], tqm(TQ.WEBDL1080p, 2), quality_only=False).accepted
