"""Where poster artwork comes from (after Posterizarr's search order): TMDB, Fanart.tv, TheTVDB and Plex itself, in
the order Settings > Posters lists them, and within each source the languages in their order ("xx" is textless: TMDB's
language-less images, Fanart.tv's "00"). The first source with an image in one of the languages wins; an image from
anything but the first source is marked a fallback. Images narrower than the minimum are passed over.

Supported per kind (as in Posterizarr): posters and backgrounds from all four; season posters from TMDB, Fanart.tv and
Plex; title cards (episode stills) from TMDB and Plex; collection posters from TMDB. Plex's own artwork is never
textless, so it only answers when "xx" isn't the only language. Logos (for "Text from: the logo") come from TMDB and
Fanart.tv.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from typing import Any

import httpx

from mastarr import __version__
from mastarr.core.tls import ssl_context
from mastarr.metadata.images import TMDB_IMAGE_BASE
from mastarr.metadata.tmdb import Tmdb, TmdbError

log = logging.getLogger(__name__)

FANART_API = "https://webservice.fanart.tv/v3"
TVDB_API = "https://api4.thetvdb.com/v4"
TEXTLESS = "xx"

# Tests replace this with httpx.MockTransport (TMDB has its own, mastarr.metadata.tmdb.transport).
transport: httpx.AsyncBaseTransport | None = None


class SourceError(Exception):
    pass


@dataclass(frozen=True)
class Candidate:
    provider: str  # tmdb | fanart | tvdb | plex
    url: str  # full size (Plex: a server path)
    preview: str  # small, for the Library > Posters picker
    language: str  # xx: textless
    width: int = 0
    height: int = 0
    score: float = 0.0


@dataclass(frozen=True)
class Wanted:
    """What to find art for."""

    kind: str  # poster | background | season | titlecard | collection | logo
    media_type: str  # movie | tv | collection
    tmdb_id: int | None = None
    tvdb_id: int | None = None
    imdb_id: str | None = None
    season: int | None = None
    episode: int | None = None
    plex_path: str | None = None  # the item's current Plex thumb/art


def languages(setting: str) -> list[str]:
    out = [x.strip().lower() for x in setting.split(",") if x.strip()]
    return out or [TEXTLESS, "en"]


def _client(headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=transport, verify=ssl_context(), timeout=30.0, follow_redirects=True, headers={"User-Agent": f"Mastarr/{__version__}", **(headers or {})})


def _tmdb_url(path: str, size: str = "original") -> str:
    return f"{TMDB_IMAGE_BASE}/t/p/{size}{path}"


def _tmdb_list(images: list[dict[str, Any]]) -> list[Candidate]:
    return [
        Candidate(
            "tmdb",
            _tmdb_url(i["file_path"]),
            _tmdb_url(i["file_path"], "w342"),
            i.get("iso_639_1") or TEXTLESS,
            int(i.get("width") or 0),
            int(i.get("height") or 0),
            float(i.get("vote_average") or 0) * 1000 + int(i.get("vote_count") or 0),
        )
        for i in images
        if i.get("file_path")
    ]


async def tmdb(client: Tmdb, want: Wanted, langs: list[str]) -> list[Candidate]:
    include = ",".join(dict.fromkeys(["null" if lang == TEXTLESS else lang for lang in langs] + ["null"]))
    params = {"include_image_language": include}
    try:
        if want.kind == "collection" and want.tmdb_id:
            data = await client.get(f"/collection/{want.tmdb_id}/images", params)
            return _tmdb_list(data.get("posters") or [])
        if not want.tmdb_id:
            return []
        base = f"/{'movie' if want.media_type == 'movie' else 'tv'}/{want.tmdb_id}"
        if want.kind == "season" and want.season is not None:
            return _tmdb_list((await client.get(f"{base}/season/{want.season}/images", params)).get("posters") or [])
        if want.kind == "titlecard" and want.season is not None and want.episode is not None:
            stills = (await client.get(f"{base}/season/{want.season}/episode/{want.episode}/images", {"include_image_language": include})).get("stills") or []
            return _tmdb_list(stills)
        data = await client.get(f"{base}/images", params)
    except TmdbError as e:
        log.debug("TMDB images for %s: %s", want, e)
        return []
    key = {"poster": "posters", "background": "backdrops", "logo": "logos"}.get(want.kind)
    return _tmdb_list(data.get(key) or []) if key else []


def _fanart_list(items: list[dict[str, Any]], season: int | None = None) -> list[Candidate]:
    out = []
    for i in items:
        if season is not None and str(i.get("season")) not in (str(season), "all"):
            continue
        url = i.get("url") or ""
        if not url:
            continue
        lang = (i.get("lang") or "").lower()
        out.append(Candidate("fanart", url, url.replace("/fanart/", "/preview/"), TEXTLESS if lang in ("", "00") else lang, 0, 0, float(i.get("likes") or 0)))
    return out


async def fanart(key: str, want: Wanted) -> list[Candidate]:
    if not key:
        return []
    if want.media_type == "movie" and (want.tmdb_id or want.imdb_id):
        path = f"/movies/{want.tmdb_id or want.imdb_id}"
        fields = {"poster": "movieposter", "background": "moviebackground", "logo": "hdmovielogo"}
    elif want.media_type == "tv" and want.tvdb_id:
        path = f"/tv/{want.tvdb_id}"
        fields = {"poster": "tvposter", "background": "showbackground", "season": "seasonposter", "logo": "hdtvlogo"}
    else:
        return []
    field = fields.get(want.kind)
    if field is None:
        return []
    try:
        async with _client() as client:
            r = await client.get(FANART_API + path, params={"api_key": key})
    except httpx.HTTPError as e:
        raise SourceError(f"Fanart.tv couldn't be reached ({type(e).__name__})") from e
    if r.status_code == 404:
        return []
    if r.status_code in (401, 403):
        raise SourceError("Fanart.tv refused the API key")
    if r.status_code != 200:
        raise SourceError(f"Fanart.tv answered {r.status_code}")
    data = r.json() if r.content else {}
    return _fanart_list(data.get(field) or [], want.season if want.kind == "season" else None)


_tvdb_token: dict[str, tuple[str, float]] = {}


async def _tvdb_login(key: str, pin: str) -> str:
    cached = _tvdb_token.get(key)
    if cached and cached[1] > time.monotonic():
        return cached[0]
    body = {"apikey": key, **({"pin": pin} if pin else {})}
    try:
        async with _client() as client:
            r = await client.post(f"{TVDB_API}/login", json=body)
    except httpx.HTTPError as e:
        raise SourceError(f"TheTVDB couldn't be reached ({type(e).__name__})") from e
    if r.status_code != 200:
        raise SourceError("TheTVDB refused the API key or PIN")
    token = ((r.json() or {}).get("data") or {}).get("token")
    if not token:
        raise SourceError("TheTVDB didn't sign Mastarr in")
    _tvdb_token[key] = (token, time.monotonic() + 20 * 3600)  # tokens last a month; sign in again daily
    return token


# TheTVDB artwork types: series poster 2, series background 3; movie poster 14, movie background 15
TVDB_TYPES = {("tv", "poster"): 2, ("tv", "background"): 3, ("movie", "poster"): 14, ("movie", "background"): 15}


async def tvdb(key: str, pin: str, want: Wanted) -> list[Candidate]:
    art_type = TVDB_TYPES.get((want.media_type, want.kind))
    if not key or art_type is None or (want.media_type == "tv" and not want.tvdb_id) or want.media_type == "movie":
        return []  # TODO(ref): Posterizarr looks movies up on TheTVDB by their remote ids; Mastarr only has series' ids
    token = await _tvdb_login(key, pin)
    try:
        async with _client({"Authorization": f"Bearer {token}"}) as client:
            r = await client.get(f"{TVDB_API}/series/{want.tvdb_id}/artworks", params={"type": art_type})
    except httpx.HTTPError as e:
        raise SourceError(f"TheTVDB couldn't be reached ({type(e).__name__})") from e
    if r.status_code == 404:
        return []
    if r.status_code != 200:
        raise SourceError(f"TheTVDB answered {r.status_code}")
    artworks = ((r.json() or {}).get("data") or {}).get("artworks") or []
    return [
        Candidate(
            "tvdb",
            a["image"],
            a.get("thumbnail") or a["image"],
            (a.get("language") or TEXTLESS)[:2] if a.get("language") else TEXTLESS,
            int(a.get("width") or 0),
            int(a.get("height") or 0),
            float(a.get("score") or 0),
        )
        for a in artworks
        if a.get("image") and a.get("type") == art_type
    ]


def plex(want: Wanted) -> list[Candidate]:
    """The item's current artwork in Plex (never textless as far as Mastarr can tell: it counts as the second language)."""
    if not want.plex_path:
        return []
    return [Candidate("plex", want.plex_path, want.plex_path, "plex")]


