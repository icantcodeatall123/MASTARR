"""Library > Posters' runs (after Posterizarr's modes): the library (titles still without their images), one title,
new titles as Plex gets them, backups of what Plex shows now, restoring them, resetting titles to Plex's own artwork,
and importing a folder of images someone else made (Posterizarr's manual asset path).

Images are kept in a Kometa-style asset folder (<asset folder>/Movies|TV/<title folder>/poster.jpg, background.jpg,
Season01.jpg, S01E04.jpg; Collections/<name>/poster.jpg) and recorded in `poster_assets`; with Upload to Plex on, each is
uploaded to its Plex item and only uploaded again when it changes. A title Plex labels with the skip label is left
alone, and so is an image chosen or uploaded by hand (`custom`), unless a run is told to start over.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import regex
from sqlalchemy.orm import Session

from mastarr import live, settings
from mastarr.core.config import get_env
from mastarr.db import utcnow
from mastarr.indexers.base import db_call
from mastarr.metadata import service as metadata_service
from mastarr.metadata.images import TMDB_IMAGE_BASE
from mastarr.models import MovieMetadataRow, MovieRow, PosterAssetRow, SeriesMetadataRow, SeriesRow
from mastarr.models.media import MediaRow
from mastarr.parser.movie.parser import normalize_title
from mastarr.plex.server import PlexServerError
from mastarr.posters import compose, sources
from mastarr.realtime import broker
from mastarr.settings.sections import PosterSettings, PosterStyle

log = logging.getLogger(__name__)

COMMAND = "posters_run"
RESET_COMMAND = "posters_reset"
BACKUP_COMMAND = "posters_backup"
RESTORE_COMMAND = "posters_restore"
IMPORT_COMMAND = "posters_import"
NEW_TASK = "posters_new_titles"
KINDS = ("poster", "background", "season", "titlecard", "collection")
PARALLEL = 3  # titles worked on at once (downloads and drawing; Plex takes the uploads one by one)
_UNSAFE = regex.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass
class Title:
    media_type: str  # movie | tv
    id: int
    name: str
    year: int
    folder: str
    tmdb_id: int | None
    tvdb_id: int | None
    imdb_id: str | None
    rating_key: str | None
    poster_path: str | None = None  # TMDB's, for the page


@dataclass
class Progress:
    running: bool = False
    action: str = ""
    total: int = 0
    done: int = 0
    made: int = 0
    uploaded: int = 0
    kept: int = 0
    skipped: int = 0
    failed: int = 0
    current: str = ""
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


progress = Progress()
_new: set[tuple[str, int]] = set()  # imported titles waiting for Plex (and their images)


def publish() -> None:
    if progress.running and progress.total > 1:
        live.progress(min(progress.done + 1, progress.total), progress.total)
    if progress.running and progress.current:
        live.step(progress.current)
    broker.publish("posters.progress", progress.to_dict(), audience="admin")


def config(db: Session) -> PosterSettings:
    return settings.get(db, PosterSettings)


def asset_root(cfg: PosterSettings) -> Path:
    return Path(cfg.asset_folder) if cfg.asset_folder.strip() else get_env().config_dir / "posters" / "assets"


def backup_root() -> Path:
    return get_env().config_dir / "posters" / "backup"


def wanted_kinds(cfg: PosterSettings) -> list[str]:
    return [k for k, on in (("poster", cfg.posters), ("background", cfg.backgrounds), ("season", cfg.season_posters), ("titlecard", cfg.title_cards), ("collection", cfg.collections)) if on]


def style_for(cfg: PosterSettings, kind: str) -> PosterStyle:
    return {"poster": cfg.poster_style, "season": cfg.season_style, "background": cfg.background_style, "titlecard": cfg.title_card_style, "collection": cfg.collection_style}[kind]


def safe(name: str) -> str:
    return _UNSAFE.sub("", name).strip(" .") or "Untitled"


def file_for(title: Title | None, kind: str, season: int | None = None, episode: int | None = None, name: str = "") -> str:
    """Where an image goes in the asset folder (Kometa's names)."""
    if kind == "collection":
        return f"Collections/{safe(name)}/poster.jpg"
    assert title is not None
    base = f"{'Movies' if title.media_type == 'movie' else 'TV'}/{safe(title.folder)}"
    if kind == "season":
        return f"{base}/Season{season:02d}.jpg"
    if kind == "titlecard":
        return f"{base}/S{season:02d}E{episode:02d}.jpg"
    return f"{base}/{'poster' if kind == 'poster' else 'background'}.jpg"


def library_titles(db: Session, only: set[tuple[str, int]] | None = None) -> list[Title]:
    """Library titles with files that Plex has (a rating key), movies first."""
    keys = {(m, t): rk for m, t, rk in db.query(MediaRow.media_type, MediaRow.tmdb_id, MediaRow.rating_key).filter(MediaRow.rating_key.is_not(None))}
    out: list[Title] = []
    movies = (
        db.query(MovieRow.id, MovieRow.path, MovieMetadataRow.title, MovieMetadataRow.year, MovieMetadataRow.tmdb_id, MovieMetadataRow.imdb_id, MovieMetadataRow.poster_path)
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .filter(MovieRow.movie_file_id > 0)
        .order_by(MovieMetadataRow.title)
    )
    for movie_id, path, name, year, tmdb_id, imdb_id, poster in movies:
        if only is None or ("movie", movie_id) in only:
            out.append(Title("movie", movie_id, name, year or 0, os.path.basename(path.rstrip("\\/")), tmdb_id, None, imdb_id, keys.get(("movie", tmdb_id)), poster))
    series = (
        db.query(SeriesRow.id, SeriesRow.path, SeriesMetadataRow.title, SeriesMetadataRow.year, SeriesMetadataRow.tmdb_id, SeriesMetadataRow.tvdb_id, SeriesMetadataRow.imdb_id, SeriesMetadataRow.poster_path)
        .join(SeriesMetadataRow, SeriesMetadataRow.id == SeriesRow.series_metadata_id)
        .order_by(SeriesMetadataRow.title)
    )
    for series_id, path, name, year, tmdb_id, tvdb_id, imdb_id, poster in series:
        if only is None or ("tv", series_id) in only:
            out.append(Title("tv", series_id, name, year or 0, os.path.basename(path.rstrip("\\/")), tmdb_id, tvdb_id, imdb_id, keys.get(("tv", tmdb_id)), poster))
    out.sort(key=lambda t: (t.media_type != "movie", normalize_title(t.name)))  # Radarr's sort title: "The Matrix" under M
    return out


def _find(db: Session, media_type: str, title_id: int, kind: str, season: int | None, episode: int | None, name: str = "") -> PosterAssetRow | None:
    return (
        db.query(PosterAssetRow)
        .filter_by(media_type=media_type, title_id=title_id, kind=kind, season_number=-1 if season is None else season, episode_number=-1 if episode is None else episode, name=name)
        .one_or_none()
    )


def resource(row: PosterAssetRow) -> dict[str, Any]:
    return {
        "id": row.id,
        "media_type": row.media_type,
        "title_id": row.title_id,
        "kind": row.kind,
        "season": None if row.season_number < 0 else row.season_number,
        "episode": None if row.episode_number < 0 else row.episode_number,
        "name": row.name or None,
        "source": row.source,
        "language": row.language,
        "fallback": row.fallback,
        "custom": row.custom,
        "plex_own": row.plex_own,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "uploaded_at": row.uploaded_at.isoformat() if row.uploaded_at else None,
        "in_plex": bool(row.uploaded_at) and row.uploaded_hash == row.file_hash,
        "error": row.error,
        "version": row.file_hash[:12],
    }


# -- making one image --------------------------------------------------------------------------------------------------


@dataclass
class Made:
    path: str
    data: bytes
    source: str
    url: str | None
    language: str | None
    fallback: bool
    titled: bool = True  # the title (or its logo) is drawn on it


class Job:
    """One run: the settings, the TMDB client and the Plex server it works with."""

    def __init__(self, cfg: PosterSettings, client: Any, server: Any, force: bool = False, upload: bool | None = None) -> None:
        self.cfg = cfg
        self.client = client
        self.server = server
        self.force = force
        self.upload = cfg.upload_to_plex if upload is None else upload
        self.langs = sources.languages(cfg.languages)
        self.root = asset_root(cfg)
        self.plex_lock = asyncio.Lock()
        self.finished: set[tuple[str, int, str]] = set()  # titles' posters and backgrounds already made (and in Plex)
        self.children: dict[str, list[dict[str, Any]]] = {}  # Plex's seasons and episodes by parent, for images by hand

    async def logo(self, title: Title) -> Any:
        want = sources.Wanted("logo", title.media_type, title.tmdb_id, title.tvdb_id, title.imdb_id)
        langs = [lang for lang in self.langs if lang != sources.TEXTLESS] or ["en"]
        found = await sources.candidates(want, [p for p in self.cfg.providers if p in ("tmdb", "fanart")], langs, self.client, self.cfg.fanart_api_key, "", "")
        pick = sources.best([c for cs in found.values() for c in cs], langs, 0)
        if pick is None:
            return None
        try:
            return compose.open_image(await sources.download(pick.url))
        except (sources.SourceError, OSError):
            return None

    async def art(self, want: sources.Wanted) -> tuple[bytes, sources.Candidate, bool] | None:
        min_width = self.cfg.min_poster_width if want.kind in ("poster", "season", "collection") else self.cfg.min_background_width
        found = await sources.choose(want, list(self.cfg.providers), self.langs, min_width, self.client, self.cfg.fanart_api_key, self.cfg.tvdb_api_key, self.cfg.tvdb_pin)
        if found is None:
            return None
        pick, fallback = found
        data = await (self.server.raw(pick.url) if pick.provider == "plex" else sources.download(pick.url))
        return data, pick, fallback

    async def render(self, kind: str, art: bytes, title: Title | None, text: str, label: str) -> bytes:
        style = style_for(self.cfg, kind)
        logo = await self.logo(title) if title is not None and style.add_text and style.text_source == "logo" and kind in ("poster", "background") else None

        def draw() -> bytes:
            return compose.to_jpeg(compose.compose(kind, compose.open_image(art), style, text, label, logo))

        return await asyncio.to_thread(draw)

    async def make(
        self,
        title: Title | None,
        kind: str,
        rating_key: str | None,
        plex_path: str | None,
        season: int | None = None,
        episode: int | None = None,
        text: str = "",
        name: str = "",
        collection_tmdb: int | None = None,
    ) -> str:
        """Make (or keep) one image and upload it. Returns made | kept | skipped | failed."""
        media_type = title.media_type if title is not None else "collection"
        title_id = title.id if title is not None else 0
        row = await db_call(lambda db: _find(db, media_type, title_id, kind, season, episode, name))
        relative = file_for(title, kind, season, episode, name)
        path = self.root / relative
        if row is not None and not self.force and (row.custom or path.is_file()):
            if row.plex_own:
                return "kept"
            if self.upload and rating_key and row.uploaded_hash != row.file_hash and path.is_file():
                await self.push(row.id, rating_key, kind, path.read_bytes())
                return "made"
            return "kept"
        want = sources.Wanted(
            kind, "collection" if kind == "collection" else media_type, collection_tmdb if kind == "collection" else (title.tmdb_id if title else None),
            title.tvdb_id if title else None, title.imdb_id if title else None, season, episode, plex_path,
        )  # fmt: skip
        try:
            found = await self.art(want)
            if found is None and kind == "titlecard" and title is not None:
                # Posterizarr's BackgroundFallback: no still for the episode, the show's background instead
                found = await self.art(sources.Wanted("background", title.media_type, title.tmdb_id, title.tvdb_id, title.imdb_id))
            if found is None:
                await db_call(lambda db: _note(db, media_type, title_id, kind, season, episode, name, relative, "No artwork in the chosen languages"))
                return "skipped"
            data, pick, fallback = found
            style = style_for(self.cfg, kind)
            label = compose.label_for(style.label_format, season, episode) if kind in ("season", "titlecard") else ""
            image = await self.render(kind, data, title, text, label)
        except (sources.SourceError, OSError) as e:
            await db_call(lambda db, msg=str(e): _note(db, media_type, title_id, kind, season, episode, name, relative, msg))
            return "failed"
        await asyncio.to_thread(_write, path, image)
        made = Made(relative, image, pick.provider, pick.url if pick.provider != "plex" else None, pick.language, fallback, style.add_text and bool(text.strip()))
        row_id = await db_call(lambda db: _record(db, media_type, title_id, kind, season, episode, name, made, rating_key, custom=False))
        if self.upload and rating_key:
            await self.push(row_id, rating_key, kind, image)
        return "made"

    async def push(self, row_id: int, rating_key: str, kind: str, data: bytes) -> None:
        async with self.plex_lock:
            try:
                await self.server.upload_art(rating_key, data, "arts" if kind == "background" else "posters")
            except Exception as e:  # noqa: BLE001 - Plex's errors are PlexServerError; keep going either way
                await db_call(lambda db, msg=str(e): _uploaded(db, row_id, error=msg))
                return
        progress.uploaded += 1
        await db_call(lambda db: _uploaded(db, row_id))

    async def title(self, t: Title, kinds: list[str]) -> list[str]:
        """Every image `kinds` asks for, for one title."""
        if not t.rating_key and self.upload:
            return ["skipped"]
        top = [k for k in kinds if k in ("poster", "background")]
        if not self.force and all((t.media_type, t.id, k) in self.finished for k in top) and not (t.media_type == "tv" and {"season", "titlecard"} & set(kinds)):
            return ["kept"] * len(top)  # nothing to ask Plex or the sources about
        results: list[str] = []
        meta: dict[str, Any] = {}
        if t.rating_key and self.server is not None:
            try:
                meta = await self.server.metadata(t.rating_key) or {}
            except Exception as e:  # noqa: BLE001
                log.debug("Plex metadata for %s: %s", t.name, e)
        labels = {(x.get("tag") or "").lower() for x in meta.get("Label") or []}
        if self.cfg.skip_label and self.cfg.skip_label.lower() in labels:
            return ["skipped"]
        if "poster" in kinds:
            results.append(await self.make(t, "poster", t.rating_key, meta.get("thumb"), text=t.name))
        if "background" in kinds:
            results.append(await self.make(t, "background", t.rating_key, meta.get("art"), text=t.name))
        if t.media_type == "tv" and ("season" in kinds or "titlecard" in kinds) and t.rating_key and self.server is not None:
            seasons = await self.server.children(t.rating_key)
            for s in seasons:
                number = s.get("index")
                if number is None:
                    continue
                if "season" in kinds:
                    results.append(await self.make(t, "season", str(s.get("ratingKey")), s.get("thumb"), season=int(number), text=t.name))
                if "titlecard" in kinds:
                    for e in await self.server.children(str(s.get("ratingKey"))):
                        if e.get("index") is None:
                            continue
                        results.append(await self.make(t, "titlecard", str(e.get("ratingKey")), e.get("thumb"), season=int(number), episode=int(e["index"]), text=e.get("title") or ""))
        return results


def _write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".part")
    temp.write_bytes(data)
    os.replace(temp, path)


