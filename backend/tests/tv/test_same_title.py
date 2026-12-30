"""Several series with one title (three Battlestar Galacticas): a download grabbed for one of them imports into that
one, where Sonarr stops at "found multiple series"."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import SeriesMetadataRow, SeriesRow

from ..downloads.fake_qbit import FakeQBittorrent
from .conftest import Feed, info_hash, settle, tv_root, write_video
from .test_api import add_series, episodes_by_number

PACK = "Breaking.Bad.S01.720p.HDTV.x264-GRP"


def add_namesake(series_id: int, root: Path) -> int:
    """Another series titled like this one (a remake): its own metadata and folder, no episodes."""
    with session_scope() as db:
        series = db.get(SeriesRow, series_id)
        assert series is not None
        meta = db.get(SeriesMetadataRow, series.series_metadata_id)
        assert meta is not None
        values = {c.key: getattr(meta, c.key) for c in SeriesMetadataRow.__mapper__.column_attrs if c.key != "id"}
        copy = SeriesMetadataRow(**{**values, "tmdb_id": meta.tmdb_id + 100000, "tvdb_id": None, "year": 1978})
        db.add(copy)
        db.flush()
        other = SeriesRow(series_metadata_id=copy.id, path=str(root / "Breaking Bad (1978)"), root_folder_path=str(root), quality_profile_id=series.quality_profile_id)
        db.add(other)
        db.flush()
        return other.id


def test_a_download_for_one_of_several_same_named_series_imports_into_it(api: TestClient, qbit: FakeQBittorrent, feed: Feed, tmp_path: Path) -> None:
    feed.releases = [(PACK, 7 * 400 * 1024**2)]
    series = add_series(api, monitor="firstSeason", search_for_missing_episodes=True)
    add_namesake(series["id"], tv_root(api))
    assert len(qbit.adds) == 1

    downloads = tmp_path / "downloads"
    for n in range(1, 8):
        write_video(downloads / PACK / f"Breaking.Bad.S01E{n:02d}.720p.HDTV.x264-GRP.mkv")
    qbit.torrents[info_hash(PACK).lower()].update(progress=1.0, state="uploading", save_path=str(downloads), content_path=str(downloads / PACK))
    api.post("/api/v1/queue/refresh")
    settle(api)

    episodes = episodes_by_number(api.get(f"/api/v1/series/{series['id']}").json())
    assert all(episodes[(1, n)]["has_file"] for n in range(1, 8))
    assert api.post("/api/v1/queue/refresh").json()["items"][0]["tracked"]["state"] == "imported"
