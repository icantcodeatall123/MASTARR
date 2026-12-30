"""Server Stats' extras (Mastarr's addition, Settings > Extras): Mastarr Wrapped (the server's year in numbers), the
Users page's superlatives, "Are you still watching?" on Now Playing, rewatches on a series page, the shows people gave
up on, Quality snob (4K files every player shrinks), You asked for it (requests never watched) with request karma and the
library clock.

Plays are Plex's history (plex_plays): one row per item watched, at the time Plex marked it watched, with the item's
length. Streams (plex_streams) are what Mastarr recorded while they played, with where each one stopped. Plays find
library titles by Plex rating key (`media.rating_key`) or by title, shows by title. Times are the server's local time,
as in the rest of Server Stats.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from mastarr import history, settings
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    HistoryEventType,
    HistoryRow,
    MovieMetadataRow,
    MovieRow,
    PlexPlayRow,
    PlexStreamRow,
    SeriesMetadataRow,
    SeriesRow,
    User,
)
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.serverstats.history import ACCOUNTS_KEY, DEVICES_KEY, lookup, users_by_account
from mastarr.serverstats.links import Links
from mastarr.settings.sections import PlexSettings, RequestSettings

SITTING_GAP = timedelta(minutes=30)  # longer than this between one episode ending and the next starting ends a sitting
EPISODE_MS = 45 * 60_000  # an episode's length when Plex didn't say
EPISODE_MINUTES = 42  # an episode's runtime in the library clock when TMDB didn't say
STILL_WATCHING = 6  # episodes of one show in a sitting before Now Playing asks
NIGHT_OWL_HOURS = range(1, 5)  # plays finished from 1 to 5 a.m.
LATE_NIGHT = (21, 4)  # streams started from 9 p.m. to 4 a.m. are late-night
DOZED_WITHIN = 20 * 60_000  # stopped within the last 20 minutes ...
DOZED_LEFT = 2 * 60_000  # ... with at least 2 left (the credits don't count)
GAVE_UP_EPISODES = 2
GAVE_UP_DAYS = 30
SERIAL_EPISODES = 3  # a show "started and dropped" after at most this many episodes
SUPERLATIVE_MINIMUM = 3  # plays, seasons or shows needed to win
KARMA_DAYS = 180
KARMA_MINIMUM = 3  # available requests before karma counts
ASKED_FOR_IT = 25  # titles listed per user

_EPISODES = ("episode",)


def _local(value: datetime) -> datetime:
    return value.astimezone()


def _key(title: str | None) -> str:
    return (title or "").strip().casefold()


def _user(accounts: dict[str, Any], account_id: int) -> dict[str, Any]:
    info = accounts.get(str(account_id)) or {}
    return {"id": account_id, "name": info.get("name") or f"User {account_id}", "thumb": info.get("thumb")}


def _episode_label(play: PlexPlayRow) -> str:
    if play.season is not None and play.episode is not None:
        return f"{play.grandparent_title} S{play.season:02d}E{play.episode:02d}"
    return f"{play.grandparent_title}: {play.title}"


def _ms(play: PlexPlayRow) -> int:
    return play.duration or (EPISODE_MS if play.media_type == "episode" else 0)


class Library:
    """What the library knows about the titles plays name: genres, and how many episodes each season has."""

    def __init__(self, db: Session) -> None:
        self.movie_keys: dict[str, int] = {}  # Plex rating key -> TMDB id
        for rating_key, tmdb_id in db.query(MediaRow.rating_key, MediaRow.tmdb_id).filter(MediaRow.media_type == "movie", MediaRow.rating_key.is_not(None)):
            self.movie_keys[str(rating_key)] = tmdb_id
        self.movie_genres: dict[int, list[str]] = {}
        self.movie_titles: dict[str, list[str]] = {}
        self.movie_years: dict[int, int] = {}
        self.movie_title_years: dict[str, int] = {}
        for tmdb_id, title, genres, year in db.query(MovieMetadataRow.tmdb_id, MovieMetadataRow.title, MovieMetadataRow.genres, MovieMetadataRow.year):
            self.movie_genres[tmdb_id] = list(genres or [])
            self.movie_titles.setdefault(_key(title), list(genres or []))
            self.movie_years[tmdb_id] = year or 0
            self.movie_title_years.setdefault(_key(title), year or 0)
        self.show_genres: dict[str, list[str]] = {}
        for title, genres in db.query(SeriesMetadataRow.title, SeriesMetadataRow.genres):
            self.show_genres.setdefault(_key(title), list(genres or []))
        self.season_episodes: dict[tuple[str, int], int] = {}
        today = datetime.now(UTC)
        rows = (
            db.query(SeriesMetadataRow.title, EpisodeRow.season_number, func.count(EpisodeRow.id))
            .join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
            .join(EpisodeRow, EpisodeRow.series_id == SeriesRow.id)
            .filter(EpisodeRow.season_number > 0, EpisodeRow.air_date_utc.is_not(None), EpisodeRow.air_date_utc <= today)
            .group_by(SeriesMetadataRow.title, EpisodeRow.season_number)
        )
        for title, season, count in rows:
            self.season_episodes[(_key(title), season)] = count

    def genres(self, play: PlexPlayRow) -> list[str]:
        if play.media_type == "episode":
            return self.show_genres.get(_key(play.grandparent_title), [])
        tmdb_id = self.movie_keys.get(str(play.rating_key))
        if tmdb_id is not None and tmdb_id in self.movie_genres:
            return self.movie_genres[tmdb_id]
        return self.movie_titles.get(_key(play.title), [])

    def movie_year(self, play: PlexPlayRow) -> int | None:
        """The year a movie a play names came out, when it's in the library."""
        tmdb_id = self.movie_keys.get(str(play.rating_key))
        year = self.movie_years.get(tmdb_id) if tmdb_id is not None else None
        return year or self.movie_title_years.get(_key(play.title)) or None

    def show_episodes(self, show: str) -> int | None:
        counts = [n for (title, _), n in self.season_episodes.items() if title == _key(show)]
        return sum(counts) if counts else None


