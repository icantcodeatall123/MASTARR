"""Radarr and Sonarr's v3 API, enough of it for the apps made for them (after Mediarium's "works with Overseerr and
Homepage"): Mastarr answers as Radarr at /radarr/api/v3 and as Sonarr at /sonarr/api/v3, with Mastarr's API key
(X-Api-Key, or ?apikey= as Radarr allows).

Homepage's widgets (movie, series, queue, wanted/missing, calendar) and Overseerr/Jellyseerr's server settings and
requests (system/status, qualityprofile, rootfolder, tag, languageprofile, movie and series lookup and add, command,
queue) are covered. Resources carry the fields those apps read, in Radarr's and Sonarr's shapes (camelCase), built
from Mastarr's own resources; a Sonarr series is added by its TVDB id, looked up on TMDB.
TODO(ref): the rest of the v3 API (history, blocklist, releases, manual import, file and episode file editing,
notifications) isn't offered.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from mastarr import __version__, health, settings
from mastarr.auth.deps import Principal, require_admin
from mastarr.calendar import service as calendar
from mastarr.commands import commands
from mastarr.db import get_db
from mastarr.downloadclients import service as downloads
from mastarr.indexers.base import db_call
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import TmdbError
from mastarr.models import EpisodeRow, MovieMetadataRow, MovieRow, QualityProfileRow, SeriesMetadataRow, SeriesRow
from mastarr.models.tag import Tag
from mastarr.movies import rootfolders
from mastarr.movies import service as movies
from mastarr.movies import wanted as movie_wanted
from mastarr.movies.library import MovieLibrary
from mastarr.settings.sections import GeneralSettings
from mastarr.tv import service as tv_service
from mastarr.tv.library import SeriesLibrary

radarr = APIRouter(prefix="/radarr/api/v3", tags=["radarr"])
sonarr = APIRouter(prefix="/sonarr/api/v3", tags=["sonarr"])

IMAGE = "https://image.tmdb.org/t/p/original"
RADARR_VERSION = "5.14.0.9383"  # what the apps check against (Overseerr reads the major version)
SONARR_VERSION = "4.0.10.2544"


def _iso(value: str | None) -> str | None:
    return f"{value}T00:00:00Z" if value and len(value) == 10 else value


def _images(poster: str | None, backdrop: str | None) -> list[dict[str, str]]:
    out = []
    if poster:
        out.append({"coverType": "poster", "url": IMAGE + poster, "remoteUrl": IMAGE + poster})
    if backdrop:
        out.append({"coverType": "fanart", "url": IMAGE + backdrop, "remoteUrl": IMAGE + backdrop})
    return out


def _ratings(r: dict[str, Any]) -> dict[str, Any]:
    imdb, tmdb = r.get("imdb") or {}, r.get("tmdb") or {}
    return {
        "imdb": {"votes": imdb.get("votes") or 0, "value": imdb.get("value") or 0, "type": "user"},
        "tmdb": {"votes": tmdb.get("votes") or 0, "value": tmdb.get("value") or 0, "type": "user"},
    }


# -- shared --------------------------------------------------------------------------------------------------------------


def _status(app: str, version: str, db: Session) -> dict[str, Any]:
    general = settings.get(db, GeneralSettings)
    return {
        "appName": app,
        "instanceName": general.instance_name,
        "version": version,
        "buildTime": datetime(2024, 1, 1, tzinfo=UTC).isoformat(),
        "isDebug": False,
        "isProduction": True,
        "isAdmin": False,
        "isUserInteractive": False,
        "startupPath": "/app",
        "appData": "/config",
        "osName": "mastarr",
        "osVersion": __version__,
        "isDocker": os.path.exists("/.dockerenv"),
        "isLinux": True,
        "isOsx": False,
        "isWindows": False,
        "mode": "console",
        "branch": "main",
        "authentication": "external",
        "urlBase": f"/{app.lower()}",
        "runtimeVersion": "8.0.0",
        "runtimeName": "Mastarr",
        "startTime": datetime.now(UTC).isoformat(),
    }


def _profiles(db: Session, media_type: str) -> list[dict[str, Any]]:
    return [{"id": p.id, "name": p.name, "upgradeAllowed": True, "cutoff": 0, "items": []} for p in db.query(QualityProfileRow).filter_by(media_type=media_type).order_by(QualityProfileRow.id)]


def _root_folders(db: Session, media_type: str) -> list[dict[str, Any]]:
    out = []
    for row in rootfolders.all_rows(db, media_type):
        folder = rootfolders.details(db, row, with_unmapped=False)
        out.append({"id": folder.id, "path": folder.path, "accessible": folder.accessible, "freeSpace": folder.free_space or 0, "totalSpace": folder.total_space or 0, "unmappedFolders": []})
    return out


def _tags(db: Session) -> list[dict[str, Any]]:
    return [{"id": t.id, "label": t.label} for t in db.query(Tag).order_by(Tag.id)]


def _add_tag(db: Session, label: str) -> dict[str, Any]:
    label = label.strip().lower()
    existing = db.query(Tag).filter_by(label=label).one_or_none()
    if existing is None:
        existing = Tag(label=label)
        db.add(existing)
        db.flush()
    return {"id": existing.id, "label": existing.label}


def _health() -> list[dict[str, Any]]:
    return [{"source": r.get("source"), "type": (r.get("type") or "warning").lower(), "message": r.get("message"), "wikiUrl": r.get("link") or ""} for r in health.current()]


def _queue(media_type: str, page: int, page_size: int) -> dict[str, Any]:
    snapshot = downloads.current_queue().to_dict()
    records = []
    for i, item in enumerate(snapshot.get("items") or []):
        if (item.get("media_type") or "movie") != media_type:
            continue
        tracked, grab = item.get("tracked") or {}, item.get("grab") or {}
        left = item.get("remaining_time")
        record = {
            "id": i + 1,
            "title": item.get("title"),
            "size": item.get("size") or 0,
            "sizeleft": item.get("remaining_size") or 0,
            "timeleft": str(timedelta(seconds=int(left))) if left else None,
            "estimatedCompletionTime": (datetime.now(UTC) + timedelta(seconds=int(left))).isoformat() if left else None,
            "status": {"downloading": "downloading", "queued": "queued", "paused": "paused", "completed": "completed", "failed": "failed"}.get(item.get("status") or "", "warning"),
            "trackedDownloadStatus": tracked.get("status") or "ok",
            "trackedDownloadState": tracked.get("state") or "downloading",
            "statusMessages": [],
            "downloadId": item.get("download_id"),
            "protocol": "torrent",
            "downloadClient": snapshot.get("client_name"),
            "indexer": grab.get("indexer") or "",
            "outputPath": item.get("output_path"),
            "quality": grab.get("quality"),
        }
        if media_type == "movie":
            record["movieId"] = tracked.get("movie_id") or grab.get("movie_id")
        else:
            episodes = tracked.get("episodes") or []
            record["seriesId"] = tracked.get("series_id") or grab.get("series_id")
            if episodes:
                record["episodeId"] = episodes[0]["id"]
                record["seasonNumber"] = episodes[0]["season_number"]
                record["episode"] = {"id": episodes[0]["id"], "seasonNumber": episodes[0]["season_number"], "episodeNumber": episodes[0]["episode_number"], "title": episodes[0].get("title")}
        records.append(record)
    start = (page - 1) * page_size
    return {"page": page, "pageSize": page_size, "sortKey": "timeleft", "sortDirection": "ascending", "totalRecords": len(records), "records": records[start : start + page_size]}


def _queue_status(media_type: str) -> dict[str, Any]:
    records = _queue(media_type, 1, 10_000)["records"]
    errors = sum(1 for r in records if r["trackedDownloadStatus"] == "error")
    warnings = sum(1 for r in records if r["trackedDownloadStatus"] == "warning")
    return {"totalCount": len(records), "count": len(records), "unknownCount": 0, "errors": errors > 0, "warnings": warnings > 0, "unknownErrors": False, "unknownWarnings": False}


def _command(name: str, body: dict[str, Any], mapping: dict[str, tuple[str, Any]]) -> dict[str, Any]:
    if name not in mapping:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, f"Mastarr doesn't run {name} through this API")
    command, translate = mapping[name]
    commands.push(command, translate(body))
    now = datetime.now(UTC).isoformat()
    return {"id": 1, "name": name, "commandName": name, "status": "queued", "queued": now, "started": None, "trigger": "manual", "body": body}


async def _tmdb_search(media_type: str, term: str) -> list[dict[str, Any]]:
    tmdb = await metadata_service.client()
    try:
        data = await (tmdb.search_movies(term) if media_type == "movie" else tmdb.search_tv(term))
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e
    return list(data.get("results") or [])[:20]


# -- Radarr ---------------------------------------------------------------------------------------------------------------


def movie(m: dict[str, Any]) -> dict[str, Any]:
    """Mastarr's movie resource as Radarr's MovieResource."""
    file = m.get("movie_file")
    out = {
        "id": m["id"],
        "title": m["title"],
        "originalTitle": m.get("original_title") or m["title"],
        "sortTitle": m.get("sort_title"),
        "sizeOnDisk": m.get("size_on_disk") or 0,
        "status": m.get("status") or "released",
        "overview": m.get("overview") or "",
        "inCinemas": _iso(m.get("in_cinemas")),
        "physicalRelease": _iso(m.get("physical_release")),
        "digitalRelease": _iso(m.get("digital_release")),
        "images": _images(m.get("poster_path"), m.get("backdrop_path")),
        "website": "",
        "year": m.get("year") or 0,
        "hasFile": bool(m.get("has_file")),
        "youTubeTrailerId": m.get("youtube_trailer_id") or "",
        "studio": m.get("studio") or "",
        "path": m.get("path"),
        "qualityProfileId": m.get("quality_profile_id") or 0,
        "monitored": bool(m.get("monitored")),
        "minimumAvailability": m.get("minimum_availability") or "released",
        "isAvailable": bool(m.get("is_available")),
        "folderName": m.get("folder_name"),
        "runtime": m.get("runtime") or 0,
        "cleanTitle": (m.get("sort_title") or "").replace(" ", ""),
        "imdbId": m.get("imdb_id") or "",
        "tmdbId": m.get("tmdb_id"),
        "titleSlug": str(m.get("tmdb_id")),
        "rootFolderPath": m.get("root_folder_path"),
        "certification": m.get("certification") or "",
        "genres": m.get("genres") or [],
        "tags": m.get("tags") or [],
        "added": m.get("added"),
        "ratings": _ratings(m.get("ratings") or {}),
        "collection": {"title": m.get("collection_title")} if m.get("collection_title") else None,
        "statistics": {"movieFileCount": 1 if file else 0, "sizeOnDisk": m.get("size_on_disk") or 0, "releaseGroups": []},
    }
    if file:
        out["movieFile"] = {
            "id": file.get("id"),
            "movieId": m["id"],
            "relativePath": file.get("relative_path"),
            "path": file.get("path"),
            "size": file.get("size") or 0,
            "dateAdded": file.get("date_added"),
            "quality": file.get("quality"),
            "qualityCutoffNotMet": bool(file.get("quality_cutoff_not_met")),
        }
    return out


def _lookup_movie(r: dict[str, Any], existing: dict[int, dict[str, Any]]) -> dict[str, Any]:
    if r.get("id") in existing:
        return existing[r["id"]]
    date = r.get("release_date") or ""
    return {
        "id": 0,
        "title": r.get("title") or "",
        "originalTitle": r.get("original_title") or "",
        "tmdbId": r.get("id"),
        "titleSlug": str(r.get("id")),
        "year": int(date[:4]) if date[:4].isdigit() else 0,
        "overview": r.get("overview") or "",
        "images": _images(r.get("poster_path"), r.get("backdrop_path")),
        "inCinemas": _iso(date or None),
        "monitored": False,
        "hasFile": False,
        "isAvailable": False,
        "ratings": {"tmdb": {"votes": r.get("vote_count") or 0, "value": r.get("vote_average") or 0, "type": "user"}},
        "genres": [],
        "tags": [],
    }


def _movies_by_tmdb(db: Session, tmdb_ids: list[int]) -> dict[int, dict[str, Any]]:
    library = MovieLibrary(db)
    rows = db.query(MovieRow, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id.in_(tmdb_ids))
    return {meta.tmdb_id: movie(movies.movie_resource(db, library, row, meta)) for row, meta in rows}


@radarr.get("/system/status")
def radarr_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _status("Radarr", RADARR_VERSION, db)


@radarr.get("/health")
def radarr_health(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _health()


@radarr.get("/qualityprofile")
def radarr_profiles(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _profiles(db, "movie")


@radarr.get("/rootfolder")
def radarr_root_folders(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _root_folders(db, "movie")


@radarr.get("/tag")
def radarr_tags(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _tags(db)


@radarr.post("/tag", status_code=201)
def radarr_add_tag(body: dict[str, Any] = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _add_tag(db, str(body.get("label") or ""))


@radarr.get("/movie")
def radarr_movies(tmdbId: int | None = Query(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:  # noqa: N803 - Radarr's name
    if tmdbId is not None:
        found = _movies_by_tmdb(db, [tmdbId]).get(tmdbId)
        return [found] if found else []
    return [movie(m) for m in movies.all_resources(db)]


@radarr.get("/movie/lookup")
async def radarr_lookup(term: str = Query(..., min_length=1), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """MovieLookupController: "tmdb:<id>", "imdb:<tt id>" or words."""
    term = term.strip()
    if term.lower().startswith("tmdb:") and term[5:].strip().isdigit():
        tmdb = await metadata_service.client()
        try:
            results = [await tmdb.movie(int(term[5:].strip()), append="")]
        except TmdbError:
            results = []
    elif term.lower().startswith("imdb:"):
        tmdb = await metadata_service.client()
        results = list((await tmdb.find(term[5:].strip(), "imdb_id")).get("movie_results") or [])
    else:
        results = await _tmdb_search("movie", term)
    existing = await db_call(lambda db: _movies_by_tmdb(db, [r["id"] for r in results if r.get("id")]))
    return [_lookup_movie(r, existing) for r in results if r.get("id")]


@radarr.get("/movie/{movie_id}")
def radarr_movie(movie_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    row = db.get(MovieRow, movie_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie not found")
    return movie(movies.movie_resource(db, MovieLibrary(db), row))


@radarr.post("/movie", status_code=201)
async def radarr_add_movie(body: dict[str, Any] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """MovieController.AddMovie: what Overseerr sends (tmdbId, qualityProfileId, rootFolderPath, monitored,
    minimumAvailability, tags, addOptions.searchForMovie)."""
    from mastarr.api.v1.movies import MovieIn, _add

    options = body.get("addOptions") or {}
    item = MovieIn(
        tmdb_id=int(body.get("tmdbId") or 0),
        quality_profile_id=body.get("qualityProfileId") or None,
        root_folder_path=body.get("rootFolderPath") or None,
        path=body.get("path") if not body.get("rootFolderPath") else None,
        monitored=bool(body.get("monitored", True)),
        minimum_availability=body.get("minimumAvailability") if body.get("minimumAvailability") in ("announced", "inCinemas", "released") else "released",
        tags=[int(t) for t in body.get("tags") or []],
        search_for_movie=bool(options.get("searchForMovie")),
    )
    resource = await _add(item)
    commands.push("refresh_movie", {"movie_ids": [resource["id"]]}, trigger="system")
    return movie(resource)


@radarr.put("/movie/{movie_id}")
@radarr.put("/movie")
def radarr_update_movie(body: dict[str, Any] = Body(...), movie_id: int | None = None, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    row = db.get(MovieRow, movie_id or int(body.get("id") or 0))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Movie not found")
    changes: dict[str, Any] = {}
    if "monitored" in body:
        changes["monitored"] = bool(body["monitored"])
    if body.get("qualityProfileId"):
        changes["quality_profile_id"] = int(body["qualityProfileId"])
    if body.get("minimumAvailability") in ("announced", "inCinemas", "released"):
        changes["minimum_availability"] = body["minimumAvailability"]
    if isinstance(body.get("tags"), list):
        changes["tags"] = [int(t) for t in body["tags"]]
    try:
        movies.update_movie(db, row, changes)
    except movies.MovieValidationError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, e.errors) from e
    return movie(movies.movie_resource(db, MovieLibrary(db), row))


@radarr.get("/queue")
def radarr_queue(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=10_000), _: Principal = Depends(require_admin)) -> dict[str, Any]:  # noqa: N803
    return _queue("movie", page, pageSize)


@radarr.get("/queue/status")
def radarr_queue_status(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _queue_status("movie")


@radarr.get("/calendar")
def radarr_calendar(
    start: datetime | None = Query(None), end: datetime | None = Query(None), unmonitored: bool = Query(False), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> list[dict[str, Any]]:
    """CalendarController: the movies with a release in the window (today to two days on by default)."""
    begin = start or datetime.now(UTC)
    window = calendar.Window(begin, end or begin + timedelta(days=2))
    ids = list(dict.fromkeys(e["movie_id"] for e in calendar.movie_events(db, window, unmonitored)))
    library = MovieLibrary(db)
    return [movie(movies.movie_resource(db, library, row)) for row in db.query(MovieRow).filter(MovieRow.id.in_(ids))]


@radarr.get("/wanted/missing")
def radarr_missing(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=1000), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:  # noqa: N803
    ids = movie_wanted.missing_ids(db)
    library = MovieLibrary(db)
    page_ids = ids[(page - 1) * pageSize : page * pageSize]
    records = [movie(movies.movie_resource(db, library, row)) for row in db.query(MovieRow).filter(MovieRow.id.in_(page_ids))]
    return {"page": page, "pageSize": pageSize, "totalRecords": len(ids), "records": records}


RADARR_COMMANDS: dict[str, tuple[str, Any]] = {
    "MoviesSearch": ("movies_search", lambda b: {"movie_ids": [int(i) for i in b.get("movieIds") or []]}),
    "RefreshMovie": ("refresh_movie", lambda b: {"movie_ids": [int(i) for i in b.get("movieIds") or []]}),
    "RescanMovie": ("rescan_movie", lambda b: {"movie_ids": [int(b["movieId"])]} if b.get("movieId") else {"movie_ids": []}),
    "MissingMoviesSearch": ("missing_movies_search", lambda b: {}),
    "CutOffUnmetMoviesSearch": ("cutoff_unmet_movies_search", lambda b: {}),
    "RssSync": ("rss_sync", lambda b: {}),
}


@radarr.post("/command", status_code=201)
def radarr_command(body: dict[str, Any] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _command(str(body.get("name") or ""), body, RADARR_COMMANDS)


# -- Sonarr ---------------------------------------------------------------------------------------------------------------


def series(s: dict[str, Any]) -> dict[str, Any]:
    """Mastarr's series resource as Sonarr's SeriesResource."""
    stats = s.get("statistics") or {}

    def season_stats(st: dict[str, Any]) -> dict[str, Any]:
        return {
            "episodeFileCount": st.get("episode_file_count") or 0,
            "episodeCount": st.get("episode_count") or 0,
            "totalEpisodeCount": st.get("total_episode_count") or 0,
            "sizeOnDisk": st.get("size_on_disk") or 0,
            "percentOfEpisodes": st.get("percent_of_episodes") or 0,
            "nextAiring": _iso(st.get("next_airing")),
            "previousAiring": _iso(st.get("previous_airing")),
        }

    seasons = [{"seasonNumber": x["season_number"], "monitored": bool(x.get("monitored")), "statistics": season_stats(x.get("statistics") or {})} for x in s.get("seasons") or []]
    imdb = (s.get("ratings") or {}).get("imdb") or {}
    return {
        "id": s["id"],
        "title": s["title"],
        "sortTitle": s.get("sort_title"),
        "status": (s.get("status") or "continuing").lower(),
        "ended": (s.get("status") or "").lower() == "ended",
        "overview": s.get("overview") or "",
        "network": s.get("network") or "",
        "images": _images(s.get("poster_path"), s.get("backdrop_path")),
        "seasons": seasons,
        "year": s.get("year") or 0,
        "path": s.get("path"),
        "qualityProfileId": s.get("quality_profile_id") or 0,
        "languageProfileId": 1,
        "seasonFolder": bool(s.get("season_folder", True)),
        "monitored": bool(s.get("monitored")),
        "monitorNewItems": s.get("monitor_new_items") or "all",
        "runtime": s.get("runtime") or 0,
        "tvdbId": s.get("tvdb_id") or 0,
        "tmdbId": s.get("tmdb_id"),
        "imdbId": s.get("imdb_id") or "",
        "titleSlug": str(s.get("tvdb_id") or s.get("tmdb_id")),
        "rootFolderPath": s.get("root_folder_path"),
        "certification": s.get("certification") or "",
        "genres": s.get("genres") or [],
        "tags": s.get("tags") or [],
        "added": s.get("added"),
        "firstAired": _iso(s.get("first_aired")),
        "seriesType": s.get("series_type") or "standard",
        "ratings": {"votes": imdb.get("votes") or 0, "value": imdb.get("value") or 0},
        "statistics": {"seasonCount": sum(1 for x in seasons if x["seasonNumber"] > 0), **season_stats(stats)},
    }


def _series_where(db: Session, *filters: Any) -> list[dict[str, Any]]:
    library = SeriesLibrary(db)
    rows = db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(*filters)
    return [series(tv_service.series_resource(db, library, row, meta)) for row, meta in rows]


async def _tvdb_to_tmdb(tvdb_id: int) -> int | None:
    tmdb = await metadata_service.client()
    try:
        found = (await tmdb.find(str(tvdb_id), "tvdb_id")).get("tv_results") or []
    except TmdbError:
        return None
    return int(found[0]["id"]) if found else None


def _lookup_series(details: dict[str, Any], tvdb_id: int | None) -> dict[str, Any]:
    first = details.get("first_air_date") or ""
    seasons = [{"seasonNumber": s.get("season_number"), "monitored": True} for s in details.get("seasons") or []]
    return {
        "id": 0,
        "title": details.get("name") or "",
        "sortTitle": (details.get("name") or "").lower(),
        "status": (details.get("status") or "continuing").lower(),
        "overview": details.get("overview") or "",
        "network": ((details.get("networks") or [{}])[0] or {}).get("name") or "",
        "images": _images(details.get("poster_path"), details.get("backdrop_path")),
        "seasons": seasons,
        "year": int(first[:4]) if first[:4].isdigit() else 0,
        "tvdbId": tvdb_id or ((details.get("external_ids") or {}).get("tvdb_id")) or 0,
        "tmdbId": details.get("id"),
        "imdbId": (details.get("external_ids") or {}).get("imdb_id") or "",
        "titleSlug": str(tvdb_id or details.get("id")),
        "firstAired": _iso(first or None),
        "monitored": False,
        "genres": [g.get("name") for g in details.get("genres") or []],
        "tags": [],
        "seriesType": "standard",
        "ratings": {"votes": details.get("vote_count") or 0, "value": details.get("vote_average") or 0},
    }


@sonarr.get("/system/status")
def sonarr_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _status("Sonarr", SONARR_VERSION, db)


@sonarr.get("/health")
def sonarr_health(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _health()


@sonarr.get("/qualityprofile")
def sonarr_profiles(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _profiles(db, "tv")


@sonarr.get("/languageprofile")
def sonarr_language_profiles(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """Sonarr 3's language profiles, for apps that still ask: one, since profiles carry the language."""
    return [{"id": 1, "name": "Profile language", "upgradeAllowed": True, "cutoff": {"id": 1, "name": "English"}, "languages": []}]


