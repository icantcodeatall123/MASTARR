"""Subtitle sites, after Bazarr's providers (custom_libs/subliminal_patch/providers/{opensubtitlescom,subdl,gestdown,
yifysubtitles}.py): how each is searched for a movie or an episode and how a subtitle is downloaded from it.

- OpenSubtitles.com: its REST API, with your account and an API key (opensubtitles.com, free); searched by IMDb id
  and the file's OpenSubtitles hash, a download asks for a link first. Free accounts get a few downloads a day.
- SubDL: its API with your API key (subdl.com, free); searched by IMDb id; downloads are zips.
- Addic7ed through Gestdown (series only, no account): the show by its TVDB id, then the episode per language.
- YIFY Subtitles (movies only, no account): its pages, by IMDb id; downloads are zips.

A provider that answers with a rate or download limit, a bad key or an outage raises `ProviderUnavailable` with how
long to leave it alone; the service pauses it for that long.
TODO(ref): Bazarr's other providers, AI/machine translations, SubDL's unpacked season packs and Gestdown's 423 retry.
"""

from __future__ import annotations

import io
import logging
import time
import zipfile
from typing import Any

import httpx
import regex
from bs4 import BeautifulSoup

from mastarr import __version__
from mastarr.core import languages as iso639
from mastarr.core.tls import ssl_context
from mastarr.subtitles.matching import Candidate, Video

log = logging.getLogger(__name__)

# Tests swap in an httpx.MockTransport here.
transport: httpx.AsyncBaseTransport | None = None
TIMEOUT = 30.0
SUBTITLE_EXTENSIONS = (".srt", ".ass", ".ssa", ".vtt", ".sub")


class ProviderUnavailable(Exception):
    """The provider can't be used for a while (a limit, a bad key or account, an outage)."""

    def __init__(self, message: str, seconds: int = 3600) -> None:
        super().__init__(message)
        self.seconds = seconds


def _client(**headers: str) -> httpx.AsyncClient:
    args: dict[str, Any] = {"transport": transport} if transport is not None else {"verify": ssl_context()}
    return httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=True, headers={"User-Agent": f"Mastarr v{__version__}", **headers}, **args)


def _said(response: httpx.Response) -> str:
    """The site's own reason in a JSON error ({"message": ...}), e.g. OpenSubtitles' "You cannot consume this service"
    for a key it doesn't know."""
    try:
        message = response.json().get("message")
    except (ValueError, AttributeError):
        return ""
    return str(message).strip()[:200] if message else ""


def _check(response: httpx.Response, name: str) -> None:
    if response.status_code == 429:
        retry = response.headers.get("retry-after")
        raise ProviderUnavailable(f"{name} is limiting requests", int(retry) if retry and retry.isdigit() else 600)
    if response.status_code in (401, 403):
        said = _said(response)
        raise ProviderUnavailable(f"{name} rejected the account or key (HTTP {response.status_code}{f': {said}' if said else ''})", 6 * 3600)
    if response.status_code >= 500:
        raise ProviderUnavailable(f"{name} is having problems (HTTP {response.status_code})", 1800)


def extract(content: bytes, video: Video | None = None) -> tuple[bytes, str] | None:
    """A subtitle file and its extension from a download: the file itself, or the best one in a zip (an episode's own
    in a season pack, else the largest)."""
    if not zipfile.is_zipfile(io.BytesIO(content)):
        return (content, ".srt") if content.strip() else None
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = [n for n in archive.namelist() if n.lower().endswith(SUBTITLE_EXTENSIONS) and not n.startswith("__MACOSX")]
        if not names:
            return None
        if video is not None and video.kind == "episode" and video.season is not None and video.episode is not None:
            pattern = regex.compile(rf"(?:s0*{video.season}[ ._-]?e0*{video.episode}(?!\d)|\b0*{video.season}x0*{video.episode}(?!\d))", regex.I)
            own = [n for n in names if pattern.search(n)]
            names = own or names
        best = max(names, key=lambda n: archive.getinfo(n).file_size)
        return archive.read(best), "." + best.rsplit(".", 1)[-1].lower()


