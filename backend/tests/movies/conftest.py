from __future__ import annotations

from collections.abc import Iterator
from datetime import date
from pathlib import Path

import pytest

from mastarr import profiles
from mastarr.db import init_engine, session_scope
from mastarr.db.migrate import upgrade_to_head
from mastarr.mediafiles import models as media_models
from mastarr.models import MovieMetadataRow, QualityProfileRow, RootFolderRow
from mastarr.parser.movie.parser import clean_movie_title


@pytest.fixture
def db(config_dir: Path) -> Iterator[None]:
    """A migrated, seeded database in the temp config dir, without starting the app."""
    db_path = config_dir / "mastarr.db"
    upgrade_to_head(db_path)
    init_engine(db_path)
    with session_scope() as s:
        profiles.seed_quality_definitions(s)
        profiles.seed_default_profiles(s)
    yield


@pytest.fixture(autouse=True)
def _no_size_samples(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test videos are tiny; without ffprobe anything under 70 MB would be a sample."""
    monkeypatch.setattr(media_models, "SAMPLE_SIZE_LIMIT", 0)
    monkeypatch.setattr(media_models, "_runtime_seconds", lambda path: None)


@pytest.fixture
def library_root(tmp_path: Path, db: None) -> Path:
    root = tmp_path / "media" / "movies"
    root.mkdir(parents=True)
    with session_scope() as s:
        s.add(RootFolderRow(media_type="movie", path=str(root)))
    return root


def metadata(tmdb_id: int = 603, title: str = "The Matrix", year: int = 1999, **kwargs: object) -> int:
    with session_scope() as s:
        row = MovieMetadataRow(
            tmdb_id=tmdb_id,
            imdb_id=kwargs.pop("imdb_id", f"tt{tmdb_id:07d}"),
            title=title,
            clean_title=clean_movie_title(title),
            original_title=kwargs.pop("original_title", title),
            clean_original_title=clean_movie_title(str(kwargs.get("original_title_clean", title))),
            original_language=kwargs.pop("original_language", "en"),
            spoken_languages=kwargs.pop("spoken_languages", None),
            year=year,
            status=kwargs.pop("status", "released"),
            runtime=kwargs.pop("runtime", 136),
            physical_release=kwargs.pop("physical_release", date(year, 9, 21)),
            digital_release=kwargs.pop("digital_release", None),
            in_cinemas=kwargs.pop("in_cinemas", date(year, 3, 31)),
        )
        s.add(row)
        s.flush()
        return row.id


def profile_id(name: str = "Any") -> int:
    with session_scope() as s:
        return s.query(QualityProfileRow).filter_by(media_type="movie", name=name).one().id


def write_video(path: Path, size: int = 1024) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as f:
        f.truncate(size)
    return path
