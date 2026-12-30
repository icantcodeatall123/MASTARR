"""Plex availability scans: the full library scan and the recently-added scan.

Ported from Seerr server/lib/scanners/plex/index.ts (run, paginateLibrary, processItem, processPlexMovie,
processPlexShow, getMediaIds) on top of mastarr.availability (BaseScanner.processMovie/processShow).
TODO(ref): the HAMA/AniDB anime agent (animeList) and 4K detection are left out (no 4K server in the spec).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import regex

from mastarr import availability
from mastarr.availability import ProcessableSeason
from mastarr.indexers.base import db_call
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import Tmdb, TmdbError
from mastarr.plex.server import PlexServer

log = logging.getLogger(__name__)

IMDB_REGEX = regex.compile(r"imdb:\/\/(tt[0-9]+)")
TMDB_REGEX = regex.compile(r"tmdb:\/\/([0-9]+)")
TVDB_REGEX = regex.compile(r"tvdb:\/\/([0-9]+)")
TMDB_SHOW_REGEX = regex.compile(r"themoviedb:\/\/([0-9]+)")
PLEX_REGEX = regex.compile(r"plex:\/\/")
PLEX_CUSTOM_PROVIDER_REGEX = regex.compile(r"tv\.plex\.agents\.custom(\.[a-zA-Z0-9]+)+:\/\/")

BUNDLE_SIZE = 50
UPDATE_RATE = 4.0  # seconds between pages (BaseScanner UPDATE_RATE)


class ScanError(Exception):
    pass


@dataclass
class MediaIds:
    tmdb_id: int
    imdb_id: str | None = None
    tvdb_id: int | None = None


@dataclass
class ScanStatus:
    running: bool = False
    recent_only: bool = False
    progress: int = 0
    total: int = 0
    current_library: str | None = None
    started: datetime | None = None
    finished: datetime | None = None
    last_error: str | None = None
    processed: int = 0
    failed: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "recent_only": self.recent_only,
            "progress": self.progress,
            "total": self.total,
            "current_library": self.current_library,
            "started": self.started.isoformat() if self.started else None,
            "finished": self.finished.isoformat() if self.finished else None,
            "last_error": self.last_error,
            "processed": self.processed,
            "failed": self.failed,
        }


status = ScanStatus()
sleep = asyncio.sleep


@dataclass
class PlexScanner:
    plex: PlexServer
    tmdb: Tmdb
    recent_only: bool = False
    seen: set[str] = field(default_factory=set)

    # -- ids --------------------------------------------------------------------------------------------------------

    async def _tmdb_from_imdb(self, imdb_id: str) -> int | None:
        found = await self.tmdb.find(imdb_id, "imdb_id")
        hits = (found.get("movie_results") or []) + (found.get("tv_results") or [])
        return int(hits[0]["id"]) if hits else None

    async def _tmdb_from_tvdb(self, tvdb_id: int) -> int | None:
        found = await self.tmdb.find(str(tvdb_id), "tvdb_id")
        hits = found.get("tv_results") or []
        return int(hits[0]["id"]) if hits else None

    async def media_ids(self, item: dict[str, Any]) -> MediaIds:
        """getMediaIds: the new Plex agents carry imdb/tmdb/tvdb Guids; the legacy agents encode one id in `guid`."""
        guid = item.get("guid") or ""
        imdb_id: str | None = None
        tmdb_id: int | None = None
        tvdb_id: int | None = None
        if PLEX_REGEX.search(guid) or PLEX_CUSTOM_PROVIDER_REGEX.search(guid):
            metadata = item if item.get("Guid") else await self.plex.metadata(str(item["ratingKey"]))
            guids = (metadata or {}).get("Guid")
            if not guids:
                raise ScanError("No Guid metadata for this title. Skipping. (Try refreshing the metadata in Plex for this media!)")
            for ref in guids:
                ref_id = ref.get("id") or ""
                if m := IMDB_REGEX.search(ref_id):
                    imdb_id = m.group(1)
                elif m := TMDB_REGEX.search(ref_id):
                    tmdb_id = int(m.group(1))
                elif m := TVDB_REGEX.search(ref_id):
                    tvdb_id = int(m.group(1))
            if imdb_id and not tmdb_id:
                tmdb_id = await self._tmdb_from_imdb(imdb_id)
            if tvdb_id and not tmdb_id:
                tmdb_id = await self._tmdb_from_tvdb(tvdb_id)
        elif m := IMDB_REGEX.search(guid):
            imdb_id = m.group(1)
            tmdb_id = await self._tmdb_from_imdb(imdb_id)
        elif m := TMDB_REGEX.search(guid):
            tmdb_id = int(m.group(1))
        elif m := TVDB_REGEX.search(guid):
            tvdb_id = int(m.group(1))
            tmdb_id = await self._tmdb_from_tvdb(tvdb_id)
        elif m := TMDB_SHOW_REGEX.search(guid):
            tmdb_id = int(m.group(1))
        if not tmdb_id:
            raise ScanError("Unable to find TMDB ID")
        return MediaIds(tmdb_id, imdb_id, tvdb_id)

    # -- items ------------------------------------------------------------------------------------------------------

    async def process_item(self, item: dict[str, Any]) -> None:
        try:
            if item.get("type") == "movie":
                await self.process_movie(item)
            elif item.get("type") in ("show", "season", "episode"):
                await self.process_show(item)
            status.processed += 1
        except (ScanError, TmdbError) as e:
            status.failed += 1
            log.warning("Failed to process Plex media %s: %s", item.get("title"), e)
        except Exception:  # noqa: BLE001
            status.failed += 1
            log.exception("Failed to process Plex media %s", item.get("title"))

    async def process_movie(self, item: dict[str, Any]) -> None:
        ids = await self.media_ids(item)
        added = datetime.fromtimestamp(int(item.get("addedAt") or 0), UTC) if item.get("addedAt") else None
        await db_call(lambda db: availability.process_movie(db, ids.tmdb_id, media_added_at=added, rating_key=str(item["ratingKey"]), imdb_id=ids.imdb_id, title=item.get("title") or "Unknown Title"))

    async def process_show(self, item: dict[str, Any]) -> None:
        rating_key = str(item.get("grandparentRatingKey") or item.get("parentRatingKey") or item["ratingKey"])
        if rating_key in self.seen:  # several new episodes of one show in a recently-added batch
            return
        self.seen.add(rating_key)
        metadata = await self.plex.metadata(rating_key, include_children=True)
        if metadata is None:
            raise ScanError(f"Plex has no metadata for {rating_key}")
        ids = await self.media_ids(metadata)
        show = await self.tmdb.tv(ids.tmdb_id, append="external_ids")
        plex_seasons = ((metadata.get("Children") or {}).get("Metadata")) or []
        seasons: list[ProcessableSeason] = []
        for season in show.get("seasons") or []:
            number = season.get("season_number")
            if number is None or number == 0:  # Seerr's enableSpecialEpisodes defaults to off
                continue
            matched = next((s for s in plex_seasons if int(s.get("index", -1)) == int(number)), None)
            episodes = len(await self.plex.children(str(matched["ratingKey"]))) if matched is not None else 0
            seasons.append(ProcessableSeason(int(number), episodes, int(season.get("episode_count") or 0)))
        tvdb_id = ids.tvdb_id or (show.get("external_ids") or {}).get("tvdb_id") or None
        added = datetime.fromtimestamp(int(metadata.get("addedAt") or 0), UTC) if metadata.get("addedAt") else None
        title = metadata.get("title") or "Unknown Title"
        await db_call(lambda db: availability.process_show(db, ids.tmdb_id, tvdb_id, seasons, media_added_at=added, rating_key=rating_key, title=title))

    # -- runs -------------------------------------------------------------------------------------------------------

    async def scan_library(self, library_id: str) -> None:
        """paginateLibrary."""
        start = 0
        while True:
            total, items = await self.plex.library_contents(library_id, offset=start, size=BUNDLE_SIZE)
            status.progress, status.total = start, total
            if not items:
                return
            await asyncio.gather(*(self.process_item(i) for i in items))
            if len(items) < BUNDLE_SIZE:
                status.progress = start + len(items)
                return
            start += BUNDLE_SIZE
            await sleep(UPDATE_RATE)

    async def scan_recent(self, library_id: str, library_type: str, last_scan: datetime | None) -> None:
        # We remove 10 minutes from the last scan as a buffer
        since = (last_scan.timestamp() if last_scan else time.time() - 3600) - (600 if last_scan else 0)
        items = await self.plex.recently_added(library_id, since, library_type)
        status.total, status.progress = len(items), 0
        for item in items:
            await self.process_item(item)
            status.progress += 1


async def tmdb_client() -> Tmdb:
    return await metadata_service.client()
