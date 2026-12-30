"""Stalled and slow downloads.

Ported from QBitTools TorrentCleanup.cs (TorrentCleanupTracker). Only torrents that are actively downloading count:
queued, paused/stopped, checking and completed torrents are never judged and their timers reset, so a long
queue doesn't make everything look stalled. Timers are observed by sampling (Mastarr samples on every queue
refresh) and also require the torrent's own active time to exceed the limit, so a restart only delays them.
QBitTools's excluded categories are dropped: Mastarr only looks at its own categories.

Mastarr adds two checks: no seeders (none in the swarm and not one whole copy among the peers, so it can't finish)
and stuck (the percentage hasn't moved, however far along: a download stuck at 99.9% never finishes).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

STALLED_STATES = frozenset({"stalledDL", "metaDL", "forcedMetaDL"})
META_STATES = frozenset({"metaDL", "forcedMetaDL"})
ACTIVE_STATES = frozenset({"downloading", "forcedDL", "stalledDL", "metaDL", "forcedMetaDL"})


@dataclass(frozen=True)
class TorrentSample:
    hash: str
    state: str
    progress: float
    downloaded: int
    time_active: int
    seeds: int | None
    tags: tuple[str, ...] = ()
    swarm_seeds: int | None = None  # None: the client doesn't say
    availability: float | None = None


@dataclass(frozen=True)
class StallRules:
    stalled_minutes: int = 30
    slow_minutes: int = 60
    min_speed_kib: int = 50
    skip_above_percent: int = 90
    protected_tags: frozenset[str] = frozenset({"keep"})
    no_seeders_minutes: int = 60
    stuck_minutes: int = 120


@dataclass(frozen=True)
class CleanupCandidate:
    hash: str
    kind: str  # "stalled" | "slow" | "noseeds" | "stuck"
    reason: str


@dataclass
class _Track:
    baseline_time: datetime
    baseline_bytes: int
    stalled_since: datetime | None = None
    no_seeds_since: datetime | None = None
    progress_mark: float = -1.0
    progress_since: datetime | None = None


def is_protected(t: TorrentSample, rules: StallRules) -> bool:
    return any(tag.lower() in rules.protected_tags for tag in t.tags)


def is_excluded(t: TorrentSample, rules: StallRules) -> bool:
    return is_protected(t, rules) or t.progress * 100 >= rules.skip_above_percent


def _percent(progress: float) -> str:
    value = progress * 100
    return f"{value:.1f}".removesuffix(".0") if value < 99.95 else f"{value:.2f}"


@dataclass
class TorrentCleanupTracker:
    _tracks: dict[str, _Track] = field(default_factory=dict)

    @property
    def watched(self) -> int:
        """Downloads currently being timed."""
        return len(self._tracks)

    def forget(self, hash_: str) -> None:
        self._tracks.pop(hash_, None)

    def evaluate(self, torrents: list[TorrentSample], rules: StallRules, now: datetime) -> list[CleanupCandidate]:
        result: list[CleanupCandidate] = []
        seen: set[str] = set()
        for t in torrents:
            if t.progress >= 1 or t.state not in ACTIVE_STATES or is_protected(t, rules):
                continue  # not tracked: timers restart when it becomes an active download again

            seen.add(t.hash)
            track = self._tracks.get(t.hash)
            if track is None:
                track = self._tracks[t.hash] = _Track(baseline_time=now, baseline_bytes=t.downloaded)

            # stuck: the percentage hasn't moved (any percentage; fetching metadata is the stalled check's)
            if track.progress_since is None or t.progress > track.progress_mark + 0.0001 or t.state in META_STATES:
                track.progress_mark, track.progress_since = t.progress, now
            elif rules.stuck_minutes > 0 and now - track.progress_since >= timedelta(minutes=rules.stuck_minutes) and t.time_active >= rules.stuck_minutes * 60:
                minutes = int((now - track.progress_since).total_seconds() // 60)
                result.append(CleanupCandidate(t.hash, "stuck", f"stuck at {_percent(t.progress)}% for {minutes} min"))
                continue

            if is_excluded(t, rules):
                track.stalled_since = track.no_seeds_since = None
                continue

            # no seeders: nobody has all of it, and the peers together don't have one whole copy either
            if t.swarm_seeds == 0 and t.state not in META_STATES and (t.availability is None or t.availability < 1):
                track.no_seeds_since = track.no_seeds_since or now
                gone = now - track.no_seeds_since
                if rules.no_seeders_minutes > 0 and gone >= timedelta(minutes=rules.no_seeders_minutes) and t.time_active >= rules.no_seeders_minutes * 60:
                    minutes = int(gone.total_seconds() // 60)
                    copies = f"; only {_percent(t.availability)}% of it is out there" if t.availability is not None else ""
                    result.append(CleanupCandidate(t.hash, "noseeds", f"no seeders for {minutes} min{copies}"))
                    continue
            else:
                track.no_seeds_since = None

            if t.state in STALLED_STATES:
                if track.stalled_since is None:
                    track.stalled_since = now
                stalled = now - track.stalled_since
                if rules.stalled_minutes > 0 and stalled >= timedelta(minutes=rules.stalled_minutes) and t.time_active >= rules.stalled_minutes * 60:
                    minutes = int(stalled.total_seconds() // 60)
                    if "meta" in t.state.lower():
                        reason = f"stuck downloading metadata for {minutes} min"
                    else:
                        reason = f"stalled for {minutes} min ({t.seeds or 0} seeds connected)"
                    result.append(CleanupCandidate(t.hash, "stalled", reason))
                    continue
            else:
                track.stalled_since = None

            if rules.min_speed_kib <= 0 or rules.slow_minutes <= 0:
                continue

            elapsed = now - track.baseline_time
            if elapsed < timedelta(minutes=rules.slow_minutes):
                continue

            average = max(0, t.downloaded - track.baseline_bytes) / elapsed.total_seconds()
            if average < rules.min_speed_kib * 1024.0 and t.time_active >= rules.slow_minutes * 60:
                minutes = int(elapsed.total_seconds() // 60)
                result.append(CleanupCandidate(t.hash, "slow", f"averaged {_kib(average)} KiB/s over {minutes} min (minimum {rules.min_speed_kib} KiB/s)"))
            else:
                # fast enough: start a new measuring window
                track.baseline_time = now
                track.baseline_bytes = t.downloaded

        for hash_ in [h for h in self._tracks if h not in seen]:
            del self._tracks[hash_]
        return result


def _kib(bytes_per_second: float) -> str:
    """.NET's {0:0.#} format of KiB/s."""
    return f"{bytes_per_second / 1024:.1f}".removesuffix(".0")
