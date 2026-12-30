"""qBittorrent's download queue, smallest first.

Ported from QBitTools TorrentQueue.cs. Sorting moves every download to the bottom of the queue in order of size,
smallest first, so the queue ends up smallest to largest. Torrents whose size isn't known yet (still fetching
metadata) go last. Seeding torrents aren't in the download queue and are left alone. As in QBitTools, every download in
qBittorrent's queue is ordered, not only Mastarr's. Downloads sent to the top from the queue page (Mastarr's, after
Mediarium) stay on top, in the order they were sent, above the sizes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


class Queued(Protocol):
    hash: str
    size: int
    priority: int  # queue position; 0 or -1 when not in the download queue


@dataclass(frozen=True)
class QueueSortResult:
    downloads: int
    changed: bool
    in_order: bool


def downloads[T: Queued](torrents: list[T]) -> list[T]:
    """The downloads in their current queue order."""
    return sorted((t for t in torrents if t.priority > 0), key=lambda t: t.priority)


def smallest_first[T: Queued](torrents: list[T], first: list[str] = ()) -> list[T]:  # type: ignore[assignment]
    """`first` (hashes, sent to the top) in their order, then known sizes ascending, then unknown sizes; ties keep
    their current order."""
    pinned = {h.lower(): i for i, h in enumerate(first)}
    return sorted(
        downloads(torrents),
        key=lambda t: (0, pinned[t.hash.lower()], 0, 0) if t.hash.lower() in pinned else (1, 0 if t.size > 0 else 1, t.size, t.priority),
    )


def is_smallest_first(torrents: list[Queued], first: list[str] = ()) -> bool:  # type: ignore[assignment]
    return [t.hash for t in downloads(torrents)] == [t.hash for t in smallest_first(torrents, first)]
