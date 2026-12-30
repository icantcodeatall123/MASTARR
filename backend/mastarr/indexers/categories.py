"""Torznab categories and tracker category mapping.

Ported from Prowlarr src/NzbDrone.Core/Indexers/{IndexerCategory,CategoryMapping,IndexerCapabilitiesCategories}.cs.
The standard category table lives in `newznab_categories` (generated).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from mastarr.parser.common import distinct, is_null_or_whitespace, try_parse_int


class IndexerCategory:
    """Prowlarr IndexerCategory: equality and hashing use the id only."""

    __slots__ = ("id", "name", "description", "sub_categories")

    def __init__(self, id: int, name: str = "", description: str | None = None) -> None:  # noqa: A002
        self.id = id
        self.name = name
        self.description = description
        self.sub_categories: list[IndexerCategory] = []

    def contains(self, cat: IndexerCategory) -> bool:
        return self == cat or cat in self.sub_categories

    def copy_without_sub_categories(self) -> IndexerCategory:
        return IndexerCategory(self.id, self.name)

    def to_dict(self) -> dict[str, object]:
        return {"id": self.id, "name": self.name, "sub_categories": [c.to_dict() for c in self.sub_categories]}

    def __eq__(self, other: object) -> bool:
        return isinstance(other, IndexerCategory) and other.id == self.id

    def __hash__(self) -> int:
        return self.id

    def __repr__(self) -> str:
        return f"IndexerCategory({self.id}, {self.name!r})"


# Imported after IndexerCategory exists: the generated table builds IndexerCategory instances.
from mastarr.indexers import newznab_categories as std  # noqa: E402


@dataclass(frozen=True)
class CategoryMapping:
    tracker_category: str
    tracker_category_desc: str | None
    newznab_category: int


@dataclass
class IndexerCapabilitiesCategories:
    _category_mapping: list[CategoryMapping] = field(default_factory=list)
    _torznab_category_tree: list[IndexerCategory] = field(default_factory=list)

    def get_tracker_categories(self) -> list[str]:
        return distinct([m.tracker_category for m in self._category_mapping if m.newznab_category < 100000])

    def get_torznab_category_tree(self, sorted_: bool = False) -> list[IndexerCategory]:
        if not sorted_:
            return self._torznab_category_tree
        # first torznab categories ordered by id and then custom cats ordered by name
        tree = []
        for c in self._torznab_category_tree:
            new_cat = IndexerCategory(c.id, c.name)
            new_cat.sub_categories.extend(sorted(c.sub_categories, key=lambda x: x.id))
            tree.append(new_cat)
        return sorted(tree, key=lambda x: "zzz" + x.name if x.id >= 100000 else str(x.id))

    def get_torznab_category_list(self, sorted_: bool = False) -> list[IndexerCategory]:
        flat: list[IndexerCategory] = []
        for cat in self.get_torznab_category_tree(sorted_):
            flat.append(cat.copy_without_sub_categories())
            flat.extend(cat.sub_categories)
        return flat

    def add_category_mapping(self, tracker_category: str | int, torznab_category: IndexerCategory, tracker_category_desc: str | None = None) -> None:
        tracker_category = str(tracker_category)
        self._category_mapping.append(CategoryMapping(tracker_category, tracker_category_desc, torznab_category.id))
        self._add_torznab_category_tree(torznab_category)

        if tracker_category_desc is None:
            return

        # create custom cats (1:1 categories) if trackerCategoryDesc is defined
        # - if trackerCategory is "integer" we use that number to generate custom category id
        # - if trackerCategory is "string" we compute a hash to generate fixed integer id for the custom category
        tracker_category_int = try_parse_int(tracker_category)
        if tracker_category_int is None:
            hashed = hashlib.sha1(tracker_category.encode("utf-8")).digest()  # noqa: S324
            tracker_category_int = int.from_bytes(hashed[:2], "little")  # BitConverter.ToUInt16
        custom_cat = IndexerCategory(tracker_category_int + 100000, tracker_category_desc)
        self._category_mapping.append(CategoryMapping(tracker_category, tracker_category_desc, custom_cat.id))
        self._add_torznab_category_tree(custom_cat)

    def map_torznab_caps_to_trackers(self, query_categories: list[int] | None, map_children_cats_to_parent: bool = False) -> list[str]:
        expanded = self.expand_torznab_query_categories(query_categories, map_children_cats_to_parent)
        return distinct([m.tracker_category for m in self._category_mapping if m.newznab_category in expanded])

    def map_tracker_cat_to_newznab(self, value: str | None) -> list[IndexerCategory]:
        if is_null_or_whitespace(value):
            return []
        return [
            _std_or_bare(m.newznab_category)
            for m in self._category_mapping
            if not is_null_or_whitespace(m.tracker_category) and m.tracker_category.casefold() == value.casefold()  # type: ignore[union-attr]
        ]

    def map_tracker_cat_desc_to_newznab(self, desc: str | None) -> list[IndexerCategory]:
        if is_null_or_whitespace(desc):
            return []
        return [
            _std_or_bare(m.newznab_category)
            for m in self._category_mapping
            if not is_null_or_whitespace(m.tracker_category_desc) and m.tracker_category_desc.casefold() == desc.casefold()  # type: ignore[union-attr]
        ]

    def supported_categories(self, categories: list[int] | None) -> list[int]:
        if not categories:
            return []
        all_categories = self._torznab_category_tree + [s for c in self._torznab_category_tree for s in c.sub_categories]
        return [c.id for c in all_categories if c.id in categories]

    def expand_torznab_query_categories(self, query_categories: list[int] | None, map_children_cats_to_parent: bool = False) -> list[int]:
        expanded: list[int] = []
        if query_categories is None:
            return expanded
        for query_category in query_categories:
            expanded.append(query_category)
            if query_category >= 100000:
                continue
            parent_cat = next((c for c in self._torznab_category_tree if c.id == query_category), None)
            if parent_cat is not None:
                # if it's parent cat we add all the children
                expanded.extend(c.id for c in parent_cat.sub_categories)
            elif map_children_cats_to_parent:
                # if it's child cat and mapChildrenCatsToParent is enabled we add the parent
                probe = IndexerCategory(query_category, "")
                parent_cat = next((c for c in self._torznab_category_tree if c.contains(probe)), None)
                if parent_cat is not None:
                    expanded.append(parent_cat.id)
        return distinct(expanded)

    def _add_torznab_category_tree(self, torznab_category: IndexerCategory) -> None:
        tree = self._torznab_category_tree
        if torznab_category in std.PARENT_CATS:
            # parent cat
            if torznab_category not in tree:
                tree.append(torznab_category.copy_without_sub_categories())
            return

        # child or custom cat
        parent_cat = next((c for c in std.PARENT_CATS if c.contains(torznab_category)), None)
        if parent_cat is None and 1000 < torznab_category.id < 10000:
            # custom cat in a standard range
            parent_cat = next((c for c in std.PARENT_CATS if c.id // 1000 == torznab_category.id // 1000), None)
        if parent_cat is None:
            tree.append(torznab_category)
            return
        node_cat = next((c for c in tree if c == parent_cat), None)
        if node_cat is not None:
            if not node_cat.contains(torznab_category):
                node_cat.sub_categories.append(torznab_category)
        else:
            node_cat = parent_cat.copy_without_sub_categories()
            node_cat.sub_categories.append(torznab_category)
            tree.append(node_cat)


def _std_or_bare(category_id: int) -> IndexerCategory:
    return next((n for n in std.ALL_CATS if n.id == category_id), None) or IndexerCategory(category_id)
