"""Adding, editing and deleting series, Sonarr's monitoring options, episode refresh, and API resources.

Ported from Sonarr src/NzbDrone.Core/Tv/{AddSeriesService,SeriesService,EpisodeMonitoredService,RefreshEpisodeService,
RefreshSeriesService(seasons),MoveSeriesService}.cs, Datastore SeriesStatistics (episode counts) and
Sonarr.Api.V3 Series/Episodes resources. Episodes come from TMDB season details.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import and_, func, or_
from sqlalchemy.orm import Session

from mastarr import live, settings
from mastarr.parser.tv import parser as tv_parser
from mastarr.core import disk
from mastarr.core.paths import is_parent_path, join, path_equals
from mastarr.db import utcnow
from mastarr.decisions.tv.models import Series
from mastarr.mediafiles import mediainfo
from mastarr.models import EpisodeFileRow, EpisodeRow, QualityDefinitionRow, QualityProfileRow, RootFolderRow, SeriesMetadataRow, SeriesRow
from mastarr.movies import rootfolders
from mastarr.organizer.tv_naming import EpisodeFileNameBuilder, TvNamingConfig
from mastarr.realtime import broker
from mastarr.settings.sections import TvNamingSettings
from mastarr.tv.library import SeriesLibrary

log = logging.getLogger(__name__)

MONITOR_TYPES = ("all", "future", "missing", "existing", "pilot", "firstSeason", "lastSeason", "recent", "monitorSpecials", "unmonitorSpecials", "none", "skip")
SERIES_TYPES = ("standard", "daily", "anime")


class SeriesValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def _error(field: str, message: str) -> dict[str, str]:
    return {"field": field, "message": message}


def naming_config(db: Session) -> TvNamingConfig:
    return TvNamingConfig.from_settings(settings.get(db, TvNamingSettings))


def file_name_builder(db: Session) -> EpisodeFileNameBuilder:
    titles = {r.quality_id: r.title for r in db.query(QualityDefinitionRow).filter_by(media_type="tv")}
    return EpisodeFileNameBuilder(naming_config(db), titles)


def series_folder(db: Session, metadata: SeriesMetadataRow) -> str:
    """GetSeriesFolder for a series that isn't in the library yet."""
    return file_name_builder(db).get_series_folder(Series(title=metadata.title, year=metadata.year or 0, tvdb_id=metadata.tvdb_id or 0, tmdb_id=metadata.tmdb_id, imdb_id=metadata.imdb_id))


def _validate_path(db: Session, path: str, series_id: int | None) -> list[dict[str, str]]:
    errors = []
    if any(path_equals(r.path, path) for r in db.query(RootFolderRow)):
        errors.append(_error("path", f"Path '{path}' is already configured as a root folder"))
    others = [p for i, p in db.query(SeriesRow.id, SeriesRow.path) if i != series_id]
    if any(path_equals(p, path) for p in others):
        errors.append(_error("path", f"Path '{path}' is already configured for an existing series"))
    elif any(is_parent_path(path, p) for p in others):
        errors.append(_error("path", f"Path '{path}' is an ancestor of an existing series"))
    return errors


