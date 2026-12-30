"""People and studios (Mastarr's addition, after Radarr's TMDb Person and TMDb Company import lists and Seerr's person
page): an actor's, director's or writer's filmography, a studio's films, and monitoring them so their titles are added
to the library as they come out, with the options they're added with.

A person's credits are TMDB's combined credits, merged per title with every role they had in it. What monitoring adds:
the credits in the chosen departments (Radarr's PersonCast / PersonCastDirector / Producer / Sound / Writing, here every
TMDB department), movies once they're in cinemas (as monitored collections) and series once they've aired, filtered by
year and TMDB rating. Appearances as themselves, uncredited parts and archive footage, and series where an actor was
in fewer than `REGULAR_EPISODES` episodes, are left out unless asked for: an actor's talk show visits aren't their
filmography. A studio's films come from TMDB's discover (`with_companies`). Titles you delete that monitoring added
are remembered (Radarr's import list exclusions), and adding one yourself takes it off that list.
TODO(ref): Radarr's TMDb list options beyond these (certification, genres) and import list sync intervals per list.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Literal

import regex
from sqlalchemy.orm import Session

from mastarr import health, notifications
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.core.paths import path_equals
from mastarr.db import utcnow
from mastarr.health import HealthResult, HealthType
from mastarr.indexers.base import db_call
from mastarr.metadata import discover, lookup
from mastarr.metadata import service as metadata_service
from mastarr.metadata.tmdb import Tmdb, TmdbError, TmdbNotFoundError
from mastarr.models import MonitoredPersonRow, MovieMetadataRow, MovieRow, QualityProfileRow, SeriesMetadataRow, SeriesRow
from mastarr.movies import rootfolders
from mastarr.movies.library import MINIMUM_AVAILABILITY
from mastarr.realtime import broker

log = logging.getLogger(__name__)

TASK = "refresh_people"
ALERT_KIND = "people"
Kind = Literal["person", "company"]

# TMDB's departments, in the order the monitor options list them; "Acting" is the cast
DEPARTMENTS = ("Acting", "Directing", "Writing", "Production", "Sound", "Camera", "Editing", "Art", "Costume & Make-Up", "Visual Effects", "Lighting", "Crew")
REGULAR_EPISODES = 4  # an actor's series counts from this many episodes
APPEARANCE = regex.compile(
    r"^(?:(?:him|her|them|your|my)sel(?:f|ves)|self)\b|\((?:uncredited|archive footage|voice, uncredited)\)|\buncredited\b",
    regex.IGNORECASE,
)
MIN_VOTES = 25  # a TMDB rating counts for the rating filter from this many votes
COMPANY_PAGES = 25  # 20 films a page
DETAIL_FETCHES = 40  # credits whose details (IMDb rating, certification) a page fetches when they aren't stored
MAX_ADDS = 300  # titles one sync adds for one person or studio at most


class PeopleValidationError(ValueError):
    def __init__(self, errors: list[dict[str, str]]) -> None:
        super().__init__("; ".join(e["message"] for e in errors))
        self.errors = errors


def key(media_type: str, tmdb_id: int) -> str:
    return f"{media_type}:{tmdb_id}"


# -- credits ---------------------------------------------------------------------------------------------------------


@dataclass
class Credit:
    """One title in a person's filmography, with every part they had in it."""

    media_type: str
    tmdb_id: int
    title: str
    date: str | None
    poster_path: str | None
    backdrop_path: str | None
    overview: str | None
    vote_average: float | None
    vote_count: int
    popularity: float
    departments: set[str] = field(default_factory=set)
    roles: list[str] = field(default_factory=list)  # "Ellen Ripley", "Director"
    characters: list[str] = field(default_factory=list)  # the cast parts
    jobs: list[str] = field(default_factory=list)  # the crew jobs
    appearance: bool = True  # only as themselves, uncredited or in archive footage
    episodes: int = 0

    @property
    def year(self) -> int:
        return int(self.date[:4]) if self.date and self.date[:4].isdigit() else 0

    def result(self) -> dict[str, Any]:
        """As a TMDB list result, for Discover's cards."""
        name_key = "title" if self.media_type == "movie" else "name"
        date_key = "release_date" if self.media_type == "movie" else "first_air_date"
        return {"id": self.tmdb_id, name_key: self.title, date_key: self.date or "", "poster_path": self.poster_path, "backdrop_path": self.backdrop_path, "overview": self.overview, "vote_average": self.vote_average}


