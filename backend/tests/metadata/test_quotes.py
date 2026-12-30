"""A title's famous line (metadata/quotes.py): matched by title or original title and year, a year either way."""

from mastarr.metadata.quotes import famous_line


def test_by_title_and_year() -> None:
    assert famous_line("movie", ["GoodFellas", None], 1990) == "As far back as I can remember, I always wanted to be a gangster."
    assert famous_line("movie", ["Goodfellas"], 1990) is not None  # case and punctuation don't matter


def test_the_original_title_counts() -> None:
    assert famous_line("movie", ["Star Wars: The Empire Strikes Back", "The Empire Strikes Back"], 1980) == "No, I am your father."


def test_a_year_either_way() -> None:
    assert famous_line("movie", ["Casablanca"], 1943) == "Here's looking at you, kid."
    assert famous_line("movie", ["Casablanca"], 1945) is None


def test_a_remake_of_the_same_name_has_none() -> None:
    assert famous_line("movie", ["Scarface"], 1932) is None
    assert famous_line("tv", ["Battlestar Galactica"], 2004) == "So say we all."
    assert famous_line("tv", ["Battlestar Galactica"], 1978) is None


def test_movies_and_series_are_apart() -> None:
    assert famous_line("tv", ["The Matrix"], 1999) is None
    assert famous_line("movie", ["Inception"], 2010) is None
