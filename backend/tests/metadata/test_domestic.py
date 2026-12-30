"""Discover's "Domestic only": made in the metadata country, from stored origin countries, the result's, or the
original language when neither is known yet."""

from __future__ import annotations

from mastarr.metadata import mapping
from mastarr.metadata.discover import domestic


def test_origin_countries_from_tmdb_details() -> None:
    assert mapping.origin_countries({"origin_country": ["us"]}) == ["US"]
    assert mapping.origin_countries({"production_countries": [{"iso_3166_1": "IN"}, {"iso_3166_1": "GB"}]}) == ["IN", "GB"]
    assert mapping.origin_countries({}) == []


def test_spoken_languages_from_tmdb_details() -> None:
    movie = {"spoken_languages": [{"iso_639_1": "de", "english_name": "German"}, {"iso_639_1": "pl"}, {"iso_639_1": ""}]}
    assert mapping.spoken_languages(movie) == ["de", "pl"]
    assert mapping.spoken_languages({"spoken_languages": [{"iso_639_1": "ko"}], "languages": ["ko", "en"]}) == ["ko", "en"]  # a series
    assert mapping.spoken_languages({}) == []


def test_domestic() -> None:
    assert domestic("US", {"origin_countries": ["US", "GB"]})
    assert not domestic("US", {"origin_countries": ["IN"], "original_language": "en"})  # countries win over language
    assert not domestic("US", None, {"origin_country": ["KR"]})
    assert not domestic("US", None, {"original_language": "te"})  # not stored yet: by language
    assert domestic("US", None, {"original_language": "en"})
    assert domestic("ZZ", None, {"original_language": "xx"})  # no known language for the country: kept