def add_series(
    db: Session,
    tmdb_id: int,
    quality_profile_id: int | None,
    root_folder_path: str | None = None,
    path: str | None = None,
    monitored: bool = True,
    series_type: str = "standard",
    season_folder: bool = True,
    tags: list[int] | None = None,
    monitor: str = "all",
    monitor_new_items: str = "all",
    search_for_missing_episodes: bool = False,
    search_for_cutoff_unmet_episodes: bool = False,
    monitored_seasons: list[int] | None = None,
) -> SeriesRow:
    """AddSeriesService.AddSeries (+ AddSeriesValidator). The metadata must already be stored. `monitored_seasons`
    (a request's seasons, with monitor "skip") monitors only those seasons, as Seerr's Sonarr payload does."""
    metadata = db.query(SeriesMetadataRow).filter_by(tmdb_id=tmdb_id).one_or_none()
    if metadata is None:
        raise SeriesValidationError([_error("tmdb_id", "A series with this ID was not found.")])
    errors = []
    if db.query(SeriesRow).filter_by(series_metadata_id=metadata.id).first() is not None:
        errors.append(_error("tmdb_id", "This series has already been added"))
    profile = db.get(QualityProfileRow, quality_profile_id) if quality_profile_id is not None else None
    if quality_profile_id is not None and (profile is None or profile.media_type != "tv"):  # None: no profile, managed by hand
        errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if series_type not in SERIES_TYPES:
        errors.append(_error("series_type", "Unknown series type"))
    if monitor not in MONITOR_TYPES:
        errors.append(_error("monitor", "Unknown monitor option"))
    if not path:
        if not root_folder_path or not root_folder_path.strip():
            errors.append(_error("root_folder_path", "Root folder was not provided"))
        else:
            path = join(root_folder_path.rstrip("\\/"), series_folder(db, metadata))
    if path:
        errors += _validate_path(db, path, None)
    if errors:
        raise SeriesValidationError(errors)
    assert path is not None
    seasons = [{"season_number": int(s["season_number"]), "monitored": int(s["season_number"]) > 0} for s in metadata.seasons or [] if s.get("season_number") is not None]
    if monitored_seasons is not None:
        wanted = set(monitored_seasons)
        seasons = [{**s, "monitored": s["season_number"] in wanted} for s in seasons]
    row = SeriesRow(
        series_metadata_id=metadata.id,
        monitored=monitored,
        monitor_new_items=monitor_new_items if monitor_new_items in ("all", "none") else "all",
        quality_profile_id=quality_profile_id,
        series_type=series_type,
        season_folder=season_folder,
        path=path,
        root_folder_path=(root_folder_path or os.path.dirname(path.rstrip("\\/"))).rstrip("\\/") or "/",
        added=utcnow(),
        tags=sorted(set(tags or [])),
        seasons=seasons,
        add_options={"monitor": monitor, "search_for_missing_episodes": search_for_missing_episodes, "search_for_cutoff_unmet_episodes": search_for_cutoff_unmet_episodes},
    )
    db.add(row)
    db.flush()
    from mastarr import people

    people.note_added(db, "tv", metadata.tmdb_id)
    log.info("Adding Series %s Path: [%s]", metadata.title, path)
    broker.publish("series.updated", {"id": row.id}, audience="admin")
    live.note(f"Added {metadata.title}")
    return row


# -- episodes from TMDB (RefreshEpisodeService) --------------------------------------------------------------------


def _episode_monitored(row: SeriesRow, season_number: int, episode_number: int) -> bool:
    """RefreshEpisodeService.GetMonitoredStatus."""
    if episode_number == 0 and season_number != 1:
        return False
    season = next((s for s in row.seasons or [] if s["season_number"] == season_number), None)
    return season is None or bool(season.get("monitored"))


def refresh_seasons(db: Session, row: SeriesRow, metadata: SeriesMetadataRow) -> None:
    """RefreshSeriesService.UpdateSeasonInfo: new seasons are monitored per "monitor new items" (never specials)."""
    known = {s["season_number"] for s in row.seasons or []}
    seasons = list(row.seasons or [])
    for s in metadata.seasons or []:
        number = s.get("season_number")
        if number is None or number in known:
            continue
        # While the series is being added, EpisodeMonitoredService sets season monitoring right after.
        seasons.append({"season_number": number, "monitored": number > 0 and (row.add_options is not None or row.monitor_new_items == "all")})
    row.seasons = sorted(seasons, key=lambda s: s["season_number"])


def _air_time(tmdb_date: date | None, stamp: datetime | None, tvmaze_date: date | None) -> datetime | None:
    """TVmaze's air time, when its (local) air date is within a day of TMDB's: the numbering can differ between them."""
    if stamp is None:
        return None
    if tmdb_date is not None and abs((stamp.date() - tmdb_date).days) > 1 and (tvmaze_date is None or tvmaze_date != tmdb_date):
        return None
    return stamp


def refresh_episodes(db: Session, row: SeriesRow, seasons: dict[int, list[dict[str, Any]]]) -> dict[str, int]:
    """RefreshEpisodeService.RefreshEpisodeInfo: match TMDB episodes by season and number, add, update, remove."""
    existing = {(e.season_number, e.episode_number): e for e in db.query(EpisodeRow).filter_by(series_id=row.id)}
    seen: set[tuple[int, int]] = set()
    added = updated = 0
    for season_number, episodes in seasons.items():
        for data in episodes:
            number = data.get("episode_number")
            if number is None:
                continue
            key = (season_number, int(number))
            seen.add(key)
            episode = existing.get(key)
            if episode is None:
                episode = EpisodeRow(series_id=row.id, season_number=season_number, episode_number=int(number), monitored=_episode_monitored(row, season_number, int(number)))
                db.add(episode)
                added += 1
            else:
                updated += 1
            episode.tmdb_id = data.get("id")
            episode.title = data.get("name") or None
            episode.overview = data.get("overview") or None
            air = data.get("air_date")
            episode.air_date = date.fromisoformat(air) if air else None
            episode.air_date_utc = _air_time(episode.air_date, data.get("air_stamp"), data.get("tvmaze_air_date"))
            episode.runtime = data.get("runtime") or 0
    removed = [e for key, e in existing.items() if key not in seen and key[0] in seasons]
    for episode in removed:
        db.delete(episode)
    db.flush()
    return {"added": added, "updated": updated, "removed": len(removed)}