def credits(person: dict[str, Any]) -> list[Credit]:
    """The person's combined credits, one per title."""
    out: dict[tuple[str, int], Credit] = {}
    combined = person.get("combined_credits") or {}
    for part, entries in (("cast", combined.get("cast") or []), ("crew", combined.get("crew") or [])):
        for c in entries:
            media_type = c.get("media_type")
            if media_type not in ("movie", "tv") or not c.get("id"):
                continue
            credit = out.get((media_type, c["id"]))
            if credit is None:
                credit = Credit(
                    media_type=media_type,
                    tmdb_id=c["id"],
                    title=c.get("title") or c.get("name") or "",
                    date=c.get("release_date") or c.get("first_air_date") or None,
                    poster_path=c.get("poster_path"),
                    backdrop_path=c.get("backdrop_path"),
                    overview=c.get("overview") or None,
                    vote_average=c.get("vote_average"),
                    vote_count=int(c.get("vote_count") or 0),
                    popularity=float(c.get("popularity") or 0),
                )
                out[(media_type, c["id"])] = credit
            if part == "cast":
                character = (c.get("character") or "").strip()
                credit.departments.add("Acting")
                credit.episodes = max(credit.episodes, int(c.get("episode_count") or 0))
                if character and character not in credit.roles:
                    credit.roles.append(character)
                    credit.characters.append(character)
                if not APPEARANCE.search(character) and (media_type == "movie" or credit.episodes >= REGULAR_EPISODES):
                    credit.appearance = False
            else:
                job = (c.get("job") or "").strip()
                credit.departments.add(c.get("department") or "Crew")
                if job and job not in credit.roles:
                    credit.roles.append(job)
                    credit.jobs.append(job)
                credit.appearance = False
    return sorted(out.values(), key=lambda c: (c.date or "9999", c.title), reverse=True)


@dataclass
class Options:
    """What monitoring adds, and with what (the row's options, or the ones a preview asks about)."""

    departments: list[str]
    movies: bool = True
    series: bool = False
    min_year: int | None = None
    min_rating: float | None = None
    appearances: bool = False


def released(media_type: str, day: str | None, today: date) -> bool:
    """Movies once they're in cinemas (as monitored collections), series once they've aired."""
    try:
        return day is not None and date.fromisoformat(day[:10]) <= today
    except ValueError:
        return False


def wanted(found: list[Credit], options: Options, today: date) -> list[Credit]:
    """The credits monitoring would add."""
    out = []
    for c in found:
        if (c.media_type == "movie" and not options.movies) or (c.media_type == "tv" and not options.series):
            continue
        if not c.departments & set(options.departments):
            continue
        if c.departments <= {"Acting"} and c.appearance and not options.appearances:
            continue
        if not released(c.media_type, c.date, today):
            continue
        if options.min_year and c.year < options.min_year:
            continue
        if options.min_rating and (c.vote_count < MIN_VOTES or (c.vote_average or 0) < options.min_rating):
            continue
        out.append(c)
    return out


async def company_titles(tmdb: Tmdb, company_id: int, options: Options, today: date, pages: int = COMPANY_PAGES) -> list[Credit]:
    """A studio's films (and series, when asked for) out by today, newest first, with the filters applied by TMDB."""
    out: list[Credit] = []
    for media_type in [t for t, on in (("movie", options.movies), ("tv", options.series)) if on]:
        date_key = "primary_release_date" if media_type == "movie" else "first_air_date"
        filters: dict[str, Any] = {"with_companies": company_id, "sort_by": f"{date_key}.desc", f"{date_key}.lte": today.isoformat()}
        if options.min_year:
            filters[f"{date_key}.gte"] = f"{options.min_year}-01-01"
        if options.min_rating:
            filters["vote_average.gte"] = options.min_rating
            filters["vote_count.gte"] = MIN_VOTES
        page = 1
        while page <= pages:
            data = await tmdb.discover(media_type, page, **filters)
            for r in data.get("results") or []:
                out.append(
                    Credit(
                        media_type=media_type,
                        tmdb_id=r["id"],
                        title=r.get("title") or r.get("name") or "",
                        date=r.get("release_date") or r.get("first_air_date") or None,
                        poster_path=r.get("poster_path"),
                        backdrop_path=r.get("backdrop_path"),
                        overview=r.get("overview") or None,
                        vote_average=r.get("vote_average"),
                        vote_count=int(r.get("vote_count") or 0),
                        popularity=float(r.get("popularity") or 0),
                        departments={"Production"},
                        appearance=False,
                    )
                )
            if page >= int(data.get("total_pages") or 1):
                break
            page += 1
    return out


