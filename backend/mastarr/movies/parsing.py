"""Matching parsed releases and file names to library movies.

Ported from Radarr src/NzbDrone.Core/Parser/ParsingService.cs (GetMovie, Map, FindMovie, TryGetMovieBy*,
ParseMinimalPathMovieInfo). The movie lookups are `MovieLibrary`'s (MovieService).
TODO(ref): translated titles aren't stored, so search-criteria matching uses the title, original title and
alternative titles only.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from enum import Enum

from mastarr.decisions.core import SearchCriteria
from mastarr.decisions.movie.models import Movie
from mastarr.movies.library import ARABIC_ROMAN_NUMERALS, MovieLibrary
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie.parser import ParsedMovieInfo, clean_movie_title

log = logging.getLogger(__name__)


class MovieMatchType(Enum):
    Unknown = 0
    Title = 1
    Alias = 2
    Id = 3


@dataclass
class FindMovieResult:
    movie: Movie
    match_type: MovieMatchType


class ParsingService:
    def __init__(self, library: MovieLibrary) -> None:
        self.library = library

    def get_movie(self, title: str) -> Movie | None:
        parsed = movie_parser.parse_movie_title(title)
        if parsed is None:
            return self.library.find_by_title_text(title)
        result = self._by_title_and_or_year(parsed)
        return result.movie if result is not None else None

    def map(self, parsed: ParsedMovieInfo, imdb_id: str | None, tmdb_id: int, criteria: SearchCriteria | None = None) -> tuple[Movie | None, MovieMatchType]:
        """Map(parsedMovieInfo, imdbId, tmdbId, searchCriteria): the movie and how it matched."""
        match = self._find_movie(parsed, imdb_id, tmdb_id, criteria)
        return (match.movie, match.match_type) if match is not None else (None, MovieMatchType.Unknown)

    def _find_movie(self, parsed: ParsedMovieInfo, imdb_id: str | None, tmdb_id: int, criteria: SearchCriteria | None) -> FindMovieResult | None:
        result = None
        if imdb_id and imdb_id.strip() and imdb_id != "0":
            result = self._by_imdb_id(parsed, imdb_id)
        if result is None and tmdb_id > 0:
            result = self._by_tmdb_id(parsed, tmdb_id)
        if result is None:
            if criteria is not None and criteria.movie is not None:
                result = self._by_search_criteria(parsed, imdb_id, tmdb_id, criteria)
            else:
                result = self._by_title_and_or_year(parsed)
        if result is None:
            log.debug("No matching movie for titles '%s (%s)'", ", ".join(parsed.movie_titles), parsed.year)
        return result

    @staticmethod
    def _year_matches(parsed: ParsedMovieInfo, movie: Movie) -> bool:
        return parsed.year < 1800 or movie.metadata.year == parsed.year or movie.metadata.secondary_year == parsed.year

    def _by_imdb_id(self, parsed: ParsedMovieInfo, imdb_id: str) -> FindMovieResult | None:
        movie = self.library.find_by_imdb_id(imdb_id)
        # Should fix practically all problems, where indexer is shite at adding correct imdbids to movies.
        if movie is not None and self._year_matches(parsed, movie):
            return FindMovieResult(movie, MovieMatchType.Id)
        return None

    def _by_tmdb_id(self, parsed: ParsedMovieInfo, tmdb_id: int) -> FindMovieResult | None:
        movie = self.library.find_by_tmdb_id(tmdb_id)
        if movie is not None and self._year_matches(parsed, movie):
            return FindMovieResult(movie, MovieMatchType.Id)
        return None

    def _by_title_and_or_year(self, parsed: ParsedMovieInfo) -> FindMovieResult | None:
        candidates, other_titles = self.library.find_by_title_candidates(parsed.movie_titles)
        year = parsed.year if parsed.year > 1800 else None
        movie = self.library.find_by_title(parsed.movie_titles, year, other_titles, candidates)
        return FindMovieResult(movie, MovieMatchType.Title) if movie is not None else None

    @staticmethod
    def _by_search_criteria(parsed: ParsedMovieInfo, imdb_id: str | None, tmdb_id: int, criteria: SearchCriteria) -> FindMovieResult | None:
        movie: Movie = criteria.movie
        possible_titles = [movie.metadata.clean_title or ""]
        if movie.metadata.clean_original_title:
            possible_titles.append(movie.metadata.clean_original_title)
        possible_titles += movie.metadata.alternative_titles
        clean_titles = [clean_movie_title(t) or "" for t in parsed.movie_titles]

        def matches(pt: str) -> bool:
            if pt in clean_titles:
                return True
            return any(
                pt.replace(arabic, roman.lower()) in clean_titles or any(t.replace(arabic, roman.lower()) == pt for t in clean_titles)
                for arabic, roman in ARABIC_ROMAN_NUMERALS
            )

        if any(matches(pt) for pt in possible_titles) and ParsingService._year_matches(parsed, movie):
            return FindMovieResult(movie, MovieMatchType.Title)
        if tmdb_id > 0 and tmdb_id == movie.metadata.tmdb_id:
            return FindMovieResult(movie, MovieMatchType.Id)
        if imdb_id and imdb_id.strip() and imdb_id == movie.metadata.imdb_id:
            return FindMovieResult(movie, MovieMatchType.Id)
        return None
