"""The studio behind most of someone's films (people.top_studio): the person page takes its tint."""

from __future__ import annotations

from mastarr import people
from mastarr.db import session_scope
from mastarr.models import MovieMetadataRow

from .conftest import metadata


def credit(tmdb_id: int, appearance: bool = False) -> people.Credit:
    c = people.Credit("movie", tmdb_id, "x", None, None, None, None, None, 0, 0.0)
    c.appearance = appearance
    return c


def test_top_studio(db: None) -> None:
    for tmdb_id, studio in ((1, "A24"), (2, "A24"), (3, "A24"), (4, "Neon"), (5, "Focus Features"), (6, "A24")):
        metadata(tmdb_id=tmdb_id, title=f"Film {tmdb_id}")
        with session_scope() as s:
            s.query(MovieMetadataRow).filter_by(tmdb_id=tmdb_id).one().studio = studio
    with session_scope() as s:
        assert people.top_studio(s, [credit(i) for i in range(1, 7)]) == "A24"
        # fewer than three: no studio
        assert people.top_studio(s, [credit(1), credit(2), credit(4)]) is None
        # appearances (themselves, archive footage) don't count
        assert people.top_studio(s, [credit(1), credit(2), credit(3, appearance=True), credit(4)]) is None
        assert people.top_studio(s, []) is None
