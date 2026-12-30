"""Movie release title parser.

Ported from Radarr: src/NzbDrone.Core/Parser/Parser.cs, Parser/Model/ParsedMovieInfo.cs and
Parser/SceneChecker.cs. Regexes and the order they're tried are copied verbatim.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import regex

from mastarr.parser.common import (
    IGNORE_CASE,
    IGNORE_PATTERN_WHITESPACE,
    RegexReplace,
    group_index,
    group_success,
    group_value,
    is_letter_or_digit,
    is_null_or_whitespace,
    last_match,
    net_insert,
    net_regex,
    net_remove,
    path_get_extension,
    remove_accent,
    try_parse_int,
    try_parse_long,
)
from mastarr.parser.movie import language_parser, quality_parser
from mastarr.parser.movie.languages import Language
from mastarr.parser.movie.qualities import Quality, QualityModel, remove_file_extension
from mastarr.parser.movie.release_group_parser import (
    CLEAN_TORRENT_SUFFIX_REGEX,
    PRE_SUBSTITUTION_REGEX,
    WEBSITE_POSTFIX_REGEX,
    WEBSITE_PREFIX_REGEX,
    parse_release_group,
)

log = logging.getLogger(__name__)


@dataclass
class ParsedMovieInfo:
    movie_titles: list[str] = field(default_factory=list)
    original_title: str | None = None
    release_title: str | None = None
    simple_release_title: str | None = None
    quality: QualityModel | None = None
    languages: list[Language] = field(default_factory=list)
    release_group: str | None = None
    release_hash: str | None = None
    edition: str | None = None
    year: int = 0
    imdb_id: str | None = None
    tmdb_id: int = 0
    hardcoded_subs: str | None = None

    @property
    def primary_movie_title(self) -> str | None:
        return self.movie_titles[0] if self.movie_titles else None

    @property
    def movie_title(self) -> str | None:
        return self.primary_movie_title

    def __str__(self) -> str:
        return f"{self.primary_movie_title} - {self.year} {self.quality}"


EDITION_PATTERN = r"\(?\b(?<edition>(((Recut.|Extended.|Ultimate.)?(Director.?s|Collector.?s|Theatrical|Ultimate|Extended|Despecialized|(Special|Rouge|Final|Assembly|Imperial|Diamond|Signature|Hunter|Rekall)(?=(.(Cut|Edition|Version)))|\d{2,3}(th)?.Anniversary)(?:.(Cut|Edition|Version))?(.(Extended|Uncensored|Remastered|Unrated|Uncut|Open.?Matte|IMAX|Fan.?Edit))?|((Uncensored|Remastered|Unrated|Uncut|Open?.Matte|IMAX|Fan.?Edit|Restored|((2|3|4)in1))))))\b\)?"

REPORT_EDITION_REGEX = net_regex(r"^.+?" + EDITION_PATTERN, IGNORE_CASE)

HARDCODED_SUBS_REGEX = net_regex(
    r"\b((?<hcsub>(\w+(?<!SOFT|MULTI|HORRIBLE)SUBS?))|(?<hc>(HC|SUBBED)))\b", IGNORE_CASE | IGNORE_PATTERN_WHITESPACE
)

REPORT_MOVIE_TITLE_REGEX: list[regex.Pattern[str]] = [
    # Anime [Subgroup] with year explicitly in parentheses, e.g. [Sub] Title 1993 (1993) [VHS]
    # This must come before the generic anime+year regex to correctly handle titles that contain a year as part of the name
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>(?![(\[]).+?)\s*\((?<year>(1(8|9)|20)\d{2})\).*?(?<hash>\[\w{8}\])?(?:$|\.)", IGNORE_CASE),
    # Anime [Subgroup] and Year
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>(?![(\[]).+?)?(?:(?:[-_\W](?<![)\[!]))*(?<year>(1(8|9)|20)\d{2}(?!p|i|x|\d+|\]|\W\d+)))+.*?(?<hash>\[\w{8}\])?(?:$|\.)", IGNORE_CASE),
    # Anime [Subgroup] no year, versioned title, hash
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>(?![(\[]).+?)((v)(?:\d{1,2})(?:([-_. ])))(\[.*)?(?:[\[(][^])])?.*?(?<hash>\[\w{8}\])(?:$|\.)", IGNORE_CASE),
    # Anime [Subgroup] no year, info in double sets of brackets, hash
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>(?![(\[]).+?)(\[.*).*?(?<hash>\[\w{8}\])(?:$|\.)", IGNORE_CASE),
    # Anime [Subgroup] no year, info in parentheses or brackets, hash
    net_regex(r"^(?:\[(?<subgroup>.+?)\][-_. ]?)(?<title>(?![(\[]).+)(?:[\[(][^])]).*?(?<hash>\[\w{8}\])(?:$|\.)", IGNORE_CASE),
    # Some german or french tracker formats (missing year, ...) (Only applies to german and TrueFrench releases) - see ParserFixture for examples and tests - french removed as it broke all movies w/ french titles
    net_regex(r"^(?<title>(?![(\[]).+?)((\W|_))(" + EDITION_PATTERN + r".{1,3})?(?:(?<!(19|20)\d{2}.*?)(?<!(?:Good|The)[_ .-])(German|TrueFrench))(.+?)(?=((19|20)\d{2}|$))(?<year>(19|20)\d{2}(?!p|i|\d+|\]|\W\d+))?(\W+|_|$)(?!\\)", IGNORE_CASE),
    # Special, Despecialized, etc. Edition Movies, e.g: Mission.Impossible.3.Special.Edition.2011
    net_regex(r"^(?<title>(?![(\[]).+?)?(?:(?:[-_\W](?<![)\[!]))*" + EDITION_PATTERN + r".{1,3}(?<year>(1(8|9)|20)\d{2}(?!p|i|\d+|\]|\W\d+)))+(\W+|_|$)(?!\\)", IGNORE_CASE),
    # Normal movie format, e.g: Mission.Impossible.3.2011
    net_regex(r"^(?<title>(?![(\[]).+?)?(?:(?:[-_\W](?<![)\[!]))*(?<year>(1(8|9)|20)\d{2}(?!p|i|(1(8|9)|20)\d{2}|\]|\W(1(8|9)|20)\d{2})))+(\W+|_|$)(?!\\)", IGNORE_CASE),
    # PassThePopcorn Torrent names: Star.Wars[PassThePopcorn]
    net_regex(r"^(?<title>.+?)?(?:(?:[-_\W](?<![()\[!]))*(?<year>(\[\w *\])))+(\W+|_|$)(?!\\)", IGNORE_CASE),
    # That did not work? Maybe some tool uses [] for years. Who would do that?
    net_regex(r"^(?<title>(?![(\[]).+?)?(?:(?:[-_\W](?<![)!]))*(?<year>(1(8|9)|20)\d{2}(?!p|i|\d+|\W\d+)))+(\W+|_|$)(?!\\)", IGNORE_CASE),
    # As a last resort for movies that have ( or [ in their title.
    net_regex(r"^(?<title>.+?)?(?:(?:[-_\W](?<![)\[!]))*(?<year>(1(8|9)|20)\d{2}(?!p|i|\d+|\]|\W\d+)))+(\W+|_|$)(?!\\)", IGNORE_CASE),
]

REPORT_MOVIE_TITLE_FOLDER_REGEX: list[regex.Pattern[str]] = [
    # When year comes first.
    net_regex(r"^(?:(?:[-_\W](?<![)!]))*(?<year>(19|20)\d{2}(?!p|i|\d+|\W\d+)))+(\W+|_|$)(?<title>.+?)?$"),
]

REJECT_HASHED_RELEASES_REGEX: list[regex.Pattern[str]] = [
    # Generic match for md5 and mixed-case hashes.
    net_regex(r"^[0-9a-zA-Z]{32}"),
    # Generic match for shorter lower-case hashes.
    net_regex(r"^[a-z0-9]{24}$"),
    # Format seen on some NZBGeek releases
    # Be very strict with these coz they are very close to the valid 101 ep numbering.
    net_regex(r"^[A-Z]{11}\d{3}$"),
    net_regex(r"^[a-z]{12}\d{3}$"),
    # Backup filename (Unknown origins)
    net_regex(r"^Backup_\d{5,}S\d{2}-\d{2}$"),
    # 123 - Started appearing December 2014
    net_regex(r"^123$"),
    # abc - Started appearing January 2015
    net_regex(r"^abc$", IGNORE_CASE),
    # abc - Started appearing 2020
    net_regex(r"^abc[-_. ]xyz", IGNORE_CASE),
    # b00bs - Started appearing January 2015
    net_regex(r"^b00bs$", IGNORE_CASE),
]

# Regex to detect whether the title was reversed.
REVERSED_TITLE_REGEX = net_regex(r"(?:^|[-._ ])(p027|p0801)[-._ ]")

# Regex to split movie titles that contain `AKA`.
ALTERNATIVE_TITLE_REGEX = net_regex(r"[ ]+(?:AKA|\/)[ ]+", IGNORE_CASE)

# Regex to unbracket alternative titles.
BRACKETED_ALTERNATIVE_TITLE_REGEX = net_regex(r"(.*) \([ ]*AKA[ ]+(.*)\)", IGNORE_CASE)

NORMALIZE_ALTERNATIVE_TITLE_REGEX = net_regex(r"[ ]+(?:A\.K\.A\.)[ ]+", IGNORE_CASE)

NORMALIZE_REGEX = net_regex(
    r"((?:\b|_)(?<!^|[^a-zA-Z0-9_']\w[^a-zA-Z0-9_'])([aà](?!$|[^a-zA-Z0-9_']\w[^a-zA-Z0-9_'])|an|the|and|or|of)(?!$)(?:\b|_))|\W|_",
    IGNORE_CASE,
)

REPORT_IMDB_ID = net_regex(r"(?<imdbid>tt\d{7,8})", IGNORE_CASE)
REPORT_TMDB_ID = net_regex(r"tmdb(id)?-(?<tmdbid>\d+)", IGNORE_CASE)

SIMPLE_TITLE_REGEX = RegexReplace(
    r"(?:(480|540|576|720|1080|2160)[ip]|[xh][\W_]?26[45]|DD\W?5\W1|[<>?*]|848x480|1280x720|1920x1080|3840x2160|4096x2160|(8|10)b(it)?|10-bit)\s*?(?![a-b0-9])",
    "",
    IGNORE_CASE,
)

SIMPLE_RELEASE_TITLE_REGEX = net_regex(r"\s*(?:[<>?*|])", IGNORE_CASE)

CLEAN_QUALITY_BRACKETS_REGEX = net_regex(r"\[[a-z0-9 ._-]+\]$", IGNORE_CASE)

YEAR_IN_TITLE_REGEX = net_regex(r"^(?<title>.+?)(?:\W|_.)?[\(\[]?(?<year>\d{4})[\]\)]?", IGNORE_CASE)

SPECIAL_CHAR_REGEX = net_regex(r"(\&|\:|\\|\/)+")
PUNCTUATION_REGEX = net_regex(r"[^\w\s]")
ARTICLE_WORD_REGEX = net_regex(r"^(a|an|the)\s", IGNORE_CASE)
SPECIAL_EPISODE_WORD_REGEX = net_regex(r"\b(part|special|edition|christmas)\b\s?", IGNORE_CASE)
DUPLICATE_SPACES_REGEX = net_regex(r"\s{2,}")

REQUEST_INFO_REGEX = net_regex(r"^(?:\[.+?\])+")

NUMBERS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]

MULTI_REGEX = net_regex(r"[_. ](?<multi>multi)[_. ]", IGNORE_CASE)


class InvalidDateError(Exception):
    """Parser/InvalidDateException.cs"""


def parse_movie_path(path: str) -> ParsedMovieInfo | None:
    norm = path.replace("\\", "/").rstrip("/")
    name = norm.rsplit("/", 1)[-1]
    directory = norm.rsplit("/", 2)[-2] if norm.count("/") >= 1 else ""

    result = parse_movie_title(name, True)

    if result is None:
        log.debug("Attempting to parse movie info using directory and file names. %s", directory)
        result = parse_movie_title(directory + " " + name)

    if result is None:
        log.debug("Attempting to parse movie info using directory name. %s", directory)
        result = parse_movie_title(directory + path_get_extension(name))

    return result


def parse_movie_title(title: str, is_dir: bool = False) -> ParsedMovieInfo | None:  # noqa: C901, PLR0912, PLR0915
    original_title = title
    try:
        if not _validate_before_parsing(title):
            return None

        log.debug("Parsing string '%s'", title)

        if REVERSED_TITLE_REGEX.search(title):
            title_without_extension = remove_file_extension(title)
            # TODO(ref): Radarr interpolates the reversed char[] (yielding "System.Char[]"); we reverse as intended.
            title = title_without_extension[::-1] + title[len(title_without_extension) :]
            log.debug("Reversed name detected. Converted to '%s'", title)

        release_title = remove_file_extension(title)

        # Trim dashes from end
        release_title = release_title.strip("-_")

        release_title = release_title.replace("【", "[").replace("】", "]")

        for replace in PRE_SUBSTITUTION_REGEX:
            matched, release_title = replace.try_replace(release_title)
            if matched:
                log.debug("Substituted with %s", release_title)

        simple_title = SIMPLE_TITLE_REGEX.replace(release_title)

        # TODO: Quick fix stripping [url] - prefixes.
        simple_title = WEBSITE_PREFIX_REGEX.replace(simple_title)
        simple_title = WEBSITE_POSTFIX_REGEX.replace(simple_title)

        simple_title = CLEAN_TORRENT_SUFFIX_REGEX.replace(simple_title)

        def _clean_quality_brackets(m: regex.Match[str]) -> str:
            if quality_parser.parse_quality_name(m.group(0)).quality != Quality.Unknown:
                return ""
            return m.group(0)

        simple_title = CLEAN_QUALITY_BRACKETS_REGEX.sub(_clean_quality_brackets, simple_title)

        all_regexes = list(REPORT_MOVIE_TITLE_REGEX)
        if is_dir:
            all_regexes.extend(REPORT_MOVIE_TITLE_FOLDER_REGEX)

        for rx in all_regexes:
            matches = list(rx.finditer(simple_title))
            if not matches:
                continue
            log.log(5, rx.pattern)
            try:
                result = _parse_movie_match_collection(matches)
                if result is None:
                    continue

                # TODO: Add tests for this!
                simple_release_title = SIMPLE_RELEASE_TITLE_REGEX.sub("", release_title)

                first = matches[0]
                title_success = group_success(first, "title")
                simple_title_replace_string = group_value(first, "title") if title_success else result.primary_movie_title

                if not is_null_or_whitespace(simple_title_replace_string):
                    assert simple_title_replace_string is not None
                    placeholder = "A.Movie" if "." in simple_title_replace_string else "A Movie"
                    if title_success:
                        # Indices come from simple_title but are applied to simple_release_title, as in Radarr;
                        # out-of-range positions raise like string.Remove/Insert and abort parsing.
                        index, length = group_index(first, "title"), len(group_value(first, "title"))
                        simple_release_title = net_insert(net_remove(simple_release_title, index, length), index, placeholder)
                    else:
                        simple_release_title = simple_release_title.replace(simple_title_replace_string, placeholder)

                result.release_group = parse_release_group(simple_release_title)

                sub_group = _get_sub_group(matches)
                if not is_null_or_whitespace(sub_group):
                    result.release_group = sub_group

                result.hardcoded_subs = parse_hardcode_subs(title)

                log.debug("Release Group parsed: %s", result.release_group)

                result.languages = language_parser.parse_languages(
                    simple_release_title.replace(result.release_group, "RlsGrp")
                    if not is_null_or_whitespace(result.release_group)
                    else simple_release_title
                )
                log.debug("Languages parsed: %s", ", ".join(map(str, result.languages)))

                result.quality = quality_parser.parse_quality(title)
                log.debug("Quality parsed: %s", result.quality)

                if is_null_or_whitespace(result.edition):
                    result.edition = parse_edition(simple_release_title)
                    log.debug("Edition parsed: %s", result.edition)

                result.release_hash = _get_release_hash(matches)
                if not is_null_or_whitespace(result.release_hash):
                    log.debug("Release Hash parsed: %s", result.release_hash)

                result.original_title = original_title
                result.release_title = release_title
                result.simple_release_title = simple_release_title

                result.imdb_id = parse_imdb_id(simple_release_title)
                result.tmdb_id = parse_tmdb_id(simple_release_title)

                return result
            except InvalidDateError as ex:
                log.debug("%s", ex)
                break
    except Exception:
        if "password" not in title.lower() and "yenc" not in title.lower():
            log.exception("An error has occurred while trying to parse %s", title)

    log.debug("Unable to parse %s", title)
    return None


def parse_imdb_id(title: str) -> str:
    match = REPORT_IMDB_ID.search(title)
    if match is not None:
        value = group_value(match, "imdbid")
        if len(value) in (9, 10):
            return value
    return ""


def parse_tmdb_id(title: str) -> int:
    match = REPORT_TMDB_ID.search(title)
    if match is not None:
        value = try_parse_int(group_value(match, "tmdbid"))
        return value if value is not None else 0
    return 0


def parse_edition(language_title: str) -> str:
    edition_match = REPORT_EDITION_REGEX.search(language_title)
    if edition_match is not None and not is_null_or_whitespace(group_value(edition_match, "edition")):
        return group_value(edition_match, "edition").replace(".", " ")
    return ""


def replace_german_umlauts(s: str) -> str:
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("Ä", "Ae"), ("Ö", "Oe"), ("Ü", "Ue"), ("ß", "ss")):
        s = s.replace(a, b)
    return s


_IMDB_NORMALIZE_REGEX = net_regex(r"^(\d{1,10}|(tt)\d{1,10})$")


def normalize_imdb_id(imdb_id: str) -> str | None:
    if not _IMDB_NORMALIZE_REGEX.search(imdb_id):
        return None
    if len(imdb_id) > 2:
        imdb_id = imdb_id.replace("tt", "").rjust(7, "0")
        return f"tt{imdb_id}"
    return None


def to_url_slug(value: str, invalid_dash_replacement: bool = False, trim_end_chars: str = "-_", deduplicate_chars: str = "-_") -> str:
    # First to lower case
    value = value.lower()
    # Remove all accents
    value = remove_accent(value)
    # Replace spaces
    value = regex.sub(r"\s", "-", value)
    # Should invalid characters be replaced with dash or empty string?
    replace_character = "-" if invalid_dash_replacement else ""
    # Remove invalid chars
    value = regex.sub(r"[^a-z0-9\s-_]", replace_character, value)
    # Trim dashes or underscores from end, or user defined character set
    if trim_end_chars:
        value = value.strip(trim_end_chars)
    # Replace double occurrences of - or _, or user defined character set
    if deduplicate_chars:
        value = regex.sub("([" + deduplicate_chars + "]){2,}", r"\1", value)
    return value


def clean_movie_title(title: str | None) -> str | None:
    if is_null_or_whitespace(title):
        return title
    assert title is not None
    # If Title only contains numbers return it as is.
    if try_parse_long(title) is not None:
        return title
    return remove_accent(replace_german_umlauts(NORMALIZE_REGEX.sub("", title).lower()))


def normalize_movie_title(title: str) -> str:
    title = SPECIAL_EPISODE_WORD_REGEX.sub("", title)
    title = PUNCTUATION_REGEX.sub(" ", title)
    title = DUPLICATE_SPACES_REGEX.sub(" ", title)
    return title.strip().lower()


def normalize_title(title: str) -> str:
    title = PUNCTUATION_REGEX.sub("", title)
    title = ARTICLE_WORD_REGEX.sub("", title)
    title = DUPLICATE_SPACES_REGEX.sub(" ", title)
    title = SPECIAL_CHAR_REGEX.sub("", title)
    return title.strip().lower()


def simplify_release_title(title: str) -> str:
    return SIMPLE_RELEASE_TITLE_REGEX.sub("", title)


def parse_hardcode_subs(title: str) -> str | None:
    sub_match = last_match(HARDCODED_SUBS_REGEX, title)
    if sub_match is not None:
        if group_success(sub_match, "hcsub"):
            return group_value(sub_match, "hcsub")
        if group_success(sub_match, "hc"):
            return "Generic Hardcoded Subs"
    return None


def has_multiple_languages(title: str) -> bool:
    return MULTI_REGEX.search(title) is not None


def _parse_movie_match_collection(matches: list[regex.Match[str]]) -> ParsedMovieInfo | None:
    first = matches[0]
    if not group_success(first, "title") or group_value(first, "title") == "(":
        return None

    movie_name = group_value(first, "title").replace("_", " ")
    movie_name = NORMALIZE_ALTERNATIVE_TITLE_REGEX.sub(" AKA ", movie_name)
    movie_name = REQUEST_INFO_REGEX.sub("", movie_name).strip(" ")

    parts = movie_name.split(".")
    movie_name = ""
    previous_acronym = False
    for n, part in enumerate(parts):
        next_part = parts[n + 1] if len(parts) >= n + 2 else ""

        if (
            len(part) == 1
            and part.lower() != "a"
            and try_parse_int(part) is None
            and (previous_acronym or n < len(parts) - 1)
            and (previous_acronym or len(next_part) != 1 or try_parse_int(next_part) is None)
        ):
            movie_name += part + "."
            previous_acronym = True
        elif part.lower() == "a" and (previous_acronym or len(next_part) == 1):
            movie_name += part + "."
            previous_acronym = True
        elif part.lower() == "dr":
            movie_name += part + "."
            previous_acronym = True
        else:
            if previous_acronym:
                movie_name += " "
                previous_acronym = False
            movie_name += part + " "

    movie_name = movie_name.strip(" ")

    air_year = try_parse_int(group_value(first, "year")) or 0

    result = ParsedMovieInfo(year=air_year)

    if group_success(first, "edition"):
        result.edition = group_value(first, "edition").replace(".", " ")

    movie_titles = [movie_name]

    # Delete parentheses of the form (aka ...).
    unbracketed_name = BRACKETED_ALTERNATIVE_TITLE_REGEX.sub(r"\1 AKA \2", movie_name)

    # Split by AKA and filter out empty and duplicate names.
    movie_titles.extend(
        alt for alt in ALTERNATIVE_TITLE_REGEX.split(unbracketed_name) if not is_null_or_whitespace(alt) and alt != movie_name
    )

    result.movie_titles = movie_titles
    log.debug("Movie Parsed. %s", result)
    return result


def _validate_before_parsing(title: str) -> bool:
    if "password" in title.lower() and "yenc" in title.lower():
        return False

    if not any(is_letter_or_digit(c) for c in title):
        return False

    title_without_extension = remove_file_extension(title)

    if any(rx.search(title_without_extension) for rx in REJECT_HASHED_RELEASES_REGEX):
        log.debug("Rejected Hashed Release Title: %s", title)
        return False

    return True


def _get_sub_group(matches: list[regex.Match[str]]) -> str:
    if group_success(matches[0], "subgroup"):
        return group_value(matches[0], "subgroup")
    return ""


def _get_release_hash(matches: list[regex.Match[str]]) -> str:
    if group_success(matches[0], "hash"):
        hash_value = group_value(matches[0], "hash").strip("[]")
        if hash_value == "1280x720":
            return ""
        return hash_value
    return ""


# -- SceneChecker.cs ----------------------------------------------------------------------------


def get_scene_title(title: str | None) -> str | None:
    """This method should prefer false negatives over false positives."""
    if title is None:
        return None
    if "." not in title:
        return None
    if " " in title:
        return None

    parsed_title = parse_movie_title(title)

    if (
        parsed_title is None
        or parsed_title.release_group is None
        or parsed_title.quality is None
        or parsed_title.quality.quality == Quality.Unknown
        or is_null_or_whitespace(parsed_title.primary_movie_title)
        or is_null_or_whitespace(parsed_title.release_title)
    ):
        return None

    return parsed_title.release_title


def is_scene_title(title: str | None) -> bool:
    return get_scene_title(title) is not None
