"""Which custom formats a release or file matches.

Ported from Radarr src/NzbDrone.Core/CustomFormats/{CustomFormatCalculationService,SpecificationMatchesGroup}.cs
(and Sonarr's): conditions are grouped by type; a format matches when, in every group, no required condition
failed and at least one condition matched. Results are ordered by name.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import groupby
from typing import Any

from mastarr.customformats.specifications import CustomFormatInput, CustomFormatSpecification, ReleaseType, build
from mastarr.models import CustomFormatRow
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie import quality_parser as movie_quality_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv import quality_parser as tv_quality_parser


@dataclass(eq=False)
class CustomFormat:
    id: int
    name: str
    specifications: list[CustomFormatSpecification] = field(default_factory=list)
    include_when_renaming: bool = False

    def __eq__(self, other: object) -> bool:
        # CustomFormat.Equals compares ids
        return isinstance(other, CustomFormat) and other.id == self.id

    def __hash__(self) -> int:
        return self.id

    def __str__(self) -> str:
        return self.name

    def __repr__(self) -> str:
        return f"CustomFormat({self.id}, {self.name!r})"


def from_row(row: CustomFormatRow) -> CustomFormat:
    return CustomFormat(row.id, row.name, [build(row.media_type, s) for s in row.specifications], row.include_when_renaming)


def did_match(matches: list[tuple[CustomFormatSpecification, bool]]) -> bool:
    """SpecificationMatchesGroup.DidMatch."""
    return not (any(spec.required and not ok for spec, ok in matches) or all(not ok for _, ok in matches))


def parse_custom_formats(input: CustomFormatInput, formats: list[CustomFormat]) -> list[CustomFormat]:  # noqa: A002
    matches = []
    for custom_format in formats:
        # GroupBy(t => t.GetType()) keeps first-appearance order; the order doesn't change the result.
        specs = sorted(custom_format.specifications, key=lambda s: type(s).__name__)
        groups = [[(s, s.is_satisfied_by(input)) for s in group] for _, group in groupby(specs, key=type)]
        if all(did_match(g) for g in groups):
            matches.append(custom_format)
    return sorted(matches, key=lambda f: f.name)


def concat(formats: list[CustomFormat]) -> str:
    """ConcatToString (", " separated names)."""
    return ", ".join(f.name for f in formats)


# -- inputs ----------------------------------------------------------------------------------------------


def movie_input(
    parsed: Any,
    size: int = 0,
    indexer_flags: int = 0,
    languages: list[Any] | None = None,
    filename: str | None = None,
    title_year: int | None = None,
    original_language: Any = None,
) -> CustomFormatInput:
    """Radarr: MovieInfo = ParsedMovieInfo (SimpleReleaseTitle for Release Title)."""
    return CustomFormatInput(
        release_title=parsed.simple_release_title if parsed else None,
        filename=filename,
        release_group=parsed.release_group if parsed else None,
        edition=parsed.edition if parsed else None,
        quality=parsed.quality if parsed else None,
        year=parsed.year if parsed else 0,
        title_year=title_year,
        languages=list(languages if languages is not None else (parsed.languages if parsed else [])),
        original_language=original_language,
        has_parsed_info=parsed is not None,
        size=size,
        indexer_flags=indexer_flags,
    )


def tv_input(
    parsed: Any,
    size: int = 0,
    indexer_flags: int = 0,
    languages: list[Any] | None = None,
    filename: str | None = None,
    original_language: Any = None,
) -> CustomFormatInput:
    """Sonarr: EpisodeInfo = ParsedEpisodeInfo (ReleaseTitle for Release Title), ReleaseType from the parse."""
    return CustomFormatInput(
        release_title=parsed.release_title if parsed else None,
        filename=filename,
        release_group=parsed.release_group if parsed else None,
        quality=parsed.quality if parsed else None,
        languages=list(languages if languages is not None else (parsed.languages if parsed else [])),
        original_language=original_language,
        has_parsed_info=parsed is not None,
        size=size,
        indexer_flags=indexer_flags,
        release_type=int(parsed.release_type) if parsed is not None else int(ReleaseType.Unknown),
    )


def movie_parse(title: str) -> Any:
    """ParseMovieTitle, falling back to quality and languages only (DownloadDecisionMaker does the same)."""
    parsed = movie_parser.parse_movie_title(title)
    if parsed is None:
        parsed = movie_parser.ParsedMovieInfo(
            release_title=title,
            simple_release_title=movie_parser.simplify_release_title(title),
            quality=movie_quality_parser.parse_quality(title),
            languages=movie_parser.language_parser.parse_languages(title),
        )
    return parsed


def tv_parse(title: str) -> Any:
    parsed = tv_parser.parse_title(title)
    if parsed is None:
        parsed = tv_parser.ParsedEpisodeInfo(release_title=title, quality=tv_quality_parser.parse_quality(title), languages=tv_parser.language_parser.parse_languages(title))
    return parsed
