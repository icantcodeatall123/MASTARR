"""Indexer base class.

Ported from Radarr src/NzbDrone.Core/Indexers/{IndexerBase,HttpIndexerBase}.cs: the tiered/paged fetch
loop, failure recording with backoff, TestConnection's messages and CleanupReleases; plus Prowlarr
HttpIndexerBase.Download for fetching .torrent files with the indexer's session.
"""

from __future__ import annotations

import asyncio
import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import httpx

from mastarr.core.config import get_env
from mastarr.db import session_scope
from mastarr.indexers import bencode, status
from mastarr.indexers.exceptions import (
    ApiKeyException,
    CloudFlareProtectionException,
    HttpException,
    IndexerAuthException,
    IndexerException,
    ReleaseDownloadException,
    ReleaseUnavailableException,
    RequestLimitReachedException,
    TooManyRequestsException,
    UnsupportedFeedException,
)
from mastarr.indexers.generators import (
    DailyEpisodeSearchCriteria,
    DailySeasonSearchCriteria,
    GeneratorSettings,
    IndexerPageableRequestChain,
    IndexerRequest,
    MovieSearchCriteria,
    NewznabCapabilities,
    NewznabRequestGenerator,
    SeasonSearchCriteria,
    SingleEpisodeSearchCriteria,
)
from mastarr.indexers.http import HttpRequest, HttpResponse, execute
from mastarr.indexers.release import DownloadProtocol, ReleaseInfo
from mastarr.indexers.settings import TorrentIndexerSettings

log = logging.getLogger(__name__)

MAX_NUM_RESULTS_PER_QUERY = 1000
MAX_DOWNLOAD_REDIRECTS = 5


@dataclass
class IndexerDefinition:
    """Runtime view of an IndexerRow with decrypted, validated settings."""

    id: int
    name: str
    implementation: str
    settings: TorrentIndexerSettings
    enable: bool = True
    enable_rss: bool = True
    enable_automatic_search: bool = True
    enable_interactive_search: bool = True
    priority: int = 25
    tags: tuple[int, ...] = ()


@dataclass
class ValidationFailure:
    property_name: str
    message: str
    is_warning: bool = False
    detailed_description: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {"field": self.property_name, "message": self.message, "is_warning": self.is_warning, "detail": self.detailed_description}


async def db_call(fn: Callable[..., Any], *args: Any) -> Any:
    """Run a short database operation off the event loop in its own session."""

    def run() -> Any:
        with session_scope() as db:
            return fn(db, *args)

    return await asyncio.to_thread(run)