# -- cards -----------------------------------------------------------------------------------------------------------


async def cards(found: list[Credit], fetch_missing: int = DETAIL_FETCHES) -> list[dict[str, Any]]:
    """Discover's cards for credits, with each one's roles: stored details where there are some (IMDb rating,
    certification), fetched for the best-known few that have none yet."""
    country = await db_call(metadata_service.certification_country)
    stored: dict[tuple[str, int], dict[str, Any]] = {}
    for media_type in ("movie", "tv"):
        ids = [c.tmdb_id for c in found if c.media_type == media_type]
        if ids:
            fresh = await db_call(lookup._fresh, media_type, ids, country)  # noqa: SLF001 (the lookup cache)
            stored.update({(media_type, i): v for i, v in fresh.items()})
    missing = sorted((c for c in found if (c.media_type, c.tmdb_id) not in stored), key=lambda c: -c.popularity)[:fetch_missing]
    if missing:
        tmdb = await metadata_service.client()
        semaphore = asyncio.Semaphore(discover.DETAIL_CONCURRENCY)

        async def fetch(c: Credit) -> None:
            async with semaphore:
                try:
                    stored[(c.media_type, c.tmdb_id)] = (await lookup.fetch(tmdb, c.media_type, c.tmdb_id, country))[0]  # type: ignore[arg-type]
                except TmdbError as e:
                    log.debug("TMDB details for %s %s failed: %s", c.media_type, c.tmdb_id, e)

        await asyncio.gather(*(fetch(c) for c in missing))
    info = await db_call(discover.media_info, [(c.media_type, c.tmdb_id) for c in found])
    out = []
    for c in found:
        card = discover._card(c.media_type, c.result(), stored.get((c.media_type, c.tmdb_id)), info.get((c.media_type, c.tmdb_id)), country)  # noqa: SLF001
        card["roles"] = c.roles
        card["characters"] = c.characters
        card["jobs"] = c.jobs
        card["departments"] = sorted(c.departments)
        card["appearance"] = c.appearance
        card["episodes"] = c.episodes or None
        out.append(card)
    return out


# -- pages and search ----------------------------------------------------------------------------------------------


def _row(db: Session, kind: str, tmdb_id: int) -> MonitoredPersonRow | None:
    return db.query(MonitoredPersonRow).filter_by(kind=kind, tmdb_id=tmdb_id).one_or_none()


def resource(row: MonitoredPersonRow | None) -> dict[str, Any] | None:
    """How someone's set up; None for someone never set up (not monitored)."""
    if row is None:
        return None
    return {
        "kind": row.kind,
        "tmdb_id": row.tmdb_id,
        "name": row.name,
        "image_path": row.image_path,
        "monitored": row.monitored,
        "departments": list(row.departments or []),
        "movies": row.movies,
        "series": row.series,
        "movie_quality_profile_id": row.movie_quality_profile_id,
        "movie_root_folder_path": row.movie_root_folder_path,
        "minimum_availability": row.minimum_availability,
        "tv_quality_profile_id": row.tv_quality_profile_id,
        "tv_root_folder_path": row.tv_root_folder_path,
        "search_on_add": row.search_on_add,
        "tags": list(row.tags or []),
        "min_year": row.min_year,
        "min_rating": row.min_rating,
        "appearances": row.appearances,
        "added_count": len(row.added_titles or []),
        "excluded": list(row.excluded or []),
        "last_sync": row.last_sync.isoformat() if row.last_sync else None,
    }