def _hash(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _record(db: Session, media_type: str, title_id: int, kind: str, season: int | None, episode: int | None, name: str, made: Made, rating_key: str | None, custom: bool) -> int:
    row = _find(db, media_type, title_id, kind, season, episode, name)
    if row is None:
        row = PosterAssetRow(media_type=media_type, title_id=title_id, kind=kind, season_number=-1 if season is None else season, episode_number=-1 if episode is None else episode, name=name)
        db.add(row)
    row.source, row.source_url, row.language, row.fallback, row.custom, row.titled = (made.source, made.url, made.language, made.fallback, custom, made.titled)
    row.plex_own = False
    row.file, row.file_hash, row.created_at, row.error = (made.path, _hash(made.data), utcnow(), None)
    row.rating_key = rating_key or row.rating_key
    db.flush()
    return row.id


def _note(db: Session, media_type: str, title_id: int, kind: str, season: int | None, episode: int | None, name: str, relative: str, error: str) -> None:
    row = _find(db, media_type, title_id, kind, season, episode, name)
    if row is None:
        row = PosterAssetRow(
            media_type=media_type, title_id=title_id, kind=kind, season_number=-1 if season is None else season,
            episode_number=-1 if episode is None else episode, name=name, source="none", file=relative, file_hash="",
        )  # fmt: skip
        db.add(row)
    row.error = error[:500]


def _uploaded(db: Session, row_id: int, error: str | None = None) -> None:
    row = db.get(PosterAssetRow, row_id)
    if row is None:
        return
    if error:
        row.error = f"Plex: {error}"[:500]
        return
    row.uploaded_at, row.uploaded_hash, row.error, row.plex_own = utcnow(), row.file_hash, None, False


# -- runs --------------------------------------------------------------------------------------------------------------


async def _job(force: bool = False, upload: bool | None = None) -> Job:
    from mastarr.plex import service as plex

    cfg = await db_call(config)
    try:
        client = await metadata_service.client()
    except Exception:  # noqa: BLE001 - no TMDB key: the other sources still answer
        client = None
    try:
        server = await db_call(plex.server_for)
    except Exception:  # noqa: BLE001 - Plex not set up: images are made, not uploaded
        server = None
    return Job(cfg, client, server, force, upload if server is not None else False)


async def run(body: dict[str, Any] | None = None) -> str:
    """The "posters_run" command: the whole library (or `titles`: [[media_type, id], ...]), the kinds Settings asks
    for (or `kinds`), keeping what's made unless `force`."""
    body = body or {}
    if progress.running:
        return "Already making posters"
    job = await _job(bool(body.get("force")))
    only = {(m, int(i)) for m, i in body.get("titles") or []} or None
    titles = await db_call(lambda db: library_titles(db, only))
    kinds = [k for k in body.get("kinds") or wanted_kinds(job.cfg) if k in KINDS]
    job.finished = await db_call(lambda db: finished(db, job))
    progress.__init__()  # type: ignore[misc]
    progress.running, progress.action, progress.total = (True, "Making posters", len(titles) + (1 if "collection" in kinds and only is None else 0))
    publish()
    semaphore = asyncio.Semaphore(PARALLEL)

    async def one(t: Title) -> None:
        async with semaphore:
            progress.current = t.name
            try:
                for result in await job.title(t, [k for k in kinds if k != "collection"]):
                    setattr(progress, result, getattr(progress, result) + 1)
            except Exception as e:  # noqa: BLE001 - one title's failure doesn't stop the run
                log.warning("Posters for %s failed: %s", t.name, e)
                progress.failed += 1
                progress.errors = [*progress.errors[-9:], f"{t.name}: {e}"]
            progress.done += 1
            publish()

    try:
        await asyncio.gather(*(one(t) for t in titles))
        if only is None:
            await db_call(cleanup)
        if "collection" in kinds and only is None and job.server is not None:
            for result in await collections(job):
                setattr(progress, result, getattr(progress, result) + 1)
            progress.done += 1
    finally:
        progress.running, progress.current = False, ""
        publish()
    return f"{progress.made} made, {progress.uploaded} uploaded, {progress.kept} kept, {progress.skipped} without artwork, {progress.failed} failed"


def finished(db: Session, job: Job) -> set[tuple[str, int, str]]:
    """Posters and backgrounds made, on disk and (with uploads on) in Plex as they are, or put back to Plex's own."""
    rows = db.query(
        PosterAssetRow.media_type, PosterAssetRow.title_id, PosterAssetRow.kind, PosterAssetRow.file, PosterAssetRow.file_hash, PosterAssetRow.uploaded_hash, PosterAssetRow.plex_own
    ).filter(PosterAssetRow.kind.in_(("poster", "background")), PosterAssetRow.file_hash != "")
    return {(m, i, k) for m, i, k, file, file_hash, uploaded, own in rows if (own or uploaded == file_hash or not job.upload) and (job.root / file).is_file()}


async def collections(job: Job) -> list[str]:
    """Plex's movie collections, each with a poster from TMDB's collection of that name."""
    results = []
    for section in await job.server.sections():
        if section.type != "movie":
            continue
        for item in await job.server.collections(section.id):
            name = item.get("title") or ""
            if not name or job.client is None:
                continue
            try:
                found = (await job.client.get("/search/collection", {"query": regex.sub(r"\s+collection$", "", name, flags=regex.IGNORECASE)})).get("results") or []
            except Exception:  # noqa: BLE001
                found = []
            results.append(await job.make(None, "collection", str(item.get("ratingKey")), item.get("thumb"), text=name, name=name, collection_tmdb=found[0]["id"] if found else None))
    return results


async def scheduled() -> None:
    from mastarr.commands import commands

    if (await db_call(config)).enabled:
        commands.push(COMMAND, {}, trigger="scheduled")


def note_new(media_type: str, title_id: int) -> None:
    """After an import: the title gets its images once Plex has it (Posterizarr's Tautulli and arr triggers)."""
    _new.add((media_type, title_id))


async def new_titles() -> None:
    """The "posters_new_titles" task: titles imported lately that Plex now has."""
    if not _new or progress.running:
        return
    cfg = await db_call(config)
    # the library's first Make Posters is the go-ahead: until then nothing changes in Plex by itself
    if not (cfg.enabled and cfg.new_titles) or not await db_call(lambda db: db.query(PosterAssetRow.id).filter(PosterAssetRow.file_hash != "").first() is not None):
        _new.clear()
        return
    waiting = set(_new)
    titles = await db_call(lambda db: library_titles(db, waiting))
    ready = [t for t in titles if t.rating_key]
    if not ready:
        return
    from mastarr.commands import commands

    for t in ready:
        _new.discard((t.media_type, t.id))
    commands.push(COMMAND, {"titles": [[t.media_type, t.id] for t in ready]}, trigger="system")


# -- one title by hand (the Library > Posters picker, after Posterizarr's manual mode) ------------------------------------


async def title_candidates(media_type: str, title_id: int, kind: str, season: int | None = None, episode: int | None = None) -> list[dict[str, Any]]:
    job = await _job()
    titles = await db_call(lambda db: library_titles(db, {(media_type, title_id)}))
    if not titles:
        return []
    t = titles[0]
    want = sources.Wanted(kind, media_type, t.tmdb_id, t.tvdb_id, t.imdb_id, season, episode)
    found = await sources.candidates(want, [p for p in job.cfg.providers if p != "plex"], job.langs, job.client, job.cfg.fanart_api_key, job.cfg.tvdb_api_key, job.cfg.tvdb_pin)
    # each source's art in the language order (textless first), best scored first; TMDB's previews come through
    # Mastarr's image cache, as everywhere else in the UI
    rank = {lang: i for i, lang in enumerate(job.langs)}
    return [
        {"provider": c.provider, "url": c.url, "preview": c.preview.replace(TMDB_IMAGE_BASE, "/api/v1/imageproxy/tmdb") if c.provider == "tmdb" else c.preview, "language": c.language, "width": c.width, "height": c.height}
        for cs in found.values()
        for c in sorted(cs, key=lambda c: (rank.get(c.language, len(rank)), -c.score))
    ]


async def use_art(
    media_type: str, title_id: int, kind: str, data: bytes | None = None, url: str | None = None, season: int | None = None, episode: int | None = None, styled: bool = True
) -> dict[str, Any]:
    """Make an image from artwork picked or uploaded by hand (kept by later runs), and upload it."""
    job = await _job()
    titles = await db_call(lambda db: library_titles(db, {(media_type, title_id)}))
    if not titles:
        raise LookupError("That title isn't in the library")
    if data is None:
        if not url:
            raise ValueError("Choose an image")
        data = await sources.download(url)
    row_id = await _use(job, titles[0], kind, data, season, episode, styled, "url" if url else "upload", url)
    return await db_call(lambda db: resource(db.get(PosterAssetRow, row_id)))  # type: ignore[arg-type]


async def _use(job: Job, t: Title, kind: str, data: bytes, season: int | None, episode: int | None, styled: bool, source: str, url: str | None) -> int:
    """An image for one of a title's slots from artwork given to Mastarr (picked, uploaded or imported): drawn with the
    style or used as it is, kept by later runs, and uploaded."""
    try:
        compose.open_image(data)
    except OSError as e:
        raise ValueError("That isn't an image Mastarr can read") from e
    rating_key = t.rating_key
    text = t.name
    if kind in ("season", "titlecard") and job.server is not None and t.rating_key:
        rating_key, text = await _child_key(job.server, t.rating_key, season, episode, t.name, job.children)
    style = style_for(job.cfg, kind)
    label = compose.label_for(style.label_format, season, episode) if kind in ("season", "titlecard") else ""
    if styled:
        image = await job.render(kind, data, t, text, label)
    else:
        image = await asyncio.to_thread(lambda: compose.to_jpeg(compose.cover(compose.open_image(data), compose.SIZES[kind]).convert("RGB")))
    relative = file_for(t, kind, season, episode)
    await asyncio.to_thread(_write, job.root / relative, image)
    # an image used as it is counts as titled: posters people make and share carry the title
    made = Made(relative, image, source, url[:1024] if url else None, None, False, style.add_text and bool(text.strip()) if styled else True)
    row_id = await db_call(lambda db: _record(db, t.media_type, t.id, kind, season, episode, "", made, rating_key, custom=True))
    if job.upload and rating_key:
        await job.push(row_id, rating_key, kind, image)
    return row_id


async def _child_key(server: Any, rating_key: str, season: int | None, episode: int | None, show: str, cache: dict[str, list[dict[str, Any]]] | None = None) -> tuple[str | None, str]:
    async def children(key: str) -> list[dict[str, Any]]:
        if cache is None:
            return await server.children(key)
        if key not in cache:
            cache[key] = await server.children(key)
        return cache[key]

    for s in await children(rating_key):
        if s.get("index") == season:
            if episode is None:
                return str(s.get("ratingKey")), show
            for e in await children(str(s.get("ratingKey"))):
                if e.get("index") == episode:
                    return str(e.get("ratingKey")), e.get("title") or ""
    return None, show


async def remake(media_type: str, title_id: int, kinds: list[str] | None = None) -> str:
    """Start this title's images over (what was picked by hand too)."""
    job = await _job(force=True)
    titles = await db_call(lambda db: library_titles(db, {(media_type, title_id)}))
    if not titles:
        raise LookupError("That title isn't in the library")
    results = await job.title(titles[0], [k for k in (kinds or wanted_kinds(job.cfg)) if k != "collection"])
    return f"{results.count('made')} made" + (f", {results.count('skipped')} without artwork" if "skipped" in results else "")


# -- preview (Library > Posters > Style, after Posterizarr's testing mode) ------------------------------------------------


async def preview(style: PosterStyle, kind: str, media_type: str | None = None, title_id: int | None = None) -> bytes:
    """A small image of how `kind` looks with `style` (unsaved): a library title's art, else a test pattern."""
    job = await _job()
    art: bytes | None = None
    text, label, title = "A Title That Goes On For A While", "", None
    if media_type and title_id:
        titles = await db_call(lambda db: library_titles(db, {(media_type, title_id)}))
        if titles:
            title = titles[0]
            text = title.name
            want = sources.Wanted("background" if kind == "titlecard" else kind if kind != "season" else "poster", media_type, title.tmdb_id, title.tvdb_id, title.imdb_id)
            try:
                found = await job.art(want)
                art = found[0] if found else None
            except (sources.SourceError, OSError):
                art = None
    if kind in ("season", "titlecard"):
        label = compose.label_for(style.label_format, 1, 4 if kind == "titlecard" else None)
        if kind == "titlecard":
            text = "An Episode Title"
    logo = await job.logo(title) if title is not None and style.add_text and style.text_source == "logo" else None

    def draw() -> bytes:
        base = compose.open_image(art) if art else _test_pattern(compose.SIZES[kind])
        image = compose.compose(kind, base, style, text, label, logo)
        image.thumbnail((640, 640))
        return compose.to_jpeg(image, quality=85)

    return await asyncio.to_thread(draw)


def _test_pattern(size: tuple[int, int]) -> Any:
    """Posterizarr's testing mode draws on pink; this is a calmer stand-in."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", size, (52, 58, 84, 255))
    draw = ImageDraw.Draw(image)
    step = max(size) // 12
    for i in range(-size[1], size[0], step):
        draw.line((i, 0, i + size[1], size[1]), fill=(70, 78, 112, 255), width=step // 3)
    return image


# -- backup, restore, reset (Posterizarr's -Backup, -Restore and -PosterReset) -----------------------------------------


def _backup_file(t: Title, kind: str) -> Path:
    return backup_root() / ("Movies" if t.media_type == "movie" else "TV") / safe(t.folder) / f"{kind}.jpg"


async def backup(_body: dict[str, Any] | None = None) -> str:
    """Download what Plex shows now (posters and backgrounds) into <config>/posters/backup."""
    job = await _job()
    if job.server is None:
        return "Plex isn't set up"
    titles = [t for t in await db_call(lambda db: library_titles(db)) if t.rating_key]
    progress.__init__()  # type: ignore[misc]
    progress.running, progress.action, progress.total = (True, "Backing up Plex's artwork", len(titles))
    publish()
    saved = 0
    try:
        for t in titles:
            progress.current = t.name
            try:
                meta = await job.server.metadata(t.rating_key) or {}
                for kind, key in (("poster", "thumb"), ("background", "art")):
                    if meta.get(key):
                        data = await job.server.raw(meta[key])
                        await asyncio.to_thread(_write, _backup_file(t, kind), data)
                        saved += 1
            except Exception as e:  # noqa: BLE001
                progress.failed += 1
                log.debug("Backup of %s: %s", t.name, e)
            progress.done += 1
            if progress.done % 25 == 0:
                publish()
    finally:
        progress.running, progress.current = False, ""
        publish()
    return f"{saved} images backed up"


async def restore(_body: dict[str, Any] | None = None) -> str:
    """Upload the backed-up artwork to Plex again."""
    job = await _job()
    if job.server is None:
        return "Plex isn't set up"
    titles = [t for t in await db_call(lambda db: library_titles(db)) if t.rating_key]
    restored = 0
    for t in titles:
        for kind in ("poster", "background"):
            path = _backup_file(t, kind)
            if path.is_file():
                try:
                    await job.server.upload_art(t.rating_key, path.read_bytes(), "arts" if kind == "background" else "posters")
                    restored += 1
                except Exception as e:  # noqa: BLE001
                    log.debug("Restore of %s: %s", t.name, e)
    return f"{restored} images restored"


def _uploaded_choice(choice: dict[str, Any]) -> bool:
    """One of Plex's artwork choices that someone uploaded (Mastarr, Posterizarr, Plex Web): its ratingKey is
    upload://..., and its key the same, URL-encoded, behind /library/metadata/<id>/file?url=."""
    rating_key, key = str(choice.get("ratingKey") or ""), str(choice.get("key") or "")
    return rating_key.startswith("upload://") or "upload://" in key or "upload%3A%2F%2F" in key


def _selected(choice: dict[str, Any]) -> bool:
    return choice.get("selected") in (True, 1, "1", "true")


async def _plex_own(server: Any, rating_key: str, kind: str) -> str:
    """Select Plex's own artwork for one item: the first choice that isn't an upload (the agent's, or a local asset).
    Returns "back" (switched), "already" (Plex shows one of its own) or "none" (Plex has nothing of its own to go back
    to); raises PlexServerError when Plex goes on showing the upload, so a reset that didn't take is never marked done."""
    element = "arts" if kind == "background" else "posters"
    choices = await server.art_choices(rating_key, element)
    shown = next((c for c in choices if _selected(c)), None)
    if shown is not None and not _uploaded_choice(shown):
        return "already"
    original = next((c for c in choices if not _uploaded_choice(c) and (c.get("ratingKey") or c.get("key"))), None)
    if original is None:
        return "none"
    await server.select_art(rating_key, str(original.get("ratingKey") or original.get("key")), "art" if kind == "background" else "poster")
    shown = next((c for c in await server.art_choices(rating_key, element) if _selected(c)), None)
    if shown is not None and _uploaded_choice(shown):
        raise PlexServerError("Plex went on showing the uploaded image")
    return "back"


_NOUNS = {"poster": "poster", "background": "background", "season": "season poster", "titlecard": "title card", "collection": "collection poster"}


@dataclass
class PutBack:
    """What a reset did: the images Plex shows its own artwork for now (kind, rating key), how many it switched, and
    what didn't go back."""

    own: set[tuple[str, str]] = field(default_factory=set)
    switched: int = 0
    errors: list[str] = field(default_factory=list)

    def message(self) -> str:
        text = f"{self.switched} image{'' if self.switched == 1 else 's'} back to Plex's own" if self.switched else "Plex already shows its own artwork"
        return text + (f", {len(self.errors)} not put back" if self.errors else "")


def _reset_targets(t: Title, items: list[tuple[str, str]]) -> list[tuple[str, str, bool]]:
    """(kind, rating key, made by Mastarr) to put back for a title: its poster and background under the key Plex has
    now, and the season posters and title cards Mastarr has images for."""
    made = {kind for kind, _ in items}
    top = [(kind, t.rating_key, kind in made) for kind in ("poster", "background")] if t.rating_key else []
    return top + [(kind, key, True) for kind, key in items if kind not in ("poster", "background")]


async def _put_back(server: Any, name: str, targets: list[tuple[str, str, bool]], result: PutBack) -> None:
    """A kind Mastarr never made that Plex has nothing of its own for is left as it is, quietly."""
    for kind, key, made in targets:
        try:
            state = await _plex_own(server, key, kind)
        except Exception as e:  # noqa: BLE001 - one item's failure doesn't stop the rest
            result.errors.append(f"{name}: {e}")
            log.info("Couldn't put Plex's own %s back for %s: %s", _NOUNS[kind], name, e)
            continue
        if state == "none":
            if made:
                result.errors.append(f"{name}: Plex has no {_NOUNS[kind]} of its own")
            continue
        result.switched += state == "back"
        result.own.add((kind, key))


async def reset(body: dict[str, Any] | None = None) -> str:
    """Put titles back on Plex's own artwork (Posterizarr's -PosterReset): posters and backgrounds, and the season posters,
    title cards and collection posters Mastarr made; `titles`, or the whole library. Nothing is deleted: Mastarr's
    images stay in the asset folder, and those Plex now shows its own artwork instead of are marked so, and later runs
    don't upload them again until they're picked, made again or started over."""
    body = body or {}
    if progress.running:
        return "Posters are busy; try again when they're done"
    job = await _job()
    if job.server is None:
        return "Plex isn't set up"
    only = {(m, int(i)) for m, i in body.get("titles") or []} or None
    titles = await db_call(lambda db: library_titles(db, only))
    items = await db_call(lambda db: _made_items(db, only))
    progress.__init__()  # type: ignore[misc]
    progress.running, progress.action, progress.total = (True, "Putting Plex's own artwork back", len(titles) + (1 if only is None else 0))
    publish()
    result = PutBack()

    def counted() -> None:
        progress.failed, progress.errors = len(result.errors), result.errors[-10:]

    try:
        for t in titles:
            progress.current = t.name
            await _put_back(job.server, t.name, _reset_targets(t, items.get((t.media_type, t.id), [])), result)
            await db_call(lambda db, t=t: _mark_plex_own(db, t.media_type, t.id, result.own, t.rating_key))
            counted()
            progress.done += 1
            if progress.done % 10 == 0:
                publish()
        if only is None:
            await _put_back(job.server, "Collections", [(kind, key, True) for kind, key in items.get(("collection", 0), [])], result)
            await db_call(lambda db: _mark_plex_own(db, "collection", 0, result.own))
            counted()
            progress.done += 1
    finally:
        progress.running, progress.current = False, ""
        publish()
    return result.message()


async def reset_title(media_type: str, title_id: int) -> dict[str, Any]:
    """One title back on Plex's own artwork, now (the title's Plex's Own): what went back, and what didn't."""
    job = await _job()
    if job.server is None:
        raise LookupError("Plex isn't set up")
    titles = await db_call(lambda db: library_titles(db, {(media_type, title_id)}))
    if not titles or not titles[0].rating_key:
        raise LookupError("Plex doesn't have that title")
    t = titles[0]
    items = await db_call(lambda db: _made_items(db, {(media_type, title_id)}))
    result = PutBack()
    await _put_back(job.server, t.name, _reset_targets(t, items.get((media_type, title_id), [])), result)
    await db_call(lambda db: _mark_plex_own(db, media_type, title_id, result.own, t.rating_key))
    errors = [e.split(": ", 1)[-1] for e in result.errors]
    if errors and not result.switched:
        raise PlexServerError(errors[0])
    return {"message": result.message(), "errors": errors}


def _made_items(db: Session, only: set[tuple[str, int]] | None) -> dict[tuple[str, int], list[tuple[str, str]]]:
    """The images Mastarr has for each title (and the collections): (kind, the Plex rating key it's for). Not only the
    ones it knows it uploaded: a reset that didn't take may already have forgotten the upload."""
    out: dict[tuple[str, int], list[tuple[str, str]]] = {}
    query = db.query(PosterAssetRow.media_type, PosterAssetRow.title_id, PosterAssetRow.kind, PosterAssetRow.rating_key).filter(
        PosterAssetRow.rating_key.is_not(None), PosterAssetRow.file_hash != ""
    )
    for media_type, title_id, kind, rating_key in query:
        if only is None or (media_type, title_id) in only:
            out.setdefault((media_type, title_id), []).append((kind, rating_key))
    return out


def _mark_plex_own(db: Session, media_type: str, title_id: int, own: set[tuple[str, str]], rating_key: str | None = None) -> None:
    """Mark the images Plex shows its own artwork instead of: a title's poster and background by the key Plex has for
    the title now, season posters, title cards and collections by their own."""
    for row in db.query(PosterAssetRow).filter_by(media_type=media_type, title_id=title_id):
        key = rating_key if row.kind in ("poster", "background") and rating_key else row.rating_key
        if key is not None and (row.kind, key) in own:
            row.uploaded_at = row.uploaded_hash = None
            row.plex_own = bool(row.file_hash)


# -- import a folder (Posterizarr's ManualAssetPath / UploadExistingAssets) -------------------------------------------

IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".webp")
MAX_IMPORT = 40 * 1024 * 1024
_TAGS = regex.compile(r"[\[{(]\s*(?:tmdb|tvdb|imdb)(?:id)?[-=: ]\s*[^\]})]*[\]})]", regex.IGNORECASE)
_TMDB = regex.compile(r"tmdb(?:id)?[-=: ]\s*(\d+)", regex.IGNORECASE)
_TVDB = regex.compile(r"tvdb(?:id)?[-=: ]\s*(\d+)", regex.IGNORECASE)
_IMDB = regex.compile(r"\b(tt\d{6,})\b", regex.IGNORECASE)
_POSTER = {"poster", "folder", "cover", "movie", "show", "default"}
_BACKGROUND = {"background", "backdrop", "fanart", "art"}
_SEASON = regex.compile(r"^season[ _-]?(\d{1,4})(?:-poster)?$|^season-(specials)-poster$|^(specials)$", regex.IGNORECASE)
_EPISODE = regex.compile(r"^s(\d{1,4})e(\d{1,4})$", regex.IGNORECASE)
# Kometa's <folder>_Season01 and ThePosterDB's "<Title (Year)> - Season 1" (its set downloads)
_FLAT = regex.compile(r"^(?P<key>.+?)(?:_| - )(?P<what>background|backdrop|fanart|season ?\d{1,4}|specials|s\d{1,4} ?e\d{1,4})$", regex.IGNORECASE)
_MOVIE_DIRS = {"movies", "movie", "films", "film"}
_TV_DIRS = {"tv", "tv shows", "shows", "series", "tvshows"}


