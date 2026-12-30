"""Copies through copy_file_range (a NAS copies the file itself) and Radarr's RollbackCopy after a failed copy."""

from __future__ import annotations

import errno
import os
from pathlib import Path

import pytest

from mastarr.core import disk
from mastarr.core.disk import DiskTransferError, TransferMode


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(disk, "ROLLBACK_WAIT", 0)


def _source(tmp_path, data: bytes = b"0123456789" * 100) -> str:
    path = tmp_path / "source.mkv"
    path.write_bytes(data)
    return str(path)


def test_copy_goes_through_copy_file_range_in_pieces(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    calls = []

    def copy_range(src: int, dst: int, count: int) -> int:  # the kernel may copy less than asked
        data = os.read(src, min(count, 300))
        calls.append(len(data))
        return os.write(dst, data)

    monkeypatch.setattr(os, "copy_file_range", copy_range, raising=False)
    source = _source(tmp_path)
    target = str(tmp_path / "copy.mkv")
    assert disk.transfer_file(source, target, TransferMode.COPY) == TransferMode.COPY
    assert Path(target).read_bytes() == Path(source).read_bytes()
    assert calls == [300, 300, 300, 100]


def test_without_copy_file_range_it_copies_the_usual_way(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    def unsupported(src: int, dst: int, count: int) -> int:
        raise OSError(errno.EXDEV, "Invalid cross-device link")

    monkeypatch.setattr(os, "copy_file_range", unsupported, raising=False)
    source = _source(tmp_path)
    target = str(tmp_path / "copy.mkv")
    disk.transfer_file(source, target, TransferMode.COPY)
    assert Path(target).read_bytes() == Path(source).read_bytes()


def test_a_copy_cut_off_partway_leaves_nothing_behind(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    def dropped(source: str, target: str) -> None:  # the NAS drops the connection halfway through
        with open(target, "wb") as f:
            f.write(b"half")
        raise ConnectionAbortedError(errno.ECONNABORTED, "Software caused connection abort")

    monkeypatch.setattr(disk, "copy_file", dropped)
    source = _source(tmp_path)
    target = str(tmp_path / "Movie (2000)" / "Movie (2000).mkv")
    with pytest.raises(ConnectionAbortedError):
        disk.transfer_file(source, target, TransferMode.COPY)
    assert not os.path.exists(target)
    monkeypatch.undo()
    disk.transfer_file(source, target, TransferMode.COPY)  # so the next try isn't "Destination already exists"
    assert os.path.getsize(target) == os.path.getsize(source)


def test_a_short_copy_is_removed(tmp_path, monkeypatch: pytest.MonkeyPatch) -> None:
    def short(source: str, target: str) -> None:
        with open(target, "wb") as f:
            f.write(b"short")

    monkeypatch.setattr(disk, "copy_file", short)
    source = _source(tmp_path)
    target = str(tmp_path / "copy.mkv")
    with pytest.raises(DiskTransferError, match="Failed to completely transfer"):
        disk.transfer_file(source, target, TransferMode.COPY)
    assert not os.path.exists(target)


def test_an_existing_destination_is_left_alone(tmp_path) -> None:
    source = _source(tmp_path)
    target = tmp_path / "copy.mkv"
    target.write_bytes(b"theirs")
    with pytest.raises(DiskTransferError, match="Destination already exists"):
        disk.transfer_file(source, str(target), TransferMode.COPY)
    assert target.read_bytes() == b"theirs"
