"""TMDB details -> metadata rows, and rows -> API resources.

Movies follow Radarr SkyHookProxy.MapMovie (status from the release dates, certification for the configured
country, TMDB rating as the Tmdb RatingChild). Radarr's metadata server derives the release dates from TMDB; here
they come straight from /movie/{id}/release_dates: in cinemas = theatrical (types 2 and 3), digital = type 4,
physical = type 5, for the certification country, else the earliest anywhere.
The secondary year is the year of the earliest release anywhere (a festival premiere, usually) when TMDB dates the film
by a later one: release names often carry it, so parsing accepts either year (Radarr's SecondaryYear).
TODO(ref): Radarr's alternative titles and translations aren't mapped yet.
The certification pick is Seerr's (MovieDetails: first release date in the region with a certification;
TvDetails: content_ratings for the region). Series status maps TMDB's status onto Sonarr's SeriesStatusType.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
from typing import Any

from mastarr.models import MovieMetadataRow, SeriesMetadataRow
from mastarr.parser.movie.parser import clean_movie_title
from mastarr.parser.tv.parser import clean_series_title

THEATRICAL_LIMITED, THEATRICAL, DIGITAL, PHYSICAL = 2, 3, 4, 5


TOP_CAST = 15  # the cast a movie keeps (Explore > Six Degrees links people through them)

def _date(value: Any) -> date | None:
    if not value or not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        return None


def _year(value: Any) -> int:
    d = _date(value)
    return d.year if d else 0


def _trailer(details: dict[str, Any]) -> str | None:
    """First YouTube trailer, official ones first."""
    videos = [v for v in (details.get("videos") or {}).get("results", []) if v.get("site") == "YouTube" and v.get("type") == "Trailer" and v.get("key")]
    videos.sort(key=lambda v: not v.get("official", False))
    return videos[0]["key"] if videos else None


def _release_dates(details: dict[str, Any], country: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(release dates for the country, release dates everywhere)."""
    results = (details.get("release_dates") or {}).get("results", [])
    local = next((r.get("release_dates", []) for r in results if r.get("iso_3166_1") == country), [])
    everywhere = [d for r in results for d in r.get("release_dates", [])]
    return local, everywhere


def _earliest(entries: list[dict[str, Any]], types: tuple[int, ...]) -> date | None:
    dates = [d for e in entries if e.get("type") in types and (d := _date(e.get("release_date")))]
    return min(dates) if dates else None


def secondary_year(details: dict[str, Any], year: int) -> int | None:
    """The year of the film's earliest release anywhere (any type: a festival premiere counts), when it isn't `year`."""
    _, everywhere = _release_dates(details, "")
    years = [d.year for e in everywhere if (d := _date(e.get("release_date")))]
    earliest = min(years, default=None)
    return earliest if earliest and year and earliest != year else None


def movie_certification(details: dict[str, Any], country: str) -> str | None:
    local, _ = _release_dates(details, country)
    return next((r["certification"].strip() for r in local if (r.get("certification") or "").strip()), None)


def tv_certification(details: dict[str, Any], country: str) -> str | None:
    results = (details.get("content_ratings") or {}).get("results", [])
    rating = next((r.get("rating") for r in results if r.get("iso_3166_1") == country), None)
    return rating.strip() or None if rating else None


def movie_status(in_cinemas: date | None, digital: date | None, physical: date | None, today: date | None = None) -> str:
    """Radarr MapMovie: announced, then in cinemas, then released (90 days after cinemas without other dates)."""
    today = today or datetime.now(UTC).date()
    status = "announced"
    if in_cinemas and today > in_cinemas:
        status = "inCinemas"
        if not physical and not digital and today > in_cinemas + timedelta(days=90):
            status = "released"
    if physical and today >= physical:
        status = "released"
    if digital and today >= digital:
        status = "released"
    return status


def out_at_home(in_cinemas: date | None, digital: date | None, physical: date | None, today: date | None = None) -> bool:
    """Mastarr: whether a movie can be watched at home, and so downloaded: Radarr's "released" (a digital or disc
    release that's out, or 90 days after cinemas when TMDB has neither date). In theatres or announced, it isn't; a
    movie TMDB has no dates for at all counts as out."""
    if in_cinemas is None and digital is None and physical is None:
        return True
    return movie_status(in_cinemas, digital, physical, today) == "released"