@dataclass
class Found:
    """One image in an imported folder: what title it's for (`key`, a folder name or a title), which image, and
    whether the folders it's in say movie or TV."""

    path: Path
    key: str
    kind: str
    season: int | None = None
    episode: int | None = None
    hint: str | None = None


def _image_kind(name: str) -> tuple[str, int | None, int | None] | None:
    """poster.jpg, background.jpg, Season01.jpg, S01E04.jpg (Kometa's and Posterizarr's names), and Plex's own local
    asset names (folder.jpg, fanart.jpg, season01-poster.jpg, season-specials-poster.jpg)."""
    lower = name.lower()
    if lower in _POSTER:
        return "poster", None, None
    if lower in _BACKGROUND:
        return "background", None, None
    if m := _SEASON.match(name):
        return "season", 0 if (m.group(2) or m.group(3)) else int(m.group(1)), None
    if m := _EPISODE.match(name):
        return "titlecard", int(m.group(1)), int(m.group(2))
    return None


def _flat_kind(stem: str) -> tuple[str, str, int | None, int | None]:
    """Flat names: <title folder>.jpg, <title folder>_background.jpg, _Season01, _S01E04 (Kometa), and
    "<Title (Year)> - Season 1.jpg", " - Specials", " - S01E04" (ThePosterDB)."""
    m = _FLAT.match(stem)
    if not m:
        return stem, "poster", None, None
    what = m.group("what").replace(" ", "")
    found = _image_kind(what)
    kind, season, episode = found if found else ("poster", None, None)
    return m.group("key"), kind, season, episode


