"""Achievements and milestones (Mastarr's addition; Settings > Extras > Celebrations).

Seventy-five of them, each with a tier (easy, medium, hard, legendary, impossible). Milestones mark the library's size:
titles (the first up to 100,000), episodes, terabytes and hours of film. Badges mark how it's kept and what's in it,
from easy (the first grab, following someone, a monitored collection) to very hard and niche (a film from every
decade since the 1910s, five films rated 9.0, 30 seasons of one series) and a few nobody is meant to get (a
petabyte, 100,000 episodes, every other achievement).

`evaluate()` runs after imports and on the "check_achievements" schedule; what's newly earned is stored and sent as
`achievement.unlocked` (the UI throws confetti for a milestone and shows the badge). The first evaluation of a library
that already passed some marks them quietly: listed with the date Mastarr noticed, never celebrated. So does the first
check after Mastarr starts, so an update that adds achievements the library has long passed doesn't announce them all
at once.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any, Literal

from sqlalchemy import case, func, or_
from sqlalchemy.orm import Query, Session

from mastarr import memo, settings
from mastarr.db import session_scope, utcnow
from mastarr.models import (
    AchievementRow,
    BlocklistRow,
    EpisodeFileRow,
    EpisodeRow,
    HistoryEventType,
    HistoryRow,
    MonitoredPersonRow,
    MovieCollectionRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    PlexStreamRow,
    SeriesMetadataRow,
    SeriesRow,
    SubtitleFileRow,
)
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.models.serverstats import PlexPlayRow
from mastarr.realtime import broker
from mastarr.settings.sections import ExtrasSettings

log = logging.getLogger(__name__)

TASK = "check_achievements"
TB = 1000**4
Kind = Literal["milestone", "badge"]
Tier = Literal["easy", "medium", "hard", "legendary", "impossible"]
TIERS: tuple[Tier, ...] = ("easy", "medium", "hard", "legendary", "impossible")


@dataclass(frozen=True)
class Achievement:
    key: str
    kind: Kind
    name: str
    description: str
    icon: str  # a lucide icon name for the UI
    goal: int = 1
    unit: str = ""  # how the progress reads: "", "TB"
    progress: Callable[[Session], float] | None = None  # how far along; None: earned in the UI
    tier: Tier = "medium"


# -- what counts -----------------------------------------------------------------------------------------------------

_SHARED = "achievements.shared"


def _shared(db: Session, key: str, read: Callable[[], Any]) -> Any:
    """What several achievements read (every film's keywords, the import history), read once for a whole listing or
    evaluation (`_pass`) instead of once per achievement."""
    memo = db.info.get(_SHARED)
    if memo is None:
        return read()
    if key not in memo:
        memo[key] = read()
    return memo[key]


class _pass:
    def __init__(self, db: Session) -> None:
        self.db = db

    def __enter__(self) -> None:
        self.db.info[_SHARED] = {}

    def __exit__(self, *_: object) -> None:
        self.db.info.pop(_SHARED, None)


def titles_on_disk(db: Session) -> float:
    movies = db.query(func.count(MovieRow.id)).filter(MovieRow.movie_file_id > 0).scalar() or 0
    series = db.query(func.count(func.distinct(EpisodeFileRow.series_id))).scalar() or 0
    return float(movies + series)


def library_tb(db: Session) -> float:
    movies = db.query(func.coalesce(func.sum(MovieFileRow.size), 0)).scalar() or 0
    episodes = db.query(func.coalesce(func.sum(EpisodeFileRow.size), 0)).scalar() or 0
    return (movies + episodes) / TB


def _ended_series(db: Session) -> list[tuple[int, int, int]]:
    """Each ended series' aired episodes (specials aside): (seasons, episodes, episodes missing a file), in one query."""

    def read() -> list[tuple[int, int, int]]:
        now = utcnow()
        return [
            (seasons, total, missing or 0)
            for seasons, total, missing in db.query(
                func.count(func.distinct(EpisodeRow.season_number)), func.count(EpisodeRow.id), func.sum(case((EpisodeRow.episode_file_id > 0, 0), else_=1))
            )
            .join(SeriesRow, SeriesRow.id == EpisodeRow.series_id)
            .join(SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id)
            .filter(SeriesMetadataRow.status == "ended", EpisodeRow.season_number > 0)
            .filter((EpisodeRow.air_date_utc.is_(None)) | (EpisodeRow.air_date_utc <= now))
            .group_by(EpisodeRow.series_id)
        ]

    return _shared(db, "ended_series", read)


def finished_series(db: Session) -> float:
    """Ended series with every episode of every season (specials aside) on disk."""
    return float(sum(1 for _, total, missing in _ended_series(db) if total and not missing))


def old_films(db: Session) -> float:
    return float(
        db.query(func.count(MovieRow.id))
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .filter(MovieRow.movie_file_id > 0, MovieMetadataRow.year > 0, MovieMetadataRow.year < 1970)
        .scalar()
        or 0
    )


def _resolution(quality: dict[str, Any] | None) -> int:
    return int(((quality or {}).get("quality") or {}).get("resolution") or 0)


def _imports(db: Session) -> list[tuple[int | None, int | None, Any, dict[str, Any]]]:
    """Every import in the history: (movie id, episode id, quality, data)."""

    def read() -> list[tuple[int | None, int | None, Any, dict[str, Any]]]:
        rows = db.query(HistoryRow.movie_id, HistoryRow.episode_id, HistoryRow.quality, HistoryRow.data).filter(HistoryRow.event_type == HistoryEventType.IMPORTED)
        return [(movie_id, episode_id, quality, data or {}) for movie_id, episode_id, quality, data in rows]

    return _shared(db, "imports", read)


def uhd_upgrades(db: Session) -> float:
    """Imports that replaced a file with a 4K one (the file before it wasn't 4K, when the history says)."""
    return float(
        sum(1 for _, _, quality, data in _imports(db) if data.get("upgrade") and _resolution(quality) >= 2160 and _resolution(data.get("previous_quality")) < 2160)
    )


# -- what's in the library (films with a file) -------------------------------------------------------------------------

# TMDB's movie genres: Genre Fluid wants a film in each
MOVIE_GENRES = frozenset(
    {"Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family", "Fantasy", "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction", "TV Movie", "Thriller", "War", "Western"}
)
FIRST_DECADE = 1910  # Time Traveller: a film from every decade from the 1910s to the 2020s
WELL_KNOWN = 1000  # IMDb votes before a rating counts (Critics' Darlings, So Bad It's Good)
SPEED_RUN = timedelta(minutes=15)


def _films(db: Session) -> Query[MovieMetadataRow]:
    return db.query(MovieMetadataRow).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieRow.movie_file_id > 0)