def _departments(found: list[Credit]) -> list[str]:
    """The departments someone has credits in, theirs first: the monitor options offer these."""
    counts: dict[str, int] = {}
    for c in found:
        for d in c.departments:
            counts[d] = counts.get(d, 0) + 1
    return [d for d in DEPARTMENTS if d in counts] + sorted(d for d in counts if d not in DEPARTMENTS)


def top_studio(db: Session, found: list[Credit]) -> str | None:
    """The studio behind most of someone's films (their stored details' first production company): at least three of
    them and a quarter of those known. The person page takes that studio's tint."""
    ids = [c.tmdb_id for c in found if c.media_type == "movie" and not c.appearance]
    if not ids:
        return None
    counts: dict[str, int] = {}
    for start in range(0, len(ids), 500):
        for (studio,) in db.query(MovieMetadataRow.studio).filter(MovieMetadataRow.tmdb_id.in_(ids[start : start + 500]), MovieMetadataRow.studio.is_not(None)):
            counts[studio] = counts.get(studio, 0) + 1
    if not counts:
        return None
    name, count = max(counts.items(), key=lambda kv: kv[1])
    return name if count >= 3 and count * 4 >= sum(counts.values()) else None


async def person_page(person_id: int, admin: bool) -> dict[str, Any]:
    tmdb = await metadata_service.client()
    raw = await tmdb.person(person_id)
    found = credits(raw)
    row = await db_call(lambda db: resource(_row(db, "person", person_id))) if admin else None
    studio = await db_call(lambda db: top_studio(db, found))
    return {
        "kind": "person",
        "tmdb_id": raw["id"],
        "name": raw.get("name") or "",
        "image_path": raw.get("profile_path"),
        "biography": raw.get("biography") or None,
        "birthday": raw.get("birthday") or None,
        "deathday": raw.get("deathday") or None,
        "place_of_birth": raw.get("place_of_birth") or None,
        "known_for": raw.get("known_for_department") or None,
        "also_known_as": (raw.get("also_known_as") or [])[:4],
        "imdb_id": (raw.get("external_ids") or {}).get("imdb_id") or raw.get("imdb_id") or None,
        "homepage": raw.get("homepage") or None,
        "departments": _departments(found),
        "credits": await cards(found),
        "monitor": row,
        "studio": studio,
    }


async def company_page(company_id: int, admin: bool) -> dict[str, Any]:
    tmdb = await metadata_service.client()
    raw = await tmdb.company(company_id)
    today = datetime.now().date()
    found = await company_titles(tmdb, company_id, Options(departments=["Production"], movies=True, series=False), today, pages=3)
    row = await db_call(lambda db: resource(_row(db, "company", company_id))) if admin else None
    parent = raw.get("parent_company") or {}
    return {
        "kind": "company",
        "tmdb_id": raw["id"],
        "name": raw.get("name") or "",
        "image_path": raw.get("logo_path"),
        "biography": raw.get("description") or None,
        "headquarters": raw.get("headquarters") or None,
        "origin_country": raw.get("origin_country") or None,
        "parent": {"tmdb_id": parent.get("id"), "name": parent.get("name")} if parent.get("id") else None,
        "homepage": raw.get("homepage") or None,
        "departments": ["Production"],
        "credits": await cards(found, fetch_missing=20),
        "monitor": row,
        "studio": raw.get("name") or None,
    }


IMDB_PERSON = regex.compile(r"^(?:https?://(?:www\.)?imdb\.com/name/)?(nm\d{5,10})/?$", regex.IGNORECASE)


async def search(term: str) -> dict[str, list[dict[str, Any]]]:
    """People and studios by name, or a person by IMDb id (nm0000116, or the IMDb page's address)."""
    term = term.strip()
    if not term:
        return {"people": [], "companies": []}
    tmdb = await metadata_service.client()
    imdb = IMDB_PERSON.match(term)
    if imdb:
        found = await tmdb.find(imdb.group(1).lower(), "imdb_id")
        return {"people": [_person_result(p) for p in found.get("person_results") or []], "companies": []}
    people, companies = await asyncio.gather(tmdb.search_people(term), tmdb.search_companies(term))
    return {
        "people": [_person_result(p) for p in (people.get("results") or [])[:12]],
        "companies": [{"kind": "company", "tmdb_id": c["id"], "name": c.get("name") or "", "image_path": c.get("logo_path"), "origin_country": c.get("origin_country") or None} for c in (companies.get("results") or [])[:8]],
    }


