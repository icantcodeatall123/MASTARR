"""Quality profile API: CRUD with Radarr's QualityProfileController / QualityItemsValidator rules, the schema endpoint,
and format scores kept in step with custom formats (QualityProfileService.Handle(CustomFormatAdded/DeletedEvent)).
"""

from __future__ import annotations

import copy
from typing import Any

import pytest
from fastapi.testclient import TestClient

X264 = {
    "name": "x264",
    "includeCustomFormatWhenRenaming": False,
    "specifications": [{"name": "x264", "implementation": "ReleaseTitleSpecification", "negate": False, "required": True, "fields": {"value": "[xh][ ._-]?264"}}],
}


def first_profile(client: TestClient, media_type: str = "movie") -> dict[str, Any]:
    return client.get(f"/api/v1/qualityprofile?media_type={media_type}").json()[0]


def body_from(profile: dict[str, Any], **changes: Any) -> dict[str, Any]:
    body = {k: copy.deepcopy(v) for k, v in profile.items() if k not in ("id", "media_type", "cutoff_name")}
    body.update(changes)
    return body


def errors(response: Any) -> list[str]:
    return [d["message"] for d in response.json()["detail"]]


def test_list_includes_format_items_and_language(admin_client: TestClient) -> None:
    profile = first_profile(admin_client)
    assert profile["name"] == "Any"
    assert profile["format_items"] == []
    assert profile["language"] == -2  # Language.Original
    assert first_profile(admin_client, "tv")["language"] is None


def test_schema_is_the_default_profile_with_every_format(admin_client: TestClient) -> None:
    cf = admin_client.post("/api/v1/customformat?media_type=movie", json=X264).json()
    schema = admin_client.get("/api/v1/qualityprofile/schema?media_type=movie").json()
    assert schema["name"] == "" and schema["cutoff"] == 0
    assert not any(i["allowed"] for i in schema["items"])
    assert schema["format_items"] == [{"format_id": cf["id"], "name": "x264", "score": 0}]
    assert schema["min_upgrade_format_score"] == 1


def test_create_update_and_delete(admin_client: TestClient) -> None:
    body = body_from(first_profile(admin_client), name="Mine", upgrade_allowed=True)
    r = admin_client.post("/api/v1/qualityprofile?media_type=movie", json=body)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["name"] == "Mine" and created["upgrade_allowed"] is True
    assert created["cutoff_name"] == first_profile(admin_client)["cutoff_name"]

    # Move the highest item to the bottom and change the cutoff to a single quality.
    items = created["items"]
    items.insert(0, items.pop())
    target = next(i for i in items if i["quality"] and i["quality"]["name"] == "WEBDL-1080p" or i["name"] == "WEB 1080p")
    target["allowed"] = True
    cutoff = target["quality"]["id"] if target["quality"] else target["id"]
    r = admin_client.put(f"/api/v1/qualityprofile/{created['id']}", json=body_from(created, items=items, cutoff=cutoff))
    assert r.status_code == 200, r.text
    assert r.json()["items"][0]["name"] == created["items"][0]["name"]

    assert admin_client.delete(f"/api/v1/qualityprofile/{created['id']}").status_code == 204
    assert admin_client.get(f"/api/v1/qualityprofile/{created['id']}").status_code == 404


def test_maximum_file_size(admin_client: TestClient) -> None:
    """Mastarr: a profile's maximum file size (GiB) saves, and 0 means no limit."""
    profile = first_profile(admin_client)
    assert profile["max_file_size"] is None
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile, max_file_size=25))
    assert r.status_code == 200, r.text
    assert admin_client.get(f"/api/v1/qualityprofile/{profile['id']}").json()["max_file_size"] == 25
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile, max_file_size=0))
    assert r.json()["max_file_size"] is None
    assert admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile, max_file_size=-1)).status_code == 422


def test_names_must_be_unique_per_media_type(admin_client: TestClient) -> None:
    movie = first_profile(admin_client)
    r = admin_client.post("/api/v1/qualityprofile?media_type=movie", json=body_from(movie))
    assert r.status_code == 422
    assert errors(r) == ["Must be unique."]
    # The same name for TV is fine (separate stacks).
    tv = first_profile(admin_client, "tv")
    assert admin_client.post("/api/v1/qualityprofile?media_type=tv", json=body_from(tv, name="HD-1080p-copy")).status_code == 201


def _disallow_all(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    for item in items:
        item["allowed"] = False
    return items


@pytest.mark.parametrize(
    ("change", "message"),
    [
        (lambda p: {"name": "  "}, "'Name' must not be empty."),
        (lambda p: {"min_upgrade_format_score": 0}, "'Min Upgrade Format Score' must be greater than or equal to '1'."),
        (lambda p: {"cutoff": 9999}, "Cutoff must be an allowed quality or group"),
        (lambda p: {"items": _disallow_all(p["items"])}, "Must contain at least one allowed quality"),
        (lambda p: {"items": []}, "'Items' must not be empty."),
        (lambda p: {"items": p["items"][1:]}, "Must contain all qualities"),
        (lambda p: {"items": p["items"] + p["items"][:1]}, "Qualities can only be used once"),
        (lambda p: {"min_format_score": 10}, "Minimum Custom Format Score can never be satisfied"),
    ],
)
def test_validation(admin_client: TestClient, change: Any, message: str) -> None:
    profile = first_profile(admin_client)
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile, **change(copy.deepcopy(profile))))
    assert r.status_code == 422
    assert message in errors(r)


