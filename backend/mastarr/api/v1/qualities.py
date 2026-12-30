"""Quality definitions, quality profiles and release title parsing (with custom formats)."""

from __future__ import annotations

import logging
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy.orm import Session

from mastarr import profiles, settings
from mastarr.api.v1.schemas import Message
from mastarr.auth.deps import Principal, require_admin
from mastarr.customformats import calculation
from mastarr.customformats import service as customformats
from mastarr.decisions import profile as decision_profiles
from mastarr.db import get_db
from mastarr.models import CustomFormatRow, QualityDefinitionRow, QualityProfileRow
from mastarr.parser.movie.languages import Language as MovieLanguage
from mastarr.parser.tv.languages import Language as TvLanguage
from mastarr.profiles import validation
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.realtime import broker

log = logging.getLogger(__name__)
router = APIRouter(tags=["qualities"])

MediaTypeParam = Literal["movie", "tv"]


class QualityOut(BaseModel):
    id: int
    name: str
    source: str
    resolution: int
    modifier: str


class QualityDefinitionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    media_type: str
    quality: QualityOut
    title: str
    group_name: str | None
    weight: int
    min_size: float | None
    max_size: float | None
    preferred_size: float | None


class QualityDefinitionUpdate(BaseModel):
    id: int
    title: str = Field(min_length=1, max_length=64)
    min_size: float | None = None
    preferred_size: float | None = None
    max_size: float | None = None

    @model_validator(mode="after")
    def _ordered(self) -> QualityDefinitionUpdate:
        # Radarr.Api.V3 QualityDefinitionResourceValidator: min <= preferred <= max (nulls fall back to the limits).
        lo, hi = 0, 2000  # widest limits; per-media limits are checked in the route
        if self.min_size is not None and not (lo <= self.min_size <= (self.preferred_size if self.preferred_size is not None else hi)):
            raise ValueError("Minimum size must be between 0 and the preferred size")
        if self.preferred_size is not None and not (
            (self.min_size if self.min_size is not None else lo) <= self.preferred_size <= (self.max_size if self.max_size is not None else hi)
        ):
            raise ValueError("Preferred size must be between the minimum and maximum sizes")
        if self.max_size is not None and not ((self.preferred_size if self.preferred_size is not None else lo) <= self.max_size <= hi):
            raise ValueError("Maximum size must be at least the preferred size")
        return self


def _quality_out(media_type: str, quality_id: int) -> QualityOut:
    quality = profiles.QUALITY_MODULES[media_type].Quality.find_by_id(quality_id)
    modifier = getattr(quality, "modifier", None)
    return QualityOut(
        id=quality.id,
        name=quality.name,
        source=quality.source.name.lower(),
        resolution=quality.resolution,
        modifier=modifier.name.lower() if modifier is not None else "none",
    )


def _definition_out(row: QualityDefinitionRow) -> QualityDefinitionOut:
    return QualityDefinitionOut(
        id=row.id,
        media_type=row.media_type,
        quality=_quality_out(row.media_type, row.quality_id),
        title=row.title,
        group_name=row.group_name,
        weight=row.weight,
        min_size=row.min_size,
        max_size=row.max_size,
        preferred_size=row.preferred_size,
    )


class DefinitionLimits(BaseModel):
    min: int
    max: int


@router.get("/qualitydefinition/limits", response_model=DefinitionLimits)
def definition_limits(media_type: MediaTypeParam = Query(...), _: Principal = Depends(require_admin)) -> DefinitionLimits:
    lo, hi = profiles.size_limits(media_type)
    return DefinitionLimits(min=lo, max=hi)


