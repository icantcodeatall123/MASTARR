"""Library > Watch Now (Mastarr's addition): what to watch tonight from the movies you have.

Shelves (never seen and highly rated, short on time, recently added, and Pad My Letterboxd Stats' shorts when Settings >
Extras has it on), the matchmaker (a profile of what you're after:
mood, time, era, company, seen it or not; each movie answers as a profile of its own, with the reasons it's a match)
and the roulette wheel. Movies need a file; once Plex has them they open on Plex Web to watch (`plex_url`). What you've seen comes
from Plex's watch history for your Plex account (any account when yours isn't linked).
"""

from __future__ import annotations

import random
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy.orm import Session, load_only

from mastarr import history
from mastarr.models import HistoryEventType, HistoryRow, MovieFileRow, MovieMetadataRow, MovieRow, PlexPlayRow, User
from mastarr.models.media import MediaRow
from mastarr.jellyfin.service import web_url as jellyfin_web_url
from mastarr.plex import service as plex_service
from mastarr.serverstats.extras import accounts_of

SHELF = 24  # movies a shelf shows
MATCHES = 40
HIGHLY_RATED = 7.5
WELL_KNOWN = 5000  # IMDb votes for "highly rated"
SHORT = 95  # minutes
RECENT_DAYS = 30
FOUND_LATER = timedelta(days=1)  # a file found on disk this long after its movie was added came in new

# Moods as the TMDB genres that answer them, with weights
MOODS: dict[str, dict[str, int]] = {
    "laugh": {"Comedy": 3, "Animation": 1, "Family": 1},
    "feel": {"Drama": 2, "Romance": 1, "War": 1, "History": 1},
    "thrill": {"Thriller": 2, "Action": 2, "Crime": 1, "Mystery": 1},
    "scared": {"Horror": 3, "Thriller": 1},
    "swoon": {"Romance": 3, "Comedy": 1, "Drama": 1},
    "think": {"Science Fiction": 2, "Mystery": 2, "Documentary": 1, "Drama": 1},
    "escape": {"Adventure": 2, "Fantasy": 2, "Science Fiction": 1, "Action": 1},
    "cozy": {"Family": 2, "Animation": 2, "Comedy": 1, "Music": 1},
    "learn": {"Documentary": 3, "History": 2},
}
COMPANY_BOOST = {"date": {"Romance": 2, "Comedy": 1}, "friends": {"Comedy": 1, "Horror": 1, "Action": 1}}
# Certifications too grown-up for family night, and the ones fine for kids (US first, then common others)
ADULT = {"R", "NC-17", "X", "18", "R18", "R18+", "MA15+", "16", "TV-MA"}
KIDS = {"G", "PG", "U", "TV-Y", "TV-Y7", "TV-G", "0", "6", "7", "AL", "L", "PG-8"}
ERAS = {"classic": (0, 1969), "1970": (1970, 1979), "1980": (1980, 1989), "1990": (1990, 1999), "2000": (2000, 2009), "2010": (2010, 2019), "2020": (2020, 9999)}
ERA_NAMES = {"classic": "a classic", "1970": "the 70s", "1980": "the 80s", "1990": "the 90s", "2000": "the 2000s", "2010": "the 2010s", "2020": "the 2020s"}


@dataclass
class Candidate:
    movie: MovieRow
    meta: MovieMetadataRow
    added: datetime
    rating_key: str | None
    watched: int
    last_watched: datetime | None
    jellyfin_id: str | None = None


@dataclass
class Links:
    """Where a movie opens to watch: Plex Web (the server's machine id) and Jellyfin's web app."""

    machine_id: str
    jellyfin: Any = None  # JellyfinSettings, when Jellyfin is connected


def links(db: Session) -> Links:
    from mastarr.jellyfin import service as jellyfin_service

    value = jellyfin_service.jellyfin_settings(db)
    return Links(plex_service.plex_settings(db).machine_id, value if jellyfin_service.connected(value) else None)


def _key(title: str | None) -> str:
    return (title or "").strip().casefold()


def accounts_for(db: Session, user: User | None) -> set[int] | None:
    """The Plex accounts in watch history that are this user; None (any account) when there's no link."""
    if user is None:
        return None
    return accounts_of(db, user) or None  # the same matching as You asked for it


