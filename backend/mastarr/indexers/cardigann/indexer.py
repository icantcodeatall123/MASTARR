"""Cardigann: indexers described by Prowlarr's YAML definitions, run unchanged.

Ported from Prowlarr src/NzbDrone.Core/Indexers/Definitions/Cardigann/:
- Cardigann.cs: capabilities (IndexerCapabilities.ParseCardigannSearchModes), cookies from a `cookie` setting, the
  download request, the `andmatch` filter (IndexerBase.FilterReleasesByQuery);
- CardigannBase.cs: template variables, HandleSelector, HandleJsonSelector, custom headers, URI variables;
- CardigannRequestGenerator.cs: search requests, the post/form/cookie/get/oneurl logins, image captchas, CheckForError,
  CheckIfLoginIsNeeded and download blocks (before, infohash, selectors);
- CardigannParser.cs: JSON, XML and HTML rows and ParseFields;
on top of Prowlarr's HttpIndexerBase fetch loop (re-login when a response asks for it, cookies kept for 30 days, a search
path that returns nothing ends the search as Prowlarr's paging does with PageSize 1).
"""

from __future__ import annotations

import asyncio
import base64
import codecs
import hashlib
import json
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

import regex
from bs4 import BeautifulSoup, Tag

from mastarr.db import utcnow
from mastarr.indexers import newznab_categories as std
from mastarr.indexers import prowlarr, status
from mastarr.indexers.base import Indexer, IndexerDefinition, db_call
from mastarr.indexers.cardigann import selectors, store
from mastarr.indexers.cardigann.dates import format_rfc1123z, from_unknown
from mastarr.indexers.cardigann.definition import Definition, DefinitionError, ErrorBlock, RequestBlock, SelectorBlock, SelectorField
from mastarr.indexers.cardigann.settings import CAPTCHA_FIELD, CardigannSettings
from mastarr.indexers.cardigann.template import apply_filters, apply_go_template_text, http_utility_url_encode
from mastarr.indexers.categories import IndexerCapabilitiesCategories
from mastarr.indexers.exceptions import CloudFlareProtectionException, HttpException, IndexerAuthException, IndexerException, TooManyRequestsException
from mastarr.indexers.generators import IndexerRequest, NewznabCapabilities
from mastarr.indexers.http import HttpRequest, HttpResponse, is_cloudflare_protected
from mastarr.indexers.parse_util import coerce_double, coerce_int, coerce_long, get_bytes, get_long_from_string, web_url_encode
from mastarr.indexers.release import IndexerFlag, ReleaseInfo

log = logging.getLogger(__name__)

OPTIONAL_FIELDS = frozenset({"imdb", "imdbid", "tmdbid", "rageid", "tvdbid", "tvmazeid", "traktid", "doubanid", "poster", "banner", "description", "genre"})
_GENRE_DELIMITERS = regex.compile(r"[, /)(.;\[\]\"|:]")
_ENCODING_ALIASES = {"windows-874": "cp874"}
# release.Categories.ToString() in Prowlarr, which is what `.Result.category` holds after a category field
_CATEGORY_LIST = "System.Collections.Generic.List`1[NzbDrone.Core.Indexers.IndexerCategory]"
_MIN_DATE = datetime(1, 1, 1, tzinfo=UTC)
_COMMON_WORDS = ("and", "the", "an", "of")
LANDING_TTL = 300.0  # Prowlarr caches the request generator (and its login page) for 5 minutes

# MagnetLinkBuilder.Trackers
MAGNET_TRACKERS = (
    "http://tracker.opentrackr.org:1337/announce", "udp://tracker.auctor.tv:6969/announce", "udp://opentracker.i2p.rocks:6969/announce",
    "https://opentracker.i2p.rocks:443/announce", "udp://open.demonii.com:1337/announce", "udp://tracker.openbittorrent.com:6969/announce",
    "http://tracker.openbittorrent.com:80/announce", "udp://open.stealth.si:80/announce", "udp://tracker.torrent.eu.org:451/announce",
    "udp://tracker.moeking.me:6969/announce", "udp://explodie.org:6969/announce", "udp://exodus.desync.com:6969/announce",
    "udp://uploads.gamecoast.net:6969/announce", "udp://tracker1.bt.moack.co.kr:80/announce", "udp://tracker.tiny-vps.com:6969/announce",
    "udp://tracker.theoks.net:6969/announce", "udp://tracker.skyts.net:6969/announce", "udp://tracker-udp.gbitt.info:80/announce",
    "udp://open.tracker.ink:6969/announce", "udp://movies.zsw.ca:6969/announce",
)  # fmt: skip


class CardigannException(IndexerException):
    def __init__(self, message: str) -> None:
        super().__init__(message)


class CardigannConfigException(IndexerAuthException):
    """Login and setup problems (wrong credentials, a missing form, a captcha during an automatic login)."""


# -- helpers ----------------------------------------------------------------------------------------------------------------

_COOKIE = regex.compile(r'([^\(\)<>@,;:\\"/\[\]\?=\{\}\s]+)=([^,;\\"\s]+)')
_COOKIE_PROPS = frozenset({"COMMENT", "COMMENTURL", "DISCORD", "DOMAIN", "EXPIRES", "MAX-AGE", "PATH", "PORT", "SECURE", "VERSION", "HTTPONLY", "SAMESITE"})


def cookie_header_to_dict(header: str | None) -> dict[str, str]:
    """CookieUtil.CookieHeaderToDictionary."""
    if header is None:
        return {}
    return {m.group(1): m.group(2) for m in _COOKIE.finditer(header) if m.group(1).upper() not in _COOKIE_PROPS}


def python_encoding(name: str | None) -> str:
    name = name or "UTF-8"
    try:
        return codecs.lookup(name).name
    except LookupError:
        return _ENCODING_ALIASES.get(name.lower(), "utf-8")


def build_public_magnet_link(info_hash: str, title: str | None) -> str:
    """MagnetLinkBuilder.BuildPublicMagnetLink (MonoTorrent MagnetLink.ToV1String)."""
    if not regex.fullmatch(r"[0-9a-fA-F]{40}", info_hash):
        raise ValueError(f"Infohash must be 40 hex characters: {info_hash!r}")
    parts = [f"magnet:?xt=urn:btih:{info_hash.upper()}"]
    if title:
        parts.append("dn=" + http_utility_url_encode(title))
    parts.extend("tr=" + http_utility_url_encode(t) for t in MAGNET_TRACKERS)
    return "&".join(parts)


def info_hash_from_magnet(magnet: str) -> str | None:
    """MagnetLinkBuilder.GetInfoHashFromMagnet."""
    try:
        xt = parse_qs(magnet.split("?", 1)[1]).get("xt", [None])[0]
        return xt.split(":")[-1] if xt else None
    except (IndexError, AttributeError):
        return None


