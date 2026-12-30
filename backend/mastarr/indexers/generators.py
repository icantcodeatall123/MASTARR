"""Search criteria and Torznab request generation.

Ported from Radarr src/NzbDrone.Core/Indexers/Newznab/NewznabRequestGenerator.cs (movies),
Sonarr src/NzbDrone.Core/Indexers/Newznab/NewznabRequestGenerator.cs (TV),
IndexerPageableRequestChain.cs and IndexerSearch/Definitions/*.cs from both.

A request keeps the C# query fragment (`parameters`, already escaped the way Radarr/Sonarr build it) so
Torznab URLs come out byte-for-byte the same. TorrentLeech decodes the same fragment into Prowlarr
search criteria, which is what Prowlarr does when Radarr or Sonarr query it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date
from enum import IntFlag
from typing import Literal
from urllib.parse import parse_qsl

import regex

from mastarr.indexers.parse_util import escape_data_string, web_url_encode
from mastarr.parser.common import distinct, remove_accent
from mastarr.parser.common import remove_diacritics

MediaType = Literal["movie", "tv"]


# -- requests ----------------------------------------------------------------------------------------


@dataclass(frozen=True)
class IndexerRequest:
    search_type: str  # search | movie | tvsearch
    categories: tuple[int, ...]
    parameters: str = ""  # "&imdbid=0133093&season=1" (escaped, C# format)
    offset: int | None = None
    limit: int | None = None

    def query(self) -> list[tuple[str, str]]:
        """The fragment decoded the way ASP.NET reads a query string ('+' is a space)."""
        return parse_qsl(self.parameters.lstrip("&"), keep_blank_values=True)

    def param(self, name: str) -> str | None:
        return next((v for k, v in self.query() if k == name), None)


class PageableRequest:
    """IndexerPageableRequest: a lazily generated sequence of pages; can be iterated more than once."""

    def __init__(self, factory: Callable[[], Iterable[IndexerRequest]]) -> None:
        self._factory = factory

    def __iter__(self) -> Iterator[IndexerRequest]:
        return iter(self._factory())

    def first(self) -> IndexerRequest | None:
        return next(iter(self), None)


class IndexerPageableRequestChain:
    def __init__(self) -> None:
        self._chains: list[list[PageableRequest]] = [[]]

    @property
    def tiers(self) -> int:
        return len(self._chains)

    def get_all_tiers(self) -> list[PageableRequest]:
        return [p for tier in self._chains for p in tier]

    def get_tier(self, index: int) -> list[PageableRequest]:
        return self._chains[index]

    def add(self, request: PageableRequest | None) -> None:
        if request is None:
            return
        self._chains[-1].append(request)

    def add_tier(self, request: PageableRequest | None = None) -> None:
        if self._chains[-1]:
            self._chains.append([])
        if request is not None:
            self.add(request)


# -- criteria ----------------------------------------------------------------------------------------


class SearchMode(IntFlag):
    """Sonarr SearchMode."""

    DEFAULT = 0
    SEARCH_ID = 1
    SEARCH_TITLE = 2


@dataclass
class MovieInfo:
    title: str
    year: int = 0
    imdb_id: str | None = None  # tt0076759
    tmdb_id: int = 0


@dataclass
class SeriesInfo:
    title: str
    tvdb_id: int = 0
    imdb_id: str | None = None
    tv_rage_id: int = 0
    tv_maze_id: int = 0
    tmdb_id: int = 0
    series_type: str = "standard"  # standard | daily | anime


_SPECIAL_CHARACTER = regex.compile(r"['.`´‘’]", regex.IGNORECASE)
_NON_WORD = regex.compile(r"[\W]", regex.IGNORECASE)
_BEGINNING_THE = regex.compile(r"^the\s", regex.IGNORECASE)
_REPEATING_PLUS = regex.compile(r"\+{2,}")


def _clean_scene_title(title: str, strip: Callable[[str], str]) -> str:
    if title is None or not title.strip():
        raise ValueError("title must not be null or whitespace")
    clean = _BEGINNING_THE.sub("", title)
    clean = clean.replace("&", "and")
    clean = _SPECIAL_CHARACTER.sub("", clean)
    clean = _NON_WORD.sub("+", clean)
    # remove any repeating +s
    clean = _REPEATING_PLUS.sub("+", clean)
    clean = strip(clean)
    return clean.strip("+ ")


def movie_clean_scene_title(title: str) -> str:
    """Radarr SearchCriteriaBase.GetCleanSceneTitle (RemoveAccent)."""
    return _clean_scene_title(title, remove_accent)


def tv_clean_scene_title(title: str) -> str:
    """Sonarr SearchCriteriaBase.GetCleanSceneTitle (RemoveDiacritics)."""
    return _clean_scene_title(title, remove_diacritics)


@dataclass
class MovieSearchCriteria:
    movie: MovieInfo
    scene_titles: list[str] = field(default_factory=list)
    user_invoked_search: bool = False
    interactive_search: bool = False

    @property
    def clean_scene_titles(self) -> list[str]:
        return distinct([movie_clean_scene_title(t) for t in self.scene_titles])

    def __str__(self) -> str:
        return f"[{self.movie.title}]"


@dataclass
class TvSearchCriteriaBase:
    series: SeriesInfo
    scene_titles: list[str] = field(default_factory=list)
    search_mode: SearchMode = SearchMode.DEFAULT
    monitored_episodes_only: bool = False
    user_invoked_search: bool = False
    interactive_search: bool = False

    @property
    def clean_scene_titles(self) -> list[str]:
        return distinct([tv_clean_scene_title(t) for t in self.scene_titles])

    @property
    def all_scene_titles(self) -> list[str]:
        return distinct(self.scene_titles + self.clean_scene_titles)


@dataclass
class SingleEpisodeSearchCriteria(TvSearchCriteriaBase):
    season_number: int = 0
    episode_number: int = 0

    def __str__(self) -> str:
        return f"[{self.series.title} : S{self.season_number:02d}E{self.episode_number:02d}]"


@dataclass
class SeasonSearchCriteria(TvSearchCriteriaBase):
    season_number: int = 0

    def __str__(self) -> str:
        return f"[{self.series.title} : S{self.season_number:02d}]"


@dataclass
class DailyEpisodeSearchCriteria(TvSearchCriteriaBase):
    air_date: date = date(1, 1, 1)

    def __str__(self) -> str:
        return f"[{self.series.title} : {self.air_date:%Y-%m-%d}]"


@dataclass
class DailySeasonSearchCriteria(TvSearchCriteriaBase):
    year: int = 0

    def __str__(self) -> str:
        return f"[{self.series.title} : {self.year}]"


# -- capabilities ------------------------------------------------------------------------------------


@dataclass
class NewznabCategory:
    id: int
    name: str
    description: str = ""
    subcategories: list[NewznabCategory] = field(default_factory=list)


@dataclass
class NewznabCapabilities:
    """Radarr and Sonarr NewznabCapabilities merged (movie-search and tv-search both kept)."""

    default_page_size: int = 100
    max_page_size: int = 100
    supported_search_parameters: list[str] | None = field(default_factory=lambda: ["q"])
    supported_movie_search_parameters: list[str] | None = field(default_factory=lambda: ["q", "imdbid", "imdbtitle", "imdbyear"])
    # This should remain 'rid' for older newznab installs.
    supported_tv_search_parameters: list[str] | None = field(default_factory=lambda: ["q", "rid", "season", "ep"])
    movie_aggregate_id_search: bool = False
    tv_aggregate_id_search: bool = False
    # These should remain 'sphinx' for older newznab installs.
    text_search_engine: str = "sphinx"
    movie_text_search_engine: str = "sphinx"
    tv_text_search_engine: str = "sphinx"
    categories: list[NewznabCategory] = field(default_factory=list)


@dataclass
class GeneratorSettings:
    movie_categories: list[int] = field(default_factory=lambda: [2000, 2010, 2020, 2030, 2040, 2045, 2050, 2060])
    tv_categories: list[int] = field(default_factory=lambda: [5030, 5040])
    anime_categories: list[int] = field(default_factory=list)
    remove_year: bool = False
    anime_standard_format_search: bool = False


def _newsnabify_title(title: str) -> str:
    return escape_data_string(title.replace("+", " "))


TV_CATEGORY = 5000


def _with_parent_tv(categories: list[int]) -> list[int]:
    """Mastarr: a season search also asks for TV (5000) itself. Trackers file season packs under a category mapped to
    plain TV (TorrentLeech's "TV Boxsets"), which TV/SD, TV/HD and the like never expand to, so with the usual TV
    categories a season search found single episodes only and grabbed a season episode by episode."""
    return list(categories) if not categories or TV_CATEGORY in categories else [*categories, TV_CATEGORY]


def _newznabify_season_number(season_number: int) -> str:
    # Temporary workaround for NNTMux considering season=0 -> null. '00' should work on existing newznab indexers.
    return "00" if season_number == 0 else str(season_number)


class NewznabRequestGenerator:
    def __init__(self, settings: GeneratorSettings, capabilities: Callable[[], NewznabCapabilities], page_size: int = 100, max_pages: int = 30) -> None:
        self.settings = settings
        self._capabilities = capabilities
        self.page_size = page_size
        self.max_pages = max_pages

    @property
    def caps(self) -> NewznabCapabilities:
        return self._capabilities()

    # -- paging (GetPagedRequests) --

    def _paged(self, max_pages: int, categories: Iterable[int], search_type: str, parameters: str) -> PageableRequest:
        cats = tuple(distinct(list(categories)))
        page_size = self.page_size

        def pages() -> Iterator[IndexerRequest]:
            if not cats:
                return
            if page_size == 0:
                yield IndexerRequest(search_type, cats, parameters)
                return
            for page in range(max_pages):
                yield IndexerRequest(search_type, cats, parameters, page * page_size, page_size)

        return PageableRequest(pages)

    # -- Radarr -----------------------------------------------------------------------------------

    def get_recent_movie_requests(self) -> IndexerPageableRequestChain:
        chain = IndexerPageableRequestChain()
        caps = self.caps
        # Some indexers might forget to enable movie search, but normal search still works fine. Thus we force a normal search.
        if caps.supported_movie_search_parameters is not None:
            chain.add(self._paged(self.max_pages, self.settings.movie_categories, "movie", ""))
        elif caps.supported_search_parameters is not None:
            chain.add(self._paged(self.max_pages, self.settings.movie_categories, "search", ""))
        return chain

    def get_movie_search_requests(self, criteria: MovieSearchCriteria) -> IndexerPageableRequestChain:
        chain = IndexerPageableRequestChain()
        caps = self.caps
        movie = criteria.movie
        movie_params = caps.supported_movie_search_parameters
        supports_search = caps.supported_search_parameters is not None and "q" in caps.supported_search_parameters
        include_tmdb = movie_params is not None and "tmdbid" in movie_params and movie.tmdb_id > 0
        include_imdb = movie_params is not None and "imdbid" in movie_params and bool(movie.imdb_id and movie.imdb_id.strip())
        categories = self.settings.movie_categories

        if caps.movie_aggregate_id_search and (include_tmdb or include_imdb):
            ids = ""
            if include_tmdb:
                ids += f"&tmdbid={movie.tmdb_id}"
            if include_imdb:
                ids += f"&imdbid={movie.imdb_id[2:]}"  # type: ignore[index]
            chain.add(self._paged(self.max_pages, categories, "movie", ids))
        elif include_tmdb:
            chain.add(self._paged(self.max_pages, categories, "movie", f"&tmdbid={movie.tmdb_id}"))
        elif include_imdb:
            chain.add(self._paged(self.max_pages, categories, "movie", f"&imdbid={movie.imdb_id[2:]}"))  # type: ignore[index]

        if supports_search and movie.year > 0:
            chain.add_tier()
            query_titles = criteria.scene_titles if caps.text_search_engine == "raw" else criteria.clean_scene_titles
            for query_title in query_titles:
                search_query = query_title
                if not self.settings.remove_year:
                    search_query += f" {movie.year}"
                chain.add(self._paged(self.max_pages, categories, "search", f"&q={_newsnabify_title(search_query)}"))
        return chain

    # -- Sonarr -----------------------------------------------------------------------------------

    def _tv_param(self, name: str) -> bool:
        params = self.caps.supported_tv_search_parameters
        return params is not None and name in params

    @property
    def _supports_search(self) -> bool:
        params = self.caps.supported_search_parameters
        return params is not None and "q" in params

    @property
    def _supports_tv_text_searches(self) -> bool:
        return self._tv_param("q") or self._tv_param("title")

    @property
    def _supports_tv_id_searches(self) -> bool:
        return any(self._tv_param(p) for p in ("tvdbid", "imdbid", "rid", "tvmazeid", "tmdbid"))

    @property
    def _supports_episode_search(self) -> bool:
        return self._tv_param("season") and self._tv_param("ep")

    def get_recent_tv_requests(self) -> IndexerPageableRequestChain:
        chain = IndexerPageableRequestChain()
        caps = self.caps
        if caps.supported_tv_search_parameters is not None:
            chain.add(self._paged(self.max_pages, [*self.settings.tv_categories, *self.settings.anime_categories], "tvsearch", ""))
        elif caps.supported_search_parameters is not None:
            chain.add(self._paged(self.max_pages, self.settings.anime_categories, "search", ""))
        return chain

    def _search_categories(self, criteria: TvSearchCriteriaBase) -> list[int]:
        return list(self.settings.anime_categories) if criteria.series.series_type == "anime" else list(self.settings.tv_categories)

    def _tv_requests(self, criteria: TvSearchCriteriaBase, categories: list[int], parameters: str) -> IndexerPageableRequestChain:
        # Shared body of the SingleEpisode/Season/Daily/DailySeason overloads.
        chain = IndexerPageableRequestChain()
        if criteria.search_mode & SearchMode.SEARCH_ID or criteria.search_mode == SearchMode.DEFAULT:
            self._add_tv_id_requests(chain, categories, criteria, parameters)
        if criteria.search_mode & SearchMode.SEARCH_TITLE:
            self._add_title_requests(chain, categories, criteria, parameters)
        chain.add_tier()
        if criteria.search_mode == SearchMode.DEFAULT:
            self._add_title_requests(chain, categories, criteria, parameters)
        return chain

    def get_episode_search_requests(self, criteria: SingleEpisodeSearchCriteria) -> IndexerPageableRequestChain:
        if not self._supports_episode_search or not (self._supports_tv_text_searches or self._supports_tv_id_searches):
            return IndexerPageableRequestChain()
        return self._tv_requests(
            criteria,
            self._search_categories(criteria),
            f"&season={_newznabify_season_number(criteria.season_number)}&ep={criteria.episode_number}",
        )

    def get_season_search_requests(self, criteria: SeasonSearchCriteria) -> IndexerPageableRequestChain:
        if not self._tv_param("season") or not (self._supports_tv_text_searches or self._supports_tv_id_searches):
            return IndexerPageableRequestChain()
        return self._tv_requests(criteria, _with_parent_tv(self.settings.tv_categories), f"&season={_newznabify_season_number(criteria.season_number)}")

    def get_daily_search_requests(self, criteria: DailyEpisodeSearchCriteria) -> IndexerPageableRequestChain:
        if not self._supports_episode_search or not (self._supports_tv_text_searches or self._supports_tv_id_searches):
            return IndexerPageableRequestChain()
        d = criteria.air_date
        return self._tv_requests(criteria, self.settings.tv_categories, f"&season={d:%Y}&ep={d:%m}/{d:%d}")

    def get_daily_season_search_requests(self, criteria: DailySeasonSearchCriteria) -> IndexerPageableRequestChain:
        if not self._supports_episode_search or not (self._supports_tv_text_searches or self._supports_tv_id_searches):
            return IndexerPageableRequestChain()
        return self._tv_requests(criteria, self.settings.tv_categories, f"&season={criteria.year}")

    # TODO(ref): Sonarr AnimeEpisode/AnimeSeason/SpecialEpisode search requests come with anime and
    # special-episode support (deferred in the spec).

    def _add_tv_id_requests(self, chain: IndexerPageableRequestChain, categories: list[int], criteria: TvSearchCriteriaBase, parameters: str) -> None:
        s = criteria.series
        include_tvdb = self._tv_param("tvdbid") and s.tvdb_id > 0
        include_imdb = self._tv_param("imdbid") and bool(s.imdb_id and s.imdb_id.strip())
        include_rage = self._tv_param("rid") and s.tv_rage_id > 0
        include_maze = self._tv_param("tvmazeid") and s.tv_maze_id > 0
        include_tmdb = self._tv_param("tmdbid") and s.tmdb_id > 0

        if self.caps.tv_aggregate_id_search and (include_tvdb or include_rage or include_maze or include_tmdb):
            ids = ""
            if include_tvdb:
                ids += f"&tvdbid={s.tvdb_id}"
            if include_imdb:
                ids += f"&imdbid={s.imdb_id}"
            if include_rage:
                ids += f"&rid={s.tv_rage_id}"
            if include_maze:
                ids += f"&tvmazeid={s.tv_maze_id}"
            if include_tmdb:
                ids += f"&tmdbid={s.tmdb_id}"
            chain.add(self._paged(self.max_pages, categories, "tvsearch", ids + parameters))
        elif include_tvdb:
            chain.add(self._paged(self.max_pages, categories, "tvsearch", f"&tvdbid={s.tvdb_id}{parameters}"))
        elif include_imdb:
            chain.add(self._paged(self.max_pages, categories, "tvsearch", f"&imdbid={s.imdb_id}{parameters}"))
        elif include_rage:
            chain.add(self._paged(self.max_pages, categories, "tvsearch", f"&rid={s.tv_rage_id}{parameters}"))
        elif include_maze:
            chain.add(self._paged(self.max_pages, categories, "tvsearch", f"&tvmazeid={s.tv_maze_id}{parameters}"))
        elif include_tmdb:
            chain.add(self._paged(self.max_pages, categories, "tvsearch", f"&tmdbid={s.tmdb_id}{parameters}"))

    def _add_title_requests(self, chain: IndexerPageableRequestChain, categories: list[int], criteria: TvSearchCriteriaBase, parameters: str) -> None:
        # Sonarr passes Settings.Categories here regardless of the categories argument. Mastarr keeps a season search's
        # plain TV (_with_parent_tv) though: trackers that only search by title (TorrentLeech) otherwise never see the
        # category their season packs are in.
        title_categories = _with_parent_tv(self.settings.tv_categories) if TV_CATEGORY in categories else list(self.settings.tv_categories)
        if self._tv_param("title"):
            for search_term in criteria.scene_titles:
                chain.add(self._paged(self.max_pages, title_categories, "tvsearch", f"&title={escape_data_string(search_term)}{parameters}"))
        elif self._tv_param("q"):
            query_titles = criteria.all_scene_titles if self.caps.tv_text_search_engine == "raw" else criteria.clean_scene_titles
            for query_title in query_titles:
                chain.add(self._paged(self.max_pages, title_categories, "tvsearch", f"&q={_newsnabify_title(query_title)}{parameters}"))

    # -- manual (interactive search page) --

    def get_manual_requests(
        self,
        search_type: str,
        categories: list[int],
        query: str | None = None,
        imdb_id: str | None = None,
        tmdb_id: int | None = None,
        tvdb_id: int | None = None,
        season: int | None = None,
        episode: str | None = None,
    ) -> IndexerPageableRequestChain:
        """A single Torznab query with the given parameters, as Prowlarr's search page sends one."""
        parameters = ""
        if query:
            parameters += f"&q={web_url_encode(query)}"
        if imdb_id:
            parameters += f"&imdbid={imdb_id}"
        if tmdb_id:
            parameters += f"&tmdbid={tmdb_id}"
        if tvdb_id:
            parameters += f"&tvdbid={tvdb_id}"
        if season is not None:
            parameters += f"&season={season}"
        if episode:
            parameters += f"&ep={web_url_encode(episode)}"
        cats = tuple(distinct(categories))
        limit = self.page_size or None
        chain = IndexerPageableRequestChain()
        # Unlike GetPagedRequests, no categories means "all categories" here rather than no request.
        chain.add(PageableRequest(lambda: [IndexerRequest(search_type, cats, parameters, 0 if limit else None, limit)]))
        return chain
