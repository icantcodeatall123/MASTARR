"""Torznab feed and capabilities parsing.

Ported from Radarr/Sonarr src/NzbDrone.Core/Indexers/{RssParser,TorrentRssParser,XmlCleaner,XElementExtensions}.cs,
Torznab/TorznabRssParser.cs and Newznab/NewznabCapabilitiesProvider.ParseCapabilities. Radarr and Sonarr
differ only in which ids they read and whether the title is HTML-decoded; both are kept.
"""

from __future__ import annotations

import html
import logging
import uuid
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin

import regex

from mastarr.indexers.exceptions import (
    ApiKeyException,
    IndexerException,
    RequestLimitReachedException,
    SizeParsingException,
    TorznabException,
    UnsupportedFeedException,
)
from mastarr.indexers.generators import NewznabCapabilities, NewznabCategory
from mastarr.indexers.http import HttpResponse
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.common import try_parse_int, try_parse_long, xml_replace_unicode

log = logging.getLogger(__name__)

NS = "{http://torznab.com/schemas/2015/feed}"

NZB_ENCLOSURE_MIME_TYPE = "application/x-nzb"
TORRENT_ENCLOSURE_MIME_TYPE = "application/x-bittorrent"
MAGNET_ENCLOSURE_MIME_TYPE = "application/x-bittorrent;x-scheme-handler/magnet"
USENET_ENCLOSURE_MIME_TYPES = (NZB_ENCLOSURE_MIME_TYPE,)
TORRENT_ENCLOSURE_MIME_TYPES = (TORRENT_ENCLOSURE_MIME_TYPE, MAGNET_ENCLOSURE_MIME_TYPE)

# -- XmlCleaner / XElementExtensions -----------------------------------------------------------------

_REPLACE_ENTITIES = regex.compile(r"&[a-z]+;", regex.IGNORECASE)
_REMOVE_TIME_ZONE = regex.compile(r"\s[A-Z]{2,4}$")


def _replace_entity(match: regex.Match[str]) -> str:
    # WebUtility.HtmlDecode, then the first char as a numeric entity (unknown entities decode to "&...").
    character = html.unescape(match.group(0))
    return f"&#{ord(character[0])};"


def replace_entities(content: str) -> str:
    return _REPLACE_ENTITIES.sub(_replace_entity, content)


def load_xml(content: str) -> ET.Element:
    """RssParser.LoadXmlDocument."""
    content = replace_entities(content)
    content = xml_replace_unicode(content)
    return ET.fromstring(content)


def try_get_value(item: ET.Element, name: str, default: str = "") -> str:
    element = item.find(name)
    return (element.text or "") if element is not None else default


def parse_date(date_string: str) -> datetime:
    """XElementExtensions.ParseDate: invariant culture, assume UTC, returned as UTC."""
    stripped = date_string.strip()
    # .NET's DateTime.TryParse only knows GMT/UTC/Z; other zone names (MST, CEST) fail and are removed.
    zone = _REMOVE_TIME_ZONE.search(stripped)
    if zone and zone.group(0).strip() not in ("GMT", "UTC", "UT"):
        return _parse_any_date(_REMOVE_TIME_ZONE.sub("", stripped))
    try:
        return _parse_any_date(stripped)
    except ValueError:
        return _parse_any_date(_REMOVE_TIME_ZONE.sub("", stripped))


def _parse_any_date(value: str) -> datetime:
    value = value.strip()
    parsed: datetime | None = None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, IndexError):
        parsed = None
    if parsed is None:
        for candidate in (value, value.replace("/", "-")):
            try:
                parsed = datetime.fromisoformat(candidate)
                break
            except ValueError:
                continue
    if parsed is None:
        raise ValueError(f"String '{value}' was not recognized as a valid DateTime.")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def is_well_formed_absolute_uri(url: str | None) -> bool:
    if not url or any(c.isspace() for c in url):
        return False
    scheme, sep, rest = url.partition(":")
    return bool(sep and scheme and scheme[0].isalpha() and rest)


# -- errors ------------------------------------------------------------------------------------------