def sittings(plays: list[PlexPlayRow]) -> list[list[PlexPlayRow]]:
    """Episodes of one show watched back to back: each starts within SITTING_GAP of the one before ending (a play's
    time is when it was watched, its start that minus its length)."""
    runs: list[list[PlexPlayRow]] = []
    for play in sorted((p for p in plays if p.media_type == "episode" and p.grandparent_title), key=lambda p: p.viewed_at):
        previous = runs[-1][-1] if runs else None
        if previous is not None and previous.grandparent_title == play.grandparent_title and play.viewed_at - timedelta(milliseconds=_ms(play)) - previous.viewed_at <= SITTING_GAP:
            runs[-1].append(play)
        else:
            runs.append([play])
    return runs


def _lateness(when: datetime) -> int | None:
    """Minutes past 6 p.m. for a time from 9 p.m. to 6 a.m. (2 a.m. is later than 11 p.m.), else None."""
    local = _local(when)
    if 6 <= local.hour < 21:
        return None
    return ((local.hour - 18) % 24) * 60 + local.minute


# -- Mastarr Wrapped ---------------------------------------------------------------------------------------------------

NIGHT_HOURS = (22, 23, 0, 1, 2, 3, 4)  # a play started then is late-night
MORNING_HOURS = range(5, 12)
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
TOP = 5  # shows, movies and genres listed per person
SERVER_TOP = 10  # titles, genres and platforms listed for the server
# The year's leaderboards (Mastarr's): the people with the most of each, at least one (two for a binge or a streak)
LEADERS = ("hours", "movies", "episodes", "active_days", "streak", "binge", "night", "morning", "genres", "rewatches", "firsts", "only")
LEADERS_SHOWN = 3
COMPARE_GRACE = timedelta(days=7)  # the year before is compared with when the history starts at most this far into it


def wrapped_years(db: Session) -> list[int]:
    years = db.query(func.distinct(func.strftime("%Y", PlexPlayRow.viewed_at, "localtime"))).all()
    return sorted((int(y) for (y,) in years if y and y.isdigit()), reverse=True)


def _started(play: PlexPlayRow) -> datetime:
    return _local(play.viewed_at - timedelta(milliseconds=_ms(play)))


def _label(play: PlexPlayRow) -> str:
    """What a play is called in a list of titles: a movie's title, an episode's show."""
    return play.title if play.media_type == "movie" else (play.grandparent_title or play.title)


def _hours(ms: float) -> float:
    return round(ms / 3_600_000, 1)


def _streak(days: list[date]) -> dict[str, Any] | None:
    """The longest run of days in a row with something watched."""
    best: tuple[int, date, date] | None = None
    run_start = previous = None
    for day in sorted(set(days)):
        if previous is None or day != previous + timedelta(days=1):
            run_start = day
        previous = day
        length = (day - run_start).days + 1  # type: ignore[operator]
        if best is None or length > best[0]:
            best = (length, run_start, day)  # type: ignore[assignment]
    return {"days": best[0], "start": best[1].isoformat(), "end": best[2].isoformat()} if best else None


def _when(plays: list[PlexPlayRow]) -> tuple[list[dict[str, float]], list[list[int]]]:
    """Hours of movies and episodes each month, and plays by the weekday and hour they started (Monday first)."""
    ms = [[0, 0] for _ in range(12)]
    heatmap = [[0] * 24 for _ in range(7)]
    for play in plays:
        ms[_local(play.viewed_at).month - 1][play.media_type != "movie"] += _ms(play)
        started = _started(play)
        heatmap[started.weekday()][started.hour] += 1
    return [{"movies": _hours(m), "episodes": _hours(e)} for m, e in ms], heatmap


def _busiest_month(monthly: list[dict[str, float]]) -> int | None:
    totals = [m["movies"] + m["episodes"] for m in monthly]
    return max(range(12), key=lambda m: totals[m]) + 1 if any(totals) else None


def _platform(devices: dict[str, Any], play: PlexPlayRow) -> str:
    return (devices.get(str(play.device_id)) or {}).get("platform") or "Unknown"


def people(db: Session) -> dict[int, dict[str, Any]]:
    """Everyone with access to the server, by Plex account: the accounts Plex knows by name (the owner, friends the
    libraries are shared with, home users) and the Mastarr users signed in with Plex."""
    accounts = lookup(db, ACCOUNTS_KEY)
    users = users_by_account(db)
    owner = users.get("1")
    # Plex's history calls the owner account 1: their own Plex id is the same person
    owner_again = {a for a, u in users.items() if a != "1" and owner is not None and u.id == owner.id}
    out = {int(i): _user(accounts, int(i)) for i, info in accounts.items() if str(i).isdigit() and i not in owner_again and (info.get("name") or info.get("plex_name"))}
    for account, user in users.items():
        if account.isdigit() and account not in owner_again and int(account) not in out:
            out[int(account)] = {"id": int(account), "name": user.display_name or user.username or f"User {account}", "thumb": user.avatar}
    return out


def _year_plays(db: Session, year: int) -> list[PlexPlayRow]:
    start, end = datetime(year, 1, 1).astimezone(), datetime(year + 1, 1, 1).astimezone()
    query = db.query(PlexPlayRow).filter(PlexPlayRow.viewed_at >= start, PlexPlayRow.viewed_at < end, PlexPlayRow.media_type.in_(("movie", "episode")))
    return query.order_by(PlexPlayRow.viewed_at).all()


