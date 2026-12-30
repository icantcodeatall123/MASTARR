"""Kodi metadata files (after Mediarium's "Artwork and info files"): .nfo files and artwork next to the media, which
Kodi, Jellyfin and Emby read.

Ported from Radarr src/NzbDrone.Core/Extras/Metadata/Consumers/Xbmc/XbmcMetadata.cs (movies) and Sonarr's
(series, episodes) with their default settings: a movie's .nfo is named after its file and poster.jpg and fanart.jpg
sit in its folder; a series gets tvshow.nfo, poster.jpg, fanart.jpg and seasonNN-poster.jpg, and each episode file an
.nfo of the same name. Settings > Media Management > Write Kodi metadata turns it on; files are written after each
import and for the whole library by the "Write Kodi metadata" task. Artwork already there is kept; .nfo files are
written again, keeping Kodi's watched mark.
TODO(ref): Radarr's movie.nfo option, metadata language, the URL line, episode thumbnails, the <fileinfo> stream
details and credits (directors, writers) aren't written; Mastarr doesn't track or delete the files it wrote
(Radarr's ExtraFile rows).
"""

from __future__ import annotations

import asyncio
import logging
import os
import xml.etree.ElementTree as ET
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr import offline, settings
from mastarr.indexers.base import db_call
from mastarr.metadata import images
from mastarr.models import EpisodeFileRow, EpisodeRow, MovieFileRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.models.tag import Tag
from mastarr.parser.movie.parser import normalize_title
from mastarr.settings.sections import MediaManagementSettings

log = logging.getLogger(__name__)

COMMAND = "write_kodi_metadata"
TASK = "write_kodi_metadata_all"
IMAGE = "https://image.tmdb.org/t/p/original"
_WATCHED = regex.compile(r"<watched>true</watched>")


def enabled(db: Session) -> bool:
    return settings.get(db, MediaManagementSettings).kodi_metadata


def queue(db: Session, media_type: str, title_id: int) -> None:
    """After an import: write the title's files in the background (when it's on)."""
    if enabled(db):
        from mastarr.commands import commands

        commands.push(COMMAND, {"media_type": media_type, "ids": [title_id]}, trigger="system")


# -- the files ----------------------------------------------------------------------------------------------------------


def _xml(root: ET.Element) -> str:
    ET.indent(root, space="  ")
    return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n' + ET.tostring(root, encoding="unicode")


def _add(parent: ET.Element, tag: str, text: Any = None, **attrs: Any) -> ET.Element:
    element = ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})
    if text is not None:
        element.text = str(text)
    return element


def _watched(path: str) -> bool:
    """GetExistingWatchedStatus: keep Kodi's watched mark when the file is written again."""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return bool(_WATCHED.search(f.read()))
    except OSError:
        return False


def _ratings(parent: ET.Element, imdb: tuple[Any, Any], tmdb: tuple[Any, Any]) -> None:
    if not (imdb[1] or tmdb[1]):
        return
    ratings = _add(parent, "ratings")
    default = False
    if imdb[1]:
        rating = _add(ratings, "rating", name="imdb", max=10, default="true")
        _add(rating, "value", imdb[0])
        _add(rating, "votes", imdb[1])
        default = True
    if tmdb[1]:
        rating = _add(ratings, "rating", name="themoviedb", max=10, **({} if default else {"default": "true"}))
        _add(rating, "value", tmdb[0])
        _add(rating, "votes", tmdb[1])