def check_error(root: ET.Element, request_url: str) -> None:
    """TorznabRssParser.PreProcess error handling (NewznabRssParser.CheckError for caps)."""
    error = next(root.iter("error"), None)
    if error is None:
        return
    code = int(error.get("code", "0"))
    error_message = error.get("description", "")
    if 100 <= code <= 199:
        raise ApiKeyException("Invalid API key")
    if "apikey=" not in request_url and error_message == "Missing parameter":
        raise ApiKeyException("Indexer requires an API key")
    if error_message == "Request limit reached":
        raise RequestLimitReachedException("API limit reached")
    raise TorznabException(f"Torznab error detected: {error_message}")


# -- capabilities ------------------------------------------------------------------------------------


def parse_capabilities(content: str, request_url: str) -> NewznabCapabilities:
    """NewznabCapabilitiesProvider.ParseCapabilities (Radarr movie-search + Sonarr tv-search)."""
    caps = NewznabCapabilities()
    root = ET.fromstring(content)
    check_error(root, request_url)
    if root.tag != "caps":
        raise ET.ParseError("Unexpected XML")

    limits = root.find("limits")
    if limits is not None:
        caps.default_page_size = int(limits.attrib["default"])
        caps.max_page_size = int(limits.attrib["max"])

    searching = root.find("searching")
    if searching is not None:
        basic = searching.find("search")
        if basic is None or basic.get("available") != "yes":
            caps.supported_search_parameters = None
        else:
            if basic.get("supportedParams") is not None:
                caps.supported_search_parameters = basic.attrib["supportedParams"].split(",")
            caps.text_search_engine = basic.get("searchEngine") or caps.text_search_engine

        movie = searching.find("movie-search")
        if movie is None or movie.get("available") != "yes":
            caps.supported_movie_search_parameters = None
        else:
            if movie.get("supportedParams") is not None:
                caps.supported_movie_search_parameters = movie.attrib["supportedParams"].split(",")
                caps.movie_aggregate_id_search = True
            caps.movie_text_search_engine = movie.get("searchEngine") or caps.movie_text_search_engine

        tv = searching.find("tv-search")
        if tv is None or tv.get("available") != "yes":
            caps.supported_tv_search_parameters = None
        else:
            if tv.get("supportedParams") is not None:
                caps.supported_tv_search_parameters = tv.attrib["supportedParams"].split(",")
                caps.tv_aggregate_id_search = True
            caps.tv_text_search_engine = tv.get("searchEngine") or caps.tv_text_search_engine

    categories = root.find("categories")
    if categories is not None:
        for xml_category in categories.findall("category"):
            cat = NewznabCategory(int(xml_category.attrib["id"]), xml_category.attrib["name"], xml_category.get("description") or "")
            for xml_subcat in xml_category.findall("subcat"):
                cat.subcategories.append(NewznabCategory(int(xml_subcat.attrib["id"]), xml_subcat.attrib["name"], xml_subcat.get("description") or ""))
            caps.categories.append(cat)
    return caps


def category_ids(categories: list[NewznabCategory]) -> list[int]:
    ids = [c.id for c in categories]
    for c in categories:
        ids.extend(category_ids(c.subcategories))
    return ids


# -- feed --------------------------------------------------------------------------------------------


@dataclass
class RssEnclosure:
    url: str | None
    type: str | None
    length: int