def _count_films(db: Session, *conditions: Any) -> float:
    return float(_films(db).filter(*conditions).with_entities(func.count(MovieRow.id)).scalar() or 0)


def grabs(db: Session) -> float:
    return float(db.query(func.count(HistoryRow.id)).filter(HistoryRow.event_type == HistoryEventType.GRABBED).scalar() or 0)


def following(db: Session) -> float:
    return float(db.query(func.count(MonitoredPersonRow.id)).scalar() or 0)


def monitored_collections(db: Session) -> float:
    return float(db.query(func.count(MovieCollectionRow.id)).filter(MovieCollectionRow.monitored.is_(True)).scalar() or 0)


def subtitles_saved(db: Session) -> float:
    return float(db.query(func.count(SubtitleFileRow.id)).scalar() or 0)


def blocklisted(db: Session) -> float:
    return float(db.query(func.count(BlocklistRow.id)).scalar() or 0)


def genres_covered(db: Session) -> float:
    seen: set[str] = set()
    for (genres,) in _films(db).with_entities(MovieMetadataRow.genres):
        seen.update(g for g in genres or [] if g in MOVIE_GENRES)
    return float(len(seen))


def countries(db: Session) -> float:
    seen: set[str] = set()
    for (codes,) in _films(db).with_entities(MovieMetadataRow.origin_countries):
        seen.update(codes or [])
    return float(len(seen))


