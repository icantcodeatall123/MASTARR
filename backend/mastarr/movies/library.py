"""Loading library movies as domain objects, and Radarr's MovieService lookups.

Ported from Radarr src/NzbDrone.Core/Movies/{MovieService,MovieRepository,QueryExtensions}.cs (FindByImdbId,
FindByTmdbId, FindByTitleCandidates, FindByTitle, AllWithYear) and Parser/RomanNumerals/*. `MovieLibrary` wraps one
database session and caches profiles and custom formats for the duration of a pass (an RSS sync, an import).
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from mastarr.customformats import service as customformats
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions import profile as profiles
from mastarr.decisions.movie.models import Movie, MovieFile, MovieMetadata, MovieStatusType
from mastarr.models import AlternativeTitleRow, MovieFileRow, MovieMetadataRow, MovieRow, QualityProfileRow
from mastarr.parser.movie.languages import IsoLanguages, Language
from mastarr.parser.movie.parser import clean_movie_title
from mastarr.parser.movie.qualities import QualityModel

MINIMUM_AVAILABILITY = {
    "tba": MovieStatusType.TBA,
    "announced": MovieStatusType.Announced,
    "inCinemas": MovieStatusType.InCinemas,
    "released": MovieStatusType.Released,
}


class MultipleMoviesFoundError(Exception):
    """MultipleMoviesFoundException."""


# -- RomanNumeralParser -------------------------------------------------------------------------------------

_ROMAN = ((1000, "M"), (900, "CM"), (500, "D"), (400, "CD"), (100, "C"), (90, "XC"), (50, "L"), (40, "XL"), (10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I"))


def to_roman(number: int) -> str:
    """RomanNumeral.ToRomanNumeral."""
    out = []
    for value, letters in _ROMAN:
        while number >= value:
            out.append(letters)
            number -= value
    return "".join(out)


# GetArabicRomanNumeralsMapping(): 1..20, in order (the replacements below depend on it).
ARABIC_ROMAN_NUMERALS: list[tuple[str, str]] = [(str(n), to_roman(n)) for n in range(1, 21)]


# -- conversions --------------------------------------------------------------------------------------------


def _at(value: Any) -> datetime | None:
    return datetime(value.year, value.month, value.day, tzinfo=UTC) if value else None


def metadata_from_row(row: MovieMetadataRow) -> MovieMetadata:
    iso = IsoLanguages.find(row.original_language) if row.original_language else None
    status = {"tba": MovieStatusType.TBA, "announced": MovieStatusType.Announced, "inCinemas": MovieStatusType.InCinemas, "released": MovieStatusType.Released}
    return MovieMetadata(
        tmdb_id=row.tmdb_id,
        imdb_id=row.imdb_id,
        title=row.title,
        year=row.year or 0,
        runtime=row.runtime or 0,
        in_cinemas=_at(row.in_cinemas),
        physical_release=_at(row.physical_release),
        digital_release=_at(row.digital_release),
        original_language=iso.language if iso else Language.Unknown,
        spoken_languages=row.spoken_languages,
        original_title=row.original_title,
        clean_title=row.clean_title,
        certification=row.certification,
        collection_title=row.collection_title,
        status=status.get(row.status, MovieStatusType.TBA),
        secondary_year=row.secondary_year,
    )


def file_from_row(row: MovieFileRow, movie_path: str | None = None) -> MovieFile:
    import os

    return MovieFile(
        id=row.id,
        movie_id=row.movie_id,
        quality=QualityModel.from_dict(row.quality) if row.quality else None,
        languages=[Language.find_by_id(i) for i in row.languages or []],
        release_group=row.release_group,
        edition=row.edition,
        size=row.size or 0,
        indexer_flags=row.indexer_flags or 0,
        scene_name=row.scene_name,
        relative_path=row.relative_path,
        original_file_path=row.original_file_path,
        date_added=row.date_added,
        path=os.path.join(movie_path, row.relative_path) if movie_path else None,
        media_info=row.media_info,
    )


class MovieLibrary:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._formats: list[CustomFormat] | None = None
        self._profiles: dict[int, profiles.QualityProfile] = {}
        # filled by preload() for list views: one query each instead of one per movie
        self._alternative_titles: dict[int, list[str]] | None = None
        self._files: dict[int, MovieFileRow] | None = None
        self._subtitles: dict[int, list[str]] | None = None

    def preload(self) -> MovieLibrary:
        """Load every alternative title and movie file at once (the identity map only holds rows weakly)."""
        titles: dict[int, list[str]] = {}
        for metadata_id, clean_title in self.db.query(AlternativeTitleRow.movie_metadata_id, AlternativeTitleRow.clean_title):
            titles.setdefault(metadata_id, []).append(clean_title)
        self._alternative_titles = titles
        self._files = {f.id: f for f in self.db.query(MovieFileRow)}
        return self

    def subtitle_languages(self, movie_file_id: int) -> list[str]:
        """The languages of the subtitle files next to a movie file ("en", "fr"), loaded once for every file."""
        if self._subtitles is None:
            from mastarr.models import SubtitleFileRow
            from mastarr.subtitles.service import _code_from_name

            self._subtitles = {}
            for file_id, relative in self.db.query(SubtitleFileRow.movie_file_id, SubtitleFileRow.relative_path).filter(SubtitleFileRow.movie_file_id.is_not(None)):
                code = _code_from_name(relative)
                if code and code not in self._subtitles.setdefault(file_id, []):
                    self._subtitles[file_id].append(code)
        return self._subtitles.get(movie_file_id, [])

    def formats(self) -> list[CustomFormat]:
        if self._formats is None:
            self._formats = customformats.load(self.db, "movie")
        return self._formats

    def profile(self, profile_id: int | None) -> profiles.QualityProfile:
        profile_id = profile_id or 0
        if profile_id == 0 and 0 not in self._profiles:
            from mastarr.profiles import no_profile

            self._profiles[0] = profiles.from_row(no_profile("movie"), self.formats())
        if profile_id not in self._profiles:
            row = self.db.get(QualityProfileRow, profile_id)
            if row is None:
                raise LookupError(f"Quality profile {profile_id} not found")
            self._profiles[profile_id] = profiles.from_row(row, self.formats())
        return self._profiles[profile_id]

    def to_domain(self, row: MovieRow, metadata: MovieMetadataRow | None = None) -> Movie:
        metadata = metadata or self.db.get(MovieMetadataRow, row.movie_metadata_id)
        assert metadata is not None
        meta = metadata_from_row(metadata)
        if self._alternative_titles is not None:
            meta.alternative_titles = list(self._alternative_titles.get(metadata.id, []))
        else:
            meta.alternative_titles = [t for (t,) in self.db.query(AlternativeTitleRow.clean_title).filter_by(movie_metadata_id=metadata.id)]
        movie = Movie(
            id=row.id,
            monitored=row.monitored,
            quality_profile=self.profile(row.quality_profile_id),
            minimum_availability=MINIMUM_AVAILABILITY.get(row.minimum_availability, MovieStatusType.Released),
            tags=set(row.tags or []),
            movie_file_id=row.movie_file_id or 0,
            metadata=meta,
            path=row.path,
            root_folder_path=row.root_folder_path,
            quality_profile_id=row.quality_profile_id or 0,
            has_profile=row.quality_profile_id is not None,
            movie_metadata_id=row.movie_metadata_id,
            added=row.added,
            last_search_time=row.last_search_time,
        )
        if movie.movie_file_id:
            file_row = self._files.get(movie.movie_file_id) if self._files is not None else self.db.get(MovieFileRow, movie.movie_file_id)
            movie.movie_file = file_from_row(file_row, row.path) if file_row is not None else None
            if movie.movie_file is None:
                movie.movie_file_id = 0
        return movie

    def get(self, movie_id: int) -> Movie | None:
        row = self.db.get(MovieRow, movie_id)
        return self.to_domain(row) if row is not None else None

    def all(self) -> list[Movie]:
        rows = self.db.query(MovieRow, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).all()
        return [self.to_domain(m, meta) for m, meta in rows]

    # -- MovieService lookups --------------------------------------------------------------------------

    def find_by_imdb_id(self, imdb_id: str) -> Movie | None:
        row = self.db.query(MovieRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.imdb_id == imdb_id).first()
        return self.to_domain(row) if row is not None else None

    def find_by_tmdb_id(self, tmdb_id: int) -> Movie | None:
        row = self.db.query(MovieRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.tmdb_id == tmdb_id).first()
        return self.to_domain(row) if row is not None else None

    def find_by_titles(self, titles: list[str]) -> list[Movie]:
        """MovieRepository.FindByTitles: by clean title, clean original title, or alternative title."""
        distinct = list(dict.fromkeys(titles))
        if not distinct:
            return []
        rows = (
            self.db.query(MovieRow, MovieMetadataRow)
            .join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id)
            .filter(or_(MovieMetadataRow.clean_title.in_(distinct), MovieMetadataRow.clean_original_title.in_(distinct)))
            .all()
        )
        alt_ids = {i for (i,) in self.db.query(AlternativeTitleRow.movie_metadata_id).filter(AlternativeTitleRow.clean_title.in_(distinct))}
        if alt_ids:
            rows += self.db.query(MovieRow, MovieMetadataRow).join(MovieMetadataRow, MovieRow.movie_metadata_id == MovieMetadataRow.id).filter(MovieMetadataRow.id.in_(alt_ids)).all()
        seen: dict[int, Movie] = {}
        for movie_row, meta in rows:
            if movie_row.id not in seen:
                seen[movie_row.id] = self.to_domain(movie_row, meta)
        return list(seen.values())

    def find_by_title_candidates(self, titles: list[str]) -> tuple[list[Movie], list[str]]:
        lookup_titles: list[str] = []
        other_titles: list[str] = []
        for title in titles:
            clean = (clean_movie_title(title) or "").lower()
            roman_title = arabic_title = clean
            for arabic, roman in ARABIC_ROMAN_NUMERALS:
                roman_title = roman_title.replace(arabic, roman)
                arabic_title = arabic_title.replace(roman, arabic)
            roman_title = roman_title.lower()
            other_titles += [arabic_title, roman_title]
            lookup_titles += [clean, arabic_title, roman_title]
        return self.find_by_titles(lookup_titles), other_titles

    def find_by_title(self, titles: list[str], year: int | None, other_titles: list[str], candidates: list[Movie]) -> Movie | None:
        clean_titles = {(clean_movie_title(t) or "").lower() for t in titles}

        def with_year(items: list[Movie]) -> list[Movie]:
            # QueryExtensions.AllWithYear
            return [m for m in items if year is None or m.year == year or m.metadata.secondary_year == year]

        result = with_year([m for m in candidates if m.metadata.clean_title in clean_titles or m.metadata.clean_original_title in clean_titles])
        if not result:
            result = with_year([m for m in candidates if m.metadata.clean_title in other_titles])
        if not result:
            result = with_year([m for m in candidates if any(t in clean_titles or t in other_titles for t in m.metadata.alternative_titles)])
        # TODO(ref): translations aren't stored, so Radarr's translated-title pass is skipped.
        if not result:
            return None
        if len(result) == 1:
            return result[0]
        raise MultipleMoviesFoundError(f"Expected one movie, but found {len(result)}. Matching movies: {','.join(str(m) for m in result)}")

    def find_by_title_text(self, title: str) -> Movie | None:
        """FindByTitle(string title)."""
        candidates, other_titles = self.find_by_title_candidates([title])
        return self.find_by_title([title], None, other_titles, candidates)