@sonarr.get("/rootfolder")
def sonarr_root_folders(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _root_folders(db, "tv")


@sonarr.get("/tag")
def sonarr_tags(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    return _tags(db)


@sonarr.post("/tag", status_code=201)
def sonarr_add_tag(body: dict[str, Any] = Body(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _add_tag(db, str(body.get("label") or ""))


@sonarr.get("/series")
def sonarr_series(tvdbId: int | None = Query(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:  # noqa: N803
    if tvdbId is not None:
        return _series_where(db, SeriesMetadataRow.tvdb_id == tvdbId)
    return [series(s) for s in tv_service.all_resources(db)]


@sonarr.get("/series/lookup")
async def sonarr_lookup(term: str = Query(..., min_length=1), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    """SeriesLookupController: "tvdb:<id>", "tmdb:<id>" or words. Series in the library come back with their id."""
    term = term.strip()
    tmdb = await metadata_service.client()
    tvdb_id: int | None = None
    try:
        if term.lower().startswith("tvdb:") and term[5:].strip().isdigit():
            tvdb_id = int(term[5:].strip())
            tmdb_id = await _tvdb_to_tmdb(tvdb_id)
            ids = [tmdb_id] if tmdb_id else []
        elif term.lower().startswith("tmdb:") and term[5:].strip().isdigit():
            ids = [int(term[5:].strip())]
        else:
            ids = [r["id"] for r in await _tmdb_search("tv", term)][:10]
        found = [await tmdb.tv(i, append="external_ids") for i in ids]
    except TmdbError as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"TMDB: {e}") from e
    existing = await db_call(lambda db: {s["tmdbId"]: s for s in _series_where(db, SeriesMetadataRow.tmdb_id.in_([d.get("id") for d in found]))})
    return [existing.get(d.get("id")) or _lookup_series(d, tvdb_id) for d in found]


@sonarr.get("/series/{series_id}")
def sonarr_one(series_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    found = _series_where(db, SeriesRow.id == series_id)
    if not found:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Series not found")
    return found[0]


@sonarr.post("/series", status_code=201)
async def sonarr_add_series(body: dict[str, Any] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """SeriesController.AddSeries: what Overseerr sends (tvdbId, qualityProfileId, seasons[].monitored,
    seasonFolder, rootFolderPath, seriesType, monitored, tags, addOptions)."""
    from mastarr.api.v1.series import _store_metadata

    tmdb_id = int(body.get("tmdbId") or 0) or (await _tvdb_to_tmdb(int(body.get("tvdbId") or 0)) if body.get("tvdbId") else None)
    if not tmdb_id:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "TMDB has no series with this TVDB id")
    options = body.get("addOptions") or {}
    given = body.get("seasons")
    await _store_metadata(tmdb_id)

    def add(db: Session) -> dict[str, Any]:
        try:
            row = tv_service.add_series(
                db,
                tmdb_id=tmdb_id,
                quality_profile_id=body.get("qualityProfileId") or None,
                root_folder_path=body.get("rootFolderPath") or None,
                path=body.get("path") if not body.get("rootFolderPath") else None,
                monitored=bool(body.get("monitored", True)),
                series_type=body.get("seriesType") if body.get("seriesType") in ("standard", "daily", "anime") else "standard",
                season_folder=bool(body.get("seasonFolder", True)),
                tags=[int(t) for t in body.get("tags") or []],
                monitor="skip" if isinstance(given, list) else "all",  # Seerr's way: the seasons it sends say what's monitored
                search_for_missing_episodes=bool(options.get("searchForMissingEpisodes")),
                search_for_cutoff_unmet_episodes=bool(options.get("searchForCutoffUnmetEpisodes")),
                monitored_seasons=[int(x["seasonNumber"]) for x in given if x.get("monitored")] if isinstance(given, list) else None,
            )
        except tv_service.SeriesValidationError as e:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, e.errors) from e
        return tv_service.series_resource(db, SeriesLibrary(db), row)

    resource = await db_call(add)
    commands.push("refresh_series", {"series_ids": [resource["id"]]}, trigger="system")
    return series(resource)


@sonarr.put("/series/{series_id}")
@sonarr.put("/series")
def sonarr_update_series(body: dict[str, Any] = Body(...), series_id: int | None = None, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    row = db.get(SeriesRow, series_id or int(body.get("id") or 0))
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Series not found")
    changes: dict[str, Any] = {}
    if "monitored" in body:
        changes["monitored"] = bool(body["monitored"])
    if body.get("qualityProfileId"):
        changes["quality_profile_id"] = int(body["qualityProfileId"])
    if isinstance(body.get("tags"), list):
        changes["tags"] = [int(t) for t in body["tags"]]
    if isinstance(body.get("seasons"), list):
        changes["seasons"] = [{"season_number": int(s["seasonNumber"]), "monitored": bool(s.get("monitored"))} for s in body["seasons"]]
    try:
        tv_service.update_series(db, row, changes)
    except tv_service.SeriesValidationError as e:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, e.errors) from e
    return _series_where(db, SeriesRow.id == row.id)[0]


@sonarr.get("/episode")
def sonarr_episodes(seriesId: int = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:  # noqa: N803
    return [_episode(e) for e in db.query(EpisodeRow).filter(EpisodeRow.series_id == seriesId).order_by(EpisodeRow.season_number, EpisodeRow.episode_number)]


def _episode(e: EpisodeRow, show: dict[str, Any] | None = None) -> dict[str, Any]:
    out = {
        "id": e.id,
        "seriesId": e.series_id,
        "episodeFileId": e.episode_file_id or 0,
        "seasonNumber": e.season_number,
        "episodeNumber": e.episode_number,
        "title": e.title or "",
        "airDate": e.air_date.isoformat() if e.air_date else None,
        "airDateUtc": (e.air_date_utc.isoformat() if e.air_date_utc else (f"{e.air_date.isoformat()}T00:00:00Z" if e.air_date else None)),
        "overview": e.overview or "",
        "hasFile": bool(e.episode_file_id),
        "monitored": e.monitored,
        "absoluteEpisodeNumber": e.absolute_episode_number,
        "runtime": e.runtime or 0,
    }
    if show is not None:
        out["series"] = show
    return out


@sonarr.get("/calendar")
def sonarr_calendar(
    start: datetime | None = Query(None),
    end: datetime | None = Query(None),
    unmonitored: bool = Query(False),
    includeSeries: bool = Query(False),  # noqa: N803
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> list[dict[str, Any]]:
    begin = start or datetime.now(UTC)
    window = calendar.Window(begin, end or begin + timedelta(days=2))
    events = calendar.episode_events(db, window, unmonitored)
    rows = {e.id: e for e in db.query(EpisodeRow).filter(EpisodeRow.id.in_([ev["episode_id"] for ev in events]))}
    shows: dict[int, dict[str, Any]] = {}
    if includeSeries:
        shows = {s["id"]: s for s in _series_where(db, SeriesRow.id.in_({ev["series_id"] for ev in events}))}
    return [_episode(rows[ev["episode_id"]], shows.get(ev["series_id"])) for ev in events if ev["episode_id"] in rows]


@sonarr.get("/queue")
def sonarr_queue(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=10_000), _: Principal = Depends(require_admin)) -> dict[str, Any]:  # noqa: N803
    return _queue("tv", page, pageSize)


@sonarr.get("/queue/status")
def sonarr_queue_status(_: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _queue_status("tv")


@sonarr.get("/wanted/missing")
def sonarr_missing(page: int = Query(1, ge=1), pageSize: int = Query(20, ge=1, le=1000), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> dict[str, Any]:  # noqa: N803
    from mastarr.tv import search as tv_search

    by_series = tv_search.wanted_episodes(db, "missing")
    ids = sorted(i for episode_ids in by_series.values() for i in episode_ids)
    page_ids = ids[(page - 1) * pageSize : page * pageSize]
    records = [_episode(e) for e in db.query(EpisodeRow).filter(EpisodeRow.id.in_(page_ids))]
    return {"page": page, "pageSize": pageSize, "totalRecords": len(ids), "records": records}


SONARR_COMMANDS: dict[str, tuple[str, Any]] = {
    "SeriesSearch": ("episode_search", lambda b: {"series_id": int(b["seriesId"])}),
    "SeasonSearch": ("episode_search", lambda b: {"series_id": int(b["seriesId"]), "season_number": int(b["seasonNumber"])}),
    "EpisodeSearch": ("episode_search", lambda b: _episode_search(b)),
    "RefreshSeries": ("refresh_series", lambda b: {"series_ids": [int(b["seriesId"])]} if b.get("seriesId") else {}),
    "RescanSeries": ("rescan_series", lambda b: {"series_ids": [int(b["seriesId"])]} if b.get("seriesId") else {"series_ids": []}),
    "MissingEpisodeSearch": ("missing_episode_search", lambda b: {}),
    "CutoffUnmetEpisodeSearch": ("cutoff_unmet_episode_search", lambda b: {}),
    "RssSync": ("rss_sync", lambda b: {}),
}


def _episode_search(body: dict[str, Any]) -> dict[str, Any]:
    from mastarr.db import session_scope

    ids = [int(i) for i in body.get("episodeIds") or []]
    with session_scope() as db:
        first = db.get(EpisodeRow, ids[0]) if ids else None
    if first is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "No episodes given")
    return {"series_id": first.series_id, "episode_ids": ids}


@sonarr.post("/command", status_code=201)
def sonarr_command(body: dict[str, Any] = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    return _command(str(body.get("name") or ""), body, SONARR_COMMANDS)
