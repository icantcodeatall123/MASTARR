"""Discover: TMDB rows (blockbusters, popular, upcoming, genres, studios, networks) with availability on every card.

Ported from Seerr server/routes/discover.ts (/discover/movies, /tv, /movies/upcoming, /tv/upcoming, /trending, genre,
studio and network discovery; upcoming means a release or first air date from today, sorted by popularity) and
Media.getRelatedMedia (each result's media status). Studio and network lists are Seerr's StudioSlider and NetworkSlider.
Cards also carry the IMDb rating and certification (spec), from the stored metadata, fetching details for the titles
Mastarr hasn't seen yet. Blockbusters (Mastarr's addition) are movies out to download in the last few months with great
reviews, the library's among them (the owner's rule: the marquee never bills what can't be had). On some days (`mastarr.occasions`)
the Blockbusters marquee bills something else: horror in Halloween week, the Star Wars saga on May the 4th. On this day
(Mastarr's addition) is movies first released on today's date: the library's first, then well-known ones you don't have.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from mastarr import occasions
from mastarr.indexers.base import db_call
from mastarr.metadata import collections, lookup, mapping, service
from mastarr.metadata.tmdb import Tmdb, TmdbError
from mastarr.models import EpisodeFileRow, EpisodeRow, MovieMetadataRow, MovieRow, SeriesMetadataRow, SeriesRow
from mastarr.models.media import MediaRow, MediaStatus
from mastarr.models.request import MediaRequestRow, MediaRequestStatus
from mastarr.occasions import Occasion

log = logging.getLogger(__name__)

DETAIL_CONCURRENCY = 8

# Blockbusters: out on digital or disc in the metadata region within this many days, and great reviews: a TMDB rating
# of at least this from at least this many votes
NEW_TO_DOWNLOAD_DAYS = 120
# Airing Now (Mastarr's): scripted series and miniseries (TMDB types 4 and 2) that began within the last few years and
# have an episode out within this many days either side of today, the popular ones first; soaps (a genre) left out,
# they air every day, and anything with fewer votes than this. Long-runners (SNL, NCIS) are Popular Series' anyway.
AIRING_DAYS = 7
AIRING_NEW_YEARS = 5
AIRING_TYPES = "2|4"
AIRING_LEFT_OUT = "10766"
AIRING_VOTES = 50
BLOCKBUSTER_RATING = 7.0
BLOCKBUSTER_VOTES = 50
# An occasion's genre (horror in Halloween week): well reviewed by many, new or old
OCCASION_RATING = 7.0
OCCASION_VOTES = 1000
ON_THIS_DAY = 20  # well-known movies you don't have in the On This Day row
ON_THIS_DAY_YEARS = 60  # TMDB is asked for each of these years back (one discover call a year, kept for the day)
ON_THIS_DAY_VOTES = 300  # well known: at least this many TMDB votes
_released_on_cache: dict[str, list[dict[str, Any]]] = {}
PAD_MINUTES = 30  # Letterboxd counts a short as a film like any other: under this many minutes pads the count fast
PAD_ROW = 30  # well-known shorts you don't have in the row
PAD_VOTES = 100  # well known: at least this many TMDB votes
PAD_PAGES = 4  # TMDB pages of shorts asked for (20 a page), kept for the day
PAD_ALL_PAGES = 10  # and for its See all page
# A studio's or network's titles, best rated first: TMDB can't sort by IMDb rating, so it's asked for its own best
# rated (with enough votes that a handful of 10s don't lead) and each page is put in IMDb order
RATED_VOTES = {"movie": 150, "tv": 40}
# Popular Movies and Popular Series: TMDB's most popular, the well reviewed only (a rating of at least this from at least
# this many votes), and a row filled from a few of TMDB's pages, since what you have is left out
POPULAR_FLOOR = {"movie": (6.8, 400), "tv": (7.2, 150)}
POPULAR_FILL = 14  # cards a page of the row aims for
POPULAR_PAGES = 4  # TMDB pages one page of the row reads at most
_shorts_cache: dict[str, list[dict[str, Any]]] = {}

# Seerr src/components/Discover/{StudioSlider,NetworkSlider}: TMDB company and network ids with their logos
# Each tile: TMDB id, name, its logo in color for light tiles, then for dark tiles another of TMDB's versions of it
# (None: the same one) and whether its black parts are turned white there (`lift`: the brand's own reversed logo, for
# the ones TMDB only has in black)
Logo = tuple[int, str, str, str | None, bool]
STUDIOS: list[Logo] = [
    (2, "Disney", "/wdrCwmRnLFJhEoH8GSfymY85KHT.png", None, True),
    (127928, "20th Century Studios", "/h0rjX5vjW5r8yEnUBStFarjcLT4.png", None, True),
    (34, "Sony Pictures", "/GagSvqWlyPdkFHMfQ3pNq6ix9P.png", "/hsBYRoQTSZl24EI5gALGun6KTQB.png", True),
    (174, "Warner Bros. Pictures", "/zhD3hhtKB5qyv7ZeL4uLpNxgMVU.png", None, False),
    (33, "Universal", "/8lvHyhjr8oUKOOy2dKXoALWKdp0.png", None, False),
    (4, "Paramount", "/lH1dIv66K2BLgyDa3I3Pj6Q2Lre.png", None, False),
    (3, "Pixar", "/1TjvGVDMYsj6JBxOAkUHpPEwLf7.png", None, True),
    (521, "Dreamworks", "/kP7t6RwGz2AvvTkvnI1uteEwHet.png", "/yNB1t0WSnJhy9aRdhNEMCIJXQBP.png", False),
    (420, "Marvel Studios", "/hUzeosd33nzE5MCNsZxCGEKTXaQ.png", None, True),
    (9993, "DC", "/zC29tHZxkdeiVR1IXbrQJJQSuUQ.png", None, False),
    (41077, "A24", "/1ZXsGaFPgrgS6ZZGS37AqD5uU12.png", "/4RtX0UFtKeaEoTggOEQVaFi0dZY.png", False),
]
NETWORKS: list[Logo] = [
    (213, "Netflix", "/wwemzKWzjKYJFfCeiB57q3r4Bcm.png", None, False),
    (2739, "Disney+", "/gJ8VX6JSu3ciXHuC2dDGAo2lvwM.png", "/PQxvkeK8cTtD7vjataBsNpjbJ5.png", False),
    (1024, "Prime Video", "/w7HfLNm9CWwRmAMU58udl2L7We7.png", None, False),
    (2552, "Apple TV+", "/4KAy34EHvRM25Ih8wb82AuGU7zJ.png", None, True),
    (453, "Hulu", "/pqUTCleNUiTLAVlelGxUgWn1ELh.png", None, False),
    (49, "HBO", "/tuomPhY2UtuPTqqFnKMVHvSb724.png", None, True),
    (4353, "Discovery+", "/1D1bS3Dyw4ScYnFWTlBOvJXC3nb.png", "/bFC5XsARrCaYV9gNPwpqMEydBJ5.png", False),
    (2, "ABC", "/ndAvF4JLsliGreX87jAc9GdjmJY.png", "/2ZIBLeqgDCSenWLhdrFRCWjbGEQ.png", False),
    (19, "FOX", "/1DSpHrWyOORkL9N2QHX7Adt31mQ.png", None, True),
    (359, "Cinemax", "/6mSHSquNpfLgDdv6VnOOvC5Uz2h.png", None, False),
    (174, "AMC", "/pmvRmATOCaDykE6JrVoeYxlFHw3.png", None, True),
    (67, "Showtime", "/Allse9kbjiP6ExaQrnSpIhkurEi.png", None, False),
    (318, "Starz", "/GMDGZk9iDG4WDijY3VgUgJeyus.png", "/qx3Y9LCaK4mq1ykFuDIfjshlo3U.png", False),
    (71, "The CW", "/ge9hzeaU7nMtQ4PjkFlc68dGAJ9.png", None, False),
    (6, "NBC", "/o3OedEP0f9mfZr33jz2BfXOUK5.png", None, True),
    (16, "CBS", "/nm8d7P7MJNiBLdgIzUK0gkuEA4r.png", None, True),
    (4330, "Paramount+", "/fi83B1oztoS47xxcemFdPMhIzK.png", None, False),
    (4, "BBC One", "/qTj9SiOJITGUm240kM6e0ZFSJGz.png", None, False),
    (56, "Cartoon Network", "/c5OC6oVCg6QP4eqzW6XIq17CQjI.png", None, True),
    (80, "Adult Swim", "/9AKyspxVzywuaMuZ1Bvilu8sXly.png", None, True),
    (13, "Nickelodeon", "/ikZXxg6GnwpzqiZbRPhJGaZapqB.png", None, False),
    (3353, "Peacock", "/7Y2AtOyMUWCIopISOWv1XwTCJmw.png", None, False),
]

ROWS = [
    {"id": "blockbusters", "title": "Blockbusters", "subtitle": "New to download, with great reviews", "in_cinemas": False},
    {"id": "movies", "title": "Popular Movies"},
    {"id": "movie-genres", "title": "Movie Genres", "tiles": "genre", "media_type": "movie"},
    {"id": "movies-upcoming", "title": "Upcoming Movies"},
    {"id": "studios", "title": "Studios", "tiles": "studio", "media_type": "movie"},
    {"id": "tv", "title": "Popular Series"},
    {"id": "tv-airing", "title": "Airing Now"},
    {"id": "tv-genres", "title": "Series Genres", "tiles": "genre", "media_type": "tv"},
    {"id": "tv-upcoming", "title": "Upcoming Series"},
    {"id": "networks", "title": "Networks", "tiles": "network", "media_type": "tv"},
]


def _today() -> str:
    return datetime.now(UTC).date().isoformat()


def rows(db: Session) -> list[dict[str, Any]]:
    """The rows, with the Blockbusters row renamed for an occasion that bills something else (not only in cinemas, so
    it stays while "Available to download now" is on)."""
    occasion = occasions.current(db)
    if occasion is None or not occasion.bills:
        return ROWS
    billed = {"title": occasion.title or "Blockbusters", "subtitle": occasion.subtitle, "in_cinemas": False, "occasion": occasion.id}
    return [{**r, **billed} if r["id"] == "blockbusters" else r for r in ROWS]


async def _collection_page(tmdb: Tmdb, collection_id: int) -> dict[str, Any]:
    """A collection's movies as one page of TMDB results."""
    value = await collections.summary(tmdb, collection_id)
    parts = (value or {}).get("parts") or []
    results = [{"id": p["tmdb_id"], "title": p["title"], "release_date": p["release_date"], "poster_path": p["poster_path"], "overview": p["overview"]} for p in parts]
    return {"page": 1, "total_pages": 1, "total_results": len(results), "results": results}