# -- monitoring (EpisodeMonitoredService + EpisodeRepository.SetMonitored) ------------------------------------------


def set_episode_monitored_status(db: Session, row: SeriesRow, monitor: str) -> None:
    if monitor == "skip":
        return
    numbers = [s["season_number"] for s in row.seasons or []]
    first_season = min((n for n in numbers if n > 0), default=0)
    last_season = max(numbers, default=0)
    episodes = db.query(EpisodeRow).filter_by(series_id=row.id).all()
    now = datetime.now(UTC)

    def aired_after(e: EpisodeRow, when: datetime) -> bool:
        return e.air_date is None or datetime(e.air_date.year, e.air_date.month, e.air_date.day, tzinfo=UTC) >= when

    if monitor in ("monitorSpecials", "unmonitorSpecials"):
        for e in episodes:
            if e.season_number == 0:
                e.monitored = monitor == "monitorSpecials"
    elif monitor == "none":
        for e in episodes:
            e.monitored = False
    else:
        predicates = {
            "all": lambda e: e.season_number > 0,
            "future": lambda e: e.season_number > 0 and aired_after(e, now),
            "missing": lambda e: e.season_number > 0 and e.episode_file_id == 0,
            "existing": lambda e: e.season_number > 0 and e.episode_file_id != 0,
            "pilot": lambda e: e.season_number > 0 and e.season_number == first_season and e.episode_number == 1,
            "firstSeason": lambda e: e.season_number > 0 and e.season_number == first_season,
            "lastSeason": lambda e: e.season_number > 0 and e.season_number == last_season,
            "recent": lambda e: e.season_number > 0 and aired_after(e, now - timedelta(days=90)),
        }
        predicate = predicates.get(monitor)
        if predicate is not None:
            for e in episodes:
                e.monitored = bool(predicate(e))
    monitored_seasons = {e.season_number for e in episodes if e.monitored}
    status = db.get(SeriesMetadataRow, row.series_metadata_id).status  # type: ignore[union-attr]
    seasons = []
    for s in row.seasons or []:
        n = s["season_number"]
        if n > 0 and n == last_season and (monitor == "all" or (monitor == "future" and status in ("continuing", "upcoming"))):
            on = True
        elif n == first_season and monitor == "pilot":
            on = False
        else:
            on = n in monitored_seasons
        seasons.append({"season_number": n, "monitored": on})
    row.seasons = seasons
    db.flush()


def set_season_monitored(db: Session, row: SeriesRow, season_number: int, monitored: bool) -> None:
    """SeriesService.UpdateSeries(updateEpisodesToMatchSeason): a season toggle sets its episodes too."""
    row.seasons = [{**s, "monitored": monitored} if s["season_number"] == season_number else s for s in row.seasons or []]
    db.query(EpisodeRow).filter_by(series_id=row.id, season_number=season_number).update({"monitored": monitored})
    db.flush()
    broker.publish("series.updated", {"id": row.id}, audience="admin")


def set_episodes_monitored(db: Session, episode_ids: list[int], monitored: bool) -> list[int]:
    rows = db.query(EpisodeRow).filter(EpisodeRow.id.in_(episode_ids)).all()
    for e in rows:
        e.monitored = monitored
    db.flush()
    for series_id in {e.series_id for e in rows}:
        broker.publish("series.updated", {"id": series_id}, audience="admin")
    return [e.id for e in rows]


# -- edit / delete ----------------------------------------------------------------------------------------------------