CANDIDATE_FIELDS = (
    MovieMetadataRow.id,
    MovieMetadataRow.tmdb_id,
    MovieMetadataRow.title,
    MovieMetadataRow.year,
    MovieMetadataRow.in_cinemas,
    MovieMetadataRow.overview,
    MovieMetadataRow.poster_path,
    MovieMetadataRow.backdrop_path,
    MovieMetadataRow.runtime,
    MovieMetadataRow.genres,
    MovieMetadataRow.certification,
    MovieMetadataRow.imdb_rating,
    MovieMetadataRow.imdb_votes,
    MovieMetadataRow.tmdb_rating,
    MovieMetadataRow.popularity,
)


def candidates(db: Session, accounts: set[int] | None) -> list[Candidate]:
    """Every library movie with a file, with its Plex rating key and how often you've watched it."""
    rows = (
        db.query(MovieRow, MovieMetadataRow, MovieFileRow.date_added)
        .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .join(MovieFileRow, MovieRow.movie_file_id == MovieFileRow.id)
        # what the shelves, Movie Match and Roulette read: not the cast, crew and keywords of thousands of movies
        .options(load_only(MovieRow.id, MovieRow.monitored, MovieRow.added), load_only(*CANDIDATE_FIELDS))
        .all()
    )
    keys = {tmdb_id: str(rk) for tmdb_id, rk in db.query(MediaRow.tmdb_id, MediaRow.rating_key).filter(MediaRow.media_type == "movie", MediaRow.rating_key.is_not(None))}
    jellyfin = {tmdb_id: jf for tmdb_id, jf in db.query(MediaRow.tmdb_id, MediaRow.jellyfin_id).filter(MediaRow.media_type == "movie", MediaRow.jellyfin_id.is_not(None))}
    plays = db.query(PlexPlayRow.rating_key, PlexPlayRow.title, PlexPlayRow.viewed_at).filter(PlexPlayRow.media_type == "movie")
    if accounts is not None:
        plays = plays.filter(PlexPlayRow.account_id.in_(accounts))
    by_key: Counter[str] = Counter()
    by_title: Counter[str] = Counter()
    last: dict[str, datetime] = {}
    for rating_key, title, viewed in plays:
        for k in (f"k:{rating_key}", f"t:{_key(title)}"):
            (by_key if k.startswith("k:") else by_title)[k] += 1
            last[k] = max(last.get(k, viewed), viewed)
    out = []
    for movie, meta, added in rows:
        rk = keys.get(meta.tmdb_id)
        k, t = f"k:{rk}", f"t:{_key(meta.title)}"
        watched = by_key[k] if rk and by_key[k] else by_title[t]
        seen = [last[x] for x in (k, t) if x in last]
        out.append(Candidate(movie, meta, added, rk, watched, max(seen) if seen else None, jellyfin.get(meta.tmdb_id)))
    return out


def watched_titles(db: Session, accounts: set[int] | None) -> set[str]:
    """The movie titles these accounts have watched on Plex, case-folded (for titles that aren't in the library)."""
    plays = db.query(PlexPlayRow.title).filter(PlexPlayRow.media_type == "movie")
    if accounts is not None:
        plays = plays.filter(PlexPlayRow.account_id.in_(accounts))
    return {_key(title) for (title,) in plays.distinct()}


def watchable(pool: list[Candidate]) -> list[Candidate]:
    """The ones on Plex or Jellyfin, once either has any; all of them while neither has (not linked yet)."""
    playable = [c for c in pool if c.rating_key or c.jellyfin_id]
    return playable or pool


def profile(c: Candidate, where: Links, today: datetime | None = None) -> dict[str, Any]:
    m = c.meta
    year = m.year or (m.in_cinemas.year if m.in_cinemas else 0)
    return {
        "id": c.movie.id,
        "tmdb_id": m.tmdb_id,
        "title": m.title,
        "year": year,
        "age": (today or datetime.now(UTC)).year - year if year else None,
        "overview": m.overview,
        "poster_path": m.poster_path,
        "backdrop_path": m.backdrop_path,
        "runtime": m.runtime,
        "genres": list(m.genres or []),
        "certification": m.certification,
        "imdb_rating": m.imdb_rating,
        "imdb_votes": m.imdb_votes,
        "plex_url": plex_service.web_url(where.machine_id, c.rating_key),
        "jellyfin_url": jellyfin_web_url(where.jellyfin, c.jellyfin_id) if where.jellyfin is not None else None,
        "watched": c.watched,
        "last_watched": c.last_watched,
        "added": c.added,
    }


