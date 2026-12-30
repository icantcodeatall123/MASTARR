"""Tracked downloads gone from their client are forgotten after a few polls (Mastarr's addition to Radarr's cache)."""

from __future__ import annotations

from mastarr.downloadclients.models import DownloadClientItem
from mastarr.downloadclients.tracking import (
    MISSING_POLLS,
    TrackedDownload,
    TrackedDownloadService,
)


def _tracked(service: TrackedDownloadService, client_id: int, download_id: str) -> None:
    service._cache[download_id] = TrackedDownload(client_id, DownloadClientItem(download_id=download_id))


def test_a_download_missing_for_a_few_polls_is_forgotten() -> None:
    service = TrackedDownloadService()
    _tracked(service, 1, "KEPT")
    _tracked(service, 1, "GONE")
    _tracked(service, 2, "OTHER")  # another client's: its own polls decide
    for _ in range(MISSING_POLLS - 1):
        service.prune(1, {"KEPT"})
    assert service.find("GONE") is not None  # briefly missing (a client restarting) is kept
    service.prune(1, {"KEPT"})
    assert service.find("GONE") is None
    assert service.find("KEPT") is not None and service.find("OTHER") is not None


def test_coming_back_starts_the_count_again() -> None:
    service = TrackedDownloadService()
    _tracked(service, 1, "BACK")
    for _ in range(MISSING_POLLS - 1):
        service.prune(1, set())
    service.prune(1, {"BACK"})
    for _ in range(MISSING_POLLS - 1):
        service.prune(1, set())
    assert service.find("BACK") is not None
