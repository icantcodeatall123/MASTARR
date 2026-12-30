"""Subtitles (mastarr.subtitles): matching and Bazarr's scores, the sites against fake ones, and finding, choosing and
saving subtitles for the library's files."""

from __future__ import annotations

import asyncio
import io
import json
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from mastarr import settings as app_settings
from mastarr.db import session_scope, utcnow
from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow, SubtitleFileRow, SubtitleSearchRow
from mastarr.settings.sections import SubtitleSettings
from mastarr.subtitles import matching, providers, service
from mastarr.subtitles.matching import Candidate, Video

SRT = "1\r\n00:00:01,000 --> 00:00:03,000\r\nIn space no one can hear you scream.\r\n"


def video(**changes: Any) -> Video:
    values: dict[str, Any] = {
        "kind": "movie",
        "path": "/movies/Alien (1979)/Alien.1979.1080p.BluRay.x264-AMIABLE.mkv",
        "size": 1,
        "title": "Alien",
        "year": 1979,
        "release_name": "Alien.1979.1080p.BluRay.x264-AMIABLE",
        "info": matching.release_info("Alien.1979.1080p.BluRay.x264-AMIABLE"),
        "imdb_id": "tt0078748",
    }
    values.update(changes)
    return Video(**values)


# -- matching and scores ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Alien.1979.1080p.BluRay.x264-AMIABLE", ("Blu-ray", "1080p", "H.264", None, "AMIABLE")),
        ("The.Bear.S02E01.2160p.DSNP.WEB-DL.DDP5.1.Atmos.DV.HDR.H.265-FLUX.mkv", ("Web", "2160p", "H.265", "Dolby Atmos", "FLUX")),
        ("Show.S01E01.HDTV.x264-LOL", ("HDTV", None, "H.264", None, "LOL")),
        ("Movie.2001.DVDRip.XviD.AC3-Group", ("DVD", None, "Xvid", "Dolby Digital", "Group")),
    ],
)
def test_release_info(name: str, expected: tuple[Any, ...]) -> None:
    info = matching.release_info(name)
    assert (info.source, info.resolution, info.video_codec, info.audio_codec, info.release_group) == expected


def test_scores_follow_bazarr() -> None:
    v = video()
    by_id = Candidate("subdl", "1", "en", ["Alien.1979.1080p.BluRay.x264-AMIABLE"], matches={"imdb_id"})
    # imdb id stands for title and year (100), then source, release group, resolution and codec
    assert matching.score(by_id, v, False) == 60 + 40 + 30 + 15 + 1 + 1 + 1
    assert matching.percent(matching.score(by_id, v, False), "movie") == 82.7
    hashed = Candidate("opensubtitles", "2", "en", ["anything"], matches={"hash", "imdb_id"})
    assert matching.score(hashed, v, None) == 179  # a hash match counts alone
    weak = Candidate("yify", "3", "en", ["Alien.1979.720p.WEB.x265-OTHER"], matches={"imdb_id"})
    assert matching.percent(matching.score(weak, v, None), "movie") < 70
    episode = video(kind="episode", season=1, episode=2, info=matching.release_info("Show.S01E02.1080p.WEB.h264-GRP"))
    assert matching.score(Candidate("gestdown", "4", "en", ["WEB", "GRP"], matches={"series_tvdb_id"}, season=1, episode=2), episode, None) == 160 + 90 + 30 + 30 + 25 + 20