def _rating(c: Candidate) -> float:
    return c.meta.imdb_rating or c.meta.tmdb_rating or 0.0


def arrivals(db: Session, since: datetime) -> tuple[dict[int, datetime], set[int]]:
    """Since `since`: when each movie last came in new (an import that wasn't an upgrade), and the movies an upgrade
    brought a better file for."""
    new: dict[int, datetime] = {}
    upgraded: set[int] = set()
    rows = db.query(HistoryRow.movie_id, HistoryRow.date, history.not_upgrade()).filter(
        HistoryRow.event_type == HistoryEventType.IMPORTED, HistoryRow.movie_id.is_not(None), HistoryRow.date >= since
    )
    for movie_id, date, fresh in rows:
        if not fresh:
            upgraded.add(movie_id)
        elif movie_id not in new or date > new[movie_id]:
            new[movie_id] = date
    return new, upgraded


def recently_added(db: Session, movies: list[Candidate], now: datetime) -> list[Candidate]:
    """Movies new to the library in the last RECENT_DAYS, newest first: by their last import that wasn't an upgrade.
    A better copy of a movie you already had isn't new, and neither is a library found on disk (a Library Import, a
    first scan): its files are dated when Mastarr found them, the day the movies were added. A file found on disk
    after its movie was added (put there by hand) is, by its date, unless an upgrade brought it in."""
    since = now - timedelta(days=RECENT_DAYS)
    new, upgraded = arrivals(db, since)
    came: list[tuple[datetime, Candidate]] = []
    for c in movies:
        at = new.get(c.movie.id)
        if at is None and c.movie.id not in upgraded and c.added - c.movie.added > FOUND_LATER:
            at = c.added
        if at is not None and at >= since:
            came.append((at, c))
    return [c for _, c in sorted(came, key=lambda pair: pair[0], reverse=True)]


def shelves(db: Session, user: User | None) -> dict[str, Any]:
    from mastarr import occasions, upgrades
    from mastarr.metadata.discover import PAD_MINUTES
    from mastarr.movies.wanted import cutoff_unmet_ids

    accounts = accounts_for(db, user)
    machine = links(db)
    everything = candidates(db, accounts)
    pool = watchable(everything)
    now = datetime.now(UTC)
    unseen = [c for c in pool if not c.watched]
    # the cards' marks, as on the Movies page: unmonitored, and below the cutoff (wanted, or the search gave up)
    below, gave_up = set(cutoff_unmet_ids(db)), upgrades.stopped(db, "movie")

    def card(c: Candidate) -> dict[str, Any]:
        cutoff = None if c.movie.id not in below else "stopped" if c.movie.id in gave_up else "wanted"
        return {**profile(c, machine, now), "monitored": c.movie.monitored, "cutoff": cutoff}

    def best(items: list[Candidate]) -> list[Candidate]:
        return sorted(items, key=lambda c: (-_rating(c), -(c.meta.imdb_votes or 0)))

    rows = [
        ("unseen_gems", "Never Seen, Highly Rated", best([c for c in unseen if _rating(c) >= HIGHLY_RATED and (c.meta.imdb_votes or 0) >= WELL_KNOWN])),
        ("short", "Short on Time", best([c for c in unseen if 0 < (c.meta.runtime or 0) <= SHORT])),
        ("recent", "Recently Added", recently_added(db, unseen, now)),
    ]
    if occasions.extras(db).letterboxd_padding:  # Settings > Extras: your unseen shorts, best known first, as on Discover
        shorts = [c for c in unseen if 0 < (c.meta.runtime or 0) < PAD_MINUTES]
        rows.append(("pad", "Pad My Letterboxd Stats", sorted(shorts, key=lambda c: (-(c.meta.imdb_votes or 0), -(c.meta.popularity or 0), c.meta.title.casefold()))))
    return {
        "movies": len(everything),
        "on_plex": sum(1 for c in everything if c.rating_key),
        "unseen": len(unseen),
        "history": db.query(PlexPlayRow.id).first() is not None,
        "shelves": [{"id": i, "title": t, "total": len(items), "movies": [card(c) for c in items[:SHELF]]} for i, t, items in rows if items],
    }


