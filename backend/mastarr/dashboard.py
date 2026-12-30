"""The Dashboard's panels that read the database (Mastarr's addition): the tracked drives with how soon each fills up,
the library's growth month by month, what downloads brought in lately and the Wanted totals. The rest of the Dashboard
reads the pages' own endpoints (the queue, health, requests, Server Stats, Downloading Soon, achievements).

How soon a drive fills up is its free space over the last 30 days' pace: what downloads imported onto it (history's
sizes), so a Library Import of folders already there doesn't count as growth. Upgrades count their whole new file; the
file they replaced waits in the recycle bin on the same drive until the cleanup anyway.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from mastarr import drivespace, history, settings, upgrades
from mastarr.db import utcnow
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    HistoryEventType,
    HistoryRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    RootFolderRow,
    SeriesMetadataRow,
    SeriesRow,
)
from mastarr.models.media import MediaRow
from mastarr.movies import wanted as movie_wanted
from mastarr.posters import service as posters
from mastarr.settings.sections import StorageSettings
from mastarr.tv import wanted as tv_wanted

PACE_DAYS = 30
RECENT = 12  # titles in Recently Added
RECENT_EVENTS = 400  # import events looked through for them


def drives(db: Session) -> list[dict[str, Any]]:
    """The tracked drives (Drive Space), each with what downloads put on it in the last 30 days and the days until it's
    full at that pace (None: offline, or nothing added)."""
    tracked = drivespace.tracked_drives(db, settings.get(db, StorageSettings).drives)
    if not tracked:
        return []
    owner = drivespace.drive_of(tracked, [r for (r,) in db.query(RootFolderRow.path)])
    added = [0] * len(tracked)
    seen: set[str] = set()
    since = utcnow() - timedelta(days=PACE_DAYS)
    for (data,) in db.query(HistoryRow.data).filter(HistoryRow.event_type == HistoryEventType.IMPORTED, HistoryRow.date >= since):
        path, size = (data or {}).get("imported_path"), (data or {}).get("size")
        if not path or not size or path in seen:  # a multi-episode file is recorded once per episode
            continue
        seen.add(path)
        i = owner(path)
        if i is not None:
            added[i] += int(size)
    for drive, n in zip(tracked, added, strict=True):
        per_day = n / PACE_DAYS
        drive["added_recently"] = n
        drive["pace_days"] = PACE_DAYS
        drive["days_until_full"] = round(drive["free"] / per_day) if drive["online"] and drive["free"] is not None and per_day > 0 else None
    return tracked


GROWTH_POINTS = 24  # at most this many month ends


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _arrivals(db: Session) -> list[tuple[datetime, int]]:
    """Every title on disk: when it joined the library (the earlier of when Mastarr added it and when Plex did: a library
    imported from Radarr or Sonarr is all "added" the day of the import; Plex remembers when each title arrived) and the
    bytes of its files now."""
    plex = {(m, t): _aware(a) for m, t, a in db.query(MediaRow.media_type, MediaRow.tmdb_id, MediaRow.media_added_at).filter(MediaRow.media_added_at.is_not(None))}

    def joined(media_type: str, tmdb_id: int, added: datetime) -> datetime:
        added = _aware(added)
        seen = plex.get((media_type, tmdb_id))
        return min(added, seen) if seen else added

    movies = (
        db.query(MovieRow.added, MovieMetadataRow.tmdb_id, MovieFileRow.size)
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .join(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id)
    )
    out = [(joined("movie", tmdb_id, added), int(size or 0)) for added, tmdb_id, size in movies]
    on_disk = dict(db.query(EpisodeFileRow.series_id, func.sum(EpisodeFileRow.size)).group_by(EpisodeFileRow.series_id).all())
    series = db.query(SeriesRow.id, SeriesRow.added, SeriesMetadataRow.tmdb_id).join(SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id)
    out += [(joined("tv", tmdb_id, added), int(on_disk[sid] or 0)) for sid, added, tmdb_id in series if sid in on_disk]
    return out


def month_ends(first: datetime, now: datetime) -> list[datetime]:
    """Month ends from the first title's month to now, thinned to at most GROWTH_POINTS (the last is now)."""
    months = []
    y, m = first.year, first.month
    while (y, m) <= (now.year, now.month):
        months.append((y, m))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    step = max(1, -(-len(months) // GROWTH_POINTS))
    out = []
    for y, m in months[::-1][::step][::-1]:
        ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
        out.append(min(now, datetime(ny, nm, 1, tzinfo=UTC)))
    return out


def growth(db: Session, now: datetime | None = None) -> list[dict[str, Any]]:
    """The library at each month's end: titles on disk then and the size of their files now."""
    now = now or datetime.now(UTC)
    titles = sorted(_arrivals(db))
    if not titles:
        return []
    out, i, count, size = [], 0, 0, 0
    for point in month_ends(titles[0][0], now):
        while i < len(titles) and titles[i][0] <= point:
            count, size, i = count + 1, size + titles[i][1], i + 1
        out.append({"date": point.date().isoformat(), "titles": count, "bytes": size})
    return out


def downloaded(db: Session, days: int = 30, now: datetime | None = None) -> list[dict[str, Any]]:
    """How much downloads brought into the library each day, the last `days` days in the app's time zone (after
    Mediarium's statistics): the imported files' sizes, a file counted once however many episodes it holds."""
    from zoneinfo import ZoneInfo

    from mastarr.settings.sections import GeneralSettings

    try:
        zone = ZoneInfo(settings.get(db, GeneralSettings).timezone)
    except Exception:  # noqa: BLE001
        zone = ZoneInfo("UTC")
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    first = today - timedelta(days=days - 1)
    since = datetime.combine(first, datetime.min.time(), zone).astimezone(UTC)
    totals = {first + timedelta(days=i): [0, 0] for i in range(days)}
    seen: set[str] = set()
    rows = db.query(HistoryRow.date, HistoryRow.data).filter(HistoryRow.event_type == HistoryEventType.IMPORTED, HistoryRow.date >= since)
    for date, data in rows:
        data = data or {}
        path = str(data.get("imported_path") or "")
        if path in seen:
            continue
        seen.add(path)
        day = date.astimezone(zone).date()
        if day in totals:
            totals[day][0] += int(data.get("size") or 0)
            totals[day][1] += 1
    return [{"date": day.isoformat(), "bytes": size, "files": files} for day, (size, files) in totals.items()]


def _episode_label(season: int, episode: int) -> str:
    return f"S{season:02d}E{episode:02d}"


def recent(db: Session) -> list[dict[str, Any]]:
    """The last titles downloads brought in new, newest first: one card a title (a series' episodes together) with the
    quality. Upgrades of files already there are left out: they aren't new to the library."""
    cards: dict[tuple[str, int], dict[str, Any]] = {}
    episodes: dict[tuple[str, int], set[int]] = {}
    rows = (
        db.query(HistoryRow.movie_id, HistoryRow.series_id, HistoryRow.episode_id, HistoryRow.date, HistoryRow.quality)
        .filter(HistoryRow.event_type == HistoryEventType.IMPORTED, (HistoryRow.movie_id.is_not(None)) | (HistoryRow.series_id.is_not(None)), history.not_upgrade())
        .order_by(HistoryRow.date.desc(), HistoryRow.id.desc())
        .limit(RECENT_EVENTS)
    )
    for movie_id, series_id, episode_id, date, quality in rows:
        key = ("movie", movie_id) if movie_id else ("tv", series_id)
        if key not in cards:
            if len(cards) == RECENT:
                continue
            cards[key] = {"media_type": key[0], "id": key[1], "date": date, "quality": ((quality or {}).get("quality") or {}).get("name")}
            episodes[key] = set()
        if episode_id:
            episodes[key].add(episode_id)
    meta = titles(db, [i for (t, i) in cards if t == "movie"], [i for (t, i) in cards if t == "tv"])
    wanted_episodes = {e for ids in episodes.values() for e in ids}
    numbers = {i: (s, n) for i, s, n in db.query(EpisodeRow.id, EpisodeRow.season_number, EpisodeRow.episode_number).filter(EpisodeRow.id.in_(wanted_episodes))}
    out = []
    for key, card in cards.items():
        if key not in meta:  # deleted since
            continue
        labels = sorted(numbers[e] for e in episodes[key] if e in numbers)
        out.append({**card, **meta[key], "episodes": [_episode_label(s, n) for s, n in labels]})
    return out


def titles(db: Session, movie_ids: list[int], series_ids: list[int]) -> dict[tuple[str, int], dict[str, Any]]:
    """Library titles' names and posters (the TMDB one and any made on Library > Posters), by (media type, id)."""
    meta = {
        ("movie", i): (m.tmdb_id, m.title, m.year, m.poster_path)
        for i, m in db.query(MovieRow.id, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieRow.id.in_(movie_ids))
    }
    meta |= {
        ("tv", i): (m.tmdb_id, m.title, m.year, m.poster_path)
        for i, m in db.query(SeriesRow.id, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id.in_(series_ids))
    }
    art = {"movie": posters.library_art(db, "movie", movie_ids), "tv": posters.library_art(db, "tv", series_ids)}
    return {
        key: {"tmdb_id": tmdb_id, "title": title, "year": year, "poster_path": poster_path, "poster_art": art[key[0]].get(key[1])}
        for key, (tmdb_id, title, year, poster_path) in meta.items()
    }


def wanted(db: Session) -> dict[str, dict[str, int]]:
    """Wanted's totals (monitored titles): missing, below the cutoff, and the upgrades the scheduled search gave up on."""
    return {
        "movie": {
            "missing": len(movie_wanted.missing_ids(db)),
            "cutoff": len(movie_wanted.cutoff_unmet_ids(db)),
            "stopped": len(upgrades.stopped(db, "movie")),
        },
        "tv": {
            # the totals Wanted's pages show, without building a page
            "missing": tv_wanted.missing_count(db),
            "cutoff": len(tv_wanted.cutoff_unmet_episode_ids(db)),
            "stopped": len(upgrades.stopped(db, "tv")),
        },
    }


# -- Library Makeup ----------------------------------------------------------------------------------------------------

RESOLUTIONS = (("2160p", 2160), ("1080p", 1080), ("720p", 720), ("SD", 1))  # a file's bucket: the first it reaches
CODECS = {"hevc": "HEVC", "h265": "HEVC", "x265": "HEVC", "h264": "H.264", "x264": "H.264", "avc": "H.264", "av1": "AV1", "vc1": "VC-1", "mpeg2video": "MPEG-2", "mpeg4": "MPEG-4", "xvid": "MPEG-4", "divx": "MPEG-4"}
LOSSLESS = {"truehd", "flac", "alac", "pcm_s16le", "pcm_s24le", "pcm_s32le", "pcm_bluray", "pcm_dvd"}
TOP_GROUPS = 6


def _zone(db: Session) -> Any:
    from zoneinfo import ZoneInfo

    from mastarr.settings.sections import GeneralSettings

    try:
        return ZoneInfo(settings.get(db, GeneralSettings).timezone)
    except Exception:  # noqa: BLE001
        return ZoneInfo("UTC")


def _resolution(value: int | None) -> str:
    return next((label for label, least in RESOLUTIONS if (value or 0) >= least), "Unknown")


def library(db: Session) -> dict[str, Any]:
    """What the library is made of (Mastarr's addition): titles and files, the files' resolutions (by their quality)
    for movies and episodes, and from their media info the video codecs, dynamic range, audio and running time; the
    release groups with the most files."""
    out: dict[str, Any] = {
        "movies": {
            "total": db.query(MovieRow).count(),
            "on_disk": db.query(MovieRow).filter(MovieRow.movie_file_id != 0).count(),
            "monitored_on_disk": db.query(MovieRow).filter(MovieRow.movie_file_id != 0, MovieRow.monitored.is_(True), MovieRow.quality_profile_id.is_not(None)).count(),
        },
        "series": {
            "total": db.query(SeriesRow).count(),
            "episodes": db.query(EpisodeRow).filter(EpisodeRow.season_number > 0).count(),
            "episodes_on_disk": db.query(EpisodeRow).filter(EpisodeRow.season_number > 0, EpisodeRow.episode_file_id != 0).count(),
            "monitored_on_disk": db.query(EpisodeRow)
            .join(SeriesRow, EpisodeRow.series_id == SeriesRow.id)
            .filter(EpisodeRow.episode_file_id != 0, EpisodeRow.monitored.is_(True), SeriesRow.monitored.is_(True), SeriesRow.quality_profile_id.is_not(None))
            .count(),
        },
    }
    codecs: dict[str, int] = {}
    hdr = {"dolby_vision": 0, "hdr10_plus": 0, "hdr": 0, "sdr": 0}
    audio = {"atmos": 0, "lossless": 0, "surround": 0, "stereo": 0}
    groups: dict[str, int] = {}
    files = size = analyzed = run_time = 0
    for key, model in (("movies", MovieFileRow), ("series", EpisodeFileRow)):
        mix = {label: {"label": label, "files": 0, "bytes": 0} for label in [*(r[0] for r in RESOLUTIONS), "Unknown"]}
        info = model.media_info
        rows = db.query(
            model.size,
            model.release_group,
            func.json_extract(model.quality, "$.quality.resolution"),
            func.coalesce(func.json_extract(info, "$.video_format"), func.json_extract(info, "$.videoCodec")),
            func.json_extract(info, "$.video_hdr_format"),
            func.json_extract(info, "$.audio_format"),
            func.json_extract(info, "$.audio_profile"),
            func.json_extract(info, "$.audio_channels"),
            func.json_extract(info, "$.run_time"),
        )
        for file_size, group, resolution, codec, hdr_format, audio_format, profile, channels, seconds in rows:
            bucket = mix[_resolution(resolution)]
            bucket["files"] += 1
            bucket["bytes"] += file_size or 0
            files, size = files + 1, size + (file_size or 0)
            if group:
                groups[group] = groups.get(group, 0) + 1
            if not codec:  # not analyzed yet
                continue
            analyzed += 1
            run_time += int(seconds or 0)
            name = CODECS.get(str(codec).lower(), str(codec).upper())
            codecs[name] = codecs.get(name, 0) + 1
            level = int(hdr_format or 0)
            hdr["dolby_vision" if 5 <= level <= 9 else "hdr10_plus" if level == 3 else "hdr" if level else "sdr"] += 1
            profile = profile or ""
            if "Atmos" in profile:
                audio["atmos"] += 1
            if audio_format in LOSSLESS or profile.startswith("DTS-HD MA"):
                audio["lossless"] += 1
            if (channels or 0) >= 6:
                audio["surround"] += 1
            elif channels:
                audio["stereo"] += 1
        out[key]["resolutions"] = list(mix.values())
    return out | {
        "files": files,
        "bytes": size,
        "analyzed": analyzed,
        "run_time": run_time,
        "codecs": [{"name": n, "files": c} for n, c in sorted(codecs.items(), key=lambda kv: -kv[1])],
        "hdr": hdr,
        "audio": audio,
        "groups": [{"name": n, "files": c} for n, c in sorted(groups.items(), key=lambda kv: (-kv[1], kv[0].lower()))[:TOP_GROUPS]],
    }


# -- Pipeline ----------------------------------------------------------------------------------------------------------

PIPELINE_DAYS = 14  # the daily chart
WINDOW_DAYS = 30  # totals, sources, indexers, the import clock


def pipeline(db: Session, now: datetime | None = None) -> dict[str, Any]:
    """How downloads moved lately (Mastarr's addition): grabbed, imported and failed a day for two weeks; the last 30
    days' totals, success rate (of downloads that finished one way or the other), the median time from grab to
    import, where grabs came from (RSS or which search) and from which indexer, and the hour of the day imports land.
    Each download counts once: grabs and failures by download, imports by file."""
    zone = _zone(db)
    today = (now or datetime.now(UTC)).astimezone(zone).date()
    first_window = today - timedelta(days=WINDOW_DAYS - 1)
    first_day = today - timedelta(days=PIPELINE_DAYS - 1)
    since = datetime.combine(first_window, datetime.min.time(), zone).astimezone(UTC)
    days = {first_day + timedelta(days=i): {"grabbed": 0, "imported": 0, "failed": 0} for i in range(PIPELINE_DAYS)}
    totals = {"grabbed": 0, "imported": 0, "failed": 0, "upgrades": 0}
    sources: dict[str, int] = {}
    indexers: dict[str, int] = {}
    hours = [0] * 24
    seen: set[tuple[str, str]] = set()
    imported_at: dict[str, datetime] = {}
    outcome: dict[str, bool] = {}
    rows = (
        db.query(HistoryRow.id, HistoryRow.event_type, HistoryRow.date, HistoryRow.download_id, HistoryRow.data)
        .filter(HistoryRow.event_type.in_([HistoryEventType.GRABBED, HistoryEventType.IMPORTED, HistoryEventType.FAILED]), HistoryRow.date >= since)
        .order_by(HistoryRow.date, HistoryRow.id)
    )
    for row_id, event, date, download_id, data in rows:
        data = data or {}
        key = str(data.get("imported_path") or f"#{row_id}") if event == HistoryEventType.IMPORTED else (download_id or f"#{row_id}")
        if (event, key) in seen:  # a row per episode: a season pack is one download, one file
            continue
        seen.add((event, key))
        local = date.astimezone(zone)
        totals[event] += 1
        if local.date() in days:
            days[local.date()][event] += 1
        if event == HistoryEventType.GRABBED:
            source = str(data.get("release_source") or "unknown")
            sources[source] = sources.get(source, 0) + 1
            indexer = str(data.get("indexer") or "Unknown")
            indexers[indexer] = indexers.get(indexer, 0) + 1
        elif event == HistoryEventType.IMPORTED:
            hours[local.hour] += 1
            if data.get("upgrade"):
                totals["upgrades"] += 1
            if download_id:
                imported_at.setdefault(download_id, date)
                outcome[download_id] = True
        elif download_id:
            outcome.setdefault(download_id, False)
    grabbed: dict[str, datetime] = {}
    ids = list(imported_at)
    for start in range(0, len(ids), 500):
        chunk = ids[start : start + 500]
        for download_id, date in db.query(HistoryRow.download_id, HistoryRow.date).filter(HistoryRow.event_type == HistoryEventType.GRABBED, HistoryRow.download_id.in_(chunk)):
            if download_id not in grabbed or date < grabbed[download_id]:
                grabbed[download_id] = date
    waits = sorted((imported_at[d] - grabbed[d]).total_seconds() for d in ids if d in grabbed and imported_at[d] >= grabbed[d])
    return {
        "days": [{"date": day.isoformat(), **counts} for day, counts in days.items()],
        "window_days": WINDOW_DAYS,
        "totals": totals,
        "success_rate": sum(outcome.values()) / len(outcome) if outcome else None,
        "median_wait": waits[len(waits) // 2] if waits else None,
        "sources": [{"source": s, "grabs": n} for s, n in sorted(sources.items(), key=lambda kv: -kv[1])],
        "indexers": [{"name": n, "grabs": c} for n, c in sorted(indexers.items(), key=lambda kv: -kv[1])],
        "hours": hours,
    }


# -- System ------------------------------------------------------------------------------------------------------------


def system(db: Session) -> dict[str, Any]:
    """Mastarr itself (the dashboard's Live tile): version, when it started, the database's size, the indexers enabled
    (and those backing off after failures), download clients enabled, the next scheduled task and those running."""
    from mastarr import __version__
    from mastarr.core.config import get_env
    from mastarr.core.runtime import START_TIME
    from mastarr.models import DownloadClientRow, IndexerRow, IndexerStatusRow
    from mastarr.scheduler import scheduler

    path = get_env().db_path
    database = sum(p.stat().st_size for p in (path, path.with_name(path.name + "-wal")) if p.exists())
    enabled = {i for (i,) in db.query(IndexerRow.id).filter(IndexerRow.enable.is_(True))}
    failing = {i for (i,) in db.query(IndexerStatusRow.provider_id).filter(IndexerStatusRow.disabled_till > utcnow())} & enabled
    tasks = scheduler.status()
    upcoming = min((t for t in tasks if t["next_run"] is not None), key=lambda t: t["next_run"], default=None)
    return {
        "version": __version__,
        "started_at": START_TIME,
        "database": database,
        "indexers": {"total": db.query(IndexerRow).count(), "enabled": len(enabled), "failing": len(failing)},
        "download_clients": db.query(DownloadClientRow).filter(DownloadClientRow.enable.is_(True)).count(),
        "next_task": {"title": upcoming["title"], "at": upcoming["next_run"]} if upcoming else None,
        "running": [t["title"] for t in tasks if t["running"]],
    }
