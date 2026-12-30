"""Downgrade (Mastarr's addition, the Movies and TV pages' select mode and the title pages): titles picked there (big
4K files, say) switch to a smaller quality profile, their files go to the Recycle Bin and they're searched for again at
that profile. Movies by their file, series by each season they have files in, or (a series page) one season or some
episodes; the series' profile is the whole series', so the rest of its episodes keep their files and get the smaller
profile from then on. A file is only replaced after it's gone, because a smaller release never counts as an upgrade
of the one on disk.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from sqlalchemy.orm import Session

from mastarr import library_hooks, recyclebin
from mastarr.mediafiles import importer
from mastarr.models import EpisodeFileRow, EpisodeRow, MovieFileRow, MovieRow, QualityProfileRow, SeriesMetadataRow, SeriesRow
from mastarr.movies.library import MovieLibrary
from mastarr.realtime import broker
from mastarr.tv import files
from mastarr.tv import service as tv_service

SOURCE = "Downgrade"  # the Recycle Bin's name for it

MediaType = Literal["movie", "tv"]


@dataclass(frozen=True)
class Item:
    """A movie (`id` its movie id), a season (`id` the series id, with `season_number`) or some of a series' episodes
    (`episode_ids`)."""

    media_type: MediaType
    id: int
    season_number: int | None = None
    episode_ids: tuple[int, ...] = ()


class DowngradeError(ValueError):
    pass


def items(db: Session, media_type: MediaType, ids: list[int], season_number: int | None = None, episode_ids: list[int] | None = None) -> list[Item]:
    """Whole titles as items: a movie with a file, a series as each season it has files in; or of one series only
    `season_number` (when it has files) or the `episode_ids` that have one."""
    if media_type == "tv" and episode_ids:
        with_files = [
            i for (i,) in db.query(EpisodeRow.id).filter(EpisodeRow.series_id == ids[0], EpisodeRow.id.in_(episode_ids), EpisodeRow.episode_file_id > 0).order_by(EpisodeRow.season_number, EpisodeRow.episode_number)
        ]
        return [Item("tv", ids[0], None, tuple(with_files))] if with_files else []
    if media_type == "tv" and season_number is not None:
        has = db.query(EpisodeFileRow.id).filter_by(series_id=ids[0], season_number=season_number).first() is not None
        return [Item("tv", ids[0], season_number)] if has else []
    if media_type == "movie":
        return [Item("movie", movie_id) for (movie_id,) in db.query(MovieRow.id).filter(MovieRow.id.in_(ids), MovieRow.movie_file_id > 0).order_by(MovieRow.id)]
    rows = (
        db.query(EpisodeFileRow.series_id, EpisodeFileRow.season_number)
        .filter(EpisodeFileRow.series_id.in_(ids))
        .distinct()
        .order_by(EpisodeFileRow.series_id, EpisodeFileRow.season_number)
    )
    return [Item("tv", series_id, season) for series_id, season in rows]


def _remove(db: Session, item: Item) -> tuple[int, str]:
    """Send the movie's file or the season's episode files to the Recycle Bin: (bytes, the title's folder)."""
    if item.media_type == "movie":
        movie = MovieLibrary(db).get(item.id)
        row = db.get(MovieRow, item.id)
        if movie is None or row is None:
            raise DowngradeError(f"Movie {item.id} isn't in the library")
        file_row = db.get(MovieFileRow, row.movie_file_id) if row.movie_file_id else None
        freed = file_row.size if file_row is not None else 0
        if file_row is not None:
            title = f"{movie.title} ({movie.year})" if movie.year else movie.title
            importer.delete_movie_file(db, movie, file_row, "manual", recycle=recyclebin.Origin(SOURCE, "movie", item.id, title))
        return freed, movie.path
    series_row = db.get(SeriesRow, item.id)
    if series_row is None or (item.season_number is None and not item.episode_ids):
        raise DowngradeError(f"Series {item.id} isn't in the library")
    meta = db.get(SeriesMetadataRow, series_row.series_metadata_id)
    if item.episode_ids:
        episodes = db.query(EpisodeRow).filter(EpisodeRow.id.in_(item.episode_ids)).order_by(EpisodeRow.season_number, EpisodeRow.episode_number).all()
        what = ", ".join(f"S{e.season_number:02d}E{e.episode_number:02d}" for e in episodes[:3]) + (f" +{len(episodes) - 3}" if len(episodes) > 3 else "")
        file_ids = {e.episode_file_id for e in episodes if e.episode_file_id}
        rows = db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(file_ids)).all() if file_ids else []
    else:
        what = "Specials" if item.season_number == 0 else f"Season {item.season_number}"
        rows = db.query(EpisodeFileRow).filter_by(series_id=item.id, season_number=item.season_number).all()
    origin = recyclebin.Origin(SOURCE, "tv", item.id, f"{meta.title if meta is not None else ''} · {what}")
    freed = 0
    for file_row in rows:
        freed += file_row.size
        files.delete_episode_file(db, file_row, "manual", recycle=origin)
    return freed, series_row.path


def replace(db: Session, chosen: list[Item], profile_id: int) -> int:
    """Switch each title to `profile_id`, delete its files and keep it monitored; the caller searches for them once this
    is saved. Returns the bytes freed."""
    media_types = {i.media_type for i in chosen}
    profile = db.get(QualityProfileRow, profile_id)
    if profile is None or len(media_types) > 1 or (media_types and profile.media_type != next(iter(media_types))):
        raise DowngradeError("Choose a quality profile for these titles")
    freed = 0
    for item in chosen:
        if item.media_type == "movie":
            row = db.get(MovieRow, item.id)
            if row is not None:
                row.quality_profile_id = profile_id
                row.monitored = True
        else:
            series_row = db.get(SeriesRow, item.id)
            if series_row is not None:
                series_row.quality_profile_id = profile_id
                series_row.monitored = True
                if item.episode_ids:
                    db.query(EpisodeRow).filter(EpisodeRow.id.in_(item.episode_ids)).update({"monitored": True}, synchronize_session=False)
                else:
                    assert item.season_number is not None
                    tv_service.set_season_monitored(db, series_row, item.season_number, True)
        size, path = _remove(db, item)
        freed += size
        if item.media_type == "movie":
            broker.publish("movie.updated", {"id": item.id}, audience="admin")
        library_hooks.deleted(db, item.media_type, item.id, path)
    return freed
