"""Cardigann definition files, read as Prowlarr reads them.

Ported from Prowlarr src/NzbDrone.Core/Indexers/Definitions/Cardigann/CardigannDefinition.cs (the YAML classes) and
IndexerVersions/IndexerDefinitionUpdateService.cs (the YamlDotNet settings: camelCase keys, unknown keys ignored;
CleanIndexerDefinition). Scalars stay strings, as YamlDotNet hands them to string properties, and a `fields` mapping
keeps repeated keys in order (Prowlarr's KeyValuePairList).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import regex
import yaml

_Loader: type = getattr(yaml, "CBaseLoader", yaml.BaseLoader)


class DefinitionError(ValueError):
    pass


class Mapping(dict):
    """A YAML mapping; `pairs` keeps every key in order, repeated ones included."""

    pairs: list[tuple[Any, Any]]


class _DefinitionLoader(_Loader):  # type: ignore[misc, valid-type]
    def construct_scalar(self, node: yaml.ScalarNode) -> str | None:  # type: ignore[override]
        value = super().construct_scalar(node)
        # YamlDotNet reads a plain empty, ~ or null scalar as null (plain style is None, or "" from the C parser)
        if not node.style and value in ("", "~", "null", "Null", "NULL"):
            return None
        return value

    def construct_mapping(self, node: yaml.MappingNode, deep: bool = False) -> Mapping:  # type: ignore[override]
        result = Mapping()
        result.pairs = []
        for key_node, value_node in node.value:
            key = self.construct_object(key_node, deep=True)
            value = self.construct_object(value_node, deep=True)
            result.pairs.append((key, value))
            result[key] = value
        return result


def load_yaml(text: str) -> Any:
    return yaml.load(text, Loader=_DefinitionLoader)  # noqa: S506 - a base loader: scalars, lists and maps only


# -- scalar conversion (YamlDotNet's ScalarNodeDeserializer) ------------------------------------------------------------

_TRUE = regex.compile(r"^(true|y|yes|on)$", regex.IGNORECASE)
_FALSE = regex.compile(r"^(false|n|no|off)$", regex.IGNORECASE)


def _str(value: Any) -> str | None:
    if value is None or isinstance(value, str):
        return value
    raise DefinitionError(f"Expected a scalar, got {type(value).__name__}")


def _bool(value: Any, default: bool = False) -> bool:
    if value is None:
        return default
    text = _str(value) or ""
    if _TRUE.match(text):
        return True
    if _FALSE.match(text):
        return False
    raise DefinitionError(f"Invalid boolean {text!r}")


def _int(value: Any, default: int = 0) -> int:
    return default if value is None else int(_str(value))  # type: ignore[arg-type]


def _float(value: Any) -> float | None:
    return None if value is None else float(_str(value))  # type: ignore[arg-type]


def _list(value: Any) -> list[Any] | None:
    if value is None:
        return None
    if not isinstance(value, list):
        raise DefinitionError(f"Expected a list, got {type(value).__name__}")
    return value


def _str_list(value: Any) -> list[str] | None:
    items = _list(value)
    return None if items is None else [s for s in (_str(v) for v in items) if s is not None]


def _map(value: Any) -> Mapping | None:
    if value is None:
        return None
    if not isinstance(value, dict):
        raise DefinitionError(f"Expected a mapping, got {type(value).__name__}")
    return value  # type: ignore[return-value]


def _str_map(value: Any) -> dict[str, str | None] | None:
    m = _map(value)
    return None if m is None else {str(k): _str(v) for k, v in m.items()}


def _list_map(value: Any) -> dict[str, list[str]] | None:
    m = _map(value)
    return None if m is None else {str(k): _str_list(v) or [] for k, v in m.items()}


# -- the definition classes ------------------------------------------------------------------------------------------------


@dataclass
class SettingsField:
    name: str
    type: str | None = None
    label: str | None = None
    default: str | None = None
    defaults: list[str] | None = None
    options: dict[str, str | None] | None = None

    @classmethod
    def read(cls, d: Any) -> SettingsField:
        d = _map(d) or {}
        return cls(_str(d.get("name")) or "", _str(d.get("type")), _str(d.get("label")), _str(d.get("default")), _str_list(d.get("defaults")), _str_map(d.get("options")))


@dataclass
class Filter:
    name: str
    args: Any = None

    @classmethod
    def read_all(cls, value: Any) -> list[dict[str, Any]] | None:
        """FilterBlock list, kept as {name, args} dicts for the filter functions."""
        items = _list(value)
        if items is None:
            return None
        return [{"name": _str((_map(f) or {}).get("name")) or "", "args": (_map(f) or {}).get("args")} for f in items]


@dataclass
class SelectorBlock:
    selector: str | None = None
    optional: bool = False
    default: str | None = None
    text: str | None = None
    attribute: str | None = None
    remove: str | None = None
    filters: list[dict[str, Any]] | None = None
    case: dict[str, str | None] | None = None

    @classmethod
    def read(cls, value: Any) -> SelectorBlock | None:
        d = _map(value)
        if d is None:
            return None
        return cls(**cls._fields(d))

    @staticmethod
    def _fields(d: Mapping) -> dict[str, Any]:
        return {
            "selector": _str(d.get("selector")),
            "optional": _bool(d.get("optional")),
            "default": _str(d.get("default")),
            "text": _str(d.get("text")),
            "attribute": _str(d.get("attribute")),
            "remove": _str(d.get("remove")),
            "filters": Filter.read_all(d.get("filters")),
            "case": _str_map(d.get("case")),
        }


@dataclass
class RowsBlock(SelectorBlock):
    after: int = 0
    dateheaders: SelectorBlock | None = None
    count: SelectorBlock | None = None
    multiple: bool = False
    missing_attribute_equals_no_results: bool = False

    @classmethod
    def read(cls, value: Any) -> RowsBlock | None:
        d = _map(value)
        if d is None:
            return None
        return cls(
            **SelectorBlock._fields(d),
            after=_int(d.get("after")),
            dateheaders=SelectorBlock.read(d.get("dateheaders")),
            count=SelectorBlock.read(d.get("count")),
            multiple=_bool(d.get("multiple")),
            missing_attribute_equals_no_results=_bool(d.get("missingAttributeEqualsNoResults")),
        )


@dataclass
class ErrorBlock:
    path: str | None = None
    selector: str | None = None
    message: SelectorBlock | None = None

    @classmethod
    def read_all(cls, value: Any) -> list[ErrorBlock] | None:
        items = _list(value)
        if items is None:
            return None
        return [cls(_str((_map(e) or {}).get("path")), _str((_map(e) or {}).get("selector")), SelectorBlock.read((_map(e) or {}).get("message"))) for e in items]


@dataclass
class PageTestBlock:
    path: str | None = None
    selector: str | None = None


@dataclass
class CaptchaBlock:
    type: str | None = None
    selector: str | None = None
    input: str | None = None


@dataclass
class LoginBlock:
    path: str | None = None
    submitpath: str | None = None
    cookies: list[str] | None = None
    method: str | None = None
    form: str | None = None
    selectors: bool = False
    inputs: dict[str, str | None] | None = None
    selectorinputs: dict[str, SelectorBlock] | None = None
    getselectorinputs: dict[str, SelectorBlock] | None = None
    error: list[ErrorBlock] | None = None
    test: PageTestBlock | None = None
    captcha: CaptchaBlock | None = None
    headers: dict[str, list[str]] | None = None

    @classmethod
    def read(cls, value: Any) -> LoginBlock | None:
        d = _map(value)
        if d is None:
            return None
        test = _map(d.get("test"))
        captcha = _map(d.get("captcha"))
        if captcha is not None and "image" in captcha:
            raise DefinitionError("Deprecated, please use login/captcha/selector instead of image")
        return cls(
            path=_str(d.get("path")),
            submitpath=_str(d.get("submitpath")),
            cookies=_str_list(d.get("cookies")),
            method=_str(d.get("method")),
            form=_str(d.get("form")),
            selectors=_bool(d.get("selectors")),
            inputs=_str_map(d.get("inputs")),
            selectorinputs=_selector_map(d.get("selectorinputs")),
            getselectorinputs=_selector_map(d.get("getselectorinputs")),
            error=ErrorBlock.read_all(d.get("error")),
            test=PageTestBlock(_str(test.get("path")), _str(test.get("selector"))) if test is not None else None,
            captcha=CaptchaBlock(_str(captcha.get("type")), _str(captcha.get("selector")), _str(captcha.get("input"))) if captcha is not None else None,
            headers=_list_map(d.get("headers")),
        )


def _selector_map(value: Any) -> dict[str, SelectorBlock] | None:
    m = _map(value)
    return None if m is None else {str(k): SelectorBlock.read(v) or SelectorBlock() for k, v in m.items()}


@dataclass
class ResponseBlock:
    type: str | None = None
    no_results_message: str | None = None


@dataclass
class RequestBlock:
    path: str | None = None
    method: str | None = None
    inputs: dict[str, str | None] | None = None
    queryseparator: str = "&"

    @staticmethod
    def _fields(d: Mapping) -> dict[str, Any]:
        return {
            "path": _str(d.get("path")),
            "method": _str(d.get("method")),
            "inputs": _str_map(d.get("inputs")),
            "queryseparator": _str(d.get("queryseparator")) or "&",
        }


@dataclass
class SearchPathBlock(RequestBlock):
    categories: list[str] | None = None
    inheritinputs: bool = True
    followredirect: bool = False
    response: ResponseBlock | None = None

    @classmethod
    def read(cls, value: Any) -> SearchPathBlock:
        d = _map(value) or Mapping()
        response = _map(d.get("response"))
        return cls(
            **RequestBlock._fields(d),
            categories=_str_list(d.get("categories")),
            inheritinputs=_bool(d.get("inheritinputs"), True),
            followredirect=_bool(d.get("followredirect")),
            response=ResponseBlock(_str(response.get("type")), _str(response.get("noResultsMessage"))) if response is not None else None,
        )


@dataclass
class SelectorField:
    selector: str | None = None
    attribute: str | None = None
    usebeforeresponse: bool = False
    filters: list[dict[str, Any]] | None = None

    @classmethod
    def read(cls, value: Any) -> SelectorField | None:
        d = _map(value)
        if d is None:
            return None
        return cls(_str(d.get("selector")), _str(d.get("attribute")), _bool(d.get("usebeforeresponse")), Filter.read_all(d.get("filters")))


@dataclass
class BeforeBlock(RequestBlock):
    pathselector: SelectorField | None = None


@dataclass
class InfohashBlock:
    hash: SelectorField | None = None
    title: SelectorField | None = None
    usebeforeresponse: bool = False


@dataclass
class DownloadBlock:
    selectors: list[SelectorField] | None = None
    method: str | None = None
    before: BeforeBlock | None = None
    infohash: InfohashBlock | None = None
    headers: dict[str, list[str]] | None = None

    @classmethod
    def read(cls, value: Any) -> DownloadBlock | None:
        d = _map(value)
        if d is None:
            return None
        before = _map(d.get("before"))
        infohash = _map(d.get("infohash"))
        selectors = _list(d.get("selectors"))
        return cls(
            selectors=[s for s in (SelectorField.read(v) for v in selectors) if s is not None] if selectors is not None else None,
            method=_str(d.get("method")),
            before=BeforeBlock(**RequestBlock._fields(before), pathselector=SelectorField.read(before.get("pathselector"))) if before is not None else None,
            infohash=InfohashBlock(SelectorField.read(infohash.get("hash")), SelectorField.read(infohash.get("title")), _bool(infohash.get("usebeforeresponse")))
            if infohash is not None
            else None,
            headers=_list_map(d.get("headers")),
        )


@dataclass
class SearchBlock:
    path: str | None = None
    paths: list[SearchPathBlock] = field(default_factory=list)
    headers: dict[str, list[str]] | None = None
    keywordsfilters: list[dict[str, Any]] | None = None
    allow_empty_inputs: bool = False
    inputs: dict[str, str | None] | None = None
    error: list[ErrorBlock] | None = None
    preprocessingfilters: list[dict[str, Any]] | None = None
    rows: RowsBlock = field(default_factory=RowsBlock)
    fields: list[tuple[str, SelectorBlock]] = field(default_factory=list)

    @classmethod
    def read(cls, value: Any) -> SearchBlock:
        d = _map(value) or Mapping()
        fields_map = _map(d.get("fields"))
        paths = _list(d.get("paths"))
        return cls(
            path=_str(d.get("path")),
            paths=[SearchPathBlock.read(p) for p in paths] if paths is not None else [],
            headers=_list_map(d.get("headers")),
            keywordsfilters=Filter.read_all(d.get("keywordsfilters")),
            allow_empty_inputs=_bool(d.get("allowEmptyInputs")),
            inputs=_str_map(d.get("inputs")),
            error=ErrorBlock.read_all(d.get("error")),
            preprocessingfilters=Filter.read_all(d.get("preprocessingfilters")),
            rows=RowsBlock.read(d.get("rows")) or RowsBlock(),
            fields=[(str(k), SelectorBlock.read(v) or SelectorBlock()) for k, v in getattr(fields_map, "pairs", [])] if fields_map is not None else [],
        )


@dataclass
class CategoryMapping:
    id: str
    cat: str | None = None
    desc: str | None = None
    default: bool = False


@dataclass
class CapabilitiesBlock:
    categories: dict[str, str | None] | None = None
    categorymappings: list[CategoryMapping] | None = None
    modes: dict[str, list[str]] | None = None
    allowrawsearch: bool = False

    @classmethod
    def read(cls, value: Any) -> CapabilitiesBlock:
        d = _map(value) or Mapping()
        mappings = _list(d.get("categorymappings"))
        return cls(
            categories=_str_map(d.get("categories")),
            categorymappings=[
                CategoryMapping(_str(m.get("id")) or "", _str(m.get("cat")), _str(m.get("desc")), _bool(m.get("default"))) for m in (_map(v) or Mapping() for v in mappings)
            ]
            if mappings is not None
            else None,
            modes=_list_map(d.get("modes")),
            allowrawsearch=_bool(d.get("allowrawsearch")),
        )


DEFAULT_SETTINGS = (("username", "Username", "text"), ("password", "Password", "password"))


@dataclass
class Definition:
    id: str
    name: str
    description: str | None = None
    type: str | None = None
    language: str | None = None
    encoding: str | None = None
    request_delay: float | None = None
    links: list[str] = field(default_factory=list)
    legacylinks: list[str] = field(default_factory=list)
    followredirect: bool = False
    test_link_torrent: bool = True
    settings: list[SettingsField] | None = None
    caps: CapabilitiesBlock = field(default_factory=CapabilitiesBlock)
    login: LoginBlock | None = None
    search: SearchBlock = field(default_factory=SearchBlock)
    download: DownloadBlock | None = None
    file: str = ""

    @property
    def privacy(self) -> str:
        return {"private": "private", "public": "public"}.get(self.type or "", "semi-private")

    @classmethod
    def read(cls, value: Any, file: str = "") -> Definition:
        d = _map(value)
        if d is None:
            raise DefinitionError("A definition must be a mapping")
        settings = _list(d.get("settings"))
        try:
            return cls(
                id=_str(d.get("id")) or "",
                name=_str(d.get("name")) or "",
                description=_str(d.get("description")),
                type=_str(d.get("type")),
                language=_str(d.get("language")),
                encoding=_str(d.get("encoding")),
                request_delay=_float(d.get("requestDelay")),
                links=_str_list(d.get("links")) or [],
                legacylinks=_str_list(d.get("legacylinks")) or [],
                followredirect=_bool(d.get("followredirect")),
                # YamlDotNet matches `testLinkTorrent` exactly, so a lowercase key in a definition is ignored
                test_link_torrent=_bool(d.get("testLinkTorrent"), True),
                settings=[SettingsField.read(s) for s in settings] if settings is not None else None,
                caps=CapabilitiesBlock.read(d.get("caps")),
                login=LoginBlock.read(d.get("login")),
                search=SearchBlock.read(d.get("search")),
                download=DownloadBlock.read(d.get("download")),
                file=file,
            )
        except (TypeError, ValueError) as e:
            raise DefinitionError(f"Invalid definition {file or d.get('id')}: {e}") from e

    def clean(self) -> Definition:
        """IndexerDefinitionUpdateService.CleanIndexerDefinition."""
        if self.settings is None:
            self.settings = [SettingsField(name, label=label, type=kind) for name, label, kind in DEFAULT_SETTINGS]
        if self.encoding is None:
            self.encoding = "UTF-8"
        if self.login is not None and self.login.method is None:
            self.login.method = "form"
        # convert definitions with a single search Path to a Paths entry
        if self.search.path is not None:
            self.search.paths.append(SearchPathBlock(path=self.search.path, inheritinputs=True))
        return self


def parse(text: str, file: str = "") -> Definition:
    """A definition file, cleaned as Prowlarr cleans it before use."""
    try:
        data = load_yaml(text)
    except yaml.YAMLError as e:
        raise DefinitionError(f"Invalid YAML in {file}: {e}") from e
    return Definition.read(data, file).clean()