class Provider:
    name = ""
    label = ""
    movies = True
    episodes = True

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        raise NotImplementedError

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        raise NotImplementedError


# -- OpenSubtitles.com ----------------------------------------------------------------------------------------------

_OS_LANGUAGES = {"pt": "pt-PT", "zh": "zh-CN"}  # opensubtitlescom.custom_languages (the ones Mastarr asks for)
_os_tokens: dict[str, tuple[str, str, float]] = {}  # username -> (token, base url, expires)
TOKEN_SECONDS = 12 * 3600


def _imdb_number(imdb_id: str | None) -> int | None:
    """sanitize_external_ids: "tt0078748" -> 78748."""
    if not imdb_id:
        return None
    digits = imdb_id.lower().lstrip("t").lstrip("0")
    return int(digits) if digits.isdigit() else None


class OpenSubtitlesCom(Provider):
    name = "opensubtitles"
    label = "OpenSubtitles.com"
    API = "https://api.opensubtitles.com/api/v1/"

    def __init__(self, username: str, password: str, api_key: str, use_hash: bool = True) -> None:
        self.username, self.password, self.api_key, self.use_hash = username, password, api_key, use_hash

    async def _login(self, client: httpx.AsyncClient) -> tuple[str, str]:
        cached = _os_tokens.get(self.username)
        if cached and cached[2] > time.monotonic():
            return cached[0], cached[1]
        response = await client.post(self.API + "login", json={"username": self.username, "password": self.password})
        _check(response, self.label)
        if response.status_code >= 400:
            raise ProviderUnavailable(f"{self.label} sign-in failed (HTTP {response.status_code})", 6 * 3600)
        data = response.json()
        token, base = data.get("token"), data.get("base_url") or "api.opensubtitles.com"
        if not token:
            raise ProviderUnavailable(f"{self.label} didn't return a session", 3600)
        url = f"https://{base}/api/v1/"
        _os_tokens[self.username] = (token, url, time.monotonic() + TOKEN_SECONDS)
        return token, url

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        params: list[tuple[str, str | int]] = [("languages", ",".join(sorted({_OS_LANGUAGES.get(l, l).lower() for l in languages})))]
        file_hash = video.opensubtitles_hash() if self.use_hash else None
        if file_hash:
            params.append(("moviehash", file_hash))
        if video.kind == "movie":
            number = _imdb_number(video.imdb_id)
            if number is None:
                return []
            params.append(("imdb_id", number))
        else:
            number = _imdb_number(video.series_imdb_id)
            if number is None or video.season is None or video.episode is None:
                return []
            params += [("parent_imdb_id", number), ("season_number", video.season), ("episode_number", video.episode)]
        params.append(("ai_translated", "exclude"))
        params.sort(key=lambda p: p[0])  # sorted, or the API redirects
        async with _client(**{"Api-Key": self.api_key, "Content-Type": "application/json"}) as client:
            response = await client.get(self.API + "subtitles", params=params)
            _check(response, self.label)
            if response.status_code >= 400:
                return []
            data = response.json().get("data") or []
        out = []
        for item in data:
            a = item.get("attributes") or {}
            files = a.get("files") or []
            if not files:
                continue
            details = a.get("feature_details") or {}
            found = set()
            if a.get("moviehash_match"):
                found.add("hash")
            if video.kind == "movie" and _imdb_number(str(details.get("imdb_id") or "")) == _imdb_number(video.imdb_id):
                found.add("imdb_id")
            if video.kind == "episode" and details.get("parent_imdb_id") and int(details["parent_imdb_id"]) == _imdb_number(video.series_imdb_id):
                found.add("series_imdb_id")
            language = (a.get("language") or "").split("-")[0].lower()
            out.append(
                Candidate(
                    provider=self.name,
                    key=str(files[0]["file_id"]),
                    language=language,
                    releases=[a.get("release") or files[0].get("file_name") or ""],
                    hearing_impaired=bool(a.get("hearing_impaired")),
                    forced=bool(a.get("foreign_parts_only")) and not a.get("hearing_impaired"),
                    matches=found,
                    season=details.get("season_number"),
                    episode=details.get("episode_number"),
                    downloads=int(a.get("download_count") or 0),
                    page_link=a.get("url"),
                    data={"file_id": files[0]["file_id"]},
                )
            )
        return out

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        async with _client(**{"Api-Key": self.api_key, "Content-Type": "application/json", "Accept": "application/json"}) as client:
            token, base = await self._login(client)
            response = await client.post(base + "download", json={"file_id": candidate.data["file_id"], "sub_format": "srt"}, headers={"Authorization": f"Bearer {token}"})
            if response.status_code == 401:
                _os_tokens.pop(self.username, None)
            if response.status_code == 406:
                raise ProviderUnavailable(f"{self.label}: the daily download limit is reached", 6 * 3600)
            _check(response, self.label)
            if response.status_code >= 400:
                return None
            link = response.json().get("link")
            if not link:
                return None
            file = await client.get(link)
            _check(file, self.label)
            return extract(file.content, video) if file.status_code < 400 else None


