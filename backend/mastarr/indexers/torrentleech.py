"""TorrentLeech, ported from Prowlarr's Cardigann definition reference/Indexers/definitions/v11/torrentleech.yml.

Prowlarr no longer has a native TorrentLeech class; it runs this YAML through the Cardigann engine.
This module is that definition executed by a port of the parts of the engine it uses:
CardigannRequestGenerator (template variables, form login, search URL), CardigannParser (JSON rows),
Cardigann (capabilities, login detection) and Prowlarr's HttpIndexerBase/IndexerBase/ReleaseSearchService
(criteria from a Torznab query, pagination and capability gates, CleanupReleases, category filter).

Radarr/Sonarr requests are decoded into Prowlarr search criteria exactly as Prowlarr's Torznab endpoint
would receive them, so the TorrentLeech URLs match what a Radarr -> Prowlarr -> TorrentLeech setup sends.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import regex
from bs4 import BeautifulSoup

from mastarr.db import utcnow
from mastarr.indexers import newznab_categories as std
from mastarr.indexers import prowlarr, status
from mastarr.indexers.base import Indexer, db_call
from mastarr.indexers.categories import IndexerCapabilitiesCategories
from mastarr.indexers.exceptions import CloudFlareProtectionException, HttpException, IndexerAuthException, IndexerException, TooManyRequestsException
from mastarr.indexers.generators import IndexerRequest, NewznabCapabilities
from mastarr.indexers.http import HttpRequest, HttpResponse, is_cloudflare_protected
from mastarr.indexers.prowlarr import SearchCriteria, criteria_from_request
from mastarr.indexers.parse_util import (
    coerce_double,
    coerce_int,
    coerce_long,
    get_bytes,
    get_long_from_string,
    web_url_encode,
)
from mastarr.indexers.release import IndexerFlag, ReleaseInfo
from mastarr.indexers.settings import TORRENTLEECH_REQUEST_DELAY, TorrentLeechSettings
from mastarr.indexers.cardigann.template import apply_filters, apply_go_template_text

log = logging.getLogger(__name__)

DEFINITION_ID = "torrentleech"

# caps.categorymappings: (tracker id, torznab category name, description)
CATEGORY_MAPPINGS: list[tuple[int, str, str]] = [
    (8, "Movies/SD", "Movies Cam"),
    (9, "Movies/SD", "Movies TS/TC"),
    (11, "Movies/SD", "Movies DVDRip/DVDScreener"),
    (37, "Movies/WEB-DL", "Movies WEBRip"),
    (43, "Movies/HD", "Movies HDRip"),
    (14, "Movies/HD", "Movies BlurayRip"),
    (12, "Movies/DVD", "Movies DVD-R"),
    (13, "Movies/BluRay", "Movies Bluray"),
    (47, "Movies/UHD", "Movies 4K"),
    (15, "Movies", "Movies Boxsets"),
    (29, "Movies/Other", "Documentaries"),
    (26, "TV/SD", "TV Episodes"),
    (32, "TV/HD", "TV Episodes HD"),
    (27, "TV", "TV Boxsets"),
    (17, "PC/Games", "Games PC"),
    (42, "PC/Mac", "Games Mac"),
    (18, "Console/XBox", "Games XBOX"),
    (19, "Console/XBox 360", "Games XBOX360"),
    (40, "Console/XBox One", "Games XBOXONE"),
    (20, "Console/PS3", "Games PS2"),
    (21, "Console/PS3", "Games Mac"),
    (39, "Console/PS4", "Games PS4"),
    (49, "Console/PS4", "Games PS5"),
    (22, "Console/PSP", "Games PSP"),
    (28, "Console/Wii", "Games Wii"),
    (30, "Console/NDS", "Games Nintendo DS"),
    (48, "Console/Other", "Games Nintendo Switch"),
    (23, "PC/ISO", "PC ISO"),
    (24, "PC/Mac", "PC Mac"),
    (25, "PC/Mobile-Other", "PC Mobile"),
    (33, "PC/0day", "PC 0-day"),
    (38, "Other", "Education"),
    (34, "TV/Anime", "TV Anime"),
    (35, "TV", "TV Cartoons"),
    (45, "Books/EBook", "Books EBooks"),
    (46, "Books/Comics", "Books Comics"),
    (31, "Audio", "Audio"),
    (16, "Audio/Video", "Music videos"),
    (36, "Movies/Foreign", "Movies Foreign"),
    (44, "TV/Foreign", "TV Foreign"),
]
DEFAULT_CATEGORIES: list[str] = []  # no mapping is marked `default: true`

LOGIN_PATH = "user/account/login/"
LOGIN_FORM = 'form[name="login-form"]'
LOGIN_INPUTS = {"username": "{{ .Config.username }}", "password": "{{ .Config.password }}", "alt2FAToken": "{{ .Config.alt2fatoken }}"}
LOGIN_ERRORS: list[tuple[str, str | None]] = [
    ("p.text-danger", None),
    ('.login-container h2:-soup-contains("One Time Password")', "Your TorrentLeech account has 2FA enabled. Please recheck your indexer settings."),
    ('form[name="login-form"]', "Login page detected at {{ .Config.sitelink }}."),
]
LOGIN_TEST_SELECTOR = 'a[href="/user/account/logout"]'

SEARCH_PATH = (
    "torrents/browse/list{{ if .Categories }}/categories/{{ join .Categories \",\" }}{{ else }}{{ end }}"
    "{{ if or .Config.freeleech .Config.exclude_scene }}/facets/tags:{{ else }}{{ end }}"
    "{{ if .Config.freeleech }}FREELEECH{{ else }}{{ end }}{{ if and .Config.freeleech .Config.exclude_scene }},{{ else }}{{ end }}"
    "{{ if .Config.exclude_scene }}nonscene{{ else }}{{ end }}"
    "/{{ if .Query.IMDBID }}imdbID/{{ .Query.IMDBID }}/{{ else }}exact/1/query/{{ .Keywords }}/{{ end }}"
    "{{ if .Keywords }}{{ else }}newfilter/2/{{ end }}orderby/{{ .Config.sort }}/order/{{ .Config.type }}"
)
KEYWORDS_FILTERS = [
    # remove dashes at the beginning of keywords as they exclude search strings (see issue #3096)
    {"name": "re_replace", "args": [r"(^|\s)-", " "]},
    {"name": "append", "args": "{{ if .Config.exclude_archives }} -tags:rar{{ else }}{{ end }}"},
]
ROWS_SELECTOR = "torrentList"
ROWS_COUNT_SELECTOR = "$.numFound"
GENRES = (
    "Action, Adventure, Animation, Biography, Comedy, Crime, Documentary, Drama, Family, Fantasy, Game-Show, History, Horror, "
    "Kids, Music, Musical, Mystery, News, Reality-TV, Romance, Sci-Fi, Science-Fiction, Sport, Soap, Talk-Show, Thriller, War, Western"
)
_GENRE_SPLIT = regex.compile(r"[,\s/)(.;\[\]\"|:]")
# Cardigann OptionalFields
_OPTIONAL_FIELDS = {"imdb", "imdbid", "tmdbid", "rageid", "tvdbid", "tvmazeid", "traktid", "doubanid", "poster", "banner", "description", "genre"}


def _build_categories() -> IndexerCapabilitiesCategories:
    """Cardigann.ParseCardigannCapabilities: each mapping also creates a custom category (100000 + id)."""
    categories = IndexerCapabilitiesCategories()
    for tracker_id, cat_name, desc in CATEGORY_MAPPINGS:
        cat = std.get_cat_by_name(cat_name)
        if cat is None:
            raise ValueError(f"Unknown torznab category {cat_name}")
        categories.add_category_mapping(tracker_id, cat, desc)
    return categories


CATEGORIES = _build_categories()


CAPS = prowlarr.SearchCaps(movie=["q", "imdbid"], tv=["q", "season", "ep"], allow_raw_search=True)


def capabilities() -> NewznabCapabilities:
    """The caps Radarr/Sonarr would read from Prowlarr's Torznab feed for TorrentLeech."""
    return prowlarr.newznab_capabilities(CAPS, CATEGORIES)


