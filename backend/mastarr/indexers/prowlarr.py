"""Prowlarr's side of a search, for indexers Mastarr runs the way Prowlarr does (TorrentLeech, Cardigann definitions).

Radarr and Sonarr build Torznab queries (`generators.py`); Prowlarr decodes them into search criteria
(ReleaseSearchService.Get), gates them on the indexer's capabilities (HttpIndexerBase.Fetch, IndexerCapabilities),
runs the indexer, cleans the releases up (IndexerBase.CleanupReleases) and filters them to the searched categories
(ReleaseSearchService.DispatchIndexer). This module is those steps, plus the Torznab caps Prowlarr advertises
(IndexerCapabilities.GetXDocument) and .NET's `new Uri(base, relative)`.
"""

from __future__ import annotations

import html
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote, urljoin, urlsplit

from mastarr.indexers.categories import IndexerCapabilitiesCategories
from mastarr.indexers.generators import IndexerRequest, NewznabCapabilities, NewznabCategory
from mastarr.indexers.parse_util import coerce_int, get_full_imdb_id, get_imdb_id
from mastarr.indexers.release import IndexerFlag, ReleaseInfo

# IndexerCapabilities search params in the order SupportedMovieSearchParams/SupportedTvSearchParams print them
MOVIE_PARAMS = ("imdbid", "tmdbid", "traktid", "genre", "doubanid", "year")
TV_PARAMS = ("season", "ep", "imdbid", "tvdbid", "rid", "tvmazeid", "traktid", "tmdbid", "doubanid", "genre", "year")


@dataclass
class SearchCaps:
    """The search modes an indexer supports (IndexerCapabilities.*SearchParams), as Torznab parameter names."""

    movie: list[str] | None = field(default_factory=lambda: ["q"])  # None: movie-search not available
    tv: list[str] | None = field(default_factory=lambda: ["q"])
    allow_raw_search: bool = False


def newznab_capabilities(caps: SearchCaps, categories: IndexerCapabilitiesCategories) -> NewznabCapabilities:
    """The Torznab caps Radarr and Sonarr would read from Prowlarr for this indexer."""
    engine = "raw" if caps.allow_raw_search else "sphinx"
    return NewznabCapabilities(
        default_page_size=100,
        max_page_size=100,
        supported_search_parameters=["q"],
        supported_movie_search_parameters=list(caps.movie) if caps.movie is not None else None,
        supported_tv_search_parameters=list(caps.tv) if caps.tv is not None else None,
        movie_aggregate_id_search=True,
        tv_aggregate_id_search=True,
        text_search_engine=engine,
        movie_text_search_engine=engine,
        tv_text_search_engine=engine,
        categories=[
            NewznabCategory(c.id, c.name, subcategories=[NewznabCategory(s.id, s.name) for s in c.sub_categories])
            for c in categories.get_torznab_category_tree(sorted_=True)
        ],
    )


# -- search criteria ----------------------------------------------------------------------------------------------------


@dataclass
class SearchCriteria:
    """Prowlarr SearchCriteriaBase + Movie/Tv/BasicSearchCriteria, built like ReleaseSearchService.Get."""

    search_type: str
    search_term: str | None = None
    categories: list[int] = field(default_factory=list)
    offset: int | None = None
    limit: int | None = None
    imdb_id: str | None = None  # 7+ digits, no "tt"
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    rid: int | None = None
    tvmaze_id: int | None = None
    season: int | None = None
    episode: str | None = None
    year: int | None = None

    @property
    def full_imdb_id(self) -> str | None:
        return get_full_imdb_id(self.imdb_id)

    @property
    def episode_search_string(self) -> str:
        """TvSearchCriteria.GetEpisodeSearchString."""
        if not self.season:
            return ""
        try:
            show_date = datetime.strptime(f"{self.season} {self.episode}", "%Y %m/%d")
            return show_date.strftime("%Y.%m.%d")
        except (ValueError, TypeError):
            pass
        if not self.episode or not self.episode.strip():
            return f"S{self.season:02d}"
        try:
            return f"S{self.season:02d}E{coerce_int(self.episode):02d}"
        except ValueError:
            return f"S{self.season:02d}E{self.episode}"

    @property
    def is_rss_search(self) -> bool:
        return not (self.search_term or "").strip() and not self.is_id_search

    @property
    def is_id_search(self) -> bool:
        return any(v is not None and v != "" for v in (self.imdb_id, self.tmdb_id, self.tvdb_id, self.rid, self.tvmaze_id))


def _int_or_none(value: str | None) -> int | None:
    try:
        return int(value) if value is not None and value.strip() else None
    except ValueError:
        return None