def _person_result(p: dict[str, Any]) -> dict[str, Any]:
    known = [k.get("title") or k.get("name") for k in p.get("known_for") or [] if k.get("title") or k.get("name")]
    return {"kind": "person", "tmdb_id": p["id"], "name": p.get("name") or "", "image_path": p.get("profile_path"), "known_for": p.get("known_for_department") or None, "known_titles": known[:3]}


def monitored(db: Session) -> list[dict[str, Any]]:
    rows = db.query(MonitoredPersonRow).order_by(MonitoredPersonRow.name).all()
    return [r for r in (resource(row) for row in rows) if r is not None]


# -- monitoring ----------------------------------------------------------------------------------------------------


def save(db: Session, kind: Kind, tmdb_id: int, body: dict[str, Any]) -> MonitoredPersonRow:
    """Set someone up: whether they're monitored and what their titles are added with. A monitored person needs a
    root folder for each kind of title it adds; profiles may be None (added without one: managed by hand)."""
    errors = []
    monitored_ = bool(body.get("monitored", True))
    movies, series = bool(body.get("movies", True)), bool(body.get("series", False))
    departments = [d for d in body.get("departments") or [] if isinstance(d, str)]
    if kind == "company":
        departments = ["Production"]
    for field_name, media_type in (("movie_quality_profile_id", "movie"), ("tv_quality_profile_id", "tv")):
        profile_id = body.get(field_name)
        if profile_id is not None:
            profile = db.get(QualityProfileRow, profile_id)
            if profile is None or profile.media_type != media_type:
                errors.append({"field": field_name, "message": "Quality profile does not exist"})
    roots = {media_type: rootfolders.all_rows(db, media_type) for media_type in ("movie", "tv")}
    movie_root = str(body.get("movie_root_folder_path") or "").strip().rstrip("\\/")
    tv_root = str(body.get("tv_root_folder_path") or "").strip().rstrip("\\/")
    if monitored_:
        if not departments:
            errors.append({"field": "departments", "message": "Choose at least one kind of credit"})
        if not movies and not series:
            errors.append({"field": "movies", "message": "Choose movies, series or both"})
        for on, root, field_name, media_type in ((movies, movie_root, "movie_root_folder_path", "movie"), (series, tv_root, "tv_root_folder_path", "tv")):
            if not on:
                continue
            if not root:
                errors.append({"field": field_name, "message": "Root folder was not provided"})
            elif not any(path_equals(r.path, root) for r in roots[media_type]):
                errors.append({"field": field_name, "message": "Root folder does not exist"})
    availability = str(body.get("minimum_availability") or "released")
    if availability not in MINIMUM_AVAILABILITY:
        errors.append({"field": "minimum_availability", "message": "Unknown minimum availability"})
    min_year = body.get("min_year")
    min_rating = body.get("min_rating")
    if min_year is not None and not (1870 <= int(min_year) <= 2200):
        errors.append({"field": "min_year", "message": "Year out of range"})
    if min_rating is not None and not (0 <= float(min_rating) <= 10):
        errors.append({"field": "min_rating", "message": "Rating is 0 to 10"})
    if errors:
        raise PeopleValidationError(errors)
    row = _row(db, kind, tmdb_id)
    if row is None:
        row = MonitoredPersonRow(kind=kind, tmdb_id=tmdb_id, added=utcnow(), added_titles=[], excluded=[])
        db.add(row)
    row.name = str(body.get("name") or row.name or "")[:512]
    row.image_path = body.get("image_path") or row.image_path
    row.monitored = monitored_
    row.departments = departments
    row.movies, row.series = movies, series
    row.movie_quality_profile_id = body.get("movie_quality_profile_id")
    row.movie_root_folder_path = movie_root
    row.minimum_availability = availability
    row.tv_quality_profile_id = body.get("tv_quality_profile_id")
    row.tv_root_folder_path = tv_root
    row.search_on_add = bool(body.get("search_on_add", True))
    row.tags = sorted({int(t) for t in body.get("tags") or []})
    row.min_year = int(min_year) if min_year is not None else None
    row.min_rating = float(min_rating) if min_rating is not None else None
    row.appearances = bool(body.get("appearances", False))
    if body.get("excluded") is not None:
        row.excluded = sorted({str(x) for x in body["excluded"]})
    db.flush()
    log.info("%s %s [%s] is %s", kind.capitalize(), row.name, tmdb_id, "monitored" if monitored_ else "not monitored")
    broker.publish("people.updated", {}, audience="admin")
    return row


