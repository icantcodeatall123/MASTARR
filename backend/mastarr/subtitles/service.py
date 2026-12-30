"""Finding subtitles for the library's files and saving them next to the video, as Bazarr does.

A file wants the languages in Settings > Subtitles it doesn't have yet: a subtitle file next to it counts, and so does
a subtitle track inside it when "Skip languages the file already has" is on (from its media info). Searches happen
three ways: when you ask (a movie's, a series', a season's or an episode's Get subtitles, or picking one from a manual
search), after an import, and on the schedule (Settings > Schedules) for the library's files still wanting some. The
last two only for the titles Settings > Subtitles says: none, foreign-language ones (their original language isn't one
of yours) or all. Each site's results are scored against the file (matching.py) and the best one over the minimum
score is saved as `<video name>.<language>[.hi][.forced].<ext>`, in UTF-8. A file that found nothing is looked at
again a day later, then two, four... up to a month. A site that hits a limit or rejects the account is left alone for
a while.
TODO(ref): Bazarr's language profiles per title, forced-only languages, subtitle syncing and upgrades of saved ones.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from dataclasses import dataclass
from datetime import timedelta
from typing import Any

import httpx
from sqlalchemy.orm import Session

from mastarr import offline, settings
from mastarr.commands import commands
from mastarr.core import disk
from mastarr.core import languages as iso639
from mastarr.db import utcnow
from mastarr.indexers.base import db_call
from mastarr.mediafiles import mediainfo
from mastarr.models import (
    EpisodeFileRow,
    EpisodeRow,
    MovieFileRow,
    MovieMetadataRow,
    MovieRow,
    SeriesMetadataRow,
    SeriesRow,
    SubtitleFileRow,
    SubtitleSearchRow,
)
from mastarr.realtime import broker
from mastarr.settings.sections import SubtitleSettings
from mastarr.subtitles import providers as sites
from mastarr.subtitles.matching import Candidate, Video, percent, release_info, score

log = logging.getLogger(__name__)

TASK = "subtitles_search"
SCHEDULED_TASK = "search_wanted_subtitles"
BATCH = 25  # files the scheduled search looks at a run
MAX_WAIT_DAYS = 30
CACHE_SECONDS = 30 * 60  # how long a manual search's results can be downloaded

_paused: dict[str, tuple[float, str]] = {}  # provider -> (until, why)
_manual: dict[str, tuple[float, str, int, Candidate]] = {}  # candidate id -> (expires, kind, file id, candidate)


@dataclass
class FileRef:
    kind: str  # movie | episode
    file_id: int


def config(db: Session) -> SubtitleSettings:
    return settings.get(db, SubtitleSettings)


def languages(cfg: SubtitleSettings) -> list[str]:
    out = []
    for code in cfg.languages:
        language = iso639.find(code)
        if language is not None and language.two not in out:
            out.append(language.two)
    return out


def enabled_providers(cfg: SubtitleSettings) -> list[sites.Provider]:
    """The sites switched on and set up, in the order they're listed."""
    out: list[sites.Provider] = []
    if cfg.opensubtitles and cfg.opensubtitles_username and cfg.opensubtitles_password and cfg.opensubtitles_api_key:
        out.append(sites.OpenSubtitlesCom(cfg.opensubtitles_username, cfg.opensubtitles_password, cfg.opensubtitles_api_key))
    if cfg.subdl and cfg.subdl_api_key:
        out.append(sites.SubDL(cfg.subdl_api_key))
    if cfg.addic7ed:
        out.append(sites.Gestdown())
    if cfg.yify:
        out.append(sites.Yify())
    return out


# tests swap this to use fake sites
providers = enabled_providers


def provider_status(cfg: SubtitleSettings) -> list[dict[str, Any]]:
    """Settings > Subtitles: which sites are in use and which are paused, and why."""
    now = time.monotonic()
    out = []
    for p in providers(cfg):
        until, why = _paused.get(p.name, (0.0, ""))
        out.append({"name": p.name, "label": p.label, "paused": until > now, "reason": why if until > now else None, "minutes": max(0, round((until - now) / 60)) if until > now else 0})
    return out