class Indexer(ABC):
    implementation: ClassVar[str]
    settings_model: ClassVar[type[TorrentIndexerSettings]]
    protocol: ClassVar[str] = DownloadProtocol.TORRENT
    supports_rss: ClassVar[bool] = True
    supports_search: ClassVar[bool] = True

    def __init__(self, definition: IndexerDefinition) -> None:
        self.definition = definition
        self.settings = definition.settings
        # Why the last fetch_releases failed (failures are recorded, not raised).
        self.last_error: str | None = None

    def __str__(self) -> str:
        return self.definition.name

    # -- configuration --

    @property
    def rate_limit(self) -> float:
        return self.settings.rate_limit

    @property
    def proxy(self) -> str | None:
        return (get_env().indexer_proxy or None) if self.settings.use_vpn_proxy else None

    @abstractmethod
    async def get_capabilities(self) -> NewznabCapabilities: ...

    @abstractmethod
    async def page_size(self) -> int: ...

    async def request_generator(self) -> NewznabRequestGenerator:
        caps = await self.get_capabilities()
        settings = GeneratorSettings(
            movie_categories=self.settings.movie_categories,
            tv_categories=self.settings.tv_categories,
            remove_year=self.settings.remove_year,
        )
        return NewznabRequestGenerator(settings, lambda: caps, page_size=await self.page_size())

    # -- fetching --

    @abstractmethod
    async def fetch_page(self, request: IndexerRequest) -> list[ReleaseInfo]:
        """Execute one request and parse it (FetchPage)."""

    async def http(self, request: HttpRequest) -> HttpResponse:
        if request.rate_limit < self.rate_limit:
            request.rate_limit = self.rate_limit
        request.rate_limit_key = str(self.definition.id)
        return await execute(request, proxy=self.proxy)

    async def fetch_recent(self, media_type: str = "movie") -> list[ReleaseInfo]:
        if not self.supports_rss:
            return []
        if media_type == "movie":
            return await self.fetch_releases(lambda g: g.get_recent_movie_requests(), is_recent=True)
        return await self.fetch_releases(lambda g: g.get_recent_tv_requests(), is_recent=True)

    async def fetch_movie(self, criteria: MovieSearchCriteria) -> list[ReleaseInfo]:
        if not self.supports_search:
            return []
        return await self.fetch_releases(lambda g: g.get_movie_search_requests(criteria))

    async def fetch_episode(
        self, criteria: SingleEpisodeSearchCriteria | SeasonSearchCriteria | DailyEpisodeSearchCriteria | DailySeasonSearchCriteria
    ) -> list[ReleaseInfo]:
        if not self.supports_search:
            return []

        def select(generator: NewznabRequestGenerator) -> IndexerPageableRequestChain:
            if isinstance(criteria, SingleEpisodeSearchCriteria):
                return generator.get_episode_search_requests(criteria)
            if isinstance(criteria, SeasonSearchCriteria):
                return generator.get_season_search_requests(criteria)
            if isinstance(criteria, DailyEpisodeSearchCriteria):
                return generator.get_daily_search_requests(criteria)
            return generator.get_daily_season_search_requests(criteria)

        return await self.fetch_releases(select)

    async def fetch_manual(self, **kwargs: Any) -> list[ReleaseInfo]:
        return await self.fetch_releases(lambda g: g.get_manual_requests(**kwargs))

    async def fetch_releases(self, chain_selector: Callable[[NewznabRequestGenerator], IndexerPageableRequestChain], is_recent: bool = False) -> list[ReleaseInfo]:
        """HttpIndexerBase.FetchReleases (the generator and capabilities are resolved inside the try, as there)."""
        releases: list[ReleaseInfo] = []
        url = ""
        minimum_backoff = timedelta(hours=1)
        self.last_error = None
        indexer_id = self.definition.id
        try:
            generator = await self.request_generator()
            chain = chain_selector(generator)
            page_size = generator.page_size
            full_updated = False
            last_release: dict[str, Any] | None = None
            last_date: datetime | None = None
            if is_recent:
                last_release = await db_call(lambda db, i: status.get_status(db, i).last_rss_sync_release_info, indexer_id)
                last_date = datetime.fromisoformat(last_release["publish_date"]) if last_release else None
            for tier in range(chain.tiers):
                for pageable in chain.get_tier(tier):
                    paged: list[ReleaseInfo] = []
                    for request in pageable:
                        url = self.describe(request)
                        page = await self.fetch_page(request)
                        paged.extend(page)
                        if is_recent and page:
                            if last_release is None or last_date is None:
                                full_updated = True
                                break
                            oldest = min(r.publish_date for r in page)
                            if oldest < last_date or any(r.download_url == last_release.get("download_url") for r in page):
                                full_updated = True
                                break
                            if len(paged) >= MAX_NUM_RESULTS_PER_QUERY and oldest < datetime.now(UTC) - timedelta(hours=24):
                                full_updated = False
                                break
                        elif len(paged) >= MAX_NUM_RESULTS_PER_QUERY:
                            break
                        if not (page_size != 0 and len(page) >= page_size):  # IsFullPage
                            break
                    releases.extend(r for r in paged if self.is_valid_release(r))
                if releases:
                    break

            if is_recent and releases:
                ordered = sorted(releases, key=lambda r: r.publish_date, reverse=True)
                if not full_updated and last_release is not None:
                    log.warning(
                        "Indexer %s rss sync didn't cover the period between %s and %s UTC. Search may be required.",
                        self, last_release["publish_date"], ordered[-1].publish_date,
                    )
                newest = ordered[0]
                await db_call(status.update_rss_sync_status, indexer_id, {"publish_date": newest.publish_date.isoformat(), "download_url": newest.download_url, "title": newest.title})
            await db_call(status.record_success, indexer_id)
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            await self._record_failure(f"Unable to connect: {e}", connection=True)
            log.warning("%s %s %s", self, url, e)
        except TooManyRequestsException as e:
            retry = e.retry_after if e.retry_after > timedelta(0) else minimum_backoff
            await self._record_failure("API request limit reached", retry)
            log.warning("API Request Limit reached for %s. Disabled for %s", self, retry)
        except HttpException as e:
            await self._record_failure(str(e), timedelta(0))
            if e.response.has_http_server_error:
                log.warning("Unable to connect to %s at [%s]. Indexer's server is unavailable. Try again later. %s", self, url, e)
            else:
                log.warning("%s %s", self, e)
        except RequestLimitReachedException as e:
            retry = e.retry_after if e.retry_after > timedelta(0) else minimum_backoff
            await self._record_failure("API request limit reached", retry)
            log.warning("API Request Limit reached for %s. Disabled for %s", self, retry)
        except ApiKeyException:
            await self._record_failure("Invalid API key", timedelta(0))
            log.warning("Invalid API Key for %s %s", self, url)
        except IndexerAuthException as e:
            await self._record_failure(str(e), timedelta(0))
            log.warning("%s login failed: %s", self, e)
        except CloudFlareProtectionException as e:
            await self._record_failure(str(e), timedelta(0))
            log.error("%s %s", self, e)
        except (httpx.TimeoutException, asyncio.TimeoutError) as e:
            await self._record_failure("Request timed out", timedelta(0))
            log.warning("Unable to connect to indexer, possibly due to a timeout. %s %s", url, e)
        except httpx.HTTPError as e:
            await self._record_failure(str(e) or type(e).__name__, timedelta(0))
            log.warning("%s %s %s", self, url, e)
        except IndexerException as e:
            await self._record_failure(str(e), timedelta(0))
            log.warning("%s %s", url, e)
        except Exception as e:  # noqa: BLE001
            await self._record_failure(str(e) or type(e).__name__, timedelta(0))
            log.exception("An error occurred while processing indexer feed. %s", url)
        return self.cleanup_releases(releases)

    async def _record_failure(self, message: str, minimum_backoff: timedelta = timedelta(0), connection: bool = False) -> None:
        self.last_error = message
        if connection:
            await db_call(status.record_connection_failure, self.definition.id, message)
        else:
            await db_call(status.record_failure, self.definition.id, minimum_backoff, message)

    def describe(self, request: IndexerRequest) -> str:
        return f"{request.search_type} {request.parameters}"

    def is_valid_release(self, release: ReleaseInfo) -> bool:
        if not release.title or not release.title.strip():
            log.debug("Invalid Release: '%s' from indexer: %s. No title provided.", release.info_url, self)
            return False
        if not release.download_url or not release.download_url.strip():
            log.debug("Invalid Release: '%s' from indexer: %s. No Download URL provided.", release.title, self)
            return False
        return True

    def cleanup_releases(self, releases: list[ReleaseInfo]) -> list[ReleaseInfo]:
        """IndexerBase.CleanupReleases."""
        seen: set[str] = set()
        result = []
        for r in releases:
            if r.guid in seen:
                continue
            seen.add(r.guid)
            # TODO(ref): MultiLanguages setting (languages for multi-language releases) comes with the decision engine.
            r.indexer_id = self.definition.id
            r.indexer = self.definition.name
            r.download_protocol = self.protocol
            r.indexer_priority = self.definition.priority
            result.append(r)
        return result

    # -- test --

    async def test(self) -> list[ValidationFailure]:
        """IndexerBase.Test: never raises; failures are returned."""
        failures: list[ValidationFailure] = []
        try:
            await self._test(failures)
        except Exception as e:  # noqa: BLE001
            log.exception("Test aborted due to exception")
            failures.append(ValidationFailure("", f"Test was aborted due to an error: {e}"))
        return failures

    async def _test(self, failures: list[ValidationFailure]) -> None:
        failure = await self.test_connection()
        if failure is not None:
            failures.append(failure)

    async def test_connection(self) -> ValidationFailure | None:
        """HttpIndexerBase.TestConnection."""
        try:
            generator = await self.request_generator()
            first = next(iter(generator.get_recent_movie_requests().get_all_tiers()), None)
            first_request = first.first() if first is not None else None
            if first_request is None:
                return ValidationFailure("", "No rss feed query available. This may be an issue with the indexer or your indexer category settings.")
            releases = await self.fetch_page(first_request)
            if not releases:
                return ValidationFailure(
                    "",
                    "Query successful, but no results in the configured categories were returned from your indexer. This may be an issue with the indexer or your indexer category settings.",
                )
        except ApiKeyException as e:
            log.warning("Indexer returned result for RSS URL, API Key appears to be invalid: %s", e)
            return ValidationFailure("api_key", "Invalid API Key")
        except RequestLimitReachedException as e:
            log.warning("Request limit reached: %s", e)
            return ValidationFailure("", f"Request limit reached: {e}")
        except IndexerAuthException as e:
            return ValidationFailure("username", str(e))
        except CloudFlareProtectionException as e:
            return ValidationFailure("", str(e))
        except UnsupportedFeedException as e:
            log.warning("Indexer feed is not supported: %s", e)
            return ValidationFailure("", f"Indexer feed is not supported: {e}")
        except IndexerException as e:
            log.warning("Unable to connect to indexer: %s", e)
            return ValidationFailure("", f"Unable to connect to indexer. {e}")
        except HttpException as e:
            response = e.response
            if response.status_code == 400 and "not support the requested query" in response.text:
                return ValidationFailure(
                    "",
                    "Indexer does not support the current query. Check if the categories and or searching for movies are supported. Check the log for more details.",
                )
            log.warning("Unable to connect to indexer: %s", e)
            if response.has_http_server_error:
                return ValidationFailure("", f"Unable to connect to indexer, indexer's server is unavailable. Try again later. {e}")
            if response.status_code in (401, 403):
                return ValidationFailure("", f"Unable to connect to indexer, invalid credentials. {e}")
            return ValidationFailure("", f"Unable to connect to indexer, check the log above the ValidationFailure for more details. {e}")
        except (httpx.ConnectError, httpx.ConnectTimeout) as e:
            log.warning("Unable to connect to indexer: %s", e)
            return ValidationFailure("", f"Unable to connect to indexer, please check your DNS settings and ensure IPv6 is working or disabled. {e}")
        except httpx.TimeoutException as e:
            log.warning("Unable to connect to indexer: %s", e)
            return ValidationFailure("", f"Unable to connect to indexer, possibly due to a timeout. Try again or check your network settings. {e}")
        except Exception as e:  # noqa: BLE001
            log.warning("Unable to connect to indexer", exc_info=True)
            return ValidationFailure("", f"Unable to connect to indexer: {e}. Check the log surrounding this error for details")
        return None

    # -- download --

    async def get_download_request(self, link: str) -> HttpRequest:
        return HttpRequest(link)

    async def download(self, link: str) -> bytes:
        """Prowlarr HttpIndexerBase.Download: follow redirects by hand (a redirect to magnet: wins), validate the torrent."""
        if link.startswith("magnet:"):
            return link.encode("utf-8")
        request = await self.get_download_request(link)
        if request.url.startswith("magnet:"):
            return request.url.encode("utf-8")
        request.allow_auto_redirect = False
        request.suppress_http_error = False
        try:
            response = await self.http(request)
            chain = [request.url]
            while response.has_http_redirect:
                redirect_url = response.redirect_url
                log.debug("Download request is being redirected to: %s", redirect_url)
                if not redirect_url:
                    raise ReleaseDownloadException("Remote website tried to redirect without providing a location.")
                if redirect_url.startswith("magnet:"):
                    return redirect_url.encode("utf-8")
                request.url = redirect_url
                chain.append(redirect_url)
                if len(chain) > MAX_DOWNLOAD_REDIRECTS:
                    raise ReleaseDownloadException(f"Too many download redirections were attempted for {' -> '.join(chain)}")
                response = await self.http(request)
            data = response.content
            if (response.content_type or "").lower().find("text/html") >= 0:
                raise HttpException(response, "Site responded with html content.")
            try:
                bencode.validate_torrent(data)
            except ValueError as e:
                raise ReleaseDownloadException(f"Invalid torrent file contents. Reason: {e}") from e
            return data
        except HttpException as e:
            if e.response.status_code == 404:
                log.error("Downloading file for release failed since it no longer exists (%s)", link)
                raise ReleaseUnavailableException("Download failed") from e
            if e.response.status_code == 429:
                log.error("API Grab Limit reached for %s", link)
            else:
                log.error("Downloading for release failed (%s): %s", link, e)
            raise ReleaseDownloadException("Download failed") from e
        except httpx.HTTPError as e:
            log.error("Downloading for release failed (%s): %s", link, e)
            raise ReleaseDownloadException("Download failed") from e
        except ReleaseDownloadException:
            raise
        except Exception as e:
            await db_call(status.record_failure, self.definition.id, timedelta(0), str(e))
            log.error("Release download failed (%s): %s", link, e)
            raise
