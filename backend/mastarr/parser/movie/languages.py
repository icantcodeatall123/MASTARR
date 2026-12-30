"""Languages for movies.

Ported from Radarr: src/NzbDrone.Core/Languages/Language.cs, Parser/IsoLanguage.cs,
Parser/IsoLanguages.cs and Organizer/FileNameBuilder.cs (Iso639BTMap). IDs are Radarr's;
they differ from Sonarr's, which matters for custom format language conditions.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True)
class Language:
    id: int
    name: str

    # Populated below; typed here for editors.
    Unknown: ClassVar[Language]
    English: ClassVar[Language]
    French: ClassVar[Language]
    Spanish: ClassVar[Language]
    German: ClassVar[Language]
    Italian: ClassVar[Language]
    Danish: ClassVar[Language]
    Dutch: ClassVar[Language]
    Japanese: ClassVar[Language]
    Icelandic: ClassVar[Language]
    Chinese: ClassVar[Language]
    Russian: ClassVar[Language]
    Polish: ClassVar[Language]
    Vietnamese: ClassVar[Language]
    Swedish: ClassVar[Language]
    Norwegian: ClassVar[Language]
    Finnish: ClassVar[Language]
    Turkish: ClassVar[Language]
    Portuguese: ClassVar[Language]
    Flemish: ClassVar[Language]
    Greek: ClassVar[Language]
    Korean: ClassVar[Language]
    Hungarian: ClassVar[Language]
    Hebrew: ClassVar[Language]
    Lithuanian: ClassVar[Language]
    Czech: ClassVar[Language]
    Hindi: ClassVar[Language]
    Romanian: ClassVar[Language]
    Thai: ClassVar[Language]
    Bulgarian: ClassVar[Language]
    PortugueseBR: ClassVar[Language]
    Arabic: ClassVar[Language]
    Ukrainian: ClassVar[Language]
    Persian: ClassVar[Language]
    Bengali: ClassVar[Language]
    Slovak: ClassVar[Language]
    Latvian: ClassVar[Language]
    SpanishLatino: ClassVar[Language]
    Catalan: ClassVar[Language]
    Croatian: ClassVar[Language]
    Serbian: ClassVar[Language]
    Bosnian: ClassVar[Language]
    Estonian: ClassVar[Language]
    Tamil: ClassVar[Language]
    Indonesian: ClassVar[Language]
    Telugu: ClassVar[Language]
    Macedonian: ClassVar[Language]
    Slovenian: ClassVar[Language]
    Malayalam: ClassVar[Language]
    Kannada: ClassVar[Language]
    Albanian: ClassVar[Language]
    Afrikaans: ClassVar[Language]
    Marathi: ClassVar[Language]
    Tagalog: ClassVar[Language]
    Urdu: ClassVar[Language]
    Romansh: ClassVar[Language]
    Mongolian: ClassVar[Language]
    Georgian: ClassVar[Language]
    Any: ClassVar[Language]
    Original: ClassVar[Language]
    All: ClassVar[list[Language]]

    def __str__(self) -> str:
        return self.name

    def __int__(self) -> int:
        return self.id

    @classmethod
    def find_by_id(cls, id: int) -> Language:  # noqa: A002
        if id == 0:
            return cls.Unknown
        try:
            return _LOOKUP[id]
        except KeyError as exc:
            raise ValueError("ID does not match a known language") from exc

    @classmethod
    def find_by_name(cls, name: str) -> Language:
        for lang in cls.All:
            if lang.name.lower() == name.lower():
                return lang
        raise ValueError("Language does not match a known language")


_DEFINITIONS = [
    ("Unknown", 0, "Unknown"),
    ("English", 1, "English"),
    ("French", 2, "French"),
    ("Spanish", 3, "Spanish"),
    ("German", 4, "German"),
    ("Italian", 5, "Italian"),
    ("Danish", 6, "Danish"),
    ("Dutch", 7, "Dutch"),
    ("Japanese", 8, "Japanese"),
    ("Icelandic", 9, "Icelandic"),
    ("Chinese", 10, "Chinese"),
    ("Russian", 11, "Russian"),
    ("Polish", 12, "Polish"),
    ("Vietnamese", 13, "Vietnamese"),
    ("Swedish", 14, "Swedish"),
    ("Norwegian", 15, "Norwegian"),
    ("Finnish", 16, "Finnish"),
    ("Turkish", 17, "Turkish"),
    ("Portuguese", 18, "Portuguese"),
    ("Flemish", 19, "Flemish"),
    ("Greek", 20, "Greek"),
    ("Korean", 21, "Korean"),
    ("Hungarian", 22, "Hungarian"),
    ("Hebrew", 23, "Hebrew"),
    ("Lithuanian", 24, "Lithuanian"),
    ("Czech", 25, "Czech"),
    ("Hindi", 26, "Hindi"),
    ("Romanian", 27, "Romanian"),
    ("Thai", 28, "Thai"),
    ("Bulgarian", 29, "Bulgarian"),
    ("PortugueseBR", 30, "Portuguese (Brazil)"),
    ("Arabic", 31, "Arabic"),
    ("Ukrainian", 32, "Ukrainian"),
    ("Persian", 33, "Persian"),
    ("Bengali", 34, "Bengali"),
    ("Slovak", 35, "Slovak"),
    ("Latvian", 36, "Latvian"),
    ("SpanishLatino", 37, "Spanish (Latino)"),
    ("Catalan", 38, "Catalan"),
    ("Croatian", 39, "Croatian"),
    ("Serbian", 40, "Serbian"),
    ("Bosnian", 41, "Bosnian"),
    ("Estonian", 42, "Estonian"),
    ("Tamil", 43, "Tamil"),
    ("Indonesian", 44, "Indonesian"),
    ("Telugu", 45, "Telugu"),
    ("Macedonian", 46, "Macedonian"),
    ("Slovenian", 47, "Slovenian"),
    ("Malayalam", 48, "Malayalam"),
    ("Kannada", 49, "Kannada"),
    ("Albanian", 50, "Albanian"),
    ("Afrikaans", 51, "Afrikaans"),
    ("Marathi", 52, "Marathi"),
    ("Tagalog", 53, "Tagalog"),
    ("Urdu", 54, "Urdu"),
    ("Romansh", 55, "Romansh"),
    ("Mongolian", 56, "Mongolian"),
    ("Georgian", 57, "Georgian"),
    ("Any", -1, "Any"),
    ("Original", -2, "Original"),
]

for _attr, _id, _name in _DEFINITIONS:
    setattr(Language, _attr, Language(_id, _name))

# Language.All order (Radarr lists Romanian before Hindi here, unlike the ID order).
Language.All = [
    getattr(Language, a)
    for a in (
        "Unknown English French Spanish German Italian Danish Dutch Japanese Icelandic Chinese Russian Polish "
        "Vietnamese Swedish Norwegian Finnish Turkish Portuguese Flemish Greek Korean Hungarian Hebrew Lithuanian "
        "Czech Romanian Hindi Thai Bulgarian PortugueseBR Arabic Ukrainian Persian Bengali Slovak Latvian "
        "SpanishLatino Catalan Croatian Serbian Bosnian Estonian Tamil Indonesian Telugu Macedonian Slovenian "
        "Malayalam Kannada Albanian Afrikaans Marathi Tagalog Urdu Romansh Mongolian Georgian Any Original"
    ).split()
]
_LOOKUP = {lang.id: lang for lang in Language.All}


@dataclass(frozen=True)
class IsoLanguage:
    two_letter_code: str
    country_code: str
    three_letter_code: str
    english_name: str
    language: Language


# Organizer/FileNameBuilder.cs Iso639BTMap (ISO 639-2/B -> 639-2/T)
ISO639_BT_MAP = {
    "alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "chi": "zho", "cze": "ces", "dut": "nld",
    "fre": "fra", "geo": "kat", "ger": "deu", "gre": "ell", "gsw": "deu", "ice": "isl", "mac": "mkd",
    "mao": "mri", "may": "msa", "per": "fas", "rum": "ron", "slo": "slk", "tib": "bod", "wel": "cym",
    "khk": "mon", "mvf": "mon",
}  # fmt: skip

_L = Language
ISO_LANGUAGES: list[IsoLanguage] = [
    IsoLanguage("en", "", "eng", "English", _L.English),
    IsoLanguage("fr", "fr", "fra", "French", _L.French),
    IsoLanguage("es", "", "spa", "Spanish", _L.Spanish),
    IsoLanguage("de", "de", "deu", "German", _L.German),
    IsoLanguage("it", "", "ita", "Italian", _L.Italian),
    IsoLanguage("da", "", "dan", "Danish", _L.Danish),
    IsoLanguage("nl", "", "nld", "Dutch", _L.Dutch),
    IsoLanguage("ja", "", "jpn", "Japanese", _L.Japanese),
    IsoLanguage("is", "", "isl", "Icelandic", _L.Icelandic),
    IsoLanguage("zh", "cn", "zho", "Chinese", _L.Chinese),
    IsoLanguage("ru", "", "rus", "Russian", _L.Russian),
    IsoLanguage("pl", "", "pol", "Polish", _L.Polish),
    IsoLanguage("vi", "", "vie", "Vietnamese", _L.Vietnamese),
    IsoLanguage("sv", "", "swe", "Swedish", _L.Swedish),
    IsoLanguage("no", "", "nor", "Norwegian", _L.Norwegian),
    IsoLanguage("nb", "", "nob", "Norwegian Bokmal", _L.Norwegian),
    IsoLanguage("fi", "", "fin", "Finnish", _L.Finnish),
    IsoLanguage("tr", "", "tur", "Turkish", _L.Turkish),
    IsoLanguage("pt", "pt", "por", "Portuguese", _L.Portuguese),
    IsoLanguage("el", "", "ell", "Greek", _L.Greek),
    IsoLanguage("ko", "", "kor", "Korean", _L.Korean),
    IsoLanguage("hu", "", "hun", "Hungarian", _L.Hungarian),
    IsoLanguage("he", "", "heb", "Hebrew", _L.Hebrew),
    IsoLanguage("cs", "", "ces", "Czech", _L.Czech),
    IsoLanguage("hi", "", "hin", "Hindi", _L.Hindi),
    IsoLanguage("th", "", "tha", "Thai", _L.Thai),
    IsoLanguage("bg", "", "bul", "Bulgarian", _L.Bulgarian),
    IsoLanguage("ro", "", "ron", "Romanian", _L.Romanian),
    IsoLanguage("pt", "br", "", "Portuguese (Brazil)", _L.PortugueseBR),
    IsoLanguage("ar", "", "ara", "Arabic", _L.Arabic),
    IsoLanguage("uk", "", "ukr", "Ukrainian", _L.Ukrainian),
    IsoLanguage("fa", "", "fas", "Persian", _L.Persian),
    IsoLanguage("bn", "", "ben", "Bengali", _L.Bengali),
    IsoLanguage("lt", "", "lit", "Lithuanian", _L.Lithuanian),
    IsoLanguage("sk", "", "slk", "Slovak", _L.Slovak),
    IsoLanguage("lv", "", "lav", "Latvian", _L.Latvian),
    IsoLanguage("es", "mx", "spa", "Spanish (Latino)", _L.SpanishLatino),
    IsoLanguage("ca", "", "cat", "Catalan", _L.Catalan),
    IsoLanguage("hr", "", "hrv", "Croatian", _L.Croatian),
    IsoLanguage("sr", "", "srp", "Serbian", _L.Serbian),
    IsoLanguage("bs", "", "bos", "Bosnian", _L.Bosnian),
    IsoLanguage("et", "", "est", "Estonian", _L.Estonian),
    IsoLanguage("ta", "", "tam", "Tamil", _L.Tamil),
    IsoLanguage("id", "", "ind", "Indonesian", _L.Indonesian),
    IsoLanguage("te", "", "tel", "Telugu", _L.Telugu),
    IsoLanguage("mk", "", "mkd", "Macedonian", _L.Macedonian),
    IsoLanguage("sl", "", "slv", "Slovenian", _L.Slovenian),
    IsoLanguage("ml", "", "mal", "Malayalam", _L.Malayalam),
    IsoLanguage("kn", "", "kan", "Kannada", _L.Kannada),
    IsoLanguage("sq", "", "sqi", "Albanian", _L.Albanian),
    IsoLanguage("af", "", "afr", "Afrikaans", _L.Afrikaans),
    IsoLanguage("mr", "", "mar", "Marathi", _L.Marathi),
    IsoLanguage("tl", "", "tgl", "Tagalog", _L.Tagalog),
    IsoLanguage("ur", "", "urd", "Urdu", _L.Urdu),
    IsoLanguage("rm", "", "roh", "Romansh", _L.Romansh),
    IsoLanguage("mn", "", "mon", "Mongolian", _L.Mongolian),
    IsoLanguage("ka", "", "kat", "Georgian", _L.Georgian),
]

_ALTERNATE_ISO_CODE_MAPPINGS = {"cn": _L.Chinese}


class IsoLanguages:
    @staticmethod
    def find(iso_code: str) -> IsoLanguage | None:
        iso_array = iso_code.split("-")
        lang_code = iso_array[0].lower()

        if iso_code in _ALTERNATE_ISO_CODE_MAPPINGS:
            return IsoLanguages.get(_ALTERNATE_ISO_CODE_MAPPINGS[iso_code])
        if len(lang_code) == 2:
            # Lookup ISO639-1 code
            iso_languages = [lang for lang in ISO_LANGUAGES if lang.two_letter_code == lang_code]
            if len(iso_array) > 1:
                country = iso_array[1].lower()
                if any(lang.country_code == country for lang in iso_languages):
                    iso_languages = [lang for lang in iso_languages if lang.country_code == country]
                else:
                    iso_languages = [lang for lang in iso_languages if not lang.country_code]
            return iso_languages[0] if iso_languages else None
        if len(lang_code) == 3:
            # Lookup ISO639-2T code
            lang_code = ISO639_BT_MAP.get(lang_code, lang_code)
            return next((lang for lang in ISO_LANGUAGES if lang.three_letter_code == lang_code), None)
        return None

    @staticmethod
    def get(language: Language) -> IsoLanguage | None:
        return next((lang for lang in ISO_LANGUAGES if lang.language == language), None)

    @staticmethod
    def find_by_name(name: str) -> IsoLanguage | None:
        name = name.strip().lower()
        return next((lang for lang in ISO_LANGUAGES if lang.english_name.lower() == name), None)