# -- SubDL ---------------------------------------------------------------------------------------------------------


class SubDL(Provider):
    name = "subdl"
    label = "SubDL"
    API = "https://api.subdl.com/api/v1/subtitles"
    DOWNLOADS = "https://dl.subdl.com"

    def __init__(self, api_key: str) -> None:
        self.api_key = api_key

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        imdb = video.imdb_id if video.kind == "movie" else video.series_imdb_id
        if not imdb:
            return []
        params: dict[str, Any] = {"api_key": self.api_key, "imdb_id": imdb, "languages": ",".join(sorted(l.upper() for l in languages)), "subs_per_page": 30, "releases": 1, "hi": 1}
        if video.kind == "movie":
            params["type"] = "movie"
        else:
            params.update(type="tv", season_number=video.season, episode_number=video.episode)
        async with _client() as client:
            try:
                response = await client.get(self.API, params=params)
            except httpx.HTTPError as e:
                raise ProviderUnavailable(f"{self.label} can't be reached ({type(e).__name__})", 900) from e
        _check(response, self.label)
        try:
            data = response.json()
        except ValueError:
            return []
        if not data.get("status"):
            error = str(data.get("error") or "")
            if "api" in error.lower() and "key" in error.lower():
                raise ProviderUnavailable(f"{self.label} rejected the API key", 6 * 3600)
            return []
        out = []
        for item in data.get("subtitles") or []:
            code = str(item.get("language") or "").lower().split("_")[-1][:2]
            if not item.get("url") or not code:
                continue
            found = {"imdb_id"} if video.kind == "movie" else {"series_imdb_id"}
            out.append(
                Candidate(
                    provider=self.name,
                    key=str(item.get("url")),
                    language=code,
                    releases=list(item.get("releases") or []) or [item.get("release_name") or item.get("name") or ""],
                    hearing_impaired=bool(item.get("hi")),
                    matches=found,
                    season=item.get("season") if video.kind == "episode" else None,
                    episode=item.get("episode") if video.kind == "episode" and not item.get("full_season") else None,
                    page_link=f"https://subdl.com{item['subtitlePage']}" if item.get("subtitlePage") else None,
                    data={"url": item["url"]},
                )
            )
        return out

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        async with _client() as client:
            response = await client.get(self.DOWNLOADS + candidate.data["url"])
        _check(response, self.label)
        return extract(response.content, video) if response.status_code < 400 else None


# -- Addic7ed through Gestdown -----------------------------------------------------------------------------------------

# Addic7ed's language names where they aren't the English name
_ADDIC7ED_NAMES = {"pt": "Portuguese", "zh": "Chinese (Simplified)", "es": "Spanish", "sr": "Serbian (Latin)", "ca": "Català", "eu": "Euskera", "gl": "Galego"}


