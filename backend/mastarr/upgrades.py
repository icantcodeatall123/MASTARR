"""Searching for upgrades on a schedule, and giving up on the ones that never come (Mastarr's addition).

Radarr and Sonarr only search for upgrades when asked (Wanted > Cutoff Unmet) or when RSS happens to bring one. The
`upgrade_search` job (Settings > Schedules) searches monitored movies and episodes whose file is below their
profile's cutoff, `IndexerOptions.upgrade_batch` movies and seasons a run, those searched longest ago first. Every
Cutoff Unmet search that grabs nothing for a movie or episode counts against it: the scheduled one's, and the ones
started from Wanted > Cutoff Unmet (a row, the picked ones, Search all). After `IndexerOptions.upgrade_search_limit`
of them (0: never) the scheduled search leaves it alone, and when the scheduled search was the one to stop, the admins
get one alert per run naming what was dropped, so the profile's cutoff can be lowered. The count belongs to the file
on disk and the profile's cutoff at the time: a new file, another profile or a changed cutoff starts again, and so
does "Look again" in Wanted > Cutoff Unmet. Searches started by hand always run; other ones (a title's own page,
Interactive Search) never count.

Wanted > Cutoff Unmet's "Not upgrading" lists the titles with that many searches behind them (`STUCK_AFTER` when the
limit is 0) and offers each a lower quality profile (`lower_profiles`): the best one whose cutoff the file already
meets, so the title leaves Cutoff Unmet as it is, with nothing downloaded or deleted.

A size limit can also settle it (the owner's rule): when a search for a title below its cutoff finds better
releases and every one of them is over a size limit (the profile's maximum file size or the quality's largest
size), the file is the best it can get within the limit, so its cutoff counts as met:
it leaves Wanted > Cutoff Unmet, loses the cutoff mark and the scheduled search skips it. RSS still grabs a better
release that fits. A new file, another profile, a changed cutoff or changed size limits look again.
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.db import utcnow
from mastarr.indexers.base import db_call
from mastarr.decisions import profile as decision_profiles
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    QualityDefinitionRow,
    QualityProfileRow,
    SeriesMetadataRow,
    SeriesRow,
    UpgradeSearchRow,
)
from mastarr.settings.sections import IndexerOptions

log = logging.getLogger(__name__)

TASK = "upgrade_search"
ALERT_KIND = "upgrades"
# "Not upgrading" when the limit is 0 (the scheduled search never stops): searches without an upgrade worth a look
STUCK_AFTER = 3
# Rejections that say a release is too big: the profile's maximum file size and the quality's largest size per
# minute (MaximumSizeExceeded: releases judged before Settings > Indexers' maximum size was removed).
SIZE_REASONS = frozenset({"ProfileMaximumSizeExceeded", "MaximumSizeExceeded", "AboveMaximumSize"})


def profile_key(row: QualityProfileRow) -> str:
    return f"{row.id}:{row.cutoff}:{row.cutoff_format_score}:{int(row.upgrade_allowed)}"


def _current(db: Session, media_type: str, ids: list[int]) -> dict[int, tuple[int, str]]:
    """Each movie's (or episode's) file now, and its profile's key."""
    if not ids:
        return {}
    keys = {p.id: profile_key(p) for p in db.query(QualityProfileRow)}
    if media_type == "movie":
        rows = db.query(MovieRow.id, MovieRow.movie_file_id, MovieRow.quality_profile_id).filter(MovieRow.id.in_(ids))
    else:
        rows = db.query(EpisodeRow.id, EpisodeRow.episode_file_id, SeriesRow.quality_profile_id).join(SeriesRow, SeriesRow.id == EpisodeRow.series_id).filter(EpisodeRow.id.in_(ids))
    return {i: (file_id, keys.get(profile, "") if profile is not None else "") for i, file_id, profile in rows if file_id}


def stopped(db: Session, media_type: str) -> set[int]:
    """The movies (or episodes) the scheduled search gave up on, for the file and profile they still have."""
    rows = db.query(UpgradeSearchRow).filter(UpgradeSearchRow.media_type == media_type, UpgradeSearchRow.stopped_at.is_not(None)).all()
    now = _current(db, media_type, [r.item_id for r in rows])
    return {r.item_id for r in rows if now.get(r.item_id) == (r.file_id, r.profile_key)}