def _pause(provider: sites.Provider, error: sites.ProviderUnavailable) -> None:
    _paused[provider.name] = (time.monotonic() + error.seconds, str(error))
    log.warning("%s paused for %d minutes: %s", provider.label, error.seconds // 60, error)


def _available(provider: sites.Provider) -> bool:
    until, _ = _paused.get(provider.name, (0.0, ""))
    return until <= time.monotonic()


# -- what a file has and wants ------------------------------------------------------------------------------------


def _two(code: str | None) -> str | None:
    language = iso639.find(code) if code else None
    return language.two if language else None


def _video(db: Session, ref: FileRef) -> tuple[Video, Any, str] | None:
    """The file to search for, its row, and its title's folder."""
    if ref.kind == "movie":
        row = db.get(MovieFileRow, ref.file_id)
        movie = db.get(MovieRow, row.movie_id) if row is not None else None
        meta = db.get(MovieMetadataRow, movie.movie_metadata_id) if movie is not None else None
        if row is None or movie is None or meta is None:
            return None
        folder, title, year = movie.path, meta.title, meta.year
        extra: dict[str, Any] = {"imdb_id": meta.imdb_id, "tmdb_id": meta.tmdb_id}
    else:
        row = db.get(EpisodeFileRow, ref.file_id)
        series = db.get(SeriesRow, row.series_id) if row is not None else None
        meta = db.get(SeriesMetadataRow, series.series_metadata_id) if series is not None else None
        if row is None or series is None or meta is None:
            return None
        episode = db.query(EpisodeRow).filter_by(episode_file_id=row.id).order_by(EpisodeRow.season_number, EpisodeRow.episode_number).first()
        folder, title, year = series.path, meta.title, meta.year
        extra = {"series_imdb_id": meta.imdb_id, "series_tvdb_id": meta.tvdb_id, "season": episode.season_number if episode else row.season_number, "episode": episode.episode_number if episode else None}
    if offline.drive_down(folder) is not None:
        return None
    path = os.path.join(folder, row.relative_path)
    name = row.scene_name or os.path.splitext(os.path.basename(row.original_file_path or row.relative_path))[0]
    info = release_info(name)
    model = mediainfo.MediaInfoModel.from_dict(row.media_info)
    if model is not None:  # what the file holds fills in what its name doesn't say
        resource = mediainfo.resource(row.media_info, name) or {}
        if not info.resolution and model.height:
            info.resolution = next((r for r, h in (("2160p", 1600), ("1080p", 800), ("720p", 500), ("576p", 540), ("480p", 0)) if model.height >= h), None)
        if not info.video_codec and resource.get("video_codec"):
            info.video_codec = {"x264": "H.264", "AVC": "H.264", "h264": "H.264", "x265": "H.265", "HEVC": "H.265", "h265": "H.265"}.get(resource["video_codec"], resource["video_codec"])
    video = Video(
        kind=ref.kind,
        path=path,
        size=row.size,
        title=title,
        year=year,
        release_name=name,
        info=info,
        original_language=_two(meta.original_language),
        audio_languages=list(model.audio_languages) if model else [],
        embedded_subtitles=list(model.subtitles) if model else [],
        **extra,
    )
    return video, row, folder


def _external(db: Session, ref: FileRef, video: Video) -> set[str]:
    """Languages of the subtitle files next to the video: the ones Mastarr knows of, and any named like it."""
    found: set[str] = set()
    column = SubtitleFileRow.movie_file_id if ref.kind == "movie" else SubtitleFileRow.episode_file_id
    for (relative,) in db.query(SubtitleFileRow.relative_path).filter(column == ref.file_id):
        code = _code_from_name(relative)
        if code:
            found.add(code)
    stem = os.path.splitext(os.path.basename(video.path))[0].lower()
    folder = os.path.dirname(video.path)
    try:
        names = os.listdir(folder) if os.path.isdir(folder) else []
    except OSError:
        names = []
    for name in names:
        lower = name.lower()
        if lower.startswith(stem + ".") and lower.endswith(sites.SUBTITLE_EXTENSIONS):
            code = _code_from_name(name)
            if code:
                found.add(code)
    return found


_TAGS = {"hi", "sdh", "cc", "forced", "foreign", "default", "full"}


def _code_from_name(name: str) -> str | None:
    """"Movie.en.hi.srt" -> "en": the last part before the extension that's a language, past tags like "hi" (hearing
    impaired, which is also Hindi's code: a lone "hi" is Hindi)."""
    parts = [p.lower() for p in os.path.basename(name).split(".")[1:-1]]
    languages = [p for p in reversed(parts) if len(p) in (2, 3) and _two(p)]
    for part in languages:
        if part not in _TAGS:
            return _two(part)
    return _two(languages[0]) if languages else None


def has(db: Session, ref: FileRef, video: Video, cfg: SubtitleSettings) -> set[str]:
    found = _external(db, ref, video)
    if cfg.skip_embedded:
        found |= {c for c in (_two(x) for x in video.embedded_subtitles) if c}
    return found


def foreign(video: Video, wanted: list[str]) -> bool:
    """Its original language (TMDB), else its main audio's, isn't one you read."""
    original = video.original_language or (_two(video.audio_languages[0]) if video.audio_languages else None)
    return original is not None and original not in wanted


def wanted_for(db: Session, ref: FileRef, video: Video, cfg: SubtitleSettings, automatic: bool) -> list[str]:
    wanted = languages(cfg)
    if automatic:
        mode = cfg.movies if ref.kind == "movie" else cfg.series
        if mode == "off" or (mode == "foreign" and not foreign(video, wanted)):
            return []
    have = has(db, ref, video, cfg)
    return [code for code in wanted if code not in have]


# -- searching, choosing, saving ---------------------------------------------------------------------------------


async def search(video: Video, wanted: list[str], cfg: SubtitleSettings) -> list[Candidate]:
    """Every site's subtitles in these languages, scored against the file, best first."""
    usable = [p for p in providers(cfg) if _available(p) and (p.movies if video.kind == "movie" else p.episodes)]
    if not usable or not wanted:
        return []
    if any(isinstance(p, sites.OpenSubtitlesCom) for p in usable):
        await asyncio.to_thread(video.opensubtitles_hash)  # reads 128 KiB of the file, off the event loop

    async def one(p: sites.Provider) -> list[Candidate]:
        try:
            return await p.search(video, wanted)
        except sites.ProviderUnavailable as e:
            _pause(p, e)
        except httpx.HTTPError as e:
            _pause(p, sites.ProviderUnavailable(f"{p.label} can't be reached ({type(e).__name__})", 900))
        except Exception:  # noqa: BLE001 - one site's trouble mustn't stop the others
            log.warning("Searching %s for subtitles failed", p.label, exc_info=True)
        return []

    results = [c for found in await asyncio.gather(*(one(p) for p in usable)) for c in found if c.language in wanted]
    preference = {"never": False, "avoid": False, "prefer": True}[cfg.hearing_impaired]
    order = {p.name: i for i, p in enumerate(usable)}
    for c in results:
        c.score = score(c, video, preference)
        c.percent = percent(c.score, video.kind)
    results.sort(key=lambda c: (-c.score, order.get(c.provider, 99), -c.downloads))
    return results


def choose(candidates: list[Candidate], language: str, kind: str, cfg: SubtitleSettings) -> list[Candidate]:
    """The language's subtitles good enough to save, best first."""
    minimum = cfg.minimum_score_movie if kind == "movie" else cfg.minimum_score_episode
    good = [c for c in candidates if c.language == language and c.percent >= minimum and not c.forced]
    if cfg.hearing_impaired == "never":
        good = [c for c in good if not c.hearing_impaired]
    elif cfg.hearing_impaired == "avoid":
        good = [c for c in good if not c.hearing_impaired] + [c for c in good if c.hearing_impaired]
    return good


_CODEPAGES = {"ar": "cp1256", "fa": "cp1256", "el": "cp1253", "he": "cp1255", "tr": "cp1254", "ru": "cp1251", "bg": "cp1251", "uk": "cp1251", "sr": "cp1251", "mk": "cp1251", "pl": "cp1250", "cs": "cp1250", "sk": "cp1250", "hu": "cp1250", "ro": "cp1250", "hr": "cp1250", "sl": "cp1250", "bs": "cp1250", "vi": "cp1258", "th": "cp874", "zh": "gb18030", "ja": "shift_jis", "ko": "cp949"}  # fmt: skip


def to_utf8(content: bytes, language: str) -> bytes | None:
    """The subtitle as UTF-8: as it is when it already is, else from the language's usual Windows code page. None
    for something that isn't a subtitle."""
    text = None
    for encoding in ("utf-8-sig", _CODEPAGES.get(language, "cp1252"), "latin-1"):
        try:
            text = content.decode(encoding)
            break
        except (UnicodeDecodeError, LookupError):
            continue
    if text is None or not text.strip():
        return None
    if "-->" not in text and "[Script Info]" not in text and "{" not in text[:200]:
        return None
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n").encode("utf-8")


def target_path(video: Video, candidate: Candidate, extension: str) -> str:
    suffix = f".{candidate.language}" + (".hi" if candidate.hearing_impaired else "") + (".forced" if candidate.forced else "")
    return os.path.splitext(video.path)[0] + suffix + extension


def _record(db: Session, ref: FileRef, folder: str, path: str, candidate: Candidate) -> None:
    from mastarr.parser.movie.languages import IsoLanguages as MovieIso
    from mastarr.parser.tv.languages import IsoLanguages as TvIso

    relative = os.path.relpath(path, folder)
    iso = (MovieIso if ref.kind == "movie" else TvIso).find(candidate.language)
    language_id = getattr(getattr(iso, "language", None), "id", 0) if iso is not None else 0
    tags = (["hi"] if candidate.hearing_impaired else []) + (["forced"] if candidate.forced else [])
    column = SubtitleFileRow.movie_file_id if ref.kind == "movie" else SubtitleFileRow.episode_file_id
    row = db.query(SubtitleFileRow).filter(column == ref.file_id, SubtitleFileRow.relative_path == relative).one_or_none()
    if row is None:
        if ref.kind == "movie":
            file = db.get(MovieFileRow, ref.file_id)
            row = SubtitleFileRow(movie_id=file.movie_id if file else None, movie_file_id=ref.file_id, relative_path=relative)
        else:
            file = db.get(EpisodeFileRow, ref.file_id)
            row = SubtitleFileRow(series_id=file.series_id if file else None, episode_file_id=ref.file_id, season_number=file.season_number if file else None, relative_path=relative)
        db.add(row)
    row.extension = os.path.splitext(path)[1].lower()
    row.language = language_id
    row.language_tags = tags
    row.last_updated = utcnow()


def _searched(db: Session, ref: FileRef, language: str, result: str, found: bool) -> None:
    row = db.query(SubtitleSearchRow).filter_by(kind=ref.kind, file_id=ref.file_id, language=language).one_or_none()
    if row is None:
        row = SubtitleSearchRow(kind=ref.kind, file_id=ref.file_id, language=language, searches=0)
        db.add(row)
    row.searches = 0 if found else (row.searches or 0) + 1
    row.last_search = utcnow()
    row.result = result[:512]


async def save(ref: FileRef, video: Video, folder: str, candidate: Candidate, cfg: SubtitleSettings, overwrite: bool = False) -> str | None:
    """Download the subtitle and write it next to the video. The path it was saved at, or None."""
    provider = next((p for p in providers(cfg) if p.name == candidate.provider), None)
    if provider is None or not _available(provider):
        return None
    try:
        got = await provider.download(candidate, video)
    except sites.ProviderUnavailable as e:
        _pause(provider, e)
        return None
    except httpx.HTTPError as e:
        _pause(provider, sites.ProviderUnavailable(f"{provider.label} can't be reached ({type(e).__name__})", 900))
        return None
    except Exception:  # noqa: BLE001
        log.warning("Downloading a subtitle from %s failed", provider.label, exc_info=True)
        return None
    if got is None:
        return None
    content, extension = got
    text = to_utf8(content, candidate.language)
    if text is None:
        log.info("%s sent something that isn't a subtitle for %s", provider.label, video.release_name)
        return None
    path = target_path(video, candidate, extension if extension in (".srt", ".ass", ".ssa", ".vtt") else ".srt")
    if os.path.exists(path) and not overwrite:
        return None

    def write() -> None:
        tmp = path + ".mastarr-part"
        with open(tmp, "wb") as f:
            f.write(text)
        os.replace(tmp, path)

    try:
        await asyncio.to_thread(write)
    except OSError as e:
        log.warning("Couldn't save the subtitle %s: %s", path, e)
        return None
    await db_call(lambda db: _record(db, ref, folder, path, candidate))
    log.info("Saved %s subtitles from %s (%s%%): %s", candidate.language, provider.label, candidate.percent, path)
    return path


async def for_file(ref: FileRef, automatic: bool) -> list[str]:
    """Search one file for the languages it wants and save the best of each. What was saved, as "en", "fr"."""
    loaded = await db_call(lambda db: (config(db), _video(db, ref)))
    cfg, found = loaded
    if found is None:
        return []
    video, _, folder = found
    wanted = await db_call(lambda db: wanted_for(db, ref, video, cfg, automatic))
    if not wanted:
        return []
    candidates = await search(video, wanted, cfg)
    saved: list[str] = []
    for language in wanted:
        chosen = None
        for candidate in choose(candidates, language, video.kind, cfg)[:3]:
            if await save(ref, video, folder, candidate, cfg):
                chosen = candidate
                break
        result = f"{chosen.provider} {chosen.percent}%" if chosen else (f"Best match {max((c.percent for c in candidates if c.language == language), default=0)}%" if any(c.language == language for c in candidates) else "None found")
        await db_call(lambda db, lang=language, r=result, ok=chosen is not None: _searched(db, ref, lang, r, ok))
        if chosen:
            saved.append(language)
    if saved:
        broker.publish("subtitles.updated", {"kind": ref.kind, "file_id": ref.file_id}, audience="admin")
    return saved


# -- which files ---------------------------------------------------------------------------------------------------


def files_for(db: Session, body: dict[str, Any]) -> list[FileRef]:
    """The files a command is about: movies, series, a season, or episodes."""
    out: list[FileRef] = []
    movie_ids = [int(i) for i in body.get("movie_ids") or []]
    if movie_ids:
        out += [FileRef("movie", i) for (i,) in db.query(MovieFileRow.id).filter(MovieFileRow.movie_id.in_(movie_ids))]
    series_ids = [int(i) for i in body.get("series_ids") or []] + ([int(body["series_id"])] if body.get("series_id") is not None else [])
    episode_ids = [int(i) for i in body.get("episode_ids") or []]
    if episode_ids:
        out += [FileRef("episode", i) for (i,) in db.query(EpisodeRow.episode_file_id).filter(EpisodeRow.id.in_(episode_ids), EpisodeRow.episode_file_id > 0).distinct()]
    elif series_ids:
        query = db.query(EpisodeFileRow.id).filter(EpisodeFileRow.series_id.in_(series_ids))
        if body.get("season_number") is not None:
            query = query.filter(EpisodeFileRow.season_number == int(body["season_number"]))
        out += [FileRef("episode", i) for (i,) in query.order_by(EpisodeFileRow.season_number, EpisodeFileRow.relative_path)]
    return out


def _wait(searches: int) -> timedelta:
    return timedelta(days=min(MAX_WAIT_DAYS, 2 ** max(0, searches - 1)))


def wanted_files(db: Session, limit: int = BATCH) -> list[FileRef]:
    """Files whose titles get subtitles by themselves (Settings > Subtitles) and that may still be missing some: not
    looked at lately, newest files first."""
    cfg = config(db)
    now = utcnow()
    recent: dict[tuple[str, int], timedelta] = {}
    last: dict[tuple[str, int], Any] = {}
    for row in db.query(SubtitleSearchRow):
        k = (row.kind, row.file_id)
        if row.last_search is not None and (k not in last or row.last_search > last[k]):
            last[k] = row.last_search
            recent[k] = _wait(row.searches)
    out: list[FileRef] = []
    for kind, mode, model in (("movie", cfg.movies, MovieFileRow), ("episode", cfg.series, EpisodeFileRow)):
        if mode == "off":
            continue
        for (file_id,) in db.query(model.id).order_by(model.id.desc()):
            k = (kind, file_id)
            if k in last and last[k] + recent[k] > now:
                continue
            ref = FileRef(kind, file_id)
            found = _video(db, ref)
            if found is None or not wanted_for(db, ref, found[0], cfg, automatic=True):
                continue
            out.append(ref)
            if len(out) >= limit:
                return out
    return out


async def run(body: dict[str, Any]) -> str:
    """The "subtitles_search" command: the files of the movies, series, season or episodes asked for. Asked for by
    you, every language you want is searched; after an import, only for the titles that get them by themselves."""
    automatic = not body.get("user_invoked")
    refs = await db_call(lambda db: files_for(db, body))
    if not refs:
        return "No files to search"
    saved = 0
    for ref in refs:
        saved += len(await for_file(ref, automatic))
    if saved:
        return f"Saved {saved} subtitle{'' if saved == 1 else 's'} for {len(refs)} file{'' if len(refs) == 1 else 's'}"
    # a paused site wasn't searched at all: say so, rather than that nothing was good enough
    paused = [p for p in provider_status(await db_call(config)) if p["paused"]]
    if paused:
        return "No subtitles saved. " + " · ".join(f"{p['label']} is paused for {p['minutes']} min: {p['reason']}" for p in paused)
    return "No subtitles good enough were found"


async def run_wanted(body: dict[str, Any] | None = None) -> str:
    """The scheduled search: a batch of the files still wanting subtitles."""
    refs = await db_call(wanted_files)
    saved = 0
    for ref in refs:
        saved += len(await for_file(ref, automatic=True))
    return f"Looked at {len(refs)} file{'' if len(refs) == 1 else 's'}, saved {saved} subtitle{'' if saved == 1 else 's'}"


def after_import(db: Session, media_type: str, title_id: int) -> None:
    """An import: its files get subtitles when Settings > Subtitles says this title does (decided when it runs)."""
    cfg = config(db)
    if (cfg.movies if media_type == "movie" else cfg.series) == "off" or not providers(cfg):
        return
    commands.push(TASK, {"movie_ids": [title_id]} if media_type == "movie" else {"series_id": title_id}, trigger="system")


# -- manual search and the library pages --------------------------------------------------------------------------


def _resource(c: Candidate) -> dict[str, Any]:
    return {
        "id": c.id,
        "provider": c.provider,
        "language": c.language,
        "releases": c.releases,
        "hearing_impaired": c.hearing_impaired,
        "forced": c.forced,
        "score": c.score,
        "percent": c.percent,
        "downloads": c.downloads,
        "page_link": c.page_link,
    }


async def manual_search(ref: FileRef) -> dict[str, Any]:
    """Every subtitle the sites have in your languages for one file, scored; download one with `manual_download`."""
    cfg, found = await db_call(lambda db: (config(db), _video(db, ref)))
    if found is None:
        raise LookupError("No such file")
    video, _, _ = found
    candidates = await search(video, languages(cfg), cfg)
    now = time.monotonic()
    for key in [k for k, v in _manual.items() if v[0] < now]:
        _manual.pop(key, None)
    for c in candidates:
        _manual[c.id] = (now + CACHE_SECONDS, ref.kind, ref.file_id, c)
    minimum = cfg.minimum_score_movie if video.kind == "movie" else cfg.minimum_score_episode
    return {"minimum": minimum, "release": video.release_name, "results": [_resource(c) for c in candidates], "providers": provider_status(cfg)}


async def manual_download(candidate_id: str) -> str:
    cached = _manual.get(candidate_id)
    if cached is None:
        raise LookupError("Search again: that result is no longer known")
    _, kind, file_id, candidate = cached
    ref = FileRef(kind, file_id)
    cfg, found = await db_call(lambda db: (config(db), _video(db, ref)))
    if found is None:
        raise LookupError("No such file")
    video, _, folder = found
    path = await save(ref, video, folder, candidate, cfg, overwrite=True)
    if path is None:
        raise RuntimeError("The subtitle couldn't be downloaded")
    await db_call(lambda db: _searched(db, ref, candidate.language, f"{candidate.provider} {candidate.percent}% (chosen)", True))
    broker.publish("subtitles.updated", {"kind": kind, "file_id": file_id}, audience="admin")
    return path


def file_subtitles(db: Session, ref: FileRef) -> dict[str, Any] | None:
    """A file's subtitles: the files next to it and the tracks inside it, and what it still wants."""
    found = _video(db, ref)
    if found is None:
        return None
    video, _, folder = found
    cfg = config(db)
    column = SubtitleFileRow.movie_file_id if ref.kind == "movie" else SubtitleFileRow.episode_file_id
    external = [
        {"id": r.id, "path": r.relative_path, "language": _code_from_name(r.relative_path), "tags": list(r.language_tags or []), "exists": disk.file_exists(os.path.join(folder, r.relative_path))}
        for r in db.query(SubtitleFileRow).filter(column == ref.file_id).order_by(SubtitleFileRow.relative_path)
    ]
    searches = {r.language: {"last_search": r.last_search.isoformat() if r.last_search else None, "result": r.result} for r in db.query(SubtitleSearchRow).filter_by(kind=ref.kind, file_id=ref.file_id)}
    return {
        "kind": ref.kind,
        "file_id": ref.file_id,
        "external": external,
        "embedded": [c for c in dict.fromkeys(_two(x) or x for x in video.embedded_subtitles)],
        "wanted": wanted_for(db, ref, video, cfg, automatic=False),
        "searches": searches,
    }


def delete_file(db: Session, subtitle_id: int) -> None:
    """Delete a subtitle file (to the recycle bin) and forget it."""
    from mastarr import recyclebin

    row = db.get(SubtitleFileRow, subtitle_id)
    if row is None:
        return
    if row.movie_id is not None:
        movie = db.get(MovieRow, row.movie_id)
        folder, origin = (movie.path if movie else ""), recyclebin.Origin("Subtitle deleted in Mastarr", "movie", row.movie_id, os.path.basename(row.relative_path))
    else:
        series = db.get(SeriesRow, row.series_id)
        folder, origin = (series.path if series else ""), recyclebin.Origin("Subtitle deleted in Mastarr", "tv", row.series_id or 0, os.path.basename(row.relative_path))
    path = os.path.join(folder, row.relative_path)
    if folder and os.path.exists(path):
        recyclebin.discard(db, [path], origin)
    db.delete(row)


def register() -> None:
    from mastarr import schedules
    from mastarr.scheduler import scheduler

    commands.register(TASK, "Search for subtitles", run, live="Searching for subtitles")
    commands.register(SCHEDULED_TASK, "Search for wanted subtitles", run_wanted, live="Searching for wanted subtitles")
    scheduler.register(SCHEDULED_TASK, "Look for wanted subtitles", schedules.interval("subtitles"), _scheduled, live="Searching for wanted subtitles")


async def _scheduled() -> None:
    await run_wanted()
