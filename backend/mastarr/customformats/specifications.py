"""Custom format conditions ("specifications").

Ported from Radarr src/NzbDrone.Core/CustomFormats/Specifications/*.cs (movies) and Sonarr's (TV): the same
implementation names, field names, orders, validators and matching rules, so TRaSH Guides JSON imports as is.
Radarr: Release Title, Edition, Language, Indexer Flag, Source, Resolution, Quality Modifier, Size, Release Group,
Year. Sonarr: Release Title, Language, Indexer Flag, Source, Resolution, Size, Release Group, Release Type.
Regexes are .NET patterns, compiled with mastarr.parser.common.net_regex (IgnoreCase, like RegexOptions.IgnoreCase).
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from enum import IntEnum, IntFlag
from typing import Any, ClassVar

import regex

from mastarr.indexers.release import MovieIndexerFlags, TvIndexerFlags
from mastarr.parser.common import IGNORE_CASE, net_regex
from mastarr.parser.movie import qualities as movie_q
from mastarr.parser.movie.languages import Language as MovieLanguage
from mastarr.parser.tv import qualities as tv_q
from mastarr.parser.tv.languages import Language as TvLanguage

GB = 1024 * 1024 * 1024


class Resolution(IntEnum):
    """Parser/QualityParser.cs Resolution (same values in Radarr and Sonarr)."""

    Unknown = 0
    R360p = 360
    R480p = 480
    R540p = 540
    R576p = 576
    R720p = 720
    R1080p = 1080
    R2160p = 2160


class ReleaseType(IntEnum):
    """Sonarr Parser/Model/ReleaseType.cs."""

    Unknown = 0
    SingleEpisode = 1
    MultiEpisode = 2
    SeasonPack = 3


_RELEASE_TYPE_LABELS = {1: "Single Episode", 2: "Multi-Episode", 3: "Season Pack"}


@dataclass
class CustomFormatInput:
    """CustomFormatInput, flattened over Radarr's ParsedMovieInfo/Movie and Sonarr's ParsedEpisodeInfo/Series.

    `release_title` is what Release Title matches: Radarr's SimpleReleaseTitle, Sonarr's ReleaseTitle.
    `has_parsed_info` / `original_language` stand in for `MovieInfo != null && Movie != null` and the title's
    original language (only known once the title is in the library).
    """

    release_title: str | None = None
    filename: str | None = None
    release_group: str | None = None
    edition: str | None = None
    quality: Any = None  # QualityModel
    year: int = 0
    title_year: int | None = None  # Movie.MovieMetadata.Year
    languages: list[Any] = field(default_factory=list)
    original_language: Any = None
    has_parsed_info: bool = True
    size: int = 0
    indexer_flags: int = 0
    release_type: int = ReleaseType.Unknown


@dataclass(frozen=True)
class FieldDef:
    name: str
    label: str
    type: str  # textbox | select | number | checkbox
    unit: str | None = None
    help_text: str | None = None
    select_options: tuple[tuple[int, str], ...] = ()

    def to_schema(self, value: Any) -> dict[str, Any]:
        data: dict[str, Any] = {"name": self.name, "label": self.label, "type": self.type, "value": value}
        if self.unit:
            data["unit"] = self.unit
        if self.help_text:
            data["helpText"] = self.help_text
        if self.select_options:
            data["selectOptions"] = [{"value": v, "name": n} for v, n in self.select_options]
        return data


class CustomFormatSpecification(ABC):
    """CustomFormatSpecificationBase."""

    implementation: ClassVar[str]
    implementation_name: ClassVar[str]
    order: ClassVar[int]
    info_link: ClassVar[str] = "https://wiki.servarr.com/radarr/settings#custom-formats-2"
    field_defs: ClassVar[tuple[FieldDef, ...]] = ()
    defaults: ClassVar[dict[str, Any]] = {}

    def __init__(self, name: str = "", negate: bool = False, required: bool = False, **fields: Any) -> None:
        self.name = name
        self.negate = negate
        self.required = required
        values = dict(self.defaults)
        values.update(fields)
        self.fields = values

    def __getattr__(self, item: str) -> Any:
        try:
            return self.__dict__["fields"][item]
        except KeyError as exc:
            raise AttributeError(item) from exc

    def is_satisfied_by(self, input: CustomFormatInput) -> bool:  # noqa: A002
        match = self._is_satisfied_without_negate(input)
        return not match if self.negate else match

    @abstractmethod
    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool: ...  # noqa: A002

    @abstractmethod
    def validate(self) -> list[str]: ...

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "implementation": self.implementation, "negate": self.negate, "required": self.required, "fields": dict(self.fields)}

    def to_schema(self) -> dict[str, Any]:
        """CustomFormatSpecificationSchema, as Radarr's GET /customformat/schema returns it."""
        return {
            "implementation": self.implementation,
            "implementationName": self.implementation_name,
            "infoLink": self.info_link,
            "name": self.name,
            "negate": self.negate,
            "required": self.required,
            "fields": [f.to_schema(self.fields.get(f.name)) for f in self.field_defs],
        }