def criteria_from_request(request: IndexerRequest) -> SearchCriteria:
    query = dict(request.query())
    criteria = SearchCriteria(
        search_type=request.search_type,
        search_term=query["q"].strip() if query.get("q") is not None else None,
        categories=list(request.categories),
        offset=request.offset,
        limit=request.limit,
    )
    if request.search_type in ("movie", "tvsearch"):
        imdb = get_imdb_id(query.get("imdbid"))
        criteria.imdb_id = f"{imdb:07d}" if imdb is not None else None
        criteria.tmdb_id = _int_or_none(query.get("tmdbid"))
        criteria.year = _int_or_none(query.get("year"))
    if request.search_type == "tvsearch":
        criteria.season = _int_or_none(query.get("season"))
        criteria.episode = query.get("ep")
        criteria.tvdb_id = _int_or_none(query.get("tvdbid"))
        criteria.rid = _int_or_none(query.get("rid"))
        criteria.tvmaze_id = _int_or_none(query.get("tvmazeid"))
    return criteria


def unsupported_capabilities(criteria: SearchCriteria, caps: SearchCaps) -> bool:
    """HttpIndexerBase.Fetch(Movie/TvSearchCriteria) capability gates."""
    if criteria.search_type == "movie":
        params = caps.movie or []
        return bool(
            (criteria.imdb_id and "imdbid" not in params)
            or (criteria.tmdb_id is not None and "tmdbid" not in params)
            or (criteria.year is not None and "year" not in params)
        )
    if criteria.search_type == "tvsearch":
        params = caps.tv or []
        return bool(
            (criteria.imdb_id and "imdbid" not in params)
            or (criteria.tvdb_id is not None and "tvdbid" not in params)
            or (criteria.rid is not None and "rid" not in params)
            or (criteria.tvmaze_id is not None and "tvmazeid" not in params)
            or (criteria.tmdb_id is not None and "tmdbid" not in params)
            or (criteria.year is not None and "year" not in params)
        )
    return False


def skip_request(criteria: SearchCriteria, caps: SearchCaps, categories: IndexerCapabilitiesCategories) -> bool:
    """Requests Prowlarr would answer with nothing: none of the categories supported (ReleaseSearchService.Dispatch),
    a page past the first (no pagination) or an unsupported parameter."""
    if criteria.categories and not categories.supported_categories(criteria.categories):
        return True
    if criteria.offset is not None and criteria.offset > 0:
        return True
    return unsupported_capabilities(criteria, caps)


# -- results ------------------------------------------------------------------------------------------------------------


def cleanup(releases: list[ReleaseInfo]) -> list[ReleaseInfo]:
    """Prowlarr IndexerBase.CleanupReleases: GUID fallbacks and the common torrent flags."""
    seen: set[str] = set()
    result = []
    for r in releases:
        if not r.guid:
            r.guid = r.download_url or r.magnet_url or r.info_url or ""
        if r.download_volume_factor == 0.0:
            r.add_flag(IndexerFlag.FREELEECH)
        elif r.download_volume_factor == 0.5:
            r.add_flag(IndexerFlag.HALFLEECH)
        if r.upload_volume_factor == 0.0:
            r.add_flag(IndexerFlag.NEUTRALLEECH)
        elif r.upload_volume_factor == 2.0:
            r.add_flag(IndexerFlag.DOUBLEUPLOAD)
        if r.scene:
            r.add_flag(IndexerFlag.SCENE)
        if r.guid in seen:
            continue
        seen.add(r.guid)
        result.append(r)
    return result


def dispatch_filter(releases: list[ReleaseInfo], criteria: SearchCriteria, categories: IndexerCapabilitiesCategories) -> list[ReleaseInfo]:
    """ReleaseSearchService.DispatchIndexer: keep the searched categories; Sonarr HTML-decodes the titles it reads."""
    if criteria.categories:
        expanded = set(categories.expand_torznab_query_categories(criteria.categories))
        releases = [r for r in releases if not r.categories or expanded & set(r.categories)]
    if criteria.search_type == "tvsearch":
        for r in releases:
            r.title = html.unescape(r.title)
    return releases


# -- URIs ---------------------------------------------------------------------------------------------------------------


def resolve_uri(base: str, relative: str) -> str:
    """new Uri(baseUri, relative): like urljoin, but empty path segments ("query//newfilter") are kept."""
    parts = urlsplit(base)
    if urlsplit(relative).scheme:
        return relative
    if relative.startswith("//"):
        return f"{parts.scheme}:{relative}"
    origin = f"{parts.scheme}://{parts.netloc}"
    if relative.startswith("/"):
        return origin + relative
    if relative.startswith(("?", "#")) or not relative:
        return urljoin(base, relative)
    directory = parts.path[: parts.path.rfind("/") + 1] or "/"
    return origin + directory + relative


def absolute_uri(base: str, path: str) -> str:
    """ResolvePath(path, base).AbsoluteUri: the joined URI with unsafe characters percent-encoded."""
    return quote(resolve_uri(base, path), safe=":/?#[]@!$&'()*+,;=%-._~")