class TorznabRssParser:
    """TorznabRssParser : TorrentRssParser : RssParser (UseEnclosureUrl, torrent enclosure types preferred)."""

    preferred_enclosure_mime_types = TORRENT_ENCLOSURE_MIME_TYPES

    def __init__(self, html_decode_title: bool = False) -> None:
        # Sonarr's RssParser.GetTitle HTML-decodes; Radarr's doesn't.
        self.html_decode_title = html_decode_title
        self._response: HttpResponse | None = None

    def parse_response(self, response: HttpResponse, accept: str | None = None) -> list[ReleaseInfo]:
        self._response = response
        releases: list[ReleaseInfo] = []
        root = self._pre_process(response, accept)
        items = _get_items(root)
        for item in items:
            try:
                releases.append(self._process_item(item))
            except UnsupportedFeedException:
                raise
            except Exception:  # noqa: BLE001 - one bad item must not sink the feed
                log.exception("An error occurred while processing feed item from %s", response.request_url)
        if not self._post_process(response, items):
            return []
        return releases

    # RssParser.PreProcess + TorznabRssParser.PreProcess
    def _pre_process(self, response: HttpResponse, accept: str | None) -> ET.Element:
        content_type = response.content_type
        if response.has_http_error and (content_type is None or "xml" not in content_type):
            if response.status_code != 200 and not response.has_http_server_error:
                raise IndexerException(f"Indexer API call resulted in an unexpected StatusCode [{response.status_code}]", response)
            if content_type and "text/html" in content_type and accept and "text/html" not in accept:
                raise IndexerException("Indexer responded with html content. Site is likely blocked or unavailable.", response)
        try:
            root = load_xml(response.text)
        except ET.ParseError:
            log.debug("Truncated response content (originally %d characters): %s", len(response.text), response.text[:512])
            raise
        check_error(root, response.request_url)
        return root

    def _post_process(self, response: HttpResponse, items: list[ET.Element]) -> bool:
        enclosure_types = list(dict.fromkeys(e.type for item in items for e in _get_enclosures(item)))
        if enclosure_types and not set(enclosure_types) & set(self.preferred_enclosure_mime_types):
            if set(enclosure_types) & set(USENET_ENCLOSURE_MIME_TYPES):
                log.warning("%s does not contain %s, found %s, did you intend to add a Newznab indexer?", response.request_url, TORRENT_ENCLOSURE_MIME_TYPE, enclosure_types[0])
                return False
            log.warning("%s does not contain %s, found %s.", response.request_url, TORRENT_ENCLOSURE_MIME_TYPE, enclosure_types[0])
        return True

    def _process_item(self, item: ET.Element) -> ReleaseInfo:
        r = ReleaseInfo()
        r.guid = try_get_value(item, "guid", str(uuid.uuid4()))
        title = try_get_value(item, "title", "Unknown")
        r.title = html.unescape(title) if self.html_decode_title else title
        r.publish_date = self._get_publish_date(item)
        r.download_url = self._get_download_url(item)
        r.info_url = self._parse_url(_trim_end(try_get_value(item, "comments"), "#comments"))
        r.comment_url = self._parse_url(try_get_value(item, "comments"))
        r.languages = self._get_languages(item)
        try:
            r.size = self._get_size(item)
        except Exception as e:  # noqa: BLE001
            raise SizeParsingException(f"Unable to parse size from: {r.title}") from e

        # TorrentRssParser
        r.info_hash = _attr(item, "infohash") or None
        r.magnet_url = _attr(item, "magneturl") or None
        r.seeders = self._get_seeders(item)
        r.peers = self._get_peers(item)

        # TorznabRssParser (Radarr: tmdbid/imdb, Sonarr: tvdbid/rageid/imdb)
        r.tmdb_id = _attr_int(item, "tmdbid")
        r.imdb_id = _attr_int(item, "imdb")
        r.tvdb_id = _attr_int(item, "tvdbid")
        r.tv_rage_id = _attr_int(item, "rageid")
        r.download_volume_factor = _attr_float(item, "downloadvolumefactor", 1.0)
        r.upload_volume_factor = _attr_float(item, "uploadvolumefactor", 1.0)
        r.indexer_flags = _multiple_attrs(item, "tag")

        # Prowlarr TorznabRssParser extras (not used by Radarr/Sonarr, shown in the UI)
        r.categories = self._get_categories(item)
        r.grabs = try_parse_int(_attr(item, "grabs"))
        r.files = try_parse_int(_attr(item, "files"))
        ratio = _attr(item, "minimumratio")
        r.minimum_ratio = _try_float(ratio) if ratio else None
        r.minimum_seed_time = try_parse_long(_attr(item, "minimumseedtime"))
        description = item.find("description")
        r.description = description.text if description is not None else None
        return r

    def _get_publish_date(self, item: ET.Element) -> datetime:
        date_string = try_get_value(item, "pubDate")
        if not date_string.strip():
            raise UnsupportedFeedException("Rss feed must have a pubDate element with a valid publish date.")
        return parse_date(date_string)

    def _get_download_url(self, item: ET.Element) -> str | None:
        enclosure = self._get_enclosure(_get_enclosures(item))
        url = self._parse_url(enclosure.url) if enclosure is not None else None
        if not is_well_formed_absolute_uri(url):
            element = item.find("enclosure")
            if element is None:
                raise IndexerException("Release has no enclosure")
            url = self._parse_url(element.get("url"))
        return url

    def _get_enclosure(self, enclosures: list[RssEnclosure], enforce_mime_type: bool = True) -> RssEnclosure | None:
        if not enclosures:
            return None
        for preferred in self.preferred_enclosure_mime_types:
            found = next((e for e in enclosures if e.type == preferred), None)
            if found is not None:
                return found
        if enforce_mime_type:
            return None
        return enclosures[0] if len(enclosures) == 1 else None

    def _get_languages(self, item: ET.Element) -> list[str]:
        languages = _multiple_attrs(item, "language")
        if not languages:
            languages = [e.text or "" for e in item.findall("language")]
        # Mapped to Radarr/Sonarr Language ids by IsoLanguages.FindByName in the decision engine.
        return [lang for lang in languages if lang]

    def _get_size(self, item: ET.Element) -> int:
        size = try_parse_long(_attr(item, "size"))
        if size is not None:
            return size
        enclosure = self._get_enclosure(_get_enclosures(item))
        return enclosure.length if enclosure is not None else 0

    def _get_seeders(self, item: ET.Element) -> int | None:
        seeders = _attr(item, "seeders")
        return int(seeders) if seeders.strip() else None

    def _get_peers(self, item: ET.Element) -> int | None:
        peers = _attr(item, "peers")
        if peers.strip():
            return int(peers)
        seeders, leechers = _attr(item, "seeders"), _attr(item, "leechers")
        if seeders.strip() and leechers.strip():
            return int(seeders) + int(leechers)
        return None

    def _get_categories(self, item: ET.Element) -> list[int]:
        values = _multiple_attrs(item, "category") or [e.text or "" for e in item.findall("category")]
        return [v for v in (try_parse_int(x) for x in values) if v is not None]

    def _parse_url(self, value: str | None) -> str | None:
        if value is None or not value.strip():
            return None
        try:
            return urljoin(self._response.request_url if self._response else "", value.strip())
        except ValueError:
            log.debug("Failed to parse Url %s, ignoring.", value)
            return None