# -- regex conditions (RegexSpecificationBase) ----------------------------------------------------------


class RegexSpecificationBase(CustomFormatSpecification):
    field_defs = (FieldDef("value", "Regular Expression", "textbox", help_text="Custom Format RegEx is case insensitive"),)
    defaults: ClassVar[dict[str, Any]] = {"value": ""}

    def __init__(self, name: str = "", negate: bool = False, required: bool = False, **fields: Any) -> None:
        super().__init__(name, negate, required, **fields)
        self._regex: regex.Pattern[str] | None = None
        self._error: str | None = None
        value = self.fields.get("value")
        if isinstance(value, str) and value.strip():
            try:
                self._regex = net_regex(value, IGNORE_CASE)
            except regex.error as e:
                self._error = f"Invalid Regex: {e}"

    def match_string(self, compared: str | None) -> bool:
        if compared is None or self._regex is None:
            return False
        return self._regex.search(compared) is not None

    def validate(self) -> list[str]:
        value = self.fields.get("value")
        if not isinstance(value, str) or not value.strip():
            return ["Regex Pattern must not be empty"]
        return [self._error] if self._error else []


class ReleaseTitleSpecification(RegexSpecificationBase):
    implementation = "ReleaseTitleSpecification"
    implementation_name = "Release Title"
    order = 1

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        return self.match_string(input.release_title) or self.match_string(input.filename)


class EditionSpecification(RegexSpecificationBase):
    implementation = "EditionSpecification"
    implementation_name = "Edition"
    order = 2

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        return self.match_string(input.edition)


class ReleaseGroupSpecification(RegexSpecificationBase):
    implementation = "ReleaseGroupSpecification"
    implementation_name = "Release Group"
    order = 9

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        return self.match_string(input.release_group)


# -- select conditions ----------------------------------------------------------------------------------


def _enum_options(
    enum: type[IntEnum] | type[IntFlag], labels: dict[int, str] | None = None, skip_zero: bool = False, obsolete: tuple[int, ...] = ()
) -> tuple[tuple[int, str], ...]:
    """SchemaBuilder.GetSelectOptions: enum names with '_' shown as spaces, [Obsolete] members left out."""
    return tuple(
        (int(m), (labels or {}).get(int(m), (m.name or "").replace("_", " "))) for m in enum if not (skip_zero and int(m) == 0) and int(m) not in obsolete
    )


def _valid_int(value: Any, allowed: set[int]) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value in allowed


class _SelectSpecification(CustomFormatSpecification):
    values_enum: ClassVar[type[IntEnum] | type[IntFlag]]
    message: ClassVar[str]
    defaults: ClassVar[dict[str, Any]] = {"value": 0}

    def validate(self) -> list[str]:
        value = self.fields.get("value")
        if not _valid_int(value, {int(m) for m in self.values_enum}):
            return [self.message.format(value)]
        return []


class _SourceSpecification(_SelectSpecification):
    implementation = "SourceSpecification"
    implementation_name = "Source"
    order = 5
    message = "Invalid source condition value: {}"

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        source = input.quality.quality.source if input.quality is not None else 0
        return int(source) == self.fields.get("value")


class MovieSourceSpecification(_SourceSpecification):
    values_enum = movie_q.QualitySource
    field_defs = (FieldDef("value", "Source", "select", select_options=_enum_options(movie_q.QualitySource)),)


class TvSourceSpecification(_SourceSpecification):
    info_link = "https://wiki.servarr.com/sonarr/settings#custom-formats-2"
    values_enum = tv_q.QualitySource
    field_defs = (FieldDef("value", "Source", "select", select_options=_enum_options(tv_q.QualitySource)),)


class ResolutionSpecification(_SelectSpecification):
    implementation = "ResolutionSpecification"
    implementation_name = "Resolution"
    order = 6
    values_enum = Resolution
    message = "Invalid resolution condition value: {}"
    field_defs = (FieldDef("value", "Resolution", "select", select_options=_enum_options(Resolution)),)

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        resolution = input.quality.quality.resolution if input.quality is not None else 0
        return int(resolution) == self.fields.get("value")