def scan_folder(root: Path) -> list[Found]:
    """Every image under `root` with what it's for, from its name and its folder's."""
    out: list[Found] = []
    for directory, _dirs, files in os.walk(root):
        here = Path(directory)
        parts = {p.lower() for p in here.relative_to(root).parts} | {root.name.lower()}
        hint = "movie" if parts & _MOVIE_DIRS else "tv" if parts & _TV_DIRS else None
        for file in files:
            path = here / file
            if path.suffix.lower() not in IMAGE_SUFFIXES or file.startswith("."):
                continue
            nested = _image_kind(path.stem)
            if nested is not None and here != root:
                out.append(Found(path, here.name, nested[0], nested[1], nested[2], hint))
            else:
                key, kind, season, episode = _flat_kind(path.stem)
                out.append(Found(path, key, kind, season, episode, hint))
    return sorted(out, key=lambda f: str(f.path))


def _norm(text: str) -> str:
    return regex.sub(r"[^\p{L}\p{N}]+", "", _TAGS.sub("", text).lower())


class TitleIndex:
    """Library titles by what an image's folder or file name may call them: a {tmdb-949} or tt-id tag, the title's
    folder name, "Title (Year)", or the title alone when only one title has it."""

    def __init__(self, titles: list[Title]) -> None:
        self.by_id: dict[tuple[str, str], list[Title]] = {}
        self.by_name: dict[str, list[Title]] = {}
        for t in titles:
            for source, value in (("tmdb", t.tmdb_id), ("tvdb", t.tvdb_id), ("imdb", t.imdb_id)):
                if value:
                    self.by_id.setdefault((source, str(value).lower()), []).append(t)
            names = {_norm(t.folder), _norm(f"{t.name} ({t.year})") if t.year else "", _norm(t.name)}
            for n in names - {""}:
                self.by_name.setdefault(n, []).append(t)

    def find(self, key: str, kind: str, hint: str | None) -> Title | None:
        media = "tv" if kind in ("season", "titlecard") else hint
        for source, pattern in (("tmdb", _TMDB), ("tvdb", _TVDB), ("imdb", _IMDB)):
            if m := pattern.search(key):
                pick = self._one(self.by_id.get((source, m.group(1).lower()), []), media)
                if pick is not None:
                    return pick
        return self._one(self.by_name.get(_norm(key), []), media)

    @staticmethod
    def _one(found: list[Title], media: str | None) -> Title | None:
        if media:
            found = [t for t in found if t.media_type == media]
        unique = {(t.media_type, t.id): t for t in found}
        return next(iter(unique.values())) if len(unique) == 1 else None