def delete(db: Session, kind: Kind, tmdb_id: int) -> None:
    row = _row(db, kind, tmdb_id)
    if row is not None:
        db.delete(row)
        broker.publish("people.updated", {}, audience="admin")


def _options(row: MonitoredPersonRow) -> Options:
    return Options(departments=list(row.departments or []), movies=row.movies, series=row.series, min_year=row.min_year, min_rating=row.min_rating, appearances=row.appearances)


async def candidates(kind: Kind, tmdb_id: int, options: Options) -> list[Credit]:
    """What monitoring would consider: every wanted credit (or studio title), library or not."""
    tmdb = await metadata_service.client()
    today = datetime.now().date()
    if kind == "person":
        return wanted(credits(await tmdb.person(tmdb_id)), options, today)
    return await company_titles(tmdb, tmdb_id, options, today)


def _library(db: Session, found: list[Credit]) -> set[str]:
    out: set[str] = set()
    for media_type, meta_model, row_model, column in (("movie", MovieMetadataRow, MovieRow, MovieRow.movie_metadata_id), ("tv", SeriesMetadataRow, SeriesRow, SeriesRow.series_metadata_id)):
        ids = [c.tmdb_id for c in found if c.media_type == media_type]
        if ids:
            rows = db.query(meta_model.tmdb_id).join(row_model, column == meta_model.id).filter(meta_model.tmdb_id.in_(ids))
            out |= {key(media_type, i) for (i,) in rows}
    return out


async def preview(kind: Kind, tmdb_id: int, options: Options) -> dict[str, Any]:
    """What monitoring with these options adds now: the titles not in the library and not excluded."""
    found = await candidates(kind, tmdb_id, options)
    excluded = await db_call(lambda db: set((_row(db, kind, tmdb_id) or MonitoredPersonRow(excluded=[])).excluded or []))
    have = await db_call(lambda db: _library(db, found))
    new = [c for c in found if key(c.media_type, c.tmdb_id) not in have | excluded]
    return {
        "total": len(found),
        "in_library": len([c for c in found if key(c.media_type, c.tmdb_id) in have]),
        "to_add": len(new),
        "titles": [{"media_type": c.media_type, "tmdb_id": c.tmdb_id, "title": c.title, "year": c.year, "poster_path": c.poster_path} for c in new[:60]],
    }


def _add_one(db: Session, row_id: int, media_type: str, tmdb_id: int) -> tuple[str, int, str] | str | None:
    """One title with the person's options: (media type, library id, its name), a reason it couldn't be added, or
    None when there's nothing to do (monitoring was turned off meanwhile, or it's in the library)."""
    from mastarr.movies import service as movies
    from mastarr.tv import service as tv

    row = db.get(MonitoredPersonRow, row_id)
    if row is None or not row.monitored or key(media_type, tmdb_id) in (row.excluded or []):
        return None
    meta_model = MovieMetadataRow if media_type == "movie" else SeriesMetadataRow
    metadata = db.query(meta_model).filter_by(tmdb_id=tmdb_id).one_or_none()
    if metadata is None:
        return None
    name = f"{metadata.title} ({metadata.year})" if metadata.year else metadata.title
    try:
        if media_type == "movie":
            if db.query(MovieRow.id).filter_by(movie_metadata_id=metadata.id).first() is not None:
                return None
            added = movies.add_movie(
                db,
                tmdb_id=tmdb_id,
                quality_profile_id=row.movie_quality_profile_id,
                root_folder_path=row.movie_root_folder_path,
                monitored=True,
                minimum_availability=row.minimum_availability,
                tags=list(row.tags or []),
                search_for_movie=row.search_on_add,
            )
        else:
            if db.query(SeriesRow.id).filter_by(series_metadata_id=metadata.id).first() is not None:
                return None
            added = tv.add_series(
                db,
                tmdb_id=tmdb_id,
                quality_profile_id=row.tv_quality_profile_id,
                root_folder_path=row.tv_root_folder_path,
                monitored=True,
                tags=list(row.tags or []),
                monitor="all",
                search_for_missing_episodes=row.search_on_add,
            )
    except (movies.MovieValidationError, tv.SeriesValidationError) as e:
        return f"{name}: " + "; ".join(err.get("message", "") for err in e.errors)
    row.added_titles = sorted({*(row.added_titles or []), key(media_type, tmdb_id)})
    return media_type, added.id, name


