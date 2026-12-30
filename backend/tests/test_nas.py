"""Settings > NAS: shares Mastarr mounts itself, tested for reading, writing and hardlinks, shown as drive letters.

The mount helper is faked: "mounting" makes the folder, so the read/write/hardlink checks run on a real folder."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from mastarr import health, nas
from mastarr.db import session_scope
from mastarr.models import NasShareRow


class FakeHelper:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.mounted: set[str] = set()
        self.calls: list[tuple[str, ...]] = []
        self.refuse: str | None = None  # the error the next mounts fail with
        self.credentials: list[str] = []  # what the credentials files held at mount time

    def __call__(self, *args: str) -> tuple[bool, str]:
        self.calls.append(args)
        if args[0] == "mount":
            _, _type, _source, target, options = args
            for option in options.split(","):
                if option.startswith("credentials="):
                    self.credentials.append(Path(option.split("=", 1)[1]).read_text(encoding="utf-8"))
            if self.refuse:
                return False, nas._explain(self.refuse)
            os.makedirs(target, exist_ok=True)
            self.mounted.add(target)
            return True, ""
        if args[0] == "umount":
            self.mounted.discard(args[1])
            return True, ""
        return False, "unknown"


@pytest.fixture
def helper(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[FakeHelper]:
    fake = FakeHelper(tmp_path)
    monkeypatch.setattr(nas, "MOUNT_ROOT", (tmp_path / "nas").as_posix())
    monkeypatch.setattr(nas, "CREDENTIALS_DIR", str(tmp_path / "run"))
    monkeypatch.setattr(nas, "run_helper", fake)
    monkeypatch.setattr(nas, "is_mounted", lambda path: path in fake.mounted)
    monkeypatch.setattr(nas, "available", lambda: True)
    nas._status.clear()
    yield fake
    nas._status.clear()
    nas.pathview.set_shares([])


def smb(**changes: object) -> nas.NasShare:
    values: dict[str, object] = {"id": 1, "letter": "M", "protocol": "smb", "host": "192.168.1.50", "share": "media", "username": "plex", "password": "s3cret,pass"}
    values.update(changes)
    return nas.NasShare(**values)  # type: ignore[arg-type]


def test_smb_mounts_with_a_credentials_file_it_deletes(helper: FakeHelper) -> None:
    assert nas.mount(smb()) is None
    _, kind, source, target, options = helper.calls[0]
    assert (kind, source, target) == ("cifs", "//192.168.1.50/media", f"{nas.MOUNT_ROOT}/M")
    assert "vers=3.0" in options and "forceuid" in options and "s3cret" not in options
    assert helper.credentials == ["username=plex\npassword=s3cret,pass\n"]
    assert not any((helper.root / "run").iterdir())  # deleted straight after


def test_a_domain_login_and_guest_and_nfs(helper: FakeHelper) -> None:
    nas.mount(smb(username="WORKGROUP\\plex", letter="N"))
    assert helper.credentials[-1] == "username=plex\npassword=s3cret,pass\ndomain=WORKGROUP\n"
    nas.mount(smb(username="", password="", letter="G"))
    assert helper.calls[-1][4].endswith(",guest")
    nas.mount(smb(protocol="nfs", share="volume1/media", username="", letter="F"))
    assert helper.calls[-1][1:3] == ("nfs", "192.168.1.50:/volume1/media") and helper.calls[-1][4] == "vers=4.1"
    nas.mount(smb(options="vers=2.1,noserverino", letter="V"))
    options = helper.calls[-1][4]
    assert "vers=3.0" not in options and options.endswith("vers=2.1,noserverino")


def test_the_test_reads_writes_and_hardlinks_then_cleans_up(helper: FakeHelper) -> None:
    def mount_with_folders(*args: str) -> tuple[bool, str]:
        ok, out = FakeHelper.__call__(helper, *args)
        if args[0] == "mount":
            for name in ("Movies", "TV", "@eaDir"):
                os.makedirs(os.path.join(args[3], name), exist_ok=True)
        return ok, out

    nas.run_helper = mount_with_folders  # type: ignore[assignment]
    result = nas.test(smb())
    assert result.ok and result.can_write and result.hardlinks
    assert result.message == "Connected: Mastarr can read, write and hardlink"
    assert result.folders == ["Movies", "TV"]  # the NAS's own folders left out
    test_target = helper.calls[0][3]
    assert "/.test-" in test_target and helper.calls[-1] == ("umount", test_target)
    assert not any(n.startswith(".mastarr-test") for n in os.listdir(test_target))


def test_errors_say_what_to_do(helper: FakeHelper) -> None:
    helper.refuse = "mount error(13): Permission denied\nRefer to the mount.cifs(8) manual page"
    result = nas.test(smb())
    assert not result.ok and result.message.startswith("The NAS refused the login")
    assert nas._explain("mount error(2): No such file or directory") == "The NAS has no share by that name"
    assert nas._explain("mount.nfs: access denied by server while mounting") == "The NAS doesn't allow this computer: add it to the share's NFS permissions"
    assert nas._explain("mount: permission denied (are you root?) Operation not permitted").startswith("The NAS refused")


@pytest.fixture
def api(admin_client: TestClient, helper: FakeHelper) -> TestClient:
    return admin_client


def body(**changes: object) -> dict[str, object]:
    values: dict[str, object] = {"letter": "m", "protocol": "smb", "host": "\\\\192.168.1.50\\", "share": "media", "username": "plex", "password": "s3cret"}
    values.update(changes)
    return values


def test_the_api_adds_mounts_and_masks(api: TestClient, helper: FakeHelper) -> None:
    r = api.post("/api/v1/nas", json=body())
    assert r.status_code == 201, r.text
    share = r.json()
    assert (share["letter"], share["shown_as"], share["host"], share["password"]) == ("M", "M:\\", "192.168.1.50", "********")
    assert share["status"]["mounted"] is True
    with session_scope() as db:
        row = db.query(NasShareRow).one()
        assert row.password and row.password != "s3cret"  # encrypted
    listed = api.get("/api/v1/nas").json()
    assert listed["available"] is True and [s["letter"] for s in listed["shares"]] == ["M"]

    # the same letter twice
    assert api.post("/api/v1/nas", json=body(share="other")).status_code == 409
    # an edit keeping the masked password keeps the stored one
    helper.credentials.clear()
    r = api.put(f"/api/v1/nas/{share['id']}", json=body(password="********", share="media2"))
    assert r.status_code == 200, r.text
    assert any("password=s3cret" in c for c in helper.credentials)

    assert api.delete(f"/api/v1/nas/{share['id']}").status_code == 204
    assert helper.mounted == set()


def test_a_share_that_fails_its_test_isnt_saved(api: TestClient, helper: FakeHelper) -> None:
    helper.refuse = "mount error(13): Permission denied"
    r = api.post("/api/v1/nas", json=body())
    assert r.status_code == 400 and "refused the login" in r.json()["detail"]
    assert api.get("/api/v1/nas").json()["shares"] == []
    # saved anyway, it's a health error until it connects
    assert api.post("/api/v1/nas?force_save=true", json=body()).status_code == 201
    assert any(r["source"] == "NasCheck" for r in health.run_checks())
    assert api.post("/api/v1/nas/test", json=body()).json()["ok"] is False


async def test_the_check_reconnects_and_alerts_once(api: TestClient, helper: FakeHelper) -> None:
    from mastarr.models import Notification

    api.post("/api/v1/nas", json=body())
    helper.mounted.clear()  # the share dropped
    helper.refuse = "mount error(112): Host is down"
    await nas.check()
    await nas.check()
    helper.refuse = None
    await nas.check()
    assert f"{nas.MOUNT_ROOT}/M" in helper.mounted
    with session_scope() as db:
        titles = [n.title for n in db.query(Notification).order_by(Notification.id)]
    assert titles == ["M:\\ isn't connected", "M:\\ is connected again"]


def test_letter_and_host_are_checked(api: TestClient) -> None:
    assert api.post("/api/v1/nas", json=body(letter="1")).status_code == 422
    assert api.post("/api/v1/nas", json=body(host="192.168.1.50/media")).status_code == 422
    assert api.post("/api/v1/nas", json=body(options="credentials=/etc/shadow")).status_code == 422