async def tmdb_page(kind: str, page: int = 1, item_id: int | None = None, occasion: Occasion | None = None) -> tuple[dict[str, Any], str | None]:
    """One TMDB page for a row; returns (page, media type when the whole row is one type). `occasion`: what the
    Blockbusters marquee bills today instead of what's in cinemas."""
    tmdb = await service.client()
    if kind == "trending":
        return await tmdb.trending("all", "day", page), None
    if kind == "blockbusters" and occasion is not None and occasion.genre is not None:
        filters = {"with_genres": str(occasion.genre), "vote_average.gte": OCCASION_RATING, "vote_count.gte": OCCASION_VOTES, "sort_by": "popularity.desc"}
        return await tmdb.discover("movie", page, **filters), "movie"
    if kind == "blockbusters" and occasion is not None and occasion.collection is not None:
        return await _collection_page(tmdb, occasion.collection), "movie"
    if kind == "blockbusters":
        today = datetime.now(UTC).date()
        filters = {
            "with_release_type": "4|5",  # digital or physical, in the region (Tmdb.discover adds it)
            "release_date.gte": (today - timedelta(days=NEW_TO_DOWNLOAD_DAYS)).isoformat(),
            "release_date.lte": today.isoformat(),
            "vote_average.gte": BLOCKBUSTER_RATING,
            "vote_count.gte": BLOCKBUSTER_VOTES,
            "sort_by": "popularity.desc",
        }
        return await tmdb.discover("movie", page, **filters), "movie"
    if kind in ("movies", "tv"):
        media_type = "movie" if kind == "movies" else "tv"
        rating, votes = POPULAR_FLOOR[media_type]
        return await tmdb.discover(media_type, page, sort_by="popularity.desc", **{"vote_average.gte": rating, "vote_count.gte": votes}), media_type
    if kind == "tv-airing":
        today = datetime.now(UTC).date()
        filters = {
            "air_date.gte": (today - timedelta(days=AIRING_DAYS)).isoformat(),
            "air_date.lte": (today + timedelta(days=AIRING_DAYS)).isoformat(),
            "first_air_date.gte": today.replace(year=today.year - AIRING_NEW_YEARS, day=1).isoformat(),
            "with_type": AIRING_TYPES,
            "without_genres": AIRING_LEFT_OUT,
            "vote_count.gte": AIRING_VOTES,
            "sort_by": "popularity.desc",
        }
        return await tmdb.discover("tv", page, **filters), "tv"
    if kind == "movies-upcoming":
        return await tmdb.discover("movie", page, **{"primary_release_date.gte": _today(), "sort_by": "popularity.desc"}), "movie"
    if kind == "tv-upcoming":
        return await tmdb.discover("tv", page, **{"first_air_date.gte": _today(), "sort_by": "popularity.desc"}), "tv"
    if kind == "movie-genre" and item_id:
        return await tmdb.discover("movie", page, with_genres=str(item_id), sort_by="popularity.desc"), "movie"
    if kind == "tv-genre" and item_id:
        return await tmdb.discover("tv", page, with_genres=str(item_id), sort_by="popularity.desc"), "tv"
    if kind == "studio" and item_id:
        return await tmdb.discover("movie", page, with_companies=str(item_id), sort_by="vote_average.desc", **{"vote_count.gte": RATED_VOTES["movie"]}), "movie"
    if kind == "network" and item_id:
        return await tmdb.discover("tv", page, with_networks=str(item_id), sort_by="vote_average.desc", **{"vote_count.gte": RATED_VOTES["tv"]}), "tv"
    raise KeyError(kind)


