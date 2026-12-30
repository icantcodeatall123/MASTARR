"""Ported from Radarr: src/NzbDrone.Core/Parser/ReleaseGroupParser.cs and ParserCommon.cs."""

from __future__ import annotations

from mastarr.parser.common import IGNORE_CASE, RegexReplace, group_value, net_regex, try_parse_int
from mastarr.parser.movie.qualities import remove_file_extension

# ParserCommon.cs
PRE_SUBSTITUTION_REGEX: list[RegexReplace] = []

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
    r"-(?<releasegroup>[a-z0-9]+(?<part2>-[a-z0-9]+)?(?!.+?(?:480p|576p|720p|1080p|2160p)))(?<!(?:WEB-(DL|Rip)|Blu-Ray|480p|576p|720p|1080p|2160p|DTS-HD|DTS-X|DTS-MA|DTS-ES|-ES|-EN|-CAT|-ENG|-JAP|-GER|-FRA|-FRE|-ITA|-HDRip|\d{1,2}-bit|[ ._]\d{4}-\d{2}|-\d{2}|tmdb(id)?-(?<tmdbid>\d+)|(?<imdbid>tt\d{7,8}))(?:\k<part2>)?)(?:\b|[-._ ]|$)|[-._ ]\[(?<releasegroup>[a-z0-9]+)\]$",
    IGNORE_CASE,
)

INVALID_RELEASE_GROUP_REGEX = net_regex(r"^([se]\d+|[0-9a-f]{8})$", IGNORE_CASE)

ANIME_RELEASE_GROUP_REGEX = net_regex(r"^(?:\[(?<subgroup>(?!\s).+?(?<!\s))\](?:_|-|\s|\.)?)", IGNORE_CASE)

# Handle Exception Release Groups that don't follow -RlsGrp; Manual List
# name only...be very careful with this last; high chance of false positives
EXCEPTION_RELEASE_GROUP_REGEX_EXACT = net_regex(
    r"\b(?<releasegroup>KRaLiMaRKo|E\.N\.D|D\-Z0N3|Koten_Gars|BluDragon|ZØNEHD|HQMUX|VARYG|YIFY|YTS(.(MX|LT|AG))?|TMd|Eml HDTeam|LMain|DarQ|BEN THE MEN|TAoE|QxR|126811)\b",
    IGNORE_CASE,
)

# groups whose releases end with RlsGroup) or RlsGroup]
EXCEPTION_RELEASE_GROUP_REGEX = net_regex(
    r"(?<=[._ \[])(?<releasegroup>(Silence|afm72|Panda|Ghost|MONOLITH|Tigole|Joy|ImE|UTR|t3nzin|Anime Time|Project Angel|Hakata Ramen|HONE|GiLG|Vyndros|SEV|Garshasp|Kappa|Natty|RCVR|SAMPA|YOGI|r00t|EDGE2020|RZeroX|FreetheFish|Anna|Bandi|Qman|theincognito|HDO|DusIctv|DHD|CtrlHD|-ZR-|ADC|XZVN|RH|Kametsu|Celdra)(?=\]|\)))",
    IGNORE_CASE,
)

CLEAN_RELEASE_GROUP_REGEX = RegexReplace(
    r"(-(RP|1|NZBGeek|Obfuscated|Obfuscation|Scrambled|sample|Pre|postbot|xpost|Rakuv[a-z0-9]*|WhiteRev|BUYMORE|AsRequested|AlternativeToRequested|GEROV|Z0iDS3N|Chamele0n|4P|4Planet|AlteZachen|RePACKPOST))+$",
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

    exact = list(EXCEPTION_RELEASE_GROUP_REGEX_EXACT.finditer(title))
    if exact:
        return group_value(exact[-1], "releasegroup")

    exception = list(EXCEPTION_RELEASE_GROUP_REGEX.finditer(title))
    if exception:
        return group_value(exception[-1], "releasegroup")

    matches = list(RELEASE_GROUP_REGEX.finditer(title))
    if matches:
        group = group_value(matches[-1], "releasegroup")
        if try_parse_int(group) is not None:
            return None
        if INVALID_RELEASE_GROUP_REGEX.search(group):
            return None
        return group

    return None
