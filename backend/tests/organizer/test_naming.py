"""Radarr OrganizerTests: CleanFilenameFixture, GetMovieFolderFixture and FileNameBuilderTests/*.

The MediaInfo cases are in tests/test_mediainfo.py. Skipped: the translated-title cases (translations aren't stored); see PORTING.md.
"""

from __future__ import annotations

import os

import pytest

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.movie.models import Movie, MovieFile, MovieMetadata
from mastarr.organizer.naming import FileNameBuilder, NamingConfig, clean_file_name
from mastarr.parser.movie.qualities import Quality, QualityModel, Revision


def movie(title: str | None = "South Park", year: int = 1, **meta: object) -> Movie:
    return Movie(id=1, metadata=MovieMetadata(title=title, year=year, tmdb_id=1, **meta), path="/movies/South Park (1)")  # type: ignore[arg-type]


def movie_file(**kwargs: object) -> MovieFile:
    kwargs.setdefault("quality", QualityModel(Quality.HDTV720p, Revision()))
    kwargs.setdefault("release_group", "RadarrTest")
    return MovieFile(**kwargs)  # type: ignore[arg-type]


def build(fmt: str, m: Movie | None = None, f: MovieFile | None = None, formats: list[CustomFormat] | None = None, **config: object) -> str:
    config.setdefault("rename_movies", True)
    cfg = NamingConfig(standard_movie_format=fmt, **config)  # type: ignore[arg-type]
    return FileNameBuilder(cfg).build_file_name(m or movie(), f or movie_file(), formats)


def folder(fmt: str, m: Movie, **config: object) -> str:
    return FileNameBuilder(NamingConfig(movie_folder_format=fmt, **config)).get_movie_folder(m)  # type: ignore[arg-type]


# -- CleanFilenameFixture ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Mission: Impossible - no [HDTV-720p]", "Mission - Impossible - no [HDTV-720p]"),
        (".45 (2006)", "45 (2006)"),
        (" The Movie Title", "The Movie Title"),
        ("The Movie Title ", "The Movie Title"),
        (" The Movie Title ", "The Movie Title"),
    ],
)
def test_clean_file_name(name: str, expected: str) -> None:
    assert clean_file_name(name) == expected


# -- GetMovieFolderFixture ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "year", "fmt", "expected"),
    [
        ("Arrival", 2016, "{Movie Title} ({Release Year})", "Arrival (2016)"),
        ("The Big Short", 2015, "{Movie TitleThe} ({Release Year})", "Big Short, The (2015)"),
        ("The Big Short", 2015, "{Movie Title} ({Release Year})", "The Big Short (2015)"),
    ],
)
def test_movie_folder_format(title: str, year: int, fmt: str, expected: str) -> None:
    assert folder(fmt, movie(title, year)) == expected


@pytest.mark.parametrize(
    ("collection", "title", "year", "fmt", "expected_collection", "expected_title"),
    [
        ("The Y-Women Collection", "The Y-Women 14", 2005, "{Movie CollectionThe}/{Movie TitleThe} ({Release Year})", "Y-Women Collection, The", "Y-Women 14, The (2005)"),
        ("A Decade's Worth of Changes", "The First Year", 1980, "{Movie CleanCollectionThe}/{Movie TitleThe} ({Release Year})", "Decades Worth of Changes, A", "First Year, The (1980)"),
        (None, "Just a Movie", 1999, "{Movie Title} ({Release Year})", None, "Just a Movie (1999)"),
        (None, "Collectionless Slop", 1949, "{Movie CollectionThe}/{Movie TitleThe} ({Release Year})", None, "Collectionless Slop (1949)"),
    ],
)
def test_movie_folder_with_collection(collection: str | None, title: str, year: int, fmt: str, expected_collection: str | None, expected_title: str) -> None:
    expected = os.path.join(expected_collection, expected_title) if expected_collection else expected_title
    assert folder(fmt, movie(title, year, collection_title=collection)) == expected


