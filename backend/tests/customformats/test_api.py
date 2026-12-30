"""Custom format API: CRUD with Radarr's CustomFormatController rules, condition schema, TRaSH import/export, /parse."""

from __future__ import annotations

import copy
from typing import Any

from fastapi.testclient import TestClient

from .test_specifications import TRASH_REMUX_TIER, TRASH_X265_HD


def errors(response: Any) -> list[str]:
    return [d["message"] for d in response.json()["detail"]]


def test_schema_lists_condition_types(admin_client: TestClient) -> None:
    movie = admin_client.get("/api/v1/customformat/schema?media_type=movie").json()
    tv = admin_client.get("/api/v1/customformat/schema?media_type=tv").json()
    assert [s["implementationName"] for s in movie] == [
        "Release Title", "Edition", "Language", "Indexer Flag", "Source", "Resolution", "Quality Modifier", "Size", "Release Group", "Year",
    ]  # fmt: skip
    assert "Release Type" in [s["implementationName"] for s in tv] and "Edition" not in [s["implementationName"] for s in tv]
    source = next(s for s in movie if s["implementation"] == "SourceSpecification")
    assert {"value": 9, "name": "BLURAY"} in source["fields"][0]["selectOptions"]


def test_create_get_update_delete(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/customformat?media_type=movie", json=TRASH_X265_HD)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["name"] == "x265 (HD)" and created["media_type"] == "movie"
    assert created["specifications"][0]["implementation_name"] == "Release Title"
    assert admin_client.get(f"/api/v1/customformat/{created['id']}").json() == created

    created["name"] = "x265"
    created["specifications"][1]["negate"] = False
    r = admin_client.put(f"/api/v1/customformat/{created['id']}", json=created)
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "x265" and r.json()["specifications"][1]["negate"] is False

    assert admin_client.delete(f"/api/v1/customformat/{created['id']}").status_code == 204
    assert admin_client.get("/api/v1/customformat?media_type=movie").json() == []


def test_validation(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/customformat?media_type=movie", json={"name": "", "specifications": []})
    assert errors(r) == ["'Name' must not be empty.", "Must contain at least one Condition"]

    bad_regex = copy.deepcopy(TRASH_X265_HD)
    bad_regex["specifications"][0]["fields"]["value"] = "(unclosed"
    r = admin_client.post("/api/v1/customformat?media_type=movie", json=bad_regex)
    assert r.status_code == 422 and errors(r)[0].startswith("x265/HEVC: ")

    unknown = copy.deepcopy(TRASH_X265_HD)
    unknown["specifications"][0]["implementation"] = "NopeSpecification"
    assert errors(admin_client.post("/api/v1/customformat?media_type=movie", json=unknown)) == ["Unknown condition: NopeSpecification"]

    assert admin_client.post("/api/v1/customformat?media_type=movie", json=TRASH_X265_HD).status_code == 201
    assert errors(admin_client.post("/api/v1/customformat?media_type=movie", json=TRASH_X265_HD)) == ["Must be unique."]
    # TV formats are a separate list, so the same name is fine there (Resolution 2160 exists in Sonarr too).
    assert admin_client.post("/api/v1/customformat?media_type=tv", json=TRASH_X265_HD).status_code == 201


def test_trash_import_and_export_round_trip(admin_client: TestClient) -> None:
    r = admin_client.post("/api/v1/customformat/import?media_type=movie", json=[TRASH_X265_HD, TRASH_REMUX_TIER, {"name": "Broken"}])
    assert r.status_code == 200, r.text
    body = r.json()
    assert [(x["name"], x["action"]) for x in body["results"]] == [("x265 (HD)", "created"), ("Remux Tier 01", "created"), ("Broken", "error")]
    assert body["imported"] == 2

    exported = admin_client.get("/api/v1/customformat/export?media_type=movie").json()
    expected = [{k: v for k, v in f.items() if k != "trash_id"} for f in (TRASH_REMUX_TIER, TRASH_X265_HD)]
    assert exported == expected

    # Pasting the same JSON again replaces; replace=false skips.
    again = admin_client.post("/api/v1/customformat/import?media_type=movie", json=TRASH_X265_HD).json()["results"]
    assert again[0]["action"] == "updated"
    skipped = admin_client.post("/api/v1/customformat/import?media_type=movie&replace=false", json=TRASH_X265_HD).json()["results"]
    assert skipped[0]["action"] == "skipped"
    assert admin_client.post("/api/v1/customformat/import?media_type=movie", json=[]).status_code == 422


def test_parse_reports_formats_and_profile_scores(admin_client: TestClient) -> None:
    cf = admin_client.post("/api/v1/customformat?media_type=movie", json=TRASH_X265_HD).json()
    profile = admin_client.get("/api/v1/qualityprofile?media_type=movie").json()[0]
    body = {k: v for k, v in profile.items() if k not in ("id", "media_type", "cutoff_name")}
    body["format_items"] = [{"format_id": cf["id"], "score": 150}]
    assert admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body).status_code == 200

    r = admin_client.get("/api/v1/parse", params={"title": "Movie.Title.2010.1080p.BluRay.x265-GROUP", "media_type": "movie"}).json()
    assert r["parsed"]["quality"]["quality"]["name"] == "Bluray-1080p"
    assert r["custom_formats"] == [{"id": cf["id"], "name": "x265 (HD)"}]
    scores = {s["name"]: s["score"] for s in r["profile_scores"]}
    assert scores["Any"] == 150 and scores["SD"] == 0

    none = admin_client.get("/api/v1/parse", params={"title": "Movie.Title.2010.2160p.BluRay.x265-GROUP", "media_type": "movie"}).json()
    assert none["custom_formats"] == []
