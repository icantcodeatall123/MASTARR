"""HTTP for indexers: per-indexer rate limiting, manual redirects, cookies and the VPN proxy.

Follows Radarr NzbDrone.Common/Http/{HttpClient,HttpRequest,HttpResponse,HttpAccept}.cs and
TPL/RateLimitService.cs: requests that hit an HTTP error raise HttpException unless
`suppress_http_error` is set, 429 raises TooManyRequestsException with Retry-After, and redirects are
followed by hand so Set-Cookie headers on intermediate responses are kept (needed for form logins).
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie
from urllib.parse import urljoin

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context
from mastarr.indexers.exceptions import HttpException, TooManyRequestsException

log = logging.getLogger(__name__)

ACCEPT_RSS = "application/rss+xml, text/rss+xml, application/xml, text/xml"

USER_AGENT = f"Mastarr/{__version__}"
DEFAULT_TIMEOUT = 100.0  # .NET HttpClient default
MAX_REDIRECTS = 5
_REDIRECT_CODES = (301, 302, 303, 307, 308)


@dataclass
class HttpRequest:
    url: str
    method: str = "GET"
    headers: dict[str, str] = field(default_factory=dict)
    cookies: dict[str, str] = field(default_factory=dict)
    form: list[tuple[str, str]] | None = None
    body: bytes | None = None  # sent as is (set a Content-Type header); Cardigann encodes forms in the site's charset
    accept: str | None = None
    allow_auto_redirect: bool = False
    suppress_http_error: bool = False
    rate_limit: float = 0.0  # seconds between requests sharing rate_limit_key
    rate_limit_key: str | None = None
    encoding: str | None = None
    timeout: float = DEFAULT_TIMEOUT

    def __str__(self) -> str:
        return f"[{self.method}] {self.url}"


@dataclass
class HttpResponse:
    request_url: str
    method: str
    url: str
    status_code: int
    reason: str
    headers: httpx.Headers
    content: bytes
    encoding: str | None
    # Set-Cookie values from every response in the redirect chain.
    set_cookies: dict[str, str | None]
    elapsed_ms: int = 0

    @property
    def text(self) -> str:
        charset = self.encoding
        if not charset:
            content_type = self.headers.get("content-type", "")
            for part in content_type.split(";")[1:]:
                key, _, value = part.strip().partition("=")
                if key.lower() == "charset" and value:
                    charset = value.strip('"')
        try:
            return self.content.decode(charset or "utf-8", errors="replace")
        except LookupError:
            return self.content.decode("utf-8", errors="replace")

    @property
    def content_type(self) -> str | None:
        return self.headers.get("content-type")

    @property
    def has_http_error(self) -> bool:
        return self.status_code >= 400

    @property
    def has_http_server_error(self) -> bool:
        return self.status_code >= 500

    @property
    def has_http_redirect(self) -> bool:
        return self.status_code in _REDIRECT_CODES

    @property
    def redirect_url(self) -> str | None:
        location = self.headers.get("location")
        return urljoin(self.url, location) if location else None

    def get_cookies(self) -> dict[str, str]:
        """HttpResponse.GetCookies(): cookies set by the response (deleted ones dropped)."""
        return {k: v for k, v in self.set_cookies.items() if v is not None}

    def retry_after(self) -> timedelta:
        value = self.headers.get("retry-after")
        if not value:
            return timedelta(0)
        if value.strip().isdigit():
            return timedelta(seconds=int(value))
        try:
            when = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return timedelta(0)
        if when.tzinfo is None:
            when = when.replace(tzinfo=UTC)
        return when - datetime.now(UTC)


class RateLimiter:
    """RateLimitService.WaitAndPulseAsync: reserve the next slot for a key, then sleep until it."""

    def __init__(self) -> None:
        self._next: dict[str, float] = {}

    async def wait_and_pulse(self, key: str, interval: float) -> None:
        now = time.monotonic()
        wait_until = max(now, self._next.get(key, now))
        self._next[key] = wait_until + interval
        delay = wait_until - now
        if delay > 0:
            await asyncio.sleep(delay)

    def reset(self) -> None:
        self._next.clear()


rate_limiter = RateLimiter()

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None


def _merge_set_cookies(response: httpx.Response, into: dict[str, str | None]) -> None:
    for header in response.headers.get_list("set-cookie"):
        jar: SimpleCookie = SimpleCookie()
        try:
            jar.load(header)
        except Exception:  # noqa: BLE001 - malformed cookies are skipped, as .NET does
            continue
        for name, morsel in jar.items():
            expired = morsel["max-age"] == "0" or _is_past(morsel["expires"])
            into[name] = None if expired else morsel.value


def _is_past(expires: str) -> bool:
    if not expires:
        return False
    try:
        when = parsedate_to_datetime(expires)
    except (TypeError, ValueError):
        return False
    if when.tzinfo is None:
        when = when.replace(tzinfo=UTC)
    return when < datetime.now(UTC)


async def execute(request: HttpRequest, proxy: str | None = None) -> HttpResponse:
    if request.rate_limit > 0:
        host = httpx.URL(request.url).host
        await rate_limiter.wait_and_pulse(f"{host}:{request.rate_limit_key or ''}", request.rate_limit)

    headers = {"User-Agent": USER_AGENT, **request.headers}
    if request.accept:
        headers["Accept"] = request.accept

    cookies = dict(request.cookies)
    set_cookies: dict[str, str | None] = {}
    method = request.method.upper()
    url = request.url
    form = request.form
    body = request.body
    started = time.monotonic()

    client_args: dict = {"transport": transport} if transport is not None else {"proxy": proxy, "verify": ssl_context()}
    async with httpx.AsyncClient(follow_redirects=False, timeout=request.timeout, **client_args) as client:
        redirects = 0
        while True:
            send_headers = dict(headers)
            if cookies:
                send_headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in cookies.items())
            if body is not None:
                response = await client.request(method, url, headers=send_headers, content=body)
            else:
                response = await client.request(method, url, headers=send_headers, data=dict(form) if form else None)
            _merge_set_cookies(response, set_cookies)
            for name, value in set_cookies.items():
                if value is None:
                    cookies.pop(name, None)
                else:
                    cookies[name] = value

            if not (request.allow_auto_redirect and response.status_code in _REDIRECT_CODES and response.headers.get("location")):
                break
            redirects += 1
            if redirects > MAX_REDIRECTS:
                raise HttpException(_wrap(request, method, url, response, set_cookies, started), "Too many automatic redirections were attempted.")
            url = urljoin(url, response.headers["location"])
            if response.status_code in (301, 302, 303) and method == "POST":
                method, form, body = "GET", None, None
                headers.pop("Content-Type", None)

    result = _wrap(request, method, url, response, set_cookies, started)
    if not request.suppress_http_error and result.has_http_error:
        if result.status_code == 429:
            raise TooManyRequestsException(result)
        raise HttpException(result)
    return result


def _wrap(request: HttpRequest, method: str, url: str, response: httpx.Response, set_cookies: dict[str, str | None], started: float) -> HttpResponse:
    return HttpResponse(
        request_url=request.url,
        method=method,
        url=url,
        status_code=response.status_code,
        reason=response.reason_phrase,
        headers=response.headers,
        content=response.content,
        encoding=request.encoding,
        set_cookies=dict(set_cookies),
        elapsed_ms=int((time.monotonic() - started) * 1000),
    )


_CLOUDFLARE_SERVER_NAMES = {"cloudflare", "cloudflare-nginx", "ddos-guard"}


def is_cloudflare_protected(response: HttpResponse) -> bool:
    """Prowlarr CloudFlareDetectionService.IsCloudflareProtected."""
    if not any(v.lower() in _CLOUDFLARE_SERVER_NAMES for v in response.headers.get_list("server")):
        return False
    if response.status_code in (503, 403):
        html = response.text
        if (
            "<title>Just a moment...</title>" in html
            or "<title>Access denied</title>" in html
            or "<title>Attention Required! | Cloudflare</title>" in html
            or html.strip() == "error code: 1020"
            or "<title>ddos-guard</title>" in html.lower()
        ):
            return True
    if (
        response.headers.get("vary") == "Accept-Encoding,User-Agent"
        and not response.headers.get("content-encoding")
        and "ddos" in response.text.lower()
    ):
        return True
    return False
