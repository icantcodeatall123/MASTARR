"""Searching for episodes, RSS sync for TV, and grabbing the best releases.

Ported from Sonarr src/NzbDrone.Core/IndexerSearch/{ReleaseSearchService,EpisodeSearchService,SeasonSearchService,
SeriesSearchService}.cs and Download/ProcessDownloadDecisions.cs: a season with more than one wanted episode is
searched as a season (packs and single episodes both qualify), daily series by air date, everything else per episode.
Mastarr (season packs first): an automatic search only searches a season as a season once it has finished airing
(Sonarr's test for anime seasons: every episode aired or airing within a day), then searches one by one the wanted
episodes nothing it found covers; a season still airing is searched episode by episode. When grabbing, season packs
go before single episodes.
TODO(ref): scene season mappings, anime searches and pending releases are deferred.
"""

from __future__ import annotations

import logging
from contextlib import nullcontext
from datetime import timedelta
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from mastarr import live
from mastarr.db import utcnow
from mastarr.decisions.core import DownloadDecision, TvSearchCriteria
from mastarr.decisions.tv.comparer import prioritize
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.tv.maker import EpisodeDecisionMaker
from mastarr.decisions.tv.models import Episode, RemoteEpisode, Series, TvQueueItem
from mastarr.downloadclients.exceptions import DownloadClientException, GrabException
from mastarr.indexers import service as indexer_service
from mastarr.indexers.base import db_call
from mastarr.indexers.generators import DailyEpisodeSearchCriteria, SearchMode, SeasonSearchCriteria, SeriesInfo, SingleEpisodeSearchCriteria
from mastarr.indexers.release import ReleaseInfo
from mastarr.models import EpisodeFileRow, EpisodeRow, ReleaseEvaluationRow, SeriesRow
from mastarr.movies import blocklist
from mastarr.tv import files
from mastarr.tv import service as tv_service
from mastarr.tv.library import SeriesLibrary
from mastarr.tv.parsing import ParsingService

log = logging.getLogger(__name__)


def library_context(db: Session, library: SeriesLibrary) -> SeriesDecisionContext:
    context = files.decision_context(db, library)
    context.queue = lambda: queue_items(db)  # type: ignore[assignment]
    context.blocklisted = lambda series_id, release: blocklist.blocklisted(db, None, release, series_id=series_id)
    return context


def queue_items(db: Session) -> list[TvQueueItem]:
    """QueueService.GetQueue for episodes (live tracked downloads, without finished ones)."""
    from mastarr.downloadclients.tracking import TrackedDownloadState, tracked_downloads

    finished = (TrackedDownloadState.Imported, TrackedDownloadState.Failed, TrackedDownloadState.Ignored)
    return [
        TvQueueItem(t.remote_episode, t.download_item.total_size, t.state.value)
        for t in tracked_downloads.all()
        if t.is_trackable and t.state not in finished and t.remote_episode is not None and t.remote_episode.series is not None
    ]


def _mapper(parsing: ParsingService) -> Any:
    def mapper(parsed: Any, report: ReleaseInfo, criteria: Any) -> RemoteEpisode:
        imdb = f"tt{report.imdb_id:07d}" if report.imdb_id else None
        return parsing.map(parsed, report.tvdb_id, imdb, criteria)

    return mapper


def _special(parsing: ParsingService) -> Any:
    def special(parsed: Any, report: ReleaseInfo, criteria: Any) -> Any:
        series = criteria.series if isinstance(criteria, TvSearchCriteria) else None
        return parsing.parse_special_episode_title(parsed, report.title, series, report.tvdb_id)

    return special


def maker(db: Session, library: SeriesLibrary) -> EpisodeDecisionMaker:
    parsing = ParsingService(library)
    return EpisodeDecisionMaker(library_context(db, library), _mapper(parsing), _special(parsing))


@dataclass
class SearchOutcome:
    decisions: list[DownloadDecision[RemoteEpisode]] = field(default_factory=list)
    indexers: list[Any] = field(default_factory=list)


def _series_info(series: Series) -> SeriesInfo:
    return SeriesInfo(title=series.title, tvdb_id=series.tvdb_id, imdb_id=series.imdb_id, tmdb_id=series.tmdb_id, series_type=series.series_type)


def _scene_titles(series: Series) -> list[str]:
    titles = [series.title]
    if series.original_title and series.original_title.casefold() != series.title.casefold():
        titles.append(series.original_title)
    return titles


