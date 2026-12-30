"""Qualities, definitions and default profiles.

Ported from Radarr/Sonarr: src/NzbDrone.Core.Test/Qualities/{QualityFinderFixture,QualityFixture,
RevisionComparableFixture,QualityModelComparerFixture}.cs and Profiles/ProfileServiceFixture.cs
(init_should_add_default_profiles, Init_should_skip_if_any_profiles_already_exist).
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mastarr import profiles
from mastarr.db import session_scope
from mastarr.models import QualityDefinitionRow, QualityProfileRow
from mastarr.parser.movie import qualities as mq
from mastarr.parser.tv import qualities as tq

MQ, MS, MM = mq.Quality, mq.QualitySource, mq.Modifier
TQ, TS = tq.Quality, tq.QualitySource


# -- QualityFinderFixture (Radarr) -------------------------------------------------------------

@pytest.mark.parametrize(
    ("source", "resolution", "modifier", "expected"),
    [
        (MS.CAM, 480, MM.NONE, MQ.CAM),
        (MS.CAM, 1080, MM.NONE, MQ.CAM),
        (MS.CAM, 0, MM.NONE, MQ.CAM),
        (MS.CAM, 1080, MM.SCREENER, MQ.Unknown),
        (MS.CAM, 0, MM.SCREENER, MQ.Unknown),
        (MS.DVD, 480, MM.REMUX, MQ.DVDR),
        (MS.DVD, 480, MM.NONE, MQ.DVD),
        (MS.DVD, 576, MM.NONE, MQ.DVD),
        (MS.TV, 480, MM.NONE, MQ.SDTV),
        (MS.TV, 720, MM.NONE, MQ.HDTV720p),
        (MS.UNKNOWN, 720, MM.NONE, MQ.HDTV720p),
        (MS.TV, 1080, MM.NONE, MQ.HDTV1080p),
        (MS.UNKNOWN, 1080, MM.NONE, MQ.HDTV1080p),
        (MS.BLURAY, 720, MM.NONE, MQ.Bluray720p),
    ],
)
def test_movie_quality_finder(source: mq.QualitySource, resolution: int, modifier: mq.Modifier, expected: mq.Quality) -> None:
    assert mq.find_by_source_and_resolution(source, resolution, modifier) == expected


# -- QualityFinderFixture (Sonarr) -------------------------------------------------------------

@pytest.mark.parametrize(
    ("source", "resolution", "expected"),
    [
        (TS.Television, 480, TQ.SDTV),
        (TS.Unknown, 480, TQ.SDTV),
        (TS.Television, 720, TQ.HDTV720p),
        (TS.Unknown, 720, TQ.HDTV720p),
        (TS.Television, 1080, TQ.HDTV1080p),
        (TS.Unknown, 1080, TQ.HDTV1080p),
        (TS.Bluray, 720, TQ.Bluray720p),
        (TS.DVD, 720, TQ.Bluray720p),
    ],
)
def test_tv_quality_finder(source: tq.QualitySource, resolution: int, expected: tq.Quality) -> None:
    assert tq.find_by_source_and_resolution(source, resolution) == expected


# -- QualityFixture (int conversions) ------------------------------------------------------------

_MOVIE_INTS = [(0, MQ.Unknown), (1, MQ.SDTV), (2, MQ.DVD), (3, MQ.WEBDL1080p), (4, MQ.HDTV720p), (5, MQ.WEBDL720p),
               (6, MQ.Bluray720p), (7, MQ.Bluray1080p), (8, MQ.WEBDL480p), (9, MQ.HDTV1080p), (16, MQ.HDTV2160p),
               (18, MQ.WEBDL2160p), (19, MQ.Bluray2160p)]  # fmt: skip
_TV_INTS = [(0, TQ.Unknown), (1, TQ.SDTV), (2, TQ.DVD), (3, TQ.WEBDL1080p), (4, TQ.HDTV720p), (5, TQ.WEBDL720p),
            (6, TQ.Bluray720p), (7, TQ.Bluray1080p), (8, TQ.WEBDL480p), (9, TQ.HDTV1080p), (10, TQ.RAWHD),
            (16, TQ.HDTV2160p), (18, TQ.WEBDL2160p), (19, TQ.Bluray2160p)]  # fmt: skip


@pytest.mark.parametrize(("value", "quality"), _MOVIE_INTS)
def test_movie_quality_int_conversion(value: int, quality: mq.Quality) -> None:
    assert MQ.find_by_id(value) == quality
    assert int(quality) == value


@pytest.mark.parametrize(("value", "quality"), _TV_INTS)
def test_tv_quality_int_conversion(value: int, quality: tq.Quality) -> None:
    assert TQ.find_by_id(value) == quality
    assert int(quality) == value


# -- RevisionComparableFixture ---------------------------------------------------------------------

@pytest.mark.parametrize("module", [mq, tq], ids=["movie", "tv"])
def test_revision_comparisons(module) -> None:  # noqa: ANN001
    R = module.Revision
    assert R(real=1) > R()
    assert R(version=2) > R()
    assert R(real=1, version=2) > R(real=1)
    assert R() < R(real=1)
    assert R() < R(version=2)
    assert R(real=1) < R(real=1, version=2)
    assert R().compare_to(R()) == 0
    assert R(real=1).compare_to(R(real=1)) == 0
    assert R(version=2, real=1).compare_to(R(version=2, real=1)) == 0
    first, second = R(), R()
    assert not (first > second) and not (first < second) and not (first != second)
    assert first >= second and first <= second and first == second
    first, second = R(version=2), R()
    assert first > second and not (first < second) and first != second and first >= second and not (first <= second)
    first, second = R(), R(version=2)
    assert not (first > second) and first < second and first != second and not (first >= second) and first <= second
    assert not (R() < None) and not (R() <= None) and R() > None and R() >= None


# -- QualityModelComparerFixture (Radarr) ----------------------------------------------------------

def _default_qualities(*allowed: mq.Quality) -> list[dict]:
    """QualityFixture.GetDefaultQualities: not-allowed qualities first, then allowed ones in given order."""
    qualities = [MQ.Unknown, MQ.CAM, MQ.TELECINE, MQ.DVDSCR, MQ.REGIONAL, MQ.SDTV, MQ.DVD, MQ.DVDR, MQ.HDTV720p,
                 MQ.HDTV1080p, MQ.HDTV2160p, MQ.WEBDL480p, MQ.WEBDL720p, MQ.WEBDL1080p, MQ.WEBDL2160p, MQ.Bluray480p,
                 MQ.Bluray576p, MQ.Bluray720p, MQ.Bluray1080p, MQ.Bluray2160p, MQ.BRDISK, MQ.RAWHD]  # fmt: skip
    allowed_list = list(allowed) or qualities
    ordered = [q for q in qualities if q not in allowed_list] + allowed_list
    return [{"quality_id": q.id, "allowed": q in allowed_list, "items": []} for q in ordered]


def _grouped_profile() -> list[dict]:
    return [
        {"quality_id": MQ.SDTV.id, "allowed": False, "items": []},
        {"quality_id": MQ.DVD.id, "allowed": False, "items": []},
        {"id": 0, "allowed": True, "items": [
            {"quality_id": MQ.HDTV720p.id, "allowed": True, "items": []},
            {"quality_id": MQ.WEBDL720p.id, "allowed": True, "items": []},
        ]},
        {"quality_id": MQ.Bluray720p.id, "allowed": True, "items": []},
    ]  # fmt: skip


def test_quality_model_comparer() -> None:
    items = _default_qualities()
    assert profiles.compare_quality_models(items, mq.QualityModel(MQ.Bluray1080p), mq.QualityModel(MQ.DVD)) > 0
    assert profiles.compare_quality_models(items, mq.QualityModel(MQ.DVD), mq.QualityModel(MQ.Bluray1080p)) < 0
    proper = mq.QualityModel(MQ.Bluray1080p, mq.Revision(version=2))
    assert profiles.compare_quality_models(items, proper, mq.QualityModel(MQ.Bluray1080p, mq.Revision(version=1))) > 0

    custom = _default_qualities(MQ.Bluray720p, MQ.DVD)
    assert profiles.compare_quality_models(custom, mq.QualityModel(MQ.DVD), mq.QualityModel(MQ.Bluray720p)) > 0

    grouped = _grouped_profile()
    hdtv, webdl = mq.QualityModel(MQ.HDTV720p), mq.QualityModel(MQ.WEBDL720p)
    assert profiles.compare_quality_models(grouped, hdtv, webdl) == 0
    assert profiles.compare_quality_models(grouped, hdtv, webdl, respect_group_order=True) < 0


# -- default profiles / definitions ------------------------------------------------------------

def test_default_movie_profile_shape() -> None:
    hd = profiles.build_default_profile("movie", "HD-1080p", MQ.Bluray1080p, [MQ.HDTV1080p, MQ.WEBDL1080p, MQ.WEBRip1080p, MQ.Bluray1080p, MQ.Remux1080p])
    assert hd["cutoff"] == MQ.Bluray1080p.id
    assert hd["language"] == -2  # Language.Original
    assert hd["min_upgrade_format_score"] == 1
    allowed = [q for item in hd["items"] if item["allowed"] for q in profiles.item_quality_ids(item)]
    assert set(allowed) == {MQ.HDTV1080p.id, MQ.WEBDL1080p.id, MQ.WEBRip1080p.id, MQ.Bluray1080p.id, MQ.Remux1080p.id}
    groups = [i for i in hd["items"] if i.get("id")]
    assert [g["name"] for g in groups] == ["WEB 480p", "WEB 720p", "WEB 1080p", "WEB 2160p"]
    assert [g["id"] for g in groups] == [1000, 1001, 1002, 1003]


def test_cutoff_inside_a_group_points_at_the_group() -> None:
    profile = profiles.build_default_profile("tv", "x", TQ.WEBDL720p, [TQ.WEBDL720p])
    web720 = next(i for i in profile["items"] if i.get("name") == "WEB 720p")
    assert profile["cutoff"] == web720["id"]


def test_seeding_on_startup(client: TestClient) -> None:
    with session_scope() as db:
        assert db.query(QualityDefinitionRow).filter_by(media_type="movie").count() == len(mq.DEFAULT_QUALITY_DEFINITIONS) == 30
        assert db.query(QualityDefinitionRow).filter_by(media_type="tv").count() == len(tq.DEFAULT_QUALITY_DEFINITIONS) == 22
        # ProfileServiceFixture.init_should_add_default_profiles: 6 inserts per app
        assert db.query(QualityProfileRow).filter_by(media_type="movie").count() == 6
        assert db.query(QualityProfileRow).filter_by(media_type="tv").count() == 6


def test_seeding_skips_when_profiles_exist(client: TestClient) -> None:
    # Init_should_skip_if_any_profiles_already_exist (users may delete defaults on purpose)
    with session_scope() as db:
        for row in db.query(QualityProfileRow).filter_by(media_type="movie").all()[1:]:
            db.delete(row)
    with session_scope() as db:
        profiles.seed_default_profiles(db)
        profiles.seed_quality_definitions(db)
    with session_scope() as db:
        assert db.query(QualityProfileRow).filter_by(media_type="movie").count() == 1
        assert db.query(QualityDefinitionRow).count() == 52


def test_defaults_are_created_once(client: TestClient) -> None:
    """Mastarr: deleting every profile of a kind never brings the defaults back (they're created at the first start)."""
    with session_scope() as db:
        db.query(QualityProfileRow).filter_by(media_type="movie").delete()
    with session_scope() as db:
        profiles.seed_default_profiles(db)
    with session_scope() as db:
        assert db.query(QualityProfileRow).filter_by(media_type="movie").count() == 0
        assert db.query(QualityProfileRow).filter_by(media_type="tv").count() == 6


# -- API ------------------------------------------------------------------------------------------

def test_definition_api(admin_client: TestClient) -> None:
    rows = admin_client.get("/api/v1/qualitydefinition?media_type=tv").json()
    assert len(rows) == 22
    assert rows[0]["quality"]["name"] == "Unknown"
    hdtv = next(r for r in rows if r["quality"]["name"] == "HDTV-720p")
    assert (hdtv["min_size"], hdtv["preferred_size"], hdtv["max_size"]) == (3, 95, 125)

    update = {"id": hdtv["id"], "title": "HDTV 720", "min_size": 5, "preferred_size": 50, "max_size": 100}
    r = admin_client.put("/api/v1/qualitydefinition?media_type=tv", json=[update])
    assert r.status_code == 200
    assert next(x for x in r.json() if x["id"] == hdtv["id"])["title"] == "HDTV 720"

    bad = {**update, "min_size": 60}  # min > preferred
    assert admin_client.put("/api/v1/qualitydefinition?media_type=tv", json=[bad]).status_code == 422
    too_big = {**update, "max_size": 1500, "preferred_size": None}  # Sonarr limit is 1000
    assert admin_client.put("/api/v1/qualitydefinition?media_type=tv", json=[too_big]).status_code == 422

    assert admin_client.post("/api/v1/qualitydefinition/reset?media_type=tv&reset_titles=true").status_code == 200
    reset = next(x for x in admin_client.get("/api/v1/qualitydefinition?media_type=tv").json() if x["id"] == hdtv["id"])
    assert (reset["title"], reset["min_size"], reset["max_size"]) == ("HDTV-720p", 3, 125)


def test_profiles_api(admin_client: TestClient) -> None:
    movie = admin_client.get("/api/v1/qualityprofile?media_type=movie").json()
    assert [p["name"] for p in movie] == ["Any", "SD", "HD-720p", "HD-1080p", "Ultra-HD", "HD - 720p/1080p"]
    assert movie[4]["cutoff_name"] == "Remux-2160p"
    tv = admin_client.get("/api/v1/qualityprofile?media_type=tv").json()
    assert tv[0]["cutoff_name"] == "SDTV"


def test_parse_api(admin_client: TestClient) -> None:
    movie = admin_client.get("/api/v1/parse", params={"title": "The.Movie.from.U.N.C.L.E.2015.1080p.BluRay.x264-SPARKS"}).json()
    assert movie["parsed"]["primary_movie_title"] == "The Movie from U.N.C.L.E."
    assert movie["parsed"]["quality"]["quality"]["name"] == "Bluray-1080p"
    assert movie["parsed"]["release_group"] == "SPARKS"

    tv = admin_client.get("/api/v1/parse", params={"title": "Series.Title.S01E05.720p.HDTV.x264-DIMENSION", "media_type": "tv"}).json()
    assert tv["parsed"]["season_numbers"] == [1]
    assert tv["parsed"]["episode_numbers"] == [5]
    assert all(type(n) is int for n in tv["parsed"]["season_numbers"] + tv["parsed"]["episode_numbers"])
    assert type(movie["parsed"]["year"]) is int
    assert tv["parsed"]["release_type"] == "SingleEpisode"

    nothing = admin_client.get("/api/v1/parse", params={"title": "123", "media_type": "tv"}).json()
    assert nothing["parsed"] is None
