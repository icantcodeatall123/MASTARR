"""Settings for a Cardigann indexer: the torrent indexer settings, the site URL and the definition's own `settings`.

Ported from Prowlarr CardigannSettings (DefinitionFile + ExtraFieldData), IndexerResource.MapCardigannField (field
types, select options ordered by key, the standard info texts) and Cardigann.GetDefinition (the CAPTCHA field). Each
definition gets its own Pydantic model, so its passwords, cookies and keys are `Secret` fields: encrypted at rest and
masked in the API like every other secret. A select stores its option's key (Prowlarr stores its index).
"""

from __future__ import annotations

from typing import Any, ClassVar, Literal

import regex
from bs4 import BeautifulSoup
from pydantic import Field, create_model, field_validator

from mastarr.indexers.cardigann import store
from mastarr.indexers.cardigann.definition import Definition, DefinitionError, SettingsField
from mastarr.indexers.settings import TorrentIndexerSettings
from mastarr.settings.sections import Secret

# Text settings that carry credentials (Prowlarr keeps `apikey` and `rsskey` out of its logs; cookies and keys log in)
SECRET_NAMES = frozenset({"apikey", "rsskey", "passkey", "cookie", "pin", "pass", "passan", "staffpass", "alt2fatoken", "2facode", "2fa_code", "csrf_token"})
INFO_TYPES = frozenset({"info", "info_cookie", "info_flaresolverr", "info_useragent", "info_category_8000"})
CAPTCHA_FIELD = "cardigann_captcha"

# IndexerResource.MapCardigannField, as plain text
_STANDARD_INFO = {
    "info_cookie": (
        "How to get the Cookie",
        "Sign in to the tracker in your browser (check Remember me, uncheck any IP lock), open its torrent list, press F12 and "
        "open the Network tab, reload the page, select the first request and copy the whole value of the 'cookie' request "
        "header into the Cookie field.",
    ),
    "info_useragent": ("How to get the User-Agent", "From the same request as the cookie, copy the whole value of the 'user-agent' request header."),
    "info_flaresolverr": ("FlareSolverr Info", "This site may use Cloudflare DDoS Protection, which Mastarr can't solve. If searches fail with a Cloudflare error, the site isn't usable."),
    "info_category_8000": ("{name} Categories", "{name} does not return categories in its search results."),
}


class CardigannSettings(TorrentIndexerSettings):
    definition_file: str = Field(..., title="Definition", json_schema_extra={"hidden": True})
    base_url: str = Field("", title="Base URL")

    # python field name -> the definition's setting, and the definition itself (set on each generated model)
    site_fields: ClassVar[dict[str, SettingsField]] = {}
    definition: ClassVar[Definition | None] = None

    def extra_field_data(self) -> dict[str, Any]:
        """ExtraFieldData: the definition's settings by their own names."""
        return {setting.name: getattr(self, attr) for attr, setting in self.site_fields.items()}

    @field_validator("base_url")
    @classmethod
    def _site_link(cls, value: str) -> str:
        """CardigannBase.ResolveSiteLink: empty or legacy links become the definition's first link."""
        definition = cls.definition
        value = value.strip()
        if definition is None:
            return value
        default = definition.links[0] if definition.links else ""
        if not value or value in definition.legacylinks:
            return default
        if not regex.match(r"^https?://[^\s/]+", value, regex.IGNORECASE):
            raise ValueError("Must be a valid http(s) URL")
        return value if value.endswith("/") else value + "/"


_BASE_FIELDS = frozenset(CardigannSettings.model_fields)


def field_name(setting: str) -> str:
    """A Python identifier for a definition setting ("2fa_code" -> "s_2fa_code")."""
    name = regex.sub(r"\W", "_", setting)
    if not name or name[0].isdigit() or name.startswith("_") or name.startswith("model_"):
        name = "s_" + name
    return "site_" + name if name in _BASE_FIELDS else name


def _checkbox_default(value: str | None) -> bool:
    return (value or "").strip().lower() == "true"  # bool.TryParse


def _site_field(setting: SettingsField) -> tuple[Any, Any]:
    title = setting.label or setting.name
    if setting.type == "checkbox":
        return bool, Field(_checkbox_default(setting.default), title=title)
    if setting.type == "select":
        options = setting.options or {}
        keys = sorted(options, key=lambda k: (k.lower(), k))
        if not keys:
            raise DefinitionError(f"Select setting {setting.name} has no options")
        default = setting.default if setting.default in options else keys[0]
        return Literal[tuple(keys)], Field(default, title=title, json_schema_extra={"enum_labels": {k: options[k] or k for k in keys}})  # type: ignore[valid-type]
    if setting.type == "password" or setting.name.lower() in SECRET_NAMES:
        return Secret, Field(setting.default or "", title=title, json_schema_extra={"secret": True})
    if setting.type == "text":
        return str, Field(setting.default or "", title=title)
    if setting.type == "cardigannCaptcha":
        return str, Field("", title="CAPTCHA", description="Load the image and type what it shows; it's used for the next sign-in.", json_schema_extra={"widget": "captcha"})
    raise DefinitionError(f"Type {setting.type} is not supported.")


def site_settings(definition: Definition) -> list[SettingsField]:
    """The definition's settings plus Cardigann.GetDefinition's CAPTCHA field."""
    settings = list(definition.settings or [])
    if definition.login is not None and definition.login.captcha is not None:
        settings.append(SettingsField(CAPTCHA_FIELD, type="cardigannCaptcha", label="CAPTCHA"))
    return settings


_models: dict[str, tuple[Definition, type[CardigannSettings]]] = {}


def settings_model(file: str) -> type[CardigannSettings]:
    definition = store.get_definition(file)
    cached = _models.get(file)
    if cached is not None and cached[0] is definition:
        return cached[1]
    fields: dict[str, Any] = {}
    site_fields: dict[str, SettingsField] = {}
    links = definition.links
    fields["base_url"] = (str, Field(links[0] if links else "", title="Base URL", json_schema_extra={"enum": links} if len(links) > 1 else None))
    for setting in site_settings(definition):
        if setting.type in INFO_TYPES:
            continue
        name = field_name(setting.name)
        fields[name] = _site_field(setting)
        site_fields[name] = setting
    model = create_model(f"Cardigann_{field_name(file)}", __base__=CardigannSettings, **fields)
    model.site_fields = site_fields
    model.definition = definition
    _models[file] = (definition, model)
    return model


def _plain(text: str | None) -> str:
    return " ".join(BeautifulSoup(text or "", "html.parser").get_text(" ").split())


def json_schema(model: type[CardigannSettings]) -> dict[str, Any]:
    """The model's schema with the definition's info blocks placed among its fields, as plain text."""
    schema = model.model_json_schema()
    definition = model.definition
    if definition is None:
        return schema
    base = {k: v for k, v in schema["properties"].items() if k not in model.site_fields}
    site: dict[str, Any] = {}
    for setting in site_settings(definition):
        if setting.type in INFO_TYPES:
            title, text = _STANDARD_INFO.get(setting.type, (setting.label or "Info", setting.default or ""))
            site[f"info_{len(site)}"] = {
                "title": title.format(name=definition.name),
                "description": _plain(text.format(name=definition.name) if setting.type in _STANDARD_INFO else text),
                "widget": "info",
                "site": True,
            }
        else:
            name = field_name(setting.name)
            site[name] = {**schema["properties"][name], "site": True}
    schema["properties"] = {**base, **site}
    return schema
