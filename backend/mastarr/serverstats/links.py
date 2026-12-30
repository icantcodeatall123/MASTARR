"""Server Stats' titles as links to their pages (Mastarr's addition).

Plays name titles the way Plex does, so a movie is found by Plex's rating key (`media.rating_key`, from the availability
scans), then by title; a show by title. A title Mastarr has links to its library page (`library_id`), any other one it
knows the TMDB id of to its title page; the UI picks with `titlePath`.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from mastarr.models import MediaRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.parser.common import net_regex


def _key(title: str | None) -> str:
    return (title or "").strip().casefold()


# Plex tells same-named shows apart with a country or year: "The Diplomat (US)", "Archer (2009)".
_QUALIFIER = net_regex(r"\s*\((?:[A-Z]{2}|\d{4})\)$")


def _bare(title: str | None) -> str:
    return _key(_QUALIFIER.sub("", (title or "").strip()))


class Links:
    def __init__(self, db: Session) -> None:
        self._by_rating_key: dict[str, tuple[str, int]] = {
            str(key): (media_type, tmdb_id) for media_type, key, tmdb_id in db.query(MediaRow.media_type, MediaRow.rating_key, MediaRow.tmdb_id).filter(MediaRow.rating_key.is_not(None))
        }
        self._movie_ids: dict[int, int] = {}
        self._movies: dict[str, int] = {}
        for movie_id, tmdb_id, title in db.query(MovieRow.id, MovieMetadataRow.tmdb_id, MovieMetadataRow.title).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id):
            self._movie_ids[tmdb_id] = movie_id
            self._movies.setdefault(_key(title), tmdb_id)
        self._series_ids: dict[int, int] = {}
        self._shows: dict[str, int] = {}
        for series_id, tmdb_id, title in db.query(SeriesRow.id, SeriesMetadataRow.tmdb_id, SeriesMetadataRow.title).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id):
            self._series_ids[tmdb_id] = series_id
            self._shows.setdefault(_key(title), tmdb_id)

    def link(self, media_type: str, tmdb_id: int) -> dict[str, Any]:
        library = (self._movie_ids if media_type == "movie" else self._series_ids).get(tmdb_id)
        return {"media_type": media_type, "tmdb_id": tmdb_id, "library_id": library}

    def _rated(self, media_type: str, rating_key: str | None) -> dict[str, Any] | None:
        hit = self._by_rating_key.get(str(rating_key)) if rating_key else None
        return self.link(media_type, hit[1]) if hit is not None and hit[0] == media_type else None

    def _titled(self, titles: dict[str, int], media_type: str, title: str | None) -> dict[str, Any] | None:
        tmdb_id = titles.get(_key(title))
        if tmdb_id is None:
            tmdb_id = titles.get(_bare(title))
        return self.link(media_type, tmdb_id) if tmdb_id is not None else None

    def movie(self, title: str | None, rating_key: str | None = None) -> dict[str, Any] | None:
        return self._rated("movie", rating_key) or self._titled(self._movies, "movie", title)

    def show(self, title: str | None, rating_key: str | None = None) -> dict[str, Any] | None:
        """A show by its Plex rating key (an episode's grandparent), else its title, then without Plex's "(US)"."""
        return self._rated("tv", rating_key) or self._titled(self._shows, "tv", title)

    def play(
        self, media_type: str | None, title: str | None, show: str | None = None, rating_key: str | None = None, show_rating_key: str | None = None
    ) -> dict[str, Any] | None:
        """A play's page: an episode's show, a movie; nothing for music, photos and the rest."""
        if media_type == "episode":
            return self.show(show, show_rating_key)
        if media_type == "movie":
            return self.movie(title, rating_key)
        return None