class Gestdown(Provider):
    name = "gestdown"
    label = "Addic7ed (Gestdown)"
    API = "https://api.gestdown.info"
    movies = False

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        if not video.series_tvdb_id or video.season is None or video.episode is None:
            return []
        out: list[Candidate] = []
        async with _client() as client:
            response = await client.get(f"{self.API}/shows/external/tvdb/{video.series_tvdb_id}")
            if response.status_code == 404:
                return []
            _check(response, self.label)
            shows = (response.json() or {}).get("shows") or []
            for show in shows[:1]:
                for code in languages:
                    language = iso639.find(code)
                    name = _ADDIC7ED_NAMES.get(code) or (language.name if language else None)
                    if not name:
                        continue
                    r = await client.get(f"{self.API}/subtitles/get/{show['id']}/{video.season}/{video.episode}/{name}")
                    if r.status_code in (404, 423):  # unknown episode, or Gestdown is refreshing it
                        continue
                    _check(r, self.label)
                    for s in (r.json() or {}).get("matchingSubtitles") or []:
                        if not s.get("completed") or not s.get("downloadUri"):
                            continue
                        out.append(
                            Candidate(
                                provider=self.name,
                                key=str(s.get("subtitleId")),
                                language=code,
                                releases=[v.strip() for v in str(s.get("version") or "").split(",") if v.strip()],
                                hearing_impaired=bool(s.get("hearingImpaired")),
                                matches={"series_tvdb_id"} if show.get("tvDbId") == video.series_tvdb_id else set(),
                                season=video.season,
                                episode=video.episode,
                                downloads=int(s.get("downloadCount") or 0),
                                data={"uri": s["downloadUri"]},
                            )
                        )
        return out

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        async with _client() as client:
            response = await client.get(self.API + candidate.data["uri"])
        _check(response, self.label)
        return extract(response.content, video) if response.status_code < 400 else None


# -- YIFY Subtitles ------------------------------------------------------------------------------------------------

_YIFY_NAMES = {"brazilian portuguese": "pt", "farsi/persian": "fa", "chinese": "zh", "serbo-croatian": "sr", "bengali": "bn"}


class Yify(Provider):
    name = "yify"
    label = "YIFY Subtitles"
    SITE = "https://yifysubtitles.ch"
    episodes = False

    async def search(self, video: Video, languages: list[str]) -> list[Candidate]:
        if not video.imdb_id:
            return []
        async with _client(Referer=self.SITE) as client:
            response = await client.get(f"{self.SITE}/movie-imdb/{video.imdb_id}")
        if response.status_code == 404:
            return []
        _check(response, self.label)
        soup = BeautifulSoup(response.text, "html.parser")
        table = soup.find("table", {"class": "other-subs"})
        rows = table.find("tbody").find_all("tr") if table is not None and table.find("tbody") is not None else []
        out = []
        for row in rows:
            cells = row.find_all("td")
            if len(cells) < 5 or cells[2].find("a") is None:
                continue
            name = cells[1].get_text(strip=True).lower()
            language = iso639.BY_NAME.get(name)
            code = _YIFY_NAMES.get(name) or (language.two if language else None)
            if code not in languages:
                continue
            release = regex.sub(r"^\s*subtitle\s+", "", cells[2].get_text(" ", strip=True))
            link = cells[2].find("a").get("href")
            try:
                rating = int(cells[0].get_text(strip=True) or 0)
            except ValueError:
                rating = 0
            out.append(
                Candidate(
                    provider=self.name,
                    key=link,
                    language=code,
                    releases=[release],
                    hearing_impaired=cells[3].find("span", {"class": "hi-subtitle"}) is not None,
                    matches={"imdb_id"},
                    downloads=rating,
                    page_link=self.SITE + link,
                    data={"page": link},
                )
            )
        return out

    async def download(self, candidate: Candidate, video: Video) -> tuple[bytes, str] | None:
        async with _client(Referer=self.SITE) as client:
            page = await client.get(self.SITE + candidate.data["page"])
            _check(page, self.label)
            button = BeautifulSoup(page.text, "html.parser").find("a", {"class": "download-subtitle"})
            if button is None or not button.get("href"):
                return None
            href = button["href"]
            response = await client.get(href if href.startswith("http") else self.SITE + href)
        _check(response, self.label)
        return extract(response.content, video) if response.status_code < 400 else None