# -- FileNameBuilderFixture -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("{Movie Title}", "South Park"),
        ("{Movie_Title}", "South_Park"),
        ("{Movie.Title}", "South.Park"),
        ("{Movie-Title}", "South-Park"),
        ("{MOVIE TITLE}", "SOUTH PARK"),
        ("{mOvIe-tItLE}", "South-Park"),
        ("{movie title}", "south park"),
        ("{Quality Title}", "HDTV-720p"),
        ("{Movie Title} [{Quality Title}]", "South Park [HDTV-720p]"),
        ("{Release Group}", "RadarrTest"),
        ("{Movie.Title}.{_Quality.Title_}", "South.Park._HDTV-720p"),
        ("{Quality Title} {Quality Proper}", "HDTV-720p"),
        ("{Movie Title} [{Quality Title}] {[Quality Proper]}", "South Park [HDTV-720p]"),
        ("{Movie Title} [{Quality Full}]", "South Park [HDTV-720p]"),
    ],
)
def test_replace_tokens(fmt: str, expected: str) -> None:
    assert build(fmt) == expected


def test_cleanup_movie_title() -> None:
    assert build("{Movie.CleanTitle}", movie("South Park (1997)")) == "South.Park.1997"


def test_movie_metadata_tokens() -> None:
    m = movie(original_title="South of the Park", certification="R", collection_title="South Part Collection")
    assert build("{Movie OriginalTitle}", m) == "South of the Park"
    assert build("{Movie Certification}", m) == "R"
    assert build("{Movie Collection}", m) == "South Part Collection"
    assert build("{Movie Collection}", movie()) == ""


@pytest.mark.parametrize(
    ("version", "real", "fmt", "expected"),
    [
        (2, 0, "{Quality Proper}", "Proper"),
        (1, 1, "{Quality Real}", "REAL"),
        (2, 0, "{Movie Title} [{Quality Title}] {[Quality Proper]}", "South Park [HDTV-720p] [Proper]"),
        (2, 0, "{Movie Title} [{Quality Full}]", "South Park [HDTV-720p Proper]"),
        (1, 1, "{Movie Title} [{Quality Full}]", "South Park [HDTV-720p REAL]"),
    ],
)
def test_proper_and_real(version: int, real: int, fmt: str, expected: str) -> None:
    f = movie_file(quality=QualityModel(Quality.HDTV720p, Revision(version=version, real=real)))
    assert build(fmt, f=f) == expected


def test_file_name_when_scene_name_is_null() -> None:
    f = movie_file(relative_path="30 Rock - S01E01 - Test")
    assert build("{Movie Title}", f=f, rename_movies=False) == "30 Rock - S01E01 - Test"


def test_path_when_scene_name_and_relative_path_are_null() -> None:
    f = movie_file(relative_path=None, path="/C/Test/Unsorted/Movie - S01E01 - Test")
    assert build("{Movie Title}", f=f, rename_movies=False) == "Movie - S01E01 - Test"


def test_scene_name_when_not_null() -> None:
    f = movie_file(scene_name="30.Rock.S01E01.xvid-LOL", relative_path="30 Rock - S01E01 - Test")
    assert build("{Movie Title}", f=f, rename_movies=False) == "30.Rock.S01E01.xvid-LOL"


def test_replace_illegal_characters_when_renaming_is_disabled() -> None:
    f = movie_file(scene_name="30.Rock.S01E01.xvid:LOL", relative_path="30 Rock - S01E01 - Test")
    assert build("{Movie Title}", f=f, rename_movies=False, colon_replacement_format="smart") == "30.Rock.S01E01.xvid-LOL"


def test_original_title_tokens() -> None:
    f = movie_file(scene_name="30.Rock.S01E01.xvid-LOL", relative_path="30 Rock - S01E01 - Test")
    assert build("{Movie Title} - {Original Title}", movie("30 Rock"), f) == "30 Rock - 30.Rock.S01E01.xvid-LOL"
    assert build("{Original Title}", movie("30 Rock"), f) == "30.Rock.S01E01.xvid-LOL"
    assert build("{Original Filename}", movie("30 Rock"), f) == "30 Rock - S01E01 - Test"
    assert build("{Original Title}", f=movie_file(scene_name=None, relative_path="existing.file.mkv")) == "existing.file"


def test_remove_duplicate_non_word_characters() -> None:
    assert build("{Movie.Title}", movie("Venture Bros.")) == "Venture.Bros"