def _totals(db: Session, year: int) -> dict[str, Any] | None:
    """The year before's totals to compare with, over as many of its days as this year has had so far (all of them once
    it's over): hours, plays, people and titles. None when the watch history doesn't go back to its start."""
    start, end = datetime(year, 1, 1).astimezone(), datetime(year + 1, 1, 1).astimezone()
    earliest = db.query(func.min(PlexPlayRow.viewed_at)).scalar()
    if earliest is None or _local(earliest) > start + COMPARE_GRACE:
        return None
    now = datetime.now().astimezone()
    if now < datetime(year + 2, 1, 1).astimezone():
        end = min(end, start + (now - datetime(year + 1, 1, 1).astimezone()))
    rows = (
        db.query(PlexPlayRow.account_id, PlexPlayRow.media_type, PlexPlayRow.title, PlexPlayRow.grandparent_title, PlexPlayRow.duration)
        .filter(PlexPlayRow.viewed_at >= start, PlexPlayRow.viewed_at < end, PlexPlayRow.media_type.in_(("movie", "episode")))
        .all()
    )
    if not rows:
        return None
    ms = sum(duration or (EPISODE_MS if kind == "episode" else 0) for _, kind, _, _, duration in rows)
    titles = {(kind, title if kind == "movie" else (show or title)) for _, kind, title, show, _ in rows}
    return {"year": year, "hours": _hours(ms), "plays": len(rows), "people": len({r[0] for r in rows}), "titles": len(titles)}


def wrapped(db: Session, year: int) -> dict[str, Any]:
    """A year in numbers: the server's (hours, plays and people against the year before, the months, when it's watched,
    the busiest day, the most watched titles, genres, decades and platforms, how much of the library was watched and
    of what came in new), the year's leaderboards, and each person's with access to it, the ones who didn't press play
    too: hours, share, rank, top genres, shows and movies, binge, streak, when they watch, taste twin, what only they
    watched and what they asked for."""
    plays = _year_plays(db, year)
    everyone = people(db)
    names = lookup(db, ACCOUNTS_KEY)
    devices = lookup(db, DEVICES_KEY)
    library = Library(db)
    links = Links(db)
    by_account: dict[int, list[PlexPlayRow]] = defaultdict(list)
    # who watched each title (and who first), for taste twins, "only you", the first to watch and the most shared titles
    viewers: dict[tuple[str, str], set[int]] = defaultdict(set)
    first: dict[tuple[str, str], int] = {}
    for play in plays:
        by_account[play.account_id].append(play)
        everyone.setdefault(play.account_id, _user(names, play.account_id))
        viewers[(play.media_type, _label(play))].add(play.account_id)
        first.setdefault((play.media_type, _label(play)), play.account_id)
    accounts = users_by_account(db)
    asked = _requested(db, list({u.id: u for u in accounts.values()}.values()), since=datetime(year, 1, 1).astimezone()) if accounts else {}
    users = [
        _wrapped_user(
            person, by_account.get(account_id, []), library, links, devices, viewers, first, by_account, everyone, asked.get(accounts[str(account_id)].id, []) if str(account_id) in accounts else []
        )
        for account_id, person in everyone.items()
    ]
    total_hours = sum(u["hours"] for u in users) or 1
    ranked = sorted((u for u in users if u["plays"]), key=lambda u: (-u["hours"], -u["plays"]))
    for rank, u in enumerate(ranked, 1):
        u["rank"] = rank
        u["share"] = round(u["hours"] / total_hours * 100)
    leaders = _leaders(users)
    users.sort(key=lambda u: (-u["hours"], -u["plays"], u["user"]["name"].casefold()))
    for u in users:
        del u["_genres"]
    return {"year": year, "years": wrapped_years(db), "users": users, "server": _server(db, year, plays, users, library, links, devices, viewers), "leaders": leaders}