def series_status(details: dict[str, Any], today: date | None = None) -> str:
    """TMDB status onto Sonarr's continuing / ended / upcoming."""
    today = today or datetime.now(UTC).date()
    status = details.get("status") or ""
    if status in ("Ended", "Canceled"):
        return "ended"
    first = _date(details.get("first_air_date"))
    if first is None or first > today:
        return "upcoming"
    return "continuing"


def origin_countries(details: dict[str, Any]) -> list[str]:
    """Where a title was made: TMDB's origin_country (movies and series), else its production countries."""
    codes = [c for c in details.get("origin_country") or [] if isinstance(c, str)]
    if not codes:
        codes = [c["iso_3166_1"] for c in details.get("production_countries") or [] if c.get("iso_3166_1")]
    return [c.upper() for c in codes]


def spoken_languages(details: dict[str, Any]) -> list[str]:
    """The languages spoken in a title (TMDB spoken_languages, a series' `languages` too), two-letter codes."""
    codes = [s.get("iso_639_1") for s in details.get("spoken_languages") or []] + list(details.get("languages") or [])
    return list(dict.fromkeys(c.lower() for c in codes if c))


def movie_values(details: dict[str, Any], country: str) -> dict[str, Any]:
    local, everywhere = _release_dates(details, country)
    theatrical = (THEATRICAL_LIMITED, THEATRICAL)
    in_cinemas = _earliest(local, theatrical) or _earliest(everywhere, theatrical) or _date(details.get("release_date"))
    digital = _earliest(local, (DIGITAL,)) or _earliest(everywhere, (DIGITAL,))
    physical = _earliest(local, (PHYSICAL,)) or _earliest(everywhere, (PHYSICAL,))
    collection = details.get("belongs_to_collection") or {}
    companies = details.get("production_companies") or []
    title = details.get("title") or details.get("original_title") or ""
    values: dict[str, Any] = {
        "tmdb_id": details["id"],
        "imdb_id": details.get("imdb_id") or (details.get("external_ids") or {}).get("imdb_id") or None,
        "title": title,
        "original_title": details.get("original_title"),
        "original_language": details.get("original_language"),
        "origin_countries": origin_countries(details),
        "clean_title": clean_movie_title(title),
        "clean_original_title": clean_movie_title(details.get("original_title")),
        "year": _year(details.get("release_date")),
        "secondary_year": secondary_year(details, _year(details.get("release_date"))),
        "overview": details.get("overview") or None,
        "runtime": details.get("runtime") or 0,
        "genres": [g["name"] for g in details.get("genres") or [] if g.get("name")],
        "certification": movie_certification(details, country),
        "certification_country": country,
        "in_cinemas": in_cinemas,
        "digital_release": digital,
        "physical_release": physical,
        "status": movie_status(in_cinemas, digital, physical),
        "tmdb_rating": details.get("vote_average"),
        "tmdb_votes": details.get("vote_count"),
        "popularity": details.get("popularity"),
        "poster_path": details.get("poster_path"),
        "backdrop_path": details.get("backdrop_path"),
        "youtube_trailer_id": _trailer(details),
        "website": details.get("homepage") or None,
        "studio": companies[0].get("name") if companies else None,
        "collection_tmdb_id": collection.get("id"),
        "collection_title": collection.get("name"),
    }
    if "spoken_languages" in details:
        values["spoken_languages"] = spoken_languages(details)
    if "keywords" in details:
        values["keywords"] = [k["name"] for k in (details["keywords"] or {}).get("keywords", [])]
    if "credits" in details:
        cast = (details["credits"] or {}).get("cast") or []
        values["top_cast"] = [{"id": c["id"], "name": c.get("name") or "", "profile_path": c.get("profile_path")} for c in cast[:TOP_CAST] if c.get("id")]
    if "alternative_titles" in details:
        # Stored in alternative_titles by lookup.upsert (Radarr AlternativeTitleService.UpdateTitles).
        titles = (details["alternative_titles"] or {}).get("titles") or []
        values["alternative_titles"] = list(dict.fromkeys(t["title"] for t in titles if t.get("title")))
    return values


