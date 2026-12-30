"""Definitions: every Prowlarr definition in reference/Indexers loads unchanged, and the definition store (package update,
custom definitions, blocklist) behaves as Prowlarr's IndexerDefinitionUpdateService."""

from __future__ import annotations

import asyncio
import io
import zipfile
from pathlib import Path

import httpx
import pytest

from mastarr.indexers.cardigann import definition, indexer, settings, store

REFERENCE = Path(__file__).resolve().parents[4] / "reference" / "Indexers" / "definitions"
REFERENCE_FILES = sorted((REFERENCE / "v11").glob("*.yml")) + sorted((REFERENCE / "v12").glob("*.yml")) if REFERENCE.is_dir() else []


@pytest.mark.skipif(not REFERENCE_FILES, reason="reference/Indexers isn't checked out")
def test_every_reference_definition_loads_unchanged() -> None:
    failures = []
    for path in REFERENCE_FILES:
        try:
            d = definition.parse(path.read_text(encoding="utf-8"), path.stem)
            indexer.search_caps(d)
            indexer.build_categories(d)
            indexer.python_encoding(d.encoding)
            assert d.search.paths, "no search paths"
            assert d.search.fields, "no fields"
        except Exception as e:  # noqa: BLE001 - collect them all
            failures.append(f"{path.parent.name}/{path.name}: {e}")
    assert failures == []
    assert len(REFERENCE_FILES) > 500


@pytest.mark.skipif(not REFERENCE_FILES, reason="reference/Indexers isn't checked out")
def test_every_reference_definition_gets_a_settings_form(config_dir: Path) -> None:
    folder = store.definitions_dir()
    folder.mkdir(parents=True)
    for path in REFERENCE_FILES:  # v12 overrides v11, as the package does
        (folder / path.name).write_bytes(path.read_bytes())
    store.clear_cache()
    listed = store.all_definitions()
    assert {d.file for d in listed}.isdisjoint(store.BLOCKLIST)
    for info in listed:
        model = settings.settings_model(info.file)
        settings.json_schema(model)
        model(definition_file=info.file)  # every default is valid
    store.clear_cache()


def test_yaml_is_read_as_yamldotnet_reads_it() -> None:
    d = definition.parse(
        """
id: x
name: X
links: [https://x.test/]
testlinktorrent: false
caps:
  modes: {search: [q]}
search:
  path: browse.php
  inputs: {empty: , page: 1}
  rows: {selector: tr, after: 2, missingAttributeEqualsNoResults: yes}
  fields:
    title: {selector: a}
    title: {selector: b}
    size: {text: 1, optional: true}
""",
        "x",
    )
    assert d.test_link_torrent is True  # YamlDotNet matches `testLinkTorrent` exactly
    assert d.encoding == "UTF-8" and [s.name for s in d.settings or []] == ["username", "password"]
    assert [p.path for p in d.search.paths] == ["browse.php"]
    assert d.search.inputs == {"empty": None, "page": "1"}
    assert (d.search.rows.after, d.search.rows.missing_attribute_equals_no_results) == (2, True)
    assert [(k, b.selector or b.text) for k, b in d.search.fields] == [("title", "a"), ("title", "b"), ("size", "1")]


def _package(**files: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


MINIMAL = "id: {id}\nname: {name}\nlinks: [https://{id}.test/]\ncaps:\n  modes: {{search: [q]}}\nsearch:\n  path: /\n  rows: {{selector: tr}}\n  fields: {{title: {{selector: a}}}}\n"


def test_package_update_custom_definitions_and_blocklist(config_dir: Path) -> None:
    package = _package(
        **{
            "alpha.yml": MINIMAL.format(id="alpha", name="Alpha"),
            "nested/beta.yml": MINIMAL.format(id="beta", name="Beta"),
            "torrentleech.yml": MINIMAL.format(id="torrentleech", name="TorrentLeech"),
            "../escape.yml": MINIMAL.format(id="escape", name="Escape"),
            "README.md": "not a definition",
        }
    )
    store.transport = httpx.MockTransport(lambda request: httpx.Response(200, content=package))
    try:
        assert asyncio.run(store.update_definitions()) == 4
    finally:
        store.transport = None
    folder = store.definitions_dir()
    assert sorted(p.name for p in folder.glob("*.yml")) == ["alpha.yml", "beta.yml", "escape.yml", "torrentleech.yml"]
    assert not (config_dir / "escape.yml").exists()

    custom = store.custom_dir()
    custom.mkdir()
    (custom / "gamma.yml").write_text(MINIMAL.format(id="gamma", name="Gamma"), encoding="utf-8")
    (custom / "alpha.yml").write_text(MINIMAL.format(id="alpha", name="Alpha Custom"), encoding="utf-8")  # an official one wins
    (custom / "broken.yml").write_text("id: [unclosed", encoding="utf-8")
    listed = store.all_definitions()
    assert [(d.file, d.name, d.custom) for d in listed] == [("alpha", "Alpha", False), ("beta", "Beta", False), ("escape", "Escape", False), ("gamma", "Gamma", True)]
    assert store.get_definition("gamma").name == "Gamma"
    with pytest.raises(store.DefinitionNotFound):
        store.get_definition("../alpha")
    store.clear_cache()
