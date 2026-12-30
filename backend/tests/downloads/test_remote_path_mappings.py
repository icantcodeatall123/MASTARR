"""Radarr RemotePathMappingsTests/RemotePathMappingServiceFixture.

Mastarr runs in Linux containers, so `AsOsAgnostic` is applied with its non-Windows behaviour
(`D:\\x` -> `/D/x`).
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from mastarr.core.ospath import OsPath
from mastarr.db import session_scope
from mastarr.downloadclients import remote_path_mappings as rpm
from mastarr.models import RemotePathMappingRow


def as_os_agnostic(path: str) -> str:
    """NzbDrone.Test.Common StringExtensions.AsOsAgnostic on Linux."""
    if len(path) > 2 and path[1] == ":":
        path = "/" + path.replace(":", "")
    return path.replace("\\", "/")


def exists(_: str) -> bool:
    return True


@pytest.fixture(autouse=True)
def _fresh_cache() -> Iterator[None]:
    rpm.clear_cache()
    yield
    rpm.clear_cache()


def given_mapping() -> None:
    with session_scope() as db:
        db.add(RemotePathMappingRow(host="my-server.localdomain", remote_path="/mnt/storage/", local_path=as_os_agnostic("D:\\mountedstorage\\")))
    rpm.clear_cache()


@pytest.mark.parametrize(("host", "remote", "local"), [("my-first-server.localdomain", "/mnt/storage", "D:\\storage1"), ("my-server.localdomain", "/mnt/storage2", "D:\\storage2")])
def test_should_be_able_to_add_new_mapping(db: None, host: str, remote: str, local: str) -> None:
    given_mapping()
    with session_scope() as s:
        rpm.add(s, host, remote, as_os_agnostic(local), folder_exists=exists)
    with session_scope() as s:
        assert len(s.query(RemotePathMappingRow).all()) == 2


def test_should_be_able_to_remove_mapping(db: None) -> None:
    given_mapping()
    with session_scope() as s:
        rpm.remove(s, 1)
    with session_scope() as s:
        assert s.query(RemotePathMappingRow).count() == 0


@pytest.mark.parametrize("local", ["D:\\mountedstorage", "D:\\mountedstorage2"])
def test_adding_duplicated_mapping_should_throw(db: None, local: str) -> None:
    given_mapping()
    with session_scope() as s, pytest.raises(rpm.RemotePathMappingError, match="already configured"):
        rpm.add(s, "my-server.localdomain", "/mnt/storage", as_os_agnostic(local), folder_exists=exists)


def test_missing_local_folder_is_rejected(db: None) -> None:
    with session_scope() as s, pytest.raises(rpm.RemotePathMappingError, match="doesn't exist"):
        rpm.add(s, "host", "/mnt/storage", "/does/not/exist", folder_exists=lambda _: False)


MAPPER = rpm.RemotePathMapper([rpm.RemotePathMapping(1, "my-server.localdomain", "/mnt/storage/", as_os_agnostic("D:\\mountedstorage\\"))])


@pytest.mark.parametrize(
    ("host", "remote", "expected_local"),
    [
        ("my-server.localdomain", "/mnt/storage/downloads/tv", "D:\\mountedstorage\\downloads\\tv"),
        ("My-Server.localdomain", "/mnt/storage/downloads/tv", "D:\\mountedstorage\\downloads\\tv"),
        ("my-2server.localdomain", "/mnt/storage/downloads/tv", "/mnt/storage/downloads/tv"),
        ("my-server.localdomain", "/mnt/storageabc/downloads/tv", "/mnt/storageabc/downloads/tv"),
    ],
)
def test_should_remap_remote_to_local(host: str, remote: str, expected_local: str) -> None:
    assert MAPPER.remap_remote_to_local(host, OsPath(remote)) == as_os_agnostic(expected_local)


@pytest.mark.parametrize(
    ("host", "expected_remote", "local"),
    [
        ("my-server.localdomain", "/mnt/storage/downloads/tv", "D:\\mountedstorage\\downloads\\tv"),
        ("My-Server.localdomain", "/mnt/storage/downloads/tv", "D:\\mountedstorage\\downloads\\tv"),
        ("my-server.localdomain", "/mnt/storage/", "D:\\mountedstorage"),
        ("my-2server.localdomain", "/mnt/storage/downloads/tv", "/mnt/storage/downloads/tv"),
        ("my-server.localdomain", "/mnt/storageabc/downloads/tv", "/mnt/storageabc/downloads/tv"),
    ],
)
def test_should_remap_local_to_remote(host: str, expected_remote: str, local: str) -> None:
    assert MAPPER.remap_local_to_remote(host, OsPath(as_os_agnostic(local))) == expected_remote


@pytest.mark.parametrize(
    ("remote", "cleaned"),
    [
        ("\\\\server\\share\\with/mixed/slashes", "\\\\server\\share\\with\\mixed\\slashes\\"),
        ("D:/with/forward/slashes", "D:\\with\\forward\\slashes\\"),
        ("D:/with/mixed\\slashes", "D:\\with\\mixed\\slashes\\"),
    ],
)
def test_should_fix_wrong_slashes_on_add(db: None, remote: str, cleaned: str) -> None:
    given_mapping()
    with session_scope() as s:
        result = rpm.add(s, "my-server.localdomain", remote, as_os_agnostic("D:\\mountedstorage\\downloads\\tv"), folder_exists=exists)
    assert result.remote_path == cleaned


@pytest.mark.parametrize(
    ("remote", "cleaned"),
    [
        (" \\\\server\\share\\with\\whitespace\\ ", "\\\\server\\share\\with\\whitespace\\"),
        (" D:\\with\\whitespace\\", "D:\\with\\whitespace\\"),
        ("D:\\with\\whitespace\\ ", "D:\\with\\whitespace\\"),
    ],
)
def test_should_trim_whitespace_on_add(db: None, remote: str, cleaned: str) -> None:
    given_mapping()
    with session_scope() as s:
        result = rpm.add(s, "my-server.localdomain", remote, as_os_agnostic("D:\\mountedstorage\\downloads\\tv"), folder_exists=exists)
    assert result.remote_path == cleaned