def searches(db: Session, media_type: str) -> dict[int, tuple[int, bool]]:
    """Each movie's (or episode's) Cutoff Unmet searches without an upgrade, and whether the scheduled search stopped,
    for the file and profile it still has."""
    rows = (
        db.query(UpgradeSearchRow)
        .filter(UpgradeSearchRow.media_type == media_type, (UpgradeSearchRow.searches > 0) | UpgradeSearchRow.stopped_at.is_not(None))
        .all()
    )
    now = _current(db, media_type, [r.item_id for r in rows])
    return {r.item_id: (r.searches, r.stopped_at is not None) for r in rows if now.get(r.item_id) == (r.file_id, r.profile_key)}


def not_upgrading(db: Session, media_type: str, counts: dict[int, tuple[int, bool]] | None = None) -> set[int]:
    """Wanted > Cutoff Unmet's "Not upgrading": searched `upgrade_search_limit` times (`STUCK_AFTER` when it's 0)
    without an upgrade, or given up on by the scheduled search. `counts`: `searches()` when already read."""
    limit = settings.get(db, IndexerOptions).upgrade_search_limit or STUCK_AFTER
    counts = searches(db, media_type) if counts is None else counts
    return {i for i, (n, stopped) in counts.items() if stopped or n >= limit}


def still_searching(db: Session, media_type: str, ids: list[int]) -> list[int]:
    """Cutoff Unmet's Search all: the titles to search, less those the searches stopped on after the limit (they stay
    in Cutoff Unmet for a lower profile or Look again; searching one by itself still runs)."""
    skip = stopped(db, media_type)
    return [i for i in ids if i not in skip]


def not_upgrading_ids(db: Session, media_type: str, monitored_only: bool = True) -> list[int]:
    """The movies (or episodes) below their cutoff that are not upgrading."""
    if media_type == "movie":
        from mastarr.movies.wanted import cutoff_unmet_ids

        ids = cutoff_unmet_ids(db, monitored_only)
    else:
        from mastarr.tv.wanted import cutoff_unmet_episode_ids

        ids = cutoff_unmet_episode_ids(db, monitored_only)
    stuck = not_upgrading(db, media_type)
    return [i for i in ids if i in stuck]


def record(db: Session, media_type: str, searched: list[int], grabbed: set[int], limit: int) -> list[int]:
    """Count a search without an upgrade for each searched item that grabbed nothing. Returns the ones it gives up on
    now."""
    now_state = _current(db, media_type, searched)
    rows = {r.item_id: r for r in db.query(UpgradeSearchRow).filter(UpgradeSearchRow.media_type == media_type, UpgradeSearchRow.item_id.in_(searched))}
    now = utcnow()
    given_up = []
    for item in searched:
        state = now_state.get(item)
        if state is None:
            continue  # no file any more
        row = rows.get(item)
        if row is None:
            row = rows[item] = UpgradeSearchRow(media_type=media_type, item_id=item, file_id=state[0], profile_key=state[1], searches=0)
            db.add(row)
        elif (row.file_id, row.profile_key) != state:
            row.file_id, row.profile_key, row.searches, row.stopped_at, row.capped_at = state[0], state[1], 0, None, None
        if item in grabbed:
            continue
        row.searches += 1
        row.last_search = now
        if limit and row.searches >= limit and row.stopped_at is None:
            row.stopped_at = now
            given_up.append(item)
    db.flush()
    return given_up


def _size_keys(db: Session) -> dict[int, str]:
    """Per profile, the size limit a cap is found under: when it changes the title is looked at again."""
    return {p.id: f"{p.max_file_size or 0:g}" for p in db.query(QualityProfileRow)}


def _profile_id(profile_key: str) -> int | None:
    head = profile_key.split(":", 1)[0]
    return int(head) if head.isdigit() else None


def capped(db: Session, media_type: str) -> set[int]:
    """The movies (or episodes) whose cutoff counts as met: every better release the last search found was over a size
    limit, for the file, profile and size limits they still have."""
    rows = db.query(UpgradeSearchRow).filter(UpgradeSearchRow.media_type == media_type, UpgradeSearchRow.capped_at.is_not(None)).all()
    if not rows:
        return set()
    now = _current(db, media_type, [r.item_id for r in rows])
    keys = _size_keys(db)
    return {r.item_id for r in rows if now.get(r.item_id) == (r.file_id, r.profile_key) and keys.get(_profile_id(r.profile_key) or 0) == r.capped_key}


