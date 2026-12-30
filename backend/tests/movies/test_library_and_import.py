"""Library basics and importing: add movie (path, validation), root folders (unmapped folders), ParsingService.Map
(Radarr ParserTests/ParsingServiceTests/MapFixture), importing a download (hardlink, rename, subtitles, history),
upgrades and disk scans."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from mastarr import settings
from mastarr.core import disk
from mastarr.db import session_scope
from mastarr.decisions.core import SearchCriteria
from mastarr.mediafiles import service as media
from mastarr.mediafiles.models import ImportMode, ImportResultType
from mastarr.models import AlternativeTitleRow, HistoryRow, MovieFileRow, MovieRow, SubtitleFileRow
from mastarr.movies import rootfolders
from mastarr.movies import service as movies
from mastarr.movies.library import MovieLibrary
from mastarr.movies.parsing import MovieMatchType, ParsingService
from mastarr.parser.movie.parser import ParsedMovieInfo
from mastarr.settings.sections import NamingSettings

from .conftest import metadata, profile_id, write_video


def add(root: Path, tmdb_id: int = 603, **kwargs: object) -> int:
    with session_scope() as s:
        return movies.add_movie(s, tmdb_id, kwargs.pop("quality_profile_id", profile_id()), root_folder_path=str(root), **kwargs).id  # type: ignore[arg-type]


# -- adding -------------------------------------------------------------------------------------------------------


def test_add_movie_builds_path_from_folder_format(library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    with session_scope() as s:
        row = s.get(MovieRow, movie_id)
        assert row.path == os.path.join(str(library_root), "The Matrix (1999)")
        assert row.root_folder_path == str(library_root)


def test_add_movie_validation(library_root: Path) -> None:
    metadata()
    add(library_root)
    with session_scope() as s, pytest.raises(movies.MovieValidationError) as e:
        movies.add_movie(s, 603, profile_id(), root_folder_path=str(library_root))
    assert [x["message"] for x in e.value.errors] == ["This movie has already been added", f"Path '{os.path.join(str(library_root), 'The Matrix (1999)')}' is already configured for an existing movie"]
    with session_scope() as s, pytest.raises(movies.MovieValidationError) as e:
        movies.add_movie(s, 999, profile_id(), root_folder_path=str(library_root))
    assert e.value.errors[0]["message"] == "A movie with this ID was not found."


def test_unmapped_folders(library_root: Path) -> None:
    metadata()
    add(library_root)
    for name in ("The Matrix (1999)", "Heat (1995)", "lost+found", ".hidden"):
        (library_root / name).mkdir()
    with session_scope() as s:
        row = rootfolders.all_rows(s)[0]
        folder = rootfolders.details(s, row)
        assert [u.name for u in folder.unmapped_folders] == ["Heat (1995)"]
        assert folder.accessible and folder.free_space


def test_root_folder_add_rules(tmp_path: Path, db: None) -> None:
    with session_scope() as s:
        with pytest.raises(rootfolders.RootFolderError, match="doesn't exist"):
            rootfolders.add(s, str(tmp_path / "missing"))
        rootfolders.add(s, str(tmp_path))
        with pytest.raises(rootfolders.RootFolderError, match="already exists"):
            rootfolders.add(s, str(tmp_path))


# -- MapFixture -----------------------------------------------------------------------------------------------------


def test_map_by_title_and_search_criteria(library_root: Path) -> None:
    meta_id = metadata(tmdb_id=12345, title="Fack Ju Göthe 2", year=2015)
    with session_scope() as s:
        s.add(AlternativeTitleRow(movie_metadata_id=meta_id, title="Fack Ju Göthe 2: Same same", clean_title="fackjugoethe2samesame"))
    add(library_root, tmdb_id=12345)
    with session_scope() as s:
        library = MovieLibrary(s)
        parsing = ParsingService(library)
        movie = library.find_by_tmdb_id(12345)
        assert movie is not None
        criteria = SearchCriteria(movie=movie)

        def info(title: str, year: int = 2015) -> ParsedMovieInfo:
            return ParsedMovieInfo(movie_titles=[title], year=year)

        # should_lookup_Movie_by_name
        assert parsing.map(info("Fack Ju Göthe 2"), "", 0)[0].id == movie.id
        assert parsing.map(info("Fack Ju Göthe 2", 1900), "", 0)[0] is None
        assert parsing.map(info("Other Title"), "", 0)[0] is None
        # should_match_alternative_title, should_match_roman_title, should_match_umlauts
        for title in ("Fack Ju Göthe 2: Same same", "Fack Ju Göthe II", "Fack Ju Goethe 2", "Fack Ju Goethe 2: Same same"):
            found, match = parsing.map(info(title), "", 0, criteria)
            assert found is not None and found.id == movie.id, title
            assert match == MovieMatchType.Title
        # ids beat titles
        assert parsing.map(info("Other Title"), "", 12345)[1] == MovieMatchType.Id
        assert parsing.get_movie("Fack.Ju.Goethe.2.2015.1080p.BluRay.x264-GRP") is not None


# -- importing --------------------------------------------------------------------------------------------------------


class FakeItem:
    """A completed DownloadClientItem."""

    def __init__(self, title: str, path: Path, download_id: str = "ABC123", can_move_files: bool = False) -> None:
        from mastarr.core.ospath import OsPath

        self.title = title
        self.download_id = download_id
        self.output_path = OsPath(str(path))
        self.can_move_files = can_move_files
        self.download_client_info = None


def _download(tmp_path: Path, title: str = "The.Matrix.1999.1080p.BluRay.x264-GROUP") -> Path:
    folder = tmp_path / "downloads" / title
    write_video(folder / f"{title}.mkv")
    (folder / f"{title}.en.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nhi\n", encoding="utf-8")
    write_video(folder / "Sample" / "sample.mkv")
    return folder


def test_import_download_hardlinks_and_keeps_source(tmp_path: Path, library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    folder = _download(tmp_path)
    item = FakeItem(folder.name, folder)
    with session_scope() as s:
        settings.save(s, NamingSettings(rename_movies=True))
        results = media.process_path(s, str(folder), ImportMode.AUTO, MovieLibrary(s).get(movie_id), item)
    assert [r.result for r in results] == [ImportResultType.Imported]
    with session_scope() as s:
        row = s.get(MovieRow, movie_id)
        file = s.get(MovieFileRow, row.movie_file_id)
        assert file.relative_path == "The Matrix (1999) Bluray-1080p.mkv"
        assert file.scene_name == "The.Matrix.1999.1080p.BluRay.x264-GROUP"
        assert file.release_group == "GROUP"
        target = Path(row.path) / file.relative_path
        assert target.exists()
        # the download stays for seeding
        assert (folder / f"{folder.name}.mkv").exists()
        assert os.stat(target).st_ino == os.stat(folder / f"{folder.name}.mkv").st_ino or os.name == "nt"
        subs = s.query(SubtitleFileRow).all()
        assert [x.relative_path for x in subs] == ["The Matrix (1999) Bluray-1080p.en.srt"]
        event = s.query(HistoryRow).filter_by(event_type="imported").one()
        assert (event.movie_id, event.download_id) == (movie_id, "ABC123")


def test_import_rejects_lower_quality_and_upgrades_better(tmp_path: Path, library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    first = _download(tmp_path, "The.Matrix.1999.1080p.BluRay.x264-GROUP")
    with session_scope() as s:
        media.process_path(s, str(first), ImportMode.COPY, MovieLibrary(s).get(movie_id), FakeItem(first.name, first, "A1"))
    worse = _download(tmp_path, "The.Matrix.1999.720p.HDTV.x264-LOL")
    with session_scope() as s:
        results = media.process_path(s, str(worse), ImportMode.COPY, MovieLibrary(s).get(movie_id), FakeItem(worse.name, worse, "B2"))
    assert results[0].result == ImportResultType.Rejected
    assert results[0].errors == ["Not an upgrade for existing movie file. Existing quality: Bluray-1080p. New Quality HDTV-720p."]
    better = _download(tmp_path, "The.Matrix.1999.2160p.UHD.BluRay.x265-HDR")
    with session_scope() as s:
        results = media.process_path(s, str(better), ImportMode.COPY, MovieLibrary(s).get(movie_id), FakeItem(better.name, better, "C3"))
    assert results[0].result == ImportResultType.Imported
    with session_scope() as s:
        files = s.query(MovieFileRow).all()
        assert len(files) == 1 and files[0].quality["quality"]["name"] == "Bluray-2160p"
        deleted = s.query(HistoryRow).filter_by(event_type="deleted").one()
        assert deleted.data["reason"] == "upgrade"
        row = s.get(MovieRow, movie_id)
        assert sorted(os.listdir(row.path)) == sorted([files[0].relative_path, os.path.splitext(files[0].relative_path)[0] + ".en.srt"])


def test_unknown_movie_and_unsupported_files(tmp_path: Path, library_root: Path) -> None:
    folder = tmp_path / "downloads" / "Some.Unknown.Movie.2020.1080p.WEB-DL"
    write_video(folder / "Some.Unknown.Movie.2020.1080p.WEB-DL.mkv")
    with session_scope() as s:
        assert media.process_path(s, str(folder))[0].errors == ["Unknown Movie"]
    metadata()
    movie_id = add(library_root)
    exe = write_video(tmp_path / "x" / "The.Matrix.1999.1080p.exe")
    with session_scope() as s:
        result = media.process_path(s, str(exe), movie=MovieLibrary(s).get(movie_id))
        assert result[0].errors == ["Caution: Found executable file with extension: '.exe'"]


def test_disk_scan_imports_existing_and_drops_missing(library_root: Path) -> None:
    metadata()
    movie_id = add(library_root)
    with session_scope() as s:
        path = Path(s.get(MovieRow, movie_id).path)
    write_video(path / "The.Matrix.1999.1080p.BluRay.x264-GROUP.mkv")
    with session_scope() as s:
        media.scan_movie(s, movie_id)
    with session_scope() as s:
        row = s.get(MovieRow, movie_id)
        file = s.get(MovieFileRow, row.movie_file_id)
        assert file.relative_path == "The.Matrix.1999.1080p.BluRay.x264-GROUP.mkv"
        assert s.query(HistoryRow).count() == 0  # existing files don't create history
    disk.delete_file(str(path / "The.Matrix.1999.1080p.BluRay.x264-GROUP.mkv"))
    with session_scope() as s:
        media.scan_movie(s, movie_id)
    with session_scope() as s:
        assert s.get(MovieRow, movie_id).movie_file_id == 0
        assert s.query(MovieFileRow).count() == 0
        assert s.query(HistoryRow).filter_by(event_type="deleted").one().data["reason"] == "missingFromDisk"