def build_categories(definition: Definition) -> tuple[IndexerCapabilitiesCategories, list[str]]:
    """CardigannBase's constructor: caps.categories and caps.categorymappings, and the default categories."""
    categories = IndexerCapabilitiesCategories()
    defaults: list[str] = []
    for key, value in (definition.caps.categories or {}).items():
        cat = std.get_cat_by_name(value or "")
        if cat is None:
            log.error("CardigannIndexer (%s): invalid Torznab category for id %s: %s", definition.id, key, value)
            continue
        categories.add_category_mapping(key, cat)
    for mapping in definition.caps.categorymappings or []:
        cat = std.get_cat_by_name(mapping.cat) if mapping.cat is not None else None
        if cat is None:
            log.error("CardigannIndexer (%s): invalid Torznab category for id %s: %s", definition.id, mapping.id, mapping.cat)
            continue
        categories.add_category_mapping(mapping.id, cat, mapping.desc)
        if mapping.default:
            defaults.append(mapping.id)
    return categories, defaults


_MOVIE_ENUM = ("q", "imdbid", "tmdbid", "imdbtitle", "imdbyear", "traktid", "genre", "doubanid", "year")
_TV_ENUM = ("q", "season", "ep", "imdbid", "tvdbid", "rid", "tvmazeid", "traktid", "tmdbid", "doubanid", "genre", "year")
_MUSIC_ENUM = ("q", "album", "artist", "label", "year", "genre", "track")
_BOOK_ENUM = ("q", "title", "author", "publisher", "genre", "year")


def _mode_params(mode: str, params: list[str], allowed: tuple[str, ...]) -> list[str]:
    parsed: list[str] = []
    for param in params:
        name = param.lower()
        if name not in allowed:
            raise DefinitionError(f"Not supported {mode} param: {param}")
        if name in parsed:
            raise DefinitionError(f"Duplicate {mode} param: {param}")
        parsed.append(name)
    return parsed


def search_caps(definition: Definition) -> prowlarr.SearchCaps:
    """IndexerCapabilities.ParseCardigannSearchModes, then the params Supported*SearchParams prints."""
    modes = definition.caps.modes
    if not modes:
        raise DefinitionError("At least one search mode is required")
    if "search" not in modes:
        raise DefinitionError("The search mode 'search' is mandatory")
    caps = prowlarr.SearchCaps(movie=None, tv=None, allow_raw_search=definition.caps.allowrawsearch)
    for mode, params in modes.items():
        if mode == "search":
            if params != ["q"]:
                raise DefinitionError("In search mode 'search' only 'q' parameter is supported and it's mandatory")
        elif mode == "tv-search":
            tv = _mode_params(mode, params, _TV_ENUM)
            caps.tv = ["q", *(p for p in prowlarr.TV_PARAMS if p in tv)] if tv else None
        elif mode == "movie-search":
            movie = _mode_params(mode, params, _MOVIE_ENUM)
            caps.movie = ["q", *(p for p in prowlarr.MOVIE_PARAMS if p in movie)] if movie else None
        elif mode == "music-search":
            _mode_params(mode, params, _MUSIC_ENUM)
        elif mode == "book-search":
            _mode_params(mode, params, _BOOK_ENUM)
        else:
            raise DefinitionError(f"Unsupported search mode: {mode}")
    return caps


def _number(value: float) -> str:
    return selectors.jvalue_string(value, UTC) or "0"


def _first_element(document: BeautifulSoup) -> Tag:
    """IDocument.FirstElementChild (the <html> element)."""
    first = document.find(True)
    return first if isinstance(first, Tag) else document


def _previous_element(element: Tag) -> Tag | None:
    """PreviousElementSibling, else the parent's (CardigannParser's date header walk)."""
    previous = element.find_previous_sibling()
    if previous is None and isinstance(element.parent, Tag) and not isinstance(element.parent, BeautifulSoup):
        previous = element.parent.find_previous_sibling()
    return previous


def _form_body(pairs: list[tuple[str, str | None]], encoding: str) -> bytes:
    """HttpRequestBuilder.ApplyFormData: names as they are, values URL-encoded in the site's charset."""
    return "&".join(f"{k}={web_url_encode(v or '', encoding)}" for k, v in pairs).encode("ascii")


@dataclass
class CardigannRequest:
    url: str
    method: str
    form: list[tuple[str, str | None]] | None
    headers: dict[str, str]
    follow_redirect: bool
    variables: dict[str, Any]
    search_path: Any


@dataclass
class _Landing:
    """The login page a form login reads (landingResult, landingResultDocument) and its cookies."""

    document: BeautifulSoup
    cookies: dict[str, str]
    expires: float


# keyed by definition file, like Prowlarr's generator cache, so a captcha shown in the UI is the one the test submits
_landings: dict[str, _Landing] = {}