async def _dispatch(series_id: int, criteria: Any, kind: dict[str, Any], interactive: bool) -> tuple[list[ReleaseInfo], list[Any]]:
    def load(db: Session) -> tuple[list[Any], str, set[int]]:
        definitions, timezone = indexer_service.load_definitions(db, "interactive" if interactive else "automatic")
        row = db.get(SeriesRow, series_id)
        return definitions, timezone, set(row.tags or []) if row else set()

    definitions, timezone, tags = await db_call(load)
    definitions = [d for d in definitions if not d.tags or set(d.tags) & tags]

    async def action(indexer: Any) -> list[ReleaseInfo]:
        return await indexer.fetch_episode(criteria)

    result = await indexer_service.dispatch(definitions, timezone, {"series": series_id, "interactive": interactive, **kind}, action, use_cache=interactive)
    return result.releases, result.indexers


@dataclass
class _Loaded:
    series: Series | None
    episodes: list[Episode] = field(default_factory=list)
    finished_seasons: set[int] = field(default_factory=set)  # every episode aired or airing within a day
    wanted: set[int] = field(default_factory=set)  # aired, monitored (or asked for), no file or below the cutoff


def _load(db: Session, series_id: int, episode_ids: list[int], user_invoked: bool, season_number: int | None) -> _Loaded:
    library = SeriesLibrary(db)
    series = library.get(series_id)
    if series is None:
        return _Loaded(None)
    episodes = library.episodes(series, season_number) if season_number is not None else library.episodes_by_ids(episode_ids)
    now = utcnow()
    soon = now + timedelta(hours=24)  # SearchAnimeSeason's allEpisodesAiredOrAiringSoon
    finished = set()
    for number in {e.season_number for e in episodes}:
        season = episodes if season_number is not None else library.episodes(series, number)
        if season and all(e.air_date_utc is not None and e.air_date_utc <= soon for e in season):
            finished.add(number)
    files = {f.id: f for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_({e.episode_file_id for e in episodes if e.has_file}))}
    unmet = tv_service.cutoff_unmet_files(db, library, series, files) if files else set()
    wanted = {e.id for e in episodes if (user_invoked or e.monitored) and e.air_date_utc is not None and e.air_date_utc <= now and (not e.has_file or e.episode_file_id in unmet)}
    return _Loaded(series, episodes, finished, wanted)


def _covered(decisions: list[DownloadDecision[RemoteEpisode]]) -> set[int]:
    """The episodes a release that will be grabbed (now or once its delay is up) covers."""
    return {e.id for d in decisions if d.approved or d.temporarily_rejected for e in d.subject.episodes}


