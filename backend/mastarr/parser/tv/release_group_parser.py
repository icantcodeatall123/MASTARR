"""Ported from Sonarr: src/NzbDrone.Core/Parser/ReleaseGroupParser.cs and ParserCommon.cs."""

from __future__ import annotations

from mastarr.parser.common import IGNORE_CASE, RegexReplace, group_value, net_regex, try_parse_int
from mastarr.parser.tv.qualities import remove_file_extension

# ParserCommon.cs
PRE_SUBSTITUTION_REGEX: list[RegexReplace] = [
    # Korean series without season number, replace with S01Exxx and remove airdate
    RegexReplace(r"\.E(\d{2,4})\.\d{6}\.(.*-(F1RST|NEXT))$", ".S01E$1.$2"),
    # Some Chinese anime releases contain both English and Chinese titles, remove the Chinese title and replace with normal anime pattern
    RegexReplace(r"^\[(?:(?<subgroup>[^\]]+?)(?:[一-鿌]+)?)\]\[(?<title>[^\]]+?)(?:\s(?<chinesetitle>[一-鿌][^\]]*?))\]\[(?:(?:[一-鿌]+?)?(?<episode>\d{1,4})(?:[一-鿌]+?)?)\]", "[${subgroup}] ${title} - ${episode} - "),
    # Chinese LoliHouse/ZERO/Lilith-Raws/Skymoon-Raws/orion origin releases don't use the expected brackets, normalize using brackets
    RegexReplace(r"^\[(?<subgroup>[^\]]*?(?:LoliHouse|ZERO|Lilith-Raws|Skymoon-Raws|orion origin)[^\]]*?)\](?<title>[^\[\]]+?)(?: - (?<episode>[0-9-]+)\s*|\[第?(?<episode>[0-9]+(?:-[0-9]+)?)话?(?:END|完)?\])\[", "[${subgroup}][${title}][${episode}]["),
    # Most Chinese anime releases contain additional brackets/separators for chinese and non-chinese titles, remove junk first and if it has S0x as season number, convert it to Sx
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s?★[^\[ -]+\s?)?\[?(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\]\[|\s*[_/·]\s*)){0,2}(?<title>[^\[\]]+?)(?:\s(?:S?(?<!\d+)((0)(?<season>\d)|(?<season>[1-9]\d))(?!\d+)))\]?(?:\[\d{4}\])?\[第?(?<episode>[0-9]+(?:-[0-9]+)?)(?:话|集)?(?: ?END|完| ?Fin)?\]", "[${subgroup}] ${title} S${season} - ${episode} "),
    # Some Chinese releases don't include a separation between Chinese and English titles within the same bracketed group
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\]\[(?<chinesetitle>(?<![^a-zA-Z0-9])[^a-zA-Z0-9]+)(?<title>[^\]]+?)\](?:\[\d{4}\])?\[第?(?<episode>[0-9]+(?:-[0-9]+)?)(?:话|集)?(?: ?END|完| ?Fin)?\]", "[${subgroup}] ${title} - ${episode} "),
    # Chinese season packs, that may not actually have the full season so treated as multi-episode
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s?★[^\[ -]+\s?)?\[?(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\]\[|\s*[_/·]\s*)){0,2}(?<title>[^\]]+?)\]?(?:\[\d{4}\])?\[(?:第|全)?(?<episode>[0-9]{1,4}-[0-9]{1,4})(?:话|集)?\](?:\[(?<language>.+?)\+.+?\])[_. ](?<title>.+?)S(?<season>[0-9]{1,2})(?<rest>.+?)$", "${title}S${season}E${episode}.${language}${rest}"),
    # Chinese season packs, that actually have the full season so treated as multi-episode
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s?★[^\[ -]+\s?)?\[?(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\]\[|\s*[_/·]\s*)){0,2}(?<title>[^\]]+?)\]?(?:\[\d{4}\])?\[(?:全)?(?<episode>[0-9]{1,4})(?:话|集)?\](?:\[(?<language>.+?)\+.+?\])[_. ](?<title>.+?)S(?<season>[0-9]{1,2})(?<rest>.+?)$", "${title}S${season}.${language}${rest}"),
    # Most Chinese anime releases contain additional brackets/separators for chinese and non-chinese titles, remove junk and replace with normal anime pattern
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s?★[^\[ -]+\s?)?\[?(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\]\[|\s*[_/·]\s*)){0,2}(?<title>[^\]]+?)\]?(?:\[\d{4}\])?\[第?(?<episode>[0-9]{1,4}(?:-[0-9]{1,4})?)(?:话|集)?(?: ?END|完| ?Fin)?\]", "[${subgroup}] ${title} - ${episode} "),
    # Some Chinese anime releases contain both Chinese and English titles, remove the Chinese title first and if it has S0x as season number, convert it to Sx
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s)(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\s/\s))(?<title>[^\[\]]+?)(?:\s(?:S?(?<!\d+)((0)(?<season>\d)|(?<season>[1-9]\d))(?!\d+)))(?:[- ]+)(?<episode>[0-9]+(?:-[0-9]+)?)话?(?:END|完)?", "[${subgroup}] ${title} S${season} - ${episode} "),
    # Some Chinese anime releases contain both English and Chinese titles, remove the Chinese title and replace with normal anime pattern
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s)(?:(?<title>[^\]]+?)(?:\s/\s))(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:[- ]+)(?<episode>[0-9]+(?:-[0-9]+)?(?![a-z]))话?(?:END|完)?", "[${subgroup}] ${title} - ${episode} "),
    # Some Chinese anime releases contain both Chinese and English titles, remove the Chinese title and replace with normal anime pattern
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s)(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\s/\s))(?<title>[^\]]+?)(?:[- ]+)(?<episode>[0-9]+(?:-[0-9]+)?(?![a-z]))话?(?:END|完)?", "[${subgroup}] ${title} - ${episode} "),
    # GM-Team releases with lots of square brackets
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:(?<chinesubgroup>\[(?=[^\]]*?[一-鿌])[^\]]*\])+)\[(?<title>[^\]]+?)\](?<junk>\[[^\]]+\])*\[(?<episode>[0-9]+(?:-[0-9]+)?)( END| Fin)?\]", "[${subgroup}] ${title} - ${episode} "),
    # Some Chinese anime releases contain both Chinese and English titles separated by | instead of /, remove the Chinese title and replace with normal anime pattern
    RegexReplace(r"^\[(?<subgroup>[^\]]+)\](?:\s)(?:(?<chinesetitle>(?=[^\]]*?[一-鿌])[^\]]*?)(?:\s\|\s))(?<title>[^\]]+?)(?:[- ]+)(?<episode>[0-9]+(?:-[0-9]+)?(?![a-z]))话?(?:END|完)?", "[${subgroup}] ${title} - ${episode} "),
    # Spanish releases with information in brackets
    RegexReplace(r"^(?<title>.+?(?=[ ._-]\()).+?\((?<year>\d{4})\/(?<info>S[^\/]+)", "${title} (${year}) - ${info} "),
]