@pytest.mark.parametrize("separator", [" ", "-", ".", "_"])
def test_trim_extra_separators(separator: str) -> None:
    s = separator
    assert build(f"{{Quality{s}Title}}{s}{{Quality{s}Proper}}") == "HDTV-720p"
    assert build(f"{{Quality{s}Title}}{s}{{Quality{s}Proper}}{s}{{Movie{s}Title}}") == f"HDTV-720p{s}South{s}Park"


def test_all_tokens_without_media_info() -> None:
    m = movie(year=2020)
    m.metadata.tmdb_id = 124578
    assert build("{Movie CleanTitle} ({Release Year}) [{Quality Title}] [tmdb-{TmdbId}]", m) == "South Park (2020) [HDTV-720p] [tmdb-124578]"


def test_default_release_group_when_not_available() -> None:
    # Radarr writes "Radarr"; Mastarr writes its own name.
    assert build("{Release Group}", f=movie_file(release_group=None)) == "Mastarr"


@pytest.mark.parametrize("fmt", ["{Movie Title}{-Release Group}", "{Movie Title}{ Release Group}", "{Movie Title}{ [Release Group]}"])
def test_no_default_release_group_if_pattern_has_separator(fmt: str) -> None:
    assert build(fmt, f=movie_file(release_group=None)) == "South Park"


@pytest.mark.parametrize("group", ["0SEC", "2HD", "IMMERSE"])
def test_existing_casing_for_release_group(group: str) -> None:
    assert build("{Release Group}", f=movie_file(release_group=group)) == group


# -- CleanTitleFixture ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Florence + the Machine", "Florence + the Machine"),
        ("Beyoncé X10", "Beyonce X10"),
        ("Girlfriends' Guide to Divorce", "Girlfriends Guide to Divorce"),
        ("Rule #23: Never Lie to the Kids", "Rule #23 Never Lie to the Kids"),
        ("Anne Hathaway/Florence + The Machine", "Anne Hathaway Florence + The Machine"),
        ("Chris Rock/Prince", "Chris Rock Prince"),
        ("Karma's a B*tch!", "Karmas a B-tch!"),
        ("Ke$ha: My Crazy Beautiful Life", "Ke$ha My Crazy Beautiful Life"),
        ("$#*! My Dad Says", "$#-! My Dad Says"),
        ("Free! - Iwatobi Swim Club", "Free! Iwatobi Swim Club"),
        ("Tamara Ecclestone: Billion $$ Girl", "Tamara Ecclestone Billion $$ Girl"),
        ("Marvel's Agents of S.H.I.E.L.D.", "Marvels Agents of S.H.I.E.L.D"),
        ("Castle (2009)", "Castle 2009"),
        ("Law & Order (UK)", "Law and Order UK"),
        ("Is this okay?", "Is this okay"),
        ("[a] title", "a title"),
        ("backslash \\ backlash", "backslash backlash"),
        ("I'm the Boss", "Im the Boss"),
        ("I've Been Caught", "Ive Been Caught"),
        ("I'm Lost", "Im Lost"),
        ("That'll Be The Day", "Thatll Be The Day"),
        ("I'd Rather Be Alone", "Id Rather Be Alone"),
        ("I Can't Die", "I Cant Die"),
        ("Won`t Get Fooled Again", "Wont Get Fooled Again"),
        ("Don’t Blink", "Dont Blink"),
        ("The ` Legend of Kings", "The Legend of Kings"),
        ("Joker: Folie à deux", "Joker Folie a deux"),
    ],
)
def test_clean_title(title: str, expected: str) -> None:
    assert build("{Movie CleanTitle}", movie(title), movie_file(quality=QualityModel(Quality.Unknown, Revision()))) == expected


# -- TitleTheFixture / CleanTitleTheFixture / CollectionTheFixture / CleanCollectionTheFixture ------------------------