def series_values(details: dict[str, Any], country: str) -> dict[str, Any]:
    external = details.get("external_ids") or {}
    runtimes = details.get("episode_run_time") or []
    last_episode = details.get("last_episode_to_air") or {}
    networks = details.get("networks") or []
    title = details.get("name") or details.get("original_name") or ""
    values: dict[str, Any] = {
        "tmdb_id": details["id"],
        "imdb_id": external.get("imdb_id") or None,
        "tvdb_id": external.get("tvdb_id") or None,
        "title": title,
        "original_title": details.get("original_name"),
        "original_language": details.get("original_language"),
        "origin_countries": origin_countries(details),
        "clean_title": clean_series_title(title),
        "year": _year(details.get("first_air_date")),
        "overview": details.get("overview") or None,
        "runtime": (runtimes[0] if runtimes else last_episode.get("runtime")) or 0,
        "genres": [g["name"] for g in details.get("genres") or [] if g.get("name")],
        "certification": tv_certification(details, country),
        "certification_country": country,
        "status": series_status(details),
        "first_aired": _date(details.get("first_air_date")),
        "last_aired": _date(details.get("last_air_date")),
        "network": networks[0].get("name") if networks else None,
        "seasons": [
            {
                "season_number": s.get("season_number"),
                "name": s.get("name"),
                "episode_count": s.get("episode_count") or 0,
                "air_date": s.get("air_date"),
                "poster_path": s.get("poster_path"),
            }
            for s in details.get("seasons") or []
        ],
        "tmdb_rating": details.get("vote_average"),
        "tmdb_votes": details.get("vote_count"),
        "popularity": details.get("popularity"),
        "poster_path": details.get("poster_path"),
        "backdrop_path": details.get("backdrop_path"),
        "youtube_trailer_id": _trailer(details),
        "website": details.get("homepage") or None,
    }
    if "spoken_languages" in details or "languages" in details:
        values["spoken_languages"] = spoken_languages(details)
    if "keywords" in details:
        values["keywords"] = [k["name"] for k in (details["keywords"] or {}).get("results", [])]
    if "alternative_titles" in details:
        values["alternative_titles"] = [t["title"] for t in (details["alternative_titles"] or {}).get("results", []) if t.get("title")]
    return values


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def to_resource(row: MovieMetadataRow | SeriesMetadataRow) -> dict[str, Any]:
    """The lookup/metadata resource the API returns (Radarr MovieResource / Sonarr SeriesResource, trimmed)."""
    is_movie = isinstance(row, MovieMetadataRow)
    resource: dict[str, Any] = {
        "media_type": "movie" if is_movie else "tv",
        "tmdb_id": row.tmdb_id,
        "imdb_id": row.imdb_id,
        "title": row.title,
        "original_title": row.original_title,
        "original_language": row.original_language,
        "origin_countries": row.origin_countries,
        "year": row.year,
        "overview": row.overview,
        "status": row.status,
        "runtime": row.runtime,
        "genres": row.genres or [],
        "certification": row.certification,
        "ratings": {
            "imdb": {"value": row.imdb_rating, "votes": row.imdb_votes} if row.imdb_rating is not None else None,
            "tmdb": {"value": row.tmdb_rating, "votes": row.tmdb_votes} if row.tmdb_votes else None,
        },
        "popularity": row.popularity,
        "poster_path": row.poster_path,
        "backdrop_path": row.backdrop_path,
        "youtube_trailer_id": row.youtube_trailer_id,
        "website": row.website,
        "last_info_sync": _iso(row.last_info_sync),
    }
    if isinstance(row, MovieMetadataRow):
        resource.update(
            in_cinemas=_iso(row.in_cinemas),
            digital_release=_iso(row.digital_release),
            physical_release=_iso(row.physical_release),
            studio=row.studio,
            collection={"tmdb_id": row.collection_tmdb_id, "title": row.collection_title} if row.collection_tmdb_id else None,
        )
    else:
        resource.update(
            tvdb_id=row.tvdb_id,
            first_aired=_iso(row.first_aired),
            last_aired=_iso(row.last_aired),
            network=row.network,
            seasons=row.seasons or [],
            season_count=len([s for s in row.seasons or [] if (s.get("season_number") or 0) > 0]),
        )
    return resource
