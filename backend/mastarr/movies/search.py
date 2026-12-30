"""Searching for library movies, RSS sync, and grabbing the best releases.

Ported from Radarr src/NzbDrone.Core/IndexerSearch/{ReleaseSearchService,MoviesSearchService}.cs,
Indexers/{RssSyncService,FetchAndParseRssService}.cs and Download/ProcessDownloadDecisions.cs.
TODO(ref): pending releases (delay profiles are deferred): temporarily rejected releases aren't kept for later, and a
grab that fails because the download client is unavailable isn't retried until the next search or RSS sync.
"""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable
from contextlib import nullcontext
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from sqlalchemy.orm import Session

from mastarr import live, missing
from mastarr.db import utcnow
from mastarr.decisions import service as decisions_service
from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import DownloadDecision, SearchCriteria
from mastarr.decisions.movie.comparer import prioritize
from mastarr.decisions.movie.maker import DownloadDecisionMaker
from mastarr.decisions.movie.models import Movie, QueueItem, RemoteMovie
from mastarr.downloadclients.exceptions import DownloadClientException, GrabException
from mastarr.indexers import service as indexer_service
from mastarr.indexers.base import IndexerDefinition, db_call
from mastarr.indexers.generators import MovieInfo, MovieSearchCriteria
from mastarr.indexers.release import ReleaseInfo
from mastarr.models import MovieRow, ReleaseEvaluationRow
from mastarr.movies import blocklist
from mastarr.movies.library import MovieLibrary
from mastarr.movies.parsing import ParsingService

log = logging.getLogger(__name__)


def library_context(db: Session) -> MovieDecisionContext:
    """The decision context with the library's queue, blocklist and history (Radarr's injected services)."""
    from mastarr.mediafiles import service as media

    context = decisions_service.context_for(db, "movie")
    context.queue = lambda: queue_items(db)
    context.blocklisted = lambda movie_id, release: blocklist.blocklisted(db, movie_id, release)
    context.history_for_movie = lambda movie_id: media.history_for_movie(db, movie_id)
    return context


def queue_items(db: Session) -> list[QueueItem]:
    """QueueService.GetQueue: tracked downloads with their movie.

    Radarr's queue is a copy made on each refresh of the trackable downloads; these are the live objects, so downloads
    that became imported, failed or ignored since then are left out the way the next refresh would.
    """
    from mastarr.downloadclients.tracking import TrackedDownloadState, tracked_downloads

    library = MovieLibrary(db)
    items = []
    finished = (TrackedDownloadState.Imported, TrackedDownloadState.Failed, TrackedDownloadState.Ignored)
    for tracked in tracked_downloads.all():
        if not tracked.is_trackable or tracked.state in finished or tracked.remote_movie is None or tracked.remote_movie.movie is None:
            continue
        movie = library.get(tracked.remote_movie.movie.id)
        if movie is None:
            continue
        remote = RemoteMovie(release=tracked.remote_movie.release or ReleaseInfo(title=tracked.download_item.title), parsed=tracked.remote_movie.parsed, movie=movie)
        items.append(QueueItem(remote, tracked.download_item.total_size, tracked.state.value))
    return items


def _mapper(parsing: ParsingService) -> Any:
    def mapper(parsed: Any, report: ReleaseInfo, criteria: SearchCriteria | None) -> Movie | None:
        imdb = f"tt{report.imdb_id:07d}" if report.imdb_id else ""
        movie, match_type = parsing.map(parsed, imdb, report.tmdb_id, criteria)
        mapper.match_types[report.guid] = match_type.name  # type: ignore[attr-defined]
        return movie

    mapper.match_types = {}  # type: ignore[attr-defined]
    return mapper


@dataclass
class SearchOutcome:
    decisions: list[DownloadDecision[RemoteMovie]] = field(default_factory=list)
    match_types: dict[str, str] = field(default_factory=dict)
    indexers_searched: int = 0
    indexers: list[Any] = field(default_factory=list)  # IndexerOutcome per indexer, for interactive search


def _criteria_for(movie: Movie, user_invoked: bool, interactive: bool, quality_only: bool = False) -> tuple[MovieSearchCriteria, SearchCriteria]:
    """ReleaseSearchService.Get: the title and original title as scene titles (translations aren't stored)."""
    scene_titles: list[str] = []
    for title in (movie.metadata.title, movie.metadata.original_title):
        if title and title.strip() and title.casefold() not in {t.casefold() for t in scene_titles}:
            scene_titles.append(title)
    indexer_criteria = MovieSearchCriteria(
        MovieInfo(title=movie.title, year=movie.year, imdb_id=movie.metadata.imdb_id, tmdb_id=movie.metadata.tmdb_id),
        scene_titles=scene_titles,
        user_invoked_search=user_invoked,
        interactive_search=interactive,
    )
    return indexer_criteria, SearchCriteria(movie=movie, user_invoked_search=user_invoked, interactive_search=interactive, quality_upgrades_only=quality_only)


