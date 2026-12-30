"""Episode file, season folder and series folder names.

Ported from Sonarr src/NzbDrone.Core/Organizer/{FileNameBuilder,NamingConfig}.cs: series and episode tokens, the
season/episode numbering with the six multi-episode styles, episode titles (multi-part cleanup, length limits), air
dates, quality, ids, custom formats, and the escaped-brace handling of Sonarr's token regex. The shared pieces
(cleanup, colon replacement, title helpers) come from the movie port.
The {MediaInfo ...} tokens are in organizer/mediainfo_tokens.py (empty until the file has been read).
TODO(ref): anime absolute numbering tokens and {Release Hash}.
"""

from __future__ import annotations

import os
from dataclasses import dataclass

import regex

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.tv.models import Episode, EpisodeFile, Series
from mastarr.organizer.naming import (
    FILE_NAME_CLEANUP_REGEX,
    TRIM_SEPARATORS_REGEX,
    NamingConfig,
    NamingFormatError,
    TokenHandlers,
    TokenMatch,
    _replace_reserved_device_names,
    _truncate,
    clean_file_name,
    clean_folder_name,
    clean_title,
    clean_title_the,
    title_first_character,
    title_the,
)
from mastarr.parser.common import IGNORE_CASE, group_success, group_value, net_regex
from mastarr.organizer.mediainfo_tokens import add_media_info_tokens

TITLE_REGEX = net_regex(
    r"(?<escaped>\{\{|\}\})|\{(?<prefix>[- ._\[(]*)(?<token>(?:[a-z0-9]+)(?:(?<separator>[- ._]+)(?:[a-z0-9]+))?)(?::(?<customFormat>[ ,a-z0-9+-]+(?<![- ])))?(?<suffix>[- ._)\]]*)\}",
    IGNORE_CASE,
)
EPISODE_REGEX = net_regex(r"(?<episode>\{episode(?:\:0+)?})", IGNORE_CASE)
SEASON_REGEX = net_regex(r"(?<season>\{season(?:\:0+)?})", IGNORE_CASE)
SEASON_EPISODE_PATTERN_REGEX = net_regex(
    r"(?<separator>(?<=\})[- ._]+?)?(?<seasonEpisode>s?\{season(?:\:0+)?\}(?<episodeSeparator>[- ._]?[ex])(?<episode>\{episode(?:\:0+)?\}))(?<separator>[- ._]+?(?=\{))?", IGNORE_CASE
)
AIR_DATE_REGEX = net_regex(r"\{Air(\s|\W|_)Date\}", IGNORE_CASE)
MULTI_PART_CLEANUP_REGEX = net_regex(r"(?:\:?\s?(?:\(\d+\)|(Part|Pt\.?)\s?\d+))$", IGNORE_CASE)
YEAR_REGEX = net_regex(r"\(\d{4}\)$", IGNORE_CASE)
EPISODE_TITLE_TRIM = " .?"
MAX_FILE_NAME_LENGTH = 255



@dataclass
class TvNamingConfig(NamingConfig):
    rename_episodes: bool = False
    multi_episode_style: str = "prefixedRange"
    standard_episode_format: str = "{Series Title} - S{season:00}E{episode:00} - {Episode Title} {Quality Full}"
    daily_episode_format: str = "{Series Title} - {Air-Date} - {Episode Title} {Quality Full}"
    series_folder_format: str = "{Series Title}"
    season_folder_format: str = "Season {season}"
    specials_folder_format: str = "Specials"

    @classmethod
    def from_settings(cls, value: object) -> TvNamingConfig:
        return cls(**{k: getattr(value, k) for k in cls.__dataclass_fields__ if hasattr(value, k)})


def title_year(title: str, year: int) -> str:
    if year == 0 or YEAR_REGEX.search(title):
        return title
    return f"{title} ({year})"


def title_without_year(title: str) -> str:
    return YEAR_REGEX.sub("", title)