def _get_items(root: ET.Element) -> list[ET.Element]:
    channel = root.find("channel")
    return channel.findall("item") if channel is not None else []


def _get_enclosures(item: ET.Element) -> list[RssEnclosure]:
    enclosures = []
    for e in item.findall("enclosure"):
        length = try_parse_long(e.get("length"))
        enclosures.append(RssEnclosure(e.get("url"), e.get("type"), length or 0))
    return enclosures


def _attr(item: ET.Element, key: str, default: str = "") -> str:
    key_cf = key.casefold()
    for element in item.findall(f"{NS}attr"):
        if (element.get("name") or "").casefold() == key_cf:
            value = element.get("value")
            if value is not None:
                return value
    return default


def _multiple_attrs(item: ET.Element, key: str) -> list[str]:
    key_cf = key.casefold()
    return [e.attrib["value"] for e in item.findall(f"{NS}attr") if (e.get("name") or "").casefold() == key_cf and "value" in e.attrib]


def _attr_int(item: ET.Element, key: str) -> int:
    value = try_parse_int(_attr(item, key))
    return value if value is not None else 0


def _try_float(value: str) -> float | None:
    try:
        return float(value)
    except ValueError:
        return None


def _attr_float(item: ET.Element, key: str, default: float) -> float:
    value = _try_float(_attr(item, key, str(default)))
    return default if value is None else value


def _trim_end(text: str, suffix: str) -> str:
    return text[: -len(suffix)] if suffix and text.endswith(suffix) else text
