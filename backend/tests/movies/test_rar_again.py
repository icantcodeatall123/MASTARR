"""Torrent tools' "Search again after deleting a RAR release" (Mastarr): a RAR release the guard deletes is
blocklisted and its movie searched again, whatever Settings > Download Clients' Redownload failed says, and so is a
download Mastarr didn't grab when it matches a library movie."""

from __future__ import annotations

from typing import Any

from fastapi.testclient import TestClient

from mastarr import settings as app_settings
from mastarr.db import session_scope
from mastarr.models import BlocklistRow
from mastarr.settings.sections import DownloadClientsConfig, TorrentToolsSettings
from mastarr.torrenttools.service import tools

from ..downloads.fake_qbit import FakeQBittorrent
from .test_api import BLURAY, add_heat, api, fakes, settle  # noqa: F401 (fixtures)

MB = 1024 * 1024
RAR_FILES = [{"name": "p/p.rar", "size": 900 * MB, "priority": 1}, {"name": "p/p.r00", "size": 900 * MB, "priority": 1}]


def configure(search_again: bool) -> None:
    with session_scope() as db:
        app_settings.save(db, app_settings.get(db, TorrentToolsSettings).model_copy(update={"rar_guard": True, "rar_search_again": search_again}))
        app_settings.save(db, app_settings.get(db, DownloadClientsConfig).model_copy(update={"auto_redownload_failed": False}))


def searches_after(api: TestClient, before: int) -> list[dict[str, Any]]:
    return [c for c in settle(api) if c["name"] == "movies_search" and c["id"] > before]


def last_command(api: TestClient) -> int:
    return max((c["id"] for c in settle(api)), default=0)


def test_a_grabbed_rar_release_is_searched_for_again(api: TestClient, fakes: FakeQBittorrent) -> None:  # noqa: F811
    heat = add_heat(api, search_for_movie=True)
    settle(api)
    [grabbed] = list(fakes.torrents)
    fakes.files[grabbed] = RAR_FILES
    configure(search_again=True)
    before = last_command(api)
    tools.last_rar_check = 0
    assert api.post("/api/v1/queue/refresh").status_code == 200
    assert grabbed not in fakes.torrents
    [again] = searches_after(api, before)
    assert again["body"]["movie_ids"] == [heat["id"]]
    with session_scope() as db:
        assert [b.source_title for b in db.query(BlocklistRow)] == [BLURAY]


def test_off_it_follows_redownload_failed(api: TestClient, fakes: FakeQBittorrent) -> None:  # noqa: F811
    add_heat(api, search_for_movie=True)
    settle(api)
    [grabbed] = list(fakes.torrents)
    fakes.files[grabbed] = RAR_FILES
    configure(search_again=False)  # and Redownload failed is off
    before = last_command(api)
    tools.last_rar_check = 0
    api.post("/api/v1/queue/refresh")
    assert grabbed not in fakes.torrents
    assert searches_after(api, before) == []


def test_a_rar_download_mastarr_didnt_grab_is_searched_for_when_it_matches_a_movie(api: TestClient, fakes: FakeQBittorrent) -> None:  # noqa: F811
    heat = add_heat(api)
    settle(api)
    hash_ = "a" * 40
    fakes.add_torrent(hash_, name="Heat.1995.1080p.BluRay.x264-PACKED", category="mastarr-movies")
    fakes.files[hash_] = RAR_FILES
    configure(search_again=True)
    before = last_command(api)
    tools.last_rar_check = 0
    api.post("/api/v1/queue/refresh")
    assert hash_ not in fakes.torrents
    [again] = searches_after(api, before)
    assert again["body"]["movie_ids"] == [heat["id"]]
    with session_scope() as db:
        [row] = db.query(BlocklistRow).all()
        assert (row.movie_id, row.source_title, row.torrent_info_hash) == (heat["id"], "Heat.1995.1080p.BluRay.x264-PACKED", hash_.upper())