def test_opensubtitles_hash(tmp_path: Path) -> None:
    import struct

    file = tmp_path / "video.mkv"
    data = bytes((i * 7 + i // 256) % 256 for i in range(300 * 1024))
    file.write_bytes(data)
    expected = len(data)
    for chunk in (data[:65536], data[-65536:]):  # the size, plus the first and last 64 KiB as 64-bit numbers
        expected = (expected + sum(n for (n,) in struct.iter_unpack("<q", chunk))) & 0xFFFFFFFFFFFFFFFF
    assert matching.hash_opensubtitles(str(file)) == f"{expected:016x}"
    small = tmp_path / "small.mkv"
    small.write_bytes(b"x" * 1000)
    assert matching.hash_opensubtitles(str(small)) is None


# -- the sites ------------------------------------------------------------------------------------------------------


def zipped(name: str, text: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr(name, text)
        z.writestr("readme.txt", "hi")
    return buffer.getvalue()


@pytest.fixture
def sites() -> Any:
    calls: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        url = str(request.url)
        if request.url.host == "api.opensubtitles.com" and request.url.path.endswith("/login"):
            return httpx.Response(200, json={"token": "tok", "base_url": "vip-api.opensubtitles.com"})
        if request.url.path.endswith("/api/v1/subtitles") and request.url.host == "api.opensubtitles.com":
            return httpx.Response(200, json={"data": [{"attributes": {"language": "en", "hearing_impaired": False, "foreign_parts_only": False, "release": "Alien.1979.1080p.BluRay.x264-AMIABLE", "download_count": 900, "moviehash_match": False, "url": "https://os/1", "files": [{"file_id": 77, "file_name": "x.srt"}], "feature_details": {"imdb_id": 78748, "year": 1979}}}]})
        if request.url.host == "vip-api.opensubtitles.com" and request.url.path.endswith("/download"):
            assert request.headers["authorization"] == "Bearer tok"
            return httpx.Response(200, json={"link": "https://dl.opensubtitles.org/file/77"})
        if request.url.host == "dl.opensubtitles.org":
            return httpx.Response(200, content=SRT.encode())
        if request.url.host == "api.subdl.com":
            assert request.url.params["imdb_id"] == "tt0078748" and request.url.params["languages"] == "EN"
            return httpx.Response(200, json={"status": True, "subtitles": [{"language": "EN", "url": "/subtitle/1-2.zip", "releases": ["Alien.1979.720p.BluRay"], "hi": True, "name": "Alien"}]})
        if request.url.host == "dl.subdl.com":
            return httpx.Response(200, content=zipped("Alien.srt", SRT))
        if url.startswith("https://api.gestdown.info/shows/external/tvdb/81189"):
            return httpx.Response(200, json={"shows": [{"id": "abc", "name": "Breaking Bad", "tvDbId": 81189}]})
        if url.startswith("https://api.gestdown.info/subtitles/get/abc/1/2/English"):
            return httpx.Response(200, json={"matchingSubtitles": [{"subtitleId": "s1", "version": "DIMENSION, LOL", "completed": True, "hearingImpaired": False, "downloadUri": "/subtitles/download/s1", "downloadCount": 5}]})
        if url.startswith("https://api.gestdown.info/subtitles/download/s1"):
            return httpx.Response(200, content=SRT.encode())
        if url.startswith("https://yifysubtitles.ch/movie-imdb/tt0078748"):
            html = '<table class="other-subs"><tbody><tr><td>7</td><td>English</td><td><a href="/subtitles/alien-english-1">subtitle Alien.1979.1080p.BluRay.x264-YIFY</a></td><td><span class="hi-subtitle"></span></td><td>someone</td></tr><tr><td>2</td><td>Klingon</td><td><a href="/x">subtitle x</a></td><td></td><td>z</td></tr></tbody></table>'
            return httpx.Response(200, text=html)
        if url.startswith("https://yifysubtitles.ch/subtitles/alien-english-1"):
            return httpx.Response(200, text='<a class="download-subtitle" href="/subtitle/alien-english-1.zip">Download</a>')
        if url.startswith("https://yifysubtitles.ch/subtitle/alien-english-1.zip"):
            return httpx.Response(200, content=zipped("Alien.1979.srt", SRT))
        return httpx.Response(404)

    providers.transport = httpx.MockTransport(handler)
    providers._os_tokens.clear()
    yield calls
    providers.transport = None


def test_opensubtitles(sites: list[httpx.Request]) -> None:
    site = providers.OpenSubtitlesCom("me", "secret", "key", use_hash=False)
    [found] = asyncio.run(site.search(video(), ["en"]))
    assert (found.key, found.language, found.matches, found.downloads) == ("77", "en", {"imdb_id"}, 900)
    search = next(r for r in sites if r.url.path.endswith("/subtitles"))
    assert search.headers["api-key"] == "key" and search.url.params["imdb_id"] == "78748" and search.url.params["languages"] == "en"
    assert asyncio.run(site.download(found, video())) == (SRT.encode(), ".srt")


def test_subdl(sites: list[httpx.Request]) -> None:
    site = providers.SubDL("key")
    [found] = asyncio.run(site.search(video(), ["en"]))
    assert found.hearing_impaired and found.matches == {"imdb_id"}
    content, extension = asyncio.run(site.download(found, video()))  # type: ignore[misc]
    assert content == SRT.encode() and extension == ".srt"


def test_gestdown(sites: list[httpx.Request]) -> None:
    episode = video(kind="episode", series_tvdb_id=81189, season=1, episode=2)
    [found] = asyncio.run(providers.Gestdown().search(episode, ["en"]))
    assert found.releases == ["DIMENSION", "LOL"] and found.matches == {"series_tvdb_id"}
    assert asyncio.run(providers.Gestdown().download(found, episode)) == (SRT.encode(), ".srt")


def test_yify(sites: list[httpx.Request]) -> None:
    [found] = asyncio.run(providers.Yify().search(video(), ["en"]))
    assert found.hearing_impaired and found.releases == ["Alien.1979.1080p.BluRay.x264-YIFY"]
    assert asyncio.run(providers.Yify().download(found, video()))[0] == SRT.encode()  # type: ignore[index]


def test_a_season_pack_gives_the_episodes_own_file() -> None:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        z.writestr("Show.S01E01.srt", "one")
        z.writestr("Show.S01E02.srt", "two")
        z.writestr("Show.S01E10.srt", "ten ten ten")
    content, _ = providers.extract(buffer.getvalue(), video(kind="episode", season=1, episode=1))  # type: ignore[misc]
    assert content == b"one"


def test_limits_pause_a_site() -> None:
    providers.transport = httpx.MockTransport(lambda r: httpx.Response(429, headers={"retry-after": "120"}))
    try:
        with pytest.raises(providers.ProviderUnavailable) as raised:
            asyncio.run(providers.SubDL("key").search(video(), ["en"]))
        assert raised.value.seconds == 120
    finally:
        providers.transport = None


def test_a_refused_key_says_what_the_site_said() -> None:
    providers.transport = httpx.MockTransport(lambda r: httpx.Response(403, json={"message": "You cannot consume this service", "request_id": "x"}))
    try:
        with pytest.raises(providers.ProviderUnavailable) as raised:
            asyncio.run(providers.OpenSubtitlesCom("me", "secret", "key", use_hash=False).search(video(), ["en"]))
        assert str(raised.value) == "OpenSubtitles.com rejected the account or key (HTTP 403: You cannot consume this service)"
    finally:
        providers.transport = None


def test_a_sign_in_token_isnt_taken_as_the_api_key(admin_client: TestClient) -> None:
    token = "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiJtZSJ9.c2lnbmF0dXJl"
    response = admin_client.put("/api/v1/settings/subtitles", json={"opensubtitles_api_key": token})
    assert response.status_code == 422 and "sign-in token, not an API key" in response.text
    assert admin_client.put("/api/v1/settings/subtitles", json={"opensubtitles_api_key": "a" * 32}).status_code == 200
    with session_scope() as db:  # one already stored doesn't stop the rest of the section being saved
        app_settings.save(db, SubtitleSettings(opensubtitles_api_key=token))
    assert admin_client.put("/api/v1/settings/subtitles", json={"minimum_score_movie": 75}).status_code == 200


# -- the service ----------------------------------------------------------------------------------------------------


class FakeSite(providers.Provider):
    name = "fake"
    label = "Fake"

    def __init__(self, results: list[Candidate], content: bytes = SRT.encode()) -> None:
        self.results, self.content, self.searches = results, content, 0

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        self.searches += 1
        return [c for c in self.results if c.language in languages]

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        return self.content, ".srt"


@pytest.fixture
def movie(client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Any:
    folder = tmp_path / "Alien (1979)"
    folder.mkdir()
    (folder / "Alien.1979.1080p.BluRay.x264-AMIABLE.mkv").write_bytes(b"video")
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=348, imdb_id="tt0078748", title="Alien", year=1979, status="released", original_language="en")
        db.add(meta)
        db.flush()
        row = MovieRow(movie_metadata_id=meta.id, path=str(folder), root_folder_path=str(tmp_path), monitored=True, quality_profile_id=None)
        db.add(row)
        db.flush()
        file = MovieFileRow(movie_id=row.id, relative_path="Alien.1979.1080p.BluRay.x264-AMIABLE.mkv", size=5, quality={}, scene_name="Alien.1979.1080p.BluRay.x264-AMIABLE")
        db.add(file)
        db.flush()
        row.movie_file_id = file.id
        ids = (row.id, file.id)
    site = FakeSite(
        [
            Candidate("fake", "a", "en", ["Alien.1979.1080p.BluRay.x264-AMIABLE"], matches={"imdb_id"}),
            Candidate("fake", "b", "en", ["Alien.1979.720p.WEB"], matches={"imdb_id"}),
            Candidate("fake", "c", "fr", ["Alien.1979.1080p.BluRay.x264-AMIABLE"], matches={"imdb_id"}, hearing_impaired=True),
        ]
    )
    monkeypatch.setattr(service, "providers", lambda cfg: [site])
    service._paused.clear()
    with session_scope() as db:
        app_settings.save(db, SubtitleSettings(languages=["en", "fr"]))
    return {"movie_id": ids[0], "file_id": ids[1], "folder": folder, "site": site}


def test_asking_saves_the_best_of_each_language(movie: dict[str, Any]) -> None:
    message = asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True}))
    assert message == "Saved 2 subtitles for 1 file"
    folder: Path = movie["folder"]
    assert sorted(p.name for p in folder.iterdir()) == ["Alien.1979.1080p.BluRay.x264-AMIABLE.en.srt", "Alien.1979.1080p.BluRay.x264-AMIABLE.fr.hi.srt", "Alien.1979.1080p.BluRay.x264-AMIABLE.mkv"]
    with session_scope() as db:
        rows = {r.relative_path: r for r in db.query(SubtitleFileRow)}
        assert rows["Alien.1979.1080p.BluRay.x264-AMIABLE.fr.hi.srt"].language_tags == ["hi"]
        # the French one is for the hearing impaired, which "avoid" doesn't prefer: one point less
        assert {r.language: r.result for r in db.query(SubtitleSearchRow)} == {"en": "fake 82.7%", "fr": "fake 82.1%"}
    # it has them now: nothing more to look for
    assert asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True})) == "No subtitles good enough were found"
    assert movie["site"].searches == 1