def clean_title_the_year(title: str, year: int) -> str:
    if year == 0:
        return clean_title_the(title)
    match = YEAR_REGEX.search(title)
    if match:
        return f"{clean_title_the(YEAR_REGEX.split(title)[0].strip())} {match.group(0)[1:5]}"
    return f"{clean_title_the(title)} {year}"


def _number(token: str, value: int) -> str:
    """ReplaceNumberToken: {season:00} pads with zeros like .NET's "00" format."""
    parts = token.strip("{}").split(":")
    return str(value).zfill(len(parts[1])) if len(parts) > 1 else str(value)


def _custom_number(value: int, formatter: str | None) -> str:
    return str(value).zfill(len(formatter)) if formatter and set(formatter) == {"0"} else str(value)


class EpisodeFileNameBuilder:
    def __init__(self, config: TvNamingConfig, quality_titles: dict[int, str] | None = None) -> None:
        self.config = config
        self.quality_titles = quality_titles or {}

    # -- folders --------------------------------------------------------------------------------------------------

    def get_series_folder(self, series: Series) -> str:
        handlers = TokenHandlers()
        self._series_tokens(handlers, series)
        self._id_tokens(handlers, series)
        name = self._replace(self.config.series_folder_format, handlers)
        return _replace_reserved_device_names(clean_folder_name(name)).replace("{ellipsis}", "...")

    def get_season_folder(self, series: Series, season_number: int) -> str:
        handlers = TokenHandlers()
        self._series_tokens(handlers, series)
        handlers["{Season}"] = lambda m: _custom_number(season_number, m.custom_format)
        handlers["{Season Title}"] = lambda m: ""
        handlers["{Season CleanTitle}"] = lambda m: ""
        fmt = self.config.specials_folder_format if season_number == 0 else self.config.season_folder_format
        name = clean_folder_name(self._replace(fmt, handlers)).strip(" .-_")
        return _replace_reserved_device_names(name).replace("{ellipsis}", "...")

    @staticmethod
    def _id_tokens(handlers: TokenHandlers, series: Series) -> None:
        """FileNameBuilder.AddIdTokens: {TvdbId}, {TmdbId}, {ImdbId}."""
        handlers["{TvdbId}"] = lambda m: str(series.tvdb_id) if series.tvdb_id else ""
        handlers["{TmdbId}"] = lambda m: str(series.tmdb_id) if series.tmdb_id else ""
        handlers["{ImdbId}"] = lambda m: series.imdb_id or ""

    # -- file names -----------------------------------------------------------------------------------------------

    def build_file_name(self, episodes: list[Episode], series: Series, episode_file: EpisodeFile, extension: str = "", custom_formats: list[CustomFormat] | None = None) -> str:
        if not self.config.rename_episodes:
            return self._original_title(episode_file, True) + extension
        if not self.config.standard_episode_format.strip() and series.series_type == "standard":
            raise NamingFormatError("Standard episode format cannot be empty")
        if not self.config.daily_episode_format.strip() and series.series_type == "daily":
            raise NamingFormatError("Daily episode format cannot be empty")
        episodes = sorted(episodes, key=lambda e: (e.season_number, e.episode_number))
        pattern = self.config.standard_episode_format
        if series.series_type == "daily" and episodes[0].season_number > 0:
            pattern = self.config.daily_episode_format
        split_patterns = [p for p in regex.split(r"[\\/]", pattern) if p]
        components = []
        for i, split_pattern in enumerate(split_patterns):
            handlers = TokenHandlers()
            has_identifier = bool(SEASON_EPISODE_PATTERN_REGEX.search(split_pattern) or AIR_DATE_REGEX.search(split_pattern))
            split_pattern = self._season_episode_tokens(split_pattern, handlers, episodes)
            split_pattern = split_pattern.replace("...", "{{ellipsis}}")
            self._series_tokens(handlers, series)
            self._id_tokens(handlers, series)
            first_air = episodes[0].air_date
            handlers["{Air Date}"] = lambda m: first_air.isoformat().replace("-", " ") if first_air else "Unknown"
            handlers["{Episode Title}"] = lambda m: None
            handlers["{Episode CleanTitle}"] = lambda m: None
            use_name = not has_identifier or episode_file.id == 0
            handlers["{Original Title}"] = lambda m: self._original_title(episode_file, use_name)
            handlers["{Original Filename}"] = lambda m: self._original_file_name(episode_file, use_name)
            handlers["{Release Group}"] = lambda m: m.default_value("Mastarr") if not episode_file.release_group or not episode_file.release_group.strip() else _truncate(episode_file.release_group, m.custom_format)
            self._quality_tokens(handlers, series, episode_file)
            add_media_info_tokens(handlers, episode_file.media_info, episode_file.get_scene_or_file_name())
            self._custom_format_tokens(handlers, custom_formats or [])
            component = self._replace(split_pattern, handlers, escape=True).strip()
            max_length = MAX_FILE_NAME_LENGTH - (len(extension.encode()) if i == len(split_patterns) - 1 else 0)
            max_title = max_length - self._length_without_title(component)
            titles = self._episode_titles(episodes)
            handlers["{Episode Title}"] = lambda m: self._episode_title(titles, "+", max_title, m.custom_format)
            handlers["{Episode CleanTitle}"] = lambda m: self._episode_title([clean_title(t) for t in titles], "and", max_title, m.custom_format)
            component = self._replace(component, handlers).strip()
            component = FILE_NAME_CLEANUP_REGEX.sub(lambda m: m.group(0)[0], component)
            component = TRIM_SEPARATORS_REGEX.sub("", component).replace("{ellipsis}", "...")
            components.append(_replace_reserved_device_names(component))
        return os.path.join(*components) + extension

    def build_file_path(self, episodes: list[Episode], series: Series, episode_file: EpisodeFile, extension: str, custom_formats: list[CustomFormat] | None = None) -> str:
        """BuildFilePath: the series folder, the season folder when the series uses them, then the file name."""
        name = self.build_file_name(episodes, series, episode_file, extension, custom_formats)
        if series.season_folder:
            return os.path.join(series.path, self.get_season_folder(series, episodes[0].season_number), name)
        return os.path.join(series.path, name)

    # -- tokens ---------------------------------------------------------------------------------------------------

    @staticmethod
    def _series_tokens(handlers: TokenHandlers, series: Series) -> None:
        title, year = series.title, series.year
        handlers["{Series Title}"] = lambda m: _truncate(title, m.custom_format)
        handlers["{Series CleanTitle}"] = lambda m: _truncate(clean_title(title), m.custom_format)
        handlers["{Series TitleYear}"] = lambda m: _truncate(title_year(title, year), m.custom_format)
        handlers["{Series CleanTitleYear}"] = lambda m: _truncate(clean_title(title_year(title, year)), m.custom_format)
        handlers["{Series TitleWithoutYear}"] = lambda m: _truncate(title_without_year(title), m.custom_format)
        handlers["{Series CleanTitleWithoutYear}"] = lambda m: _truncate(clean_title(title_without_year(title)), m.custom_format)
        handlers["{Series TitleThe}"] = lambda m: _truncate(title_the(title), m.custom_format)
        handlers["{Series CleanTitleThe}"] = lambda m: _truncate(clean_title_the(title), m.custom_format)
        handlers["{Series TitleTheYear}"] = lambda m: _truncate(title_year(title_the(title), year), m.custom_format)
        handlers["{Series CleanTitleTheYear}"] = lambda m: _truncate(clean_title_the_year(title, year), m.custom_format)
        handlers["{Series TitleTheWithoutYear}"] = lambda m: _truncate(title_without_year(title_the(title)), m.custom_format)
        handlers["{Series CleanTitleTheWithoutYear}"] = lambda m: _truncate(clean_title_the(title_without_year(title)), m.custom_format)
        handlers["{Series TitleFirstCharacter}"] = lambda m: _truncate(title_first_character(title_the(title)), m.custom_format)
        handlers["{Series Year}"] = lambda m: str(year)

    def _season_episode_tokens(self, pattern: str, handlers: TokenHandlers, episodes: list[Episode]) -> str:
        """AddSeasonEpisodeNumberingTokens with the multi-episode styles."""
        formats = []
        for match in SEASON_EPISODE_PATTERN_REGEX.finditer(pattern):
            season_episode = group_value(match, "seasonEpisode")
            if season_episode not in [f[0] for f in formats]:
                formats.append((season_episode, group_value(match, "episodeSeparator"), group_value(match, "separator"), group_value(match, "episode")))
        style = self.config.multi_episode_style
        for index, (season_episode, episode_separator, separator, episode_pattern) in enumerate(formats, start=1):
            if style == "duplicate":
                value = self._format_numbers(season_episode, separator + season_episode, episodes)
            elif style == "repeat":
                value = self._format_numbers(season_episode, episode_separator + episode_pattern, episodes)
            elif style == "scene":
                value = self._format_numbers(season_episode, "-" + episode_separator + episode_pattern, episodes)
            elif style == "range":
                value = self._format_numbers(season_episode, "-" + episode_pattern, episodes[:1] + episodes[-1:] if len(episodes) > 1 else episodes)
            elif style == "prefixedRange":
                value = self._format_numbers(season_episode, "-" + episode_separator + episode_pattern, episodes[:1] + episodes[-1:] if len(episodes) > 1 else episodes)
            else:  # extend
                value = self._format_numbers(season_episode, "-" + episode_pattern, episodes)
            token = f"{{Season Episode{index}}}"
            pattern = pattern.replace(season_episode, token)
            handlers[token] = lambda m, v=value: v
        season = episodes[0].season_number
        handlers["{Season}"] = lambda m: _custom_number(season, m.custom_format)
        first, last = episodes[0].episode_number, episodes[-1].episode_number
        if len(episodes) > 1:
            handlers["{Episode}"] = lambda m: f"{_custom_number(first, m.custom_format)}-{_custom_number(last, m.custom_format)}"
        else:
            handlers["{Episode}"] = lambda m: _custom_number(first, m.custom_format)
        return pattern

    @staticmethod
    def _format_numbers(base_pattern: str, format_pattern: str, episodes: list[Episode]) -> str:
        """FormatNumberTokens."""
        out = ""
        for i, episode in enumerate(episodes):
            source = base_pattern if i == 0 else format_pattern
            out += EPISODE_REGEX.sub(lambda m, e=episode: _number(m.group("episode"), e.episode_number), source)
        return SEASON_REGEX.sub(lambda m: _number(m.group("season"), episodes[0].season_number), out)

    def _quality_tokens(self, handlers: TokenHandlers, series: Series, episode_file: EpisodeFile) -> None:
        quality = episode_file.quality
        if quality is None or quality.quality is None:
            for token in ("{Quality Full}", "{Quality Title}", "{Quality Proper}", "{Quality Real}"):
                handlers[token] = lambda m: ""
            return
        title = self.quality_titles.get(quality.quality.id, quality.quality.name)
        proper = (f"v{quality.revision.version}" if series.series_type == "anime" else "Proper") if quality.revision.version > 1 else ""
        real = "REAL" if quality.revision.real > 0 else ""
        handlers["{Quality Full}"] = lambda m: f"{title} {proper} {real}"
        handlers["{Quality Title}"] = lambda m: title
        handlers["{Quality Proper}"] = lambda m: proper
        handlers["{Quality Real}"] = lambda m: real

    @staticmethod
    def _custom_format_tokens(handlers: TokenHandlers, custom_formats: list[CustomFormat]) -> None:
        def all_formats(m: TokenMatch) -> str:
            tokens = [f for f in custom_formats if f.include_when_renaming]
            if m.custom_format:
                names = m.custom_format.lstrip("-").split(",")
                tokens = [f for f in tokens if (f.name not in names) == m.custom_format.startswith("-")]
            return " ".join(f.name for f in tokens)

        handlers["{Custom Formats}"] = all_formats
        handlers["{Custom Format}"] = lambda m: next((f.name for f in custom_formats if f.include_when_renaming and f.name == m.custom_format), "") if m.custom_format else ""

    # -- episode titles -------------------------------------------------------------------------------------------

    @staticmethod
    def _episode_titles(episodes: list[Episode]) -> list[str]:
        raw = [(e.title or "").rstrip(EPISODE_TITLE_TRIM) for e in episodes]
        if len(episodes) == 1:
            return raw
        titles = list(dict.fromkeys(MULTI_PART_CLEANUP_REGEX.sub("", t).strip() for t in raw))
        if all(not t.strip() for t in titles):
            titles = list(dict.fromkeys(raw))
        return titles

    @staticmethod
    def _episode_title(titles: list[str], separator: str, max_length: int, formatter: str | None) -> str:
        """GetEpisodeTitle: join, else first...last, else first..., else truncate (lengths in UTF-8 bytes)."""
        try:
            limit = int(formatter) if formatter else 0
        except ValueError:
            limit = 0
        if limit > 0:
            max_length = min(max_length, limit)
        joined = f" {separator.strip()} ".join(titles)
        if len(joined.encode()) <= max_length:
            return joined
        first = titles[0]
        if len(titles) >= 2 and len(first.encode()) + len(titles[-1].encode()) + 3 <= max_length:
            return f"{first.rstrip(' .')}{{ellipsis}}{titles[-1]}"
        if len(titles) > 1 and len(first.encode()) + 3 <= max_length:
            return f"{first.rstrip(' .')}{{ellipsis}}"
        if len(titles) == 1 and len(first.encode()) <= max_length:
            return first
        return f"{first[: max(0, max_length - 3)].rstrip(' .')}{{ellipsis}}"

    def _length_without_title(self, pattern: str) -> int:
        handlers = TokenHandlers()
        handlers["{Episode Title}"] = lambda m: ""
        handlers["{Episode CleanTitle}"] = lambda m: ""
        handlers["{ellipsis}"] = lambda m: "..."
        return len(self._replace(pattern, handlers).encode())

    # -- replacing ------------------------------------------------------------------------------------------------

    def _replace(self, pattern: str, handlers: TokenHandlers, escape: bool = False) -> str:
        return TITLE_REGEX.sub(lambda match: self._replace_token(match, handlers, escape), pattern)

    def _replace_token(self, match: regex.Match[str], handlers: TokenHandlers, escape: bool) -> str:
        if group_success(match, "escaped"):
            if escape:
                return match.group(0)
            return "{" if match.group(0) == "{{" else "}"
        token_match = TokenMatch(
            prefix=group_value(match, "prefix"),
            separator=group_value(match, "separator"),
            suffix=group_value(match, "suffix"),
            token=group_value(match, "token"),
            custom_format=group_value(match, "customFormat") or None,
        )
        if token_match.custom_format is not None and not token_match.custom_format.strip():
            token_match.custom_format = None
        text = handlers.get(token_match.token)(token_match)
        if text is None:
            return match.group(0)  # preserve the token for a later pass
        text = text.strip()
        letters = [c for c in token_match.token if c.isalpha()]
        if all(c.islower() for c in letters):
            text = text.lower()
        elif all(c.isupper() for c in letters):
            text = text.upper()
        if token_match.separator and token_match.separator.strip():
            text = text.replace(" ", token_match.separator)
        text = clean_file_name(text, self.config)
        if text and text.strip():
            text = token_match.prefix + text + token_match.suffix
        if escape:
            text = text.replace("{", "{{").replace("}", "}}")
        return text

    # -- original names -------------------------------------------------------------------------------------------

    def _original_title(self, episode_file: EpisodeFile, use_name: bool) -> str:
        if not episode_file.scene_name or not episode_file.scene_name.strip():
            return clean_file_name(self._original_file_name(episode_file, use_name), self.config)
        return clean_file_name(episode_file.scene_name, self.config)

    @staticmethod
    def _original_file_name(episode_file: EpisodeFile, use_name: bool) -> str:
        if not use_name:
            return ""
        source = episode_file.relative_path if episode_file.relative_path and episode_file.relative_path.strip() else episode_file.path or ""
        return os.path.splitext(os.path.basename(source.replace("\\", "/")))[0]
