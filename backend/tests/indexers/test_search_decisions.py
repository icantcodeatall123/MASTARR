"""Interactive search runs the decision engine: custom formats and score, rejections from the release-level
specifications, the comparer's rank, and a stored evaluation per release."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

from mastarr.db import session_scope
from mastarr.models import ReleaseEvaluationRow

from .test_api import torznab_body, torznab_site

X264 = {
    "name": "x264",
    "specifications": [{"name": "x264", "implementation": "ReleaseTitleSpecification", "negate": False, "required": True, "fields": {"value": "[xh][ ._-]?264"}}],
}
WILD = "Wild 2014 720p BluRay DTS x264-HDAccess"
SAUL = "Better Call Saul S01E05 Alpine Shepherd 1080p NF WEBRip DD5.1 x264"


@pytest.fixture
def searcher(admin_client: TestClient, mock_http) -> TestClient:  # noqa: ANN001
    mock_http(torznab_site())
    assert admin_client.post("/api/v1/indexer?force_save=true", json=torznab_body()).status_code == 201
    return admin_client


def search(client: TestClient, **params: Any) -> dict[str, Any]:
    r = client.get("/api/v1/search", params={"query": "anything", "type": "search", **params})
    assert r.status_code == 200, r.text
    return r.json()


def by_title(result: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["title"]: r for r in result["releases"]}


def profile(client: TestClient, media_type: str, name: str) -> dict[str, Any]:
    return next(p for p in client.get(f"/api/v1/qualityprofile?media_type={media_type}").json() if p["name"] == name)


def put_profile(client: TestClient, p: dict[str, Any], **changes: Any) -> None:
    body = {k: v for k, v in p.items() if k not in ("id", "media_type", "cutoff_name")} | changes
    r = client.put(f"/api/v1/qualityprofile/{p['id']}", json=body)
    assert r.status_code == 200, r.text


def test_default_profiles_accept_and_rank(searcher: TestClient) -> None:
    result = search(searcher)
    assert result["profiles"] == {"movie": profile(searcher, "movie", "Any")["id"], "tv": profile(searcher, "tv", "Any")["id"]}
    releases = by_title(result)
    assert releases[WILD]["rejections"] == [] and releases[WILD]["custom_format_score"] == 0
    assert releases[SAUL]["media_type"] == "tv" and releases[SAUL]["rejections"] == []
    # Each media type is ranked on its own (1 = best); the 1080p remuxes beat the 720p encode.
    movie_weights = sorted(r["release_weight"] for r in result["releases"] if r["media_type"] == "movie")
    assert movie_weights == [1, 2, 3]
    assert releases[WILD]["release_weight"] == 3


def test_quality_not_wanted_and_custom_format_score(searcher: TestClient) -> None:
    cf = searcher.post("/api/v1/customformat?media_type=movie", json=X264).json()
    hd = profile(searcher, "movie", "HD-1080p")
    put_profile(searcher, hd, format_items=[{"format_id": cf["id"], "score": 25}])

    releases = by_title(search(searcher, profile_id=hd["id"]))
    wild = releases[WILD]
    assert wild["custom_formats"] == ["x264"] and wild["custom_format_score"] == 25
    assert wild["rejections"] == ["Bluray-720p is not wanted in profile"]
    assert wild["profile_id"] == hd["id"]
    # TV releases fall back to the TV default profile; TV has its own (empty) formats.
    assert releases[SAUL]["profile_id"] == profile(searcher, "tv", "Any")["id"] and releases[SAUL]["custom_formats"] == []


def test_minimum_custom_format_score(searcher: TestClient) -> None:
    cf = searcher.post("/api/v1/customformat?media_type=movie", json=X264).json()
    anyp = profile(searcher, "movie", "Any")
    put_profile(searcher, anyp, format_items=[{"format_id": cf["id"], "score": 10}], min_format_score=10)
    releases = by_title(search(searcher))
    assert releases[WILD]["rejections"] == []
    remux = releases["Ocean Giants 2013 1080p 3D BluRay Remux MVC DTS-HD MA 5.1-HDAccess"]
    assert remux["rejections"] == ["Custom Formats  have score 0 below Movie's profile minimum 10"]


def test_minimum_seeders(searcher: TestClient) -> None:
    indexer = searcher.get("/api/v1/indexer").json()[0]
    body = {k: indexer[k] for k in ("name", "implementation", "enable", "enable_rss", "enable_automatic_search", "enable_interactive_search", "priority", "tags")}
    body["settings"] = {**indexer["settings"], "minimum_seeders": 10}
    assert searcher.put(f"/api/v1/indexer/{indexer['id']}?force_save=true", json=body).status_code == 200

    releases = by_title(search(searcher))
    assert releases[SAUL]["rejections"] == ["Not enough seeders: 7. Minimum seeders: 10"]
    assert releases[WILD]["rejections"] == []


def test_every_evaluation_is_stored(searcher: TestClient) -> None:
    hd = profile(searcher, "movie", "HD-1080p")
    search(searcher, profile_id=hd["id"])
    with session_scope() as db:
        rows = db.query(ReleaseEvaluationRow).all()
        assert len(rows) == 5
        assert {r.source for r in rows} == {"interactiveSearch"}
        wild = next(r for r in rows if r.title == WILD)
        assert (wild.profile_id, wild.quality, wild.approved) == (hd["id"], "Bluray-720p", False)
        assert wild.rejections == [{"reason": "QualityNotWanted", "message": "Bluray-720p is not wanted in profile", "type": "permanent"}]


def test_profile_size_limit_and_propers_settings(searcher: TestClient) -> None:
    """The size limit lives in the quality profile (Settings > Indexers has none): the search page judges by it too."""
    from mastarr.models import QualityProfileRow

    with session_scope() as db:
        for row in db.query(QualityProfileRow).filter_by(media_type="movie"):
            row.max_file_size = 5  # GiB
    releases = by_title(search(searcher, query="max size"))
    assert any("6.1 GB is larger than 5.0 GB, the most the" in r for r in releases[WILD]["rejections"])
    assert searcher.put("/api/v1/settings/media_management", json={"download_propers_and_repacks": "doNotPrefer"}).status_code == 200
    assert searcher.put("/api/v1/settings/media_management", json={"download_propers_and_repacks": "nope"}).status_code == 422