async def search(series_id: int, episode_ids: list[int], user_invoked: bool, interactive: bool, season_number: int | None = None, quality_only: bool = False) -> SearchOutcome:
    """ReleaseSearchService.EpisodeSearch / SeasonSearch: one search for a season (or daily date), else per episode;
    an automatic search of a finished season goes on episode by episode for what the season search didn't find."""
    loaded = await db_call(lambda db: _load(db, series_id, episode_ids, user_invoked, season_number))
    series, episodes = loaded.series, loaded.episodes
    if series is None:
        raise LookupError(f"Series {series_id} not found")
    outcome = SearchOutcome()
    info, titles = _series_info(series), _scene_titles(series)
    mode = SearchMode.DEFAULT

    async def run(indexer_criteria: Any, criteria: TvSearchCriteria) -> list[DownloadDecision[RemoteEpisode]]:
        with live.doing(_run_label(criteria)):
            return await dispatch_and_decide(indexer_criteria, criteria)

    async def dispatch_and_decide(indexer_criteria: Any, criteria: TvSearchCriteria) -> list[DownloadDecision[RemoteEpisode]]:
        log.info("Searching indexers for %s", indexer_criteria)
        reports, indexers = await _dispatch(series.id, indexer_criteria, {"criteria": str(indexer_criteria)}, interactive)
        outcome.indexers += indexers
        if reports:
            live.step(f"Checking {len(reports)} release{'s' if len(reports) != 1 else ''}")

        def decide(db: Session) -> list[DownloadDecision[RemoteEpisode]]:
            library = SeriesLibrary(db)
            ids = [e.id for e in criteria.episodes]
            db.query(EpisodeRow).filter(EpisodeRow.id.in_(ids)).update({"last_search_time": utcnow()}, synchronize_session=False)
            criteria.series = library.get(series_id) or criteria.series
            return maker(db, library).get_search_decision(reports, criteria)

        found = await db_call(decide)
        outcome.decisions += found
        return found

    def season(number: int, in_season: list[Episode]) -> tuple[Any, TvSearchCriteria]:
        criteria = SeasonSearchCriteria(info, titles, mode, not user_invoked, user_invoked, interactive, season_number=number)
        return criteria, TvSearchCriteria(series=series, episodes=in_season, kind="season", season_number=number, user_invoked_search=user_invoked, interactive_search=interactive, monitored_episodes_only=not user_invoked, quality_upgrades_only=quality_only)

    def single(e: Episode) -> tuple[Any, TvSearchCriteria]:
        criteria = SingleEpisodeSearchCriteria(info, titles, mode, not user_invoked, user_invoked, interactive, season_number=e.season_number, episode_number=e.episode_number)
        return criteria, TvSearchCriteria(series=series, episodes=[e], kind="episode", season_number=e.season_number, episode_number=e.episode_number, user_invoked_search=user_invoked, interactive_search=interactive, monitored_episodes_only=not user_invoked, quality_upgrades_only=quality_only)

    # an Interactive Search is its own line; automatic ones are opened by search_episodes_detail, which also grabs
    with live.doing(f"Searching for {series.title}", headline=True) if interactive else nullcontext():
        if series.series_type == "daily":
            for e in episodes:
                if e.air_date is None:
                    continue
                criteria = DailyEpisodeSearchCriteria(info, titles, mode, not user_invoked, user_invoked, interactive, air_date=e.air_date)
                await run(criteria, TvSearchCriteria(series=series, episodes=[e], kind="daily", season_number=e.season_number, air_date=e.air_date.isoformat(), user_invoked_search=user_invoked, interactive_search=interactive, monitored_episodes_only=not user_invoked, quality_upgrades_only=quality_only))
        else:
            by_season: dict[int, list[Episode]] = {}
            for e in episodes:
                by_season.setdefault(e.season_number, []).append(e)
            for number, in_season in sorted(by_season.items()):
                if len(in_season) == 1 and season_number is None:
                    await run(*single(in_season[0]))
                elif interactive:
                    await run(*season(number, in_season))  # Interactive Search shows what the season search finds
                else:
                    rest = in_season
                    if number in loaded.finished_seasons:
                        covered = _covered(await run(*season(number, in_season)))
                        rest = [e for e in in_season if e.id not in covered]
                    for e in rest:
                        if e.id in loaded.wanted:
                            await run(*single(e))
        # DeDupeDecisions: by GUID, fewest rejections then best indexer priority
        best: dict[str, DownloadDecision[RemoteEpisode]] = {}
        for d in outcome.decisions:
            current = best.get(d.subject.release.guid)
            if current is None or (len(d.rejections), d.subject.release.indexer_priority) < (len(current.rejections), current.subject.release.indexer_priority):
                best[d.subject.release.guid] = d
        outcome.decisions = list(best.values())
        if interactive:
            live.step(f"Found {len(outcome.decisions)} release{'s' if len(outcome.decisions) != 1 else ''}")
    return outcome


def _run_label(criteria: TvSearchCriteria) -> str:
    """One search of a series as the live line names it: "Season 2", "S02E05" or the day's date."""
    if criteria.kind == "season":
        return f"Season {criteria.season_number}"
    if criteria.kind == "daily":
        return str(criteria.air_date)
    return f"S{criteria.season_number or 0:02d}E{criteria.episode_number or 0:02d}"


@dataclass
class ProcessedDecisions:
    grabbed: list[DownloadDecision[RemoteEpisode]] = field(default_factory=list)
    pending: list[DownloadDecision[RemoteEpisode]] = field(default_factory=list)