async def import_folder(body: dict[str, Any] | None = None) -> str:
    """The "posters_import" command: a folder of ready-made images (Kometa's or Posterizarr's asset folder, a set from
    ThePosterDB or MediUX named that way) matched to library titles and used like art picked by hand: drawn with the
    style when `styled`, else as they are, kept by later runs and uploaded."""
    body = body or {}
    root = Path(str(body.get("path") or ""))
    styled = bool(body.get("styled"))
    if progress.running:
        return "Posters are busy; try again when they're done"
    if not root.is_dir():
        return "That folder isn't there"
    files = await asyncio.to_thread(scan_folder, root)
    index = TitleIndex(await db_call(lambda db: library_titles(db)))
    job = await _job()
    progress.__init__()  # type: ignore[misc]
    progress.running, progress.action, progress.total = (True, "Importing posters", len(files))
    publish()
    unmatched: list[str] = []
    try:
        for found in files:
            progress.current = found.path.name
            title = index.find(found.key, found.kind, found.hint)
            if title is None:
                progress.skipped += 1
                unmatched.append(found.path.name)
            else:
                try:
                    if found.path.stat().st_size > MAX_IMPORT:
                        raise ValueError("bigger than 40 MB")
                    data = await asyncio.to_thread(found.path.read_bytes)
                    await _use(job, title, found.kind, data, found.season, found.episode, styled, "folder", str(found.path))
                    progress.made += 1
                except (ValueError, OSError, sources.SourceError) as e:
                    progress.failed += 1
                    progress.errors = [*progress.errors[-9:], f"{found.path.name}: {e}"]
            progress.done += 1
            if progress.done % 10 == 0:
                publish()
    finally:
        progress.running, progress.current = False, ""
        publish()
    if unmatched:
        log.info("Posters import: no library title for %s", ", ".join(unmatched[:50]) + (" …" if len(unmatched) > 50 else ""))
    return f"{progress.made} imported, {progress.uploaded} uploaded, {progress.skipped} not matched" + (f", {progress.failed} failed" if progress.failed else "")


