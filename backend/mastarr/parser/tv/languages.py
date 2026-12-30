"""Languages for TV.

Ported from Sonarr: src/NzbDrone.Core/Languages/Language.cs, Parser/IsoLanguage.cs,
Parser/IsoLanguages.cs and Organizer/FileNameBuilder.cs (Iso639BTMap). IDs are Sonarr's.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar


@dataclass(frozen=True)
class Language:
    id: int
    name: str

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
    Arabic: ClassVar[Language]
    Hindi: ClassVar[Language]
    Bulgarian: ClassVar[Language]
    Malayalam: ClassVar[Language]
    Ukrainian: ClassVar[Language]
    Slovak: ClassVar[Language]
    Thai: ClassVar[Language]
    PortugueseBrazil: ClassVar[Language]
    SpanishLatino: ClassVar[Language]
    Romanian: ClassVar[Language]
    Latvian: ClassVar[Language]
    Persian: ClassVar[Language]
    Catalan: ClassVar[Language]
    Croatian: ClassVar[Language]
    Serbian: ClassVar[Language]
    Bosnian: ClassVar[Language]
    Estonian: ClassVar[Language]
    Tamil: ClassVar[Language]
    Indonesian: ClassVar[Language]
    Macedonian: ClassVar[Language]
    Slovenian: ClassVar[Language]
    Azerbaijani: ClassVar[Language]
    Uzbek: ClassVar[Language]
    Malay: ClassVar[Language]
    Urdu: ClassVar[Language]
    Romansh: ClassVar[Language]
    Georgian: ClassVar[Language]
    Irish: ClassVar[Language]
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
    ("Arabic", 26, "Arabic"),
    ("Hindi", 27, "Hindi"),
    ("Bulgarian", 28, "Bulgarian"),
    ("Malayalam", 29, "Malayalam"),
    ("Ukrainian", 30, "Ukrainian"),
    ("Slovak", 31, "Slovak"),
    ("Thai", 32, "Thai"),
    ("PortugueseBrazil", 33, "Portuguese (Brazil)"),
    ("SpanishLatino", 34, "Spanish (Latino)"),
    ("Romanian", 35, "Romanian"),
    ("Latvian", 36, "Latvian"),
    ("Persian", 37, "Persian"),
    ("Catalan", 38, "Catalan"),
    ("Croatian", 39, "Croatian"),
    ("Serbian", 40, "Serbian"),
    ("Bosnian", 41, "Bosnian"),
    ("Estonian", 42, "Estonian"),
    ("Tamil", 43, "Tamil"),
    ("Indonesian", 44, "Indonesian"),
    ("Macedonian", 45, "Macedonian"),
    ("Slovenian", 46, "Slovenian"),
    ("Azerbaijani", 47, "Azerbaijani"),
    ("Uzbek", 48, "Uzbek"),
    ("Malay", 49, "Malay"),
    ("Urdu", 50, "Urdu"),
    ("Romansh", 51, "Romansh"),
    ("Georgian", 52, "Georgian"),
    ("Irish", 53, "Irish"),
    ("Original", -2, "Original"),
]

for _attr, _id, _name in _DEFINITIONS:
    setattr(Language, _attr, Language(_id, _name))

Language.All = [getattr(Language, a) for a, _, _ in _DEFINITIONS]  # Sonarr's All matches definition order
_LOOKUP = {lang.id: lang for lang in Language.All}


@dataclass(frozen=True)
class IsoLanguage:
    two_letter_code: str
    country_code: str
    three_letter_code: str
    language: Language


ISO639_BT_MAP = {
    "alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "chi": "zho", "cze": "ces", "dut": "nld",
    "fre": "fra", "geo": "kat", "ger": "deu", "gre": "ell", "gsw": "deu", "ice": "isl", "mac": "mkd",
    "mao": "mri", "may": "msa", "per": "fas", "rum": "ron", "slo": "slk", "tib": "bod", "wel": "cym",
}  # fmt: skip

_L = Language
ISO_LANGUAGES: list[IsoLanguage] = [
    IsoLanguage("en", "", "eng", _L.English),
    IsoLanguage("fr", "fr", "fra", _L.French),
    IsoLanguage("es", "", "spa", _L.Spanish),
    IsoLanguage("de", "de", "deu", _L.German),
    IsoLanguage("it", "", "ita", _L.Italian),
    IsoLanguage("da", "", "dan", _L.Danish),
    IsoLanguage("nl", "", "nld", _L.Dutch),
    IsoLanguage("ja", "", "jpn", _L.Japanese),
    IsoLanguage("is", "", "isl", _L.Icelandic),
    IsoLanguage("zh", "cn", "zho", _L.Chinese),
    IsoLanguage("ru", "", "rus", _L.Russian),
    IsoLanguage("pl", "", "pol", _L.Polish),
    IsoLanguage("vi", "", "vie", _L.Vietnamese),
    IsoLanguage("sv", "", "swe", _L.Swedish),
    IsoLanguage("no", "", "nor", _L.Norwegian),
    IsoLanguage("nb", "", "nob", _L.Norwegian),  # Norwegian Bokmål
    IsoLanguage("fi", "", "fin", _L.Finnish),
    IsoLanguage("tr", "", "tur", _L.Turkish),
    IsoLanguage("pt", "pt", "por", _L.Portuguese),
    IsoLanguage("nl", "", "nld", _L.Flemish),
    IsoLanguage("el", "", "ell", _L.Greek),
    IsoLanguage("ko", "", "kor", _L.Korean),
    IsoLanguage("hu", "", "hun", _L.Hungarian),
    IsoLanguage("he", "", "heb", _L.Hebrew),
    IsoLanguage("lt", "", "lit", _L.Lithuanian),
    IsoLanguage("cs", "", "ces", _L.Czech),
    IsoLanguage("ar", "", "ara", _L.Arabic),
    IsoLanguage("hi", "", "hin", _L.Hindi),
    IsoLanguage("bg", "", "bul", _L.Bulgarian),
    IsoLanguage("ml", "", "mal", _L.Malayalam),
    IsoLanguage("uk", "", "ukr", _L.Ukrainian),
    IsoLanguage("sk", "", "slk", _L.Slovak),
    IsoLanguage("th", "th", "tha", _L.Thai),
    IsoLanguage("pt", "br", "por", _L.PortugueseBrazil),
    IsoLanguage("es", "mx", "spa", _L.SpanishLatino),
    IsoLanguage("ro", "", "ron", _L.Romanian),
    IsoLanguage("lv", "", "lav", _L.Latvian),
    IsoLanguage("fa", "", "fas", _L.Persian),
    IsoLanguage("ca", "", "cat", _L.Catalan),
    IsoLanguage("hr", "", "hrv", _L.Croatian),
    IsoLanguage("sr", "", "srp", _L.Serbian),
    IsoLanguage("bs", "", "bos", _L.Bosnian),
    IsoLanguage("et", "", "est", _L.Estonian),
    IsoLanguage("ta", "", "tam", _L.Tamil),
    IsoLanguage("id", "", "ind", _L.Indonesian),
    IsoLanguage("mk", "", "mkd", _L.Macedonian),
    IsoLanguage("sl", "", "slv", _L.Slovenian),
    IsoLanguage("az", "", "aze", _L.Azerbaijani),
    IsoLanguage("uz", "", "uzb", _L.Uzbek),
    IsoLanguage("ms", "", "msa", _L.Malay),
    IsoLanguage("ur", "", "urd", _L.Urdu),
    IsoLanguage("rm", "", "roh", _L.Romansh),
    IsoLanguage("ka", "", "kat", _L.Georgian),
    IsoLanguage("ga", "", "gle", _L.Irish),
]

_ALTERNATE_ISO_CODE_MAPPINGS = {
    "cze": _L.Czech,
    "dut": _L.Dutch,
    "mac": _L.Macedonian,
    "rum": _L.Romanian,
    "yue": _L.Chinese,
    "zhtw": _L.Chinese,
}


class IsoLanguages:
    @staticmethod
    def find(iso_code: str) -> IsoLanguage | None:
        iso_array = iso_code.split("-")
        lang_code = iso_array[0].lower()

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
        if iso_code in _ALTERNATE_ISO_CODE_MAPPINGS:
            return IsoLanguages.get(_ALTERNATE_ISO_CODE_MAPPINGS[iso_code])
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
        return next((lang for lang in ISO_LANGUAGES if lang.language.name.lower() == name.lower()), None)