async def process_decisions(decisions: list[DownloadDecision[RemoteEpisode]]) -> ProcessedDecisions:
    """ProcessDownloadDecisions: best first; skip releases whose episodes something better already covers."""
    from mastarr.downloadclients import service as downloads

    qualified = [d for d in decisions if (d.approved or d.temporarily_rejected) and d.subject.series is not None]
    prioritized = await db_call(lambda db: prioritize(qualified, library_context(db, SeriesLibrary(db))))
    # Mastarr: season packs first, even before a better single episode (Sonarr's comparer prefers a pack only when the
    # quality and custom format score are equal); the order within each kind stays the comparer's.
    prioritized.sort(key=lambda d: not (d.subject.parsed is not None and d.subject.parsed.full_season))
    processed = ProcessedDecisions()
    grabbed_episodes: set[int] = set()
    client_failed = False
    for report in prioritized:
        remote = report.subject
        ids = {e.id for e in remote.episodes}
        if ids & grabbed_episodes:
            continue
        if report.temporarily_rejected or client_failed:
            processed.pending.append(report)
            continue
        live.step(f"Grabbing {remote.release.title}")
        try:
            await downloads.download_release(
                remote.release,
                "tv",
                release_source=remote.release_source,
                extra_history={"custom_format_score": remote.custom_format_score, "languages": [lang.id for lang in remote.languages]},
                series_id=remote.series.id,  # type: ignore[union-attr]
                episode_ids=sorted(ids),
            )
            processed.grabbed.append(report)
            grabbed_episodes |= ids
        except GrabException as e:
            if "configured" in str(e) or isinstance(e.__cause__, DownloadClientException):
                processed.pending.append(report)
                client_failed = True
            else:
                log.warning("Couldn't add release '%s' from Indexer %s to download queue: %s", remote, remote.release.indexer, e)
    return processed


def store_search(db: Session, decisions: list[DownloadDecision[RemoteEpisode]], source: str) -> None:
    """A search's evaluations, and what they say about size limits settling a cutoff (`mastarr.upgrades`)."""
    from mastarr import upgrades

    store_evaluations(db, decisions, source)
    upgrades.note_search(db, "tv", decisions)


def store_evaluations(db: Session, decisions: list[DownloadDecision[RemoteEpisode]], source: str) -> None:
    for d in decisions:
        remote = d.subject
        quality = remote.parsed.quality if remote.parsed is not None else None
        db.add(
            ReleaseEvaluationRow(
                source=remote.release_source or source,
                media_type="tv",
                guid=remote.release.guid,
                title=remote.release.title,
                indexer_id=remote.release.indexer_id or None,
                indexer=remote.release.indexer or "",
                profile_id=remote.series.quality_profile_id if remote.series is not None else None,
                quality=quality.quality.name if quality is not None else None,
                custom_formats=[f.name for f in remote.custom_formats],
                custom_format_score=remote.custom_format_score,
                approved=d.approved,
                rejections=[r.to_dict() for r in d.rejections],
            )
        )
    db.flush()


# -- EpisodeSearchService commands ------------------------------------------------------------------------------------


def wanted_episodes(db: Session, kind: str) -> dict[int, list[int]]:
    """Missing (monitored, aired, no file) or cutoff unmet episodes of monitored series, by series, not already queued."""
    from mastarr.tv.wanted import cutoff_unmet_episode_ids

    queued = {e.id for q in queue_items(db) if q.remote_episode for e in q.remote_episode.episodes}
    if kind == "missing":
        rows = (
            db.query(EpisodeRow.id, EpisodeRow.series_id)
            .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
            .filter(SeriesRow.monitored.is_(True), SeriesRow.quality_profile_id.is_not(None), EpisodeRow.monitored.is_(True), EpisodeRow.episode_file_id == 0, tv_service.aired_before(utcnow()), EpisodeRow.season_number > 0)
            .all()
        )
    else:
        ids = cutoff_unmet_episode_ids(db, monitored_only=True)
        rows = db.query(EpisodeRow.id, EpisodeRow.series_id).filter(EpisodeRow.id.in_(ids)).all()
    out: dict[int, list[int]] = {}
    for episode_id, series_id in rows:
        if episode_id not in queued:
            out.setdefault(series_id, []).append(episode_id)
    return out


def recently_aired_missing(db: Session, delay_hours: int, window_days: int) -> dict[int, list[int]]:
    """The scheduled search for released titles not downloaded yet (Mastarr): missing episodes of monitored series
    that aired at least the episode delay ago and within the window (0: any time), by series, not already queued."""
    now = utcnow()
    since = now - timedelta(days=window_days, hours=delay_hours) if window_days else None
    queued = {e.id for q in queue_items(db) if q.remote_episode for e in q.remote_episode.episodes}
    query = (
        db.query(EpisodeRow.id, EpisodeRow.series_id)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .filter(SeriesRow.monitored.is_(True), SeriesRow.quality_profile_id.is_not(None), EpisodeRow.monitored.is_(True), EpisodeRow.episode_file_id == 0, EpisodeRow.season_number > 0)
        .filter(tv_service.aired_before(now - timedelta(hours=delay_hours)))
    )
    if since is not None:
        query = query.filter(~tv_service.aired_before(since))
    out: dict[int, list[int]] = {}
    for episode_id, series_id in query.all():
        if episode_id not in queued:
            out.setdefault(series_id, []).append(episode_id)
    return out