THE_CASES = [
    ("The Mist", "Mist, The", "Mist, The"),
    ("A Place to Call Home", "Place to Call Home, A", "Place to Call Home, A"),
    ("An Adventure in Space and Time", "Adventure in Space and Time, An", "Adventure in Space and Time, An"),
    ("The Flash (2010)", "Flash, The (2010)", "Flash, The 2010"),
    ("A League Of Their Own (AU)", "League Of Their Own, A (AU)", "League Of Their Own, A AU"),
    ("The Fixer (ZH) (2015)", "Fixer, The (ZH) (2015)", "Fixer, The ZH 2015"),
    ("The Sixth Sense 2 (Thai)", "Sixth Sense 2, The (Thai)", "Sixth Sense 2, The Thai"),
    ("The Amazing Race (Latin America)", "Amazing Race, The (Latin America)", "Amazing Race, The Latin America"),
    ("The Rat Pack (A&E)", "Rat Pack, The (A&E)", "Rat Pack, The AandE"),
    ("The Climax: I (Almost) Got Away With It (2016)", "Climax - I (Almost) Got Away With It, The (2016)", "Climax I Almost Got Away With It, The 2016"),
]


@pytest.mark.parametrize(("title", "the", "clean_the"), THE_CASES)
def test_title_the(title: str, the: str, clean_the: str) -> None:
    assert build("{Movie TitleThe}", movie(title)) == the
    assert build("{Movie CleanTitleThe}", movie(title)) == clean_the


def test_clean_title_the_null() -> None:
    assert build("{Movie CleanTitleThe}", movie(None)) == ""


@pytest.mark.parametrize("title", ["A", "Anne", "Theodore", "3%"])
def test_the_does_not_change_title(title: str) -> None:
    for token in ("{Movie TitleThe}", "{Movie CleanTitleThe}"):
        assert build(token, movie(title)) == title
    for token in ("{Movie CollectionThe}", "{Movie CleanCollectionThe}"):
        assert build(token, movie(collection_title=title)) == title


@pytest.mark.parametrize(
    ("collection", "expected"),
    [
        ("The Badger Collection", "Badger Collection, The"),
        ("The Mover Collection", "Mover Collection, The"),
        ("A Stupid Collection", "Stupid Collection, A"),
        ("An Astounding Collection", "Astounding Collection, An"),
        ("The Amazing Animal-Hero Collection (2001)", "Amazing Animal-Hero Collection, The (2001)"),
        ("A Different Movie (AU)", "Different Movie, A (AU)"),
        ("The Repairer (ZH) (2015)", "Repairer, The (ZH) (2015)"),
        ("The Eighth Sense 2 (Thai)", "Eighth Sense 2, The (Thai)"),
        ("The Astonishing Jog (Latin America)", "Astonishing Jog, The (Latin America)"),
        ("The Hampster Pack (B&F)", "Hampster Pack, The (B&F)"),
        ("The Gasm: I (Almost) Got Away With It (1900)", "Gasm - I (Almost) Got Away With It, The (1900)"),
    ],
)
def test_collection_the(collection: str, expected: str) -> None:
    assert build("{Movie CollectionThe}", movie(collection_title=collection)) == expected


@pytest.mark.parametrize(
    ("collection", "expected"),
    [
        ("The Badger's Collection", "Badgers Collection, The"),
        ("@ The Movies Collection", "@ The Movies Collection"),
        ("A Stupid/Idiotic Collection", "Stupid Idiotic Collection, A"),
        ("An Astounding & Amazing Collection", "Astounding and Amazing Collection, An"),
        ("The Amazing Animal-Hero's Collection (2001)", "Amazing Animal-Heros Collection, The 2001"),
        ("A Different Movië (AU)", "Different Movie, A AU"),
        ("The Repairër (ZH) (2015)", "Repairer, The ZH 2015"),
        ("The Eighth Sensë 2 (Thai)", "Eighth Sense 2, The Thai"),
        ("The Astonishing Jæg (Latin America)", "Astonishing Jaeg, The Latin America"),
        ("The Hampster Pack (B&F)", "Hampster Pack, The BandF"),
        ("The Gásm: I (Almost) Got Away With It (1900)", "Gasm I Almost Got Away With It, The 1900"),
        (None, ""),
    ],
)
def test_clean_collection_the(collection: str | None, expected: str) -> None:
    assert build("{Movie CleanCollectionThe}", movie(collection_title=collection)) == expected