def _server(
    db: Session,
    year: int,
    plays: list[PlexPlayRow],
    users: list[dict[str, Any]],
    library: Library,
    links: Links,
    devices: dict[str, Any],
    viewers: dict[tuple[str, str], set[int]],
) -> dict[str, Any]:
    """The whole server's year."""
    start, end = datetime(year, 1, 1).astimezone(), datetime(year + 1, 1, 1).astimezone()
    days: Counter[date] = Counter()
    for play in plays:
        days[_local(play.viewed_at).date()] += _ms(play)
    monthly, heatmap = _when(plays)
    latest = {(p.media_type, _label(p)): p for p in plays}  # each title's latest play, for its poster and link

    def most_watched(media_type: str) -> list[dict[str, Any]]:
        """What the most people watched, then the most plays."""
        counts: Counter[str] = Counter()
        ms: Counter[str] = Counter()
        for p in plays:
            if p.media_type == media_type:
                counts[_label(p)] += 1
                ms[_label(p)] += _ms(p)
        top = sorted(counts, key=lambda t: (-len(viewers[(media_type, t)]), -counts[t], -ms[t]))[:SERVER_TOP]
        out = []
        for title in top:
            play = latest[(media_type, title)]
            link = links.play(play.media_type, play.title, play.grandparent_title, play.rating_key)
            out.append({"title": title, "viewers": len(viewers[(media_type, title)]), "plays": counts[title], "hours": _hours(ms[title]), "thumb": play.thumb, "link": link})
        return out

    genres: Counter[str] = Counter()
    decades: Counter[int] = Counter()
    platforms: Counter[str] = Counter()
    platform_ms: Counter[str] = Counter()
    for play in plays:
        genres.update(library.genres(play))
        if play.media_type == "movie" and (released := library.movie_year(play)):
            decades[released // 10 * 10] += 1
        platforms[_platform(devices, play)] += 1
        platform_ms[_platform(devices, play)] += _ms(play)

    # how much of the library was watched: movies with a file, series with any
    watched_movies: set[int] = set()
    watched_shows: set[int] = set()
    watched_episodes: set[tuple[int, int, int]] = set()
    for play in plays:
        link = links.play(play.media_type, play.title, play.grandparent_title, play.rating_key)
        if not link or link["library_id"] is None:
            continue
        if play.media_type == "movie":
            watched_movies.add(link["library_id"])
        else:
            watched_shows.add(link["library_id"])
            if play.season is not None and play.episode is not None:
                watched_episodes.add((link["library_id"], play.season, play.episode))
    movies_on_disk = {movie_id for (movie_id,) in db.query(MovieRow.id).filter(MovieRow.movie_file_id > 0)}
    shows_on_disk = {series_id for (series_id,) in db.query(func.distinct(EpisodeFileRow.series_id))}

    # what came in new this year (not upgrades), and how much of it was watched
    new = db.query(HistoryRow).filter(HistoryRow.event_type == HistoryEventType.IMPORTED, HistoryRow.date >= start, HistoryRow.date < end, history.not_upgrade())
    new_movies = {movie_id for (movie_id,) in new.filter(HistoryRow.movie_id.is_not(None)).with_entities(HistoryRow.movie_id).distinct()}
    new_episodes = {
        tuple(row) for row in new.join(EpisodeRow, EpisodeRow.id == HistoryRow.episode_id).with_entities(EpisodeRow.series_id, EpisodeRow.season_number, EpisodeRow.episode_number).distinct()
    }

    busiest = max(days.items(), key=lambda d: d[1], default=None)
    now = datetime.now().astimezone()
    elapsed = (end - start).days if now >= end else 0 if now < start else (now.date() - start.date()).days + 1  # days of the year so far
    hours = _hours(sum(_ms(p) for p in plays))
    return {
        "hours": hours,
        "movie_hours": _hours(sum(_ms(p) for p in plays if p.media_type == "movie")),
        "episode_hours": _hours(sum(_ms(p) for p in plays if p.media_type == "episode")),
        "plays": len(plays),
        "movies": sum(1 for p in plays if p.media_type == "movie"),
        "episodes": sum(1 for p in plays if p.media_type == "episode"),
        "people": len({p.account_id for p in plays}),
        "with_access": len(users),
        "titles": len(viewers),
        "movie_titles": sum(1 for kind, _ in viewers if kind == "movie"),
        "shows": sum(1 for kind, _ in viewers if kind == "episode"),
        "active_days": len(days),
        "days": elapsed,
        "rewatches": sum(u["rewatches"] for u in users),
        "monthly": monthly,
        "heatmap": heatmap,
        "busiest_day": {"date": busiest[0].isoformat(), "hours": _hours(busiest[1])} if busiest else None,
        "busiest_month": _busiest_month(monthly),
        "top_movies": most_watched("movie"),
        "top_shows": most_watched("episode"),
        "genres": [{"name": g, "plays": n} for g, n in genres.most_common(SERVER_TOP)],
        "decades": [{"decade": d, "plays": decades[d]} for d in sorted(decades)],
        "platforms": [{"name": p, "plays": n, "hours": _hours(platform_ms[p])} for p, n in platforms.most_common(SERVER_TOP)],
        "library": {"movies": len(watched_movies & movies_on_disk), "movies_total": len(movies_on_disk), "shows": len(watched_shows & shows_on_disk), "shows_total": len(shows_on_disk)},
        "added": {"movies": len(new_movies), "episodes": len(new_episodes), "movies_watched": len(new_movies & watched_movies), "episodes_watched": len(new_episodes & watched_episodes)},
        "previous": _totals(db, year - 1),
    }


def _leaders(users: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The year's leaderboards: the people with the most of each (none when nobody has any)."""
    measures: dict[str, Any] = {
        "hours": lambda u: (u["hours"], None),
        "movies": lambda u: (u["movies"], None),
        "episodes": lambda u: (u["episodes"], None),
        "active_days": lambda u: (u["active_days"], None),
        "streak": lambda u: ((u["streak"] or {}).get("days", 0), None),
        "binge": lambda u: ((u["longest_binge"] or {}).get("episodes", 0), (u["longest_binge"] or {}).get("show")),
        "night": lambda u: (u["night_plays"], None),
        "morning": lambda u: (u["morning_plays"], None),
        "genres": lambda u: (len(u["_genres"]), None),
        "rewatches": lambda u: (u["rewatches"], None),
        "firsts": lambda u: (u["firsts"], None),
        "only": lambda u: ((u["only_you"] or {}).get("count", 0), None),
    }
    out = []
    for leader in LEADERS:
        measure = measures[leader]
        least = 2 if leader in ("binge", "streak") else 1
        contenders = sorted((u for u in users if u["plays"] and measure(u)[0] >= least), key=lambda u: (-measure(u)[0], -u["hours"]))
        if contenders:
            entries = [{"user": u["user"], "value": measure(u)[0], "detail": measure(u)[1]} for u in contenders[:LEADERS_SHOWN]]
            out.append({"id": leader, "entries": entries})
    return out


def _wrapped_user(  # noqa: PLR0913
    user: dict[str, Any],
    plays: list[PlexPlayRow],
    library: Library,
    links: Links,
    devices: dict[str, Any],
    viewers: dict[tuple[str, str], set[int]],
    first: dict[tuple[str, str], int],
    by_account: dict[int, list[PlexPlayRow]],
    everyone: dict[int, dict[str, Any]],
    requested: list[Any],
) -> dict[str, Any]:
    movies = [p for p in plays if p.media_type == "movie"]
    episodes = [p for p in plays if p.media_type == "episode"]
    genres: Counter[str] = Counter()
    for play in plays:
        genres.update(library.genres(play))
    shows = Counter(p.grandparent_title for p in episodes if p.grandparent_title)
    show_ms: Counter[str] = Counter()
    for p in episodes:
        if p.grandparent_title:
            show_ms[p.grandparent_title] += _ms(p)
    movie_plays = Counter(p.title for p in movies)
    last_play = {_label(p): p for p in plays}  # the latest play of each title, for its poster and link
    watched: Counter[tuple[str, str]] = Counter()
    for play in plays:
        watched[(play.media_type, play.title if play.media_type == "movie" else _episode_label(play))] += 1
    rewatched = next(((kind, title, n) for (kind, title), n in watched.most_common(1) if n > 1), None)
    runs = [r for r in sittings(episodes) if len(r) > 1]
    binge = max(runs, key=lambda r: (len(r), sum(_ms(p) for p in r)), default=None)
    late = [(lateness, p) for p in movies if (lateness := _lateness(p.viewed_at)) is not None]
    latest = max(late, key=lambda item: item[0], default=None)
    rewatched_play = next((p for p in plays if rewatched and (p.title if p.media_type == "movie" else _episode_label(p)) == rewatched[1]), None)

    def card(play: PlexPlayRow) -> dict[str, Any]:
        return {"thumb": play.thumb, "link": links.play(play.media_type, play.title, play.grandparent_title, play.rating_key)}

    # when: months, weekdays and hours, streak
    monthly, heatmap = _when(plays)
    weekdays = [sum(row) for row in heatmap]
    hours_of_day = [sum(row[h] for row in heatmap) for h in range(24)]
    platforms = Counter(_platform(devices, p) for p in plays)
    # who you watch like, what only you watched, what you were first to
    mine = {(p.media_type, _label(p)) for p in plays}
    twin = None
    for other_id, other_plays in by_account.items():
        if other_id == user["id"] or not mine:
            continue
        theirs = {(p.media_type, _label(p)) for p in other_plays}
        shared = mine & theirs
        if not shared:
            continue
        score = len(shared) / len(mine | theirs)
        if twin is None or score > twin[0]:
            twin = (score, other_id, shared)
    times_played = Counter((p.media_type, _label(p)) for p in plays)
    only = sorted((t for t in mine if viewers[t] == {user["id"]}), key=lambda t: (-times_played[t], t[1].casefold()))
    firsts = sum(1 for t in mine if len(viewers[t]) > 1 and first[t] == user["id"])
    decades = Counter(year // 10 * 10 for p in movies if (year := library.movie_year(p)))
    return {
        "user": user,
        "plays": len(plays),
        "movies": len(movies),
        "episodes": len(episodes),
        "hours": _hours(sum(_ms(p) for p in plays)),
        "movie_hours": _hours(sum(_ms(p) for p in movies)),
        "episode_hours": _hours(sum(_ms(p) for p in episodes)),
        "titles": len(mine),
        "shows": len(shows),
        "active_days": len({_local(p.viewed_at).date() for p in plays}),
        "top_genres": [{"name": g, "plays": n} for g, n in genres.most_common(TOP)],
        "top_shows": [{"title": s, "episodes": n, "hours": _hours(show_ms[s]), **card(last_play[s])} for s, n in shows.most_common(TOP)],
        "top_movies": [{"title": t, "times": n, **card(last_play[t])} for t, n in sorted(movie_plays.items(), key=lambda m: (-m[1], -last_play[m[0]].viewed_at.timestamp()))[:TOP]],
        "most_rewatched": (
            {"title": rewatched[1], "media_type": rewatched[0], "times": rewatched[2], **(card(rewatched_play) if rewatched_play else {"thumb": None, "link": None})}
            if rewatched
            else None
        ),
        "rewatches": sum(n - 1 for n in watched.values() if n > 1),
        "longest_binge": (
            {
                "show": binge[0].grandparent_title,
                "episodes": len(binge),
                "hours": _hours(sum(_ms(p) for p in binge)),
                "date": _local(binge[0].viewed_at).date().isoformat(),
                "thumb": binge[0].thumb,
                "link": links.show(binge[0].grandparent_title),
            }
            if binge
            else None
        ),
        "latest_night": (
            {"title": latest[1].title, "at": _local(latest[1].viewed_at).isoformat(), "thumb": latest[1].thumb, "link": links.movie(latest[1].title, latest[1].rating_key)} if latest else None
        ),
        "first_play": {"title": _label(plays[0]), "date": _local(plays[0].viewed_at).date().isoformat(), **card(plays[0])} if plays else None,
        "last_play": {"title": _label(plays[-1]), "date": _local(plays[-1].viewed_at).date().isoformat(), **card(plays[-1])} if plays else None,
        "monthly": monthly,
        "heatmap": heatmap,
        "busiest_month": _busiest_month(monthly),
        "favourite_weekday": WEEKDAYS[max(range(7), key=lambda d: weekdays[d])] if plays else None,
        "peak_hour": max(range(24), key=lambda h: hours_of_day[h]) if plays else None,
        "night_plays": sum(hours_of_day[h] for h in NIGHT_HOURS),
        "morning_plays": sum(hours_of_day[h] for h in MORNING_HOURS),
        "platform": platforms.most_common(1)[0][0] if platforms else None,
        "streak": _streak([_local(p.viewed_at).date() for p in plays]),
        "decade": {"decade": decades.most_common(1)[0][0], "movies": decades.most_common(1)[0][1]} if decades else None,
        "taste_twin": (
            {"user": everyone.get(twin[1]) or {"id": twin[1], "name": f"User {twin[1]}", "thumb": None}, "percent": round(twin[0] * 100), "shared": len(twin[2]), "example": sorted(twin[2])[0][1]}
            if twin
            else None
        ),
        "only_you": {"count": len(only), "examples": [{"title": t, **card(last_play[t])} for _, t in only[:3]]} if only else None,
        "firsts": firsts,
        "requested": {"asked": len(requested), "watched": sum(1 for r in requested if r.watched)} if requested else None,
        "rank": None,
        "share": 0,
        "_genres": set(genres),
    }


# -- superlatives ------------------------------------------------------------------------------------------------------


def _period(query: Any, column: Any, days: int) -> Any:
    return query.filter(column >= datetime.now(UTC) - timedelta(days=days)) if days > 0 else query


def superlatives(db: Session, days: int) -> list[dict[str, Any]]:
    """The Users page's awards for the period: Night Owl, Completionist, Serial Starter, Comfort Rewatcher and Dozer.
    Each goes to the account with the best score, once it has enough to count."""
    accounts = lookup(db, ACCOUNTS_KEY)
    library = Library(db)
    plays = _period(db.query(PlexPlayRow).filter(PlexPlayRow.media_type.in_(["movie", "episode"])), PlexPlayRow.viewed_at, days).all()
    every_episode = db.query(PlexPlayRow).filter(PlexPlayRow.media_type == "episode").all()  # a show dropped needs all of its history
    out: list[dict[str, Any]] = []

    def award(key: str, title: str, description: str, scores: dict[int, tuple[float, ...]], value: Any) -> None:
        if not scores:
            return
        account_id = max(scores, key=lambda a: scores[a])
        out.append({"id": key, "title": title, "description": description, "user": _user(accounts, account_id), "value": value(account_id)})

    owls = Counter(p.account_id for p in plays if _local(p.viewed_at).hour in NIGHT_OWL_HOURS)
    owls = Counter({a: n for a, n in owls.items() if n >= SUPERLATIVE_MINIMUM})
    award("night_owl", "Night Owl", "Most plays between 1 and 5 a.m.", {a: (n,) for a, n in owls.items()}, lambda a: f"{owls[a]} plays after 1 a.m.")

    seasons: dict[int, dict[tuple[str, int], set[int]]] = defaultdict(lambda: defaultdict(set))
    for p in plays:
        if p.media_type == "episode" and p.season and p.episode is not None and p.grandparent_title:
            seasons[p.account_id][(_key(p.grandparent_title), p.season)].add(p.episode)
    finishing: dict[int, tuple[int, int]] = {}
    for account_id, started in seasons.items():
        known = {k: eps for k, eps in started.items() if library.season_episodes.get(k)}
        finished = sum(1 for k, eps in known.items() if len(eps) >= library.season_episodes[k])
        if len(known) >= SUPERLATIVE_MINIMUM:
            finishing[account_id] = (finished, len(known))
    award(
        "completionist",
        "Completionist",
        "Finishes the seasons they start",
        {a: (f / s, f) for a, (f, s) in finishing.items() if f},
        lambda a: f"Finished {finishing[a][0]} of {finishing[a][1]} seasons started",
    )

    dropped = _dropped(every_episode, library, SERIAL_EPISODES)
    starters = Counter(a for a, _show, _plays in dropped if any(_period_ok(p.viewed_at, days) for p in _plays))
    starters = Counter({a: n for a, n in starters.items() if n >= SUPERLATIVE_MINIMUM})
    award("serial_starter", "Serial Starter", "Starts lots of shows, finishes none", {a: (n,) for a, n in starters.items()}, lambda a: f"Dropped {starters[a]} shows within three episodes")

    repeats: dict[int, tuple[int, str]] = {}
    per_show: dict[tuple[int, str], list[PlexPlayRow]] = defaultdict(list)
    for p in plays:
        if p.media_type == "episode" and p.grandparent_title:
            per_show[(p.account_id, p.grandparent_title)].append(p)
    for (account_id, show), show_plays in per_show.items():
        comedy = "Comedy" in library.show_genres.get(_key(show), ["Comedy"])  # unknown shows count
        again = len(show_plays) - len({(p.season, p.episode, p.title) for p in show_plays})
        if comedy and again >= SUPERLATIVE_MINIMUM and again > repeats.get(account_id, (0, ""))[0]:
            repeats[account_id] = (again, show)
    award("comfort_rewatcher", "Comfort Rewatcher", "The same sitcom on repeat", {a: (n,) for a, (n, _) in repeats.items()}, lambda a: f"{repeats[a][1]}: {repeats[a][0]} episodes again")

    dozes = Counter(s.account_id for s in _dozed(db, days))
    dozes = Counter({a: n for a, n in dozes.items() if n >= 2})
    award("dozer", "Dozer", "Late-night movies stopped in the last 20 minutes", {a: (n,) for a, n in dozes.items()}, lambda a: f"Dozed off in {dozes[a]} late-night movies")
    return out


def _period_ok(when: datetime, days: int) -> bool:
    return days <= 0 or when >= datetime.now(UTC) - timedelta(days=days)


def _dropped(episodes: list[PlexPlayRow], library: Library, most: int) -> list[tuple[int, str, list[PlexPlayRow]]]:
    """Shows an account watched no more than `most` episodes of, all in season 1, not for GAVE_UP_DAYS days, that
    have more episodes than that (when the library knows)."""
    per_show: dict[tuple[int, str], list[PlexPlayRow]] = defaultdict(list)
    for p in episodes:
        if p.grandparent_title:
            per_show[(p.account_id, p.grandparent_title)].append(p)
    cutoff = datetime.now(UTC) - timedelta(days=GAVE_UP_DAYS)
    out = []
    for (account_id, show), plays in per_show.items():
        numbers = {p.episode for p in plays}
        if any((p.season or 1) != 1 for p in plays) or len(numbers) > most or max((n or 0 for n in numbers), default=0) > most:
            continue
        if max(p.viewed_at for p in plays) > cutoff:
            continue
        total = library.show_episodes(show)
        if total is not None and total <= len(numbers):
            continue
        out.append((account_id, show, plays))
    return out


def _dozed(db: Session, days: int) -> list[PlexStreamRow]:
    """Late-night movie streams stopped in their last 20 minutes (not just the credits) and not finished later."""
    streams = _period(db.query(PlexStreamRow).filter(PlexStreamRow.media_type == "movie", PlexStreamRow.duration.is_not(None), PlexStreamRow.view_offset.is_not(None)), PlexStreamRow.started, days).all()
    out = []
    for s in streams:
        hour = _local(s.started).hour
        left = (s.duration or 0) - (s.view_offset or 0)
        if not (hour >= LATE_NIGHT[0] or hour < LATE_NIGHT[1]) or not DOZED_LEFT <= left <= DOZED_WITHIN:
            continue
        finished = (
            db.query(PlexPlayRow.id)
            .filter(PlexPlayRow.account_id == s.account_id, PlexPlayRow.title == s.title, PlexPlayRow.viewed_at >= s.started, PlexPlayRow.viewed_at <= s.stopped + timedelta(hours=12))
            .first()
        )
        if finished is None:
            out.append(s)
    return out


# -- Now Playing: "Are you still watching?" ----------------------------------------------------------------------------


def binges(db: Session, sessions: list[dict[str, Any]]) -> dict[str, int]:
    """The episode each episode session is in its sitting (1 = the first), by session key. Earlier episodes come from
    Plex's history and the streams Mastarr recorded; the account matches by id or by name."""
    accounts = lookup(db, ACCOUNTS_KEY)
    now = datetime.now(UTC)
    out: dict[str, int] = {}
    for s in sessions:
        if s.get("media_type") != "episode" or not s.get("grandparent_title"):
            continue
        name = _key(s["user"].get("name"))
        ids = {s["user"].get("id")} | {int(i) for i, info in accounts.items() if i.isdigit() and _key((info or {}).get("name")) == name}
        since = now - timedelta(hours=12)
        ends = [
            (viewed, duration or EPISODE_MS)
            for viewed, duration in db.query(PlexPlayRow.viewed_at, PlexPlayRow.duration).filter(
                PlexPlayRow.account_id.in_(ids), PlexPlayRow.grandparent_title == s["grandparent_title"], PlexPlayRow.viewed_at >= since
            )
        ]
        for stopped, duration, offset in db.query(PlexStreamRow.stopped, PlexStreamRow.duration, PlexStreamRow.view_offset).filter(
            PlexStreamRow.account_id.in_(ids), PlexStreamRow.grandparent_title == s["grandparent_title"], PlexStreamRow.stopped >= since
        ):
            if duration and offset and offset >= duration * 0.9 and not any(abs((stopped - e).total_seconds()) < 600 for e, _ in ends):
                ends.append((stopped, duration))
        count = 1
        start = now - timedelta(milliseconds=s.get("view_offset") or 0)
        for end, duration in sorted(ends, reverse=True):
            if end > start:
                continue
            if start - end > SITTING_GAP:
                break
            count += 1
            start = end - timedelta(milliseconds=duration)
        out[s["session_key"]] = count
    return out


# -- a series page's rewatches, and the shows people gave up on --------------------------------------------------------


def rewatches(db: Session, title: str) -> list[dict[str, Any]]:
    """How many times each account has been through a show beyond the first: its plays over the distinct episodes
    it watched."""
    accounts = lookup(db, ACCOUNTS_KEY)
    rows = db.query(PlexPlayRow.account_id, PlexPlayRow.season, PlexPlayRow.episode, PlexPlayRow.title).filter(
        PlexPlayRow.media_type == "episode", func.lower(PlexPlayRow.grandparent_title) == title.strip().lower()
    )
    plays: dict[int, list[tuple[Any, ...]]] = defaultdict(list)
    for account_id, season, episode, episode_title in rows:
        plays[account_id].append((season, episode, episode_title))
    out = []
    for account_id, watched in plays.items():
        distinct = len(set(watched))
        times = len(watched) // distinct if distinct >= SUPERLATIVE_MINIMUM else 1
        if times > 1:
            out.append({"user": _user(accounts, account_id), "rewatched": times - 1, "plays": len(watched), "episodes": distinct})
    return sorted(out, key=lambda r: (-r["rewatched"], -r["plays"]))


def gave_up(db: Session) -> list[dict[str, Any]]:
    """Shows someone watched one or two episodes of, then left for a month or more."""
    accounts = lookup(db, ACCOUNTS_KEY)
    episodes = db.query(PlexPlayRow).filter(PlexPlayRow.media_type == "episode").all()
    out = []
    links = Links(db)
    for account_id, show, plays in _dropped(episodes, Library(db), GAVE_UP_EPISODES):
        last = max(plays, key=lambda p: p.viewed_at)
        out.append(
            {"user": _user(accounts, account_id), "show": show, "episodes": len({p.episode for p in plays}), "last_episode": last.episode, "last_played": last.viewed_at, "thumb": last.thumb, "link": links.show(show)}
        )
    return sorted(out, key=lambda r: r["last_played"], reverse=True)[:100]


# -- Quality snob ------------------------------------------------------------------------------------------------------


def quality_snob(db: Session) -> list[dict[str, Any]]:
    """4K titles that have only ever played shrunk: every stream of them was transcoded below 4K."""
    titles: dict[tuple[str, str, str], list[PlexStreamRow]] = defaultdict(list)
    for s in db.query(PlexStreamRow).filter(PlexStreamRow.media_type.in_(["movie", "episode"]), func.lower(PlexStreamRow.source_resolution) == "4k"):
        titles[(s.media_type, s.grandparent_title or "", s.title)].append(s)
    out = []
    links = Links(db)
    for (media_type, show, title), streams in titles.items():
        if any((s.stream_resolution or "").lower() == "4k" for s in streams):
            continue
        shrunk = Counter(s.stream_resolution or "unknown" for s in streams).most_common(1)[0][0]
        out.append(
            {
                "media_type": media_type,
                "title": title,
                "show": show or None,
                "streams": len(streams),
                "shrunk_to": shrunk,
                "players": sorted({s.player or s.platform for s in streams if s.player or s.platform})[:4],
                "last_played": max(s.stopped for s in streams),
                "link": links.show(show) if media_type == "episode" else links.movie(title),
            }
        )
    return sorted(out, key=lambda r: (-r["streams"], r["title"].casefold()))


# -- requests: You asked for it, and request karma ---------------------------------------------------------------------


@dataclass
class _Requested:
    request: MediaRequestRow
    media: MediaRow
    title: str
    year: int
    poster_path: str | None
    watched: bool


def accounts_of(db: Session, user: User) -> set[int]:
    """The Plex accounts in history that are this user: their Plex id, and account 1 for the server's owner."""
    ids = {user.plex_id} if user.plex_id else set()
    if settings.get(db, PlexSettings).owner_user_id == user.id:
        ids.add(1)
    return ids


def _requested(db: Session, users: list[User], since: datetime | None = None) -> dict[int, list[_Requested]]:
    """Each user's approved requests that are on Plex now, and whether they've watched each."""
    query = (
        db.query(MediaRequestRow, MediaRow)
        .join(MediaRow, MediaRequestRow.media_id == MediaRow.id)
        .filter(
            MediaRequestRow.requested_by_id.in_([u.id for u in users]),
            MediaRequestRow.status.in_([MediaRequestStatus.APPROVED, MediaRequestStatus.COMPLETED]),
            MediaRow.status.in_([MediaStatus.AVAILABLE, MediaStatus.PARTIALLY_AVAILABLE]),
        )
    )
    if since is not None:
        query = query.filter(MediaRequestRow.created_at >= since)
    pairs = query.order_by(MediaRequestRow.created_at.desc()).all()
    if not pairs:
        return {}
    accounts = {u.id: accounts_of(db, u) for u in users}
    movie_meta = {m.tmdb_id: m for m in db.query(MovieMetadataRow).filter(MovieMetadataRow.tmdb_id.in_([m.tmdb_id for _, m in pairs if m.media_type == "movie"]))}
    show_meta = {m.tmdb_id: m for m in db.query(SeriesMetadataRow).filter(SeriesMetadataRow.tmdb_id.in_([m.tmdb_id for _, m in pairs if m.media_type == "tv"]))}
    every = set().union(*accounts.values()) if accounts else set()
    movie_plays: dict[int, tuple[set[str], set[str]]] = defaultdict(lambda: (set(), set()))
    show_plays: dict[int, set[str]] = defaultdict(set)
    if every:
        for account_id, media_type, rating_key, title, show in db.query(
            PlexPlayRow.account_id, PlexPlayRow.media_type, PlexPlayRow.rating_key, PlexPlayRow.title, PlexPlayRow.grandparent_title
        ).filter(PlexPlayRow.account_id.in_(every), PlexPlayRow.media_type.in_(["movie", "episode"])):
            if media_type == "movie":
                movie_plays[account_id][0].add(str(rating_key))
                movie_plays[account_id][1].add(_key(title))
            else:
                show_plays[account_id].add(_key(show))
    out: dict[int, list[_Requested]] = defaultdict(list)
    for request, media in pairs:
        meta = (movie_meta if media.media_type == "movie" else show_meta).get(media.tmdb_id)
        title = meta.title if meta is not None else f"TMDB {media.tmdb_id}"
        mine = accounts.get(request.requested_by_id, set())
        if media.media_type == "movie":
            watched = any(str(media.rating_key) in movie_plays[a][0] or _key(title) in movie_plays[a][1] for a in mine)
        else:
            watched = any(_key(title) in show_plays[a] for a in mine)
        out[request.requested_by_id].append(_Requested(request, media, title, meta.year if meta is not None else 0, meta.poster_path if meta is not None else None, watched))
    return out


def asked_for_it(db: Session) -> list[dict[str, Any]]:
    """For each user with requests on Plex: how many they've watched, and the ones they never have."""
    users = db.query(User).all()
    requested = _requested(db, users)
    karma = settings.get(db, RequestSettings).karma_bonus
    links = Links(db)
    out = []
    for user in users:
        mine = requested.get(user.id) or []
        if not mine:
            continue
        never = [r for r in mine if not r.watched]
        out.append(
            {
                "user": {"id": user.id, "name": user.name, "avatar": user.avatar},
                "linked": bool(accounts_of(db, user)),
                "requested": len(mine),
                "watched": len(mine) - len(never),
                "karma": karma_for(db, user) if karma else None,
                "never": [
                    {
                        "media_type": r.media.media_type,
                        "tmdb_id": r.media.tmdb_id,
                        "title": r.title,
                        "year": r.year,
                        "poster_path": r.poster_path,
                        "requested_at": r.request.created_at,
                        "link": links.link(r.media.media_type, r.media.tmdb_id),
                    }
                    for r in never[:ASKED_FOR_IT]
                ],
            }
        )
    return sorted(out, key=lambda r: (-(r["requested"] - r["watched"]), r["user"]["name"].casefold()))


def karma_for(db: Session, user: User) -> int:
    """Request karma: extra requests per quota period, Settings > Requests' bonus times the share of the user's
    requests from the last KARMA_DAYS days (once on Plex) they've watched. 0 until KARMA_MINIMUM are on Plex."""
    bonus = settings.get(db, RequestSettings).karma_bonus
    if not bonus or not accounts_of(db, user):
        return 0
    mine = _requested(db, [user], datetime.now(UTC) - timedelta(days=KARMA_DAYS)).get(user.id) or []
    if len(mine) < KARMA_MINIMUM:
        return 0
    return math.floor(bonus * sum(1 for r in mine if r.watched) / len(mine))


# -- the library clock --------------------------------------------------------------------------------------------------


def library_clock(db: Session) -> dict[str, Any]:
    """How long watching every movie and episode with a file back to back would take, and the day it would end."""
    movies, movie_minutes = (
        db.query(func.count(MovieRow.id), func.coalesce(func.sum(MovieMetadataRow.runtime), 0))
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .filter(MovieRow.movie_file_id != 0)
        .one()
    )
    episodes, episode_minutes, unknown = (
        db.query(func.count(EpisodeRow.id), func.coalesce(func.sum(EpisodeRow.runtime), 0), func.coalesce(func.sum(case((EpisodeRow.runtime > 0, 0), else_=1)), 0))
        .join(EpisodeFileRow, EpisodeRow.episode_file_id == EpisodeFileRow.id)
        .one()
    )
    episode_minutes += unknown * EPISODE_MINUTES
    total = int(movie_minutes) + int(episode_minutes)
    return {
        "movies": movies,
        "movie_minutes": int(movie_minutes),
        "episodes": episodes,
        "episode_minutes": int(episode_minutes),
        "total_minutes": total,
        "finish": (datetime.now() + timedelta(minutes=total)).date().isoformat(),
    }