async def movie_search(movie_id: int, user_invoked: bool, interactive: bool, quality_only: bool = False) -> SearchOutcome:
    """ReleaseSearchService.MovieSearch. `quality_only`: a Cutoff Unmet search, for a better quality than the file."""

    def load(db: Session) -> tuple[Movie | None, list[IndexerDefinition], str]:
        movie = MovieLibrary(db).get(movie_id)
        definitions, timezone = indexer_service.load_definitions(db, "interactive" if interactive else "automatic")
        return movie, definitions, timezone

    movie, definitions, timezone = await db_call(load)
    if movie is None:
        raise LookupError(f"Movie {movie_id} not found")
    # Filter indexers to untagged indexers and indexers with intersecting tags
    definitions = [d for d in definitions if not d.tags or set(d.tags) & movie.tags]
    indexer_criteria, criteria = _criteria_for(movie, user_invoked, interactive, quality_only)
    log.info("Searching indexers for %s. %s active indexers", indexer_criteria, len(definitions))

    async def action(indexer: Any) -> list[ReleaseInfo]:
        return await indexer.fetch_movie(indexer_criteria)

    def decide(db: Session) -> SearchOutcome:
        if definitions:
            row = db.get(MovieRow, movie_id)
            if row is not None:
                row.last_search_time = utcnow()
        library = MovieLibrary(db)
        fresh = library.get(movie_id)
        criteria.movie = fresh or movie
        mapper = _mapper(ParsingService(library))
        decisions = DownloadDecisionMaker(library_context(db), mapper).get_search_decision(reports, criteria)
        return SearchOutcome(_dedupe(decisions), dict(mapper.match_types), len(definitions), result.indexers)

    # an Interactive Search is its own line; automatic ones are opened by search_movies_detail, which also grabs
    with live.doing(f"Searching for {movie_label(movie)}", headline=True) if interactive else nullcontext():
        result = await indexer_service.dispatch(definitions, timezone, {"movie": movie_id, "interactive": interactive}, action, use_cache=interactive)
        reports = result.releases
        if reports:
            live.step(f"Checking {len(reports)} release{'s' if len(reports) != 1 else ''}")
        outcome = await db_call(decide)
        if interactive:
            live.step(f"Found {len(outcome.decisions)} release{'s' if len(outcome.decisions) != 1 else ''}")
        return outcome


def movie_label(movie: Movie) -> str:
    """A movie as the live line names it: "Heat (1995)"."""
    return f"{movie.title} ({movie.year})" if movie.year else movie.title


def search_result(found: int, grabbed: list[Any], pending: list[Any]) -> str:
    """How a search for one title ended, for the live line: how many releases it found, and what came of them."""
    if not found:
        return "No releases found"
    releases = "1 release" if found == 1 else f"{found} releases"
    if grabbed:
        return f"{releases} · grabbed {grabbed[0].subject.release.title}"
    if pending:
        return f"{releases} · waiting to grab {pending[0].subject.release.title}"
    return f"{releases} · none suitable"


def _dedupe(decisions: list[DownloadDecision[RemoteMovie]]) -> list[DownloadDecision[RemoteMovie]]:
    """DeDupeDecisions: by GUID, the one with the fewest rejections, then the best indexer priority."""
    best: dict[str, DownloadDecision[RemoteMovie]] = {}
    for decision in decisions:
        guid = decision.subject.release.guid
        current = best.get(guid)
        key = (len(decision.rejections), decision.subject.release.indexer_priority)
        if current is None or key < (len(current.rejections), current.subject.release.indexer_priority):
            best[guid] = decision
    return list(best.values())


# -- ProcessDownloadDecisions ---------------------------------------------------------------------------------


@dataclass
class ProcessedDecisions:
    grabbed: list[DownloadDecision[RemoteMovie]] = field(default_factory=list)
    pending: list[DownloadDecision[RemoteMovie]] = field(default_factory=list)
    rejected: list[DownloadDecision[RemoteMovie]] = field(default_factory=list)