def decades(db: Session) -> float:
    years = _films(db).filter(MovieMetadataRow.year >= FIRST_DECADE, MovieMetadataRow.year < 2030).with_entities(MovieMetadataRow.year).distinct()
    return float(len({year // 10 for (year,) in years}))


def biggest_collection(db: Session) -> float:
    """The most films of one collection on disk (Franchise Player)."""
    counts = _films(db).filter(MovieMetadataRow.collection_tmdb_id.is_not(None)).with_entities(func.count(MovieRow.id)).group_by(MovieMetadataRow.collection_tmdb_id)
    return float(max((n for (n,) in counts), default=0))


def silent_films(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.year > 0, MovieMetadataRow.year < 1930)


def epics(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.runtime >= 240)


def shorts(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.runtime > 0, MovieMetadataRow.runtime < 30)


def acclaimed(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_rating >= 8.0, MovieMetadataRow.imdb_votes >= WELL_KNOWN)


def panned(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_rating < 4.0, MovieMetadataRow.imdb_votes >= WELL_KNOWN)


def hidden_gems(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_rating >= 7.5, MovieMetadataRow.imdb_votes >= 100, MovieMetadataRow.imdb_votes < 5000)


def atmos(db: Session) -> float:
    """Movie files with Dolby Atmos (TrueHD or EAC3), as Mastarr read them or as a Radarr import brought them."""
    info = MovieFileRow.media_info
    return float(
        db.query(func.count(MovieFileRow.id))
        .filter(
            or_(
                func.json_extract(info, "$.audio_codec_id").in_(["thd+", "ec+3"]),
                func.json_extract(info, "$.audio_profile").like("%Atmos%"),
                func.json_extract(info, "$.audioCodec").like("%Atmos%"),
            )
        )
        .scalar()
        or 0
    )


def remuxes(db: Session) -> float:
    movies = db.query(func.count(MovieFileRow.id)).filter(func.json_extract(MovieFileRow.quality, "$.quality.name").like("%Remux%")).scalar() or 0
    episodes = db.query(func.count(EpisodeFileRow.id)).filter(func.json_extract(EpisodeFileRow.quality, "$.quality.name").like("%Remux%")).scalar() or 0
    return float(movies + episodes)


def longest_series(db: Session) -> float:
    """The most episodes of one series on disk (Long Runner)."""
    counts = db.query(func.count(EpisodeRow.id)).filter(EpisodeRow.episode_file_id > 0).group_by(EpisodeRow.series_id)
    return float(max((n for (n,) in counts), default=0))


def speed_runs(db: Session) -> float:
    """Movies imported from a download within 15 minutes of being added."""
    rows = (
        db.query(MovieRow.added, func.min(HistoryRow.date))
        .join(HistoryRow, HistoryRow.movie_id == MovieRow.id)
        .filter(HistoryRow.event_type == HistoryEventType.IMPORTED)
        .group_by(MovieRow.id)
    )
    return float(sum(1 for added, imported in rows if added and imported and imported - added <= SPEED_RUN))


def most_upgrades(db: Session) -> float:
    """The most upgrades one movie or episode has had (Never Satisfied)."""
    counts: dict[tuple[str, int], int] = {}
    for movie_id, episode_id, _, data in _imports(db):
        if not data.get("upgrade"):
            continue
        key = ("movie", movie_id) if movie_id else ("episode", episode_id) if episode_id else None
        if key is not None:
            counts[key] = counts.get(key, 0) + 1
    return float(max(counts.values(), default=0))


def most_streams(db: Session) -> float:
    """The most Plex streams Mastarr recorded playing at the same time (Full House)."""
    events: list[tuple[Any, int]] = []
    for started, stopped in db.query(PlexStreamRow.started, PlexStreamRow.stopped):
        if started and stopped and stopped > started:
            events += [(started, 1), (stopped, -1)]
    events.sort(key=lambda e: (e[0], e[1]))  # one stopping as another starts doesn't overlap
    now = most = 0
    for _, step in events:
        now += step
        most = max(most, now)
    return float(most)


# -- the second fifty (Mastarr 0.3) ----------------------------------------------------------------------------------

GB = 1000**3
LOSSLESS_HDR = (5, 6, 7, 8, 9)  # HdrFormat: the Dolby Vision ones (MediaInfoFormatter)


def episodes_on_disk(db: Session) -> float:
    return float(db.query(func.count(EpisodeRow.id)).filter(EpisodeRow.episode_file_id > 0).scalar() or 0)


def film_hours(db: Session) -> float:
    return float(_films(db).with_entities(func.coalesce(func.sum(MovieMetadataRow.runtime), 0)).scalar() or 0) / 60


def _film_titles(db: Session) -> list[str]:
    return _shared(db, "film_titles", lambda: [title or "" for (title,) in _films(db).with_entities(MovieMetadataRow.title)])


def _film_keywords(db: Session) -> list[set[str]]:
    return _shared(db, "film_keywords", lambda: [{k.casefold() for k in keywords or []} for (keywords,) in _films(db).with_entities(MovieMetadataRow.keywords)])


def remade(db: Session) -> float:
    """Film titles you have more than one film of (remakes, reimaginings: Déjà Vu)."""
    counts = Counter(title.strip().casefold() for title in _film_titles(db) if title.strip())
    return float(sum(1 for n in counts.values() if n > 1))


def foreign_language(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.original_language.is_not(None), MovieMetadataRow.original_language != "en")


def languages(db: Session) -> float:
    return float(_films(db).filter(MovieMetadataRow.original_language.is_not(None)).with_entities(func.count(func.distinct(MovieMetadataRow.original_language))).scalar() or 0)


def blockbusters(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_votes >= 1_000_000)


def deep_cuts(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_votes > 0, MovieMetadataRow.imdb_votes < 1000)


def masterpieces(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.imdb_rating >= 9.0, MovieMetadataRow.imdb_votes >= 25_000)


def _keyword(*words: str) -> Callable[[Session], float]:
    """Films with one of TMDB's keywords (zombie, heist, christmas...)."""
    wanted = {w.casefold() for w in words}

    def count(db: Session) -> float:
        return float(sum(1 for keywords in _film_keywords(db) if wanted & keywords))

    count.__name__ = f"keyword_{'_'.join(sorted(wanted))}".replace(" ", "_")
    return count


superhero_films = _keyword("superhero")


def ghibli(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.studio.ilike("%ghibli%"))


def before_1910(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.year > 0, MovieMetadataRow.year < 1910)


def five_hours(db: Session) -> float:
    return _count_films(db, MovieMetadataRow.runtime >= 300)


def series_count(db: Session) -> float:
    return float(db.query(func.count(SeriesRow.id)).scalar() or 0)


def networks(db: Session) -> float:
    return float(
        db.query(func.count(func.distinct(SeriesMetadataRow.network)))
        .join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        .filter(SeriesMetadataRow.network.is_not(None), SeriesMetadataRow.network != "")
        .scalar()
        or 0
    )


def cancelled_too_soon(db: Session) -> float:
    """Ended series that ran a single season, every episode of it on disk."""
    return float(sum(1 for seasons, total, missing in _ended_series(db) if seasons == 1 and total and not missing))


def long_running(db: Session) -> float:
    """Series still on the air that started 30 or more years ago."""
    today = date.today()
    cutoff = today.replace(year=today.year - 30)
    return float(
        db.query(func.count(SeriesRow.id))
        .join(SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id)
        .filter(SeriesMetadataRow.status != "ended", SeriesMetadataRow.first_aired.is_not(None), SeriesMetadataRow.first_aired <= cutoff)
        .scalar()
        or 0
    )


def most_seasons(db: Session) -> float:
    """The most seasons of one series with something of each on disk."""
    counts = db.query(func.count(func.distinct(EpisodeRow.season_number))).filter(EpisodeRow.episode_file_id > 0, EpisodeRow.season_number > 0).group_by(EpisodeRow.series_id)
    return float(max((n for (n,) in counts), default=0))


def dolby_vision(db: Session) -> float:
    return float(db.query(func.count(MovieFileRow.id)).filter(func.json_extract(MovieFileRow.media_info, "$.video_hdr_format").in_(LOSSLESS_HDR)).scalar() or 0)


def biggest_file_gb(db: Session) -> float:
    movies = db.query(func.max(MovieFileRow.size)).scalar() or 0
    episodes = db.query(func.max(EpisodeFileRow.size)).scalar() or 0
    return max(movies, episodes) / GB


def deleted_files(db: Session) -> float:
    return float(
        db.query(func.count(HistoryRow.id))
        .filter(HistoryRow.event_type == HistoryEventType.DELETED, or_(HistoryRow.movie_id.is_not(None), HistoryRow.episode_id.is_not(None)))
        .scalar()
        or 0
    )


def fresh_imports(db: Session) -> float:
    """Movies imported from a download within a day of their digital release."""
    rows = (
        db.query(MovieMetadataRow.digital_release, func.min(HistoryRow.date))
        .join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
        .join(HistoryRow, HistoryRow.movie_id == MovieRow.id)
        .filter(HistoryRow.event_type == HistoryEventType.IMPORTED, MovieMetadataRow.digital_release.is_not(None))
        .group_by(MovieRow.id)
    )
    return float(sum(1 for released, imported in rows if released and imported and 0 <= (imported.date() - released).days <= 1))


def requests_fulfilled(db: Session) -> float:
    return float(db.query(func.count(MediaRequestRow.id)).filter(MediaRequestRow.status == MediaRequestStatus.COMPLETED).scalar() or 0)


def movie_plays(db: Session) -> float:
    return float(db.query(func.count(PlexPlayRow.id)).filter(PlexPlayRow.media_type == "movie").scalar() or 0)


def most_rewatched(db: Session) -> float:
    counts = db.query(func.count(PlexPlayRow.id)).filter(PlexPlayRow.media_type == "movie").group_by(PlexPlayRow.title)
    return float(max((n for (n,) in counts), default=0))


def hours_watched(db: Session) -> float:
    return float(db.query(func.coalesce(func.sum(PlexPlayRow.duration), 0)).scalar() or 0) / 3_600_000


META = frozenset({"achievement_hunter", "overachiever", "platinum"})
_KEYS: set[str] = set()  # every achievement there is (filled in below)


def earned_achievements(db: Session) -> float:
    """Achievements earned, the meta ones aside."""
    return float(db.query(func.count(AchievementRow.key)).filter(AchievementRow.key.in_(_KEYS), AchievementRow.key.notin_(META)).scalar() or 0)


ACHIEVEMENTS: tuple[Achievement, ...] = (
    Achievement("opening_night", "milestone", "Opening Night", "The first title in the library", "Ticket", 1, progress=titles_on_disk, tier="easy"),
    Achievement("library_100", "milestone", "The First Hundred", "100 titles in the library", "Clapperboard", 100, progress=titles_on_disk, tier="easy"),
    Achievement("library_1000", "milestone", "A Thousand Titles", "1,000 titles in the library", "Library", 1000, progress=titles_on_disk, tier="medium"),
    Achievement("library_10000", "milestone", "Ten Thousand Titles", "10,000 titles in the library", "Landmark", 10000, progress=titles_on_disk, tier="hard"),
    Achievement("library_25000", "milestone", "Library of Alexandria", "25,000 titles in the library", "LibraryBig", 25000, progress=titles_on_disk, tier="legendary"),
    Achievement("size_1tb", "milestone", "A Terabyte", "1 TB of movies and series", "HardDrive", 1, "TB", library_tb, tier="easy"),
    Achievement("size_10tb", "milestone", "Ten Terabytes", "10 TB of movies and series", "Server", 10, "TB", library_tb, tier="medium"),
    Achievement("size_100tb", "milestone", "A Hundred Terabytes", "100 TB of movies and series", "Database", 100, "TB", library_tb, tier="hard"),
    Achievement("size_1pb", "milestone", "A Petabyte", "1,000 TB of movies and series", "Rocket", 1000, "TB", library_tb, tier="impossible"),
    Achievement("library_500", "milestone", "Five Hundred Club", "500 titles in the library", "PartyPopper", 500, progress=titles_on_disk, tier="medium"),
    Achievement("library_5000", "milestone", "The 5,000 Fingers", "5,000 titles in the library", "Hand", 5000, progress=titles_on_disk, tier="hard"),
    Achievement("library_100000", "milestone", "Library of Babel", "100,000 titles in the library", "Building2", 100000, progress=titles_on_disk, tier="impossible"),
    Achievement("episodes_1000", "milestone", "Couch Potato", "1,000 episodes on disk", "Sofa", 1000, progress=episodes_on_disk, tier="easy"),
    Achievement("episodes_10000", "milestone", "Square Eyes", "10,000 episodes on disk", "Tv", 10000, progress=episodes_on_disk, tier="hard"),
    Achievement("episodes_100000", "milestone", "Heat Death of the Universe", "100,000 episodes on disk", "Orbit", 100000, progress=episodes_on_disk, tier="impossible"),
    Achievement("film_week", "milestone", "A Week of Movies", "168 hours of film on disk: a week without sleep", "CalendarDays", 168, "h", film_hours, tier="easy"),
    Achievement("film_mastery", "milestone", "Ten Thousand Hours", "10,000 hours of film on disk (that's mastery, apparently)", "GraduationCap", 10000, "h", film_hours, tier="legendary"),
    # badges, easiest first
    Achievement("first_grab", "badge", "First Grab", "Your first release sent to the download client", "Download", 1, progress=grabs, tier="easy"),
    Achievement("fan_club", "badge", "Fan Club", "Follow a person or a studio", "UserPlus", 1, progress=following, tier="easy"),
    Achievement("box_set", "badge", "Box Set", "Monitor a collection", "Boxes", 1, progress=monitored_collections, tier="easy"),
    Achievement("speed_run", "badge", "Speed Run", "A movie downloaded and imported within 15 minutes of adding it", "Zap", 1, progress=speed_runs, tier="medium"),
    Achievement("read_along", "badge", "Read Along", "100 subtitle files saved", "Captions", 100, progress=subtitles_saved, tier="medium"),
    Achievement("genre_fluid", "badge", "Genre Fluid", "A film in every one of TMDB's 19 genres", "Shapes", len(MOVIE_GENRES), progress=genres_covered, tier="medium"),
    Achievement("completionist", "badge", "Completionist", "Every episode of a finished series, on disk", "ListChecks", 1, progress=finished_series, tier="easy"),
    Achievement("intermission", "badge", "Intermission Required", "A film four hours long or more", "Hourglass", 1, progress=epics, tier="medium"),
    Achievement("short_stack", "badge", "Short Stack", "25 films under 30 minutes", "Timer", 25, progress=shorts, tier="medium"),
    Achievement("critics_darlings", "badge", "Critics' Darlings", "100 films rated 8.0 or more on IMDb", "Star", 100, progress=acclaimed, tier="medium"),
    Achievement("bouncer", "badge", "Bouncer", "100 releases on the blocklist", "ShieldX", 100, progress=blocklisted, tier="medium"),
    Achievement("cinephile", "badge", "Cinephile", "100 films from before 1970", "Film", 100, progress=old_films, tier="hard"),
    Achievement("franchise_player", "badge", "Franchise Player", "10 films from one collection", "Layers", 10, progress=biggest_collection, tier="hard"),
    Achievement("so_bad", "badge", "So Bad It's Good", "25 films rated under 4.0 on IMDb", "ThumbsDown", 25, progress=panned, tier="medium"),
    Achievement("hidden_gems", "badge", "Hidden Gems", "25 films rated 7.5 or more that fewer than 5,000 people rated on IMDb", "Gem", 25, progress=hidden_gems, tier="hard"),
    Achievement("archivist", "badge", "Archivist", "A 10 TB library", "Archive", 10, "TB", library_tb, tier="medium"),
    Achievement("around_the_world", "badge", "Around the World", "Films from 50 countries", "Globe", 50, progress=countries, tier="hard"),
    Achievement("head_in_the_clouds", "badge", "Head in the Clouds", "50 movies with Dolby Atmos", "AudioLines", 50, progress=atmos, tier="medium"),
    Achievement("glow_up", "badge", "Glow Up", "100 titles upgraded to 4K", "Sparkles", 100, progress=uhd_upgrades, tier="hard"),
    Achievement("remux_royalty", "badge", "Remux Royalty", "100 remux files", "Crown", 100, progress=remuxes, tier="medium"),
    Achievement("full_house", "badge", "Full House", "Five streams on Plex at once", "Users", 5, progress=most_streams, tier="hard"),
    Achievement("time_traveller", "badge", "Time Traveler", "A film from every decade since the 1910s", "History", 12, progress=decades, tier="legendary"),
    Achievement("silent_treatment", "badge", "Silent Treatment", "10 films from before 1930", "VolumeX", 10, progress=silent_films, tier="hard"),
    Achievement("long_runner", "badge", "Long Runner", "500 episodes of one series", "Infinity", 500, progress=longest_series, tier="legendary"),
    Achievement("never_satisfied", "badge", "Never Satisfied", "One movie or episode upgraded five times", "TrendingUp", 5, progress=most_upgrades, tier="hard"),
    # what's in it
    Achievement("trilogy", "badge", "It's a Trilogy Now", "3 films from one collection", "Triangle", 3, progress=biggest_collection, tier="easy"),
    Achievement("deja_vu", "badge", "Déjà Vu", "10 titles you have in more than one version (remakes count)", "Copy", 10, progress=remade, tier="medium"),
    Achievement("lost_in_translation", "badge", "Lost in Translation", "100 films not originally in English", "Languages", 100, progress=foreign_language, tier="medium"),
    Achievement("deep_cut", "badge", "Deep Cut", "25 films that fewer than 1,000 people rated on IMDb", "Shovel", 25, progress=deep_cuts, tier="medium"),
    Achievement("spirited_away", "badge", "Spirited Away", "10 Studio Ghibli films", "Wind", 10, progress=ghibli, tier="medium"),
    Achievement("polyglot", "badge", "Polyglot", "Films in 25 original languages", "MessagesSquare", 25, progress=languages, tier="hard"),
    Achievement("crowd_pleaser", "badge", "Crowd Pleaser", "25 films with a million or more IMDb votes", "Popcorn", 25, progress=blockbusters, tier="hard"),
    Achievement("cape_fatigue", "badge", "Cape Fatigue", "50 superhero films", "Shield", 50, progress=superhero_films, tier="hard"),
    Achievement("prehistoric", "badge", "Prehistoric", "A film from before 1910", "Scroll", 1, progress=before_1910, tier="hard"),
    Achievement("bladder_of_steel", "badge", "Bladder of Steel", "A film five hours long or more", "GlassWater", 1, progress=five_hours, tier="hard"),
    Achievement("licence_to_hoard", "badge", "License to Hoard", "20 films from one collection", "Target", 20, progress=biggest_collection, tier="hard"),
    Achievement("pantheon", "badge", "The Pantheon", "5 films rated 9.0 or more on IMDb (25,000+ votes)", "Award", 5, progress=masterpieces, tier="legendary"),
    Achievement("hall_of_shame", "badge", "Hall of Shame", "100 films rated under 4.0 on IMDb", "Trash2", 100, progress=panned, tier="legendary"),
    # series
    Achievement("channel_surfer", "badge", "Channel Surfer", "50 series in the library", "RadioTower", 50, progress=series_count, tier="easy"),
    Achievement("network_exec", "badge", "Network Executive", "Series from 25 networks", "Building2", 25, progress=networks, tier="medium"),
    Achievement("cancelled_too_soon", "badge", "Canceled Too Soon", "10 ended series that only got one season, every episode on disk", "Frown", 10, progress=cancelled_too_soon, tier="medium"),
    Achievement("completionist_supreme", "badge", "Completionist Supreme", "25 finished series with every episode on disk", "BadgeCheck", 25, progress=finished_series, tier="hard"),
    Achievement("still_going", "badge", "Still Going", "A series still on the air that started 30 or more years ago", "Clock", 1, progress=long_running, tier="hard"),
    Achievement("season_30", "badge", "Season 30", "30 seasons of one series on disk", "Donut", 30, progress=most_seasons, tier="legendary"),
    # the files
    Achievement("dolby_vision", "badge", "Dolby Vision Quest", "25 Dolby Vision movies", "Eye", 25, progress=dolby_vision, tier="medium"),
    Achievement("absolute_unit", "badge", "Absolute Unit", "A single file of 100 GB or more", "Weight", 100, "GB", biggest_file_gb, tier="hard"),
    # what Mastarr has done
    Achievement("download_fiend", "badge", "Download Fiend", "1,000 grabs", "CloudDownload", 1000, progress=grabs, tier="medium"),
    Achievement("spark_joy", "badge", "Does It Spark Joy?", "100 files deleted", "Recycle", 100, progress=deleted_files, tier="medium"),
    Achievement("fresh_off_the_press", "badge", "Fresh off the Press", "10 movies imported within a day of their digital release", "Newspaper", 10, progress=fresh_imports, tier="hard"),
    Achievement("bandwidth_bandit", "badge", "Bandwidth Bandit", "10,000 grabs", "Gauge", 10000, progress=grabs, tier="legendary"),
    # requests and Plex
    Achievement("wish_granted", "badge", "Wish Granted", "10 requests made available", "Wand", 10, progress=requests_fulfilled, tier="easy"),
    Achievement("movie_night", "badge", "Movie Night", "100 movies played on Plex", "Clapperboard", 100, progress=movie_plays, tier="easy"),
    Achievement("comfort_movie", "badge", "Comfort Movie", "One movie played 10 times", "Heart", 10, progress=most_rewatched, tier="medium"),
    Achievement("phenomenal_cosmic_power", "badge", "Phenomenal Cosmic Power", "100 requests made available", "Lamp", 100, progress=requests_fulfilled, tier="hard"),
    Achievement("year_on_the_couch", "badge", "A Year on the Couch", "8,760 hours watched on Plex", "CalendarCheck", 8760, "h", hours_watched, tier="legendary"),
    # achievements
    Achievement("achievement_hunter", "badge", "Achievement Hunter", "25 achievements earned", "Trophy", 25, progress=earned_achievements, tier="medium"),
    Achievement("overachiever", "badge", "Overachiever", "50 achievements earned", "Medal", 50, progress=earned_achievements, tier="hard"),
)
# Platinum: every other achievement (the meta ones too, so it's checked last)
ACHIEVEMENTS = (
    *ACHIEVEMENTS,
    Achievement("platinum", "badge", "Platinum Trophy", "Every other achievement. Every single one", "Diamond", len(ACHIEVEMENTS), progress=lambda db: float(db.query(func.count(AchievementRow.key)).filter(AchievementRow.key.in_(_KEYS), AchievementRow.key != "platinum").scalar() or 0), tier="impossible"),
)
BY_KEY = {a.key: a for a in ACHIEVEMENTS}
_KEYS.update(BY_KEY)


# -- earning them ----------------------------------------------------------------------------------------------------


def enabled(db: Session) -> bool:
    return settings.get(db, ExtrasSettings).celebrations


def _payload(a: Achievement, row: AchievementRow | None, progress: float | None) -> dict[str, Any]:
    return {
        "key": a.key,
        "kind": a.kind,
        "name": a.name,
        "description": a.description,
        "icon": a.icon,
        "tier": a.tier,
        "goal": a.goal,
        "unit": a.unit,
        "progress": None if progress is None else round(min(progress, a.goal * 10), 2),
        "unlocked_at": row.unlocked_at.isoformat() if row is not None else None,
        "quiet": bool(row.quiet) if row is not None else False,
    }


def listing(db: Session) -> list[dict[str, Any]]:
    rows = {r.key: r for r in db.query(AchievementRow)}
    cache: dict[Callable[[Session], float], float] = {}
    out = []
    with _pass(db):
        for a in ACHIEVEMENTS:
            value = None
            if a.progress is not None:
                if a.progress not in cache:
                    cache[a.progress] = a.progress(db)
                value = cache[a.progress]
            out.append(_payload(a, rows.get(a.key), value))
    return out


_lock = threading.Lock()


def evaluate(db: Session, celebrate: bool = True) -> list[dict[str, Any]]:
    """Store what's newly earned and announce it. The first run on a library that already passed some milestones marks
    them quietly. Returns what was announced."""
    with _lock, _pass(db):
        rows = {r.key: r for r in db.query(AchievementRow)}
        first_run = not rows
        cache: dict[Callable[[Session], float], float] = {}
        announced = []
        for a in ACHIEVEMENTS:
            if a.progress is None or a.key in rows:
                continue
            if a.progress not in cache:
                cache[a.progress] = a.progress(db)
            if cache[a.progress] < a.goal:
                continue
            quiet = first_run or not celebrate
            row = AchievementRow(key=a.key, unlocked_at=utcnow(), quiet=quiet)
            db.add(row)
            db.flush()
            if not quiet:
                payload = _payload(a, row, cache[a.progress])
                announced.append(payload)
                broker.publish("achievement.unlocked", payload, audience="admin")
                log.info("Achievement unlocked: %s", a.name)
        return announced


_pending = threading.Event()


def soon() -> None:
    """After an import: look again in a little while (many imports in a row count once)."""
    _pending.set()


_checked = False  # since Mastarr started


async def _task() -> None:
    import asyncio

    global _checked
    celebrate, _checked = _checked, True

    def run() -> None:
        with session_scope() as db:
            if enabled(db):
                evaluate(db, celebrate=celebrate)
        memo.forget("achievements")  # what's earned may have changed; the next listing reads it

    await asyncio.to_thread(run)


async def _after_imports() -> None:
    if _pending.is_set():
        _pending.clear()
        await _task()


def register() -> None:
    from datetime import timedelta

    from mastarr.scheduler import scheduler

    scheduler.register(TASK, "Check achievements", timedelta(hours=1), _task, persist=False, run_on_start=True, live=False)
    scheduler.register("achievements_after_imports", "Celebrate new milestones", timedelta(seconds=30), _after_imports, persist=False, live=False)
