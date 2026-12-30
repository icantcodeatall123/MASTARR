"""Indexers (admin): CRUD, schema, test, categories, status, interactive search and release download.

Mirrors Radarr's /api/v3/indexer (ProviderControllerBase: test on save unless forceSave, unique names),
/indexer/action/newznabCategories, /indexerstatus and Prowlarr's /api/v1/search.
"""

from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.orm import Session

from mastarr.auth.deps import Principal, require_admin
from mastarr.decisions import service as decisions
from mastarr.db import get_db
from mastarr.indexers import announce
from mastarr.indexers import newznab_categories as std
from mastarr.indexers import service
from mastarr.indexers.cardigann import settings as cardigann_settings
from mastarr.indexers.cardigann import store as cardigann_store
from mastarr.indexers import status as indexer_status
from mastarr.indexers.base import IndexerDefinition, db_call
from mastarr.indexers.exceptions import ReleaseDownloadException, ReleaseUnavailableException
from mastarr.indexers.generators import (
    DailyEpisodeSearchCriteria,
    MovieInfo,
    MovieSearchCriteria,
    NewznabCategory,
    SeasonSearchCriteria,
    SeriesInfo,
    SingleEpisodeSearchCriteria,
)
from mastarr.indexers.describe import describe_release
from mastarr.indexers.release import ReleaseInfo
from mastarr.parser.movie import parser as movie_parser
from mastarr.models import IndexerRow, IndexerStatusRow
from mastarr.realtime import broker

router = APIRouter(tags=["indexers"])

Implementation = Literal["TorrentLeech", "Torznab", "Cardigann"]

IMPLEMENTATION_INFO: dict[str, dict[str, str]] = {
    "TorrentLeech": {
        "name": "TorrentLeech",
        "description": "Private tracker. Signs in with your TorrentLeech account (Prowlarr's TorrentLeech definition).",
        "info_link": "https://www.torrentleech.org/",
    },
    "Torznab": {
        "name": "Torznab",
        "description": "Any Torznab feed: a Prowlarr indexer, a Jackett indexer or a tracker's own Torznab API.",
        "info_link": "https://torznab.github.io/spec-1.3-draft/",
    },
}


# -- models ----------------------------------------------------------------------------------------