# -- overview --------------------------------------------------------------------------------------------------------


def overview(db: Session) -> dict[str, Any]:
    cfg = config(db)
    rows = db.query(PosterAssetRow.kind, PosterAssetRow.error, PosterAssetRow.uploaded_hash, PosterAssetRow.file_hash).all()
    counts: dict[str, dict[str, int]] = {}
    for kind, error, uploaded, file_hash in rows:
        c = counts.setdefault(kind, {"made": 0, "in_plex": 0, "missing": 0})
        if error and not file_hash:
            c["missing"] += 1
        else:
            c["made"] += 1
            c["in_plex"] += 1 if uploaded and uploaded == file_hash else 0
    root = asset_root(cfg)
    return {"enabled": cfg.enabled, "kinds": wanted_kinds(cfg), "counts": counts, "asset_folder": str(root), "progress": progress.to_dict(), "backup_folder": str(backup_root())}


def library_art(db: Session, media_type: str, ids: list[int] | None = None) -> dict[int, dict[str, Any]]:
    """The posters to show on the Movies and TV pages (Settings: Show them on the Movies and TV pages), by title id:
    the image and whether the title under it is left out because it's on the poster (No title under posters that carry
    it). Titles Plex shows its own artwork for keep TMDB's poster, as everywhere else. Poster mode off: none."""
    cfg = config(db)
    if not (cfg.enabled and cfg.in_library):
        return {}
    query = db.query(PosterAssetRow.id, PosterAssetRow.title_id, PosterAssetRow.file_hash, PosterAssetRow.titled).filter(
        PosterAssetRow.media_type == media_type, PosterAssetRow.kind == "poster", PosterAssetRow.file_hash != "", PosterAssetRow.plex_own.is_(False)
    )
    if ids is not None:
        query = query.filter(PosterAssetRow.title_id.in_(ids))
    return {title_id: {"id": asset_id, "version": file_hash[:12], "hide_title": bool(titled and cfg.hide_titles)} for asset_id, title_id, file_hash, titled in query}