def test_by_themselves_only_foreign_titles(movie: dict[str, Any]) -> None:
    with session_scope() as db:
        app_settings.save(db, SubtitleSettings(languages=["en"], movies="foreign"))
    asyncio.run(service.run({"movie_ids": [movie["movie_id"]]}))  # after an import: an English film, nothing
    assert movie["site"].searches == 0
    with session_scope() as db:
        db.query(MovieMetadataRow).update({"original_language": "fr"})
    asyncio.run(service.run({"movie_ids": [movie["movie_id"]]}))
    assert (movie["folder"] / "Alien.1979.1080p.BluRay.x264-AMIABLE.en.srt").exists()


def test_the_minimum_score_and_hearing_impaired(movie: dict[str, Any]) -> None:
    with session_scope() as db:
        app_settings.save(db, SubtitleSettings(languages=["fr"], hearing_impaired="never"))
    asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True}))
    assert not list(movie["folder"].glob("*.srt"))
    with session_scope() as db:
        app_settings.save(db, SubtitleSettings(languages=["en"], minimum_score_movie=90))
    asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True}))
    assert not list(movie["folder"].glob("*.srt"))
    with session_scope() as db:
        assert db.query(SubtitleSearchRow).filter_by(language="en").one().result == "Best match 82.7%"