def _synced(db: Session, row_id: int, name: str | None, image: str | None) -> None:
    row = db.get(MonitoredPersonRow, row_id)
    if row is not None:
        row.last_sync = utcnow()
        row.name = name or row.name
        row.image_path = image or row.image_path


def _followed_rows(db: Session, wanted_ids: list[int]) -> list[tuple[int, Kind, int, str, Options, set[str], bool, list[str] | None]]:
    query = db.query(MonitoredPersonRow).order_by(MonitoredPersonRow.name)
    return [
        (r.id, r.kind, r.tmdb_id, r.name, _options(r), set(r.excluded or []), r.monitored, None if r.notified_titles is None else list(r.notified_titles))  # type: ignore[misc]
        for r in query
        if not wanted_ids or r.id in wanted_ids
    ]


def _notified(db: Session, row_id: int, titles: list[str]) -> None:
    row = db.get(MonitoredPersonRow, row_id)
    if row is not None:
        row.notified_titles = sorted(set(titles))


def _page(kind: str, tmdb_id: int) -> str:
    return f"/person/{tmdb_id}" if kind == "person" else f"/company/{tmdb_id}"


async def sync(body: dict[str, Any]) -> str:
    """For each followed person and studio (`ids`: monitored_people ids, else everyone): monitored, add what they have
    out that isn't in the library (the scheduled run tells the admins what it added); followed only, tell the admins
    what they have newly out that isn't in the library (the first check only notes what's out already)."""
    rows = await db_call(lambda db: _followed_rows(db, [int(i) for i in body.get("ids") or []]))
    if not rows:
        return "No followed people or studios"
    tmdb = await metadata_service.client()
    country = await db_call(metadata_service.certification_country)
    added: list[tuple[str, int, str]] = []
    told = 0
    failures: list[str] = []
    for row_id, kind, tmdb_id, name, options, excluded, monitored_, notified in rows:
        try:
            found = await candidates(kind, tmdb_id, options)
            image = None
            if kind == "person":
                raw = await tmdb.person(tmdb_id)
                name, image = raw.get("name") or name, raw.get("profile_path")
        except TmdbNotFoundError:
            log.error("%s '%s' (TMDb %s) was not found, it may have been removed from The Movie Database.", kind.capitalize(), name, tmdb_id)
            continue
        except TmdbError as e:
            failures.append(f"{name}: TMDB: {e}")
            continue
        have = await db_call(lambda db, f=found: _library(db, f))
        if not monitored_:
            out = [c for c in found if key(c.media_type, c.tmdb_id) not in have | excluded]
            new = [c for c in out if notified is not None and key(c.media_type, c.tmdb_id) not in notified]
            if new:
                told += len(new)
                shown = ", ".join(f"{c.title} ({c.year})" if c.year else c.title for c in new[:10]) + (f" and {len(new) - 10} more" if len(new) > 10 else "")
                await notifications.alert(ALERT_KIND, f"New from {name}", f"Out now: {shown}.", level="info", link=_page(kind, tmdb_id))
            seen = [*(notified or []), *(key(c.media_type, c.tmdb_id) for c in out)]
            await db_call(lambda db, r=row_id, t=seen: _notified(db, r, t))
            await db_call(lambda db, r=row_id, n=name, i=image: _synced(db, r, n, i))
            continue
        todo = [c for c in found if key(c.media_type, c.tmdb_id) not in have | excluded][:MAX_ADDS]
        for c in todo:
            try:
                await lookup.fetch(tmdb, c.media_type, c.tmdb_id, country, full=True)  # type: ignore[arg-type]
            except TmdbError as e:
                failures.append(f"{c.title}: TMDB: {e}")
                continue
            result = await db_call(lambda db, r=row_id, t=c.media_type, i=c.tmdb_id: _add_one(db, r, t, i))
            if isinstance(result, str):
                failures.append(result)
            elif result is not None:
                log.info("Added %s from %s", result[2], name)
                added.append(result)
        await db_call(lambda db, r=row_id, n=name, i=image: _synced(db, r, n, i))
    movie_ids = [i for t, i, _ in added if t == "movie"]
    series_ids = [i for t, i, _ in added if t == "tv"]
    if movie_ids:
        commands.push("refresh_movie", {"movie_ids": movie_ids}, trigger="system")
    if series_ids:
        commands.push("refresh_series", {"series_ids": series_ids}, trigger="system")
    broker.publish("people.updated", {}, audience="admin")
    names = ", ".join(n for _, _, n in added[:10]) + (f" and {len(added) - 10} more" if len(added) > 10 else "")
    if added and body.get("scheduled"):
        await notifications.alert(ALERT_KIND, "Added titles from people you follow", f"New from monitored people and studios: {names}.", level="info", link=_added_link(movie_ids, series_ids))
    if failures:
        log.warning("Couldn't add titles from people and studios: %s", "; ".join(failures[:20]))
        await notifications.alert(ALERT_KIND, "Couldn't add titles from people and studios", "; ".join(failures[:10]), link="/people")
    counted = f"{len(added)} title{'' if len(added) == 1 else 's'} added from {len(rows)} {'person or studio' if len(rows) == 1 else 'people and studios'}"
    if told:
        counted += f", {told} new title{'' if told == 1 else 's'} to tell you about"
    return counted + (f", {len(failures)} couldn't be" if failures else "")