def unsupported_capabilities(criteria: SearchCriteria) -> bool:
    return prowlarr.unsupported_capabilities(criteria, CAPS)


# -- the indexer ---------------------------------------------------------------------------------------


@dataclass
class _CardigannRequest:
    url: str
    variables: dict[str, Any]


class TorrentLeech(Indexer):
    implementation = "TorrentLeech"
    settings_model = TorrentLeechSettings
    settings: TorrentLeechSettings

    def __init__(self, definition: Any, timezone: str = "UTC") -> None:
        super().__init__(definition)
        # TorrentLeech dates follow the account profile's timezone; Prowlarr reads them as server-local time.
        try:
            self._tz = ZoneInfo(timezone)
        except Exception:  # noqa: BLE001
            self._tz = ZoneInfo("UTC")
        self._cookies: dict[str, str] | None = None
        self._landing: BeautifulSoup | None = None

    @property
    def rate_limit(self) -> float:
        return max(self.settings.rate_limit, TORRENTLEECH_REQUEST_DELAY)

    @property
    def site_link(self) -> str:
        return self.settings.base_url

    async def get_capabilities(self) -> NewznabCapabilities:
        return capabilities()

    async def page_size(self) -> int:
        return 100  # Math.Clamp(100, Math.Min(100, 100), 100)

    def describe(self, request: IndexerRequest) -> str:
        return f"TorrentLeech t={request.search_type}{request.parameters}"

    # -- template variables (CardigannBase.GetBaseTemplateVariables) --

    def base_variables(self) -> dict[str, Any]:
        s = self.settings
        return {
            ".Config.sitelink": self.site_link,
            ".True": "True",
            ".False": None,
            ".Today.Year": str(datetime.now().year),
            ".Config.username": s.username,
            ".Config.password": s.password,
            ".Config.alt2fatoken": s.alt2fatoken,
            ".Config.freeleech": ".True" if s.freeleech else None,
            ".Config.exclude_scene": ".True" if s.exclude_scene else None,
            ".Config.exclude_archives": ".True" if s.exclude_archives else None,
            ".Config.sort": s.sort,
            ".Config.type": s.type,
        }

    # -- request building (CardigannRequestGenerator.GetSearchRequests + GetRequest) --

    def build_search_request(self, criteria: SearchCriteria) -> _CardigannRequest:
        variables = self.base_variables()
        variables.update(
            {
                ".Query.Type": criteria.search_type,
                ".Query.Q": criteria.search_term,
                ".Query.Categories": criteria.categories,
                ".Query.Limit": str(criteria.limit) if criteria.limit is not None else None,
                ".Query.Offset": str(criteria.offset) if criteria.offset is not None else None,
                ".Query.Series": None,
                ".Query.Movie": None,
                ".Query.Year": None,
                ".Query.IMDBID": None,
                ".Query.IMDBIDShort": None,
                ".Query.TMDBID": None,
                ".Query.Episode": None,
                ".Query.Ep": None,
                ".Query.Season": None,
            }
        )
        if criteria.search_type in ("movie", "tvsearch"):
            variables[".Query.Year"] = str(criteria.year) if criteria.year is not None else None
            variables[".Query.IMDBID"] = criteria.full_imdb_id
            variables[".Query.IMDBIDShort"] = criteria.imdb_id
            variables[".Query.TMDBID"] = str(criteria.tmdb_id) if criteria.tmdb_id is not None else None
        if criteria.search_type == "tvsearch":
            variables[".Query.Ep"] = criteria.episode
            variables[".Query.Season"] = str(criteria.season) if criteria.season is not None else None
            variables[".Query.Episode"] = criteria.episode_search_string

        mapped = CATEGORIES.map_torznab_caps_to_trackers(criteria.categories)
        if not mapped:
            mapped = list(DEFAULT_CATEGORIES)

        tokens = [variables[f".Query.{k}"] for k in ("Q", "Series", "Movie", "Year") if variables[f".Query.{k}"] and variables[f".Query.{k}"].strip()]
        if variables[".Query.Episode"] and variables[".Query.Episode"].strip():
            tokens.append(variables[".Query.Episode"])
        variables[".Query.Keywords"] = " ".join(tokens)
        variables[".Keywords"] = apply_filters(variables[".Query.Keywords"], KEYWORDS_FILTERS, variables)
        variables[".Categories"] = mapped

        # HttpUtility.UrlPathEncode only encodes spaces; Prowlarr uses UrlEncode and swaps + for %20.
        path = (apply_go_template_text(SEARCH_PATH, variables, web_url_encode) or "").replace("+", "%20")
        return _CardigannRequest(self._resolve(path), variables)

    def _resolve(self, path: str, base: str | None = None) -> str:
        return prowlarr.absolute_uri(base or self.site_link, path)

    # -- fetching (Prowlarr HttpIndexerBase.FetchIndexerResponse with the Cardigann login hooks) --

    async def fetch_page(self, request: IndexerRequest) -> list[ReleaseInfo]:
        criteria = criteria_from_request(request)
        if prowlarr.skip_request(criteria, CAPS, CATEGORIES):
            log.debug("Search skipped due to unsupported capabilities used: %s", self)
            return []

        cardigann = self.build_search_request(criteria)
        log.debug("Adding request for %s: %s", self, cardigann.url)
        response = await self._fetch_indexer_response(cardigann.url)
        releases = self.parse_response(response, cardigann.variables)
        return prowlarr.dispatch_filter(prowlarr.cleanup(releases), criteria, CATEGORIES)

    async def _load_cookies(self) -> dict[str, str]:
        if self._cookies is None:
            self._cookies = await db_call(status.get_cookies, self.definition.id) or {}
        return self._cookies

    async def _save_cookies(self, cookies: dict[str, str] | None, expiration: datetime | None) -> None:
        self._cookies = cookies or {}
        await db_call(status.update_cookies, self.definition.id, cookies, expiration)

    async def _fetch_indexer_response(self, url: str) -> HttpResponse:
        cookies = await self._load_cookies()
        response = await self.http(HttpRequest(url, cookies=dict(cookies), suppress_http_error=True, encoding="utf-8"))

        if self.check_if_login_is_needed(response):
            log.debug("Attempting to re-auth based on indexer search response")
            await self.do_login()
            response = await self.http(HttpRequest(url, cookies=dict(self._cookies or {}), suppress_http_error=True, encoding="utf-8"))

        if is_cloudflare_protected(response):
            raise CloudFlareProtectionException(response)
        if response.has_http_error:
            log.warning("HTTP Error - %s %s", response.status_code, url)
            if response.status_code == 429:
                raise TooManyRequestsException(response)
            if response.has_http_server_error:
                raise HttpException(response)

        await self._save_cookies(self._cookies, utcnow() + timedelta(days=30))
        return response

    def check_if_login_is_needed(self, response: HttpResponse) -> bool:
        """CardigannRequestGenerator.CheckIfLoginIsNeeded."""
        if response.has_http_redirect:
            return True
        if response.has_http_error:
            return True
        content_type = response.content_type
        if content_type is None or "text/html" in content_type:
            document = BeautifulSoup(response.text, "html.parser")
            if not document.select(LOGIN_TEST_SELECTOR):
                return True
        return False

    # -- login (CardigannRequestGenerator.DoLogin, method: form) --

    async def get_configuration_for_setup(self) -> None:
        login_url = self._resolve(LOGIN_PATH)
        landing = await self.http(HttpRequest(login_url, headers={"Referer": self.site_link}, encoding="utf-8"))
        self._cookies = landing.get_cookies()
        self._landing = BeautifulSoup(landing.text, "html.parser")

    async def do_login(self) -> None:
        if not self.settings.username or not self.settings.password:
            raise IndexerAuthException("Login failed: TorrentLeech username and password are required")
        login_url = self._resolve(LOGIN_PATH)
        if self._landing is None:
            await self.get_configuration_for_setup()
        if self._landing is None:
            raise IndexerAuthException(f"Login failed: Invalid document received from {login_url}")
        form = self._landing.select_one(LOGIN_FORM)
        if form is None:
            raise IndexerAuthException(f"Login failed: No form found on {login_url} using form selector {LOGIN_FORM}")

        pairs: dict[str, str] = {}
        for element in form.select("input"):
            name = element.get("name")
            if name is None or element.has_attr("disabled"):
                continue
            if (element.get("type") or "").lower() in ("checkbox", "radio") and not element.has_attr("checked"):
                continue
            pairs[str(name)] = str(element.get("value") or "")
        variables = self.base_variables()
        for key, template in LOGIN_INPUTS.items():
            pairs[key] = apply_go_template_text(template, variables) or ""

        submit_url = self._resolve(str(form.get("action") or ""), login_url)
        self._landing = None  # never reuse a landing page for a later re-login

        result = await self.http(
            HttpRequest(
                submit_url,
                method="POST",
                form=list(pairs.items()),
                cookies=dict(self._cookies or {}),
                headers={"Referer": login_url},
                allow_auto_redirect=True,
                suppress_http_error=True,
                encoding="utf-8",
            )
        )
        # Prowlarr keeps only the login response's cookies. Set-Cookie headers from the whole redirect chain
        # are merged here, with the landing page's cookies underneath, so a session set on the 302 survives.
        cookies = {**(self._cookies or {}), **result.get_cookies()}
        self._check_for_error(result)
        await self._save_cookies(cookies, utcnow() + timedelta(days=30))

    def _check_for_error(self, result: HttpResponse) -> None:
        """CardigannRequestGenerator.CheckForError."""
        if result.status_code == 401:
            raise HttpException(result)
        document = BeautifulSoup(result.text, "html.parser")
        variables = self.base_variables()
        for selector, message in LOGIN_ERRORS:
            selection = document.select_one(selector)
            if selection is not None:
                error_message = selection.get_text()
                if message is not None:
                    error_message = apply_go_template_text(message, variables) or ""
                raise IndexerAuthException(f"Error: {error_message.strip()}")

    # -- parsing (CardigannParser.ParseResponse, JSON branch) --

    def parse_response(self, response: HttpResponse, variables: dict[str, Any]) -> list[ReleaseInfo]:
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

        try:
            parsed = json.loads(response.text)
        except json.JSONDecodeError as e:
            log.error("Unable to parse JSON response from indexer")
            raise IndexerException("Error Parsing Json Response", response) from e
        if parsed is None:
            raise IndexerException("Error Parsing Json Response", response)

        count = _json_string(_select_token(parsed, ROWS_COUNT_SELECTOR))
        try:
            if count is not None and int(count) < 1:
                return []
        except ValueError:
            pass

        rows = _select_token(parsed, ROWS_SELECTOR)
        if not isinstance(rows, list):
            raise IndexerException("Error Parsing Rows Selector", response)

        releases = []
        for row in rows:
            if not isinstance(row, dict):
                continue
            releases.append(self._parse_row(row, dict(variables), response.url))
        # Cardigann post-processing: Internal flag when the description says so (private site: no magnets)
        for r in releases:
            if r.description and r.description.startswith("Internal"):
                r.add_flag(IndexerFlag.INTERNAL)
        return releases

    def _parse_row(self, row: dict[str, Any], variables: dict[str, Any], search_url: str) -> ReleaseInfo:
        r = ReleaseInfo()
        r.peers = None

        def field_value(name: str, value: str | None) -> None:
            key = f".Result.{name}"
            optional = name in _OPTIONAL_FIELDS
            if optional and (value is None or not value.strip()):
                variables[key] = None
                return
            variables[key] = self._parse_field(value, name, r, search_url)

        # category
        field_value("category", _json_string(row.get("categoryID")))
        # title_test (optional): remove [REQ]/[REQUEST]
        try:
            title_test = apply_filters(_json_string(row.get("name")), [{"name": "re_replace", "args": [r"(?i)^\[REQ(UEST(ED)?)?\]\s*", ""]}], variables)
        except ValueError:
            title_test = None
        variables[".Result.title_test"] = title_test if title_test and title_test.strip() else None
        field_value("title", apply_go_template_text("{{ if .Result.title_test }}{{ .Result.title_test }}{{ else }}TorrentLeech did not provide a title{{ end }}", variables))
        field_value("_id", _required(row, "fid"))
        field_value("_filename", _required(row, "filename"))
        field_value("details", apply_go_template_text("/torrent/{{ .Result._id }}", variables))
        field_value("download", apply_go_template_text("/download/{{ .Result._id }}/{{ .Result._filename }}", variables))
        field_value("genre", apply_filters(_json_string(row.get("tags")), [{"name": "validate", "args": GENRES}], variables))
        field_value("description", apply_go_template_text("{{ .Result.genre }}", variables))
        field_value("imdbid", _json_string(row.get("imdbID")))
        field_value("seeders", _required(row, "seeders"))
        field_value("leechers", _required(row, "leechers"))
        field_value("grabs", _required(row, "completed"))
        field_value("date", self._dateparse(_required(row, "addedTimestamp")))
        field_value("size", _required(row, "size"))
        if "download_multiplier" not in row:
            raise IndexerException("Selector \"download_multiplier\" didn't match JSON content")
        # case: 0 -> 0 (freeleech), "*" -> 1 (not free)
        field_value("downloadvolumefactor", "0" if _json_string(row["download_multiplier"]) == "0" else "1")
        field_value("uploadvolumefactor", "1")
        field_value("minimumratio", "1.0")
        # 10 days for registered users, less for upgraded users
        field_value("minimumseedtime", "864000")
        return r

    def _dateparse(self, value: str) -> str:
        # dateparse "yyyy-MM-dd HH:mm:ss" gives a local time (Unspecified kind in .NET). On a layout
        # mismatch the filter keeps the text and DateTimeUtil.FromUnknown parses it instead.
        try:
            parsed = datetime.strptime(value.strip(), "%Y-%m-%d %H:%M:%S")
        except ValueError:
            parsed = datetime.fromisoformat(value.strip())
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=self._tz)
        return parsed.isoformat()

    def _parse_field(self, value: str | None, name: str, r: ReleaseInfo, search_url: str) -> str | None:
        """CardigannParser.ParseFields for the fields TorrentLeech defines."""
        if name == "download":
            if not value:
                r.download_url = None
                return None
            if value.startswith("magnet:"):
                r.magnet_url = value
            else:
                r.download_url = self._resolve(value, search_url)
                value = r.download_url
            r.guid = value
        elif name == "details":
            r.info_url = self._resolve(value or "", search_url)
            value = r.info_url
        elif name == "title":
            r.title = value or ""
        elif name == "description":
            r.description = value
        elif name == "category":
            cats = CATEGORIES.map_tracker_cat_to_newznab(value)
            if cats:
                r.categories = list(dict.fromkeys([*r.categories, *(c.id for c in cats)]))
            if value and value.strip() and not r.categories:
                log.warning("[%s] Invalid category for value: '%s'", DEFINITION_ID, value)
        elif name == "size":
            r.size = get_bytes(value or "")
            value = str(r.size)
        elif name == "leechers":
            leechers = coerce_long(value)
            leechers = leechers if leechers < 5_000_000 else 0  # to fix #6558
            r.peers = leechers if r.peers is None else r.peers + leechers
            value = str(leechers)
        elif name == "seeders":
            seeders = coerce_int(value)
            r.seeders = seeders if seeders < 5_000_000 else 0  # to fix #6558
            r.peers = r.seeders if r.peers is None else r.peers + r.seeders
            value = str(r.seeders)
        elif name == "date":
            r.publish_date = datetime.fromisoformat(value or "").astimezone(ZoneInfo("UTC"))
        elif name == "grabs":
            r.grabs = coerce_int(value)
            value = str(r.grabs)
        elif name == "downloadvolumefactor":
            r.download_volume_factor = coerce_double(value)
        elif name == "uploadvolumefactor":
            r.upload_volume_factor = coerce_double(value)
        elif name == "minimumratio":
            r.minimum_ratio = coerce_double(value)
        elif name == "minimumseedtime":
            r.minimum_seed_time = coerce_long(value)
        elif name in ("imdb", "imdbid"):
            r.imdb_id = int(get_long_from_string(value) or 0)
            value = str(r.imdb_id)
        elif name == "genre":
            parts = [p.strip() for p in _GENRE_SPLIT.split(value or "") if p.strip()]
            r.genres = list(dict.fromkeys([*r.genres, *parts]))
            r.genres = [g.replace("_", " ") for g in r.genres]
            value = ", ".join(r.genres)
        return value

    # -- download: GET with the session cookies (no download block in the definition) --

    async def get_download_request(self, link: str) -> HttpRequest:
        return HttpRequest(link, cookies=dict(await self._load_cookies()), encoding="utf-8")


def _select_token(obj: Any, selector: str) -> Any:
    """JToken.SelectToken for the simple paths the definition uses ("$.numFound", "torrentList")."""
    path = selector[2:] if selector.startswith("$.") else selector.lstrip("$")
    current = obj
    for part in filter(None, path.split(".")):
        if not isinstance(current, dict) or part not in current:
            return None
        current = current[part]
    return current


def _json_string(value: Any) -> str | None:
    """JToken.Value<string>() (arrays are joined with ",", as HandleJsonSelector does)."""
    if value is None:
        return None
    if isinstance(value, list):
        return ",".join(s for s in (_json_string(v) for v in value) if s is not None)
    if isinstance(value, bool):
        return "True" if value else "False"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value).strip()


def _required(row: dict[str, Any], key: str) -> str:
    if key not in row:
        raise IndexerException(f'Selector "{key}" didn\'t match JSON content')
    return _json_string(row[key]) or ""