async def search_episodes(by_series: dict[int, list[int]], user_invoked: bool, quality_only: bool = False) -> str:
    """`quality_only`: a Cutoff Unmet search, for a better quality than the files."""
    searched, grabbed = await search_episodes_detail(by_series, user_invoked, quality_only)
    return f"{len(searched)} episodes searched, {len(grabbed)} grabbed"


async def search_episodes_detail(by_series: dict[int, list[int]], user_invoked: bool, quality_only: bool = False, on_searched: Any = None) -> tuple[list[int], set[int]]:
    """search_episodes, telling which episodes were searched and which got a release grabbed (`mastarr.upgrades`), as
    movies' search_movies_detail does (indexers waited for, a series no indexer answered for not searched,
    `on_searched` per series)."""
    from mastarr.movies.search import asked_an_indexer, search_result

    searched: list[int] = []
    grabbed: set[int] = set()
    reports = 0
    labels = await db_call(lambda db: _titles(db, list(by_series)))
    batch = len(by_series) > 1
    for at, (series_id, ids) in enumerate(by_series.items(), start=1):
        if batch:
            live.progress(at, len(by_series))
            if not await indexer_service.wait_for_indexers("automatic"):
                log.warning("No indexer to search: stopped after %s of %s series", at - 1, len(by_series))
                break
        label = labels.get(series_id, f"Series {series_id}")
        # one series stands for its command; in a batch each series is a line of its own
        with live.doing(f"Searching for {label}", headline=not batch, line=batch):
            try:
                outcome = await search(series_id, ids, user_invoked, False, quality_only=quality_only)
            except Exception:  # noqa: BLE001
                log.exception("Unable to search for series %s", series_id)
                live.step("The search failed")
                continue
            if not asked_an_indexer(outcome.indexers):
                live.step("No indexer answered: not searched")
                continue
            searched += ids
            await db_call(lambda db, o=outcome: store_search(db, o.decisions, "search"))
            processed = await process_decisions(outcome.decisions)
            taken = processed.grabbed
            live.step(search_result(len(outcome.decisions), taken, processed.pending))
            reports += len(taken)
            found = {e.id for d in taken for e in d.subject.episodes}
            grabbed |= found
            if on_searched is not None:
                await on_searched(ids, found | {e.id for d in processed.pending for e in d.subject.episodes})
    log.info("Completed search for %s episodes. %s reports downloaded.", len(searched), reports)
    return searched, grabbed


def _titles(db: Session, series_ids: list[int]) -> dict[int, str]:
    from mastarr.models import SeriesMetadataRow

    rows = db.query(SeriesRow.id, SeriesMetadataRow.title).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesRow.id.in_(series_ids))
    return {i: title for i, title in rows}


async def rss_sync() -> str:
    """RssSyncService.Sync for TV categories."""
    definitions, timezone = await db_call(lambda db: indexer_service.load_definitions(db, "rss"))

    async def action(indexer: Any) -> list[ReleaseInfo]:
        return await indexer.fetch_recent("tv")

    with live.doing("New episode releases"):
        result = await indexer_service.dispatch(definitions, timezone, {"rss": utcnow().isoformat(), "media": "tv"}, action, use_cache=False)
        reports = list({r.guid: r for r in result.releases}.values())
        if reports:
            live.step(f"Checking {len(reports)} release{'s' if len(reports) != 1 else ''}")
        processed = await decide_and_grab(reports, "rss")
    return f"TV: {len(reports)} reports, {len(processed.grabbed)} grabbed"


async def rss_decisions(reports: list[ReleaseInfo], store: bool = True, source: str = "rss") -> list[DownloadDecision[RemoteEpisode]]:
    """EpisodeDecisionMaker.GetRssDecision for releases that came in by themselves (RSS sync, IRC announces)."""

    def decide(db: Session) -> list[DownloadDecision[RemoteEpisode]]:
        library = SeriesLibrary(db)
        decisions = maker(db, library).get_rss_decision(reports)
        if store:
            store_evaluations(db, [d for d in decisions if d.subject.series is not None], source)
        return decisions

    return await db_call(decide)


async def decide_and_grab(reports: list[ReleaseInfo], source: str = "rss") -> ProcessedDecisions:
    return await process_decisions(await rss_decisions(reports, source=source))
