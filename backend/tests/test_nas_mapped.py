"""Settings > NAS > Add Windows' drives: the mapped drives `net use` prints, added as NAS shares in one go."""

from __future__ import annotations

from fastapi.testclient import TestClient

from mastarr import nas

from .test_nas import FakeHelper, body
from .test_nas import api as api  # noqa: F401 - the fixture
from .test_nas import helper as helper  # noqa: F401 - the fixture

NET_USE = r"""New connections will be remembered.


Status       Local     Remote                    Network

-------------------------------------------------------------------------------
OK           A:        \\192.168.1.50\backup      Microsoft Windows Network
Unavailable  D:        \\192.168.1.50\photos       Microsoft Windows Network
OK           H:        \\192.168.1.50\home         Microsoft Windows Network
OK           M:        \\192.168.1.50\media        Microsoft Windows Network
OK           V:        \\NAS\My Videos\Kids      Microsoft Windows Network
The command completed successfully.
"""


def test_parse_net_use() -> None:
    assert nas.parse_mapped(NET_USE) == [
        nas.MappedDrive("A", "192.168.1.50", "backup"),
        nas.MappedDrive("D", "192.168.1.50", "photos"),
        nas.MappedDrive("H", "192.168.1.50", "home"),
        nas.MappedDrive("M", "192.168.1.50", "media"),
        nas.MappedDrive("V", "NAS", "My Videos/Kids"),
    ]


def test_parse_other_shapes() -> None:
    smb_mapping = "Status LocalPath RemotePath\n------ --------- ----------\n    OK A:        \\\\192.168.1.50\\backup\n"
    assert nas.parse_mapped(smb_mapping) == [nas.MappedDrive("A", "192.168.1.50", "backup")]
    assert nas.parse_mapped("m: //nas/media\nZ:\\ = \\\\nas\\backups\\") == [nas.MappedDrive("M", "nas", "media"), nas.MappedDrive("Z", "nas", "backups")]
    # local paths and other noise aren't drives
    assert nas.parse_mapped("C:\\Users\\me\nThe command completed successfully.") == []


def test_add_the_drives_with_an_existing_login(api: TestClient, helper: FakeHelper) -> None:  # noqa: F811
    m = api.post("/api/v1/nas", json=body()).json()
    found = api.post("/api/v1/nas/mapped", json={"text": NET_USE}).json()
    assert [(d["letter"], d["added"]) for d in found["drives"]] == [("A", False), ("D", False), ("H", False), ("M", True), ("V", False)]
    assert found["logins"] == [{"id": m["id"], "shown_as": "M:\\", "host": "192.168.1.50", "username": "plex"}]
    helper.credentials.clear()
    drives = [{"letter": d["letter"], "host": d["host"], "share": d["share"]} for d in found["drives"] if d["letter"] in "ADH"]
    r = api.post("/api/v1/nas/import", json={"drives": drives, "login_from": m["id"]}).json()
    assert [(x["letter"], x["ok"]) for x in r["results"]] == [("A", True), ("D", True), ("H", True)]
    assert [s["shown_as"] for s in r["shares"]] == ["A:\\", "D:\\", "H:\\", "M:\\"]
    assert all(s["status"]["mounted"] for s in r["shares"])
    assert all(c == "username=plex\npassword=s3cret\n" for c in helper.credentials)  # M's login, never sent to the browser


def test_drives_that_fail_or_exist_are_reported(api: TestClient, helper: FakeHelper) -> None:  # noqa: F811
    api.post("/api/v1/nas", json=body())
    helper.refuse = "mount error(2): No such file or directory"
    r = api.post(
        "/api/v1/nas/import",
        json={"drives": [{"letter": "M", "host": "192.168.1.50", "share": "media"}, {"letter": "Q", "host": "192.168.1.50", "share": "nope"}], "username": "plex", "password": "x"},
    ).json()
    assert r["results"] == [
        {"letter": "M", "ok": False, "message": "M:\\ is already a NAS share"},
        {"letter": "Q", "ok": False, "message": "The NAS has no share by that name"},
    ]
    assert [s["letter"] for s in r["shares"]] == ["M"]
