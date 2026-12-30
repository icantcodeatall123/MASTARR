"""Ported from Sonarr: src/NzbDrone.Core/Parser/LanguageParser.cs."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from mastarr.parser.common import (
    IGNORE_CASE,
    RegexReplace,
    distinct,
    group_captures,
    group_success,
    group_value,
    net_regex,
    path_get_file_name_without_extension,
)
from mastarr.parser.tv.languages import IsoLanguages, Language

log = logging.getLogger(__name__)

CLEAN_SERIES_TITLE_REGEX: list[RegexReplace] = [
    RegexReplace(r".*?[_. ](S\d{2}(?:E\d{2,4})*[_. ].*)", "$1", IGNORE_CASE),
]

LANGUAGES_ONLY_PATTERN = r"(?<english>\b(?:ing|eng)\b)|(?<italian>\b(?:ita|italian)\b)|(?<german>(?:swiss)?german\b|videomann|ger[. ]dub|\bger\b)|(?<flemish>flemish)|(?<greek>greek)|(?<french>(?:_|\b)(?:FR|VF|VF2|VFF|VFI|VFQ|TRUEFRENCH|FRENCH|FRE|FRA)(?:_|\b))|(?<russian>\b(?:rus|ru)\b)|(?<hungarian>\b(?:HUNDUB|HUN)\b)|(?<hebrew>\bHebDub\b)|(?<polish>\b(?:PL\W?DUB|DUB\W?PL|LEK\W?PL|PL\W?LEK)\b)|(?<chinese>\[(?:CH[ST]|BIG5|GB)\]|简|繁|字幕|国语音轨[.+])|(?<bulgarian>\bbgaudio\b)|(?<spanish>\b(?:español|castellano|esp|spa(?!\(Latino\)))\b)|(?<ukrainian>\b(?:\dx?)?(?:ukr))|(?<thai>\b(?:THAI)\b)|(?<romanian>\b(?:RoDubbed|ROMANIAN)\b)|(?<catalan>[-,. ]cat[. ](?:DD|subs)|\b(?:catalan|catalán)\b)|(?<latvian>\b(?:lat|lav|lv)\b)|(?<turkish>\b(?:tur)\b)|(?<urdu>\burdu\b)|(?<romansh>\b(?:romansh|rumantsch|romansch)\b)|(?<georgian>\b(?:geo|ka|kat|georgian)\b)|(?<irish>\b(?:irish|gaeilge)\b)|(?<japanese>\(JA\)|JAP|JPN)|(?<portuguese>[_. ]por[_. ])|(?<original>\b(?:orig|original)\b)"

LANGUAGE_REGEX = net_regex(
    rf"(?:{LANGUAGES_ONLY_PATTERN})(?!(?:[-_. ](?:{LANGUAGES_ONLY_PATTERN}))*[-_. ]subs?)", IGNORE_CASE
)

# .NET scopes a mid-group (?i) to the enclosing group; written here as (?i:...).
CASE_SENSITIVE_LANGUAGE_REGEX = net_regex(
    r"(?i:(?<!SUB[\W|_|^]))(?:(?<lithuanian>\bLT\b)|(?<czech>\bCZ\b)|(?<polish>\bPL\b)|(?<bulgarian>\bBG\b)|(?<slovak>\bSK\b)|(?<german>\bDE\b))(?i:(?![\W|_|^]SUB))"
)

GERMAN_DUAL_LANGUAGE_REGEX = net_regex(r"(?<!WEB[-_. ]?)\bDL\b", IGNORE_CASE)
GERMAN_MULTI_LANGUAGE_REGEX = net_regex(r"\bML\b", IGNORE_CASE)

SUBTITLE_LANGUAGE_REGEX = net_regex(
    r".+?([-_. ](?<tags>forced|foreign|default|cc|psdh|sdh))*[-_. ](?<iso_code>[a-z]{2,3})([-_. ](?<tags>forced|foreign|default|cc|psdh|sdh))*$",
    IGNORE_CASE,
)

SUBTITLE_LANGUAGE_TITLE_REGEX = net_regex(
    r".+?(\.((?<tags1>forced|foreign|default|cc|psdh|sdh)|(?<iso_code>[a-z]{2,3})))*[-_. ](?<title>[^.]*)(\.((?<tags2>forced|foreign|default|cc|psdh|sdh)|(?<iso_code>[a-z]{2,3})))*$",
    IGNORE_CASE,
)

SUBTITLE_TITLE_REGEX = net_regex(r"^((?<title>.+) - )?(?<copy>(?<!\d+)\d{1,3}(?!\d+))$")

_WORD_CHECKS: list[tuple[tuple[str, ...], Language]] = [
    (("spanish",), Language.Spanish),
    (("danish",), Language.Danish),
    (("dutch",), Language.Dutch),
    (("japanese",), Language.Japanese),
    (("icelandic",), Language.Icelandic),
    (("mandarin", "cantonese", "chinese"), Language.Chinese),
    (("korean",), Language.Korean),
    (("russian",), Language.Russian),
    (("polish",), Language.Polish),
    (("vietnamese",), Language.Vietnamese),
    (("swedish",), Language.Swedish),
    (("norwegian",), Language.Norwegian),
    (("finnish",), Language.Finnish),
    (("turkish",), Language.Turkish),
    (("portuguese",), Language.Portuguese),
    (("hungarian",), Language.Hungarian),
    (("hebrew",), Language.Hebrew),
    (("arabic",), Language.Arabic),
    (("hindi",), Language.Hindi),
    (("malayalam",), Language.Malayalam),
    (("ukrainian",), Language.Ukrainian),
    (("bulgarian",), Language.Bulgarian),
    (("slovak",), Language.Slovak),
    (("brazilian", "dublado"), Language.PortugueseBrazil),
    (("latino",), Language.SpanishLatino),
    (("latvian",), Language.Latvian),
    (("azerbaijani", "azerbaijan"), Language.Azerbaijani),
    (("uzbek", "uzbekistan"), Language.Uzbek),
]

_CASE_SENSITIVE_GROUPS: list[tuple[str, Language]] = [
    ("lithuanian", Language.Lithuanian),
    ("czech", Language.Czech),
    ("polish", Language.Polish),
    ("bulgarian", Language.Bulgarian),
    ("slovak", Language.Slovak),
    ("german", Language.German),
]

_CASE_INSENSITIVE_GROUPS: list[tuple[str, Language]] = [
    ("english", Language.English),
    ("italian", Language.Italian),
    ("german", Language.German),
    ("flemish", Language.Flemish),
    ("greek", Language.Greek),
    ("french", Language.French),
    ("russian", Language.Russian),
    ("dutch", Language.Dutch),  # no such group in LanguageRegex; never matches (kept for parity)
    ("hungarian", Language.Hungarian),
    ("hebrew", Language.Hebrew),
    ("polish", Language.Polish),
    ("chinese", Language.Chinese),
    ("bulgarian", Language.Bulgarian),
    ("ukrainian", Language.Ukrainian),
    ("spanish", Language.Spanish),
    ("thai", Language.Thai),
    ("romanian", Language.Romanian),
    ("catalan", Language.Catalan),
    ("latvian", Language.Latvian),
    ("turkish", Language.Turkish),
    ("urdu", Language.Urdu),
    ("romansh", Language.Romansh),
    ("georgian", Language.Georgian),
    ("irish", Language.Irish),
    ("japanese", Language.Japanese),
    ("portuguese", Language.Portuguese),
    ("original", Language.Original),
]


def parse_languages(title: str) -> list[Language]:
    for rx in CLEAN_SERIES_TITLE_REGEX:
        matched, title = rx.try_replace(title)
        if matched:
            break

    lower_title = title.lower()
    languages: list[Language] = []

    for words, language in _WORD_CHECKS:
        if any(w in lower_title for w in words):
            languages.append(language)

    languages.extend(_regex_language(title))

    if "english" in lower_title:
        languages.append(Language.English)

    if not languages:
        languages.append(Language.Unknown)

    if len(languages) == 1 and languages[0] == Language.German:
        if GERMAN_DUAL_LANGUAGE_REGEX.search(title):
            log.log(5, "Adding original language because the release title contains German DL tag")
            languages.append(Language.Original)
        elif GERMAN_MULTI_LANGUAGE_REGEX.search(title):
            log.log(5, "Adding original language and English because the release title contains German ML tag")
            languages.append(Language.Original)
            languages.append(Language.English)

    return distinct(languages, key=lambda lang: lang.id)


def _regex_language(title: str) -> list[Language]:
    languages: list[Language] = []

    # Case sensitive (first match only, as in Sonarr)
    case_sensitive_match = CASE_SENSITIVE_LANGUAGE_REGEX.search(title)
    for name, language in _CASE_SENSITIVE_GROUPS:
        if group_captures(case_sensitive_match, name):
            languages.append(language)

    # Case insensitive
    for match in LANGUAGE_REGEX.finditer(title):
        for name, language in _CASE_INSENSITIVE_GROUPS:
            if group_success(match, name):
                languages.append(language)

    return languages


def parse_subtitle_language(file_name: str) -> Language:
    try:
        log.debug("Parsing language from subtitle file: %s", file_name)
        simple_filename = path_get_file_name_without_extension(file_name)
        language_match = SUBTITLE_LANGUAGE_REGEX.search(simple_filename)

        if language_match is not None:
            iso_code = group_value(language_match, "iso_code")
            iso_language = IsoLanguages.find(iso_code.lower())
            return iso_language.language if iso_language else Language.Unknown

        for language in Language.All:
            if simple_filename.lower().endswith(str(language).lower()):
                return language

        log.debug("Unable to parse language from subtitle file: %s", file_name)
    except Exception:  # noqa: BLE001
        log.debug("Failed parsing language from subtitle file: %s", file_name)
    return Language.Unknown


@dataclass
class SubtitleTitleInfo:
    """Parser/Model/SubtitleTitleInfo.cs"""

    language_tags: list[str] = field(default_factory=list)
    language: Language = Language.Unknown
    raw_title: str | None = None
    title: str | None = None
    copy: int = 0
    title_first: bool = False


def parse_language_tags(file_name: str) -> list[str]:
    try:
        simple_filename = path_get_file_name_without_extension(file_name)
        match = SUBTITLE_LANGUAGE_REGEX.search(simple_filename)
        return [tag.lower() for tag in group_captures(match, "tags") if tag]
    except Exception:  # noqa: BLE001
        log.debug("Failed parsing language tags from subtitle file: %s", file_name)
    return []


def parse_basic_subtitle(file_name: str) -> SubtitleTitleInfo:
    return SubtitleTitleInfo(
        title_first=False, language_tags=parse_language_tags(file_name), language=parse_subtitle_language(file_name)
    )


def parse_subtitle_language_information(file_name: str) -> SubtitleTitleInfo:
    simple_filename = path_get_file_name_without_extension(file_name)
    match_title = SUBTITLE_LANGUAGE_TITLE_REGEX.search(simple_filename)

    if not group_success(match_title, "title") or len(group_captures(match_title, "iso_code")) != 1:
        log.debug("Could not parse a title from subtitle file: %s. Falling back to parsing without title.", file_name)
        return parse_basic_subtitle(file_name)

    iso_code = group_value(match_title, "iso_code")
    iso_language = IsoLanguages.find(iso_code.lower())
    language = iso_language.language if iso_language else Language.Unknown

    # C# Union() over Capture objects (reference equality), so equal values are not deduplicated.
    language_tags = [t.lower() for t in group_captures(match_title, "tags1") + group_captures(match_title, "tags2") if t]
    raw_title = group_value(match_title, "title")

    info = SubtitleTitleInfo(
        title_first=not group_captures(match_title, "tags1"),
        language_tags=language_tags,
        raw_title=raw_title,
        language=language,
    )
    update_title_and_copy_from_title(info)
    return info


def update_title_and_copy_from_title(info: SubtitleTitleInfo) -> None:
    if info.raw_title is None:
        info.title = None
        info.copy = 0
        return
    match = SUBTITLE_TITLE_REGEX.search(info.raw_title)
    if match is not None:
        info.title = group_value(match, "title") if group_success(match, "title") else None
        info.copy = int(group_value(match, "copy"))
    else:
        info.title = info.raw_title
        info.copy = 0
