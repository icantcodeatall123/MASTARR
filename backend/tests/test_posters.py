"""Library > Posters (mastarr.posters, after Posterizarr): drawing, choosing artwork by source and language order, and
runs against fake TMDB and Plex servers (make, keep, upload once, skip label, your own image, reset, preview)."""

from __future__ import annotations

import io
import json
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.metadata import tmdb
from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow, PosterAssetRow, SeriesMetadataRow, SeriesRow
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.plex import server
from mastarr.posters import compose, service, sources
from mastarr.settings.sections import PosterStyle

from .plex.test_plex import configured, fakes, linked  # noqa: F401 - fixtures


def png(size: tuple[int, int], color: tuple[int, int, int] = (40, 90, 160)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


# -- drawing ------------------------------------------------------------------------------------------------------


def test_new_lines_at_symbols_and_labels() -> None:
    assert compose.break_lines("Mission: Impossible - Dead Reckoning", " - |:") == "Mission:\nImpossible\nDead Reckoning"
    assert compose.label_for("SEASON {season}", 3, None) == "SEASON 3"
    assert compose.label_for("SEASON {season}", 0, None) == "Specials"
    assert compose.label_for("SEASON {season} · EPISODE {episode}", 1, 4) == "SEASON 1 · EPISODE 4"


def test_text_is_fitted_into_its_box() -> None:
    big = compose.fit("Up", "Bebas Neue", 1500, 250, 100, 250, 0, 0)
    # as large as a line (ascent + descent) fits in the box's height
    assert big.lines == ["Up"] and big.complete and big.line_height <= 250 < compose._line_height(compose.fonts.load("Bebas Neue", big.size + 1))
    long = compose.fit("No Country for Old Men", "Bebas Neue", 1500, 250, 100, 250, 0, 0)
    assert 100 <= long.size < big.size and long.complete  # smaller, so it fits the width
    cut = compose.fit("word " * 80, "Bebas Neue", 400, 120, 100, 120, 0, 0)
    assert not cut.complete and cut.lines[-1].endswith("…")


def text_rows(image: Image.Image) -> tuple[int, int]:
    """The top and bottom of the white text on a black poster."""
    box = image.convert("L").point(lambda v: 255 if v > 128 else 0).getbbox()
    assert box is not None
    return box[1], box[3]


def test_long_titles_go_onto_two_lines() -> None:
    font = compose.fonts.load("Bebas Neue", 100)
    assert compose.two_lines("THE BITTER TEARS OF PETRA VON KANT", font) == ["THE BITTER TEARS", "OF PETRA VON KANT"]
    assert compose.two_lines("STAR WARS:\nTHE EMPIRE STRIKES BACK", font) == ["STAR WARS:", "THE EMPIRE STRIKES BACK"]  # its own break
    assert compose.two_lines("INCEPTION", font) is None
    art = compose.open_image(png((2000, 3000), (0, 0, 0)))
    plain = {"add_overlay": False, "add_border": False}
    one = compose.compose("poster", art, PosterStyle(**plain, two_lines=False), "The Bitter Tears of Petra von Kant")
    two = compose.compose("poster", art, PosterStyle(**plain), "The Bitter Tears of Petra von Kant")
    (top1, bottom1), (top2, bottom2) = text_rows(one), text_rows(two)
    assert bottom2 - top2 > 1.3 * (bottom1 - top1)  # bigger lines than squeezed into the one box
    assert abs(bottom2 - bottom1) < 40 and top2 < 3000 - 200 - 250  # the bottom stays put; the box grew upwards
    # a short title stays on one line at full size
    assert text_rows(compose.compose("poster", art, PosterStyle(**plain), "Heat")) == text_rows(compose.compose("poster", art, PosterStyle(**plain, two_lines=False), "Heat"))
    # labels never split: one line of text in the label's box
    label_only = PosterStyle(**plain, add_text=False, label_size=60)
    top, bottom = text_rows(compose.compose("season", art, label_only, "", "SEASON 1 · A VERY LONG LABEL INDEED FOR ONE SEASON"))
    assert bottom - top < 70


@pytest.mark.parametrize(("kind", "size"), [("poster", (2000, 3000)), ("season", (2000, 3000)), ("background", (3840, 2160)), ("titlecard", (3840, 2160))])
def test_compose_sizes_and_marker(kind: str, size: tuple[int, int]) -> None:
    style = {"poster": PosterStyle(), "season": PosterStyle(add_text=False, label_format="SEASON {season}"), "background": PosterStyle(add_border=False), "titlecard": PosterStyle(label_format="EPISODE {episode}")}[kind]
    art = compose.open_image(png((1000, 1500) if size[1] > size[0] else (1920, 1080)))
    data = compose.to_jpeg(compose.compose(kind, art, style, "Heat", "SEASON 1" if kind == "season" else ""))
    image = Image.open(io.BytesIO(data))
    assert image.size == size and image.mode == "RGB"
    assert compose.made_by_mastarr(data)
    assert not compose.made_by_mastarr(png((10, 10)))


def test_border_and_gradient_are_drawn() -> None:
    art = compose.open_image(png((2000, 3000), (200, 200, 200)))
    image = compose.compose("poster", art, PosterStyle(add_text=False, border_color="#FF0000", border_width=20, overlay_strength=100), "")
    assert image.getpixel((5, 1500)) == (255, 0, 0)  # the border
    top, bottom = image.getpixel((1000, 100)), image.getpixel((1000, 2970))
    assert top == (200, 200, 200) and sum(bottom) < 60  # clear at the top, dark at the bottom


def test_unreadable_images_raise_oserror() -> None:
    with pytest.raises(OSError):
        compose.open_image(b"not an image")


# -- choosing artwork ---------------------------------------------------------------------------------------------


def c(provider: str, lang: str, width: int = 2000, score: float = 0) -> sources.Candidate:
    return sources.Candidate(provider, f"https://img/{provider}/{lang}/{width}/{score}", "", lang, width, width * 3 // 2, score)


def test_best_follows_the_language_order_then_the_score() -> None:
    found = [c("tmdb", "en", score=9), c("tmdb", "xx", score=1), c("tmdb", "xx", score=5), c("tmdb", "xx", 600, score=99)]
    assert sources.best(found, ["xx", "en"], 1000) == found[2]  # textless first; the narrow one is passed over
    assert sources.best(found, ["en", "xx"], 1000) == found[0]
    assert sources.best([c("tmdb", "fr")], ["xx", "en"], 1000) is None
    plex = sources.Candidate("plex", "/library/metadata/1/thumb/2", "", "plex")
    assert sources.best([plex], ["xx", "en"], 1000) == plex
    assert sources.best([plex], ["xx"], 1000) is None  # Plex's own art is never textless
    assert sources.languages(" XX , en,") == ["xx", "en"]


# -- runs against fake servers -------------------------------------------------------------------------------------


class Artwork:
    """TMDB's image lists, the image CDN, and the poster side of the fake Plex server."""

    def __init__(self, plex: Any, tmdb_fake: Any) -> None:
        self.plex, self.tmdb = plex, tmdb_fake
        self.uploads: list[tuple[str, str, bytes]] = []
        self.selected: list[tuple[str, str, str]] = []
        self.showing: dict[tuple[str, str], str] = {}  # (rating key, poster | art): the choice Plex shows
        self.labels: dict[str, list[str]] = {}
        self.downloads: list[str] = []
        self.stubborn: set[str] = set()  # rating keys whose artwork Plex won't change
        self.bare: set[str] = set()  # rating keys Plex has no artwork of its own for

    def tmdb_handler(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/3")
        if path == "/movie/949/images":
            return httpx.Response(200, json={"posters": [{"file_path": "/heat-en.jpg", "iso_639_1": "en", "width": 2000, "height": 3000, "vote_average": 9}, {"file_path": "/heat-xx.jpg", "iso_639_1": None, "width": 2000, "height": 3000, "vote_average": 5}],
                                             "backdrops": [{"file_path": "/heat-bg.jpg", "iso_639_1": None, "width": 3840, "height": 2160}], "logos": []})  # fmt: skip
        if path == "/tv/1396/images":
            return httpx.Response(200, json={"posters": [{"file_path": "/bb-xx.jpg", "iso_639_1": None, "width": 2000, "height": 3000}], "backdrops": [], "logos": []})
        if path.startswith("/tv/1396/season/") and path.endswith("/images"):
            season = path.split("/")[4]
            return httpx.Response(200, json={"posters": [{"file_path": f"/bb-s{season}.jpg", "iso_639_1": None, "width": 2000, "height": 3000}]})
        return self.tmdb(request)

    def cdn(self, request: httpx.Request) -> httpx.Response:
        self.downloads.append(request.url.path)
        return httpx.Response(200, content=png((1000, 1500)), headers={"content-type": "image/png"})

    def plex_handler(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        parts = path.split("/")
        if len(parts) == 5 and parts[1:3] == ["library", "metadata"] and parts[4] in ("posters", "arts"):
            one = "poster" if parts[4] == "posters" else "art"
            if method == "POST":
                self.uploads.append((parts[3], parts[4], request.content))
                self.showing[(parts[3], one)] = f"upload://{parts[4]}/abc"
                return httpx.Response(200)
            # as Plex lists them: the upload first, its key a file URL with the upload:// key encoded in it
            upload = {"key": f"/library/metadata/{parts[3]}/file?url=upload%3A%2F%2F{parts[4]}%2Fabc", "ratingKey": f"upload://{parts[4]}/abc"}
            agent = {"key": f"https://image.tmdb.org/t/p/original/{parts[3]}.jpg", "ratingKey": f"metadata://{parts[4]}/agent", "provider": "tmdb"}
            showing = self.showing.get((parts[3], one), agent["ratingKey"])
            choices = [{**c, "selected": c["ratingKey"] == showing} for c in ((upload,) if parts[3] in self.bare else (upload, agent))]
            return httpx.Response(200, content=json.dumps({"MediaContainer": {"Metadata": choices}}), headers={"content-type": "application/json"})
        if len(parts) == 5 and parts[1:3] == ["library", "metadata"] and parts[4] in ("poster", "art") and method == "PUT":
            self.selected.append((parts[3], parts[4], request.url.params["url"]))
            if parts[3] not in self.stubborn:
                self.showing[(parts[3], parts[4])] = request.url.params["url"]
            return httpx.Response(200)
        if path == "/photo/:/transcode":
            size = (int(request.url.params["width"]), int(request.url.params["height"]))
            return httpx.Response(200, content=png(size, (90, 20, 20)), headers={"content-type": "image/png"})
        if path in ("/library/metadata/101", "/library/metadata/201"):
            key = parts[3]
            item = {"ratingKey": key, "title": "Heat" if key == "101" else "Breaking Bad", "thumb": f"/library/metadata/{key}/thumb/1", "art": f"/library/metadata/{key}/art/1", "Label": [{"tag": t} for t in self.labels.get(key, [])]}
            return httpx.Response(200, content=json.dumps({"MediaContainer": {"Metadata": [item]}}), headers={"content-type": "application/json"})
        if path == "/library/metadata/201/children":
            seasons = [{"ratingKey": f"30{s}", "index": s, "type": "season", "thumb": f"/library/metadata/30{s}/thumb/1"} for s in self.plex.seasons]
            return httpx.Response(200, content=json.dumps({"MediaContainer": {"Metadata": seasons}}), headers={"content-type": "application/json"})
        if "/thumb/" in path or "/art/" in path:
            return httpx.Response(200, content=png((1000, 1500), (90, 20, 20)), headers={"content-type": "image/png"})
        return self.plex(request)


@pytest.fixture
def art(configured: TestClient, fakes: Any, monkeypatch: pytest.MonkeyPatch) -> Artwork:  # noqa: F811
    _, pms = fakes
    artwork = Artwork(pms, tmdb.transport.handler)  # type: ignore[union-attr]
    monkeypatch.setattr(tmdb, "transport", httpx.MockTransport(artwork.tmdb_handler))
    monkeypatch.setattr(server, "transport", httpx.MockTransport(artwork.plex_handler))
    monkeypatch.setattr(sources, "transport", httpx.MockTransport(artwork.cdn))
    service.progress.__init__()  # type: ignore[misc]
    service._new.clear()
    return artwork


def library() -> tuple[int, int]:
    with session_scope() as db:
        meta = MovieMetadataRow(tmdb_id=949, title="Heat", year=1995, status="released", imdb_id="tt0113277")
        db.add(meta)
        db.flush()
        movie = MovieRow(movie_metadata_id=meta.id, path="/movies/Heat (1995)", root_folder_path="/movies", quality_profile_id=None)
        db.add(movie)
        db.flush()
        file = MovieFileRow(movie_id=movie.id, relative_path="Heat.mkv", size=1, quality={"quality": {"id": 7}}, date_added=datetime.now(UTC))
        db.add(file)
        db.flush()
        movie.movie_file_id = file.id
        smeta = SeriesMetadataRow(tmdb_id=1396, tvdb_id=81189, title="Breaking Bad", year=2008, status="ended")
        db.add(smeta)
        db.flush()
        series = SeriesRow(series_metadata_id=smeta.id, path="/tv/Breaking Bad", root_folder_path="/tv")
        db.add(series)
        db.add(MediaRow(media_type="movie", tmdb_id=949, status=MediaStatus.AVAILABLE, rating_key="101"))
        db.add(MediaRow(media_type="tv", tmdb_id=1396, status=MediaStatus.AVAILABLE, rating_key="201"))
        db.flush()
        return movie.id, series.id


def run(client: TestClient, body: dict[str, Any] | None = None, timeout: float = 20) -> dict[str, Any]:
    command = client.post("/api/v1/posters/run", json=body or {}).json()
    return wait(client, command["id"], timeout)


def wait(client: TestClient, command_id: int, timeout: float = 20) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while True:
        found = next((c for c in client.get("/api/v1/command").json() if c["id"] == command_id), None)
        if found and found["status"] in ("completed", "failed"):
            return found
        if time.monotonic() > deadline:
            raise AssertionError(f"Command still running: {found}")
        time.sleep(0.05)


def assets_dir() -> Path:
    return get_env().config_dir / "posters" / "assets"


def test_a_run_makes_textless_posters_and_uploads_them_once(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, series_id = library()
    done = run(configured)
    assert done["status"] == "completed", done
    poster = assets_dir() / "Movies" / "Heat (1995)" / "poster.jpg"
    image = Image.open(poster)
    assert image.size == (2000, 3000) and compose.made_by_mastarr(poster.read_bytes())
    assert "/t/p/original/heat-xx.jpg" in art.downloads  # textless before English
    assert (assets_dir() / "TV" / "Breaking Bad" / "Season01.jpg").is_file() and (assets_dir() / "TV" / "Breaking Bad" / "Season02.jpg").is_file()
    assert sorted((k, kind) for k, kind, _ in art.uploads) == [("101", "posters"), ("201", "posters"), ("301", "posters"), ("302", "posters")]

    titles = {(t["media_type"], t["id"]): t for t in configured.get("/api/v1/posters/titles").json()}
    heat = titles[("movie", movie_id)]
    assert heat["poster"]["source"] == "tmdb" and heat["poster"]["language"] == "xx" and heat["poster"]["in_plex"] and not heat["poster"]["fallback"]
    assert titles[("tv", series_id)]["seasons"] == 2
    image_url = f"/api/v1/posters/image/{heat['poster']['id']}"
    assert configured.get(image_url).headers["content-type"] == "image/jpeg"

    # a second run keeps what's made and uploads nothing again
    art.uploads.clear()
    again = run(configured)
    assert again["status"] == "completed" and art.uploads == []
    assert "4 kept" in again["message"]


def test_skip_label_and_plex_fallback(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, _ = library()
    art.labels["101"] = ["skip_mastarr"]
    run(configured, {"titles": [["movie", movie_id]]})
    assert art.uploads == []
    art.labels.clear()
    # no TMDB art in the chosen languages: Plex's own artwork (the next source) is used and marked a fallback
    assert configured.put("/api/v1/settings/posters", json={"languages": "de"}).status_code == 200
    run(configured, {"titles": [["movie", movie_id]]})
    with session_scope() as db:
        row = db.query(PosterAssetRow).filter_by(media_type="movie", title_id=movie_id, kind="poster").one()
        assert (row.source, row.fallback) == ("plex", True)


def test_your_own_image_is_kept_by_later_runs(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, _ = library()
    r = configured.post(f"/api/v1/posters/title/movie/{movie_id}/upload?kind=poster&styled=false", content=png((800, 1200), (10, 200, 10)))
    assert r.status_code == 200, r.text
    assert r.json()["custom"] and r.json()["source"] == "upload" and r.json()["in_plex"]
    stored = (assets_dir() / "Movies" / "Heat (1995)" / "poster.jpg").read_bytes()
    assert Image.open(io.BytesIO(stored)).getpixel((1000, 1500))[1] > 150  # used as it is: green, no gradient
    art.uploads.clear()
    run(configured, {"titles": [["movie", movie_id]], "kinds": ["poster"]})
    assert art.uploads == [] and (assets_dir() / "Movies" / "Heat (1995)" / "poster.jpg").read_bytes() == stored
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/upload", content=b"nope").status_code == 400
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/art", json={"url": "file:///etc/passwd"}).status_code == 400


def test_candidates_reset_and_preview(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, _ = library()
    found = configured.get(f"/api/v1/posters/title/movie/{movie_id}/candidates?kind=poster").json()
    assert [x["language"] for x in found] == ["xx", "en"]  # the language order, textless first
    assert found[0]["preview"].startswith("/api/v1/imageproxy/tmdb/t/p/w342/")
    chosen = configured.post(f"/api/v1/posters/title/movie/{movie_id}/art", json={"kind": "poster", "url": found[1]["url"]}).json()
    assert chosen["custom"] and chosen["source"] == "url"

    command = configured.post("/api/v1/posters/reset", json={"titles": [["movie", movie_id]]}).json()
    assert wait(configured, command["id"])["status"] == "completed"
    assert ("101", "poster", "metadata://posters/agent") in art.selected  # Plex's own, not the upload
    with session_scope() as db:
        assert db.query(PosterAssetRow).filter_by(title_id=movie_id, kind="poster").one().uploaded_at is None

    r = configured.post("/api/v1/posters/preview", json={"kind": "poster", "style": PosterStyle(border_color="#00FF00").model_dump(), "media_type": "movie", "title_id": movie_id})
    assert r.status_code == 200 and r.headers["content-type"] == "image/jpeg"
    assert max(Image.open(io.BytesIO(r.content)).size) <= 640
    pattern = configured.post("/api/v1/posters/preview", json={"kind": "titlecard", "style": PosterStyle().model_dump()})
    assert Image.open(io.BytesIO(pattern.content)).size[0] > Image.open(io.BytesIO(pattern.content)).size[1]


def test_plex_own_artwork_goes_back_everywhere_and_stays(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, series_id = library()
    run(configured)
    assert art.showing[("101", "poster")].startswith("upload://") and art.showing[("301", "poster")].startswith("upload://")

    command = configured.post("/api/v1/posters/reset", json={}).json()
    done = wait(configured, command["id"])
    assert done["status"] == "completed", done
    # the poster, and the season posters Mastarr uploaded, all back on the agent's: never the upload again
    for key in ("101", "201", "301", "302"):
        assert art.showing[(key, "poster")] == "metadata://posters/agent", key
    assert all(not url.startswith("upload://") for _, _, url in art.selected)
    with session_scope() as db:
        rows = db.query(PosterAssetRow).filter(PosterAssetRow.file_hash != "").all()
        assert rows and all(r.plex_own and r.uploaded_at is None for r in rows)
    titles = {(t["media_type"], t["id"]): t for t in configured.get("/api/v1/posters/titles").json()}
    assert titles[("movie", movie_id)]["poster"]["plex_own"]

    # later runs leave Plex's own artwork alone, and a second reset has nothing to change
    art.uploads.clear()
    again = run(configured)
    assert again["status"] == "completed" and art.uploads == [], again
    art.selected.clear()
    wait(configured, configured.post("/api/v1/posters/reset", json={}).json()["id"])
    assert art.selected == []

    # starting a title over makes it Mastarr's again
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/remake", json={}).status_code == 200
    assert art.showing[("101", "poster")].startswith("upload://")
    with session_scope() as db:
        assert not db.query(PosterAssetRow).filter_by(title_id=movie_id, media_type="movie", kind="poster").one().plex_own


def test_import_a_folder_of_ready_made_images(art: Artwork, configured: TestClient, tmp_path: Path) -> None:  # noqa: F811
    movie_id, series_id = library()
    green = png((1000, 1500), (10, 200, 10))
    files = {
        "Movies/Heat (1995) {tmdb-949}/poster.jpg": green,  # Kometa's folders
        "Movies/Heat (1995)_background.png": png((3840, 2160)),  # Kometa's flat names
        "TV/Breaking Bad/Season01.jpg": green,
        "Breaking Bad (2008) - Season 2.jpg": green,  # a ThePosterDB set
        "Not In The Library (2001).jpg": green,
        "notes.txt": b"hello",
    }
    for name, data in files.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    command = configured.post("/api/v1/posters/import", json={"path": str(tmp_path)}).json()
    done = wait(configured, command["id"])
    assert done["status"] == "completed" and done["message"].startswith("4 imported, 4 uploaded, 1 not matched"), done
    assert sorted((k, kind) for k, kind, _ in art.uploads) == [("101", "arts"), ("101", "posters"), ("301", "posters"), ("302", "posters")]
    with session_scope() as db:
        rows = {(r.media_type, r.kind, r.season_number): r for r in db.query(PosterAssetRow)}
    assert {k[:2] for k in rows} == {("movie", "poster"), ("movie", "background"), ("tv", "season")}
    assert all(r.custom and r.source == "folder" for r in rows.values())
    stored = (assets_dir() / "Movies" / "Heat (1995)" / "poster.jpg").read_bytes()
    assert Image.open(io.BytesIO(stored)).getpixel((1000, 1500))[1] > 150  # as it is: no style added

    # imported images are kept by later runs
    art.uploads.clear()
    run(configured)
    assert not any(k in ("101", "301", "302") for k, _, _ in art.uploads)
    assert configured.post("/api/v1/posters/import", json={"path": str(tmp_path / "nope")}).status_code == 400


def test_image_names_from_kometa_plex_and_theposterdb(tmp_path: Path) -> None:
    names = (
        "Movies/Heat (1995)/poster.jpg", "Movies/Heat (1995)/fanart.jpg", "TV/Show/season-specials-poster.jpg",
        "TV/Show/Season 3.jpg", "TV/Show/S02E05.jpg", "Show (2010)_S01E02.jpg", "Show (2010) - Specials.jpg", "Show (2010) - Backdrop.jpg",
    )  # fmt: skip
    for name in names:
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(b"x")
    found = {(f.key, f.kind, f.season, f.episode, f.hint) for f in service.scan_folder(tmp_path)}
    assert found == {
        ("Heat (1995)", "poster", None, None, "movie"),
        ("Heat (1995)", "background", None, None, "movie"),
        ("Show", "season", 0, None, "tv"),
        ("Show", "season", 3, None, "tv"),
        ("Show", "titlecard", 2, 5, "tv"),
        ("Show (2010)", "titlecard", 1, 2, None),
        ("Show (2010)", "season", 0, None, None),
        ("Show (2010)", "background", None, None, None),
    }
    heat = service.Title("movie", 1, "Heat", 1995, "Heat (1995)", 949, None, "tt0113277", "101")
    remake = service.Title("movie", 2, "Heat", 2026, "Heat (2026)", 5, None, None, None)
    index = service.TitleIndex([heat, remake])
    assert index.find("Heat (1995)", "poster", None) is heat
    assert index.find("Whatever {imdb-tt0113277}", "poster", None) is heat
    assert index.find("Heat", "poster", None) is None  # two titles called Heat: not a guess
    assert index.find("Heat (1995)", "season", None) is None  # a season poster is for a series


def test_new_titles_wait_for_plex(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    import asyncio

    movie_id, series_id = library()
    service.note_new("movie", movie_id)
    asyncio.run(service.new_titles())
    assert not service._new and art.uploads == []  # nothing made for the library yet: new titles wait for that

    run(configured, {"titles": [["tv", series_id]], "kinds": ["poster"]})
    art.uploads.clear()
    service.note_new("movie", movie_id)
    service.note_new("movie", 9999)  # not in Plex (or the library) yet: it waits
    asyncio.run(service.new_titles())
    assert ("movie", 9999) in service._new and ("movie", movie_id) not in service._new
    deadline = time.monotonic() + 20
    while not art.uploads and time.monotonic() < deadline:
        time.sleep(0.05)
    assert art.uploads and art.uploads[0][0] == "101"


def test_titles_that_left_the_library_lose_their_images(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, _ = library()
    run(configured, {"titles": [["movie", movie_id]]})
    poster = assets_dir() / "Movies" / "Heat (1995)" / "poster.jpg"
    assert poster.is_file()
    with session_scope() as db:
        movie = db.get(MovieRow, movie_id)
        db.query(MovieFileRow).filter_by(movie_id=movie_id).delete()
        db.delete(movie)
    with session_scope() as db:
        assert service.cleanup(db) >= 1
    assert not poster.exists() and not poster.parent.exists()


def test_fonts_and_overlays(configured: TestClient) -> None:  # noqa: F811
    assert isinstance(configured.get("/api/v1/posters/fonts").json(), list)
    assert configured.post("/api/v1/posters/fonts?name=evil.exe", content=b"MZ").status_code == 400
    assert configured.post("/api/v1/posters/overlays?name=frame.png", content=png((2000, 3000))).json() == {"name": "frame.png"}
    assert configured.get("/api/v1/posters/overlays").json() == ["frame.png"]
    assert configured.post("/api/v1/posters/overlays?name=frame.png", content=b"nope").status_code == 400


def test_plex_own_for_one_title_says_whether_it_took(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, series_id = library()
    run(configured)

    def poster() -> dict[str, Any]:
        return next(a for a in configured.get(f"/api/v1/posters/title/movie/{movie_id}").json() if a["kind"] == "poster")

    # Plex goes on showing the upload: an error, and the poster isn't marked as Plex's own
    art.stubborn.add("101")
    r = configured.post(f"/api/v1/posters/title/movie/{movie_id}/plex")
    assert r.status_code == 502 and "uploaded image" in r.json()["detail"]
    assert not poster()["plex_own"] and poster()["in_plex"]

    # nothing of Plex's own to go back to: said so, not marked either
    art.stubborn.clear()
    art.bare.add("101")
    r = configured.post(f"/api/v1/posters/title/movie/{movie_id}/plex")
    assert r.status_code == 502 and "no poster of its own" in r.json()["detail"]
    assert not poster()["plex_own"]

    art.bare.clear()
    r = configured.post(f"/api/v1/posters/title/movie/{movie_id}/plex")
    assert r.status_code == 200 and r.json()["message"] == "1 image back to Plex's own", r.json()
    assert art.showing[("101", "poster")] == "metadata://posters/agent" and poster()["plex_own"]
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/plex").json()["message"] == "Plex already shows its own artwork"
    # what Plex shows now, for the dialog and the grid
    shown = configured.get(f"/api/v1/posters/plex/{poster()['id']}?w=200")
    assert shown.status_code == 200 and Image.open(io.BytesIO(shown.content)).size == (200, 300)

    # a series: its poster and the season posters Mastarr uploaded
    r = configured.post(f"/api/v1/posters/title/tv/{series_id}/plex")
    assert r.json()["message"] == "3 images back to Plex's own"
    assert configured.post("/api/v1/posters/title/movie/999/plex").status_code == 404


def test_grids_get_small_copies(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, _ = library()
    run(configured)
    asset = configured.get(f"/api/v1/posters/title/movie/{movie_id}").json()[0]
    full = configured.get(f"/api/v1/posters/image/{asset['id']}?v={asset['version']}")
    small = configured.get(f"/api/v1/posters/image/{asset['id']}?w=300&v={asset['version']}")
    assert Image.open(io.BytesIO(full.content)).size == (2000, 3000)
    assert Image.open(io.BytesIO(small.content)).size == (400, 600) and len(small.content) < len(full.content) / 5
    assert len(list((get_env().config_dir / "cache" / "posters").glob(f"{asset['id']}-*-400.jpg"))) == 1


def test_movies_and_tv_pages_show_the_posters_and_can_leave_the_title_out(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    movie_id, series_id = library()
    assert configured.get("/api/v1/movie").json()[0]["poster_art"] is None  # nothing made yet: TMDB's poster
    run(configured)
    movie = configured.get("/api/v1/movie").json()[0]
    assert movie["poster_art"]["id"] and movie["poster_art"]["hide_title"] is False
    assert configured.get(f"/api/v1/series/{series_id}").json()["poster_art"]["id"]

    assert configured.put("/api/v1/settings/posters", json={"hide_titles": True}).status_code == 200
    assert configured.get(f"/api/v1/movie/{movie_id}").json()["poster_art"]["hide_title"] is True
    # a poster drawn without the title keeps the title under it
    assert configured.put("/api/v1/settings/posters", json={"poster_style": PosterStyle(add_text=False).model_dump()}).status_code == 200
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/remake", json={}).status_code == 200
    assert configured.get(f"/api/v1/movie/{movie_id}").json()["poster_art"]["hide_title"] is False
    # Plex's own artwork: TMDB's poster again
    assert configured.post(f"/api/v1/posters/title/movie/{movie_id}/plex").status_code == 200
    assert configured.get(f"/api/v1/movie/{movie_id}").json()["poster_art"] is None
    assert configured.put("/api/v1/settings/posters", json={"in_library": False}).status_code == 200
    assert configured.get("/api/v1/series").json()[0]["poster_art"] is None


def test_poster_mode_off_makes_nothing_by_itself_and_shows_the_usual_posters(art: Artwork, configured: TestClient) -> None:  # noqa: F811
    import asyncio

    from mastarr.commands import commands

    movie_id, series_id = library()
    run(configured, {"titles": [["tv", series_id]], "kinds": ["poster"]})
    assert configured.get(f"/api/v1/series/{series_id}").json()["poster_art"]["id"]
    assert configured.get("/api/v1/posters").json()["enabled"] is True

    assert configured.put("/api/v1/settings/posters", json={"enabled": False}).status_code == 200
    assert configured.get("/api/v1/posters").json()["enabled"] is False
    assert configured.get(f"/api/v1/series/{series_id}").json()["poster_art"] is None
    assert configured.post("/api/v1/posters/run", json={}).status_code == 409
    pushed: list[str] = []
    real_push = commands.push
    commands.push = lambda name, *a, **k: pushed.append(name) or real_push(name, *a, **k)  # type: ignore[method-assign]
    try:
        asyncio.run(service.scheduled())
        service.note_new("movie", movie_id)
        asyncio.run(service.new_titles())
    finally:
        commands.push = real_push  # type: ignore[method-assign]
    assert pushed == [] and not service._new

    assert configured.put("/api/v1/settings/posters", json={"enabled": True}).status_code == 200
    assert configured.get(f"/api/v1/series/{series_id}").json()["poster_art"]["id"]
    titles = configured.get("/api/v1/posters/titles").json()
    assert all(t["sort_title"] for t in titles)