class QualityModifierSpecification(_SelectSpecification):
    implementation = "QualityModifierSpecification"
    implementation_name = "Quality Modifier"
    order = 7
    values_enum = movie_q.Modifier
    message = "Invalid quality modifier condition value: {}"
    field_defs = (FieldDef("value", "Quality Modifier", "select", select_options=_enum_options(movie_q.Modifier)),)

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        modifier = input.quality.quality.modifier if input.quality is not None else 0
        return int(modifier) == self.fields.get("value")


class ReleaseTypeSpecification(_SelectSpecification):
    implementation = "ReleaseTypeSpecification"
    implementation_name = "Release Type"
    order = 10
    info_link = "https://wiki.servarr.com/sonarr/settings#custom-formats-2"
    values_enum = ReleaseType
    message = "Invalid release type condition value: {}"
    field_defs = (FieldDef("value", "Release Type", "select", select_options=_enum_options(ReleaseType, _RELEASE_TYPE_LABELS)),)

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        return int(input.release_type) == self.fields.get("value")


class _IndexerFlagSpecification(CustomFormatSpecification):
    implementation = "IndexerFlagSpecification"
    implementation_name = "Indexer Flag"
    order = 4
    flags: ClassVar[type[IntFlag]]
    defaults: ClassVar[dict[str, Any]] = {"value": 0}

    def validate(self) -> list[str]:
        value = self.fields.get("value")
        errors = [] if value else ["'Value' must not be empty."]
        if not _valid_int(value, {int(m) for m in self.flags}):
            errors.append(f"Invalid indexer flag condition value: {value}")
        return errors

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        value = int(self.fields.get("value") or 0)
        return (int(input.indexer_flags) & value) == value


class MovieIndexerFlagSpecification(_IndexerFlagSpecification):
    flags = MovieIndexerFlags
    field_defs = (FieldDef("value", "Flag", "select", select_options=_enum_options(MovieIndexerFlags, obsolete=(MovieIndexerFlags.AHD_Internal,))),)


class TvIndexerFlagSpecification(_IndexerFlagSpecification):
    info_link = "https://wiki.servarr.com/sonarr/settings#custom-formats-2"
    flags = TvIndexerFlags
    field_defs = (FieldDef("value", "Flag", "select", select_options=_enum_options(TvIndexerFlags)),)


class _LanguageSpecification(CustomFormatSpecification):
    """LanguageSpecification: Original means the title's original language once the title is known."""

    implementation = "LanguageSpecification"
    implementation_name = "Language"
    order = 3
    language: ClassVar[Any]
    defaults: ClassVar[dict[str, Any]] = {"value": 0, "exceptLanguage": False}

    def validate(self) -> list[str]:
        value = self.fields.get("value")
        if not _valid_int(value, {lang.id for lang in self.language.All}):
            return [f"Invalid Language condition value: {value}"]
        return []

    def _compared_language(self, input: CustomFormatInput) -> Any:  # noqa: A002
        value = self.fields.get("value")
        unknown = self.language.find_by_id(0)
        if input.has_parsed_info and input.original_language is not None and value == self.language.Original.id and input.original_language != unknown:
            return input.original_language
        return self.language.find_by_id(int(value))

    def is_satisfied_by(self, input: CustomFormatInput) -> bool:  # noqa: A002
        if self.negate:
            return self._is_satisfied_with_negate(input)
        return self._is_satisfied_without_negate(input)

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        compared = self._compared_language(input)
        languages = input.languages or []
        if self.fields.get("exceptLanguage"):
            return any(lang != compared for lang in languages)
        return compared in languages

    def _is_satisfied_with_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        compared = self._compared_language(input)
        languages = input.languages or []
        if self.fields.get("exceptLanguage"):
            return not any(lang != compared for lang in languages)
        return compared not in languages


def _language_options(language: Any) -> tuple[tuple[int, str], ...]:
    return tuple((lang.id, lang.name) for lang in language.All)


class MovieLanguageSpecification(_LanguageSpecification):
    language = MovieLanguage
    field_defs = (
        FieldDef("value", "Language", "select", select_options=_language_options(MovieLanguage)),
        FieldDef("exceptLanguage", "Except Language", "checkbox", help_text="Matches if any language other than the selected language is present"),
    )