def test_a_subtitle_track_in_the_file_counts(movie: dict[str, Any]) -> None:
    from mastarr.mediafiles.mediainfo import MediaInfoModel

    with session_scope() as db:
        db.get(MovieFileRow, movie["file_id"]).media_info = MediaInfoModel(subtitles=["eng"]).to_dict()
    asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True}))
    assert [p.name for p in movie["folder"].glob("*.srt")] == ["Alien.1979.1080p.BluRay.x264-AMIABLE.fr.hi.srt"]


def test_text_is_saved_as_utf8() -> None:
    western = "1\n00:00:01,000 --> 00:00:02,000\nCafé\n".encode("cp1252")
    assert service.to_utf8(western, "fr") == "1\r\n00:00:01,000 --> 00:00:02,000\r\nCafé\r\n".encode()
    greek = "1\n00:00:01,000 --> 00:00:02,000\nΓειά\n".encode("cp1253")
    assert "Γειά" in service.to_utf8(greek, "el").decode()  # type: ignore[union-attr]
    assert service.to_utf8(b"<html>not a subtitle</html>", "en") is None


def test_the_schedule_waits_longer_after_each_miss(movie: dict[str, Any]) -> None:
    with session_scope() as db:
        app_settings.save(db, SubtitleSettings(languages=["de"], movies="all"))
        assert [r.file_id for r in service.wanted_files(db)] == [movie["file_id"]]
        db.add(SubtitleSearchRow(kind="movie", file_id=movie["file_id"], language="de", searches=3, last_search=utcnow() - timedelta(days=3)))
        db.flush()
        assert service.wanted_files(db) == []  # 3 misses: 4 days' wait
        db.query(SubtitleSearchRow).update({"last_search": utcnow() - timedelta(days=5)})
        assert len(service.wanted_files(db)) == 1