def movie_nfo(meta: MovieMetadataRow, tags: list[str], watched: bool) -> str:
    """XbmcMetadata.MovieMetadata."""
    details = ET.Element("movie")
    _add(details, "title", meta.title)
    _add(details, "originaltitle", meta.original_title)
    _add(details, "sorttitle", normalize_title(meta.title or ""))
    _ratings(details, (meta.imdb_rating, meta.imdb_votes), (meta.tmdb_rating, meta.tmdb_votes))
    if meta.tmdb_votes:
        _add(details, "rating", meta.tmdb_rating)
    _add(details, "userrating")
    _add(details, "top250")
    _add(details, "outline")
    _add(details, "plot", meta.overview)
    _add(details, "tagline")
    _add(details, "runtime", meta.runtime)
    if meta.poster_path:
        _add(details, "thumb", IMAGE + meta.poster_path, aspect="poster", preview=IMAGE + meta.poster_path)
    if meta.backdrop_path:
        fanart = _add(details, "fanart")
        _add(fanart, "thumb", IMAGE + meta.backdrop_path, preview=IMAGE + meta.backdrop_path)
    if meta.certification:
        _add(details, "mpaa", meta.certification)
    _add(details, "playcount")
    _add(details, "lastplayed")
    _add(details, "id", meta.tmdb_id)
    _add(details, "uniqueid", meta.tmdb_id, type="tmdb", default="true")
    if meta.imdb_id:
        _add(details, "uniqueid", meta.imdb_id, type="imdb")
    for genre in meta.genres or []:
        _add(details, "genre", genre)
    _add(details, "country")
    if meta.collection_title:
        collection = _add(details, "set", tmdbcolid=meta.collection_tmdb_id or "")
        _add(collection, "name", meta.collection_title)
        _add(collection, "overview")
    for tag in tags:
        _add(details, "tag", tag)
    _add(details, "status", meta.status)
    if meta.in_cinemas:
        _add(details, "premiered", meta.in_cinemas.isoformat())
    _add(details, "year", meta.year)
    _add(details, "studio", meta.studio)
    if meta.youtube_trailer_id:
        _add(details, "trailer", f"plugin://plugin.video.youtube/play/?video_id={meta.youtube_trailer_id}")
    _add(details, "watched", "true" if watched else "false")
    for person in meta.top_cast or []:
        actor = _add(details, "actor")
        _add(actor, "name", person.get("name"))
        _add(actor, "role", person.get("character"))
        if person.get("profile_path"):
            _add(actor, "thumb", IMAGE + person["profile_path"])
    return _xml(details)


def series_nfo(meta: SeriesMetadataRow, tags: list[str]) -> str:
    """XbmcMetadata.SeriesMetadata (TVDB's id when there is one; TMDB's otherwise)."""
    show = ET.Element("tvshow")
    _add(show, "title", meta.title)
    if meta.tmdb_votes:
        _add(show, "rating", meta.tmdb_rating)
    _add(show, "plot", meta.overview)
    _add(show, "mpaa", meta.certification)
    _add(show, "id", meta.tvdb_id or meta.tmdb_id)
    if meta.tvdb_id:
        _add(show, "uniqueid", meta.tvdb_id, type="tvdb", default="true")
    if meta.imdb_id:
        _add(show, "uniqueid", meta.imdb_id, type="imdb")
    _add(show, "uniqueid", meta.tmdb_id, type="tmdb", **({} if meta.tvdb_id else {"default": "true"}))
    if meta.tvmaze_id:
        _add(show, "uniqueid", meta.tvmaze_id, type="tvmaze")
    for genre in meta.genres or []:
        _add(show, "genre", genre)
    for tag in tags:
        _add(show, "tag", tag)
    _add(show, "status", meta.status)
    if meta.first_aired:
        _add(show, "premiered", meta.first_aired.isoformat())
    if (meta.status or "").lower() == "ended" and meta.last_aired:
        _add(show, "enddate", meta.last_aired.isoformat())
    _add(show, "studio", meta.network)
    return _xml(show)


def episode_nfo(episodes: list[EpisodeRow], watched: bool) -> str:
    """XbmcMetadata.EpisodeMetadata: one <episodedetails> for each episode in the file."""
    parts = []
    for episode in sorted(episodes, key=lambda e: (e.season_number, e.episode_number)):
        details = ET.Element("episodedetails")
        _add(details, "title", episode.title)
        _add(details, "season", episode.season_number)
        _add(details, "episode", episode.episode_number)
        _add(details, "aired", episode.air_date.isoformat() if episode.air_date else "")
        _add(details, "plot", episode.overview)
        if episode.tmdb_id:
            _add(details, "uniqueid", episode.tmdb_id, type="tmdb", default="true")
        _add(details, "uniqueid", episode.id, type="mastarr")
        _add(details, "thumb")
        _add(details, "watched", "true" if watched else "false")
        ET.indent(details, space="  ")
        parts.append(ET.tostring(details, encoding="unicode"))
    return '<?xml version="1.0" encoding="utf-8" standalone="yes"?>\n' + "\n".join(parts)


# -- writing ------------------------------------------------------------------------------------------------------------