PATH_PRE_SUBSTITUTION_REGEX: list[RegexReplace] = [
    # Season and episode number separated by a space (S02 01)
    RegexReplace(r"(?<separator>^|[-_. ])S(?<season>(?<!\d+)\d{1,2}(?!\d+)) (?<episode>(?<!\d+)\d{1,2}(?!\d+))(?!\d+)", "${separator}S${season}E${episode}", IGNORE_CASE),
]

# Valid TLDs http://data.iana.org/TLD/tlds-alpha-by-domain.txt
WEBSITE_PREFIX_REGEX = RegexReplace(
    r"^(?:(?:\[|\()\s*)?(?:www\.)?[-a-z0-9-]{1,256}\.(?<!Naruto-Kun\.)(?:[a-z]{2,6}\.[a-z]{2,6}|xn--[a-z0-9-]{4,}|[a-z]{2,})\b(?:\s*(?:\]|\))|[ -]{2,})[ -]*",
    "",
    IGNORE_CASE,
)

WEBSITE_POSTFIX_REGEX = RegexReplace(
    r"(?:\[\s*)?(?:www\.)?[-a-z0-9-]{1,256}\.(?:xn--[a-z0-9-]{4,}|[a-z]{2,6})\b(?:\s*\])$", "", IGNORE_CASE
)

CLEAN_TORRENT_SUFFIX_REGEX = RegexReplace(r"\[(?:ettv|rartv|rarbg|cttv|publichd)\]$", "", IGNORE_CASE)