def title_assets(db: Session, media_type: str, title_id: int) -> list[dict[str, Any]]:
    rows = db.query(PosterAssetRow).filter_by(media_type=media_type, title_id=title_id).order_by(PosterAssetRow.kind, PosterAssetRow.season_number, PosterAssetRow.episode_number)
    return [resource(r) for r in rows]


THUMB_WIDTHS = (240, 400, 640)


def asset_file(db: Session, asset_id: int, width: int | None = None) -> Path | None:
    """A made image's file, or a copy at least `width` wide (one of THUMB_WIDTHS) for grids: a 2000x3000 poster is a
    couple of megabytes, its 400px copy a few dozen kilobytes. Copies are kept in the cache by the image's hash."""
    row = db.get(PosterAssetRow, asset_id)
    if row is None or not row.file_hash:
        return None
    path = asset_root(config(db)) / row.file
    if not path.is_file():
        return None
    if width is None:
        return path
    size = next((w for w in THUMB_WIDTHS if w >= width), THUMB_WIDTHS[-1])
    thumb = get_env().config_dir / "cache" / "posters" / f"{asset_id}-{row.file_hash[:12]}-{size}.jpg"
    if not thumb.is_file():
        try:
            _write(thumb, compose.thumbnail(path.read_bytes(), size))
        except OSError as e:
            log.debug("Couldn't make a small copy of %s: %s", path, e)
            return path
        for old in thumb.parent.glob(f"{asset_id}-*-{size}.jpg"):
            if old != thumb:
                old.unlink(missing_ok=True)
    return thumb