class Cardigann(Indexer):
    implementation = "Cardigann"
    settings_model = CardigannSettings
    settings: CardigannSettings

    def __init__(self, definition: IndexerDefinition, timezone: str = "UTC") -> None:
        super().__init__(definition)
        self.cdef = store.get_definition(self.settings.definition_file)
        try:
            self.tz: Any = ZoneInfo(timezone)
        except Exception:  # noqa: BLE001
            self.tz = UTC
        self.encoding = python_encoding(self.cdef.encoding)
        self.categories, self.default_categories = build_categories(self.cdef)
        self.caps = search_caps(self.cdef)
        self._cookies: dict[str, str] | None = None

    def __str__(self) -> str:
        return self.definition.name or self.cdef.name

    @property
    def rate_limit(self) -> float:
        delay = self.cdef.request_delay
        return max(self.settings.rate_limit, delay) if delay is not None else self.settings.rate_limit

    @property
    def site_link(self) -> str:
        return self.settings.base_url or (self.cdef.links[0] if self.cdef.links else "")

    async def get_capabilities(self) -> NewznabCapabilities:
        return prowlarr.newznab_capabilities(self.caps, self.categories)

    async def page_size(self) -> int:
        return 100

    def describe(self, request: IndexerRequest) -> str:
        return f"{self} t={request.search_type}{request.parameters}"

    def is_valid_release(self, release: ReleaseInfo) -> bool:
        """Prowlarr's IsValidRelease: a magnet link is enough to download."""
        if not release.title or not release.title.strip():
            log.debug("Invalid Release: '%s' from indexer: %s. No title provided.", release.info_url, self)
            return False
        if not (release.download_url or "").strip() and not (release.magnet_url or "").strip():
            log.debug("Invalid Release: '%s' from indexer: %s. No Download URL provided.", release.title, self)
            return False
        return True

    # -- templates, filters, selectors (CardigannBase) --

    def base_variables(self) -> dict[str, Any]:
        """GetBaseTemplateVariables."""
        variables: dict[str, Any] = {".Config.sitelink": self.site_link, ".True": "True", ".False": None, ".Today.Year": str(datetime.now(self.tz).year)}
        values = self.settings.extra_field_data()
        for setting in self.cdef.settings or []:
            name = ".Config." + setting.name
            kind = setting.type
            if kind in ("text", "password"):
                variables[name] = values.get(setting.name, setting.default)
            elif kind == "checkbox":
                variables[name] = ".True" if values.get(setting.name) else None
            elif kind == "select":
                variables[name] = values.get(setting.name, setting.default)
            elif kind in ("info", "info_cookie", "info_flaresolverr", "info_useragent", "info_category_8000", "cardigannCaptcha"):
                pass
            else:
                raise DefinitionError(f"Type {kind} is not supported.")
        return variables

    def template(self, text: str | None, variables: dict[str, Any] | None = None, modifier: Any = None) -> str | None:
        if text is None or not text.strip() or "{{" not in text:
            return text
        return apply_go_template_text(text, variables if variables is not None else self.base_variables(), modifier)

    def filters(self, data: str | None, filters: list[dict[str, Any]] | None, variables: dict[str, Any] | None = None) -> str | None:
        return apply_filters(data, filters, variables if variables is not None else self.base_variables(), encoding=self.encoding, tz=self.tz, definition_id=self.cdef.id)

    def handle_selector(self, block: SelectorBlock, dom: Tag, variables: dict[str, Any] | None = None, required: bool = True) -> str | None:
        """CardigannBase.HandleSelector."""
        if block.text is not None:
            return self.filters(self.template(block.text, variables), block.filters, variables)
        selection: Tag | None = dom
        if block.selector is not None:
            selector = self.template(block.selector, variables) or ""
            selection = dom if selectors.matches(dom, selector) else selectors.query_selector(dom, selector)
            if selection is None:
                if required:
                    raise CardigannException(f'Selector "{selector}" didn\'t match {selectors.outer_html(dom)}')
                return None
        if block.remove is not None:
            for element in selectors.query_selector_all(selection, block.remove):
                element.decompose()
        if block.case is not None:
            value = None
            for key, case_value in block.case.items():
                if selectors.matches(selection, key) or selectors.query_selector(selection, key) is not None:
                    value = self.template(case_value, variables)
                    break
            if value is None:
                if required:
                    raise CardigannException(f'None of the case selectors "{",".join(block.case)}" matched {selectors.outer_html(selection)}')
                return None
        elif block.attribute is not None:
            value = selection.get(block.attribute)  # type: ignore[assignment]
            if value is None:
                if required:
                    raise CardigannException(f'Attribute "{block.attribute}" is not set for element {selectors.outer_html(selection)}')
                return None
        else:
            value = selectors.text_content(selection)
        return self.filters(str(value).strip(), block.filters, variables)

    def handle_json_selector(self, block: SelectorBlock, parent: Any, variables: dict[str, Any] | None = None, required: bool = True) -> str | None:
        """CardigannBase.HandleJsonSelector."""
        if block.text is not None:
            return self.filters(self.template(block.text, variables), block.filters, variables)
        value: str | None = None
        if block.selector is not None:
            selector = self.template(block.selector.lstrip("."), variables) or ""
            field_selector = selectors.json_parse_field_selector(parent, selector, self.tz, log)
            selection = selectors.select_token(parent, field_selector) if field_selector is not None else selectors.MISSING
            if selection is selectors.MISSING:
                if required:
                    raise CardigannException(f'Selector "{selector}" didn\'t match JSON content')
                return None
            if isinstance(selection, list):
                # turn this json array into a comma-delimited string
                value = ",".join(selectors.jtoken_string(v, self.tz) for v in selection)
            else:
                value = selectors.jvalue_string(selection, self.tz)
        if block.case is not None:
            matched = False
            for key, case_value in block.case.items():
                if (value is not None and value == key) or key == "*":
                    value = self.template(case_value, variables)
                    matched = True
                    break
            if not matched or value is None:
                if required:
                    raise CardigannException(f'None of the case selectors "{",".join(block.case)}" matched JSON content')
                return None
        return self.filters(value.strip() if value is not None else None, block.filters, variables)

    def custom_headers(self, headers: dict[str, list[str]] | None, variables: dict[str, Any]) -> dict[str, str]:
        """ParseCustomHeaders: the first value of each header."""
        return {key: self.template(values[0], variables) or "" for key, values in (headers or {}).items() if values}

    @staticmethod
    def uri_variables(variables: dict[str, Any], uri: str, prefix: str = "") -> dict[str, Any]:
        """AddTemplateVariablesFromUri."""
        parts = urlsplit(uri)
        port = parts.port or {"https": 443, "http": 80}.get(parts.scheme, -1)
        variables[prefix + ".AbsoluteUri"] = uri
        variables[prefix + ".AbsolutePath"] = parts.path or "/"
        variables[prefix + ".Scheme"] = parts.scheme
        variables[prefix + ".Host"] = parts.hostname or ""
        variables[prefix + ".Port"] = str(port)
        variables[prefix + ".PathAndQuery"] = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        variables[prefix + ".Query"] = f"?{parts.query}" if parts.query else ""
        for key, values in parse_qs(parts.query, keep_blank_values=True).items():
            variables[prefix + ".Query." + key] = values[0]
        return variables

    def _request(self, url: str, **kwargs: Any) -> HttpRequest:
        return HttpRequest(url, encoding=self.encoding, **kwargs)

    # -- cookies (HttpIndexerBase GetCookies/UpdateCookies, Cardigann.GetCookies) --

    async def _get_cookies(self) -> dict[str, str]:
        extra = self.settings.extra_field_data()
        if "cookie" in extra:
            return cookie_header_to_dict(extra["cookie"])
        if self._cookies is None:
            self._cookies = await db_call(status.get_cookies, self.definition.id) or {}
        return self._cookies

    async def _update_cookies(self, cookies: dict[str, str] | None, expiration: datetime | None) -> None:
        self._cookies = dict(cookies or {})
        await db_call(status.update_cookies, self.definition.id, cookies, expiration)

    # -- search requests (CardigannRequestGenerator.GetSearchRequests/GetRequest) --

    def query_variables(self, criteria: prowlarr.SearchCriteria) -> dict[str, Any]:
        """GetQueryVariableDefaults plus the movie or TV criteria."""
        v = self.base_variables()
        v[".Query.Type"] = criteria.search_type
        v[".Query.Q"] = criteria.search_term
        v[".Query.Categories"] = list(criteria.categories)
        v[".Query.Limit"] = str(criteria.limit) if criteria.limit is not None else None
        v[".Query.Offset"] = str(criteria.offset) if criteria.offset is not None else None
        for key in (
            "Extended", "APIKey", "Genre", "Movie", "Year", "IMDBID", "IMDBIDShort", "TMDBID", "Series", "Ep", "Season", "TVDBID",
            "TVRageID", "TVMazeID", "TraktID", "DoubanID", "Episode", "Album", "Artist", "Label", "Track", "Author", "Title", "Publisher",
        ):  # fmt: skip
            v[f".Query.{key}"] = None
        if criteria.search_type in ("movie", "tvsearch"):
            v[".Query.Year"] = str(criteria.year) if criteria.year is not None else None
            v[".Query.IMDBID"] = criteria.full_imdb_id
            v[".Query.IMDBIDShort"] = criteria.imdb_id
            v[".Query.TMDBID"] = str(criteria.tmdb_id) if criteria.tmdb_id is not None else None
        if criteria.search_type == "tvsearch":
            v[".Query.Ep"] = criteria.episode
            v[".Query.Season"] = str(criteria.season) if criteria.season is not None else None
            v[".Query.TVDBID"] = str(criteria.tvdb_id) if criteria.tvdb_id is not None else None
            v[".Query.TVRageID"] = str(criteria.rid) if criteria.rid is not None else None
            v[".Query.TVMazeID"] = str(criteria.tvmaze_id) if criteria.tvmaze_id is not None else None
            v[".Query.Episode"] = criteria.episode_search_string
        return v

    def search_requests(self, variables: dict[str, Any]) -> Iterator[CardigannRequest]:
        """GetRequest, lazily like the C# iterator: each request is built when the previous one is done with."""
        search = self.cdef.search
        mapped = self.categories.map_torznab_caps_to_trackers(variables[".Query.Categories"])
        if not mapped:
            mapped = list(self.default_categories)

        tokens = [variables[f".Query.{key}"] for key in ("Q", "Series", "Movie", "Year") if (variables[f".Query.{key}"] or "").strip()]
        if (variables[".Query.Episode"] or "").strip():
            tokens.append(variables[".Query.Episode"])
        variables[".Query.Keywords"] = " ".join(tokens)
        variables[".Keywords"] = self.filters(variables[".Query.Keywords"], search.keywordsfilters, variables)

        search_urls: list[str] = []
        for path in search.paths:
            variables[".Categories"] = mapped
            # skip path if categories don't match
            if path.categories is not None and mapped:
                has_intersect = bool(set(mapped) & set(path.categories))
                if path.categories and path.categories[0] == "!":
                    has_intersect = not has_intersect
                if not has_intersect:
                    variables[".Categories"] = list(dict.fromkeys(c for c in mapped if c not in path.categories))
                    continue
                variables[".Categories"] = list(dict.fromkeys(c for c in mapped if c in path.categories))

            # HttpUtility.UrlPathEncode seems to only encode spaces, we use UrlEncode and replace + with %20 as a workaround
            search_url = prowlarr.absolute_uri(self.site_link, (self.template(path.path, variables, web_url_encode) or "").replace("+", "%20"))
            method = "POST" if (path.method or "").lower() == "post" else "GET"
            query: list[tuple[str, str | None]] = []
            for inputs in ([search.inputs] if path.inheritinputs else []) + [path.inputs]:
                for key, value in (inputs or {}).items():
                    if key == "$raw":
                        raw = self.template(value, variables, web_url_encode) or ""
                        for part in raw.split("&"):
                            name, _, part_value = part.partition("=")
                            if name:
                                query.append((name, part_value))
                    else:
                        input_value = self.template(value, variables)
                        if (input_value or "").strip() or search.allow_empty_inputs:
                            query.append((key, input_value))
            if method == "GET" and query:
                search_url += "?" + "&".join(f"{k}={web_url_encode(v or '', self.encoding)}" for k, v in query)
            if method == "GET" and search_url in search_urls:
                log.debug("Skip duplicated request for %s: %s", self, search_url)
                continue
            search_urls.append(search_url)
            log.debug("Adding request for %s: %s", self, search_url)
            yield CardigannRequest(
                search_url,
                method,
                query if method == "POST" else None,
                self.custom_headers(search.headers, variables),
                path.followredirect,
                variables,
                path,
            )

    # -- fetching (HttpIndexerBase.FetchReleases/FetchPage/FetchIndexerResponse, Cardigann.CleanupReleases) --

    async def fetch_page(self, request: IndexerRequest) -> list[ReleaseInfo]:
        criteria = prowlarr.criteria_from_request(request)
        if prowlarr.skip_request(criteria, self.caps, self.categories):
            log.debug("Search skipped due to unsupported capabilities used: %s", self)
            return []
        releases: list[ReleaseInfo] = []
        page_size = 1
        for cardigann in self.search_requests(self.query_variables(criteria)):
            response = await self._fetch_indexer_response(cardigann)
            if response.has_http_redirect and "/login.php" in (response.redirect_url or "").lower():
                await self._update_cookies(None, None)  # remove the cookie cache
            page = await asyncio.to_thread(self.parse_response, response, cardigann)
            page_size = len(page) if page_size == 1 else page_size
            releases.extend(page)
            if not (page_size != 0 and len(page) >= page_size):
                break
        releases = prowlarr.cleanup([r for r in releases if self.is_valid_release(r)])
        if any(f["name"] == "andmatch" for f in self.cdef.search.rows.filters or []):
            releases = filter_releases_by_query(releases, criteria)
        for r in releases:
            # Prowlarr's guid is the download link, which can carry a passkey; the API hands guids out
            if r.guid and r.guid in (r.download_url, r.magnet_url):
                r.guid = "cardigann:" + hashlib.sha1(r.guid.encode("utf-8")).hexdigest()  # noqa: S324 - an id, not security
        return prowlarr.dispatch_filter(releases, criteria, self.categories)

    async def _fetch_indexer_response(self, cardigann: CardigannRequest) -> HttpResponse:
        cookies = await self._get_cookies()
        body = _form_body(cardigann.form or [], self.encoding) if cardigann.method == "POST" else None
        headers = dict(cardigann.headers)
        if body is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        request = self._request(
            cardigann.url, method=cardigann.method, body=body, headers=headers, cookies=dict(cookies), suppress_http_error=True, allow_auto_redirect=cardigann.follow_redirect
        )
        response = await self.http(request)

        # Check response to see if auth is needed, if needed try again
        if self.check_if_login_is_needed(response):
            log.debug("Attempting to re-auth based on indexer search response")
            await self.do_login()
            request.cookies = dict(await self._get_cookies())
            response = await self.http(request)

        if is_cloudflare_protected(response):
            raise CloudFlareProtectionException(response)
        if response.has_http_error:
            log.warning("HTTP Error - %s %s", response.status_code, cardigann.url)
            if response.status_code == 429:
                raise TooManyRequestsException(response)
            if response.has_http_server_error:
                raise HttpException(response)
        # UpdateCookies(request.HttpRequest.Cookies): the cookies sent, refreshed by any the response set
        await self._update_cookies({**request.cookies, **response.get_cookies()}, utcnow() + timedelta(days=30))
        return response

    # -- login (CardigannRequestGenerator) --

    def check_if_login_is_needed(self, response: HttpResponse) -> bool:
        login = self.cdef.login
        if login is None:
            return False
        if response.has_http_redirect:
            hint = self._redirect_domain_hint(response.request_url, response.redirect_url or "")
            if hint is not None:
                log.warning("Got redirected to another domain. Try changing the indexer URL to %s.", hint)
            return True
        if response.has_http_error:
            return True
        # Only run html test selector on html responses
        if login.test is not None and login.test.selector is not None and "text/html" in (response.content_type or "text/html"):
            document = selectors.parse_html(response.text)
            if not selectors.query_selector_all(document, login.test.selector):
                return True
        return False

    def _redirect_domain_hint(self, request_url: str, redirect_url: str) -> str | None:
        site = (urlsplit(self.site_link).hostname or "").lower()
        request_host = (urlsplit(request_url).hostname or "").lower()
        redirect = urlsplit(redirect_url)
        if request_host.startswith(site) and not (redirect.hostname or "").lower().startswith(site):
            return f"{redirect.scheme}://{redirect.hostname}/"
        return None

    def _check_for_error(self, result: HttpResponse, errors: list[ErrorBlock] | None) -> None:
        """CheckForError."""
        if result.status_code == 401:
            raise HttpException(result)
        if errors is None:
            return
        document = selectors.parse_html(result.text)
        for error in errors:
            selection = selectors.query_selector(document, error.selector or "")
            if selection is not None:
                message = selectors.text_content(selection)
                if error.message is not None:
                    message = self.handle_selector(error.message, _first_element(document)) or ""
                raise CardigannConfigException(f"Error: {message.strip()}")

    def _login_headers(self, variables: dict[str, Any]) -> dict[str, str]:
        return self.custom_headers((self.cdef.login.headers if self.cdef.login else None) or self.cdef.search.headers, variables)

    async def do_login(self) -> None:
        """DoLogin."""
        login = self.cdef.login
        if login is None:
            return
        variables = self.base_variables()
        headers = self._login_headers(variables)
        method = login.method

        if method == "post":
            pairs = [(k, self.template(v) or "") for k, v in (login.inputs or {}).items()]
            login_url = prowlarr.absolute_uri(self.site_link, self.template(login.path, variables) or "")
            await self._update_cookies(None, None)
            cookies = cookie_header_to_dict("; ".join(login.cookies)) if login.cookies is not None else {}
            response = await self.http(
                self._request(
                    login_url, method="POST", body=_form_body(pairs, self.encoding), cookies=cookies, allow_auto_redirect=True, suppress_http_error=True,
                    headers={**headers, "Content-Type": "application/x-www-form-urlencoded", "Referer": self.site_link},
                )
            )  # fmt: skip
            self._check_for_error(response, login.error)
            await self._update_cookies(response.get_cookies(), utcnow() + timedelta(days=30))

        elif method == "form":
            await self._form_login(variables, headers)

        elif method == "cookie":
            await self._update_cookies(None, None)
            await self._update_cookies(cookie_header_to_dict(self.settings.extra_field_data().get("cookie")), utcnow() + timedelta(days=30))

        elif method in ("get", "oneurl"):
            if method == "get":
                query = "&".join(f"{k}={web_url_encode(self.template(v) or '')}" for k, v in (login.inputs or {}).items())
                login_url = prowlarr.absolute_uri(self.site_link, (self.template(login.path, variables) or "") + "?" + query)
            else:
                one_url = self.template((login.inputs or {}).get("oneurl")) or ""
                login_url = prowlarr.absolute_uri(self.site_link, (self.template(login.path, variables) or "") + one_url)
            await self._update_cookies(None, None)
            response = await self.http(self._request(login_url, headers={**headers, "Referer": self.site_link}, suppress_http_error=True))
            self._check_for_error(response, login.error)
            await self._update_cookies(response.get_cookies(), utcnow() + timedelta(days=30))

        else:
            raise NotImplementedError(f"Login method {method} not implemented")

    async def _form_login(self, variables: dict[str, Any], headers: dict[str, str]) -> None:
        login = self.cdef.login
        assert login is not None
        login_url = prowlarr.absolute_uri(self.site_link, self.template(login.path, variables) or "")
        form_selector = login.form or "form"

        # the landing page might not be loaded yet if the login is caused by a re-login during a query
        landing = self._cached_landing()
        if landing is None:
            await self.get_configuration_for_setup(True)
            landing = self._cached_landing()
        if landing is None:
            raise CardigannConfigException(f"Login failed: Invalid document received from {login_url}")
        document = landing.document

        form = selectors.query_selector(document, form_selector)
        if form is None:
            raise CardigannConfigException(f"Login failed: No form found on {login_url} using form selector {form_selector}")

        submit = login.submitpath if login.submitpath is not None else str(form.get("action") or "")
        pairs: dict[str, str] = {}
        for element in selectors.query_selector_all(form, "input"):
            name = element.get("name")
            if name is None or element.has_attr("disabled"):
                continue
            if (element.get("type") or "").lower() in ("checkbox", "radio") and not element.has_attr("checked"):
                continue
            pairs[str(name)] = str(element.get("value") or "")

        for key, value in (login.inputs or {}).items():
            input_key = key
            if login.selectors:
                element = selectors.query_selector(document, key)
                if element is None:
                    raise CardigannConfigException(f"Login failed: No input found using selector {key}")
                input_key = str(element.get("name"))
            pairs[input_key] = self.template(value) or ""

        for key, block in (login.selectorinputs or {}).items():
            try:
                value = self.handle_selector(block, _first_element(document), required=not block.optional)
            except Exception as e:  # noqa: BLE001
                raise CardigannException(f"Error while parsing selector input={key}, selector={block.selector}: {e}") from e
            if block.optional and value is None:
                continue
            pairs[key] = value or ""

        query: dict[str, str] = {}
        for key, block in (login.getselectorinputs or {}).items():
            try:
                value = self.handle_selector(block, _first_element(document), required=not block.optional)
            except Exception as e:  # noqa: BLE001
                raise CardigannException(f"Error while parsing get selector input={key}, selector={block.selector}: {e}") from e
            if block.optional and value is None:
                continue
            query[key] = value or ""
        if query:
            submit += "?" + "&".join(f"{k}={web_url_encode(v)}" for k, v in query.items())
        submit_url = prowlarr.absolute_uri(login_url, submit)
        cookies = dict(landing.cookies)

        # automatically solve simpleCaptchas, if used
        if selectors.query_selector(document, 'script[src*="simpleCaptcha"]') is not None:
            captcha_url = prowlarr.absolute_uri(self.site_link, "simpleCaptcha.php?numImages=1")
            result = await self.http(self._request(captcha_url, cookies=cookies, headers={**headers, "Referer": login_url}))
            pairs["captchaSelection"] = str(json.loads(result.text)["images"][0]["hash"])
            pairs["submitme"] = "X"

        if login.captcha is not None:
            text = str(getattr(self.settings, CAPTCHA_FIELD, "") or "")
            if text.strip():
                captcha_input = login.captcha.input or ""
                if login.selectors:
                    element = selectors.query_selector(document, captcha_input)
                    if element is None:
                        raise CardigannConfigException(f"Login failed: No captcha input found using {captcha_input}")
                    captcha_input = str(element.get("name"))
                pairs[captcha_input] = text

        # clear the landing page, otherwise an old one might be used for a new relogin
        _landings.pop(self.settings.definition_file, None)

        if form.get("enctype") == "multipart/form-data":
            boundary = "---------------------------" + str(time.time()).replace(".", "")
            parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}' for k, v in pairs.items()]
            body = "\r\n".join([*parts, f"--{boundary}--"]).encode(self.encoding, errors="replace")
            content_type = f"multipart/form-data; boundary={boundary}"
            request = self._request(submit_url, method="POST", body=body, cookies=cookies, allow_auto_redirect=True, headers={**headers, "Content-Type": content_type, "Referer": self.site_link})
        else:
            body = _form_body(list(pairs.items()), self.encoding)
            request = self._request(
                submit_url, method="POST", body=body, cookies=cookies, allow_auto_redirect=True, suppress_http_error=True,
                headers={**headers, "Content-Type": "application/x-www-form-urlencoded", "Referer": login_url},
            )  # fmt: skip
        result = await self.http(request)
        # TODO(ref): Prowlarr keeps only the login response's cookies; the login page's (often the session) are kept too.
        self._check_for_error(result, login.error)
        await self._update_cookies({**cookies, **result.get_cookies()}, utcnow() + timedelta(days=30))

    def _cached_landing(self) -> _Landing | None:
        landing = _landings.get(self.settings.definition_file)
        if landing is not None and landing.expires < time.monotonic():
            _landings.pop(self.settings.definition_file, None)
            return None
        return landing

    async def get_configuration_for_setup(self, automatic_login: bool) -> dict[str, Any] | None:
        """GetConfigurationForSetup: load the login page (and its captcha) for a form login."""
        login = self.cdef.login
        if login is None or login.method != "form":
            return None
        variables = self.base_variables()
        headers = self._login_headers(variables)
        login_url = prowlarr.absolute_uri(self.site_link, self.template(login.path, variables) or "")
        cookies = cookie_header_to_dict("; ".join(login.cookies)) if login.cookies is not None else {}
        landing = await self.http(self._request(login_url, cookies=cookies, headers={**headers, "Referer": self.site_link}, allow_auto_redirect=self.cdef.followredirect))
        state = _Landing(selectors.parse_html(landing.text), {**cookies, **landing.get_cookies()}, time.monotonic() + LANDING_TTL)
        _landings[self.settings.definition_file] = state

        captcha = await self._get_captcha(state, login_url, headers) if login.captcha is not None else None
        if captcha is not None and automatic_login:
            raise CardigannConfigException("Found captcha during automatic login, aborting")
        return captcha

    async def _get_captcha(self, state: _Landing, login_url: str, headers: dict[str, str]) -> dict[str, Any] | None:
        captcha = self.cdef.login.captcha  # type: ignore[union-attr]
        if captcha.type != "image":
            raise NotImplementedError(f'Captcha type "{captcha.type}" is not implemented')
        element = selectors.query_selector(state.document, captcha.selector or "")
        if element is None:
            log.debug("CardigannIndexer (%s): No captcha image found", self.cdef.id)
            return None
        captcha_url = prowlarr.absolute_uri(login_url, str(element.get("src") or ""))
        response = await self.http(self._request(captcha_url, cookies=dict(state.cookies), headers={**headers, "Referer": login_url}))
        if response.get_cookies():
            state.cookies = {**state.cookies, **response.get_cookies()}
        return {"type": "image", "content_type": response.content_type, "image": base64.b64encode(response.content).decode("ascii")}

    # -- parsing (CardigannParser.ParseResponse) --

    def parse_response(self, response: HttpResponse, cardigann: CardigannRequest) -> list[ReleaseInfo]:
        if response.has_http_redirect and response.redirect_url:
            log.warning("Redirected to %s from indexer request", response.redirect_url)
            if "/login.php" in response.redirect_url.lower():
                raise IndexerException(
                    "We are being redirected to the login page. Most likely your session expired or was killed. Recheck your cookie or credentials and try testing the indexer.",
                    response,
                )
            raise IndexerException(f"Redirected to {response.redirect_url} from indexer request", response)
        if response.status_code != 200:
            raise IndexerException(f"Unexpected response status {response.status_code} code from indexer request", response)

        results = response.text
        variables = cardigann.variables
        search = self.cdef.search
        search_url = cardigann.url
        response_block = cardigann.search_path.response
        releases: list[ReleaseInfo] = []

        if response_block is not None and response_block.type == "json":
            no_results = response_block.no_results_message
            if no_results is not None and ((no_results.strip() and no_results in results) or (not no_results.strip() and not results.strip())):
                return releases
            try:
                parsed = json.loads(results)
            except ValueError as e:
                log.error("Unable to parse JSON response from indexer")
                raise IndexerException("Error Parsing Json Response", response) from e
            if parsed is None:
                raise IndexerException("Error Parsing Json Response", response)

            if search.rows.count is not None:
                try:
                    count = self.handle_json_selector(search.rows.count, parsed, variables)
                    if count is not None and regex.fullmatch(r"\s*[+-]?\d+\s*", count) and int(count) < 1:
                        return releases
                except Exception as e:  # noqa: BLE001
                    log.debug("Failed to parse JSON rows count: %s", e)

            rows = selectors.json_parse_rows_selector(parsed, self.template(search.rows.selector) or "", self.tz, log)
            if rows is None:
                if search.rows.missing_attribute_equals_no_results:
                    return releases
                raise IndexerException("Error Parsing Rows Selector", response)

            for row in rows:
                selected = row
                if search.rows.attribute is not None:
                    selected = selectors.select_token(row, search.rows.attribute)
                    if selected is selectors.MISSING and search.rows.missing_attribute_equals_no_results:
                        continue
                if search.rows.multiple:
                    children = list(selected.values()) if isinstance(selected, dict) else selected if isinstance(selected, list) else None
                    if children is None or any(not isinstance(c, dict) for c in children):
                        raise CardigannException("Rows attribute isn't a collection of objects")
                    multiple = children
                elif isinstance(selected, dict):
                    multiple = [selected]
                else:
                    raise CardigannException("Rows attribute isn't an object")

                for mul_row in multiple:
                    release = ReleaseInfo()
                    for key, block in search.fields:
                        name, *modifiers = key.split("|")
                        variables_key = ".Result." + name
                        optional = key in OPTIONAL_FIELDS or "optional" in modifiers or block.optional
                        value = None
                        try:
                            parent = row if (block.selector or "").startswith("..") else mul_row
                            value = self.handle_json_selector(block, parent, variables, not optional)
                            if optional and not (value or "").strip():
                                default = self.template(block.default, variables)
                                if not (default or "").strip():
                                    variables[variables_key] = None
                                    continue
                                value = default
                            variables[variables_key] = self.parse_fields(value, name, release, modifiers, search_url)
                        except Exception as e:  # noqa: BLE001
                            if variables_key not in variables or optional:
                                variables[variables_key] = None
                            if optional:
                                continue
                            raise CardigannException(f"Error while parsing field={key}, selector={block.selector}, value={value or '<null>'}: {e}") from e
                    if self._skip_by_row_filters(row):
                        continue
                    releases.append(release)
        else:
            is_xml = response_block is not None and response_block.type == "xml"
            parse = selectors.parse_xml if is_xml else selectors.parse_html
            document = parse(results)
            if search.preprocessingfilters is not None:
                results = self.filters(results, search.preprocessingfilters, variables) or ""
                document = parse(results)
            rows = selectors.query_selector_all(document, self.template(search.rows.selector, variables) or "")

            # merge following rows for After selector
            after = search.rows.after
            if after > 0:
                i = 0
                while i < len(rows):
                    current = rows[i]
                    for j in range(after):
                        for node in list(rows[i + j + 1].contents):
                            current.append(node)
                    del rows[i + 1 : i + 1 + after]
                    i += 1

            for row in rows:
                try:
                    release = ReleaseInfo()
                    for key, block in search.fields:
                        name, *modifiers = key.split("|")
                        variables_key = ".Result." + name
                        optional = key in OPTIONAL_FIELDS or "optional" in modifiers or block.optional
                        value = None
                        try:
                            value = self.handle_selector(block, row, variables, not optional)
                            if optional and not (value or "").strip():
                                default = self.template(block.default, variables)
                                if not (default or "").strip():
                                    variables[variables_key] = None
                                    continue
                                value = default
                            variables[variables_key] = self.parse_fields(value, name, release, modifiers, search_url)
                        except Exception as e:  # noqa: BLE001
                            if variables_key not in variables or optional:
                                variables[variables_key] = None
                            if optional:
                                continue
                            log.debug("Error while parsing field=%s, selector=%s, value=%s: %s", key, block.selector, value or "<null>", e)

                    if self._skip_by_row_filters(row):
                        continue

                    # if DateHeaders is set go through the previous rows and look for the header selector
                    date_headers = search.rows.dateheaders
                    if release.publish_date == _MIN_DATE and date_headers is not None:
                        previous = _previous_element(row)
                        value = None
                        while previous is not None:
                            try:
                                value = self.handle_selector(date_headers, previous)
                                break
                            except Exception:  # noqa: BLE001, S110 - try the row before
                                pass
                            previous = _previous_element(previous)
                        if value is None and not date_headers.optional:
                            raise CardigannException(f"No date header row found for {release}")
                        if value is not None:
                            release.publish_date = from_unknown(value, self.tz).astimezone(UTC)
                    releases.append(release)
                except Exception as e:  # noqa: BLE001
                    log.error("CardigannIndexer (%s): Error while parsing row '%s':\n\n%s", self.cdef.id, selectors.outer_html(row), e)
            # Mastarr: the parsed page (megabytes of nodes pointing at each other) waits for a rare full garbage
            # collection once the releases are read from it; take it apart now (the releases hold plain strings)
            document.decompose()

        for release in releases:
            # generate magnet link from info hash (not allowed for private sites)
            if release.magnet_url is None and (release.info_hash or "").strip() and self.cdef.type != "private":
                try:
                    release.magnet_url = build_public_magnet_link(release.info_hash, release.title)  # type: ignore[arg-type]
                except ValueError as e:
                    log.debug("%s: %s", self.cdef.id, e)
            # generate info hash from magnet link
            if release.magnet_url is not None and not (release.info_hash or "").strip():
                release.info_hash = info_hash_from_magnet(release.magnet_url)
            # Add Internal flag if description starts with Internal
            if (release.description or "").strip() and release.description.startswith("Internal"):  # type: ignore[union-attr]
                release.add_flag(IndexerFlag.INTERNAL)
        log.debug("Cardigann (%s): Got %d releases", self.cdef.id, len(releases))
        return releases

    def _skip_by_row_filters(self, row: Any) -> bool:
        """ParseRowFilters: andmatch runs after the search; nothing skips a row here."""
        for f in self.cdef.search.rows.filters or []:
            if f["name"] == "strdump":
                log.debug("CardigannIndexer (%s): row strdump: %s", self.cdef.id, row)
            elif f["name"] != "andmatch":
                log.error("CardigannIndexer (%s): Unsupported rows filter: %s", self.cdef.id, f["name"])
        return False

    def parse_fields(self, value: str | None, name: str, release: ReleaseInfo, modifiers: list[str], search_url: str) -> str | None:
        """CardigannParser.ParseFields: set the release from a field and return what `.Result.<field>` holds."""
        if name == "download":
            if not value:
                release.download_url = None
                return None
            if value.startswith("magnet:"):
                release.magnet_url = value
            else:
                release.download_url = prowlarr.absolute_uri(search_url, value)
                value = release.download_url
            release.guid = value
        elif name == "magnet":
            release.magnet_url = value
        elif name == "infohash":
            release.info_hash = value
        elif name == "details":
            release.info_url = prowlarr.absolute_uri(search_url, value)  # type: ignore[arg-type]
            value = release.info_url
        elif name == "comments":
            url = prowlarr.absolute_uri(search_url, value)  # type: ignore[arg-type]
            release.comment_url = release.comment_url or url
            value = url
        elif name == "title":
            release.title = (release.title or "") + (value or "") if "append" in modifiers else (value or "")
            value = release.title
        elif name == "description":
            release.description = (release.description or "") + (value or "") if "append" in modifiers else value
            value = release.description
        elif name in ("category", "categorydesc"):
            if "noappend" in modifiers:
                log.warning('The "noappend" modifier is deprecated. Please switch to "default". See the Definition Format in the Wiki for more information.')
            cats = self.categories.map_tracker_cat_to_newznab(value) if name == "category" else self.categories.map_tracker_cat_desc_to_newznab(value)
            if cats:
                ids = [c.id for c in cats]
                release.categories = ids if "noappend" in modifiers else list(dict.fromkeys([*release.categories, *ids]))
            if (value or "").strip() and not release.categories:
                log.warning("[%s] Invalid category for value: '%s'", self.cdef.id, value)
            else:
                value = _CATEGORY_LIST
        elif name == "size":
            release.size = get_bytes(value)  # type: ignore[arg-type]
            value = str(release.size)
        elif name == "leechers":
            leechers = coerce_long(value)
            leechers = leechers if leechers < 5_000_000 else 0  # to fix #6558
            release.peers = leechers if release.peers is None else release.peers + leechers
            value = str(leechers)
        elif name == "seeders":
            seeders = coerce_int(value)
            release.seeders = seeders if seeders < 5_000_000 else 0  # to fix #6558
            release.peers = release.seeders if release.peers is None else release.peers + release.seeders
            value = str(release.seeders)
        elif name == "date":
            published = from_unknown(value, self.tz)  # type: ignore[arg-type]
            release.publish_date = published.astimezone(UTC)
            value = format_rfc1123z(published)
        elif name == "files":
            release.files = coerce_int(value)
            value = str(release.files)
        elif name == "grabs":
            release.grabs = coerce_int(value)
            value = str(release.grabs)
        elif name == "downloadvolumefactor":
            release.download_volume_factor = coerce_double(value)
            value = _number(release.download_volume_factor)
        elif name == "uploadvolumefactor":
            release.upload_volume_factor = coerce_double(value)
            value = _number(release.upload_volume_factor)
        elif name == "minimumratio":
            release.minimum_ratio = coerce_double(value)
            value = _number(release.minimum_ratio)
        elif name == "minimumseedtime":
            release.minimum_seed_time = coerce_long(value)
            value = str(release.minimum_seed_time)
        elif name in ("imdb", "imdbid", "tmdbid", "rageid", "tvdbid", "tvmazeid", "traktid", "doubanid"):
            number = int(get_long_from_string(value) or 0)
            attribute = {"imdb": "imdb_id", "imdbid": "imdb_id", "tmdbid": "tmdb_id", "rageid": "tv_rage_id", "tvdbid": "tvdb_id"}.get(name)
            if attribute is not None:
                setattr(release, attribute, number)
            value = str(number)
        elif name == "poster":
            value = prowlarr.absolute_uri(search_url, value) if (value or "").strip() else None  # type: ignore[arg-type]
        elif name == "genre":
            parts = [p.strip() for p in _GENRE_DELIMITERS.split(value or "") if p.strip()]
            release.genres = [g.replace("_", " ") for g in dict.fromkeys([*release.genres, *parts])]
            value = ", ".join(release.genres)
        elif name == "year":
            value = str(coerce_int(value))
        return value

    # -- download (Cardigann.GetDownloadRequest, CardigannRequestGenerator.DownloadRequest) --

    async def get_download_request(self, link: str) -> HttpRequest:
        cookies = dict(await self._get_cookies())
        method = "GET"
        variables = self.uri_variables(self.base_variables(), link, ".DownloadUri")
        download = self.cdef.download
        headers = self.custom_headers((download.headers if download else None) or self.cdef.search.headers, variables)

        if download is not None:
            response: HttpResponse | None = None
            page = self._request(link, cookies=cookies, headers=headers, allow_auto_redirect=True)
            before = download.before
            if before is not None:
                if before.pathselector is not None:
                    response = await self.http(replace(page))
                    before = replace(before, path=self._match_selector(response, before.pathselector, variables))
                response = await self._handle_request(before, variables, link, cookies)
            if download.method == "post":
                method = "POST"

            if download.infohash is not None:
                infohash = download.infohash
                try:
                    if not infohash.usebeforeresponse or download.before is None or response is None:
                        response = await self.http(replace(page))
                    info_hash = self._match_selector(response, infohash.hash, variables) if infohash.hash else None
                    if info_hash is None:
                        raise CardigannException("InfoHash selectors didn't match hash.")
                    title = self._match_selector(response, infohash.title, variables) if infohash.title else None
                    if title is None:
                        raise CardigannException("InfoHash selectors didn't match title.")
                    return self._request(build_public_magnet_link(info_hash, title), method=method, cookies=cookies, headers=headers)
                except Exception:  # noqa: BLE001 - fall back to the link itself
                    log.error(
                        "CardigannIndexer (%s): Exception with InfoHash block with hashSelector %s and titleSelector %s",
                        self.cdef.id, infohash.hash.selector if infohash.hash else None, infohash.title.selector if infohash.title else None,
                    )  # fmt: skip
            elif download.selectors:
                for selector in download.selectors:
                    query_selector = self.template(selector.selector, variables)
                    try:
                        if not selector.usebeforeresponse or download.before is None or response is None:
                            response = await self.http(replace(page))
                        href = self._match_selector(response, selector, variables, debug_match=True)
                        if href is None:
                            continue
                        torrent_link = prowlarr.absolute_uri(link, href)
                        if not torrent_link.startswith("magnet:") and self.cdef.test_link_torrent:
                            test = await self.http(self._request(torrent_link, cookies=cookies, headers=headers, allow_auto_redirect=True))
                            if test.content[:1] and test.content[:1] != b"d":
                                log.debug("%s: Download selector %s's torrent file is invalid, retrying with next available selector", self.cdef.id, query_selector)
                                continue
                        return self._request(torrent_link, method=method, cookies=cookies, headers=headers)
                    except Exception as e:  # noqa: BLE001
                        log.error("%s: An exception occurred while trying selector %s, retrying with next available selector. %s", self.cdef.id, query_selector, e)
                raise CardigannException(f"Download selectors didn't match for {link}")

        return self._request(link, method=method, cookies=cookies, headers=headers)

    async def _handle_request(self, block: RequestBlock, variables: dict[str, Any], referer: str, cookies: dict[str, str]) -> HttpResponse:
        """HandleRequest: a download block's `before` request."""
        url = prowlarr.absolute_uri(self.site_link, self.template(block.path, variables) or "")
        method = "POST" if (block.method or "").lower() == "post" else "GET"
        inputs = [(k, self.template(v, variables)) for k, v in (block.inputs or {}).items()]
        body = None
        headers = self.custom_headers((self.cdef.download.headers if self.cdef.download else None) or self.cdef.search.headers, variables)
        if method == "GET" and inputs:
            if "?" not in url:
                url += "?"
            url += block.queryseparator.join(f"{k}={web_url_encode(v or '', self.encoding)}" for k, v in inputs)
        elif method == "POST":
            body = _form_body(inputs, self.encoding)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        log.debug("CardigannIndexer (%s): handleRequest() %s %s", self.cdef.id, method, url)
        return await self.http(self._request(url, method=method, body=body, cookies=cookies, headers={**headers, "Referer": referer}))

    def _match_selector(self, response: HttpResponse, selector: SelectorField, variables: dict[str, Any], debug_match: bool = False) -> str | None:
        """MatchSelector."""
        selector_text = self.template(selector.selector, variables) or ""
        document = selectors.parse_html(response.text)
        element = selectors.query_selector(document, selector_text)
        if element is None:
            log.debug("CardigannIndexer (%s): Selector %s could not match any elements.", self.cdef.id, selector_text)
            return None
        if debug_match:
            log.debug("CardigannIndexer (%s): Download selector %s matched:%s", self.cdef.id, selector_text, selectors.outer_html(element))
        if selector.attribute is not None:
            value = element.get(selector.attribute)
            if value is None:
                raise CardigannException(f'Attribute "{selector.attribute}" is not set for element {selectors.outer_html(element)}')
        else:
            value = selectors.text_content(element)
        return self.filters(str(value), selector.filters, variables)


def filter_releases_by_query(releases: list[ReleaseInfo], criteria: prowlarr.SearchCriteria) -> list[ReleaseInfo]:
    """IndexerBase.FilterReleasesByQuery (the `andmatch` rows filter): at least two search terms in the title or
    description (one for a one-word search)."""
    if criteria.is_rss_search or criteria.is_id_search or criteria.search_term is None:
        return releases
    terms = [t for t in regex.split(r"[^\w]+", criteria.search_term) if t.strip() and len(t) > 1 and t.lower() not in _COMMON_WORDS]

    def matches(r: ReleaseInfo) -> int:
        return sum(1 for t in terms if t.lower() in (r.title or "").lower() or t.lower() in (r.description or "").lower())

    return [r for r in releases if (matches(r) > 1 if len(terms) > 1 else matches(r) > 0)]
