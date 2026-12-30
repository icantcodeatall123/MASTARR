"""What Mastarr shows about a release before the decision engine exists: media type, parsed quality,
release group, languages and the Radarr/Sonarr indexer flags. Shared by search results and grabs.
"""

from __future__ import annotations

from typing import Any

from mastarr.indexers.release import ReleaseInfo, flag_names
from mastarr.parser.movie import parser as movie_parser
from mastarr.parser.movie import qualities as movie_qualities
from mastarr.parser.movie import quality_parser as movie_quality_parser
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv import qualities as tv_qualities
from mastarr.parser.tv import quality_parser as tv_quality_parser

_MOVIE_WEIGHTS = {d.quality.id: d.weight for d in movie_qualities.DEFAULT_QUALITY_DEFINITIONS}
_TV_WEIGHTS = {d.quality.id: d.weight for d in tv_qualities.DEFAULT_QUALITY_DEFINITIONS}


def guess_media_type(release: ReleaseInfo, requested: str | None) -> str:
    if requested in ("movie", "tv"):
        return requested
    cats = release.categories
    if any(5000 <= c < 6000 for c in cats):
        return "tv"
    if any(2000 <= c < 3000 for c in cats):
        return "movie"
    return "tv" if tv_parser.parse_title(release.title) is not None and movie_parser.parse_movie_title(release.title) is None else "movie"


def describe_release(release: ReleaseInfo, requested_type: str | None = None) -> dict[str, Any]:
    media_type = guess_media_type(release, requested_type)
    languages: list[str] = []
    release_group = None
    if media_type == "movie":
        parsed = movie_parser.parse_movie_title(release.title)
        quality = parsed.quality if parsed and parsed.quality else movie_quality_parser.parse_quality(release.title)
        if parsed:
            languages = [lang.name for lang in parsed.languages]
            release_group = parsed.release_group
        weight = _MOVIE_WEIGHTS.get(quality.quality.id, 0)
        flags = flag_names(release.movie_flags())
    else:
        parsed_tv = tv_parser.parse_title(release.title)
        quality = parsed_tv.quality if parsed_tv and parsed_tv.quality else tv_quality_parser.parse_quality(release.title)
        if parsed_tv:
            languages = [lang.name for lang in parsed_tv.languages]
            release_group = parsed_tv.release_group
        weight = _TV_WEIGHTS.get(quality.quality.id, 0)
        flags = flag_names(release.tv_flags())
    return {
        "media_type": media_type,
        "quality": quality.to_dict(),
        "quality_weight": weight,
        "release_group": release_group,
        "languages": languages,
        "flags": flags,
    }
