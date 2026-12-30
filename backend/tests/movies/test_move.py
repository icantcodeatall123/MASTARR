"""Moving movies: a new root folder or path from the Edit dialog (MoveMovieService), changing a root folder's path in
Settings, and DiskTransferService.TransferFolder."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr.core import disk
from mastarr.movies import rootfolders

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import write_video
from .test_api import HDTV, api, fakes, profile_id, root_of, settle  # noqa: F401 - fixtures


def import_heat(api: TestClient) -> dict:  # noqa: F811
    root = root_of(api)
    write_video(root / "Heat (1995)" / f"{HDTV}.mkv")
    body = [{"tmdb_id": 949, "quality_profile_id": profile_id("Any"), "root_folder_path": str(root), "path": str(root / "Heat (1995)")}]
    r = api.post("/api/v1/movie/import", json=body)
    assert r.status_code == 201 and r.json()["errors"] == [], r.text
    settle(api)
    movie = api.get(f"/api/v1/movie/{r.json()['added'][0]['id']}").json()
    assert movie["has_file"] is True
    return movie


def second_root(api: TestClient, tmp_path: Path) -> Path:  # noqa: F811
    root = tmp_path / "media2" / "movies"
    root.mkdir(parents=True)
    assert api.post("/api/v1/rootfolder", json={"path": str(root)}).status_code == 201
    return root


def last_command(api: TestClient, name: str) -> dict:  # noqa: F811
    return next(c for c in settle(api) if c["name"] == name)


def move_ids(api: TestClient) -> set[int]:  # noqa: F811
    """The move commands so far (the command history outlives a test)."""
    return {c["id"] for c in settle(api) if c["name"] == "move_titles"}


def test_edit_moves_the_movie_to_another_root_folder(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:  # noqa: F811
    movie = import_heat(api)
    old = Path(movie["path"])
    target = second_root(api, tmp_path)
    r = api.put(f"/api/v1/movie/{movie['id']}?move_files=true", json={"root_folder_path": str(target), "path": str(target / "Heat (1995)")})
    assert r.status_code == 200, r.text
    assert r.json()["path"] == str(target / "Heat (1995)") and r.json()["root_folder_path"] == str(target)
    assert last_command(api, "move_titles")["status"] == "completed"

    assert (target / "Heat (1995)" / f"{HDTV}.mkv").is_file() and not old.exists()
    [file] = api.get("/api/v1/moviefile", params={"movie_id": movie["id"]}).json()
    assert Path(file["path"]) == target / "Heat (1995)" / f"{HDTV}.mkv"


def test_a_failed_move_puts_the_path_back(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:  # noqa: F811
    movie = import_heat(api)
    target = second_root(api, tmp_path)

    def fail(source: str, destination: str, mode: disk.TransferMode) -> None:
        raise disk.DiskTransferError("disk full")

    monkeypatch.setattr(disk, "transfer_folder", fail)
    r = api.put(f"/api/v1/movie/{movie['id']}?move_files=true", json={"root_folder_path": str(target), "path": str(target / "Heat (1995)")})
    assert r.status_code == 200
    command = last_command(api, "move_titles")
    # Mastarr: it tries again at the late-night slot (a file in use, say) before the move fails for good
    assert command["status"] == "completed" and "trying again at 03:00" in command["message"]
    after = api.get(f"/api/v1/movie/{movie['id']}").json()
    assert (after["path"], after["root_folder_path"]) == (movie["path"], movie["root_folder_path"])
    assert Path(movie["path"], f"{HDTV}.mkv").is_file()
    [waiting] = api.get("/api/v1/moves/scheduled").json()["moves"]
    assert (waiting["title_id"], waiting["destination"], waiting["attempts"]) == (movie["id"], str(target / "Heat (1995)"), 1)


def test_edit_without_moving_only_changes_the_path(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:  # noqa: F811
    movie = import_heat(api)
    target = second_root(api, tmp_path)
    before = move_ids(api)
    r = api.put(f"/api/v1/movie/{movie['id']}", json={"root_folder_path": str(target), "path": str(target / "Heat (1995)")})
    assert r.status_code == 200 and r.json()["path"] == str(target / "Heat (1995)")
    assert move_ids(api) == before
    assert Path(movie["path"], f"{HDTV}.mkv").is_file()
    # a typed path gets the root folder holding it (GetBestRootFolderPath), whatever root_folder_path says
    r = api.put(f"/api/v1/movie/{movie['id']}", json={"root_folder_path": str(target), "path": movie["path"]})
    assert (r.json()["path"], r.json()["root_folder_path"]) == (movie["path"], movie["root_folder_path"])


def test_changing_a_root_folder_moves_its_movies(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:  # noqa: F811
    movie = import_heat(api)
    [folder] = api.get("/api/v1/rootfolder").json()
    target = tmp_path / "bigdrive" / "movies"
    target.mkdir(parents=True)
    r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": str(target), "move_files": True})
    assert r.status_code == 200, r.text
    assert (r.json()["path"], r.json()["titles"]) == (str(target), 1)
    assert last_command(api, "move_titles")["status"] == "completed"

    after = api.get(f"/api/v1/movie/{movie['id']}").json()
    assert (after["path"], after["root_folder_path"]) == (str(target / "Heat (1995)"), str(target))
    assert (target / "Heat (1995)" / f"{HDTV}.mkv").is_file() and not Path(movie["path"]).exists()
    assert [f["path"] for f in api.get("/api/v1/rootfolder").json()] == [str(target)]


def test_changing_a_root_folder_after_moving_the_files_yourself(api: TestClient, fakes: FakeQBittorrent, tmp_path: Path) -> None:  # noqa: F811
    movie = import_heat(api)
    [folder] = api.get("/api/v1/rootfolder").json()
    target = tmp_path / "renamed"
    os.rename(folder["path"], target)
    before = move_ids(api)
    r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": str(target)})
    assert r.status_code == 200 and r.json()["titles"] == 1
    assert move_ids(api) == before
    after = api.get(f"/api/v1/movie/{movie['id']}").json()
    assert after["path"] == str(target / "Heat (1995)") and after["has_file"] is True


def test_changing_a_root_folder_is_validated(api: TestClient, tmp_path: Path) -> None:  # noqa: F811
    [folder] = api.get("/api/v1/rootfolder").json()
    other = second_root(api, tmp_path)
    for path, message in ((str(tmp_path / "missing"), "doesn't exist"), (str(other), "already exists"), ("relative/path", "Invalid path")):
        r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": path})
        assert r.status_code == 422 and message in r.json()["detail"][0]["message"], r.text
    # the same folder is fine (nothing changes)
    r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": folder["path"]})
    assert r.status_code == 200 and r.json()["titles"] == 0
    assert api.put("/api/v1/rootfolder/999", json={"path": str(other)}).status_code == 404


def test_root_folders_cant_be_system_or_startup_folders(api: TestClient) -> None:  # noqa: F811
    """SystemFolderValidator and StartupFolderValidator, for adding and changing."""
    [folder] = api.get("/api/v1/rootfolder").json()
    system = rootfolders.system_folders()[0]
    startup = rootfolders.startup_folder()
    cases = ((system, f"is set to system folder {system}"), (startup, "cannot be set to the start up folder"), (os.path.join(startup, "mastarr"), "cannot be child of the start up folder"))
    for path, message in cases:
        added = api.post("/api/v1/rootfolder", json={"path": path})
        changed = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": path})
        for r in (added, changed):
            assert r.status_code == 422 and message in r.json()["detail"][0]["message"], (path, r.text)


def test_a_root_folder_cant_move_into_one_of_its_movies(api: TestClient, fakes: FakeQBittorrent) -> None:  # noqa: F811
    movie = import_heat(api)
    [folder] = api.get("/api/v1/rootfolder").json()
    inside = Path(movie["path"]) / "Extras"
    inside.mkdir()
    for path in (movie["path"], str(inside)):
        r = api.put(f"/api/v1/rootfolder/{folder['id']}", json={"path": path, "move_files": True})
        assert r.status_code == 422 and "inside the folder of an existing movie" in r.json()["detail"][0]["message"], r.text
    assert api.get(f"/api/v1/movie/{movie['id']}").json()["path"] == movie["path"]


# -- TransferFolder ------------------------------------------------------------------------------------------


def tree(root: Path) -> dict[str, bytes]:
    return {str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def make(root: Path, files: dict[str, bytes]) -> None:
    for name, data in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_bytes(data)


FILES = {"movie.mkv": b"video", os.path.join("Subs", "movie.en.srt"): b"subs", ".nfs000": b"ignored"}


def test_transfer_folder_renames_on_the_same_volume(tmp_path: Path) -> None:
    make(tmp_path / "a", FILES)
    (tmp_path / "b").mkdir()  # the parent is created by the caller (MoveSingleMovie)
    disk.transfer_folder(str(tmp_path / "a"), str(tmp_path / "b" / "a"), disk.TransferMode.MOVE)
    assert tree(tmp_path / "b" / "a") == FILES and not (tmp_path / "a").exists()


def test_transfer_folder_across_volumes_merges_and_skips_ignored_files(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    make(tmp_path / "a", FILES)
    make(tmp_path / "b", {"movie.mkv": b"old", "poster.jpg": b"art"})
    monkeypatch.setattr(disk, "_mount", lambda path: hash(Path(path).parts[-1]))  # every folder its own volume
    disk.transfer_folder(str(tmp_path / "a"), str(tmp_path / "b"), disk.TransferMode.MOVE)
    assert tree(tmp_path / "b") == {"movie.mkv": b"video", "poster.jpg": b"art", os.path.join("Subs", "movie.en.srt"): b"subs"}
    assert not (tmp_path / "a").exists()  # the ignored file is small, so the source goes


def test_transfer_folder_case_only_rename(tmp_path: Path) -> None:
    make(tmp_path / "heat", {"movie.mkv": b"video"})
    disk.transfer_folder(str(tmp_path / "heat"), str(tmp_path / "Heat"), disk.TransferMode.MOVE)
    assert [p.name for p in tmp_path.iterdir()] == ["Heat"] and tree(tmp_path / "Heat") == {"movie.mkv": b"video"}


def test_transfer_folder_refuses_the_same_folder(tmp_path: Path) -> None:
    with pytest.raises(disk.DiskTransferError):
        disk.transfer_folder(str(tmp_path), str(tmp_path), disk.TransferMode.MOVE)