def update_series(db: Session, row: SeriesRow, changes: dict[str, Any]) -> SeriesRow:
    """SeriesController.UpdateSeries; season monitoring changes go to their episodes. Moving the files to a new path is
    the route's MoveSeriesCommand (`mediafiles.move`)."""
    errors = []
    if changes.get("quality_profile_id") is not None:
        profile = db.get(QualityProfileRow, changes["quality_profile_id"])
        if profile is None or profile.media_type != "tv":
            errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if changes.get("series_type") is not None and changes["series_type"] not in SERIES_TYPES:
        errors.append(_error("series_type", "Unknown series type"))
    new_path = changes.get("path")
    if new_path and not path_equals(new_path, row.path):
        errors += _validate_path(db, new_path, row.id)
    if errors:
        raise SeriesValidationError(errors)
    if new_path and not path_equals(new_path, row.path):
        row.path = new_path
        root = changes.get("root_folder_path")
        row.root_folder_path = root if root and is_parent_path(root, new_path) else rootfolders.best_root_folder_path(db, new_path, "tv")
    for key in ("monitored", "quality_profile_id", "series_type", "season_folder", "monitor_new_items"):
        if changes.get(key) is not None:
            setattr(row, key, changes[key])
    if "quality_profile_id" in changes and changes["quality_profile_id"] is None:
        row.quality_profile_id = None  # Mastarr: no profile, managed by hand
    if changes.get("tags") is not None:
        row.tags = sorted(set(changes["tags"]))
    for season in changes.get("seasons") or []:
        current = next((s for s in row.seasons or [] if s["season_number"] == season["season_number"]), None)
        if current is not None and bool(current.get("monitored")) != bool(season["monitored"]):
            set_season_monitored(db, row, season["season_number"], bool(season["monitored"]))
    db.flush()
    broker.publish("series.updated", {"id": row.id}, audience="admin")
    return row


def edit_series(db: Session, ids: list[int], changes: dict[str, Any], move_files: bool) -> list[tuple[int, str, str]]:
    """SeriesEditorController.SaveAll: the same changes to many series (monitored, new seasons monitored, quality
    profile, series type, season folders, root folder, tags added/removed/replaced). A new root folder keeps each
    series' folder unless the files move, when the folder is built from the naming settings. Returns the moves
    (series id, old path, new path) for the route to queue once this is committed."""
    rows = db.query(SeriesRow).filter(SeriesRow.id.in_(ids)).all()
    errors = []
    if changes.get("quality_profile_id") is not None:
        profile = db.get(QualityProfileRow, changes["quality_profile_id"])
        if profile is None or profile.media_type != "tv":
            errors.append(_error("quality_profile_id", "Quality profile does not exist"))
    if changes.get("series_type") is not None and changes["series_type"] not in SERIES_TYPES:
        errors.append(_error("series_type", "Unknown series type"))
    root = (changes.get("root_folder_path") or "").strip()
    if root and not any(path_equals(r.path, root) for r in rootfolders.all_rows(db, "tv")):
        errors.append(_error("root_folder_path", "Root folder does not exist"))
    new_paths: dict[int, str] = {}
    if root and not errors:
        metas = {m.id: m for m in db.query(SeriesMetadataRow).filter(SeriesMetadataRow.id.in_({r.series_metadata_id for r in rows}))}
        titles = [(r.id, r.path, series_folder(db, metas[r.series_metadata_id]) if move_files and r.series_metadata_id in metas else None) for r in rows]
        new_paths, clashes = rootfolders.paths_in_root(db, "tv", root, titles, list(db.query(SeriesRow.id, SeriesRow.path)))
        if clashes:
            errors.append(_error("root_folder_path", f"Path '{clashes[0]}' is already configured for an existing series" + (f" (and {len(clashes) - 1} more)" if len(clashes) > 1 else "")))
    if errors:
        raise SeriesValidationError(errors)
    moves = []
    for row in rows:
        if row.id in new_paths and not path_equals(new_paths[row.id], row.path):
            moves.append((row.id, row.path, new_paths[row.id]))
            row.path = new_paths[row.id]
            row.root_folder_path = root.rstrip("\\/") or root
        for key in ("monitored", "quality_profile_id", "series_type", "season_folder", "monitor_new_items"):
            if changes.get(key) is not None:
                setattr(row, key, changes[key])
        if changes.get("no_quality_profile"):
            row.quality_profile_id = None
        if changes.get("tags") is not None:
            row.tags = rootfolders.apply_tags(row.tags, changes["tags"], changes.get("apply_tags") or "add")
    db.flush()
    if rows:
        broker.publish("series.updated", {"ids": [r.id for r in rows]}, audience="admin")
    return moves


