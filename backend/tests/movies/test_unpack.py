"""Downloads that come as archives are unpacked, imported, and the unpacked copy deleted (mastarr.mediafiles.unpack,
Settings > Media Management > Unpack archives). ZIP needs no unpacker; RAR goes through a stand-in for `unar`."""

from __future__ import annotations

import os
import subprocess
import time
import zipfile
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr.mediafiles import unpack

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import write_video
from .test_api import BLURAY, add_heat, api, fakes, info_hash, root_of, settle  # noqa: F401 - fixtures
from .test_bad_releases import _rar4


@pytest.fixture(autouse=True)
def fresh_jobs() -> Iterator[None]:
    unpack._jobs.clear()
    yield
    unpack._jobs.clear()


def wait_for(folder: Path, timeout: float = 10) -> unpack.Waiting | None:
    """Until the background unpack of `folder` is over: its final state."""
    deadline = time.monotonic() + timeout
    while True:
        job = unpack._jobs.get(unpack.path_key(str(folder)))
        if job is None or job.done or job.error:
            return unpack.state(str(folder))
        if time.monotonic() > deadline:
            raise AssertionError("Still unpacking")
        time.sleep(0.02)


def zipped(folder: Path, name: str, video: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    archive = folder / f"{name}.zip"
    with zipfile.ZipFile(archive, "w") as z:
        z.write(video, f"{name}.mkv")
    return archive


def test_finds_the_archives_with_a_video_and_their_volumes(tmp_path: Path) -> None:
    folder = tmp_path / "Movie.2020.1080p-GRP"
    folder.mkdir()
    (folder / "movie.rar").write_bytes(_rar4(["Movie.2020.1080p-GRP.mkv"]))
    for part in ("movie.r00", "movie.r01", "movie.s00"):
        (folder / part).write_bytes(b"x")
    (folder / "subs.rar").write_bytes(_rar4(["Movie.en.srt"]))  # no video in it: left alone
    (folder / "Sample").mkdir()
    assert unpack.find(str(folder)) == [str(folder / "movie.rar")]
    assert [os.path.basename(p) for p in unpack._volumes(str(folder / "movie.rar"))] == ["movie.rar", "movie.r00", "movie.r01", "movie.s00"]
    for n in (1, 2, 3):
        (folder / f"set.part{n}.rar").write_bytes(_rar4(["Other.mkv"]) if n == 1 else b"x")
    assert [os.path.basename(p) for p in unpack._volumes(str(folder / "set.part1.rar"))] == ["set.part1.rar", "set.part2.rar", "set.part3.rar"]
    assert str(folder / "set.part1.rar") in unpack.find(str(folder)) and str(folder / "set.part2.rar") not in unpack.find(str(folder))
    # a plain download has nothing to unpack, and isn't kept waiting
    plain = tmp_path / "Plain"
    write_video(plain / "Plain.mkv")
    assert unpack.state(str(plain)) is None and not unpack._jobs


def test_a_zip_is_unpacked_once_and_cleaned_up(tmp_path: Path) -> None:
    video = write_video(tmp_path / "source.mkv")
    folder = tmp_path / "Movie.2020.1080p-GRP"
    zipped(folder, "Movie.2020.1080p-GRP", video)
    waiting = unpack.state(str(folder))
    assert waiting is not None and waiting.message.startswith("Unpacking 1 archive")
    assert wait_for(folder) is None
    unpacked = folder / unpack.UNPACK_FOLDER / "Movie.2020.1080p-GRP.mkv"
    assert unpacked.read_bytes() == video.read_bytes() and (folder / unpack.UNPACK_FOLDER / unpack.MARKER).is_file()
    # after a restart the marker says it's done: not unpacked again
    unpack._jobs.clear()
    assert unpack.state(str(folder)) is None and not unpack._jobs
    unpack.cleanup(str(folder))
    assert not (folder / unpack.UNPACK_FOLDER).exists() and (folder / "Movie.2020.1080p-GRP.zip").is_file()  # the archive keeps seeding


def test_rar_goes_through_the_unpacker(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "Movie.2020.1080p-GRP"
    folder.mkdir()
    (folder / "movie.rar").write_bytes(_rar4(["Movie.2020.1080p-GRP.mkv"]))
    (folder / "movie.r00").write_bytes(b"x")
    calls: list[list[str]] = []

    def fake_unar(command: list[str]) -> subprocess.CompletedProcess[str]:
        calls.append(command)
        target = Path(command[command.index("-o") + 1])
        write_video(target / "Movie.2020.1080p-GRP.mkv")
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setattr(unpack, "which", lambda name: f"/usr/bin/{name}" if name == "unar" else None)
    monkeypatch.setattr(unpack, "run", fake_unar)
    unpack.state(str(folder))
    assert wait_for(folder) is None
    assert calls == [["/usr/bin/unar", "-o", str(folder / unpack.UNPACK_FOLDER), "-f", "-D", "-q", "-p", "", str(folder / "movie.rar")]]
    assert (folder / unpack.UNPACK_FOLDER / "Movie.2020.1080p-GRP.mkv").is_file()


def test_failures(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = tmp_path / "Movie.2020.1080p-GRP"
    folder.mkdir()
    (folder / "movie.rar").write_bytes(_rar4(["Movie.2020.1080p-GRP.mkv"]))
    # no unpacker: waits (not the release's fault), and tries again later
    monkeypatch.setattr(unpack, "which", lambda name: None)
    unpack.state(str(folder))
    waiting = wait_for(folder)
    assert waiting is not None and waiting.failed and not waiting.broken and "no unpacker is installed" in waiting.message
    assert not (folder / unpack.UNPACK_FOLDER).exists()
    monkeypatch.setattr(unpack, "RETRY_AFTER", 0.0)
    monkeypatch.setattr(unpack, "which", lambda name: "/usr/bin/unar" if name == "unar" else None)
    monkeypatch.setattr(unpack, "run", lambda command: subprocess.CompletedProcess(command, 1, "", "movie.r00: volume is missing\n"))
    unpack.state(str(folder))
    waiting = wait_for(folder)
    # a broken archive is the release's fault
    assert waiting is not None and waiting.broken and waiting.message == "Couldn't unpack: movie.rar: movie.r00: volume is missing"
    # not enough room
    monkeypatch.setattr(unpack, "RETRY_AFTER", 600.0)
    unpack._jobs.clear()
    monkeypatch.setattr(unpack.disk, "get_available_space", lambda path: 10)
    (folder / "movie.rar").write_bytes(_rar4(["Movie.2020.1080p-GRP.mkv"]) + b"z" * 1000)
    unpack.state(str(folder))
    waiting = wait_for(folder)
    assert waiting is not None and not waiting.broken and "Not enough free space" in waiting.message


def complete_zipped(qbit: FakeQBittorrent, downloads: Path, name: str) -> Path:
    """qBittorrent finished a download that came as a ZIP of the video, seeding."""
    video = write_video(downloads / "source" / f"{name}.mkv")
    zipped(downloads / name, name, video)
    video.unlink()
    qbit.torrents[info_hash(name).lower()].update(progress=1.0, state="uploading", save_path=str(downloads), content_path=str(downloads / name), eta=8640000)
    return downloads / name


def test_an_archived_download_is_unpacked_imported_and_tidied(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    api.post("/api/v1/queue/refresh")
    folder = complete_zipped(fakes, tmp_path / "downloads" / "mastarr-movies", BLURAY)
    api.post("/api/v1/queue/refresh")
    settle(api)
    wait_for(folder)
    api.post("/api/v1/queue/refresh")
    settle(api)
    target = root_of(api) / "Heat (1995)" / f"{BLURAY}.mkv"
    assert target.is_file() and api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"]
    assert not (folder / unpack.UNPACK_FOLDER).exists()  # the unpacked copy is gone
    assert (folder / f"{BLURAY}.zip").is_file()  # the download is untouched, seeding


def test_switched_off_the_archive_needs_a_manual_import(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:
    assert api.put("/api/v1/settings/media_management", json={"unpack_archives": False}).status_code == 200
    movie = add_heat(api, search_for_movie=True)
    settle(api)
    api.post("/api/v1/queue/refresh")
    folder = complete_zipped(fakes, tmp_path / "downloads" / "mastarr-movies", BLURAY)
    api.post("/api/v1/queue/refresh")
    settle(api)
    assert not unpack._jobs and not (folder / unpack.UNPACK_FOLDER).exists()
    assert not api.get(f"/api/v1/movie/{movie['id']}").json()["has_file"]


def test_rar_releases_are_kept_by_default(api: TestClient) -> None:
    tools = api.get("/api/v1/settings/torrent_tools").json()["values"]
    assert tools["rar_guard"] is False
    assert api.get("/api/v1/settings/media_management").json()["values"]["unpack_archives"] is True


def test_a_broken_rar_fails_the_download(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(unpack, "which", lambda name: "/usr/bin/unar" if name == "unar" else None)
    monkeypatch.setattr(unpack, "run", lambda command: subprocess.CompletedProcess(command, 1, "", "Checksum error in the encrypted file\n"))
    add_heat(api, search_for_movie=True)
    settle(api)
    api.post("/api/v1/queue/refresh")
    downloads = tmp_path / "downloads" / "mastarr-movies"
    folder = downloads / BLURAY
    folder.mkdir(parents=True)
    (folder / f"{BLURAY.lower()}.rar").write_bytes(_rar4([f"{BLURAY}.mkv"]))
    fakes.torrents[info_hash(BLURAY).lower()].update(progress=1.0, state="uploading", save_path=str(downloads), content_path=str(folder), eta=8640000)
    api.post("/api/v1/queue/refresh")
    settle(api)
    wait_for(folder)
    api.post("/api/v1/queue/refresh")
    settle(api)
    [blocked] = api.get("/api/v1/blocklist").json()["records"]
    assert blocked["source_title"] == BLURAY and "Checksum error" in (blocked.get("message") or "")