def _write_text(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".partial"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


async def _image(tmdb_path: str | None, destination: str) -> None:
    """Artwork from TMDB (the original size), unless the folder has it already."""
    if not tmdb_path or os.path.exists(destination):
        return
    try:
        image = await images.get_image(f"/t/p/original{tmdb_path}")
    except images.ImageError as e:
        log.debug("No artwork for %s: %s", destination, e)
        return

    def write() -> None:
        tmp = destination + ".partial"
        with open(tmp, "wb") as f:
            f.write(image.content)
        os.replace(tmp, destination)

    await asyncio.to_thread(write)


def _tags(db: Session, ids: list[int] | None) -> list[str]:
    return [label for (label,) in db.query(Tag.label).filter(Tag.id.in_(ids or []))] if ids else []


async def write_movie(movie_id: int) -> bool:
    def load(db: Session) -> tuple[str, str | None, str | None, str] | None:
        row = db.get(MovieRow, movie_id)
        meta = db.get(MovieMetadataRow, row.movie_metadata_id) if row is not None else None
        file = db.get(MovieFileRow, row.movie_file_id) if row is not None and row.movie_file_id else None
        if row is None or meta is None or file is None or offline.drive_down(row.path):
            return None
        nfo = os.path.join(row.path, os.path.splitext(file.relative_path)[0] + ".nfo")
        return nfo, meta.poster_path, meta.backdrop_path, movie_nfo(meta, _tags(db, row.tags), _watched(nfo))

    loaded = await db_call(load)
    if loaded is None:
        return False
    nfo, poster, backdrop, text = loaded
    folder = os.path.dirname(nfo)
    await asyncio.to_thread(_write_text, nfo, text)
    await _image(poster, os.path.join(folder, "poster.jpg"))
    await _image(backdrop, os.path.join(folder, "fanart.jpg"))
    return True


async def write_series(series_id: int) -> bool:
    def load(db: Session) -> tuple[str, str, list[tuple[str, str]], list[tuple[str, str]]] | None:
        row = db.get(SeriesRow, series_id)
        meta = db.get(SeriesMetadataRow, row.series_metadata_id) if row is not None else None
        if row is None or meta is None or offline.drive_down(row.path):
            return None
        files = {f.id: f for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.series_id == series_id)}
        by_file: dict[int, list[EpisodeRow]] = {}
        for episode in db.query(EpisodeRow).filter(EpisodeRow.series_id == series_id, EpisodeRow.episode_file_id > 0):
            by_file.setdefault(episode.episode_file_id, []).append(episode)
        episode_nfos = []
        for file_id, episodes in by_file.items():
            if file_id in files:
                nfo = os.path.join(row.path, os.path.splitext(files[file_id].relative_path)[0] + ".nfo")
                episode_nfos.append((nfo, episode_nfo(episodes, _watched(nfo))))
        art = [(meta.poster_path or "", "poster.jpg"), (meta.backdrop_path or "", "fanart.jpg")]
        for season in meta.seasons or []:
            number = int(season.get("season_number") or 0)
            art.append((season.get("poster_path") or "", "season-specials-poster.jpg" if number == 0 else f"season{number:02d}-poster.jpg"))
        return row.path, series_nfo(meta, _tags(db, row.tags)), episode_nfos, art

    loaded = await db_call(load)
    if loaded is None:
        return False
    folder, show, episode_nfos, art = loaded
    await asyncio.to_thread(_write_text, os.path.join(folder, "tvshow.nfo"), show)
    for path, text in episode_nfos:
        await asyncio.to_thread(_write_text, path, text)
    for tmdb_path, name in art:
        await _image(tmdb_path or None, os.path.join(folder, name))
    return True


async def write_command(body: dict[str, Any]) -> str:
    """The write_kodi_metadata command: some titles' files."""
    media_type = body.get("media_type") or "movie"
    written = 0
    for title_id in body.get("ids") or []:
        try:
            written += await (write_series if media_type == "tv" else write_movie)(int(title_id))
        except OSError as e:
            log.warning("Couldn't write Kodi metadata for %s %s: %s", media_type, title_id, e)
    return f"{written} written"


async def write_all() -> None:
    """The "Write Kodi metadata" task: every movie with a file and every series (when it's on)."""

    def ids(db: Session) -> tuple[list[int], list[int]] | None:
        if not enabled(db):
            return None
        return [i for (i,) in db.query(MovieRow.id).filter(MovieRow.movie_file_id > 0)], [i for (i,) in db.query(SeriesRow.id)]

    found = await db_call(ids)
    if found is None:
        return
    movies, series = found
    await write_command({"media_type": "movie", "ids": movies})
    await write_command({"media_type": "tv", "ids": series})


def register() -> None:
    from mastarr.commands import commands
    from mastarr.scheduler import scheduler

    commands.register(COMMAND, "Write Kodi metadata", write_command, live="Writing Kodi metadata")
    scheduler.register(TASK, "Write Kodi metadata for the library", None, write_all, live="Writing Kodi metadata")