# -- ColonReplacementFixture ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "fmt", "expected"),
    [
        ("CSI: Vegas", "smart", "CSI - Vegas"),
        ("CSI: Vegas", "dash", "CSI- Vegas"),
        ("CSI: Vegas", "delete", "CSI Vegas"),
        ("CSI: Vegas", "spaceDash", "CSI - Vegas"),
        ("CSI: Vegas", "spaceDashSpace", "CSI - Vegas"),
        ("Movie:Title", "smart", "Movie-Title"),
        ("Movie:Title", "dash", "Movie-Title"),
        ("Movie:Title", "delete", "MovieTitle"),
        ("Movie:Title", "spaceDash", "Movie -Title"),
        ("Movie:Title", "spaceDashSpace", "Movie - Title"),
    ],
)
def test_colon_replacement(title: str, fmt: str, expected: str) -> None:
    assert build("{Movie Title}", movie(title), colon_replacement_format=fmt) == expected


# -- EditionTagsFixture -------------------------------------------------------------------------------------------


def edition(value: str, fmt: str) -> str:
    return build(fmt, movie("Movie Title"), movie_file(quality=QualityModel(Quality.Unknown, Revision()), edition=value))


def test_edition_tags() -> None:
    assert edition("Uncut", "{Movie Title} [{Edition Tags}]") == "Movie Title [Uncut]"
    assert edition("Uncut", "{Movie Title} {{Edition Tags}}") == "Movie Title {Uncut}"
    assert edition("Uncut", "{Movie Title} {{edition-{Edition Tags}}}") == "Movie Title {{edition-Uncut}}"


@pytest.mark.parametrize("fmt", ["{Movie Title} {Edition Tags}", "{Movie Title} {{Edition Tags}}", "{Movie Title} {edition-{Edition Tags}}", "{Movie Title} {{edition-{Edition Tags}}}"])
def test_edition_tags_hidden_when_empty(fmt: str) -> None:
    assert edition("", fmt) == "Movie Title"


@pytest.mark.parametrize(
    ("value", "fmt", "expected"),
    [
        ("1st anniversary edition", "{Movie Title} [{Edition Tags}]", "Movie Title [1st Anniversary Edition]"),
        ("2nd Anniversary edition", "{Movie Title} [{Edition Tags}]", "Movie Title [2nd Anniversary Edition]"),
        ("3rd anniversary Edition", "{Movie Title} [{Edition Tags}]", "Movie Title [3rd Anniversary Edition]"),
        ("4th anNiverSary eDitIOn", "{Movie Title} [{Edition Tags}]", "Movie Title [4th Anniversary Edition]"),
        ("6th anNiverSary EDITION", "{Movie Title} [{Edition Tags}]", "Movie Title [6th Anniversary Edition]"),
        ("7TH anniversary edition", "{Movie Title} [{Edition Tags}]", "Movie Title [7th Anniversary Edition]"),
        ("8Th anniversary edition", "{Movie Title} [{Edition Tags}]", "Movie Title [8th Anniversary Edition]"),
        ("10TH anniversary edition", "{Movie Title} [{edition tags}]", "Movie Title [10th anniversary edition]"),
        ("10Th anniversary edition", "{Movie Title} [{Edition Tags}]", "Movie Title [10th Anniversary Edition]"),
        ("10th anniversary edition", "{Movie Title} [{EDITION TAGS}]", "Movie Title [10TH ANNIVERSARY EDITION]"),
        ("35MM EDITION", "{Movie Title} [{edition tags}]", "Movie Title [35mm edition]"),
        ("35mm edition", "{Movie Title} [{Edition Tags}]", "Movie Title [35mm Edition]"),
        ("35MM EDITION", "{Movie Title} [{EDITION TAGS}]", "Movie Title [35MM EDITION]"),
        ("IMAX", "{Movie Title} [{edition tags}]", "Movie Title [imax]"),
        ("imax", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX]"),
        ("Imax", "{Movie Title} [{EDITION TAGS}]", "Movie Title [IMAX]"),
        ("imax edition", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX Edition]"),
        ("imax version", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX Version]"),
        ("IMAX-edition", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX-Edition]"),
        ("IMAX_edition", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX_Edition]"),
        ("IMAX.eDiTioN", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX.Edition]"),
        ("IMAX ed.", "{Movie Title} [{edition tags}]", "Movie Title [imax ed.]"),
        ("IMAX ed.", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX Ed.]"),
        ("Imax-ed.", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX-Ed.]"),
        ("imax.Ed", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX.Ed]"),
        ("Imax_ed", "{Movie Title} [{Edition Tags}]", "Movie Title [IMAX_Ed]"),
        ("3d", "{Movie Title} [{Edition Tags}]", "Movie Title [3D]"),
        ("3D", "{Movie Title} [{edition tags}]", "Movie Title [3d]"),
        ("hdr", "{Movie Title} [{Edition Tags}]", "Movie Title [HDR]"),
        ("Dv", "{Movie Title} [{Edition Tags}]", "Movie Title [DV]"),
        ("Sdr", "{Movie Title} [{Edition Tags}]", "Movie Title [SDR]"),
        ("THEATRICAL", "{Movie Title} [{Edition Tags}]", "Movie Title [Theatrical]"),
        ("director's CUt", "{Movie Title} [{Edition Tags}]", "Movie Title [Director's Cut]"),
    ],
)
def test_edition_casing(value: str, fmt: str, expected: str) -> None:
    assert edition(value, fmt) == expected