class TvLanguageSpecification(_LanguageSpecification):
    info_link = "https://wiki.servarr.com/sonarr/settings#custom-formats-2"
    language = TvLanguage
    field_defs = (
        FieldDef("value", "Language", "select", select_options=_language_options(TvLanguage)),
        FieldDef("exceptLanguage", "Except Language", "checkbox", help_text="Matches if any language other than the selected language is present"),
    )


# -- number conditions ----------------------------------------------------------------------------------


def _number(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def gigabytes(value: float) -> int:
    """NumberExtensions.Gigabytes."""
    return int(value * GB)


class SizeSpecification(CustomFormatSpecification):
    implementation = "SizeSpecification"
    implementation_name = "Size"
    order = 8
    defaults: ClassVar[dict[str, Any]] = {"min": 0, "max": 0}
    field_defs = (
        FieldDef("min", "Minimum Size", "number", unit="GB", help_text="Release must be greater than this size"),
        FieldDef("max", "Maximum Size", "number", unit="GB", help_text="Release must be less than or equal to this size"),
    )

    def validate(self) -> list[str]:
        low, high = _number(self.fields.get("min")), _number(self.fields.get("max"))
        errors = []
        if low is None or low < 0:
            errors.append("'Min' must be greater than or equal to '0'.")
        if high is None or low is None or high <= low:
            errors.append(f"'Max' must be greater than '{self.fields.get('min')}'.")
        return errors

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        return input.size > gigabytes(float(self.fields["min"])) and input.size <= gigabytes(float(self.fields["max"]))


class YearSpecification(CustomFormatSpecification):
    implementation = "YearSpecification"
    implementation_name = "Year"
    order = 10
    defaults: ClassVar[dict[str, Any]] = {"min": 0, "max": 0}
    field_defs = (FieldDef("min", "Minimum Year", "number"), FieldDef("max", "Maximum Year", "number"))

    def validate(self) -> list[str]:
        low, high = _number(self.fields.get("min")), _number(self.fields.get("max"))
        errors = []
        if not low or low <= 0:
            errors.append("'Min' must not be empty.")
        if not high or low is None or high < low:
            errors.append(f"'Max' must be greater than or equal to '{self.fields.get('min')}'.")
        return errors

    def _is_satisfied_without_negate(self, input: CustomFormatInput) -> bool:  # noqa: A002
        year = input.year if input.year and input.year > 0 else input.title_year
        return year is not None and self.fields["min"] <= year <= self.fields["max"]


# -- registries ------------------------------------------------------------------------------------------

MOVIE_SPECIFICATIONS: dict[str, type[CustomFormatSpecification]] = {
    cls.implementation: cls
    for cls in (
        ReleaseTitleSpecification,
        EditionSpecification,
        MovieLanguageSpecification,
        MovieIndexerFlagSpecification,
        MovieSourceSpecification,
        ResolutionSpecification,
        QualityModifierSpecification,
        SizeSpecification,
        ReleaseGroupSpecification,
        YearSpecification,
    )
}

TV_SPECIFICATIONS: dict[str, type[CustomFormatSpecification]] = {
    cls.implementation: cls
    for cls in (
        ReleaseTitleSpecification,
        TvLanguageSpecification,
        TvIndexerFlagSpecification,
        TvSourceSpecification,
        ResolutionSpecification,
        SizeSpecification,
        ReleaseGroupSpecification,
        ReleaseTypeSpecification,
    )
}

SPECIFICATIONS = {"movie": MOVIE_SPECIFICATIONS, "tv": TV_SPECIFICATIONS}


class UnknownConditionError(ValueError):
    pass


def build(media_type: str, data: dict[str, Any]) -> CustomFormatSpecification:
    """A condition from its stored/imported form ({"name", "implementation", "negate", "required", "fields"})."""
    implementation = data.get("implementation")
    cls = SPECIFICATIONS[media_type].get(str(implementation))
    if cls is None:
        raise UnknownConditionError(f"Unknown condition: {implementation}")
    fields = data.get("fields") or {}
    if isinstance(fields, list):  # the API resource form: [{"name": ..., "value": ...}]
        fields = {f.get("name"): f.get("value") for f in fields if isinstance(f, dict)}
    known = {f.name for f in cls.field_defs}
    unknown = [k for k in fields if k not in known]
    if unknown:
        raise UnknownConditionError(f"Unknown option '{unknown[0]}' for condition {cls.implementation_name}")
    return cls(name=str(data.get("name") or ""), negate=bool(data.get("negate")), required=bool(data.get("required")), **fields)


def schema(media_type: str) -> list[dict[str, Any]]:
    return [cls().to_schema() for cls in sorted(SPECIFICATIONS[media_type].values(), key=lambda c: c.order)]
