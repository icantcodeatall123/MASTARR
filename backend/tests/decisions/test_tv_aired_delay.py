"""Mastarr's episode delay (the TV side of Radarr's availability delay): automatic grabs wait the set hours after an
episode airs; searches you start yourself don't."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from mastarr.decisions.core import DecisionConfig, ReleaseDecisionInformation, TvSearchCriteria
from mastarr.decisions.movie.models import DownloadRejectionReason
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.models import Episode
from mastarr.decisions.tv.specifications import AiredDelaySpecification

from .tv_helpers import remote, series


def decide(aired_hours_ago: float, delay: int, criteria: TvSearchCriteria | None = None):  # type: ignore[no-untyped-def]
    episode = Episode(id=1, season_number=1, episode_number=1, aired_at=datetime.now(UTC) - timedelta(hours=aired_hours_ago))
    spec = AiredDelaySpecification(SeriesDecisionContext(config=DecisionConfig(episode_search_delay=delay)))
    return spec.is_satisfied_by(remote(series(), [episode]), ReleaseDecisionInformation(search_criteria=criteria))


def test_rss_waits_for_the_delay() -> None:
    held = decide(aired_hours_ago=2, delay=6)
    assert not held.accepted and held.reason == DownloadRejectionReason.EpisodeAiredRecently
    assert decide(aired_hours_ago=7, delay=6).accepted


def test_no_delay_and_user_searches_are_never_held() -> None:
    assert decide(aired_hours_ago=0.5, delay=0).accepted
    assert decide(aired_hours_ago=0.5, delay=6, criteria=TvSearchCriteria(user_invoked_search=True)).accepted
    assert not decide(aired_hours_ago=0.5, delay=6, criteria=TvSearchCriteria(user_invoked_search=False)).accepted
