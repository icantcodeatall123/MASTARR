"""Movie file and folder names.

Ported from Radarr src/NzbDrone.Core/Organizer/{FileNameBuilder,FileNameBuilderTokenEqualityComparer,NamingConfig}.cs:
the same token regex, handlers, case rules, cleanup and colon replacement.
The {MediaInfo ...} tokens are in organizer/mediainfo_tokens.py (empty until the file has been read).
TODO(ref): {Movie Title:xx} translations (MovieTranslationService isn't ported; the title is used).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

import regex

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.movie.models import Movie, MovieFile
from mastarr.organizer.mediainfo_tokens import add_media_info_tokens
from mastarr.parser.common import IGNORE_CASE, group_success, group_value, net_regex, remove_diacritics

TITLE_REGEX = net_regex(
    r"(?<tag>\{(?<prefix>[-{ ._\[(]*)(?:imdb(?:id)?-|edition-))?\{(?<prefix>[-{ ._\[(]*)(?<token>(?:[a-z0-9]+)(?:(?<separator>[- ._]+)(?:[a-z0-9]+))?)(?::(?<customFormat>[ ,a-z0-9|+-]+(?<![- ])))?(?<suffix>[-} ._)\]]*)\}",
    IGNORE_CASE,
)
FILE_NAME_CLEANUP_REGEX = net_regex(r"([- ._])(\1)+")
TRIM_SEPARATORS_REGEX = net_regex(r"[- ._]+$")
SCENIFY_REMOVE_CHARS = net_regex(
    r"""(?<=\s)(,|<|>|\/|\\|;|:|'|"|\||`|’|~|!|\?|@|$|%|^|\*|-|_|=){1}(?=\s)|('|`|’|:|\?|,)(?=(?:(?:s|m|t|ve|ll|d|re)\s)|\s|$)|(\(|\)|\[|\]|\{|\})""",
    IGNORE_CASE,
)
SCENIFY_REPLACE_CHARS = net_regex(r"[\/]", IGNORE_CASE)
TITLE_PREFIX_REGEX = net_regex(r"^(The|An|A) (.*?)((?: *\([^)]+\))*)$", IGNORE_CASE)
RESERVED_DEVICE_NAMES_REGEX = net_regex(r"^(?:aux|com[1-9]|con|lpt[1-9]|nul|prn)\.", IGNORE_CASE)
SIMPLE_TOKEN_REGEX = net_regex(r"\s|_|\W", IGNORE_CASE)

BAD_CHARACTERS = ("\\", "/", "<", ">", "?", "*", "|", '"')
GOOD_CHARACTERS = ("+", "+", "", "", "!", "-", "", "")

# Release Group's default when the format has no prefix or suffix around it (Radarr writes "Radarr").
DEFAULT_RELEASE_GROUP = "Mastarr"


class NamingFormatError(ValueError):
    """NamingFormatException."""


@dataclass
class NamingConfig:
    rename_movies: bool = False
    replace_illegal_characters: bool = True
    colon_replacement_format: str = "smart"  # delete | dash | spaceDash | spaceDashSpace | smart
    standard_movie_format: str = "{Movie Title} ({Release Year}) {Quality Full}"
    movie_folder_format: str = "{Movie Title} ({Release Year})"

    @classmethod
    def from_settings(cls, value: object) -> NamingConfig:
        return cls(**{k: getattr(value, k) for k in cls.__dataclass_fields__})


@dataclass
class TokenMatch:
    tag: str = ""
    prefix: str = ""
    separator: str = ""
    suffix: str = ""
    token: str = ""
    custom_format: str | None = None

    def default_value(self, default: str) -> str:
        return default if not self.prefix and not self.suffix else ""


Handler = Callable[[TokenMatch], str]


@dataclass
class TokenHandlers:
    """Dictionary<string, Func<TokenMatch, string>> with FileNameBuilderTokenEqualityComparer."""

    handlers: dict[str, Handler] = field(default_factory=dict)

    @staticmethod
    def simplify(token: str) -> str:
        return SIMPLE_TOKEN_REGEX.sub("", token).lower()

    def __setitem__(self, token: str, handler: Handler) -> None:
        self.handlers[self.simplify(token)] = handler

    def get(self, token: str) -> Handler:
        return self.handlers.get(self.simplify(token), lambda m: "")


# -- static helpers (public in Radarr) ----------------------------------------------------------------


def clean_title(title: str) -> str:
    title = title.replace("&", "and")
    title = SCENIFY_REPLACE_CHARS.sub(" ", title)
    title = SCENIFY_REMOVE_CHARS.sub("", title)
    return remove_diacritics(title)


def title_the(title: str | None) -> str:
    if not title or not title.strip():
        return ""
    return TITLE_PREFIX_REGEX.sub(r"\2, \1\3", title)


def clean_title_the(title: str | None) -> str:
    if not title or not title.strip():
        return ""
    match = TITLE_PREFIX_REGEX.match(title)
    if match:
        return f"{clean_title(match.group(2)).strip()}, {match.group(1)}{clean_title(match.group(3))}"
    return clean_title(title)


def title_first_character(title: str) -> str:
    if title[0].isalnum():
        return remove_diacritics(title[0].upper())[0]
    if len(title) > 1 and title[1].isalnum():
        return remove_diacritics(title[1].upper())[0]
    return "_"


def clean_folder_name(name: str) -> str:
    name = FILE_NAME_CLEANUP_REGEX.sub(lambda m: m.group(0)[0], name)
    return name.strip(" .")


def clean_file_name(name: str, config: NamingConfig | None = None) -> str:
    config = config or NamingConfig()
    result = name
    if config.replace_illegal_characters:
        if config.colon_replacement_format == "smart":
            result = result.replace(": ", " - ").replace(":", "-")
        else:
            replacement = {"dash": "-", "spaceDash": " -", "spaceDashSpace": " - "}.get(config.colon_replacement_format, "")
            result = result.replace(":", replacement)
    else:
        result = result.replace(":", "")
    for bad, good in zip(BAD_CHARACTERS, GOOD_CHARACTERS, strict=True):
        result = result.replace(bad, good if config.replace_illegal_characters else "")
    return result.lstrip(" .").rstrip(" ")


def _replace_reserved_device_names(value: str) -> str:
    return RESERVED_DEVICE_NAMES_REGEX.sub(lambda m: m.group(0).replace(".", "_"), value)


def _truncate(value: str | None, formatter: str | None) -> str:
    if not value or not value.strip():
        return ""
    try:
        max_length = int(formatter) if formatter is not None else 0
    except ValueError:
        max_length = 0
    if max_length == 0 or len(value) <= abs(max_length):
        return value
    if max_length < 0:
        kept = value[::-1][: abs(max_length) - 3].rstrip(" .")[::-1]
        return "{ellipsis}" + kept
    return value[: max_length - 3].rstrip(" .") + "{ellipsis}"


def _edition_token(edition: str) -> str:
    """GetEditionToken: title case, ordinals lower case, IMAX/3D/SDR/HDR/DV upper case."""
    # TextInfo.ToTitleCase: a letter after anything but a letter, digit or apostrophe starts a word
    value = regex.sub(r"(?:(?<=^)|(?<=[^\p{L}\p{N}']))(\p{L})", lambda m: m.group(1).upper(), edition.lower())
    value = regex.sub(r"((?:\b|_)\d{1,3}(?:st|th|rd|nd|mm)(?:\b|_))", lambda m: m.group(1).lower(), value, flags=regex.IGNORECASE)
    return regex.sub(r"((?:\b|_)(?:IMAX|3D|SDR|HDR|DV)(?:\b|_))", lambda m: m.group(1).upper(), value, flags=regex.IGNORECASE)


# -- the builder ------------------------------------------------------------------------------------------


class FileNameBuilder:
    def __init__(self, config: NamingConfig, quality_titles: dict[int, str] | None = None) -> None:
        self.config = config
        # QualityDefinitionService.Get(quality).Title: the (editable) definition titles
        self.quality_titles = quality_titles or {}

    def build_file_name(self, movie: Movie, movie_file: MovieFile, custom_formats: list[CustomFormat] | None = None) -> str:
        if not self.config.rename_movies:
            return self._original_title(movie_file, False)
        pattern = self.config.standard_movie_format
        if not pattern or not pattern.strip():
            raise NamingFormatError("Standard movie format cannot be empty")
        handlers = TokenHandlers()
        multiple_tokens = len(TITLE_REGEX.findall(pattern)) > 1
        self._add_movie_tokens(handlers, movie)
        self._add_release_date_tokens(handlers, movie.year)
        self._add_id_tokens(handlers, movie)
        self._add_quality_tokens(handlers, movie_file)
        self._add_movie_file_tokens(handlers, movie_file, multiple_tokens)
        self._add_edition_tags_tokens(handlers, movie_file)
        add_media_info_tokens(handlers, movie_file.media_info, movie_file.get_scene_or_file_name())
        self._add_custom_formats(handlers, custom_formats or [])
        components = []
        for split_pattern in (p for p in regex.split(r"[\\/]", pattern) if p):
            component = self._replace_tokens(split_pattern, handlers).strip()
            component = FILE_NAME_CLEANUP_REGEX.sub(lambda m: m.group(0)[0], component)
            component = TRIM_SEPARATORS_REGEX.sub("", component)
            component = component.replace("{ellipsis}", "...")
            component = _replace_reserved_device_names(component)
            if component.strip():
                components.append(component)
        return os.path.join(*components) if components else ""

    @staticmethod
    def build_file_path(movie: Movie, file_name: str, extension: str) -> str:
        if not extension or not extension.strip():
            raise ValueError("extension")
        return os.path.join(movie.path, file_name + extension)

    def get_movie_folder(self, movie: Movie) -> str:
        handlers = TokenHandlers()
        self._add_movie_tokens(handlers, movie)
        self._add_release_date_tokens(handlers, movie.year)
        self._add_id_tokens(handlers, movie)
        components = []
        for split_pattern in (p for p in regex.split(r"[\\/]", self.config.movie_folder_format) if p):
            component = self._replace_tokens(split_pattern, handlers)
            component = clean_folder_name(component)
            component = component.replace("{ellipsis}", "...")
            component = _replace_reserved_device_names(component)
            if component.strip():
                components.append(component)
        return os.path.join(*components) if components else ""

    # -- token handlers -----------------------------------------------------------------------------

    def _add_movie_tokens(self, handlers: TokenHandlers, movie: Movie) -> None:
        meta = movie.metadata
        handlers["{Movie Title}"] = lambda m: _truncate(movie.title, m.custom_format)
        handlers["{Movie CleanTitle}"] = lambda m: _truncate(clean_title(movie.title), m.custom_format)
        handlers["{Movie TitleThe}"] = lambda m: _truncate(title_the(movie.title), m.custom_format)
        handlers["{Movie CleanTitleThe}"] = lambda m: _truncate(clean_title_the(movie.title), m.custom_format)
        handlers["{Movie TitleFirstCharacter}"] = lambda m: title_first_character(title_the(movie.title))
        handlers["{Movie OriginalTitle}"] = lambda m: _truncate(meta.original_title, m.custom_format) or ""
        handlers["{Movie CleanOriginalTitle}"] = lambda m: _truncate(clean_title(meta.original_title or ""), m.custom_format)
        handlers["{Movie Certification}"] = lambda m: meta.certification or ""
        handlers["{Movie Collection}"] = lambda m: _truncate(meta.collection_title, m.custom_format) or ""
        handlers["{Movie CollectionThe}"] = lambda m: _truncate(title_the(meta.collection_title), m.custom_format) or ""
        handlers["{Movie CleanCollectionThe}"] = lambda m: _truncate(clean_title_the(meta.collection_title), m.custom_format) or ""

    @staticmethod
    def _add_release_date_tokens(handlers: TokenHandlers, year: int) -> None:
        handlers["{Release Year}"] = (lambda m: "") if year == 0 else (lambda m: str(year))

    @staticmethod
    def _add_id_tokens(handlers: TokenHandlers, movie: Movie) -> None:
        handlers["{ImdbId}"] = lambda m: movie.metadata.imdb_id or ""
        handlers["{TmdbId}"] = lambda m: str(movie.metadata.tmdb_id)

    def _add_quality_tokens(self, handlers: TokenHandlers, movie_file: MovieFile) -> None:
        quality = movie_file.quality if movie_file is not None else None
        if quality is None or quality.quality is None:
            for token in ("{Quality Full}", "{Quality Title}", "{Quality Proper}", "{Quality Real}"):
                handlers[token] = lambda m: ""
            return
        title = self.quality_titles.get(quality.quality.id, quality.quality.name)
        proper = "Proper" if quality.revision.version > 1 else ""
        real = "REAL" if quality.revision.real > 0 else ""
        handlers["{Quality Full}"] = lambda m: f"{title} {proper} {real}"
        handlers["{Quality Title}"] = lambda m: title
        handlers["{Quality Proper}"] = lambda m: proper
        handlers["{Quality Real}"] = lambda m: real

    def _add_movie_file_tokens(self, handlers: TokenHandlers, movie_file: MovieFile, multiple_tokens: bool) -> None:
        handlers["{Original Title}"] = lambda m: self._original_title(movie_file, multiple_tokens)
        handlers["{Original Filename}"] = lambda m: self._original_file_name(movie_file, multiple_tokens)
        handlers["{Release Group}"] = lambda m: (
            m.default_value(DEFAULT_RELEASE_GROUP)
            if not movie_file.release_group or not movie_file.release_group.strip()
            else _truncate(movie_file.release_group, m.custom_format)
        )

    @staticmethod
    def _add_edition_tags_tokens(handlers: TokenHandlers, movie_file: MovieFile) -> None:
        if movie_file.edition and movie_file.edition.strip():
            edition = movie_file.edition
            handlers["{Edition Tags}"] = lambda m: _truncate(_edition_token(edition), m.custom_format)

    @staticmethod
    def _add_custom_formats(handlers: TokenHandlers, custom_formats: list[CustomFormat]) -> None:
        def all_formats(m: TokenMatch) -> str:
            tokens = [f for f in custom_formats if f.include_when_renaming]
            if m.custom_format:
                if m.custom_format.startswith("-"):
                    names = m.custom_format[1:].split(",")
                    tokens = [f for f in tokens if f.name not in names]
                else:
                    names = m.custom_format.split(",")
                    tokens = [f for f in tokens if f.name in names]
            return " ".join(f.name for f in tokens)

        def one_format(m: TokenMatch) -> str:
            if not m.custom_format or not m.custom_format.strip():
                return ""
            match = next((f for f in custom_formats if f.include_when_renaming and f.name == m.custom_format), None)
            return match.name if match else ""

        handlers["{Custom Formats}"] = all_formats
        handlers["{Custom Format}"] = one_format

    # -- replacing --------------------------------------------------------------------------------

    def _replace_tokens(self, pattern: str, handlers: TokenHandlers) -> str:
        return TITLE_REGEX.sub(lambda match: self._replace_token(match, handlers), pattern)

    def _replace_token(self, match: regex.Match[str], handlers: TokenHandlers) -> str:
        token_match = TokenMatch(
            tag=group_value(match, "tag"),
            prefix=group_value(match, "prefix"),
            separator=group_value(match, "separator"),
            suffix=group_value(match, "suffix"),
            token=group_value(match, "token"),
            custom_format=group_value(match, "customFormat") if group_success(match, "customFormat") else None,
        )
        if not token_match.custom_format or not token_match.custom_format.strip():
            token_match.custom_format = None
        text = handlers.get(token_match.token)(token_match).strip()
        letters = [c for c in token_match.token if c.isalpha()]
        if all(c.islower() for c in letters):
            text = text.lower()
        elif all(c.isupper() for c in letters):
            text = text.upper()
        if token_match.separator and token_match.separator.strip():
            text = text.replace(" ", token_match.separator)
        text = clean_file_name(text, self.config)
        if text and text.strip():
            text = token_match.tag + token_match.prefix + text + token_match.suffix
        return text

    # -- original names ---------------------------------------------------------------------------

    def _original_title(self, movie_file: MovieFile, multiple_tokens: bool) -> str:
        if not movie_file.scene_name or not movie_file.scene_name.strip():
            return clean_file_name(self._original_file_name(movie_file, multiple_tokens))
        return clean_file_name(movie_file.scene_name)

    @staticmethod
    def _original_file_name(movie_file: MovieFile, multiple_tokens: bool) -> str:
        if multiple_tokens:
            return ""
        source = movie_file.relative_path if movie_file.relative_path and movie_file.relative_path.strip() else movie_file.path or ""
        return os.path.splitext(os.path.basename(source.replace("\\", "/")))[0]