def _added_link(movie_ids: list[int], series_ids: list[int]) -> str:
    """Where the alert opens: the one title added, else the library newest first (movies when both)."""
    if len(movie_ids) + len(series_ids) == 1:
        return f"/movies/{movie_ids[0]}" if movie_ids else f"/tv/{series_ids[0]}"
    return "/movies?sort=added&dir=desc" if movie_ids else "/tv?sort=added&dir=desc"


def note_added(db: Session, media_type: str, tmdb_id: int) -> None:
    """A title you add yourself comes off every excluded list."""
    name = key(media_type, tmdb_id)
    for row in db.query(MonitoredPersonRow):
        if name in (row.excluded or []):
            row.excluded = [x for x in row.excluded if x != name]


def note_deleted(db: Session, media_type: str, tmdb_id: int) -> None:
    """A title monitoring added and you deleted isn't added again (Radarr's import list exclusion)."""
    name = key(media_type, tmdb_id)
    for row in db.query(MonitoredPersonRow).filter(MonitoredPersonRow.monitored.is_(True)):
        if name in (row.added_titles or []) and name not in (row.excluded or []):
            row.excluded = sorted([*(row.excluded or []), name])


async def _task() -> None:
    await sync({"scheduled": True})


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    commands.register(TASK, "Add titles from monitored people and studios", sync, live="Adding titles from monitored people and studios")
    scheduler.register(TASK, "Add new titles from monitored people and studios", schedules.interval(TASK), _task, live="Adding titles from monitored people and studios")


@health.register
def people_root_folder_check(db: Session) -> list[HealthResult]:
    """Like MovieCollectionRootFolderCheck: a monitored person's root folders must exist."""
    roots = {media_type: rootfolders.all_rows(db, media_type) for media_type in ("movie", "tv")}
    missing: dict[str, list[str]] = {}
    for row in db.query(MonitoredPersonRow).filter(MonitoredPersonRow.monitored.is_(True)).order_by(MonitoredPersonRow.name):
        for on, path, media_type in ((row.movies, row.movie_root_folder_path, "movie"), (row.series, row.tv_root_folder_path, "tv")):
            if not on:
                continue
            if path in missing:
                missing[path].append(row.name)
            elif not path.strip() or not any(path_equals(r.path, path) for r in roots[media_type]) or not disk.folder_exists(path):
                missing[path] = [row.name]
    if not missing:
        return []
    info = " | ".join(f"{path} ({', '.join(names)})" for path, names in missing.items())
    return [HealthResult("MonitoredPeopleRootFolderCheck", HealthType.ERROR, f"Missing root folder for monitored people and studios: {info}", "/people")]