def capped_files(db: Session) -> set[int]:
    """The episode files of capped episodes."""
    ids = capped(db, "tv")
    return {f for (f,) in db.query(EpisodeRow.episode_file_id).filter(EpisodeRow.id.in_(ids))} if ids else set()


def _targets(media_type: str, subject: Any) -> list[tuple[int, Any, Any]]:
    """The items a release is for: (movie or episode id, its file, the profile)."""
    if media_type == "movie":
        movie = subject.movie
        return [(movie.id, movie.movie_file, movie.quality_profile)] if movie is not None and movie.movie_file is not None else []
    series = subject.series
    if series is None:
        return []
    return [(e.id, e.episode_file, series.quality_profile) for e in subject.episodes if e.episode_file is not None]


def note_search(db: Session, media_type: str, decisions: list[Any]) -> list[int]:
    """After a search for titles (scheduled, automatic or interactive; not RSS, which sees only what's new): each title
    below its quality cutoff whose better-quality releases were all over a size limit is capped, and one with a better
    release that fits isn't any more. Titles the search found nothing better for are left as they were. Returns the ones
    capped."""
    better: dict[int, list[bool]] = {}  # item -> for each better release: over a size limit?
    for decision in decisions:
        parsed = getattr(decision.subject, "parsed", None)
        if parsed is None or parsed.quality is None:
            continue
        too_big = any(getattr(r.reason, "name", str(r.reason)) in SIZE_REASONS for r in decision.rejections)
        for item_id, file, profile in _targets(media_type, decision.subject):
            if profile is None or not profile.upgrade_allowed or not profile.items or file.quality is None:
                continue
            current = profile.get_index(file.quality.quality)
            if current.compare_to(profile.get_index(profile.cutoff), False) >= 0:
                continue  # at its cutoff by quality: a size limit has nothing to settle
            release = profile.get_index(parsed.quality.quality)
            if release.compare_to(current, False) <= 0 or not profile.item_at(release).allowed:
                continue
            better.setdefault(item_id, []).append(too_big)
    if not better:
        return []
    state = _current(db, media_type, list(better))
    keys = _size_keys(db)
    rows = {r.item_id: r for r in db.query(UpgradeSearchRow).filter(UpgradeSearchRow.media_type == media_type, UpgradeSearchRow.item_id.in_(better))}
    now = utcnow()
    out = []
    for item_id, flags in better.items():
        current = state.get(item_id)
        if current is None:
            continue
        row = rows.get(item_id)
        if row is None:
            row = UpgradeSearchRow(media_type=media_type, item_id=item_id, file_id=current[0], profile_key=current[1], searches=0)
            db.add(row)
        elif (row.file_id, row.profile_key) != current:
            row.file_id, row.profile_key, row.searches, row.stopped_at, row.capped_at = current[0], current[1], 0, None, None
        if all(flags):
            row.capped_at = row.capped_at or now
            row.capped_key = keys.get(_profile_id(current[1]) or 0, "")
            out.append(item_id)
        else:
            row.capped_at = None
    db.flush()
    return out


def reset(db: Session, media_type: str, ids: list[int] | None = None) -> int:
    """Look again: forget the searches (all of them for the media type without ids)."""
    query = db.query(UpgradeSearchRow).filter(UpgradeSearchRow.media_type == media_type)
    if ids is not None:
        query = query.filter(UpgradeSearchRow.item_id.in_(ids))
    return query.delete(synchronize_session=False)


# -- the scheduled search ---------------------------------------------------------------------------------------------


def _movies_to_search(db: Session, batch: int) -> list[int]:
    from mastarr.movies.search import cutoff_unmet_movie_ids

    skip = stopped(db, "movie")
    ids = [i for i in cutoff_unmet_movie_ids(db) if i not in skip]
    last = dict(db.query(MovieRow.id, MovieRow.last_search_time).filter(MovieRow.id.in_(ids))) if ids else {}
    return sorted(ids, key=lambda i: (last[i].timestamp() if last.get(i) else 0, i))[:batch]