def delete_series(db: Session, row: SeriesRow, delete_files: bool = False) -> None:
    """SeriesService.DeleteSeries + MediaFileDeletionService.HandleAsync(SeriesDeletedEvent): its folder goes to the
    Recycle Bin."""
    from mastarr import recyclebin

    path, series_id = row.path, row.id
    meta = db.get(SeriesMetadataRow, row.series_metadata_id)
    title = meta.title if meta is not None else os.path.basename(path)
    if meta is not None:
        from mastarr import people

        people.note_deleted(db, "tv", meta.tmdb_id)
    db.delete(row)
    db.flush()
    if delete_files and disk.folder_exists(path):
        if any(is_parent_path(path, p) or path_equals(path, p) for (p,) in db.query(SeriesRow.path)):
            log.warning("Series folder %s contains another series' folder, not deleting it", path)
        else:
            recyclebin.discard(db, [path], recyclebin.Origin("Deleted in Mastarr", "tv", series_id, title))
    broker.publish("series.deleted", {"id": series_id}, audience="admin")


# -- resources (Sonarr.Api.V3 SeriesResource/EpisodeResource with SeriesStatistics) --------------------------------


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def aired_before(now: datetime) -> Any:
    """Sonarr's `AirDateUtc < now` as a filter: the TVmaze air time, else TMDB's air date."""
    return or_(EpisodeRow.air_date_utc <= now, and_(EpisodeRow.air_date_utc.is_(None), EpisodeRow.air_date <= now.date()))


def _aired(e: EpisodeRow, today: date) -> bool:
    return e.air_date is not None and e.air_date <= today


def unmonitor_if_finished(db: Session, series_id: int) -> bool:
    """Media Management's "Unmonitor finished series" (Mastarr's, after Mediarium): an ended series with every episode
    on disk at its profile's cutoff has nothing left to look for, so it's unmonitored. Titles managed by hand (no
    profile) and series with episodes still to air are left alone."""
    from mastarr import upgrades
    from mastarr.movies.wanted import qualities_below_cutoff
    from mastarr.settings.sections import MediaManagementSettings

    row = db.get(SeriesRow, series_id)
    if row is None or not row.monitored or row.quality_profile_id is None or not settings.get(db, MediaManagementSettings).unmonitor_finished_series:
        return False
    meta = db.get(SeriesMetadataRow, row.series_metadata_id)
    if meta is None or (meta.status or "").lower() != "ended":
        return False
    episodes = db.query(EpisodeRow).filter(EpisodeRow.series_id == series_id, EpisodeRow.season_number > 0).all()
    if not episodes:
        return False
    today = datetime.now(UTC).date()
    file_ids = {e.episode_file_id for e in episodes if e.episode_file_id}
    qualities = {f.id: ((f.quality or {}).get("quality") or {}).get("id") for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(file_ids))}
    below = qualities_below_cutoff(db, "tv").get(row.quality_profile_id, set())
    capped = upgrades.capped(db, "tv")
    for e in episodes:
        if not _aired(e, today):
            return False  # more to come
        if not e.monitored:
            continue
        if not e.episode_file_id or e.episode_file_id not in qualities or (qualities[e.episode_file_id] in below and e.id not in capped):
            return False
    row.monitored = False
    log.info("Unmonitored %s: it has ended and every episode is on disk", meta.title)
    broker.publish("series.updated", {"id": series_id}, audience="admin")
    return True


def statistics(episodes: list[EpisodeRow], files: dict[int, EpisodeFileRow]) -> dict[str, Any]:
    """SeriesStatistics: episode_count counts monitored aired episodes and every episode with a file."""
    today = datetime.now(UTC).date()
    regular = episodes
    with_file = [e for e in regular if e.episode_file_id and e.episode_file_id in files]
    counted = [e for e in regular if (e.monitored and _aired(e, today)) or (e.episode_file_id and e.episode_file_id in files)]
    upcoming = [e.air_date for e in regular if e.monitored and e.air_date is not None and e.air_date >= today]
    previous = [e.air_date for e in regular if e.monitored and e.air_date is not None and e.air_date < today]
    return {
        "episode_file_count": len(with_file),
        "episode_count": len(counted),
        "total_episode_count": len(regular),
        "size_on_disk": sum(f.size for f in {e.episode_file_id: files[e.episode_file_id] for e in with_file}.values()),
        "percent_of_episodes": round(len(with_file) / len(counted) * 100, 1) if counted else 0.0,
        "next_airing": _iso(min(upcoming)) if upcoming else None,
        "previous_airing": _iso(max(previous)) if previous else None,
    }


