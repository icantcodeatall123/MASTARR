"""Library Import's delete (Mastarr's addition): unmapped folders go to the Recycle Bin; nothing else can be deleted
through it."""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient


def test_unmapped_folders_go_to_the_recycle_bin(admin_client: TestClient, tmp_path: Path) -> None:
    root = tmp_path / "drive" / "movies"  # the tests' recycle bin lives on tmp_path / "drive"
    (root / "Junk.Folder.2019").mkdir(parents=True)
    (root / "Junk.Folder.2019" / "sample.txt").write_text("x")
    (root / "Keep Me (2001)").mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    root_id = admin_client.post("/api/v1/rootfolder", json={"path": str(root)}).json()["id"]
    folders = {f["name"]: f["path"] for f in admin_client.get("/api/v1/rootfolder").json()[0]["unmapped_folders"]}

    r = admin_client.post(f"/api/v1/rootfolder/{root_id}/unmapped/delete", json={"paths": [folders["Junk.Folder.2019"], str(elsewhere), str(root)]})
    assert r.status_code == 200, r.text
    assert r.json()["deleted"] == [folders["Junk.Folder.2019"]]
    assert len(r.json()["errors"]) == 2  # not unmapped folders of this root: refused
    assert not (root / "Junk.Folder.2019").exists() and (root / "Keep Me (2001)").exists() and elsewhere.exists()
    assert [f["name"] for f in admin_client.get("/api/v1/rootfolder").json()[0]["unmapped_folders"]] == ["Keep Me (2001)"]
    [item] = admin_client.get("/api/v1/recyclebin").json()["items"]
    assert (item["source"], item["title"], item["is_folder"]) == ("Library Import", "Junk.Folder.2019", True)

    assert admin_client.post("/api/v1/rootfolder/999/unmapped/delete", json={"paths": ["x"]}).status_code == 404
