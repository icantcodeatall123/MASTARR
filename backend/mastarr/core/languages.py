"""Every ISO 639-1 language with its ISO 639-2/T code and English name: what .NET's CultureInfo gives Radarr's
{MediaInfo ...Languages} tokens (TwoLetterISOLanguageName), and the languages subtitles can be searched in. The parser's
Language enums stay Radarr's and Sonarr's own lists; this is for codes read from files and subtitle sites.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

from mastarr.parser.movie.languages import ISO639_BT_MAP


@dataclass(frozen=True)
class Iso639:
    two: str
    three: str
    name: str


_TABLE = """
aa aar Afar|ab abk Abkhazian|ae ave Avestan|af afr Afrikaans|ak aka Akan|am amh Amharic|an arg Aragonese|ar ara Arabic
as asm Assamese|av ava Avaric|ay aym Aymara|az aze Azerbaijani|ba bak Bashkir|be bel Belarusian|bg bul Bulgarian
bh bih Bihari|bi bis Bislama|bm bam Bambara|bn ben Bengali|bo bod Tibetan|br bre Breton|bs bos Bosnian|ca cat Catalan
ce che Chechen|ch cha Chamorro|co cos Corsican|cr cre Cree|cs ces Czech|cu chu Church Slavic|cv chv Chuvash|cy cym Welsh
da dan Danish|de deu German|dv div Divehi|dz dzo Dzongkha|ee ewe Ewe|el ell Greek|en eng English|eo epo Esperanto
es spa Spanish|et est Estonian|eu eus Basque|fa fas Persian|ff ful Fulah|fi fin Finnish|fj fij Fijian|fo fao Faroese
fr fra French|fy fry Western Frisian|ga gle Irish|gd gla Scottish Gaelic|gl glg Galician|gn grn Guarani|gu guj Gujarati
gv glv Manx|ha hau Hausa|he heb Hebrew|hi hin Hindi|ho hmo Hiri Motu|hr hrv Croatian|ht hat Haitian|hu hun Hungarian
hy hye Armenian|hz her Herero|ia ina Interlingua|id ind Indonesian|ie ile Interlingue|ig ibo Igbo|ii iii Sichuan Yi
ik ipk Inupiaq|io ido Ido|is isl Icelandic|it ita Italian|iu iku Inuktitut|ja jpn Japanese|jv jav Javanese|ka kat Georgian
kg kon Kongo|ki kik Kikuyu|kj kua Kuanyama|kk kaz Kazakh|kl kal Kalaallisut|km khm Khmer|kn kan Kannada|ko kor Korean
kr kau Kanuri|ks kas Kashmiri|ku kur Kurdish|kv kom Komi|kw cor Cornish|ky kir Kyrgyz|la lat Latin|lb ltz Luxembourgish
lg lug Ganda|li lim Limburgish|ln lin Lingala|lo lao Lao|lt lit Lithuanian|lu lub Luba-Katanga|lv lav Latvian
mg mlg Malagasy|mh mah Marshallese|mi mri Maori|mk mkd Macedonian|ml mal Malayalam|mn mon Mongolian|mr mar Marathi
ms msa Malay|mt mlt Maltese|my mya Burmese|na nau Nauru|nb nob Norwegian Bokmal|nd nde North Ndebele|ne nep Nepali
ng ndo Ndonga|nl nld Dutch|nn nno Norwegian Nynorsk|no nor Norwegian|nr nbl South Ndebele|nv nav Navajo|ny nya Chichewa
oc oci Occitan|oj oji Ojibwa|om orm Oromo|or ori Oriya|os oss Ossetian|pa pan Punjabi|pi pli Pali|pl pol Polish
ps pus Pashto|pt por Portuguese|qu que Quechua|rm roh Romansh|rn run Rundi|ro ron Romanian|ru rus Russian
rw kin Kinyarwanda|sa san Sanskrit|sc srd Sardinian|sd snd Sindhi|se sme Northern Sami|sg sag Sango|si sin Sinhala
sk slk Slovak|sl slv Slovenian|sm smo Samoan|sn sna Shona|so som Somali|sq sqi Albanian|sr srp Serbian|ss ssw Swati
st sot Southern Sotho|su sun Sundanese|sv swe Swedish|sw swa Swahili|ta tam Tamil|te tel Telugu|tg tgk Tajik|th tha Thai
ti tir Tigrinya|tk tuk Turkmen|tl tgl Tagalog|tn tsn Tswana|to ton Tongan|tr tur Turkish|ts tso Tsonga|tt tat Tatar
tw twi Twi|ty tah Tahitian|ug uig Uyghur|uk ukr Ukrainian|ur urd Urdu|uz uzb Uzbek|ve ven Venda|vi vie Vietnamese
vo vol Volapuk|wa wln Walloon|wo wol Wolof|xh xho Xhosa|yi yid Yiddish|yo yor Yoruba|za zha Zhuang|zh zho Chinese|zu zul Zulu
"""

LANGUAGES: tuple[Iso639, ...] = tuple(
    Iso639(code[:2], code[3:6], code[7:]) for line in _TABLE.strip().splitlines() for code in (item.strip() for item in line.split("|")) if code
)
BY_TWO = {lang.two: lang for lang in LANGUAGES}
BY_THREE = {lang.three: lang for lang in LANGUAGES}
BY_NAME = {lang.name.lower(): lang for lang in LANGUAGES}


@lru_cache(maxsize=2048)  # the library's files ask for the same few codes thousands of times
def find(code: str | None) -> Iso639 | None:
    """A language from a two- or three-letter code (bibliographic codes like "ger" too), or an English name."""
    if not code:
        return None
    value = code.strip().lower().split("-")[0].split("_")[0]
    if len(value) == 2:
        return BY_TWO.get(value)
    if len(value) == 3:
        return BY_THREE.get(ISO639_BT_MAP.get(value, value))
    return BY_NAME.get(value)