class IndexerIn(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    implementation: Implementation
    enable: bool = True
    enable_rss: bool = True
    enable_automatic_search: bool = True
    enable_interactive_search: bool = True
    priority: int = Field(25, ge=1, le=50)
    settings: dict[str, Any] = Field(default_factory=dict)
    tags: list[int] = Field(default_factory=list)


class IndexerTestIn(IndexerIn):
    id: int | None = None


class IndexerStatusOut(BaseModel):
    indexer_id: int
    initial_failure: datetime | None
    most_recent_failure: datetime | None
    escalation_level: int
    disabled_till: datetime | None
    last_failure_message: str | None


class IndexerOut(BaseModel):
    id: int
    name: str
    implementation: str
    enable: bool
    enable_rss: bool
    enable_automatic_search: bool
    enable_interactive_search: bool
    priority: int
    settings: dict[str, Any]
    tags: list[int]
    protocol: str
    supports_rss: bool
    supports_search: bool
    status: IndexerStatusOut | None
    created_at: datetime
    updated_at: datetime


class SchemaOut(BaseModel):
    implementation: str
    name: str
    description: str
    info_link: str
    supports_rss: bool
    supports_search: bool
    json_schema: dict[str, Any]
    defaults: dict[str, Any]
    privacy: str | None = None
    language: str | None = None


class DefinitionOut(BaseModel):
    file: str
    name: str
    description: str
    language: str
    privacy: str
    links: list[str]
    custom: bool


class TestFailure(BaseModel):
    field: str
    message: str
    is_warning: bool
    detail: str | None = None


class CategoryOption(BaseModel):
    value: int
    name: str
    hint: str
    parent_value: int | None = None


class CategoryTree(BaseModel):
    id: int
    name: str
    sub_categories: list[CategoryTree] = []


class CategoriesIn(BaseModel):
    id: int | None = None
    implementation: Implementation
    settings: dict[str, Any] = Field(default_factory=dict)
    media_type: Literal["movie", "tv"] = "movie"


# -- helpers ---------------------------------------------------------------------------------------


def _status_out(row: IndexerStatusRow | None) -> IndexerStatusOut | None:
    if row is None:
        return None
    return IndexerStatusOut(
        indexer_id=row.provider_id,
        initial_failure=row.initial_failure,
        most_recent_failure=row.most_recent_failure,
        escalation_level=row.escalation_level,
        disabled_till=row.disabled_till,
        last_failure_message=row.last_failure_message,
    )


def _indexer_out(row: IndexerRow, status_row: IndexerStatusRow | None) -> IndexerOut:
    cls = service.IMPLEMENTATIONS[row.implementation]
    try:
        settings = service.public_settings(service.decrypt_settings(row.implementation, row.settings))
    except ValueError:
        settings = {k: v for k, v in (row.settings or {}).items() if not str(v).startswith("enc:")}
    return IndexerOut(
        id=row.id,
        name=row.name,
        implementation=row.implementation,
        enable=row.enable,
        enable_rss=row.enable_rss,
        enable_automatic_search=row.enable_automatic_search,
        enable_interactive_search=row.enable_interactive_search,
        priority=row.priority,
        settings=settings,
        tags=list(row.tags or []),
        protocol=cls.protocol,
        supports_rss=cls.supports_rss,
        supports_search=cls.supports_search,
        status=_status_out(status_row),
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _validation_error(exc: ValidationError) -> HTTPException:
    errors = [{"field": ".".join(str(p) for p in e["loc"]), "message": e["msg"]} for e in exc.errors(include_url=False)]
    return HTTPException(422, errors)


def _check_unique_name(db: Session, name: str, indexer_id: int | None) -> None:
    clash = db.query(IndexerRow).filter(IndexerRow.name == name, IndexerRow.id != (indexer_id or 0)).first()
    if clash is not None:
        raise HTTPException(422, [{"field": "name", "message": "Should be unique"}])


def _definition_from(body: IndexerIn, indexer_id: int | None, stored: dict[str, Any] | None) -> IndexerDefinition:
    try:
        settings = service.merge_settings(body.implementation, stored, body.settings)
    except ValidationError as exc:
        raise _validation_error(exc) from exc
    except ValueError as exc:  # no or a broken Cardigann definition
        raise HTTPException(422, [{"field": "definition_file", "message": str(exc)}]) from exc
    return IndexerDefinition(
        id=indexer_id or 0,
        name=body.name,
        implementation=body.implementation,
        settings=settings,
        enable=body.enable,
        enable_rss=body.enable_rss,
        enable_automatic_search=body.enable_automatic_search,
        enable_interactive_search=body.enable_interactive_search,
        priority=body.priority,
        tags=tuple(body.tags),
    )


def _load_row(db: Session, indexer_id: int) -> IndexerRow:
    row = db.get(IndexerRow, indexer_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Indexer not found")
    return row


async def _stored_settings(indexer_id: int | None, implementation: str) -> dict[str, Any] | None:
    stored, stored_impl = await db_call(lambda db: _get_stored_in(db, indexer_id))
    return stored if stored_impl == implementation else None


def _get_stored_in(db: Session, indexer_id: int | None) -> tuple[dict[str, Any] | None, str | None]:
    if not indexer_id:
        return None, None
    row = db.get(IndexerRow, indexer_id)
    return (dict(row.settings), row.implementation) if row else (None, None)


def _raise_on_failures(failures: list[dict[str, Any]]) -> None:
    if any(not f["is_warning"] for f in failures):
        raise HTTPException(400, failures)


# -- schema and listing ------------------------------------------------------------------------------


def _defaults(model: type[BaseModel]) -> dict[str, Any]:
    return {name: "" if f.is_required() else f.get_default(call_default_factory=True) for name, f in model.model_fields.items()}


@router.get("/indexer/schema", response_model=list[SchemaOut])
def indexer_schema(_: Principal = Depends(require_admin)) -> list[SchemaOut]:
    """The built-in implementations; Cardigann definitions have their own schema each (below)."""
    out = []
    for key, cls in service.IMPLEMENTATIONS.items():
        if key not in IMPLEMENTATION_INFO:
            continue
        model = cls.settings_model
        out.append(
            SchemaOut(
                implementation=key,
                supports_rss=cls.supports_rss,
                supports_search=cls.supports_search,
                json_schema=model.model_json_schema(),
                defaults=_defaults(model),
                **IMPLEMENTATION_INFO[key],
            )
        )
    return out


# -- Cardigann definitions (Prowlarr's indexer list) -----------------------------------------------------------------------


@router.get("/indexer/definitions", response_model=list[DefinitionOut])
def list_definitions(_: Principal = Depends(require_admin)) -> list[DefinitionOut]:
    return [DefinitionOut(**{**d.__dict__, "links": list(d.links)}) for d in cardigann_store.all_definitions()]


@router.get("/indexer/definitions/{definition_file}/schema", response_model=SchemaOut)
def definition_schema(definition_file: str, _: Principal = Depends(require_admin)) -> SchemaOut:
    try:
        model = cardigann_settings.settings_model(definition_file)
    except ValueError as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, str(exc)) from exc
    definition = model.definition
    assert definition is not None
    return SchemaOut(
        implementation="Cardigann",
        name=definition.name,
        description=definition.description or "",
        info_link=definition.links[0] if definition.links else "",
        supports_rss=True,
        supports_search=True,
        json_schema=cardigann_settings.json_schema(model),
        defaults={**_defaults(model), "definition_file": definition_file},
        privacy=definition.privacy,
        language=definition.language,
    )


@router.post("/indexer/definitions/update")
async def update_definitions(_: Principal = Depends(require_admin)) -> dict[str, int]:
    """IndexerDefinitionUpdateCommand: download Prowlarr's definition package now."""
    try:
        count = await cardigann_store.update_definitions()
    except Exception as exc:  # noqa: BLE001 - a network failure is the user's to see
        raise HTTPException(502, f"Couldn't download the indexer definitions: {exc}") from exc
    return {"count": count}


@router.post("/indexer/captcha")
async def indexer_captcha(body: IndexerTestIn = Body(...), _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """Cardigann.RequestAction("checkCaptcha"): load the login page and its captcha image for the user to solve."""
    if body.implementation != "Cardigann":
        raise HTTPException(400, "Only Cardigann indexers use captchas")
    stored = await _stored_settings(body.id, body.implementation)
    definition = _definition_from(body, body.id, stored)
    try:
        indexer = service.build(definition)
        captcha = await indexer.get_configuration_for_setup(False)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"Couldn't load the login page: {exc}") from exc
    return {"captcha": captcha}


@router.get("/indexer", response_model=list[IndexerOut])
def list_indexers(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[IndexerOut]:
    statuses = {s.provider_id: s for s in indexer_status.all_statuses(db)}
    rows = db.query(IndexerRow).order_by(IndexerRow.priority, IndexerRow.name).all()
    return [_indexer_out(r, statuses.get(r.id)) for r in rows]


@router.get("/indexer/{indexer_id}", response_model=IndexerOut)
def get_indexer(indexer_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> IndexerOut:
    row = _load_row(db, indexer_id)
    return _indexer_out(row, db.query(IndexerStatusRow).filter_by(provider_id=row.id).one_or_none())


# -- create / update / delete ----------------------------------------------------------------------


@router.post("/indexer", response_model=IndexerOut, status_code=201)
async def create_indexer(body: IndexerIn = Body(...), force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> IndexerOut:
    await db_call(lambda db: _check_unique_name(db, body.name, None))
    definition = _definition_from(body, None, None)
    if not force_save:
        _raise_on_failures(await service.test_definition(definition))

    def save(db: Session) -> IndexerOut:
        _check_unique_name(db, body.name, None)
        row = IndexerRow(
            name=body.name,
            implementation=body.implementation,
            enable=body.enable,
            enable_rss=body.enable_rss,
            enable_automatic_search=body.enable_automatic_search,
            enable_interactive_search=body.enable_interactive_search,
            priority=body.priority,
            settings=service.encrypt_settings(definition.settings),
            tags=list(body.tags),
        )
        db.add(row)
        db.flush()
        return _indexer_out(row, None)

    out = await db_call(save)
    broker.publish("indexer.updated", {"id": out.id}, audience="admin")
    await announce.reload()
    return out


@router.put("/indexer/{indexer_id}", response_model=IndexerOut)
async def update_indexer(indexer_id: int, body: IndexerIn = Body(...), force_save: bool = Query(False), _: Principal = Depends(require_admin)) -> IndexerOut:
    stored = await _stored_settings(indexer_id, body.implementation)
    exists = await db_call(lambda db: db.get(IndexerRow, indexer_id) is not None)
    if not exists:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Indexer not found")
    await db_call(lambda db: _check_unique_name(db, body.name, indexer_id))
    definition = _definition_from(body, indexer_id, stored)
    if not force_save and body.enable:
        _raise_on_failures(await service.test_definition(definition))

    def save(db: Session) -> IndexerOut:
        row = _load_row(db, indexer_id)
        new_settings = service.encrypt_settings(definition.settings)
        login_changed = row.implementation != body.implementation or any(
            service.decrypt_settings(row.implementation, row.settings).model_dump().get(k) != definition.settings.model_dump().get(k)
            for k in ("base_url", "username", "password", "alt2fatoken", "api_key", "use_vpn_proxy", "cookie", "definition_file")
        )
        row.name = body.name
        row.implementation = body.implementation
        row.enable = body.enable
        row.enable_rss = body.enable_rss
        row.enable_automatic_search = body.enable_automatic_search
        row.enable_interactive_search = body.enable_interactive_search
        row.priority = body.priority
        row.settings = new_settings
        row.tags = list(body.tags)
        if login_changed:
            indexer_status.update_cookies(db, indexer_id, None, None)
        db.flush()
        return _indexer_out(row, db.query(IndexerStatusRow).filter_by(provider_id=row.id).one_or_none())

    out = await db_call(save)
    service.clear_caches()
    broker.publish("indexer.updated", {"id": out.id}, audience="admin")
    await announce.reload()
    return out


@router.get("/indexer/{indexer_id}/announce")
def announce_status(indexer_id: int, _: Principal = Depends(require_admin)) -> dict[str, Any]:
    """The IRC announce connection: off, connecting, connected, joined (reading the channel) or error."""
    return announce.status(indexer_id) or {"state": "off", "error": None, "since": None, "announces": 0, "grabbed": 0, "last_announce": None}


@router.delete("/indexer/{indexer_id}", status_code=204)
def delete_indexer(indexer_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> Response:
    row = _load_row(db, indexer_id)
    db.query(IndexerStatusRow).filter_by(provider_id=row.id).delete()
    db.delete(row)
    db.flush()
    service.clear_caches()
    broker.publish("indexer.deleted", {"id": indexer_id}, audience="admin")
    announce.reload_soon()
    return Response(status_code=204)


# -- test ----------------------------------------------------------------------------------------------


@router.post("/indexer/test", response_model=list[TestFailure])
async def test_indexer(body: IndexerTestIn = Body(...), _: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    stored = await _stored_settings(body.id, body.implementation)
    definition = _definition_from(body, body.id, stored)
    failures = await service.test_definition(definition)
    _raise_on_failures(failures)
    return failures


@router.post("/indexer/testall")
async def test_all_indexers(_: Principal = Depends(require_admin)) -> list[dict[str, Any]]:
    definitions = await db_call(lambda db: [service.to_definition(r) for r in db.query(IndexerRow).all() if service.is_available(r)])
    results = []
    for definition in definitions:
        failures = await service.test_definition(definition)
        results.append({"id": definition.id, "name": definition.name, "is_valid": not any(not f["is_warning"] for f in failures), "failures": failures})
    return results


# -- categories ----------------------------------------------------------------------------------------

# NewznabCategoryFieldOptionsConverter: (ignored ids, sorted-last ids, fallback tree) per media type
_CATEGORY_OPTIONS = {
    "movie": (
        {1000, 3000, 4000, 6000, 7000},
        {0, 5000},
        NewznabCategory(2000, "Movies", subcategories=[NewznabCategory(i, n) for i, n in ((2010, "Foreign"), (2020, "Other"), (2030, "SD"), (2040, "HD"), (2045, "UHD"), (2050, "BluRay"), (2060, "3D"))]),
    ),
    "tv": (
        {1000, 3000, 4000, 6000, 7000},
        {0, 2000},
        NewznabCategory(
            5000,
            "TV",
            subcategories=[
                NewznabCategory(i, n)
                for i, n in ((5070, "Anime"), (5080, "Documentary"), (5020, "Foreign"), (5040, "HD"), (5045, "UHD"), (5050, "Other"), (5030, "SD"), (5060, "Sport"), (5010, "WEB-DL"))
            ],
        ),
    ),
}


def category_options(categories: list[NewznabCategory] | None, media_type: str) -> list[CategoryOption]:
    ignore, unimportant, fallback = _CATEGORY_OPTIONS[media_type]
    if categories is None:
        categories = [fallback]
    result = []
    for cat in sorted((c for c in categories if c.id not in ignore), key=lambda c: (c.id in unimportant, c.id)):
        result.append(CategoryOption(value=cat.id, name=cat.name, hint=f"({cat.id})"))
        for sub in sorted(cat.subcategories, key=lambda c: c.id):
            result.append(CategoryOption(value=sub.id, name=sub.name, hint=f"({sub.id})", parent_value=cat.id))
    return result


@router.post("/indexer/categories", response_model=list[CategoryOption])
async def indexer_categories(body: CategoriesIn = Body(...), _: Principal = Depends(require_admin)) -> list[CategoryOption]:
    """Radarr RequestAction("newznabCategories"): the indexer's own categories, or Newznab defaults."""
    stored = await _stored_settings(body.id, body.implementation)
    categories: list[NewznabCategory] | None = None
    try:
        settings = service.merge_settings(body.implementation, stored, body.settings)
        indexer = service.build(IndexerDefinition(body.id or 0, "", body.implementation, settings))
        categories = (await indexer.get_capabilities()).categories
    except Exception:  # noqa: BLE001 - use default categories
        categories = None
    return category_options(categories, body.media_type)


@router.get("/indexer/categories/standard", response_model=list[CategoryTree])
def standard_categories(_: Principal = Depends(require_admin)) -> list[CategoryTree]:
    def tree(c: Any) -> CategoryTree:
        return CategoryTree(id=c.id, name=c.name, sub_categories=[tree(s) for s in c.sub_categories])

    return [tree(c) for c in std.PARENT_CATS if c.id != 0]


# -- status --------------------------------------------------------------------------------------------


@router.get("/indexerstatus", response_model=list[IndexerStatusOut])
def list_indexer_status(db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> list[IndexerStatusOut]:
    return [s for s in (_status_out(r) for r in indexer_status.all_statuses(db)) if s is not None]


# -- interactive search ------------------------------------------------------------------------------


def release_out(release: ReleaseInfo, requested_type: str, evaluation: dict[str, Any] | None) -> dict[str, Any]:
    described = describe_release(release, requested_type)
    data = release.to_dict()
    for secret_bearing in ("download_url", "magnet_url"):  # may carry passkeys or API keys
        data.pop(secret_bearing, None)
    data.update(
        described,
        freeleech=release.download_volume_factor == 0.0,
        category_names=[std.get_cat_desc(c) for c in release.categories if c < 100000],
        download_allowed=bool(release.download_url or release.magnet_url),
        # Decision engine (phase 7): custom formats, score, rejections and the comparer's rank (1 = best).
        custom_formats=evaluation["custom_formats"] if evaluation else [],
        custom_format_score=evaluation["custom_format_score"] if evaluation else 0,
        rejections=evaluation["rejections"] if evaluation else [],
        temporarily_rejected=evaluation["temporarily_rejected"] if evaluation else False,
        release_weight=evaluation["release_weight"] if evaluation else 0,
        profile_id=evaluation["profile_id"] if evaluation else None,
    )
    return data


@router.get("/search")
async def search(
    type: Literal["search", "movie", "tv"] = Query("search"),  # noqa: A002
    query: str | None = Query(None, max_length=500),
    year: int | None = Query(None, ge=1800, le=2200),
    imdb_id: str | None = Query(None, max_length=12),
    tmdb_id: int | None = Query(None, ge=1),
    tvdb_id: int | None = Query(None, ge=1),
    season: int | None = Query(None, ge=0, le=3000),
    episode: int | None = Query(None, ge=0, le=10000),
    air_date: date | None = Query(None),
    categories: list[int] = Query(default_factory=list),
    indexer_ids: list[int] = Query(default_factory=list),
    profile_id: int | None = Query(None, ge=1, description="Quality profile to evaluate releases against (default: the first one per media type)"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """Interactive search across indexers.

    type=search sends one Torznab query as Prowlarr's search page does; type=movie and type=tv build
    the request chain Radarr/Sonarr would (IMDb ID first, then title + year; episode/season/daily).
    Every release is evaluated by the decision engine against a quality profile and the evaluation is stored.
    """
    query = (query or "").strip() or None
    if imdb_id:
        normalized = movie_parser.normalize_imdb_id(imdb_id)
        if normalized is None:
            raise HTTPException(422, [{"field": "imdb_id", "message": "Not a valid IMDb ID"}])
        imdb_id = normalized

    definitions, timezone = await db_call(lambda db: service.load_definitions(db, "interactive"))
    if indexer_ids:
        definitions = [d for d in definitions if d.id in indexer_ids]
    if not definitions:
        return {"releases": [], "indexers": [], "message": "No indexers are available for interactive search"}

    cache_key: Any = {"type": type, "query": query, "year": year, "imdb": imdb_id, "tmdb": tmdb_id, "tvdb": tvdb_id, "season": season, "episode": episode, "air_date": str(air_date), "cats": sorted(categories)}

    if type == "movie":
        if not (query or imdb_id or tmdb_id):
            raise HTTPException(422, [{"field": "query", "message": "Enter a title, IMDb ID or TMDB ID"}])
        criteria = MovieSearchCriteria(MovieInfo(title=query or "", year=year or 0, imdb_id=imdb_id, tmdb_id=tmdb_id or 0), scene_titles=[query] if query else [], interactive_search=True)

        async def action(indexer: Any) -> list[ReleaseInfo]:
            return await indexer.fetch_movie(criteria)

    elif type == "tv" and (air_date or season is not None):
        if not (query or tvdb_id or imdb_id):
            raise HTTPException(422, [{"field": "query", "message": "Enter a series title, TVDB ID or IMDb ID"}])
        series = SeriesInfo(title=query or "", tvdb_id=tvdb_id or 0, imdb_id=imdb_id)
        scene_titles = [query] if query else []
        tv_criteria: Any
        if air_date:
            tv_criteria = DailyEpisodeSearchCriteria(series, scene_titles, air_date=air_date, interactive_search=True)
        elif episode is not None:
            tv_criteria = SingleEpisodeSearchCriteria(series, scene_titles, season_number=season or 0, episode_number=episode, interactive_search=True)
        else:
            tv_criteria = SeasonSearchCriteria(series, scene_titles, season_number=season or 0, interactive_search=True)

        async def action(indexer: Any) -> list[ReleaseInfo]:
            return await indexer.fetch_episode(tv_criteria)

    else:
        search_type = "tvsearch" if type == "tv" else "search"

        async def action(indexer: Any) -> list[ReleaseInfo]:
            return await indexer.fetch_manual(search_type=search_type, categories=categories, query=query, imdb_id=imdb_id[2:] if imdb_id else None, tvdb_id=tvdb_id)

    result = await service.dispatch(definitions, timezone, cache_key, action)
    releases = result.releases
    if categories and type != "search":
        wanted = set(categories)
        releases = [r for r in releases if not r.categories or wanted & set(r.categories) or any(c // 1000 * 1000 in wanted for c in r.categories)]
    evaluated = await db_call(lambda db: decisions.evaluate_search(db, releases, type, profile_id, tmdb_id, imdb_id))
    return {
        "releases": [release_out(r, type, evaluated["evaluations"].get(r.guid)) for r in releases],
        "indexers": [o.__dict__ for o in result.indexers],
        "profiles": evaluated["profiles"],
    }


@router.get("/release/download")
async def download_release(guid: str = Query(..., max_length=4000), _: Principal = Depends(require_admin)) -> Response:
    """Fetch a release's .torrent through its indexer (with the indexer's session). Only releases returned
    by a recent search can be downloaded, so this cannot be used to fetch arbitrary URLs."""
    release = service.find_release(guid)
    if release is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Release not found. Search again; results are kept for 30 minutes.")
    definition = await db_call(lambda db: (lambda row: service.to_definition(row) if row else None)(db.get(IndexerRow, release.indexer_id)))
    if definition is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Indexer no longer exists")
    timezone = await db_call(lambda db: service.load_definitions(db, None, False)[1])
    indexer = service.build(definition, timezone)
    link = release.download_url or release.magnet_url
    if not link:
        raise HTTPException(status.HTTP_409_CONFLICT, "Release has no download link")
    try:
        data = await indexer.download(link)
    except ReleaseUnavailableException as e:
        raise HTTPException(status.HTTP_410_GONE, "The release no longer exists on the indexer") from e
    except ReleaseDownloadException as e:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"Download failed: {e.__cause__ or e}") from e
    if data.startswith(b"magnet:"):
        return Response(content=data, media_type="text/plain")
    filename = "".join(c if c.isalnum() or c in " .-_[]()" else "_" for c in release.title)[:180] + ".torrent"
    return Response(content=data, media_type="application/x-bittorrent", headers={"Content-Disposition": f'attachment; filename="{filename}"'})

