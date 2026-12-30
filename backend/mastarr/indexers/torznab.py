"""Generic Torznab indexer (Prowlarr, Jackett or any Torznab feed).

Ported from Radarr/Sonarr src/NzbDrone.Core/Indexers/Torznab/Torznab.cs, Newznab/NewznabCapabilitiesProvider.cs
(7-day capabilities cache) and the URL format of Newznab/NewznabRequestGenerator.GetPagedRequests.
"""

from __future__ import annotations

import json
import logging
import time
import xml.etree.ElementTree as ET

from mastarr.indexers.base import Indexer, ValidationFailure
from mastarr.indexers.exceptions import ApiKeyException
from mastarr.indexers.generators import IndexerRequest, NewznabCapabilities
from mastarr.indexers.http import ACCEPT_RSS, HttpRequest
from mastarr.indexers.release import ReleaseInfo
from mastarr.indexers.settings import TorznabSettings
from mastarr.indexers.torznab_parser import TorznabRssParser, category_ids, parse_capabilities

log = logging.getLogger(__name__)

CAPABILITIES_TTL = 7 * 24 * 3600
_caps_cache: dict[str, tuple[float, NewznabCapabilities]] = {}


def api_base(settings: TorznabSettings) -> str:
    return f"{settings.base_url.rstrip('/')}{settings.api_path.rstrip('/')}"


def render_url(settings: TorznabSettings, request: IndexerRequest) -> str:
    """GetPagedRequests URL: ?t=..&cat=..&extended=1{additional}&apikey=..&offset=..&limit=..{parameters}."""
    url = f"{api_base(settings)}?t={request.search_type}"
    if request.categories:
        url += f"&cat={','.join(str(c) for c in request.categories)}"
    url += f"&extended=1{settings.additional_parameters}"
    if settings.api_key.strip():
        url += "&apikey=" + settings.api_key
    if request.offset is not None:
        url += f"&offset={request.offset}&limit={request.limit}"
    return url + request.parameters


def clear_capabilities_cache() -> None:
    _caps_cache.clear()


class Torznab(Indexer):
    implementation = "Torznab"
    settings_model = TorznabSettings
    settings: TorznabSettings

    def describe(self, request: IndexerRequest) -> str:
        return render_url(self.settings, request)

    def _parser(self, media_type: str | None = None) -> TorznabRssParser:
        return TorznabRssParser(html_decode_title=media_type == "tv")

    # -- capabilities (NewznabCapabilitiesProvider) --

    async def get_capabilities(self) -> NewznabCapabilities:
        key = json.dumps(self.settings.model_dump(include={"base_url", "api_path", "api_key", "additional_parameters"}), sort_keys=True)
        cached = _caps_cache.get(key)
        if cached and cached[0] > time.monotonic():
            return cached[1]
        caps = await self._fetch_capabilities()
        _caps_cache[key] = (time.monotonic() + CAPABILITIES_TTL, caps)
        return caps

    async def _fetch_capabilities(self) -> NewznabCapabilities:
        url = f"{api_base(self.settings)}?t=caps"
        if self.settings.api_key.strip():
            url += "&apikey=" + self.settings.api_key
        try:
            response = await self.http(HttpRequest(url, accept=ACCEPT_RSS, allow_auto_redirect=True))
        except Exception:
            log.debug("Failed to get Newznab API capabilities from %s", self.settings.base_url, exc_info=True)
            raise
        try:
            return parse_capabilities(response.text, url)
        except ET.ParseError:
            log.debug("Failed to parse newznab api capabilities for %s", self.settings.base_url)
            raise
        except ApiKeyException:
            log.debug("Failed to parse newznab api capabilities for %s, invalid API key", self.settings.base_url)
            raise
        except Exception:  # noqa: BLE001
            log.error("Failed to determine newznab api capabilities for %s, using the defaults instead till Mastarr restarts", self.settings.base_url, exc_info=True)
            return NewznabCapabilities()

    async def page_size(self) -> int:
        """GetProviderPageSize: Math.Clamp(DefaultPageSize, Math.Min(100, MaxPageSize), MaxPageSize)."""
        try:
            caps = await self.get_capabilities()
        except Exception:  # noqa: BLE001
            return 100
        low, high = min(100, caps.max_page_size), caps.max_page_size
        if low > high:
            raise ValueError(f"'{low}' cannot be greater than {high}.")
        return max(low, min(caps.default_page_size, high))

    # -- fetching --

    async def fetch_page(self, request: IndexerRequest, media_type: str | None = None) -> list[ReleaseInfo]:
        url = render_url(self.settings, request)
        response = await self.http(HttpRequest(url, accept=ACCEPT_RSS, allow_auto_redirect=True))
        try:
            return self._parser(media_type or _media_type(request)).parse_response(response, ACCEPT_RSS)
        except Exception:
            log.debug("Unexpected Response content (%d bytes): %s", len(response.content), response.text[:2048])
            raise

    # -- test --

    async def _test(self, failures: list[ValidationFailure]) -> None:
        await super()._test(failures)
        if any(not f.is_warning for f in failures):
            return
        for check in (self._jackett_all(), await self._test_capabilities()):
            if check is not None:
                failures.append(check)

    async def _test_capabilities(self) -> ValidationFailure | None:
        try:
            caps = await self.get_capabilities()
            supported = category_ids(caps.categories)
            selected = [*self.settings.movie_categories, *self.settings.tv_categories]
            not_supported = [c for c in dict.fromkeys(selected) if c not in supported]
            if not_supported:
                log.warning("%s does not support the following categories: %s. You should probably remove them.", self, ", ".join(map(str, not_supported)))
                if len(not_supported) == len(dict.fromkeys(selected)):
                    return ValidationFailure("", "This indexer does not support any of the selected categories!")
            if caps.supported_search_parameters is not None and "q" in caps.supported_search_parameters:
                return None
            if caps.supported_movie_search_parameters is not None and any(p in caps.supported_movie_search_parameters for p in ("q", "tmdbid", "imdbid")):
                return None
            if caps.supported_tv_search_parameters is not None and any(p in caps.supported_tv_search_parameters for p in ("q", "tvdbid", "rid")):
                return None
            return ValidationFailure(
                "",
                "This indexer does not support searching for movies or TV. Tell your indexer staff to enable this or force add the indexer by disabling search, adding the indexer and then enabling it again.",
            )
        except Exception as e:  # noqa: BLE001
            log.warning("Unable to connect to indexer: %s", e)
            return ValidationFailure("", f"Unable to connect to indexer: {e}. Check the log surrounding this error for details")

    def _jackett_all(self) -> ValidationFailure | None:
        needles = ("/torznab/all", "/api/v2.0/indexers/all/results/torznab")
        haystacks = (self.settings.api_path.lower(), self.settings.base_url.lower())
        if any(n in h for n in needles for h in haystacks):
            return ValidationFailure(
                "api_path",
                "Jackett's all endpoint is not supported, please add indexers individually",
                is_warning=True,
                detailed_description="Jackett's all endpoint is not supported, please add indexers individually",
            )
        return None


def _media_type(request: IndexerRequest) -> str | None:
    if request.search_type == "tvsearch":
        return "tv"
    if request.search_type == "movie":
        return "movie"
    return None
