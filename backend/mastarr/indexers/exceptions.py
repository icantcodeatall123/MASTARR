"""Indexer exceptions.

Radarr src/NzbDrone.Core/Indexers/Exceptions/*.cs, NzbDrone.Common/Http/{HttpException,TooManyRequestsException}.cs,
Prowlarr Http/CloudFlare/CloudFlareProtectionException.cs, Cardigann CardigannConfigException and
Download/Clients/{ReleaseDownloadException,ReleaseUnavailableException}.cs.
"""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from mastarr.indexers.http import HttpResponse


class IndexerError(Exception):
    """Base for everything an indexer raises."""


class HttpException(IndexerError):
    def __init__(self, response: HttpResponse, message: str | None = None) -> None:
        self.response = response
        super().__init__(message or f"HTTP request failed: [{response.status_code}:{response.reason}] [{response.method}] at [{response.request_url}]")


class TooManyRequestsException(HttpException):
    def __init__(self, response: HttpResponse) -> None:
        super().__init__(response)
        self.retry_after = response.retry_after()


class IndexerException(IndexerError):
    def __init__(self, message: str, response: HttpResponse | None = None) -> None:
        self.response = response
        super().__init__(message)


class ApiKeyException(IndexerError):
    pass


class RequestLimitReachedException(IndexerError):
    def __init__(self, message: str, retry_after: timedelta = timedelta(0)) -> None:
        self.retry_after = retry_after
        super().__init__(message)


class UnsupportedFeedException(IndexerError):
    pass


class SizeParsingException(IndexerError):
    pass


class TorznabException(IndexerError):
    pass


class IndexerAuthException(IndexerError):
    """Cardigann CardigannConfigException: login failed or the site rejected our credentials."""


class CloudFlareProtectionException(IndexerError):
    def __init__(self, response: HttpResponse) -> None:
        self.response = response
        super().__init__("Unable to access site, blocked by CloudFlare Protection.")


class ReleaseDownloadException(IndexerError):
    pass


class ReleaseUnavailableException(ReleaseDownloadException):
    pass