# -- IdFixture ----------------------------------------------------------------------------------------------------


def id_movie(imdb: str | None = "tt12345") -> Movie:
    return Movie(metadata=MovieMetadata(title="Movie Title", imdb_id=imdb, tmdb_id=123456))


def test_ids() -> None:
    assert folder("{Movie Title} ({ImdbId})", id_movie()) == "Movie Title (tt12345)"
    assert folder("{Movie Title} ({TmdbId})", id_movie()) == "Movie Title (123456)"
    assert folder("{Movie Title} {imdb-{ImdbId}}", id_movie()) == "Movie Title {imdb-tt12345}"
    assert folder("{Movie Title} {{imdb-{ImdbId}}}", id_movie()) == "Movie Title {{imdb-tt12345}}"
    assert folder("{Movie Title} {{tmdb-{TmdbId}}}", id_movie()) == "Movie Title {{tmdb-123456}}"


@pytest.mark.parametrize("fmt", ["{Movie Title} {imdb-{ImdbId}}", "{Movie Title} {imdbid-{ImdbId}}", "{Movie Title} {{imdb-{ImdbId}}}", "{Movie Title} {{imdbid-{ImdbId}}}"])
def test_skip_imdb_tag_if_null(fmt: str) -> None:
    assert folder(fmt, id_movie(None)) == "Movie Title"


# -- MovieTitleFirstCharacterFixture --------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("title", "parent", "child"),
    [
        ("The Mist", "M", "The Mist"),
        ("A", "A", "A"),
        ("30 Rock", "3", "30 Rock"),
        ("The '80s Greatest", "8", "The '80s Greatest"),
        ("좀비버스", "좀", "좀비버스"),
        ("¡Mucha Lucha!", "M", "¡Mucha Lucha!"),
        (".hack", "H", "hack"),
        ("Ütopya", "U", "Ütopya"),
        ("Æon Flux", "A", "Æon Flux"),
    ],
)
def test_title_first_character(title: str, parent: str, child: str) -> None:
    assert folder("{Movie TitleFirstCharacter}\\{Movie Title}", movie(title)) == os.path.join(parent, child)


def test_lower_case_first_character() -> None:
    assert folder("{movie titlefirstcharacter}\\{movie title}", movie("Westworld")) == os.path.join("w", "westworld")


# -- OriginalTitleFixture --------------------------------------------------------------------------------------------


def test_original_title_fixture() -> None:
    m = movie("My Movie")
    assert build("{Movie Title} {[Original Title]}", m, movie_file(relative_path="My Movie")) == "My Movie"
    assert build("{Movie Title} {[Original Title]}", m, movie_file(scene_name="my.movie.2008", relative_path="My Movie")) == "My Movie [my.movie.2008]"
    assert build("{Movie Title}", m, movie_file(scene_name="my.movie.2008"), rename_movies=False) == "my.movie.2008"
    assert build("{Original Title}", m, movie_file(relative_path="My Movie")) == "My Movie"