def episode_file_resource(row: EpisodeFileRow, series_path: str, cutoff_not_met: bool = False, profile: Any = None, capped: bool = False) -> dict[str, Any]:
    """`profile` (the series page): the series' quality profile, for the file's `cutoff_tier`; `capped`: its better
    releases were all over a size limit, so it counts as met."""
    from mastarr.decisions.profile import cutoff_tier
    from mastarr.parser.tv.languages import Language

    return {
        "id": row.id,
        "series_id": row.series_id,
        "season_number": row.season_number,
        "relative_path": row.relative_path,
        "path": os.path.join(series_path, row.relative_path),
        "size": row.size,
        "date_added": _iso(row.date_added),
        "scene_name": row.scene_name,
        "release_group": row.release_group,
        "quality": row.quality,
        "languages": [Language.find_by_id(i).name for i in row.languages or []],
        "quality_cutoff_not_met": cutoff_not_met,
        "cutoff_tier": (
            cutoff_tier(capped or profile.reaches_cutoff(int(quality["id"])), quality.get("resolution"), profile.cutoff_resolution())
            if profile is not None and (quality := (row.quality or {}).get("quality"))
            else None
        ),
        "original_file_path": row.original_file_path,
        "media_info": mediainfo.resource(row.media_info, row.scene_name or os.path.splitext(os.path.basename(row.relative_path))[0]),
    }


def episode_resource(row: EpisodeRow, file: EpisodeFileRow | None, series_path: str, cutoff_not_met: bool = False, profile: Any = None, capped: bool = False) -> dict[str, Any]:
    return {
        "id": row.id,
        "series_id": row.series_id,
        "season_number": row.season_number,
        "episode_number": row.episode_number,
        "title": row.title,
        "overview": row.overview,
        "air_date": _iso(row.air_date),
        "air_date_utc": _iso(row.air_date_utc),
        "runtime": row.runtime,
        "monitored": row.monitored,
        "has_file": file is not None,
        "episode_file_id": row.episode_file_id if file is not None else 0,
        "episode_file": episode_file_resource(file, series_path, cutoff_not_met, profile, capped) if file is not None else None,
        "last_search_time": _iso(row.last_search_time),
    }


def cutoff_unmet_files(db: Session, library: SeriesLibrary, series: Series, files: dict[int, EpisodeFileRow]) -> set[int]:
    """EpisodeCutoffService: files below the profile's quality or custom format cutoff."""
    from mastarr.decisions.service import decision_config
    from mastarr.decisions.tv.context import SeriesDecisionContext
    from mastarr.decisions.upgradable import UpgradableSpecification
    from mastarr.tv.library import file_from_row

    context = SeriesDecisionContext(formats=library.formats())
    upgradable = UpgradableSpecification(decision_config(db))
    out = set()
    for row in files.values():
        file = file_from_row(row, series.path)
        if file.quality is not None and upgradable.cutoff_not_met(series.quality_profile, file.quality, context.formats_for_file(file, series)):
            out.add(row.id)
    return out


