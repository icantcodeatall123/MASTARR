"""Prowlarr IndexerTests/IndexerCapabilitiesCategoriesFixture, plus the TorrentLeech mapping."""

from __future__ import annotations

import pytest

from mastarr.indexers import newznab_categories as std
from mastarr.indexers import torrentleech
from mastarr.indexers.categories import IndexerCapabilitiesCategories


@pytest.fixture
def subject() -> IndexerCapabilitiesCategories:
    return IndexerCapabilitiesCategories()


def test_should_support_parent_if_child_mapping(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    assert len(subject.supported_categories([2000])) == 1


def test_should_support_category_if_mapped(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    assert len(subject.supported_categories([2030])) == 1


def test_should_not_support_category_if_not_mapped(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    assert len(subject.supported_categories([2040])) == 0


def test_should_get_tracker_category_list(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    subject.add_category_mapping(2, std.MoviesHD, "Filme HD")
    supported = subject.get_tracker_categories()
    assert len(supported) == 2
    assert supported[0] == "1"


def test_should_get_category_by_tracker_id(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    subject.add_category_mapping(2, std.MoviesHD, "Filme HD")
    supported = subject.map_tracker_cat_to_newznab(str(2))
    assert len(supported) == 2
    assert supported[0].id == std.MoviesHD.id


def test_should_get_category_by_tracker_desc(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping(1, std.MoviesSD, "Filme SD")
    subject.add_category_mapping(2, std.MoviesHD, "Filme HD")
    supported = subject.map_tracker_cat_desc_to_newznab("Filme HD")
    assert len(supported) == 2
    assert supported[0].id == std.MoviesHD.id


def test_string_tracker_category_gets_a_hashed_custom_id(subject: IndexerCapabilitiesCategories) -> None:
    subject.add_category_mapping("hd-movies", std.MoviesHD, "HD Movies")
    custom = [c for c in subject.get_torznab_category_list() if c.id >= 100000]
    assert len(custom) == 1 and 100000 <= custom[0].id < 165536


def test_torrentleech_maps_movie_categories_to_tracker_ids() -> None:
    mapped = torrentleech.CATEGORIES.map_torznab_caps_to_trackers([2000])
    assert mapped == ["8", "9", "11", "37", "43", "14", "12", "13", "47", "15", "29", "36"]
    assert torrentleech.CATEGORIES.map_torznab_caps_to_trackers([5040]) == ["32"]


def test_torrentleech_tracker_category_maps_to_standard_and_custom() -> None:
    assert [c.id for c in torrentleech.CATEGORIES.map_tracker_cat_to_newznab("32")] == [5040, 100032]
