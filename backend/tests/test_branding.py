"""Branding (Settings > General): your own name and logo, readable before sign-in; and the settings forms' info icons."""

from __future__ import annotations

from fastapi.testclient import TestClient

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


def test_name_and_logo(admin_client: TestClient, client: TestClient) -> None:
    assert admin_client.get("/api/v1/branding").json() == {"name": "Mastarr", "logo": None, "custom": False}
    assert admin_client.get("/api/v1/branding/logo").status_code == 404

    r = admin_client.post("/api/v1/branding/logo", content=PNG, headers={"Content-Type": "application/octet-stream"})
    assert r.status_code == 200, r.text
    brand = r.json()
    assert brand["custom"] and brand["logo"].startswith("/api/v1/branding/logo?v=")
    logo = admin_client.get("/api/v1/branding/logo")
    assert logo.status_code == 200 and logo.headers["content-type"] == "image/png" and logo.content == PNG
    assert admin_client.post("/api/v1/branding/logo", content=b"not an image").status_code == 422

    general = admin_client.get("/api/v1/settings/general").json()["values"]
    assert admin_client.put("/api/v1/settings/general", json={**general, "instance_name": "Homeflix"}).status_code == 200
    assert admin_client.get("/api/v1/branding").json()["name"] == "Homeflix"

    # the sign-in page reads it signed out; changing it takes an admin
    client.cookies.clear()
    client.headers.pop("X-Api-Key", None)
    assert client.get("/api/v1/branding").json()["name"] == "Homeflix"
    assert client.delete("/api/v1/branding/logo").status_code in (401, 403)


def test_settings_that_take_explaining(admin_client: TestClient) -> None:
    props = admin_client.get("/api/v1/settings/media_management").json()["json_schema"]["properties"]
    assert props["copy_using_hardlinks"]["explain"] is True
    assert "explain" not in props["create_empty_movie_folders"]
    extras = admin_client.get("/api/v1/settings/extras").json()["json_schema"]["properties"]
    assert extras["marquee_chase"]["parent"] == "marquee"