def best(candidates: list[Candidate], langs: list[str], min_width: int) -> Candidate | None:
    """The first language in the order that has an image wide enough; among those the highest scored."""
    usable = [c for c in candidates if not c.width or c.width >= min_width]
    for lang in langs:
        matching = [c for c in usable if c.language == lang]
        if matching:
            return max(matching, key=lambda c: (c.width >= min_width, c.score, c.width))
    plex_art = [c for c in usable if c.provider == "plex"]
    if plex_art and langs != [TEXTLESS]:
        return plex_art[0]
    return None


async def candidates(want: Wanted, providers: list[str], langs: list[str], client: Tmdb | None, fanart_key: str, tvdb_key: str, tvdb_pin: str) -> dict[str, list[Candidate]]:
    """Every source's candidates, in the source order (for the picker)."""
    out: dict[str, list[Candidate]] = {}
    for provider in providers:
        try:
            if provider == "tmdb" and client is not None:
                out["tmdb"] = await tmdb(client, want, langs)
            elif provider == "fanart":
                out["fanart"] = await fanart(fanart_key, want)
            elif provider == "tvdb":
                out["tvdb"] = await tvdb(tvdb_key, tvdb_pin, want)
            elif provider == "plex":
                out["plex"] = plex(want)
        except SourceError as e:
            log.info("Poster artwork from %s: %s", provider, e)
            out[provider] = []
    return out


async def choose(want: Wanted, providers: list[str], langs: list[str], min_width: int, client: Tmdb | None, fanart_key: str, tvdb_key: str, tvdb_pin: str) -> tuple[Candidate, bool] | None:
    """The artwork to use, and whether it's a fallback (not from the first source)."""
    first = True
    for provider in providers:
        found = await candidates(want, [provider], langs, client, fanart_key, tvdb_key, tvdb_pin)
        pick = best(found.get(provider) or [], langs, min_width)
        if pick is not None:
            return pick, not first
        first = False
    return None


async def download(url: str) -> bytes:
    try:
        async with _client() as client:
            r = await client.get(url)
    except httpx.HTTPError as e:
        raise SourceError(f"Couldn't download the artwork ({type(e).__name__})") from e
    if r.status_code != 200 or not r.content:
        raise SourceError(f"The artwork couldn't be downloaded ({r.status_code})")
    return r.content