def test_group_rules(admin_client: TestClient) -> None:
    profile = first_profile(admin_client)
    items = profile["items"]
    group_index = next(i for i, item in enumerate(items) if item["items"])
    group = items[group_index]
    # A group with one quality: the rest become loose qualities again.
    loose = group["items"][1:]
    group["items"] = group["items"][:1]
    items[group_index + 1 : group_index + 1] = [{"quality": q["quality"], "allowed": False, "items": []} for q in loose]
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile, items=items))
    assert "Groups must contain multiple qualities" in errors(r)

    profile = first_profile(admin_client)
    group = next(item for item in profile["items"] if item["items"])
    group["name"] = ""
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile))
    assert "Groups must have a name" in errors(r)

    profile = first_profile(admin_client)
    single = next(item for item in profile["items"] if item["quality"])
    single["name"] = "Named"
    r = admin_client.put(f"/api/v1/qualityprofile/{profile['id']}", json=body_from(profile))
    assert "Individual qualities should not be named" in errors(r)


def test_custom_formats_keep_profile_scores_in_step(admin_client: TestClient) -> None:
    cf = admin_client.post("/api/v1/customformat?media_type=movie", json=X264).json()
    movie = first_profile(admin_client)
    assert movie["format_items"] == [{"format_id": cf["id"], "name": "x264", "score": 0}]
    assert first_profile(admin_client, "tv")["format_items"] == []

    # A profile must list every format: leaving one out is rejected.
    r = admin_client.put(f"/api/v1/qualityprofile/{movie['id']}", json=body_from(movie, format_items=[]))
    assert errors(r) == ["All Custom Formats and no extra ones need to be present inside your Profile! Try refreshing your browser."]

    r = admin_client.put(
        f"/api/v1/qualityprofile/{movie['id']}",
        json=body_from(movie, format_items=[{"format_id": cf["id"], "score": 100}], min_format_score=50, cutoff_format_score=200, min_upgrade_format_score=10),
    )
    assert r.status_code == 200, r.text
    assert r.json()["format_items"][0]["score"] == 100

    # Deleting the last format resets the scores (CustomFormatDeletedEvent).
    assert admin_client.delete(f"/api/v1/customformat/{cf['id']}").status_code == 204
    after = admin_client.get(f"/api/v1/qualityprofile/{movie['id']}").json()
    assert (after["format_items"], after["min_format_score"], after["cutoff_format_score"], after["min_upgrade_format_score"]) == ([], 0, 0, 1)


def _allowed_names(profile: dict[str, Any]) -> list[str]:
    return [i["quality"]["name"] if i["quality"] else i["name"] for i in profile["items"] if i["allowed"]]


def test_copy_to_tv(admin_client: TestClient) -> None:
    """Mastarr: a movie profile copied to TV keeps its qualities (Radarr's Remux-1080p is Sonarr's Bluray-1080p Remux),
    cutoff and upgrade setting, in Sonarr's order; the owner's own profiles, rebuilt."""
    from mastarr.parser.movie.qualities import Quality as Q
    from mastarr.profiles import build_default_profile

    def movie_profile(name: str, cutoff: Any, allowed: list[Any]) -> dict[str, Any]:
        values = build_default_profile("movie", name, cutoff, allowed, [])
        values.pop("media_type")
        return {**values, "upgrade_allowed": True}

    hd_4k = [Q.HDTV1080p, Q.WEBDL1080p, Q.WEBRip1080p, Q.Bluray1080p, Q.Remux1080p, Q.HDTV2160p, Q.WEBDL2160p, Q.WEBRip2160p, Q.Bluray2160p, Q.Remux2160p]
    for name, cutoff, allowed in [("MAX", Q.Remux2160p, hd_4k), ("UPGRADE TO 4K", Q.WEBDL2160p, [Q.HDTV720p, Q.WEBDL720p, Q.WEBRip720p, Q.Bluray720p, *hd_4k])]:
        body = movie_profile(name, cutoff, allowed)
        body["items"] = [{"quality": {"id": i["quality_id"]}, "allowed": i["allowed"]} if i.get("quality_id") is not None else {"id": i["id"], "name": i["name"], "allowed": i["allowed"], "items": [{"quality": {"id": c["quality_id"]}} for c in i["items"]]} for i in body["items"]]
        r = admin_client.post("/api/v1/qualityprofile?media_type=movie", json=body)
        assert r.status_code == 201, r.text
        source = r.json()
        r = admin_client.post(f"/api/v1/qualityprofile/{source['id']}/copy", json={"media_type": "tv", "name": name})
        assert r.status_code == 201, r.text
        copy = r.json()
        assert (copy["media_type"], copy["name"], copy["upgrade_allowed"]) == ("tv", name, True)
        expected = ["HDTV-1080p", "WEB 1080p", "Bluray-1080p", "Bluray-1080p Remux", "HDTV-2160p", "WEB 2160p", "Bluray-2160p", "Bluray-2160p Remux"]
        if name == "UPGRADE TO 4K":
            expected = ["HDTV-720p", "HDTV-1080p", "WEB 720p", "Bluray-720p", *expected[1:]]
        assert _allowed_names(copy) == expected
        assert copy["cutoff_name"] == ("Bluray-2160p Remux" if name == "MAX" else "WEB 2160p")

    # the same name twice, or a copy to its own kind
    max_movie = next(p for p in admin_client.get("/api/v1/qualityprofile?media_type=movie").json() if p["name"] == "MAX")
    r = admin_client.post(f"/api/v1/qualityprofile/{max_movie['id']}/copy", json={"media_type": "tv", "name": "MAX"})
    assert r.status_code == 422 and "already has" in str(r.json())
    assert admin_client.post(f"/api/v1/qualityprofile/{max_movie['id']}/copy", json={"media_type": "movie", "name": "Other"}).status_code == 422
