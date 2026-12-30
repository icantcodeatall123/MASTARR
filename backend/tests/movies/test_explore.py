"""Explore: Six Degrees (six_degrees, cast_search) and the Watch Now roulette."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from mastarr import explore, watchnow
from mastarr.db import session_scope
from mastarr.models import MovieFileRow, MovieMetadataRow, MovieRow

from .conftest import metadata, profile_id

PEOPLE = {1: "Al Pacino", 2: "Robert De Niro", 3: "Val Kilmer", 4: "Tom Cruise", 5: "Meryl Streep", 6: "Hermit"}


def film(root: Path, tmdb_id: int, title: str, year: int, cast: list[int], genres: list[str], country: str, added: datetime, runtime: int = 120) -> int:
    meta_id = metadata(tmdb_id=tmdb_id, title=title, year=year, runtime=runtime)
    with session_scope() as s:
        meta = s.get(MovieMetadataRow, meta_id)
        meta.top_cast = [{"id": p, "name": PEOPLE[p], "profile_path": None} for p in cast]
        meta.genres, meta.origin_countries = genres, [country]
        movie = MovieRow(movie_metadata_id=meta_id, path=str(root / title), root_folder_path=str(root), quality_profile_id=profile_id(), added=added, monitored=True)
        s.add(movie)
        s.flush()
        row = MovieFileRow(movie_id=movie.id, relative_path=f"{title}.mkv", size=1, date_added=added, quality={}, languages=[])
        s.add(row)
        s.flush()
        movie.movie_file_id = row.id
        return movie.id


def library(root: Path) -> None:
    film(root, 949, "Heat", 1995, [1, 2, 3], ["Crime", "Action"], "US", datetime(2025, 1, 5, tzinfo=UTC))
    film(root, 954, "Top Gun", 1986, [4, 3], ["Action"], "US", datetime(2025, 3, 5, tzinfo=UTC), runtime=110)
    film(root, 11, "Lions for Lambs", 2007, [4, 5], ["Drama"], "US", datetime(2025, 6, 5, tzinfo=UTC), runtime=92)
    film(root, 12, "Alone", 1960, [6], ["Drama"], "FR", datetime(2025, 6, 6, tzinfo=UTC))


def test_six_degrees(library_root: Path) -> None:
    library(library_root)
    with session_scope() as s:
        found = explore.six_degrees(s, 1, 5)
    assert found["degrees"] == 3
    assert [x.get("name") or x.get("title") for x in found["path"]] == ["Al Pacino", "Heat", "Val Kilmer", "Top Gun", "Tom Cruise", "Lions for Lambs", "Meryl Streep"]
    with session_scope() as s:
        assert explore.six_degrees(s, 1, 6)["reason"] == "no_link"
        assert explore.six_degrees(s, 1, 99)["reason"] == "not_in_library"
        assert explore.six_degrees(s, 2, 2)["degrees"] == 0
        search = explore.cast_search(s, "kil")
    assert [p["name"] for p in search["people"]] == ["Val Kilmer"] and search["people"][0]["films"] == 2


def test_roulette(library_root: Path, db: None) -> None:
    library(library_root)
    with session_scope() as s:
        spin = watchnow.roulette(s, None, "Drama", 100, unwatched=True)
    assert spin["pool"] == 1 and [m["title"] for m in spin["slots"]] == ["Lions for Lambs"] and spin["winner"] == 0
    assert "Crime" in spin["genres"]
    with session_scope() as s:
        spin = watchnow.roulette(s, None, None, None, unwatched=False)
    assert spin["pool"] == 4 and 0 <= spin["winner"] < 4
    with session_scope() as s:
        assert watchnow.roulette(s, None, "Western", None, unwatched=True) == {"genres": spin["genres"], "pool": 0, "slots": [], "winner": None}