@router.get("/qualitydefinition", response_model=list[QualityDefinitionOut])
def list_definitions(
    media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> list[QualityDefinitionOut]:
    rows = (
        db.query(QualityDefinitionRow)
        .filter_by(media_type=media_type)
        .order_by(QualityDefinitionRow.weight, QualityDefinitionRow.id)
        .all()
    )
    return [_definition_out(r) for r in rows]


@router.put("/qualitydefinition", response_model=list[QualityDefinitionOut])
def update_definitions(
    body: list[QualityDefinitionUpdate],
    media_type: MediaTypeParam = Query(...),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> list[QualityDefinitionOut]:
    lo, hi = profiles.size_limits(media_type)
    rows = {r.id: r for r in db.query(QualityDefinitionRow).filter_by(media_type=media_type)}
    for update in body:
        row = rows.get(update.id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Quality definition {update.id} not found")
        for value in (update.min_size, update.preferred_size, update.max_size):
            if value is not None and not lo <= value <= hi:
                raise HTTPException(422, f"{update.title}: sizes must be between {lo} and {hi}")
        row.title = update.title
        row.min_size = update.min_size
        row.preferred_size = update.preferred_size
        row.max_size = update.max_size
    db.flush()
    broker.publish("qualitydefinition.updated", {"media_type": media_type}, audience="admin")
    return list_definitions(media_type, db)


@router.post("/qualitydefinition/reset", response_model=Message)
def reset_definitions(
    media_type: MediaTypeParam = Query(...),
    reset_titles: bool = Query(False),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> Message:
    profiles.reset_quality_definitions(db, media_type, reset_titles)
    broker.publish("qualitydefinition.updated", {"media_type": media_type}, audience="admin")
    return Message(message="Quality definitions reset to defaults")


class ProfileItemOut(BaseModel):
    """QualityProfileQualityItemResource: a single quality has no name (use quality.name); a group has a name and id."""

    id: int | None = None
    name: str | None = None
    quality: QualityOut | None = None
    allowed: bool
    items: list[ProfileItemOut] = []


class FormatItemOut(BaseModel):
    format_id: int
    name: str
    score: int


class QualityProfileOut(BaseModel):
    id: int
    media_type: str
    name: str
    upgrade_allowed: bool
    cutoff: int
    cutoff_name: str
    items: list[ProfileItemOut]
    min_format_score: int
    cutoff_format_score: int
    min_upgrade_format_score: int
    format_items: list[FormatItemOut]
    language: int | None
    max_file_size: float | None = None


class QualityRef(BaseModel):
    id: int


class ProfileItemIn(BaseModel):
    """QualityProfileQualityItemResource: a quality, or a group (id from 1000 and a name) of qualities."""

    id: int | None = None
    name: str | None = Field(None, max_length=128)
    quality: QualityRef | None = None
    allowed: bool = False
    items: list[ProfileItemIn] = []


class FormatItemIn(BaseModel):
    format_id: int
    score: int = Field(0, ge=-1_000_000, le=1_000_000)


class QualityProfileIn(BaseModel):
    """QualityProfileResource. Items run from the lowest quality to the highest, like Radarr's."""

    name: str = Field(max_length=128)
    upgrade_allowed: bool = False
    cutoff: int
    items: list[ProfileItemIn]
    min_format_score: int = Field(0, ge=-1_000_000, le=1_000_000)
    cutoff_format_score: int = Field(0, ge=-1_000_000, le=1_000_000)
    min_upgrade_format_score: int = Field(1, le=1_000_000)
    format_items: list[FormatItemIn] = []
    language: int | None = None
    # Mastarr: the largest release it grabs, GiB (per episode for series); 0 or None = no limit
    max_file_size: float | None = Field(None, ge=0, le=100_000)


_PROFILE_COLUMNS = (
    "id", "media_type", "name", "upgrade_allowed", "cutoff", "items", "min_format_score", "cutoff_format_score",
    "min_upgrade_format_score", "format_items", "language", "max_file_size",
)  # fmt: skip


def _item_out(media_type: str, item: dict[str, Any]) -> ProfileItemOut:
    if item.get("quality_id") is not None:
        quality = _quality_out(media_type, item["quality_id"])
        return ProfileItemOut(quality=quality, allowed=item["allowed"])
    return ProfileItemOut(
        id=item.get("id"),
        name=item.get("name") or "",
        allowed=item["allowed"],
        items=[_item_out(media_type, child) for child in item.get("items") or []],
    )


def _format_names(db: Session, media_type: str) -> dict[int, str]:
    return dict(db.query(CustomFormatRow.id, CustomFormatRow.name).filter_by(media_type=media_type).all())


def _profile_out(row: QualityProfileRow | dict[str, Any], format_names: dict[int, str]) -> QualityProfileOut:
    data = row if isinstance(row, dict) else {c: getattr(row, c) for c in _PROFILE_COLUMNS}
    media_type = data["media_type"]
    items = [_item_out(media_type, i) for i in data["items"]]
    cutoff = data["cutoff"]
    cutoff_name = next((i.quality.name if i.quality else i.name or "" for i in items if (i.quality and i.quality.id == cutoff) or (i.id == cutoff)), str(cutoff))
    return QualityProfileOut(
        id=data.get("id") or 0,
        media_type=media_type,
        name=data["name"],
        upgrade_allowed=data["upgrade_allowed"],
        cutoff=cutoff,
        cutoff_name=cutoff_name,
        items=items,
        min_format_score=data["min_format_score"],
        cutoff_format_score=data["cutoff_format_score"],
        min_upgrade_format_score=data["min_upgrade_format_score"],
        format_items=[
            FormatItemOut(format_id=i["format_id"], name=format_names.get(i["format_id"], str(i["format_id"])), score=i["score"]) for i in data["format_items"]
        ],
        language=data["language"],
        max_file_size=data.get("max_file_size"),
    )


def _items_in(items: list[ProfileItemIn]) -> list[dict[str, Any]]:
    """The stored item tree. A group's qualities take the group's allowed flag, as Radarr's UI does."""
    stored: list[dict[str, Any]] = []
    for item in items:
        if item.quality is not None:
            stored.append({"quality_id": item.quality.id, "name": item.name, "allowed": item.allowed, "items": []})
            continue
        children = [{"quality_id": c.quality.id if c.quality else None, "allowed": item.allowed, "items": []} for c in item.items]
        stored.append({"id": item.id or 0, "name": (item.name or "").strip(), "allowed": item.allowed, "items": children})
    return stored


def _validated(db: Session, media_type: str, body: QualityProfileIn, profile_id: int | None) -> dict[str, Any]:
    data = body.model_dump(exclude={"items", "format_items"})
    data["name"] = body.name.strip()
    data["items"] = _items_in(body.items)
    data["format_items"] = [{"format_id": i.format_id, "score": i.score} for i in body.format_items]
    data["max_file_size"] = body.max_file_size or None
    failures = validation.validate_profile(media_type, data, set(_format_names(db, media_type)))
    duplicate = (
        db.query(QualityProfileRow)
        .filter(QualityProfileRow.media_type == media_type, QualityProfileRow.name == data["name"], QualityProfileRow.id != (profile_id or 0))
        .first()
    )
    if data["name"] and duplicate is not None:
        failures.append({"field": "name", "message": "Must be unique."})
    if media_type == "movie":
        if data["language"] is None:
            data["language"] = MovieLanguage.Original.id
        elif data["language"] not in {lang.id for lang in MovieLanguage.All}:
            failures.append({"field": "language", "message": "Unknown language"})
    else:
        data["language"] = None
    if failures:
        raise HTTPException(422, failures)
    for item in data["items"]:
        if item.get("quality_id") is not None:
            del item["name"]  # QualityNameValidator has made sure it was empty
    return data


@router.get("/qualityprofile", response_model=list[QualityProfileOut])
def list_profiles(
    media_type: MediaTypeParam | None = Query(None), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> list[QualityProfileOut]:
    q = db.query(QualityProfileRow)
    if media_type:
        q = q.filter_by(media_type=media_type)
    names = {mt: _format_names(db, mt) for mt in ("movie", "tv")}
    return [_profile_out(r, names[r.media_type]) for r in q.order_by(QualityProfileRow.media_type, QualityProfileRow.id).all()]


@router.get("/qualityprofile/schema", response_model=QualityProfileOut)
def profile_schema(media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> QualityProfileOut:
    """QualityProfileSchemaController: GetDefaultProfile(string.Empty), every custom format at score 0."""
    names = _format_names(db, media_type)
    return _profile_out(profiles.build_default_profile(media_type, "", None, [], sorted(names)), names)


def _load_profile(db: Session, profile_id: int) -> QualityProfileRow:
    row = db.get(QualityProfileRow, profile_id)
    if row is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Quality profile not found")
    return row


@router.get("/qualityprofile/{profile_id}", response_model=QualityProfileOut)
def get_profile(profile_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> QualityProfileOut:
    row = _load_profile(db, profile_id)
    return _profile_out(row, _format_names(db, row.media_type))


def save_profile(db: Session, media_type: str, body: QualityProfileIn, row: QualityProfileRow | None = None) -> QualityProfileRow:
    """Create (row None) or update a profile after the controller's validation (HTTPException 422 on failure)."""
    data = _validated(db, media_type, body, row.id if row is not None else None)
    if row is None:
        row = QualityProfileRow(media_type=media_type, **data)
        db.add(row)
    else:
        for key, value in data.items():
            setattr(row, key, value)
    db.flush()
    broker.publish("qualityprofile.updated", {"id": row.id, "media_type": media_type}, audience="admin")
    return row


@router.post("/qualityprofile", response_model=QualityProfileOut, status_code=201)
def create_profile(
    body: QualityProfileIn, media_type: MediaTypeParam = Query(...), db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)
) -> QualityProfileOut:
    return _profile_out(save_profile(db, media_type, body), _format_names(db, media_type))


@router.put("/qualityprofile/{profile_id}", response_model=QualityProfileOut)
def update_profile(profile_id: int, body: QualityProfileIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> QualityProfileOut:
    row = _load_profile(db, profile_id)
    return _profile_out(save_profile(db, row.media_type, body, row), _format_names(db, row.media_type))


class ProfileCopyIn(BaseModel):
    media_type: MediaTypeParam
    name: str = Field(min_length=1, max_length=128)


@router.post("/qualityprofile/{profile_id}/copy", response_model=QualityProfileOut, status_code=201)
def copy_profile(profile_id: int, body: ProfileCopyIn, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> QualityProfileOut:
    """Mastarr: the profile for the other media type (Copy to TV / Copy to Movies), see profiles.copy_profile_values."""
    source = _load_profile(db, profile_id)
    name = body.name.strip()
    if source.media_type == body.media_type:
        raise HTTPException(422, [{"field": "media_type", "message": "Use Clone for a copy of the same kind."}])
    if db.query(QualityProfileRow).filter_by(media_type=body.media_type, name=name).first() is not None:
        kind = "TV" if body.media_type == "tv" else "Movies"
        raise HTTPException(422, [{"field": "name", "message": f"{kind} already has a profile called {name}."}])
    format_ids = sorted(_format_names(db, body.media_type))
    try:
        values = profiles.copy_profile_values(source.media_type, source.items, source.cutoff, source.upgrade_allowed, body.media_type, name, format_ids)
    except ValueError as e:
        raise HTTPException(422, [{"field": "media_type", "message": str(e)}]) from e
    row = QualityProfileRow(**values)
    db.add(row)
    db.flush()
    broker.publish("qualityprofile.updated", {"id": row.id, "media_type": row.media_type}, audience="admin")
    return _profile_out(row, _format_names(db, row.media_type))


class ProfileUsageOut(BaseModel):
    movies: int
    series: int
    requests: int  # requests not sent to the library yet, which carry the profile they'll be added with
    request_default: bool  # Settings > Requests adds requested titles with it
    collections: int = 0  # collections that add their movies with it (QualityProfileService.Delete checks them too)

    @property
    def in_use(self) -> bool:
        return bool(self.movies or self.series or self.requests or self.request_default or self.collections)


def _usage(db: Session, row: QualityProfileRow) -> ProfileUsageOut:
    from mastarr.models import MediaRequestRow, MovieCollectionRow, MovieRow, SeriesRow
    from mastarr.settings.sections import RequestSettings

    defaults = settings.get(db, RequestSettings)
    model = MovieRow if row.media_type == "movie" else SeriesRow
    return ProfileUsageOut(
        movies=db.query(MovieRow).filter_by(quality_profile_id=row.id).count() if model is MovieRow else 0,
        series=db.query(SeriesRow).filter_by(quality_profile_id=row.id).count() if model is SeriesRow else 0,
        requests=db.query(MediaRequestRow).filter_by(media_type=row.media_type, profile_id=row.id).count(),
        request_default=(defaults.movie_profile_id if row.media_type == "movie" else defaults.tv_profile_id) == row.id,
        collections=db.query(MovieCollectionRow).filter_by(quality_profile_id=row.id).count() if model is MovieRow else 0,
    )


@router.get("/qualityprofile/{profile_id}/usage", response_model=ProfileUsageOut)
def profile_usage(profile_id: int, db: Session = Depends(get_db, scope="function"), _: Principal = Depends(require_admin)) -> ProfileUsageOut:
    return _usage(db, _load_profile(db, profile_id))


@router.delete("/qualityprofile/{profile_id}", status_code=204)
def delete_profile(
    profile_id: int,
    replacement_id: int | None = Query(None, description="The profile everything that uses this one switches to first."),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> Response:
    """QualityProfileService.Delete refuses a profile in use (QualityProfileInUseException). Mastarr's addition: with
    `replacement_id`, the movies or series, collections, unsent requests and the Requests default using it switch to
    that profile first, then it's deleted."""
    from mastarr.models import MediaRequestRow, MovieCollectionRow, MovieRow, SeriesRow
    from mastarr.settings.sections import RequestSettings

    row = _load_profile(db, profile_id)
    media_type = row.media_type
    usage = _usage(db, row)
    if usage.in_use:
        if replacement_id is None:
            raise HTTPException(status.HTTP_400_BAD_REQUEST, f"QualityProfile [{row.name}] is in use. Choose a profile to switch to.")
        replacement = db.get(QualityProfileRow, replacement_id)
        if replacement is None or replacement.id == row.id or replacement.media_type != media_type:
            raise HTTPException(422, [{"field": "replacement_id", "message": "Choose another profile of the same kind."}])
        model = MovieRow if media_type == "movie" else SeriesRow
        db.query(model).filter_by(quality_profile_id=row.id).update({model.quality_profile_id: replacement.id}, synchronize_session=False)
        db.query(MediaRequestRow).filter_by(media_type=media_type, profile_id=row.id).update({MediaRequestRow.profile_id: replacement.id}, synchronize_session=False)
        if media_type == "movie":
            db.query(MovieCollectionRow).filter_by(quality_profile_id=row.id).update({MovieCollectionRow.quality_profile_id: replacement.id}, synchronize_session=False)
        if usage.request_default:
            defaults = settings.get(db, RequestSettings)
            setattr(defaults, "movie_profile_id" if media_type == "movie" else "tv_profile_id", replacement.id)
            settings.save(db, defaults)
        log.info("Switched %d movies, %d series and %d requests from quality profile %s to %s", usage.movies, usage.series, usage.requests, row.name, replacement.name)
    db.delete(row)
    db.flush()
    broker.publish("qualityprofile.deleted", {"id": profile_id, "media_type": media_type}, audience="admin")
    if usage.movies or usage.series:
        broker.publish("movie.updated" if media_type == "movie" else "series.updated", {"id": None}, audience="admin")
    return Response(status_code=204)


class LanguageOut(BaseModel):
    id: int
    name: str


@router.get("/language", response_model=list[LanguageOut])
def list_languages(media_type: MediaTypeParam = Query("movie"), _: Principal = Depends(require_admin)) -> list[LanguageOut]:
    """LanguageController.GetAll: Unknown, Any and Original first, then by name."""
    languages = MovieLanguage.All if media_type == "movie" else TvLanguage.All
    return [LanguageOut(id=lang.id, name=lang.name) for lang in sorted(languages, key=lambda lang: (lang.id > 0, lang.name))]


# -- /parse (Radarr/Sonarr ParseController) --------------------------------------------------------


def _jsonable(value: Any) -> Any:
    if hasattr(value, "to_dict"):
        return value.to_dict()
    if isinstance(value, list):
        return [_jsonable(v) for v in value]
    if hasattr(value, "id") and hasattr(value, "name"):
        return {"id": value.id, "name": value.name}
    if hasattr(value, "__dataclass_fields__"):
        return {k: _jsonable(getattr(value, k)) for k in value.__dataclass_fields__}
    if isinstance(value, Decimal):  # special absolute episode numbers (e.g. 12.5)
        return int(value) if value == value.to_integral_value() else float(value)
    return value


@router.get("/parse")
def parse_release(
    title: str = Query(..., min_length=1, max_length=1000),
    media_type: MediaTypeParam = Query("movie"),
    size: int = Query(0, ge=0, description="Release size in bytes, for Size conditions"),
    db: Session = Depends(get_db, scope="function"),
    _: Principal = Depends(require_admin),
) -> dict[str, Any]:
    """ParseController: the parse, plus the custom formats the title matches and each profile's score for them."""
    if media_type == "movie":
        parsed = movie_parser.parse_movie_title(title)
        info = _jsonable(parsed) if parsed else None
        if parsed:
            info["primary_movie_title"] = parsed.primary_movie_title
    else:
        parsed_tv = tv_parser.parse_title(title)
        info = _jsonable(parsed_tv) if parsed_tv else None
        if parsed_tv:
            info.update(
                is_daily=parsed_tv.is_daily,
                is_absolute_numbering=parsed_tv.is_absolute_numbering,
                is_possible_special_episode=parsed_tv.is_possible_special_episode,
                release_type=parsed_tv.release_type.name,
            )
    formats = customformats.load(db, media_type)
    parsed_any = calculation.movie_parse(title) if media_type == "movie" else calculation.tv_parse(title)
    source = calculation.movie_input(parsed_any, size) if media_type == "movie" else calculation.tv_input(parsed_any, size)
    matched = calculation.parse_custom_formats(source, formats)
    scores = [
        {"id": row.id, "name": row.name, "score": decision_profiles.from_row(row, formats).calculate_custom_format_score(matched)}
        for row in db.query(QualityProfileRow).filter_by(media_type=media_type).order_by(QualityProfileRow.id)
    ]
    return {
        "title": title,
        "media_type": media_type,
        "parsed": info,
        "custom_formats": [{"id": f.id, "name": f.name} for f in matched],
        "profile_scores": scores,
    }