# ReleaseGroupParser.cs
RELEASE_GROUP_REGEX = net_regex(
    r"-(?<releasegroup>[A-Za-zÀ-ÖØ-öø-ÿ0-9]+(?<part2>-[A-Za-zÀ-ÖØ-öø-ÿ0-9]+)?(?!.+?(?:HDTV|SDTV|480p|576p|720p|1080p|2160p)))(?<!(?:HDTV|SDTV|WEB-DL|Blu-Ray|480p|576p|720p|1080p|2160p|DTS-HD|DTS-X|DTS-MA|DTS-ES|-ES|-EN|-CAT|-GER|-FRA|-FRE|-ITA|\d{1,2}-bit|[ ._]\d{4}-\d{2}|-\d{2})(?:\k<part2>)?)(?:\b|[-._ ]|$)|[-._ ]\[(?<releasegroup>[A-Za-zÀ-ÖØ-öø-ÿ0-9]+)\]$",
    IGNORE_CASE,
)

INVALID_RELEASE_GROUP_REGEX = net_regex(r"^([se]\d+|[0-9a-f]{8})$", IGNORE_CASE)

ANIME_RELEASE_GROUP_REGEX = net_regex(r"^(?:\[(?<subgroup>(?!\s).+?(?<!\s))\](?:_|-|\s|\.)?)", IGNORE_CASE)

# Handle Exception Release Groups that don't follow -RlsGrp; Manual List
# name only...be very careful with this last; high chance of false positives
EXCEPTION_RELEASE_GROUP_REGEX_EXACT = net_regex(
    r"(?:(?<releasegroup>Fight-BB|VARYG|E\.N\.D|KRaLiMaRKo|BluDragon|DarQ|KCRT|BEN[_. ]THE[_. ]MEN|TAoE|QxR|Vialle)\b)",
    IGNORE_CASE,
)

# groups whose releases end with RlsGroup) or RlsGroup]
EXCEPTION_RELEASE_GROUP_REGEX = net_regex(
    r"(?<=[._ \[])(?<releasegroup>(Joy|ImE|UTR|t3nzin|Anime Time|Project Angel|Hakata Ramen|HONE|Vyndros|SEV|Garshasp|Kappa|Natty|RCVR|SAMPA|YOGI|r00t|EDGE2020|Celdra)(?=\]|\)))",
    IGNORE_CASE,
)

CLEAN_RELEASE_GROUP_REGEX = RegexReplace(
    r"^(.*?[-._ ](S\d+E\d+)[-._ ])|(-(RP|1|NZBGeek|\[N-Z-B\]|Obfuscated|Scrambled|sample|Pre|postbot|xpost|Rakuv[a-z0-9]*|WhiteRev|BUYMORE|AsRequested|AlternativeToRequested|GEROV|Z0iDS3N|Chamele0n|4P|4Planet|AlteZachen|RePACKPOST))+$",
    "",
    IGNORE_CASE,
)


def parse_release_group(title: str) -> str | None:
    title = title.strip()
    title = remove_file_extension(title)
    for replace in PRE_SUBSTITUTION_REGEX:
        matched, title = replace.try_replace(title)
        if matched:
            break

    title = WEBSITE_PREFIX_REGEX.replace(title)
    title = CLEAN_TORRENT_SUFFIX_REGEX.replace(title)

    anime_match = ANIME_RELEASE_GROUP_REGEX.search(title)
    if anime_match is not None:
        return group_value(anime_match, "subgroup")

    title = CLEAN_RELEASE_GROUP_REGEX.replace(title)

    exception = list(EXCEPTION_RELEASE_GROUP_REGEX.finditer(title))
    if exception:
        return group_value(exception[-1], "releasegroup")

    exact = list(EXCEPTION_RELEASE_GROUP_REGEX_EXACT.finditer(title))
    if exact:
        return group_value(exact[-1], "releasegroup")

    matches = list(RELEASE_GROUP_REGEX.finditer(title))
    if matches:
        group = group_value(matches[-1], "releasegroup")
        if try_parse_int(group) is not None:
            return None
        if INVALID_RELEASE_GROUP_REGEX.search(group):
            return None
        return group

    return None