def series_resource(
    db: Session,
    library: SeriesLibrary,
    row: SeriesRow,
    meta: SeriesMetadataRow | None = None,
    include_episodes: bool = False,
    preloaded: tuple[list[Any], dict[int, Any], dict[int, str]] | None = None,
    cutoff: tuple[dict[int, set[int]], set[int], set[int]] | None = None,
    art: dict[int, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """`preloaded` (list views): the series' episodes and files as light rows, and the profile names. `cutoff`: the
    qualities below each profile's cutoff, the episodes the scheduled upgrade search gave up on and those at the best a
    size limit allows. `art`: the posters
    made in Library > Posters (`posters.service.library_art`)."""
    from mastarr import upgrades
    from mastarr.movies.wanted import qualities_below_cutoff
    from mastarr.posters import service as posters

    meta = meta or db.get(SeriesMetadataRow, row.series_metadata_id)
    assert meta is not None
    if preloaded is not None:
        episodes, files, profile_names = preloaded
    else:
        episodes = db.query(EpisodeRow).filter_by(series_id=row.id).order_by(EpisodeRow.season_number, EpisodeRow.episode_number).all()
        files = {f.id: f for f in db.query(EpisodeFileRow).filter_by(series_id=row.id)}
        profile = db.get(QualityProfileRow, row.quality_profile_id) if row.quality_profile_id is not None else None
        profile_names = {profile.id: profile.name} if profile else {}
    below, stopped, capped = cutoff if cutoff is not None else (qualities_below_cutoff(db, "tv"), upgrades.stopped(db, "tv"), upgrades.capped(db, "tv"))
    seasons = []
    for s in row.seasons or []:
        in_season = [e for e in episodes if e.season_number == s["season_number"]]
        seasons.append({"season_number": s["season_number"], "monitored": bool(s.get("monitored")), "statistics": statistics(in_season, files)})
    stats = statistics([e for e in episodes if e.season_number > 0], files)
    # Mastarr: the poster's cutoff mark (EpisodeCutoffService's quality check, as Wanted > Cutoff Unmet)
    low = below.get(row.quality_profile_id, set()) if row.quality_profile_id is not None else set()
    unmet = [
        e.id
        for e in episodes
        if e.season_number > 0 and e.monitored and e.episode_file_id in files and (files[e.episode_file_id].quality or {}).get("quality", {}).get("id") in low and e.id not in capped
    ]
    stats["cutoff_unmet_count"] = len(unmet)
    stats["upgrade_stopped_count"] = sum(1 for i in unmet if i in stopped)
    resource = {
        "id": row.id,
        "tmdb_id": meta.tmdb_id,
        "tvdb_id": meta.tvdb_id,
        "imdb_id": meta.imdb_id,
        "title": meta.title,
        "original_title": meta.original_title,
        "sort_title": tv_parser.normalize_title(meta.title or ""),  # SeriesTitleNormalizer
        "year": meta.year,
        "overview": meta.overview,
        "runtime": meta.runtime,
        "status": meta.status,
        "network": meta.network,
        "certification": meta.certification,
        "genres": meta.genres or [],
        "first_aired": _iso(meta.first_aired),
        "last_aired": _iso(meta.last_aired),
        "poster_path": meta.poster_path,
        "poster_art": (art if art is not None else posters.library_art(db, "tv", [row.id])).get(row.id),
        "backdrop_path": meta.backdrop_path,
        "youtube_trailer_id": meta.youtube_trailer_id,
        "ratings": {"imdb": {"value": meta.imdb_rating, "votes": meta.imdb_votes}, "tmdb": {"value": meta.tmdb_rating, "votes": meta.tmdb_votes}},
        "monitored": row.monitored,
        "monitor_new_items": row.monitor_new_items,
        "quality_profile_id": row.quality_profile_id,
        "quality_profile_name": profile_names.get(row.quality_profile_id),
        "series_type": row.series_type,
        "season_folder": row.season_folder,
        "path": row.path,
        "root_folder_path": row.root_folder_path,
        "folder_name": os.path.basename(row.path.rstrip("\\/")),
        "added": _iso(row.added),
        "tags": row.tags or [],
        "seasons": seasons,
        "statistics": stats,
    }
    if include_episodes:
        series = library.to_domain(row, meta)
        capped = upgrades.capped_files(db)
        unmet = cutoff_unmet_files(db, library, series, files) - capped
        profile = series.quality_profile if series.has_profile else None
        resource["episodes"] = [
            episode_resource(e, files.get(e.episode_file_id), row.path, e.episode_file_id in unmet, profile, e.episode_file_id in capped) for e in episodes
        ]
    return resource


def all_resources(db: Session) -> list[dict[str, Any]]:
    """Every series for the library page: episodes and file sizes in two column queries for the whole library."""
    library = SeriesLibrary(db)
    names = {p.id: p.name for p in db.query(QualityProfileRow)}
    episodes: dict[int, list[Any]] = {}
    columns = (EpisodeRow.id, EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number, EpisodeRow.monitored, EpisodeRow.air_date, EpisodeRow.episode_file_id)
    for e in db.query(*columns).order_by(EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number):
        episodes.setdefault(e.series_id, []).append(e)
    files: dict[int, dict[int, Any]] = {}
    for f in db.query(EpisodeFileRow.id, EpisodeFileRow.series_id, EpisodeFileRow.size, EpisodeFileRow.quality):
        files.setdefault(f.series_id, {})[f.id] = f
    from mastarr import upgrades
    from mastarr.movies.wanted import qualities_below_cutoff

    from mastarr.posters import service as posters

    cutoff = (qualities_below_cutoff(db, "tv"), upgrades.stopped(db, "tv"), upgrades.capped(db, "tv"))
    art = posters.library_art(db, "tv")
    rows = db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).all()
    summaries = file_summaries(db)
    out = []
    for row, meta in rows:
        resource = series_resource(db, library, row, meta, preloaded=(episodes.get(row.id, []), files.get(row.id, {}), names), cutoff=cutoff, art=art)
        resource["statistics"]["files"] = summaries.get(row.id)
        out.append(resource)
    return out


_SUMMARY_KEYS = (
    "schema_revision", "width", "height", "video_format", "video_codec_id", "video_hdr_format", "video_bit_depth",
    "audio_format", "audio_codec_id", "audio_profile", "audio_channels", "audio_channel_positions", "audio_languages", "subtitles",
)  # fmt: skip


def file_summaries(db: Session) -> dict[int, dict[str, Any]]:
    """Per series, what most of its episode files are (the poster grid's file details): each value the most common
    one, languages by how many files have them. Only the media info fields it needs are read, in one go a file, and
    worked out once for files that share them (a season's files mostly do)."""
    from collections import Counter

    fields = func.json_extract(EpisodeFileRow.media_info, *(f"$.{key}" for key in _SUMMARY_KEYS))  # a JSON array of them
    counts: dict[int, dict[str, Counter[Any]]] = {}
    shown: dict[str, tuple[Any, ...] | None] = {}  # the fields as read -> what they show
    query = db.query(
        EpisodeFileRow.series_id,
        func.json_extract(EpisodeFileRow.quality, "$.quality.name"),
        EpisodeFileRow.release_group,
        EpisodeFileRow.scene_name,
        EpisodeFileRow.relative_path,
        fields,
    )
    for series_id, name, group, scene, relative, read in query:
        c = counts.setdefault(series_id, {k: Counter() for k in ("quality", "release_group", "resolution", "video_codec", "hdr", "audio_codec", "channels", "audio_languages", "subtitles")})
        if name:
            c["quality"][name] += 1
        if group:
            c["release_group"][group] += 1
        if read is None:
            continue
        if read not in shown:
            shown[read] = _file_summary(read)
        summary = shown[read]
        if summary is None:
            continue
        info, video_codec, resolution, hdr, audio_codec, channels, audio_languages, subtitles = summary
        if video_codec is None:  # AVC and HEVC: x264 or h264 (x265, h265) by the file's name
            video_codec = mediainfo.format_video_codec(info, scene or os.path.splitext(os.path.basename(relative))[0]) or None
        if resolution:
            c["resolution"][resolution] += 1
        c["video_codec"][video_codec] += 1
        c["hdr"][hdr] += 1
        c["audio_codec"][audio_codec] += 1
        c["channels"][channels] += 1
        for code in audio_languages:
            c["audio_languages"][code] += 1
        for code in subtitles:
            c["subtitles"][code] += 1

    # subtitle files next to the episodes count too
    from mastarr.models import SubtitleFileRow
    from mastarr.subtitles.service import _code_from_name

    for series_id, relative in db.query(SubtitleFileRow.series_id, SubtitleFileRow.relative_path).filter(SubtitleFileRow.series_id.is_not(None)):
        code = _code_from_name(relative)
        if code and series_id in counts:
            counts[series_id]["subtitles"][code] += 1

    def top(counter: Counter[Any]) -> Any:
        return counter.most_common(1)[0][0] if counter else None

    return {
        series_id: {
            "quality": top(c["quality"]),
            "resolution": top(c["resolution"]),
            "video_codec": top(c["video_codec"]),
            "video_dynamic_range_type": top(c["hdr"]),
            "audio_codec": top(c["audio_codec"]),
            "audio_channels": top(c["channels"]),
            "audio_languages": [code for code, _ in c["audio_languages"].most_common()],
            "subtitles": [code for code, _ in c["subtitles"].most_common()],
            "release_group": top(c["release_group"]),
        }
        for series_id, c in counts.items()
    }


def _file_summary(read: str) -> tuple[Any, ...] | None:
    """`file_summaries`' details of one set of media info fields (a JSON array, in _SUMMARY_KEYS' order): the model,
    then the video codec (None when it depends on the file's name), resolution, dynamic range, audio codec, channels,
    audio and subtitle languages. None for a file not analysed."""
    try:
        values = dict(zip(_SUMMARY_KEYS, json.loads(read), strict=True))
    except (ValueError, TypeError):
        return None
    if values["schema_revision"] is None:
        return None
    for key in ("audio_languages", "subtitles"):
        try:
            values[key] = json.loads(values[key]) if isinstance(values[key], str) else (values[key] or [])
        except ValueError:
            values[key] = []
    info = mediainfo.MediaInfoModel.from_dict({k: v for k, v in values.items() if v is not None})
    if info is None:
        return None
    video_format, codec_id = (info.video_format or "").strip(), info.video_codec_id or ""
    by_name = codec_id != "x264" and (video_format == "h264" or (video_format == "hevc" and codec_id != "x265"))
    return (
        info,
        None if by_name else mediainfo.format_video_codec(info, None) or None,
        f"{info.width}x{info.height}" if info.width and info.height else None,
        mediainfo.format_video_dynamic_range_type(info) or None,
        mediainfo.format_audio_codec(info, None) or None,
        mediainfo.format_audio_channels(info) or None,
        mediainfo.two_letter(info.audio_languages),
        mediainfo.two_letter(info.subtitles),
    )