async def process_decisions(decisions: list[DownloadDecision[RemoteMovie]], match_types: dict[str, str] | None = None) -> ProcessedDecisions:
    from mastarr.downloadclients import service as downloads

    qualified = [d for d in decisions if (d.approved or d.temporarily_rejected) and d.subject.movie is not None]
    prioritized = await db_call(lambda db: prioritize(qualified, library_context(db)))
    processed = ProcessedDecisions(rejected=[d for d in decisions if d.rejected])
    client_failed = False
    for report in prioritized:
        movie = report.subject.movie
        assert movie is not None
        if any(g.subject.movie.id == movie.id for g in processed.grabbed):  # type: ignore[union-attr]
            continue
        if report.temporarily_rejected or client_failed:
            processed.pending.append(report)
            continue
        remote = report.subject
        live.step(f"Grabbing {remote.release.title}")
        try:
            await downloads.download_release(
                remote.release,
                "movie",
                movie_id=movie.id,
                release_source=remote.release_source,
                extra_history={
                    "custom_format_score": remote.custom_format_score,
                    "movie_match_type": (match_types or {}).get(remote.release.guid, "Unknown"),
                    "languages": [lang.id for lang in remote.languages],
                },
            )
            processed.grabbed.append(report)
        except GrabException as e:
            message = str(e)
            if "no longer available" in message:
                log.warning("Failed to download release '%s' from Indexer %s. Release not available", remote, remote.release.indexer)
                processed.rejected.append(report)
            elif "configured" in message or isinstance(e.__cause__, DownloadClientException):
                processed.pending.append(report)
                client_failed = True
            else:
                log.warning("Couldn't add release '%s' from Indexer %s to download queue: %s", remote, remote.release.indexer, message)
    return processed


# -- MoviesSearchService ------------------------------------------------------------------------------------------


async def search_movies(movie_ids: list[int], user_invoked: bool, quality_only: bool = False) -> str:
    """MoviesSearchCommand / SearchForBulkMovies: oldest searched first."""
    searched, grabbed = await search_movies_detail(movie_ids, user_invoked, quality_only)
    return f"{len(searched)} searched, {len(grabbed)} grabbed"


# after each title of a batch: the ids searched, and those a release was grabbed (or is waiting to be sent) for
Searched = Callable[[list[int], set[int]], Awaitable[None]]


def asked_an_indexer(indexers: list[Any]) -> bool:
    """Whether a search got an answer from any indexer (one with no indexer to ask, or only errors, searched nothing)."""
    return any(o.error is None for o in indexers)


async def search_movies_detail(movie_ids: list[int], user_invoked: bool, quality_only: bool = False, on_searched: Searched | None = None) -> tuple[list[int], set[int]]:
    """search_movies, telling which movies were searched and which got a release grabbed (`mastarr.upgrades`). A movie
    no indexer answered for isn't "searched"; a batch waits for an indexer paused after errors instead of going on
    (`indexer_service.wait_for_indexers`). `on_searched` hears about each movie as it's done."""

    def eligible(db: Session) -> list[tuple[int, str]]:
        library = MovieLibrary(db)
        movies = [m for m in (library.get(i) for i in movie_ids) if m is not None]
        movies = [m for m in movies if (m.monitored and m.has_profile and m.is_available()) or user_invoked]
        return [(m.id, movie_label(m)) for m in sorted(movies, key=lambda m: m.last_search_time.timestamp() if m.last_search_time else 0)]

    targets = await db_call(eligible)
    ids = [i for i, _ in targets]
    searched: list[int] = []
    grabbed: set[int] = set()
    removed: list[str] = []
    reports = 0
    batch = len(targets) > 1
    for at, (movie_id, label) in enumerate(targets, start=1):
        if batch:
            live.progress(at, len(targets))
            if not await indexer_service.wait_for_indexers("automatic"):
                log.warning("No indexer to search: stopped after %s of %s movies", at - 1, len(targets))
                break
        # one movie stands for its command; in a batch each movie is a line of its own
        with live.doing(f"Searching for {label}", headline=not batch, line=batch):
            try:
                outcome = await movie_search(movie_id, user_invoked, False, quality_only)
            except Exception:  # noqa: BLE001
                log.exception("Unable to search for movie: [%s]", movie_id)
                live.step("The search failed")
                continue
            if not asked_an_indexer(outcome.indexers):
                live.step("No indexer answered: not searched")
                continue
            searched.append(movie_id)
            await db_call(lambda db, o=outcome: store_search(db, o.decisions, "search"))
            processed = await process_decisions(outcome.decisions, outcome.match_types)
            taken = processed.grabbed
            live.step(search_result(len(outcome.decisions), taken, processed.pending))
            reports += len(taken)
            found = {d.subject.movie.id for d in taken if d.subject.movie is not None}
            grabbed |= found
            waiting = {d.subject.movie.id for d in processed.pending if d.subject.movie is not None}
            if not quality_only:
                # a missing movie's search that found nothing counts towards removing it (mastarr.missing)
                removed += await db_call(lambda db, m=movie_id, g=found | waiting: missing.record(db, [m], g))
            if on_searched is not None:
                await on_searched([movie_id], found | waiting)
    if removed:
        await db_call(lambda db: missing.alert(db, removed))
    log.info("Completed search for %s movies. %s reports downloaded.", len(searched), reports)
    return searched, grabbed


