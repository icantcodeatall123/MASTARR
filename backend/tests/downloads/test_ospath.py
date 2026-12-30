"""Radarr NzbDrone.Common.Test/OsPathFixture."""

from __future__ import annotations

import pytest

from mastarr.core.ospath import OsPath, OsPathKind


@pytest.mark.parametrize(
    ("path", "kind"),
    [
        ("C:\\rooted\\windows\\path\\", OsPathKind.WINDOWS),
        ("C:\\rooted\\windows\\path", OsPathKind.WINDOWS),
        ("C:\\", OsPathKind.WINDOWS),
        ("C:", OsPathKind.WINDOWS),
        ("\\\\rooted\\unc\\path\\", OsPathKind.WINDOWS),
        ("\\\\rooted\\unc\\path", OsPathKind.WINDOWS),
        ("\\relative\\windows\\path\\", OsPathKind.WINDOWS),
        ("\\relative\\windows\\path", OsPathKind.WINDOWS),
        ("relative\\windows\\path\\", OsPathKind.WINDOWS),
        ("relative\\windows\\path", OsPathKind.WINDOWS),
        ("relative\\", OsPathKind.WINDOWS),
        ("relative", OsPathKind.UNKNOWN),
        ("/rooted/linux/path/", OsPathKind.UNIX),
        ("/rooted/linux/path", OsPathKind.UNIX),
        ("/", OsPathKind.UNIX),
        ("linux/path", OsPathKind.UNIX),
        ("Castle:unrooted+linux+path", OsPathKind.UNKNOWN),
    ],
)
def test_should_auto_detect_kind(path: str, kind: OsPathKind) -> None:
    result = OsPath(path)
    assert result.kind == kind
    assert result.is_windows_path == (kind == OsPathKind.WINDOWS)
    assert result.is_unix_path == (kind == OsPathKind.UNIX)


def test_should_add_directory_slash() -> None:
    os_path = OsPath("C:\\rooted\\windows\\path\\")
    assert str(os_path.directory) == "C:\\rooted\\windows\\"


@pytest.mark.parametrize(
    ("path", "expected_parent"),
    [
        ("C:\\rooted\\windows\\path", "C:\\rooted\\windows\\"),
        ("C:\\rooted\\windows\\path\\", "C:\\rooted\\windows\\"),
        ("C:\\rooted", "C:\\"),
        ("C:", None),
        ("/rooted/linux/path", "/rooted/linux/"),
        ("/rooted", "/"),
        ("/", None),
    ],
)
def test_should_return_parent_directory(path: str, expected_parent: str | None) -> None:
    assert OsPath(path).directory == OsPath(expected_parent)


def test_should_return_empty_as_parent_of_root_unc() -> None:
    assert OsPath("\\\\unc").directory.is_empty


@pytest.mark.parametrize("path", ["C:\\rooted\\windows\\path", "C:", "\\\\blaat", "/rooted/linux/path", "/"])
def test_should_detect_rooted_ospaths(path: str) -> None:
    assert OsPath(path).is_rooted


@pytest.mark.parametrize("path", ["\\rooted\\windows\\path", "rooted\\windows\\path", "path", "linux/path", "Castle:unrooted+linux+path", "C:unrooted+linux+path"])
def test_should_detect_unrooted_ospaths(path: str) -> None:
    assert not OsPath(path).is_rooted


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("C:\\rooted\\windows\\path", "path"),
        ("C:", "C:"),
        ("\\\\blaat", "blaat"),
        ("/rooted/linux/path", "path"),
        ("/", None),
        ("\\rooted\\windows\\path\\", "path"),
        ("rooted\\windows\\path", "path"),
        ("path", "path"),
        ("linux/path", "path"),
    ],
)
def test_should_return_filename(path: str, expected: str | None) -> None:
    assert OsPath(path).file_name == expected


def test_should_compare_windows_ospathkind_case_insensitive() -> None:
    assert OsPath("C:\\rooted\\Windows\\path") == OsPath("C:\\rooted\\windows\\path")


def test_should_compare_unix_ospathkind_case_sensitive() -> None:
    assert OsPath("/rooted/Linux/path") != OsPath("/rooted/linux/path")


def test_should_not_ignore_trailing_slash_during_compare() -> None:
    assert OsPath("/rooted/linux/path/") != OsPath("/rooted/linux/path")


@pytest.mark.parametrize(
    ("left", "right", "expected"),
    [
        ("C:\\Test", "sub", "C:\\Test\\sub"),
        ("C:\\Test", "sub\\test", "C:\\Test\\sub\\test"),
        ("C:\\Test\\", "\\sub", "C:\\Test\\sub"),
        ("C:\\Test", "sub\\", "C:\\Test\\sub\\"),
        ("C:\\Test", "C:\\Test2\\sub", "C:\\Test2\\sub"),
        ("/Test", "sub", "/Test/sub"),
        ("/Test", "sub/", "/Test/sub/"),
        ("/Test/", "sub/test/", "/Test/sub/test/"),
        ("/Test/", "/Test2/", "/Test2/"),
        ("C:\\Test", "", "C:\\Test"),
    ],
)
def test_should_combine_path(left: str, right: str, expected: str) -> None:
    assert (OsPath(left) + OsPath(right)).full_path == expected


def test_should_fix_slashes_windows() -> None:
    os_path = OsPath("C:/on/windows/transmission\\uses/forward/slashes")
    assert os_path.kind == OsPathKind.WINDOWS
    assert os_path.full_path == "C:\\on\\windows\\transmission\\uses\\forward\\slashes"


def test_should_fix_slashes_unix() -> None:
    os_path = OsPath("/just/a/test\\to\\verify the/slashes\\")
    assert os_path.kind == OsPathKind.UNIX
    assert os_path.full_path == "/just/a/test/to/verify the/slashes/"


def test_should_fix_double_slashes_unix() -> None:
    os_path = OsPath("/just/a//test////to/verify the/slashes/")
    assert os_path.kind == OsPathKind.UNIX
    assert os_path.full_path == "/just/a/test/to/verify the/slashes/"


def test_should_combine_mixed_slashes() -> None:
    os_path = OsPath("C:/on/windows/transmission") + OsPath("uses/forward/slashes", OsPathKind.UNKNOWN)
    assert os_path.kind == OsPathKind.WINDOWS
    assert os_path.full_path == "C:\\on\\windows\\transmission\\uses\\forward\\slashes"


@pytest.mark.parametrize(
    ("parent", "child", "expected"),
    [
        ("C:\\Test\\Data\\", "C:\\Test\\Data\\Sub\\Folder", "Sub\\Folder"),
        ("C:\\Test\\Data\\", "C:\\Test\\Data2\\Sub\\Folder", "..\\Data2\\Sub\\Folder"),
        ("/parent/folder", "/parent/folder/Sub/Folder", "Sub/Folder"),
    ],
)
def test_should_create_relative_path(parent: str, child: str, expected: str) -> None:
    os_path = OsPath(child) - OsPath(parent)
    assert os_path.kind == OsPathKind.UNKNOWN
    assert os_path.full_path == expected


def test_should_parse_null_as_empty() -> None:
    result = OsPath(None)
    assert result.full_path == ""
    assert result.is_empty


@pytest.mark.parametrize(("parent", "child", "expected"), [("C:\\Test\\", "C:\\Test", True), ("C:\\Test\\", "C:\\Test\\Contains\\", True), ("C:\\Test\\", "C:\\Other\\", False)])
def test_should_evaluate_contains(parent: str, child: str, expected: bool) -> None:
    assert OsPath(parent).contains(OsPath(child)) is expected