def _episodes_to_search(db: Session, batch: int) -> dict[int, list[int]]:
    """Whole seasons at a time (a season pack can cover them), the seasons searched longest ago first."""
    from mastarr.tv.search import wanted_episodes

    skip = stopped(db, "tv")
    ids = [i for episodes in wanted_episodes(db, "cutoff").values() for i in episodes if i not in skip]
    seasons: dict[tuple[int, int], tuple[float, list[int]]] = {}
    if ids:
        for episode_id, series_id, season, last in db.query(EpisodeRow.id, EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.last_search_time).filter(EpisodeRow.id.in_(ids)):
            oldest, members = seasons.get((series_id, season), (float("inf"), []))
            seasons[(series_id, season)] = (min(oldest, last.timestamp() if last else 0), [*members, episode_id])
    out: dict[int, list[int]] = {}
    for (series_id, _), (_, members) in sorted(seasons.items(), key=lambda kv: (kv[1][0], kv[0]))[:batch]:
        out.setdefault(series_id, []).extend(members)
    return out


def _names(db: Session, movie_ids: list[int], episode_ids: list[int], most: int = 5) -> list[str]:
    names = [
        f"{meta.title} ({meta.year})" if meta.year else meta.title
        for meta in db.query(MovieMetadataRow).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieRow.id.in_(movie_ids[:most]))
    ]
    rows = (
        db.query(SeriesMetadataRow.title, EpisodeRow.season_number, EpisodeRow.episode_number)
        .join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .join(EpisodeRow, EpisodeRow.series_id == SeriesRow.id)
        .filter(EpisodeRow.id.in_(episode_ids[: max(0, most - len(names))]))
    )
    return names + [f"{title} S{season:02d}E{number:02d}" for title, season, number in rows]


def _counted(movies: int, episodes: int) -> str:
    parts = [f"{movies} movie{'' if movies == 1 else 's'}" if movies else "", f"{episodes} episode{'' if episodes == 1 else 's'}" if episodes else ""]
    return " and ".join(p for p in parts if p)


def _counter(media_type: str, limit: int, given_up: list[int]) -> Any:
    """Counts each title's search as soon as it's done (a long batch shows its counts as it goes, and one cut short
    keeps what it did), and tells the Wanted page."""
    from mastarr.realtime import broker

    async def count(searched: list[int], found: set[int]) -> None:
        given_up.extend(await db_call(lambda db: record(db, media_type, searched, found, limit)))
        broker.publish("wanted.updated", {"media_type": media_type}, audience="admin")

    return count


async def search_for_upgrades(_body: dict[str, Any] | None = None) -> str:
    from mastarr import notifications
    from mastarr.movies import search as movie_search
    from mastarr.tv import search as tv_search

    options: IndexerOptions = await db_call(lambda db: settings.get(db, IndexerOptions))
    limit = options.upgrade_search_limit
    movie_ids = await db_call(lambda db: _movies_to_search(db, options.upgrade_batch))
    episodes = await db_call(lambda db: _episodes_to_search(db, options.upgrade_batch))
    given_up_movies: list[int] = []
    given_up_episodes: list[int] = []
    results = []
    if movie_ids:
        searched, grabbed = await movie_search.search_movies_detail(movie_ids, False, quality_only=True, on_searched=_counter("movie", limit, given_up_movies))
        results.append(f"{len(searched)} movies searched, {len(grabbed)} upgrades grabbed")
    if episodes:
        searched_episodes, grabbed_episodes = await tv_search.search_episodes_detail(episodes, False, quality_only=True, on_searched=_counter("tv", limit, given_up_episodes))
        results.append(f"{len(searched_episodes)} episodes searched, {len(grabbed_episodes)} upgrades grabbed")
    if given_up_movies or given_up_episodes:
        names = await db_call(lambda db: _names(db, given_up_movies, given_up_episodes))
        total = len(given_up_movies) + len(given_up_episodes)
        listed = ", ".join(names) + (f" and {total - len(names)} more" if total > len(names) else "")
        log.info("Stopped looking for upgrades for %s", _counted(len(given_up_movies), len(given_up_episodes)))
        await notifications.alert(
            ALERT_KIND,
            "Stopped looking for upgrades",
            f"{_counted(len(given_up_movies), len(given_up_episodes))} still below their quality profile's cutoff after {limit} "
            f"searches without an upgrade: {listed}. Lower the profile's cutoff, or look again from Wanted > Cutoff Unmet.",
            level="info",
            link="/wanted/cutoff",
        )
    return "; ".join(results) or "Nothing below its cutoff to search for"