async def plex_image(asset_id: int, width: int) -> tuple[bytes, str]:
    """What Plex shows for one of Mastarr's images (put back to Plex's own), resized by Plex."""
    from mastarr.plex import service as plex

    found = await db_call(lambda db: db.query(PosterAssetRow.kind, PosterAssetRow.rating_key).filter_by(id=asset_id).one_or_none())
    if found is None or not found.rating_key:
        raise LookupError("No such image in Plex")
    try:
        server = await db_call(plex.server_for)
    except Exception as e:  # noqa: BLE001 - Plex not set up
        raise LookupError("Plex isn't set up") from e
    meta = await server.metadata(found.rating_key) or {}
    path = meta.get("art" if found.kind == "background" else "thumb")
    if not path:
        raise LookupError("Plex shows nothing there")
    wide = found.kind in ("background", "titlecard")
    return await server.image(path, width, round(width * 9 / 16) if wide else round(width * 1.5))


def cleanup(db: Session) -> int:
    """Images of titles that left the library go too (Posterizarr's AssetCleanup)."""
    cfg = config(db)
    root = asset_root(cfg)
    movies = {i for (i,) in db.query(MovieRow.id)}
    series = {i for (i,) in db.query(SeriesRow.id)}
    gone = [r for r in db.query(PosterAssetRow).filter(PosterAssetRow.media_type != "collection") if r.title_id not in (movies if r.media_type == "movie" else series)]
    for row in gone:
        if row.file:
            path = root / row.file
            path.unlink(missing_ok=True)
            try:
                path.parent.rmdir()  # only when nothing else is in the title's folder
            except OSError:
                pass
        db.delete(row)
    return len(gone)


def register() -> None:
    from datetime import timedelta

    from mastarr import schedules
    from mastarr.commands import commands
    from mastarr.scheduler import scheduler

    commands.register(COMMAND, "Make posters", run, live="Making posters")
    commands.register(RESET_COMMAND, "Reset posters to Plex's", reset, live="Putting Plex's posters back")
    commands.register(BACKUP_COMMAND, "Back up Plex's artwork", backup, live="Backing up Plex's artwork")
    commands.register(RESTORE_COMMAND, "Restore Plex's artwork", restore, live="Restoring Plex's artwork")
    commands.register(IMPORT_COMMAND, "Import posters", import_folder, live="Importing posters")
    scheduler.register("posters_run", "Make custom posters", schedules.interval("posters"), scheduled, live="Making posters")
    scheduler.register(NEW_TASK, "Posters for new titles", timedelta(minutes=10), new_titles, persist=False, live="Making posters for new titles")
