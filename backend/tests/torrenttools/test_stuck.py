"""Mastarr's additions to the stall tracker: no seeders, and a percentage that doesn't move."""

from __future__ import annotations

from datetime import datetime, timedelta

from mastarr.torrenttools.stall import StallRules, TorrentCleanupTracker, TorrentSample

C0 = datetime(2026, 10, 15, 12, 0, 0)
RULES = StallRules(stalled_minutes=30, slow_minutes=0, min_speed_kib=0, skip_above_percent=90, no_seeders_minutes=60, stuck_minutes=120)


def m(minutes: float) -> datetime:
    return C0 + timedelta(minutes=minutes)


def sample(progress: float = 0.4, state: str = "downloading", swarm: int | None = 5, availability: float | None = None, tags: tuple[str, ...] = ()) -> TorrentSample:
    return TorrentSample("a", state, progress, int(progress * 1000), 100_000, 2, tags, swarm, availability)


def test_stuck_at_the_same_percentage_however_far_along() -> None:
    tracker = TorrentCleanupTracker()
    assert tracker.evaluate([sample(0.999)], RULES, C0) == []
    assert tracker.evaluate([sample(0.999)], RULES, m(119)) == []
    [flag] = tracker.evaluate([sample(0.999)], RULES, m(121))
    assert (flag.kind, flag.reason) == ("stuck", "stuck at 99.9% for 121 min")


def test_moving_resets_the_stuck_clock() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(0.40)], RULES, C0)
    tracker.evaluate([sample(0.41)], RULES, m(100))
    assert tracker.evaluate([sample(0.41)], RULES, m(200)) == []
    assert tracker.evaluate([sample(0.41)], RULES, m(221))[0].kind == "stuck"


def test_fetching_metadata_is_the_stalled_check_not_stuck() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(0.0, "metaDL")], RULES, C0)
    [flag] = tracker.evaluate([sample(0.0, "metaDL")], RULES, m(200))
    assert flag.kind == "stalled" and flag.reason.startswith("stuck downloading metadata")


def test_no_seeders_in_the_swarm() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(swarm=0, availability=0.62)], RULES, C0)
    assert tracker.evaluate([sample(0.4001, swarm=0, availability=0.62)], RULES, m(59)) == []
    [flag] = tracker.evaluate([sample(0.4002, swarm=0, availability=0.62)], RULES, m(61))
    assert (flag.kind, flag.reason) == ("noseeds", "no seeders for 61 min; only 62% of it is out there")


def test_no_seeders_but_a_whole_copy_among_the_peers_is_fine() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(swarm=0, availability=1.4)], RULES, C0)
    assert tracker.evaluate([sample(0.45, swarm=0, availability=1.4)], RULES, m(90)) == []


def test_a_client_that_doesnt_say_is_never_seedless() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(swarm=None)], RULES, C0)
    assert tracker.evaluate([sample(0.45, swarm=None)], RULES, m(90)) == []


def test_seeders_coming_back_reset_the_clock() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(swarm=0)], RULES, C0)
    tracker.evaluate([sample(0.41, swarm=3)], RULES, m(50))
    assert tracker.evaluate([sample(0.42, swarm=0)], RULES, m(70)) == []


def test_protected_tags_are_never_judged() -> None:
    tracker = TorrentCleanupTracker()
    tracker.evaluate([sample(0.999, swarm=0, tags=("keep",))], RULES, C0)
    assert tracker.evaluate([sample(0.999, swarm=0, tags=("keep",))], RULES, m(500)) == []