async def _task() -> None:
    await search_for_upgrades()


async def search_movies(movie_ids: list[int], user_invoked: bool) -> str:
    """A search from Wanted > Cutoff Unmet: a better quality only, and each movie it grabs nothing for counts, as the
    scheduled search's do (without the alert: someone is looking at the page)."""
    from mastarr.movies import search as movie_search

    limit = await db_call(lambda db: settings.get(db, IndexerOptions).upgrade_search_limit)
    searched, grabbed = await movie_search.search_movies_detail(movie_ids, user_invoked, quality_only=True, on_searched=_counter("movie", limit, []))
    return f"{len(searched)} searched, {len(grabbed)} grabbed"


async def search_episodes(by_series: dict[int, list[int]], user_invoked: bool) -> str:
    """search_movies for episodes."""
    from mastarr.tv import search as tv_search

    limit = await db_call(lambda db: settings.get(db, IndexerOptions).upgrade_search_limit)
    searched, grabbed = await tv_search.search_episodes_detail(by_series, user_invoked, quality_only=True, on_searched=_counter("tv", limit, []))
    return f"{len(searched)} episodes searched, {len(grabbed)} grabbed"


# -- a lower profile for titles that aren't upgrading ------------------------------------------------------------------


def _cutoff_ranks(db: Session, media_type: str) -> dict[int, int]:
    """Per profile with something allowed, where its cutoff sits among the qualities: the weight of the cutoff's best
    quality (the first allowed quality when upgrades are off, as `qualities_below_cutoff` takes it)."""
    weights = dict(db.query(QualityDefinitionRow.quality_id, QualityDefinitionRow.weight).filter_by(media_type=media_type).all())
    out: dict[int, int] = {}
    for row in db.query(QualityProfileRow).filter_by(media_type=media_type):
        profile = decision_profiles.from_row(row, [])
        if not any(i.allowed for i in profile.items):
            continue
        cutoff = profile.cutoff if profile.upgrade_allowed else profile.first_allowed_quality().id
        item = profile.item_at(profile.get_index(cutoff))
        out[row.id] = max((weights.get(q.id, 0) for q in item.get_qualities()), default=0)
    return out


def _quality_id(quality: dict[str, Any] | None) -> int | None:
    return ((quality or {}).get("quality") or {}).get("id")


def _titles(db: Session, media_type: str, ids: list[int]) -> list[dict[str, Any]]:
    """The movies, or the series of the episodes, with their profile and their files' qualities."""
    if not ids:
        return []
    if media_type == "movie":
        rows = (
            db.query(MovieRow.id, MovieRow.quality_profile_id, MovieMetadataRow.title, MovieMetadataRow.year, MovieFileRow.quality)
            .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
            .outerjoin(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id)
            .filter(MovieRow.id.in_(ids))
        )
        return [{"id": i, "title": title, "year": year, "profile_id": profile, "episodes": 0, "qualities": {q} - {None}} for i, profile, title, year, quality in rows for q in [_quality_id(quality)]]
    rows = (
        db.query(EpisodeRow.series_id, SeriesRow.quality_profile_id, SeriesMetadataRow.title, SeriesMetadataRow.year, EpisodeFileRow.quality)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .outerjoin(EpisodeFileRow, EpisodeFileRow.id == EpisodeRow.episode_file_id)
        .filter(EpisodeRow.id.in_(ids))
    )
    series: dict[int, dict[str, Any]] = {}
    for series_id, profile, title, year, quality in rows:
        entry = series.setdefault(series_id, {"id": series_id, "title": title, "year": year, "profile_id": profile, "episodes": 0, "qualities": set()})
        entry["episodes"] += 1
        if (q := _quality_id(quality)) is not None:
            entry["qualities"].add(q)
    return list(series.values())