def test_the_api(movie: dict[str, Any], admin_client: TestClient) -> None:
    status = admin_client.get(f"/api/v1/subtitles/movie/{movie['file_id']}").json()
    assert status["wanted"] == ["en", "fr"] and status["external"] == []
    found = admin_client.post(f"/api/v1/subtitles/movie/{movie['file_id']}/search").json()
    assert [r["id"] for r in found["results"]] == ["fake:a", "fake:c", "fake:b"] and found["minimum"] == 70
    r = admin_client.post("/api/v1/subtitles/download", json={"id": "fake:b"})  # a weaker one, chosen by hand
    assert r.status_code == 200 and r.json()["path"].endswith(".en.srt")
    status = admin_client.get(f"/api/v1/subtitles/movie/{movie['file_id']}").json()
    assert status["wanted"] == ["fr"] and [s["language"] for s in status["external"]] == ["en"]
    movie_resource = admin_client.get(f"/api/v1/movie/{movie['movie_id']}").json()
    assert movie_resource["movie_file"]["subtitle_languages"] == ["en"]
    assert admin_client.delete(f"/api/v1/subtitles/file/{status['external'][0]['id']}").status_code == 204
    assert not (movie["folder"] / "Alien.1979.1080p.BluRay.x264-AMIABLE.en.srt").exists()
    languages = admin_client.get("/api/v1/subtitles/languages").json()
    assert {"code": "en", "name": "English"} in languages and len(languages) == 184
    assert json.dumps(admin_client.get("/api/v1/subtitles/providers").json())


@pytest.mark.parametrize(
    ("name", "code"),
    [("Movie.en.srt", "en"), ("Movie.en.hi.srt", "en"), ("Movie.fr.sdh.srt", "fr"), ("Movie.hi.srt", "hi"), ("Movie.1080p.eng.forced.srt", "en"), ("Movie.srt", None)],
)
def test_the_language_in_a_subtitles_name(name: str, code: str | None) -> None:
    assert service._code_from_name(name) == code


def test_a_site_that_cant_be_reached_is_paused(movie: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> None:
    class Down(FakeSite):
        async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
            raise httpx.ConnectError("no route")

    down = Down([])
    monkeypatch.setattr(service, "providers", lambda cfg: [down])
    said = asyncio.run(service.run({"movie_ids": [movie["movie_id"]], "user_invoked": True}))
    with session_scope() as db:
        [status] = service.provider_status(service.config(db))
    assert status["paused"] and "can't be reached" in status["reason"] and status["minutes"] == 15
    # the search says the site was paused, not that nothing was good enough
    assert said == "No subtitles saved. Fake is paused for 15 min: Fake can't be reached (ConnectError)"