def availability(media: MediaRow | None, pending_request: bool) -> str | None:
    """The card badge: available, partially available, processing, or requested (pending approval)."""
    if media is None:
        return None
    if media.status == MediaStatus.AVAILABLE:
        return "available"
    if media.status == MediaStatus.PARTIALLY_AVAILABLE:
        return "partially_available"
    if media.status == MediaStatus.PROCESSING:
        return "processing"
    if media.status == MediaStatus.PENDING or pending_request:
        return "requested"
    if media.status == MediaStatus.BLOCKLISTED:
        return "blocklisted"
    return None


def library_ids(db: Session, media_type: str, tmdb_ids: list[int]) -> dict[int, int]:
    """The ones in the movie or series library: TMDB id -> library id."""
    if media_type == "movie":
        query = db.query(MovieMetadataRow.tmdb_id, MovieRow.id).join(MovieRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id.in_(tmdb_ids))
    else:
        query = db.query(SeriesMetadataRow.tmdb_id, SeriesRow.id).join(SeriesRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(SeriesMetadataRow.tmdb_id.in_(tmdb_ids))
    return dict(query.all())


def _downloading() -> tuple[set[int], set[int]]:
    """The movies and series with a download in the queue now (tracked, not imported, failed or ignored)."""
    from mastarr.downloadclients.tracking import TrackedDownloadState, tracked_downloads

    finished = (TrackedDownloadState.Imported, TrackedDownloadState.Failed, TrackedDownloadState.Ignored)
    movies: set[int] = set()
    series: set[int] = set()
    for t in tracked_downloads.all():
        if not t.is_trackable or t.state in finished:
            continue
        if t.remote_movie is not None and t.remote_movie.movie is not None:
            movies.add(t.remote_movie.movie.id)
        if t.remote_episode is not None and t.remote_episode.series is not None:
            series.add(t.remote_episode.series.id)
    return movies, series


def library_states(db: Session, media_type: str, library: dict[int, int]) -> dict[int, str]:
    """A library title's mark on a card, as its library page has it (MoviesPage's movieMark, SeriesPage's seriesMark):
    downloaded, partial (some episodes), downloading (in the queue now), notOut, notDownloaded (managed by hand) or
    missing; by TMDB id. Never the media server's request status: an approved request is "processing" there long before
    anything downloads."""
    from mastarr.movies.library import MovieLibrary
    from mastarr.tv import service as tv_service

    if not library:
        return {}
    queued_movies, queued_series = _downloading()
    out: dict[int, str] = {}
    if media_type == "movie":
        rows = {r.id: r for r in db.query(MovieRow).filter(MovieRow.id.in_(library.values()))}
        movies = MovieLibrary(db)
        for tmdb_id, movie_id in library.items():
            row, movie = rows.get(movie_id), movies.get(movie_id)
            if row is None or movie is None:
                continue
            if movie_id in queued_movies:
                out[tmdb_id] = "downloading"
            elif row.movie_file_id:
                out[tmdb_id] = "downloaded"
            elif not movie.is_available():
                out[tmdb_id] = "notOut"
            else:
                out[tmdb_id] = "missing" if row.monitored and row.quality_profile_id is not None else "notDownloaded"
        return out
    ids = list(library.values())
    rows = {r.id: r for r in db.query(SeriesRow).filter(SeriesRow.id.in_(ids))}
    episodes: dict[int, list[EpisodeRow]] = {}
    for e in db.query(EpisodeRow).filter(EpisodeRow.series_id.in_(ids), EpisodeRow.season_number > 0):
        episodes.setdefault(e.series_id, []).append(e)
    files = {f.id: f for f in db.query(EpisodeFileRow).filter(EpisodeFileRow.series_id.in_(ids))}
    for tmdb_id, series_id in library.items():
        row = rows.get(series_id)
        if row is None:
            continue
        stats = tv_service.statistics(episodes.get(series_id, []), files)
        have, want = stats["episode_file_count"], stats["episode_count"]
        if series_id in queued_series:
            out[tmdb_id] = "downloading"
        elif want == 0:
            out[tmdb_id] = "downloaded" if have > 0 else "notOut"
        elif have >= want:
            out[tmdb_id] = "downloaded"
        elif have > 0:
            out[tmdb_id] = "partial"
        else:
            out[tmdb_id] = "missing" if row.monitored and row.quality_profile_id is not None else "notDownloaded"
    return out


def media_info(db: Session, keys: list[tuple[str, int]]) -> dict[tuple[str, int], dict[str, Any]]:
    """Media.getRelatedMedia: status per (type, tmdb id), and whether a request is waiting for approval. Mastarr adds
    `in_library`: in the movie or series library, or on Plex (available or partly), so Discover can leave it out;
    `library_id`, so a card of a library title opens its library page; and `library_state`, its library mark."""
    out: dict[tuple[str, int], dict[str, Any]] = {}
    for media_type in ("movie", "tv"):
        ids = [i for t, i in keys if t == media_type]
        if not ids:
            continue
        rows = db.query(MediaRow).filter(MediaRow.media_type == media_type, MediaRow.tmdb_id.in_(ids)).all()
        pending = {
            m for (m,) in db.query(MediaRequestRow.media_id).filter(MediaRequestRow.media_id.in_([r.id for r in rows]), MediaRequestRow.status == MediaRequestStatus.PENDING)
        }
        library = library_ids(db, media_type, ids)
        states = library_states(db, media_type, library)
        for row in rows:
            status = availability(row, row.id in pending)
            in_library = row.tmdb_id in library or status in ("available", "partially_available")
            out[(media_type, row.tmdb_id)] = {
                "status": status, "media_id": row.id, "in_library": in_library, "library_id": library.get(row.tmdb_id), "library_state": states.get(row.tmdb_id),
            }  # fmt: skip
        for tmdb_id, library_id in library.items():
            out.setdefault((media_type, tmdb_id), {"status": None, "media_id": None, "in_library": True, "library_id": library_id, "library_state": states.get(tmdb_id)})
    return out


def movie_status(stored: dict[str, Any] | None, result: dict[str, Any] | None = None) -> str:
    """Radarr's status for a Discover movie (announced, inCinemas, released) from its release dates alone."""
    stored = stored or {}
    day = lambda key: date.fromisoformat(stored[key][:10]) if stored.get(key) else None  # noqa: E731
    in_cinemas = day("in_cinemas") or _day((result or {}).get("release_date"))
    return mapping.movie_status(in_cinemas, day("digital_release"), day("physical_release"), datetime.now(UTC).date())


def released(media_type: str, stored: dict[str, Any] | None, result: dict[str, Any] | None = None) -> bool:
    """Discover's "Available to download now" (Mastarr's addition): out on digital or disc, by release dates alone.
    A movie counts once Radarr would call it released: a digital or physical release that's out, or without either
    date 90 days after cinemas. A series counts once its first episode has aired."""
    if media_type == "movie":
        return movie_status(stored, result) == "released"
    first = _day((stored or {}).get("first_aired") or (result or {}).get("first_air_date"))
    return first is not None and first <= datetime.now(UTC).date()


def _release_flags(media_type: str, stored: dict[str, Any] | None, result: dict[str, Any] | None = None) -> dict[str, Any]:
    """A card's `released`, `in_cinemas` for a movie showing in cinemas that isn't out to download yet, and a movie's
    digital and disc release days (when it will be out to download; None while TMDB doesn't know)."""
    if media_type != "movie":
        return {"released": released(media_type, stored, result), "in_cinemas": False}
    status = movie_status(stored, result)
    home = {key: ((stored or {}).get(key) or "")[:10] or None for key in ("digital_release", "physical_release")}
    return {"released": status == "released", "in_cinemas": status == "inCinemas", **home}


# The main language of a country, for titles whose origin country isn't stored yet (Discover's domestic filter).
COUNTRY_LANGUAGES = {
    "US": "en", "GB": "en", "CA": "en", "AU": "en", "NZ": "en", "IE": "en", "DE": "de", "AT": "de", "CH": "de",
    "FR": "fr", "BE": "fr", "ES": "es", "MX": "es", "AR": "es", "IT": "it", "NL": "nl", "SE": "sv", "NO": "no",
    "DK": "da", "FI": "fi", "PT": "pt", "BR": "pt", "PL": "pl", "JP": "ja", "KR": "ko", "IN": "hi", "CN": "zh",
}  # fmt: skip


def domestic(country: str, stored: dict[str, Any] | None, result: dict[str, Any] | None = None) -> bool:
    """Discover's "Domestic only" (Mastarr's addition): made in the metadata country (Settings > Metadata). Uses the
    stored origin countries, else the result's (TV results carry them), else the original language."""
    stored, result = stored or {}, result or {}
    countries = stored.get("origin_countries") or result.get("origin_country")
    if countries:
        return country.upper() in {c.upper() for c in countries}
    language = stored.get("original_language") or result.get("original_language")
    expected = COUNTRY_LANGUAGES.get(country.upper())
    return expected is None or language is None or language == expected


def _day(value: str | None) -> date | None:
    try:
        return date.fromisoformat(value[:10]) if value else None
    except ValueError:
        return None


def end_year(stored: dict[str, Any] | None) -> int | None:
    """An ended series' last year on the air, for its card's years ("2004–2009"); None for anything else."""
    stored = stored or {}
    last = _day(stored.get("last_aired"))
    return last.year if stored.get("status") == "ended" and last is not None else None


def _card(media_type: str, result: dict[str, Any], stored: dict[str, Any] | None, info: dict[str, Any] | None, country: str) -> dict[str, Any]:
    date = result.get("release_date") or result.get("first_air_date") or ""
    imdb = ((stored or {}).get("ratings") or {}).get("imdb") or {}
    return {
        "media_type": media_type,
        "tmdb_id": result["id"],
        "title": result.get("title") or result.get("name") or "",
        "year": int(date[:4]) if date[:4].isdigit() else 0,
        "end_year": end_year(stored) if media_type == "tv" else None,
        "overview": result.get("overview") or None,
        "poster_path": result.get("poster_path"),
        "backdrop_path": result.get("backdrop_path"),
        "tmdb_rating": result.get("vote_average"),
        "imdb_rating": imdb.get("value"),
        "imdb_votes": imdb.get("votes"),
        "certification": (stored or {}).get("certification"),
        "availability": (info or {}).get("status"),
        **_release_flags(media_type, stored, result),
        "domestic": domestic(country, stored, result),
        "in_library": bool((info or {}).get("in_library")),
        "library_id": (info or {}).get("library_id"),
        "library_state": (info or {}).get("library_state"),
    }


def stored_card(row: MovieMetadataRow | SeriesMetadataRow, info: dict[str, Any] | None, country: str) -> dict[str, Any]:
    """A card from stored metadata, for a title that isn't from a TMDB list."""
    stored = mapping.to_resource(row)
    imdb = (stored.get("ratings") or {}).get("imdb") or {}
    return {
        "media_type": stored["media_type"],
        "tmdb_id": row.tmdb_id,
        "title": row.title,
        "year": row.year,
        "end_year": end_year(stored) if stored["media_type"] == "tv" else None,
        "overview": row.overview,
        "poster_path": row.poster_path,
        "backdrop_path": row.backdrop_path,
        "tmdb_rating": row.tmdb_rating,
        "imdb_rating": imdb.get("value"),
        "imdb_votes": imdb.get("votes"),
        "certification": row.certification,
        "availability": (info or {}).get("status"),
        **_release_flags(stored["media_type"], stored),
        "domestic": domestic(country, stored),
        "in_library": bool((info or {}).get("in_library")),
        "library_id": (info or {}).get("library_id"),
        "library_state": (info or {}).get("library_state"),
    }


async def enrich(results: list[dict[str, Any]], row_type: str | None) -> list[dict[str, Any]]:
    """Cards for TMDB results: availability from the database, IMDb rating and certification from stored metadata or
    fresh details (stored for next time)."""
    items = []
    for r in results:
        media_type = row_type or r.get("media_type")
        if media_type in ("movie", "tv") and r.get("id"):
            items.append((media_type, r))
    keys = [(t, int(r["id"])) for t, r in items]
    country = await db_call(service.certification_country)
    stored: dict[tuple[str, int], dict[str, Any]] = {}
    for media_type in ("movie", "tv"):
        ids = [i for t, i in keys if t == media_type]
        if ids:
            fresh = await db_call(lookup._fresh, media_type, ids, country)  # noqa: SLF001 (the lookup cache)
            stored.update({(media_type, i): v for i, v in fresh.items()})
    missing = [k for k in keys if k not in stored]
    if missing:
        tmdb = await service.client()
        semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

        async def fetch(key: tuple[str, int]) -> None:
            async with semaphore:
                try:
                    stored[key] = (await lookup.fetch(tmdb, key[0], key[1], country))[0]  # type: ignore[arg-type]
                except TmdbError as e:
                    log.debug("TMDB details for %s %s failed: %s", key[0], key[1], e)
                except OperationalError as e:  # the database was busy: the card goes without its rating this time
                    log.warning("Couldn't store TMDB details for %s %s: %s", key[0], key[1], e)

        await asyncio.gather(*(fetch(k) for k in missing))
    info = await db_call(media_info, keys)
    return [_card(t, r, stored.get((t, int(r["id"]))), info.get((t, int(r["id"]))), country) for t, r in items]


async def row(kind: str, page: int = 1, item_id: int | None = None) -> dict[str, Any]:
    occasion = await db_call(occasions.current) if kind == "blockbusters" else None
    billed = occasion if occasion is not None and occasion.bills else None
    data, row_type = await tmdb_page(kind, page, item_id, billed)
    # Discover is for finding what you don't have: nothing in the library or on Plex
    results = [r for r in await enrich(data.get("results") or [], row_type) if not r["in_library"]]
    if kind in ("movies", "tv"):  # more of TMDB's pages while what you have leaves this one thin
        last = int(data.get("page", page))
        while len(results) < POPULAR_FILL and last - page + 1 < POPULAR_PAGES and last < int(data.get("total_pages", 1)):
            last += 1
            more, _ = await tmdb_page(kind, last, item_id, billed)
            seen = {r["tmdb_id"] for r in results}
            results += [r for r in await enrich(more.get("results") or [], row_type) if not r["in_library"] and r["tmdb_id"] not in seen]
        data = {**data, "page": last}
    if kind == "blockbusters":  # the marquee only bills what can be had: out to download
        results = [r for r in results if r["released"]]
    if kind in ("studio", "network"):  # the page in IMDb order (TMDB's rating where IMDb has none)
        results.sort(key=lambda r: -(r["imdb_rating"] or r["tmdb_rating"] or 0))
    return {"page": data.get("page", page), "total_pages": data.get("total_pages", 1), "total_results": data.get("total_results", len(results)), "results": results}


PREPARE_TASK = "prepare_discover"


async def prepare() -> None:
    """Settings > Schedules' "Prepare Discover" (Mastarr's): every row fetched from TMDB ahead, so opening Discover
    doesn't wait on TMDB. The listings are kept an hour (tmdb.LIST_TTL) and the titles' details are stored."""
    from mastarr.core.config import get_env

    if not get_env().discover_prefetch or not await db_call(service.api_key):
        return
    for r in ROWS:
        try:
            if r.get("tiles"):
                await tiles(r["tiles"], r["media_type"])
            else:
                await row(r["id"], 1)
        except Exception as e:  # noqa: BLE001 - TMDB down: Discover asks again when it opens
            log.debug("Couldn't prepare Discover's %s row: %s", r["id"], e)


def _logo_tile(tile: Logo) -> dict[str, Any]:
    i, name, logo, dark, lift = tile
    return {"id": i, "name": name, "logo_path": logo, "dark_logo_path": dark or logo, "dark_lift": lift}


async def tiles(kind: str, media_type: str) -> list[dict[str, Any]]:
    if kind == "studio":
        return [_logo_tile(t) for t in STUDIOS]
    if kind == "network":
        return [_logo_tile(t) for t in NETWORKS]
    tmdb = await service.client()
    return [{"id": g["id"], "name": g["name"], "logo_path": None} for g in await tmdb.genres(media_type)]


async def released_on(day: date) -> list[dict[str, Any]]:
    """Well-known movies first released on this date in each of the last ON_THIS_DAY_YEARS years, as cards, most
    voted first. TMDB can't filter by day of the year, so it's asked year by year; kept until the day changes."""
    key = day.isoformat()
    if key in _released_on_cache:
        return _released_on_cache[key]
    tmdb = await service.client()
    semaphore = asyncio.Semaphore(DETAIL_CONCURRENCY)

    async def year(y: int) -> list[dict[str, Any]]:
        try:
            when = date(y, day.month, day.day).isoformat()
        except ValueError:  # February 29
            return []
        filters = {"primary_release_date.gte": when, "primary_release_date.lte": when, "vote_count.gte": ON_THIS_DAY_VOTES, "sort_by": "vote_count.desc"}
        async with semaphore:
            try:
                return (await tmdb.discover("movie", 1, **filters)).get("results") or []
            except TmdbError as e:
                log.debug("On This Day: TMDB for %s failed: %s", when, e)
                return []

    found = [r for batch in await asyncio.gather(*(year(day.year - n) for n in range(1, ON_THIS_DAY_YEARS + 1))) for r in batch]
    found = sorted({r["id"]: r for r in found if r.get("id")}.values(), key=lambda r: -(r.get("vote_count") or 0))
    cards = await enrich(found[: 2 * ON_THIS_DAY], "movie")
    for card in cards:
        card["anniversary"] = day.year - card["year"] if card["year"] else None
    _released_on_cache.clear()
    _released_on_cache[key] = cards
    return cards


async def popular_shorts(pages: int = PAD_PAGES) -> list[dict[str, Any]]:
    """Well-known short films (Letterboxd's films are TMDB's, shorts included), most voted first, with their runtimes;
    `pages` of TMDB's (20 a page), kept until the day changes."""
    key = f"{_today()}:{pages}"
    if key in _shorts_cache:
        return _shorts_cache[key]
    tmdb = await service.client()
    filters = {"with_runtime.gte": 1, "with_runtime.lte": PAD_MINUTES - 1, "vote_count.gte": PAD_VOTES, "sort_by": "vote_count.desc"}
    found: list[dict[str, Any]] = []
    for page in range(1, pages + 1):
        try:
            data = await tmdb.discover("movie", page, **filters)
        except TmdbError as e:
            log.debug("Shorts: TMDB page %s failed: %s", page, e)
            break
        found += data.get("results") or []
        if page >= (data.get("total_pages") or 1):
            break
    cards = await enrich(list({r["id"]: r for r in found if r.get("id")}.values()), "movie")
    country = await db_call(service.certification_country)
    stored = await db_call(lookup._fresh, "movie", [c["tmdb_id"] for c in cards], country)  # noqa: SLF001 (the lookup cache)
    for card in cards:
        card["runtime"] = (stored.get(card["tmdb_id"]) or {}).get("runtime")
    cards = [c for c in cards if not c["runtime"] or c["runtime"] < PAD_MINUTES]
    for old in [k for k in _shorts_cache if not k.startswith(f"{_today()}:")]:
        del _shorts_cache[old]
    _shorts_cache[key] = cards
    return cards


async def padding_row(user: Any, everything: bool = False) -> list[dict[str, Any]]:
    """Pad My Letterboxd Stats: well-known short films that Letterboxd counts as films, which you don't have (in the
    library or on Plex) and haven't seen, most voted first (Watch Now has your own). `everything`: its See all page,
    more of TMDB's."""
    from mastarr import watchnow

    seen = await db_call(lambda db: watchnow.watched_titles(db, watchnow.accounts_for(db, user)))
    found = await popular_shorts(PAD_ALL_PAGES if everything else PAD_PAGES)
    shorts = [c for c in found if not c["in_library"] and c["title"].strip().casefold() not in seen]
    return shorts if everything else shorts[:PAD_ROW]


async def on_this_day_row(day: date) -> list[dict[str, Any]]:
    """On This Day: well-known movies first released on this date in an earlier year that you don't have (in the
    library or on Plex), best known first."""
    return [c for c in await released_on(day) if not c["in_library"] and c.get("anniversary")][:ON_THIS_DAY]