def lower_profiles(db: Session, media_type: str, ids: list[int]) -> dict[str, Any]:
    """For movies (or episodes, by series) below their cutoff: the profiles to step down to, best first, the ones whose
    cutoff the file already meets (every one of the episodes' files for a series), and the one to suggest: the best that
    fits, so the title leaves Cutoff Unmet as it is. Changing to it is a profile change only; nothing is downloaded or
    deleted."""
    from mastarr.movies.wanted import qualities_below_cutoff

    below = qualities_below_cutoff(db, media_type)
    ranks = _cutoff_ranks(db, media_type)
    names = {r.id: r.name for r in db.query(QualityProfileRow).filter_by(media_type=media_type)}
    definitions = {d.quality_id: (d.title, d.weight) for d in db.query(QualityDefinitionRow).filter_by(media_type=media_type)}
    ordered = sorted(ranks, key=lambda p: (-ranks[p], names[p].casefold()))
    out = []
    for title in _titles(db, media_type, ids):
        current, qualities = title["profile_id"], title.pop("qualities")
        fits = [p for p in ordered if p != current and qualities and not qualities & below.get(p, set())]
        lower = {p for p in ordered if p != current and current in ranks and ranks[p] < ranks[current]}
        choices = [p for p in ordered if p in lower or p in fits]
        lowest = min(qualities, key=lambda q: definitions.get(q, ("", 0))[1], default=None)
        out.append(
            {
                **title,
                "quality": definitions.get(lowest, ("Unknown", 0))[0] if lowest is not None else "Unknown",
                "choices": choices,
                "fits": [p for p in choices if p in fits],
                "suggested_id": next((p for p in choices if p in fits), None),
            }
        )
    out.sort(key=lambda t: ((t["title"] or "").casefold(), t["year"] or 0))
    return {"profiles": [{"id": p, "name": names[p]} for p in ordered], "titles": out}


def after_profile_change(db: Session, media_type: str, before: dict[int, int | None]) -> None:
    """Mediarium's "search right away after a title moves to a higher quality profile": monitored titles whose file
    the new profile wants to upgrade (and the old one didn't), or that had no profile and have no file, are searched
    now instead of waiting for the next scheduled search. `before` is title id -> its profile before the change; call
    it after the change is saved."""
    from mastarr.commands import commands
    from mastarr.models import EpisodeFileRow, MovieFileRow
    from mastarr.movies.wanted import qualities_below_cutoff

    below = qualities_below_cutoff(db, media_type)

    def raised(old: int | None, new: int | None, quality: int | None) -> bool:
        if new is None or old == new:
            return False
        if quality is None:  # no file: only titles that were managed by hand weren't searched for already
            return old is None
        return quality in below.get(new, set()) and (old is None or quality not in below.get(old, set()))

    if media_type == "movie":
        rows = db.query(MovieRow, MovieFileRow).outerjoin(MovieFileRow, MovieFileRow.id == MovieRow.movie_file_id).filter(MovieRow.id.in_(before), MovieRow.monitored.is_(True))
        ids = [m.id for m, f in rows if raised(before[m.id], m.quality_profile_id, ((f.quality or {}).get("quality") or {}).get("id") if f else None)]
        if ids:
            commands.push("movies_search", {"movie_ids": ids, "user_invoked": False}, trigger="system")
        return
    rows = (
        db.query(EpisodeRow.id, EpisodeRow.series_id, SeriesRow.quality_profile_id, EpisodeFileRow.quality)
        .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
        .outerjoin(EpisodeFileRow, EpisodeFileRow.id == EpisodeRow.episode_file_id)
        .filter(EpisodeRow.series_id.in_(before), SeriesRow.monitored.is_(True), EpisodeRow.monitored.is_(True), EpisodeRow.season_number > 0)
    )
    by_series: dict[int, list[int]] = {}
    for episode_id, series_id, profile, quality in rows:
        if raised(before[series_id], profile, (quality.get("quality") or {}).get("id") if quality is not None else None):
            by_series.setdefault(series_id, []).append(episode_id)
    for series_id, episode_ids in by_series.items():
        commands.push("episode_search", {"series_id": series_id, "episode_ids": episode_ids, "user_invoked": False}, trigger="system")


def register() -> None:
    from mastarr import schedules
    from mastarr.commands import commands
    from mastarr.scheduler import scheduler

    commands.register(TASK, "Search Cutoff Unmet", search_for_upgrades, live="Searching Cutoff Unmet")
    scheduler.register(TASK, "Search Cutoff Unmet", schedules.interval(TASK), _task, live="Searching Cutoff Unmet")
