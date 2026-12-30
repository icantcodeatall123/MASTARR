"""Relocating the library: Windows paths into Docker's /data, separators, JSON, download clients."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from mastarr import settings as app_settings
from mastarr.core.ospath import OsPath
from mastarr.db import session_scope
from mastarr.downloadclients import remote_path_mappings as rpm
from mastarr.downloadclients import service
from mastarr.downloadclients.settings import QBittorrentSettings
from mastarr.models import DownloadClientRow, HistoryRow, RootFolderRow
from mastarr.relocate import Mover, point_clients_at, relocate
from mastarr.settings.sections import StorageSettings
from tests.torrenttools.conftest import db  # noqa: F401


@pytest.mark.parametrize(
    ("old", "new", "value", "expected"),
    [
        ("M:\\", "/data", "M:\\Movies\\Heat (1995)", "/data/Movies/Heat (1995)"),
        ("M:\\", "/data", "m:\\Movies", "/data/Movies"),  # drive letters ignore case
        ("M:\\", "/data/", "M:\\", "/data"),
        ("M:", "/data", "M:/TV/Show", "/data/TV/Show"),
        ("M:\\", "/data", "MX:\\Other", None),
        ("M:\\Movies", "/data/movies", "M:\\Movies2\\X", None),  # a sibling isn't under it
        ("/mnt/media", "/data", "/mnt/media/Movies/X", "/data/Movies/X"),
        ("/mnt/media", "/data", "/mnt/Media/Movies", None),  # Unix paths keep their case
        ("/data", "D:\\Media", "/data/Movies/X (2000)", "D:\\Media\\Movies\\X (2000)"),
        ("/data", "D:\\", "/data", "D:\\"),
        ("\\\\nas\\media", "/data", "\\\\nas\\media\\TV", "/data/TV"),
    ],
)
def test_paths_move_under_the_new_prefix(old: str, new: str, value: str, expected: str | None) -> None:
    assert Mover(old, new).path(value) == expected


def test_relative_paths_and_json_take_the_new_separators() -> None:
    mover = Mover("M:\\", "/data")
    assert mover.relative("Season 01\\Show - S01E01.mkv") == "Season 01/Show - S01E01.mkv"
    data = {"imported_path": "M:\\Movies\\X\\x.mkv", "size": 3, "drives": ["M:\\", "C:\\"], "nested": {"p": "elsewhere"}}
    moved, count = mover.json(data)
    assert count == 2
    assert moved == {"imported_path": "/data/Movies/X/x.mkv", "size": 3, "drives": ["/data", "C:\\"], "nested": {"p": "elsewhere"}}


def test_relocate_rewrites_every_kind_of_column(tmp_path: Path) -> None:
    engine = create_engine(f"sqlite:///{tmp_path / 'small.db'}")
    with engine.begin() as c:
        for ddl in (
            "create table series (id integer primary key, path text, root_folder_path text)",
            "create table episode_files (id integer primary key, relative_path text, original_file_path text)",
            "create table history (id integer primary key, data json)",
        ):
            c.execute(text(ddl))
        c.execute(text("insert into series values (1, 'M:\\TV\\12 Monkeys', 'M:\\TV')"))
        c.execute(text("insert into episode_files values (1, 'Season 01\\12 Monkeys - S01E01.mkv', 'Release.S01E01\\file.mkv')"))
        c.execute(text("insert into history values (1, :d)"), {"d": json.dumps({"imported_path": "M:\\TV\\x.mkv"})})
    with Session(engine) as db:
        changed = relocate(db, Mover("M:\\", "/data"))
        db.commit()
    assert changed == {"series.path": 1, "series.root_folder_path": 1, "episode_files.relative_path": 1, "episode_files.original_file_path": 1, "history.data": 1}
    with engine.connect() as c:
        assert c.execute(text("select path, root_folder_path from series")).one() == ("/data/TV/12 Monkeys", "/data/TV")
        assert c.execute(text("select relative_path, original_file_path from episode_files")).one() == ("Season 01/12 Monkeys - S01E01.mkv", "Release.S01E01/file.mkv")
        assert json.loads(c.execute(text("select data from history")).scalar_one()) == {"imported_path": "/data/TV/x.mkv"}


def test_relocate_on_mastarrs_database(db: None, tmp_path: Path) -> None:  # noqa: F811
    data = tmp_path / "data"
    data.mkdir()
    with session_scope() as session:
        session.add(RootFolderRow(media_type="movie", path="M:\\Movies"))
        session.add(HistoryRow(event_type="imported", source_title="X", data={"dropped_path": "M:\\Torrents\\x.mkv"}))
        app_settings.save(session, StorageSettings(drives=["M:\\"]))
        settings = QBittorrentSettings(host="localhost", port=5050, username="admin", password="secret")
        session.add(DownloadClientRow(name="qBittorrent", implementation="QBittorrent", settings=service.encrypt_settings(settings), tags=[]))
    mover = Mover("M:\\", str(data))
    with session_scope() as session:
        relocate(session, mover)
        done = point_clients_at(session, "host.docker.internal", mover)
    assert done[0] == "qBittorrent is reached at host.docker.internal"
    with session_scope() as session:
        # /data in the container; a temp folder here (in this computer's separators)
        assert Path(session.query(RootFolderRow).one().path) == data / "Movies"
        assert Path(session.query(HistoryRow).one().data["dropped_path"]) == data / "Torrents" / "x.mkv"
        assert [Path(d) for d in app_settings.get(session, StorageSettings).drives] == [data]
        client = service.to_definition(session.query(DownloadClientRow).one())
        assert client.settings.host == "host.docker.internal" and client.settings.password == "secret"
        rpm.clear_cache()
        mapping = rpm.all_mappings(session)[0]
    assert (mapping.host, mapping.remote_path) == ("host.docker.internal", "M:\\")
    # qBittorrent on Windows still reports M:\ paths: they reach Mastarr under /data
    assert rpm.mapper().remap_remote_to_local("host.docker.internal", OsPath("M:\\Torrents\\x.mkv")).full_path.replace("\\", "/") == f"{data.as_posix()}/Torrents/x.mkv"


def test_the_new_prefix_can_be_a_nas_share(db: None) -> None:  # noqa: F811
    from mastarr.models import NasShareRow
    from mastarr.relocate import add_nas_share

    with session_scope() as session:
        assert add_nas_share(session, "/nas/M", r"\\192.168.1.50\media").startswith("NAS share //192.168.1.50/media as M:")
        add_nas_share(session, "/nas/M/", "//192.168.1.50/media")  # once
    with session_scope() as session:
        row = session.query(NasShareRow).one()
        assert (row.letter, row.protocol, row.host, row.share, row.enabled) == ("M", "smb", "192.168.1.50", "media", True)
    with pytest.raises(ValueError):
        add_nas_share(session, "/data", "//nas/media")
