"""Jellyfin availability scans: the full library scan and the recently-added scan.

Ported from Seerr server/lib/scanners/jellyfin/index.ts (run, processItem, extractMovieIds, processJellyfinMovie,
getTvShow, processJellyfinShow) on top of mastarr.availability (BaseScanner.processMovie/processShow), as the Plex
scanner is. TODO(ref): AniDB (animeList), 4K detection and special episodes are left out, as for Plex.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mastarr import availability
from mastarr.availability import ProcessableSeason
from mastarr.indexers.base import db_call
from mastarr.jellyfin.client import JellyfinError, JellyfinServer
from mastarr.metadata.tmdb import Tmdb, TmdbError
from mastarr.plex.scanner import ScanError, ScanStatus

log = logging.getLogger(__name__)

UPDATE_RATE = 2.0  # seconds between pages

status = ScanStatus()
sleep = asyncio.sleep


def _added(item: dict[str, Any]) -> datetime | None:
    try:
        return datetime.fromisoformat(str(item["DateCreated"]).replace("Z", "+00:00")) if item.get("DateCreated") else None
    except ValueError:
        return None


@dataclass
class JellyfinScanner:
    server: JellyfinServer
    tmdb: Tmdb
    user_id: str = ""
    seen: set[str] = field(default_factory=set)

    async def _tmdb_from(self, external_id: str, source: str) -> int | None:
        found = await self.tmdb.find(external_id, source)
        hits = (found.get("movie_results") or []) + (found.get("tv_results") or []) if source == "imdb_id" else found.get("tv_results") or []
        return int(hits[0]["id"]) if hits else None

    async def process_item(self, item: dict[str, Any]) -> None:
        """processItem: movies; series, seasons and episodes as their series."""
        try:
            kind = item.get("Type")
            series = str(item["Id"]) if kind == "Series" else str(item.get("SeriesId") or "") if kind in ("Season", "Episode") else ""
            if kind == "Movie":
                await self.process_movie(item)
            elif series and series not in self.seen:
                await self.process_show(series)
            else:
                return  # not a title, or a series this scan has done (several new episodes of one show)
            status.processed += 1
        except (ScanError, TmdbError, JellyfinError) as e:
            status.failed += 1
            log.warning("Failed to process Jellyfin item %s: %s", item.get("Name"), e)
        except Exception:  # noqa: BLE001
            status.failed += 1
            log.exception("Failed to process Jellyfin item %s", item.get("Name"))

    async def process_movie(self, item: dict[str, Any]) -> None:
        """extractMovieIds + processJellyfinMovie."""
        metadata = await self.server.item(str(item["Id"]))
        if not metadata or not metadata.get("Id"):
            raise ScanError("No Id metadata for this title. Skipping")
        ids = metadata.get("ProviderIds") or {}
        imdb_id = ids.get("Imdb") or None
        raw = ids.get("Tmdb") or ids.get("TheMovieDb")
        tmdb_id = int(raw) if raw and str(raw).isdigit() else None
        if imdb_id and not tmdb_id:
            tmdb_id = await self._tmdb_from(imdb_id, "imdb_id")
        if not tmdb_id:
            raise ScanError("Unable to find TMDb ID")
        added, jellyfin_id, title = _added(metadata), str(metadata["Id"]), metadata.get("Name") or "Unknown Title"
        await db_call(lambda db: availability.process_movie(db, tmdb_id, media_added_at=added, jellyfin_id=jellyfin_id, imdb_id=imdb_id, title=title))

    async def process_show(self, series_id: str) -> None:
        """getTvShow + processJellyfinShow: each TMDB season against Jellyfin's, counting episodes on disk."""
        if series_id in self.seen:  # several new episodes of one show in a recently-added batch
            return
        self.seen.add(series_id)
        metadata = await self.server.item(series_id)
        if not metadata or not metadata.get("Id"):
            raise ScanError("No Id metadata for this title. Skipping")
        ids = metadata.get("ProviderIds") or {}
        raw = ids.get("Tmdb") or ids.get("TheMovieDb")
        tmdb_id = int(raw) if raw and str(raw).isdigit() else None
        if not tmdb_id and ids.get("Tvdb"):
            tmdb_id = await self._tmdb_from(str(ids["Tvdb"]), "tvdb_id")
        if not tmdb_id:
            raise ScanError(f"No information found for the show: {metadata.get('Name')}")
        show = await self.tmdb.tv(tmdb_id, append="external_ids")
        jellyfin_seasons = await self.server.seasons(series_id)
        seasons: list[ProcessableSeason] = []
        for season in show.get("seasons") or []:
            number = season.get("season_number")
            if number is None or number == 0:  # Seerr's enableSpecialEpisodes defaults to off
                continue
            matched = next((s for s in jellyfin_seasons if s.get("IndexNumber") is not None and int(s["IndexNumber"]) == int(number)), None)
            episodes = 0
            if matched is not None:
                for episode in await self.server.episodes(series_id, str(matched["Id"])):
                    # combined episodes (S01E01-E02) count as each of them
                    start, end = episode.get("IndexNumber"), episode.get("IndexNumberEnd")
                    episodes += end - start + 1 if start is not None and end is not None else 1
            seasons.append(ProcessableSeason(int(number), episodes, int(season.get("episode_count") or 0)))
        tvdb_id = (int(ids["Tvdb"]) if str(ids.get("Tvdb") or "").isdigit() else None) or (show.get("external_ids") or {}).get("tvdb_id") or None
        added, title = _added(metadata), show.get("name") or metadata.get("Name") or "Unknown Title"
        await db_call(lambda db: availability.process_show(db, tmdb_id, tvdb_id, seasons, media_added_at=added, jellyfin_id=series_id, title=title))

    async def scan_library(self, library_id: str) -> None:
        start = 0
        while True:
            total, items = await self.server.library_contents(library_id, start)
            status.progress, status.total = start, total
            if not items:
                return
            for item in items:
                await self.process_item(item)
            start += len(items)
            status.progress = start
            if start >= total:
                return
            await sleep(UPDATE_RATE)

    async def scan_recent(self, library_id: str) -> None:
        items = await self.server.recently_added(library_id, self.user_id)
        status.total, status.progress = len(items), 0
        for item in items:
            await self.process_item(item)
            status.progress += 1