def missing_movie_ids(db: Session) -> list[int]:
    """MissingMoviesSearchCommand: monitored movies without a file, not already in the queue."""
    queued = {q.remote_movie.movie.id for q in queue_items(db) if q.remote_movie and q.remote_movie.movie}
    rows = db.query(MovieRow.id).filter(MovieRow.monitored.is_(True), MovieRow.quality_profile_id.is_not(None), MovieRow.movie_file_id == 0).order_by(MovieRow.id).all()
    return [i for (i,) in rows if i not in queued]


def recently_released_missing_ids(db: Session, delay_days: int, window_days: int) -> list[int]:
    """The scheduled search for released titles not downloaded yet (Mastarr): missing movies that are available
    after the availability delay and came out within the window (0: any time)."""
    library = MovieLibrary(db)
    now = utcnow()
    out = []
    for movie_id in missing_movie_ids(db):
        movie = library.get(movie_id)
        if movie is None or not movie.is_available(delay_days, now):
            continue
        released = movie.released_at()
        if window_days and released is not None and released < now - timedelta(days=window_days + max(delay_days, 0)):
            continue
        out.append(movie_id)
    return out


def cutoff_unmet_movie_ids(db: Session) -> list[int]:
    """CutoffUnmetMoviesSearchCommand."""
    from mastarr.movies.wanted import cutoff_unmet_ids

    queued = {q.remote_movie.movie.id for q in queue_items(db) if q.remote_movie and q.remote_movie.movie}
    return [i for i in cutoff_unmet_ids(db, monitored_only=True) if i not in queued]


# -- RssSyncService -------------------------------------------------------------------------------------------------


async def rss_sync() -> str:
    """RssSyncService.Sync: fetch the RSS feed of every RSS-enabled indexer and grab what's wanted."""
    definitions, timezone = await db_call(lambda db: indexer_service.load_definitions(db, "rss"))

    async def action(indexer: Any) -> list[ReleaseInfo]:
        return await indexer.fetch_recent("movie")

    with live.doing("New movie releases"):
        result = await indexer_service.dispatch(definitions, timezone, {"rss": utcnow().isoformat()}, action, use_cache=False)
        # FetchAndParseRssService: duplicates across indexers are dropped by GUID
        reports = list({r.guid: r for r in result.releases}.values())
        if reports:
            live.step(f"Checking {len(reports)} release{'s' if len(reports) != 1 else ''}")
        processed = await decide_and_grab(reports, "rss")
    message = f"RSS Sync Completed. Reports found: {len(reports)}, Reports grabbed: {len(processed.grabbed)}"
    log.info(message)
    return message


async def rss_decisions(reports: list[ReleaseInfo], store: bool = True, source: str = "rss") -> tuple[list[DownloadDecision[RemoteMovie]], dict[str, str]]:
    """DownloadDecisionMaker.GetRssDecision for releases that came in by themselves (RSS sync, IRC announces)."""

    def decide(db: Session) -> tuple[list[DownloadDecision[RemoteMovie]], dict[str, str]]:
        library = MovieLibrary(db)
        mapper = _mapper(ParsingService(library))
        decisions = DownloadDecisionMaker(library_context(db), mapper).get_rss_decision(reports)
        if store:
            store_evaluations(db, [d for d in decisions if d.subject.movie is not None], source)
        return decisions, dict(mapper.match_types)

    return await db_call(decide)


async def decide_and_grab(reports: list[ReleaseInfo], source: str = "rss") -> ProcessedDecisions:
    decisions, match_types = await rss_decisions(reports, source=source)
    return await process_decisions(decisions, match_types)


def store_search(db: Session, decisions: list[DownloadDecision[RemoteMovie]], source: str) -> None:
    """A search's evaluations, and what they say about size limits settling a cutoff (`mastarr.upgrades`)."""
    from mastarr import upgrades

    store_evaluations(db, decisions, source)
    upgrades.note_search(db, "movie", decisions)


def store_evaluations(db: Session, decisions: list[DownloadDecision[RemoteMovie]], source: str) -> None:
    """Spec: every evaluation is stored with its rejection reasons."""
    for d in decisions:
        remote = d.subject
        quality = remote.parsed.quality if remote.parsed is not None else None
        db.add(
            ReleaseEvaluationRow(
                source=remote.release_source or source,
                media_type="movie",
                guid=remote.release.guid,
                title=remote.release.title,
                indexer_id=remote.release.indexer_id or None,
                indexer=remote.release.indexer or "",
                profile_id=remote.movie.quality_profile_id if remote.movie is not None else None,
                quality=quality.quality.name if quality is not None else None,
                custom_formats=[f.name for f in remote.custom_formats],
                custom_format_score=remote.custom_format_score,
                approved=d.approved,
                rejections=[r.to_dict() for r in d.rejections],
            )
        )
    db.flush()