# -- ReservedDeviceNameFixture ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("title", "expected"), [("Con Game", "Con_Game (2021)"), ("Com1 Sat", "Com1_Sat (2021)")])
def test_reserved_device_names(title: str, expected: str) -> None:
    assert folder("{Movie.Title} ({Release Year})", movie(title, 2021)) == expected
    assert build("{Movie.Title} ({Release Year})", movie(title, 2021)) == expected


# -- TruncatedMovieTitleFixture / TruncatedReleaseGroupFixture ----------------------------------------------------------


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [("{Movie Title:16}", "The Fantastic..."), ("{Movie TitleThe:17}", "Fantastic Life..."), ("{Movie CleanTitle:-13}", "...Mr. Sisko")],
)
def test_truncate_title(fmt: str, expected: str) -> None:
    assert folder(fmt, movie("The Fantastic Life of Mr. Sisko")) == expected


LONG_GROUP = "IWishIWasALittleBitTallerIWishIWasABallerIWishIHadAGirlWhoLookedGoodIWouldCallHerIWishIHadARabbitInAHatWithABatAndASixFourImpala"


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("{Movie Title} ({Release Year}) {Quality Full}-{ReleaseGroup:12}", "The Fantastic Life of Mr. Sisko (2024) Bluray-1080p-IWishIWas..."),
        ("{Movie Title} ({Release Year}) {Quality Full}-{ReleaseGroup:-17}", "The Fantastic Life of Mr. Sisko (2024) Bluray-1080p-...ASixFourImpala"),
    ],
)
def test_truncate_release_group(fmt: str, expected: str) -> None:
    f = movie_file(quality=QualityModel(Quality.Bluray1080p, Revision()), release_group=LONG_GROUP)
    result = build(fmt, movie("The Fantastic Life of Mr. Sisko", 2024), f)
    assert len(result) <= 255
    assert result == expected


# -- CustomFormatsFixture ------------------------------------------------------------------------------------------------

FORMATS = [
    CustomFormat(1, "INTERNAL", include_when_renaming=True),
    CustomFormat(2, "AMZN", include_when_renaming=True),
    CustomFormat(3, "NAME WITH SPACES", include_when_renaming=True),
    CustomFormat(4, "NotIncludedFormat", include_when_renaming=False),
]


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("{Custom Formats}", "INTERNAL AMZN NAME WITH SPACES"),
        ("{Custom Formats:-INTERNAL}", "AMZN NAME WITH SPACES"),
        ("{Custom Formats:-NAME WITH SPACES}", "INTERNAL AMZN"),
        ("{Custom Formats:-INTERNAL,NAME WITH SPACES}", "AMZN"),
        ("{Custom Formats:INTERNAL}", "INTERNAL"),
        ("{Custom Formats:NAME WITH SPACES}", "NAME WITH SPACES"),
        ("{Custom Formats:INTERNAL,NAME WITH SPACES}", "INTERNAL NAME WITH SPACES"),
        ("{Custom Formats:-}", "{Custom Formats:-}"),
        ("{Custom Formats:}", "{Custom Formats:}"),
        ("{Custom Format}", ""),
        ("{Custom Format:INTERNAL}", "INTERNAL"),
        ("{Custom Format:AMZN}", "AMZN"),
        ("{Custom Format:NAME WITH SPACES}", "NAME WITH SPACES"),
        ("{Custom Format:DOESNOTEXIST}", ""),
        ("{Custom Format:INTERNAL} - {Custom Format:AMZN}", "INTERNAL - AMZN"),
        ("{Custom Format:AMZN} - {Custom Format:INTERNAL}", "AMZN - INTERNAL"),
    ],
)
def test_custom_formats(fmt: str, expected: str) -> None:
    assert build(fmt, formats=FORMATS) == expected


@pytest.mark.parametrize("fmt", ["{Custom Formats}", "{Custom Format}", "{Custom Format:INTERNAL}", "{Custom Format:AMZN}"])
def test_custom_formats_with_no_custom_formats(fmt: str) -> None:
    assert build(fmt, formats=[]) == ""