@dataclass
class Wishes:
    moods: list[str]
    minutes: int | None
    eras: list[str]
    company: str | None
    seen: str  # new | again | any
    min_rating: float | None


def _matches(c: Candidate, w: Wishes) -> tuple[float, list[str]] | None:
    """How well a movie answers the profile, with the reasons; None when it can't."""
    m = c.meta
    genres = set(m.genres or [])
    cert = (m.certification or "").upper()
    if w.seen == "new" and c.watched:
        return None
    if w.seen == "again" and not c.watched:
        return None
    if w.minutes and (not m.runtime or m.runtime > w.minutes):
        return None
    if w.min_rating and _rating(c) < w.min_rating:
        return None
    if w.company == "kids" and not (cert in KIDS or (not cert and genres & {"Family", "Animation"})):
        return None
    if w.company == "family" and cert in ADULT:
        return None
    year = m.year or (m.in_cinemas.year if m.in_cinemas else 0)
    era = next((e for e in w.eras if ERAS.get(e, (1, 0))[0] <= year <= ERAS.get(e, (1, 0))[1]), None)
    if w.eras and era is None:
        return None
    score, reasons = 0.0, []
    if w.moods:
        shared: dict[str, int] = {}
        for mood in w.moods:
            for genre, weight in MOODS.get(mood, {}).items():
                if genre in genres:
                    shared[genre] = max(shared.get(genre, 0), weight)
        if not shared:
            return None
        score += sum(shared.values())
        reasons.append(f"Into {', '.join(sorted(shared, key=lambda g: -shared[g])[:3])}")
    for genre, weight in COMPANY_BOOST.get(w.company or "", {}).items():
        if genre in genres:
            score += weight
    if era is not None:
        reasons.append(f"Straight out of {ERA_NAMES[era]}")
    if w.minutes and m.runtime:
        reasons.append(f"Done in {m.runtime // 60}h {m.runtime % 60:02d}m" if m.runtime >= 60 else f"Done in {m.runtime} minutes")
    rating = _rating(c)
    score += rating / 2
    if rating >= HIGHLY_RATED:
        reasons.append(f"IMDb {rating:.1f}")
    if not c.watched:
        reasons.append("You've never met")
    elif c.watched >= 2:
        reasons.append(f"You've been together {c.watched} times")
    return score + random.uniform(0, 1.5), reasons  # a shuffle, not security


def match(db: Session, user: User | None, wishes: Wishes) -> list[dict[str, Any]]:
    now = datetime.now(UTC)
    found = []
    for c in watchable(candidates(db, accounts_for(db, user))):
        result = _matches(c, wishes)
        if result is not None:
            found.append((result[0], c, result[1]))
    found.sort(key=lambda x: -x[0])
    top = found[0][0] if found else 1
    machine = links(db)
    return [{**profile(c, machine, now), "match": max(50, min(99, round(score / top * 99))), "reasons": reasons} for score, c, reasons in found[:MATCHES]]


ROULETTE_SLOTS = 12


def roulette(db: Session, user: User | None, genre: str | None, minutes: int | None, unwatched: bool) -> dict[str, Any]:
    """"What should I watch?": up to a dozen library movies for the wheel's slots (a genre, a runtime limit, only ones
    you haven't watched on Plex), and the one it lands on, better rated ones more likely."""
    pool = watchable(candidates(db, accounts_for(db, user)))
    genres = sorted({g for c in pool for g in (c.meta.genres or [])})
    if genre:
        pool = [c for c in pool if genre in (c.meta.genres or [])]
    if minutes:
        pool = [c for c in pool if c.meta.runtime and c.meta.runtime <= minutes]
    if unwatched:
        pool = [c for c in pool if not c.watched]
    slots = random.sample(pool, min(ROULETTE_SLOTS, len(pool)))
    machine = links(db)
    winner = random.choices(range(len(slots)), weights=[max(1.0, _rating(c)) ** 2 for c in slots])[0] if slots else None
    return {"genres": genres, "pool": len(pool), "slots": [profile(c, machine) for c in slots], "winner": winner}
