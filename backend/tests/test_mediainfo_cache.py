"""A file's media info is read once while it stays the same (disk scans see the same unrecorded files twice a day)."""

from __future__ import annotations

import pytest

from mastarr.mediafiles import mediainfo


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []

    def read(path: str) -> dict | None:
        calls.append(path)
        return None if path.endswith("broken.mkv") else {"video_codec": "x265", "audio_languages": ["eng"]}

    monkeypatch.setattr(mediainfo, "_read", read)
    mediainfo.forget()
    yield calls
    mediainfo.forget()


def test_an_unchanged_file_is_read_once(tmp_path, reads: list[str]) -> None:
    video = tmp_path / "Show - S01E01.mkv"
    video.write_bytes(b"x" * 10)
    first = mediainfo.read(str(video))
    first["audio_languages"].append("changed by a caller")
    assert mediainfo.read(str(video)) == {"video_codec": "x265", "audio_languages": ["eng"]}
    assert reads == [str(video)]


def test_a_changed_file_is_read_again(tmp_path, reads: list[str]) -> None:
    video = tmp_path / "Show - S01E01.mkv"
    video.write_bytes(b"x" * 10)
    mediainfo.read(str(video))
    video.write_bytes(b"x" * 20)
    mediainfo.read(str(video))
    assert len(reads) == 2


def test_failed_reads_and_missing_files_arent_kept(tmp_path, reads: list[str]) -> None:
    broken = tmp_path / "broken.mkv"
    broken.write_bytes(b"x")
    assert mediainfo.read(str(broken)) is None
    assert mediainfo.read(str(broken)) is None
    assert len(reads) == 2
    assert mediainfo.read(str(tmp_path / "gone.mkv")) is None
    assert len(reads) == 2


def test_only_the_most_recent_are_kept(tmp_path, reads: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(mediainfo, "CACHE_SIZE", 2)
    videos = []
    for n in range(3):
        video = tmp_path / f"{n}.mkv"
        video.write_bytes(b"x")
        videos.append(str(video))
        mediainfo.read(str(video))
    mediainfo.read(videos[0])
    assert reads == [*videos, videos[0]]
