"""A title's most famous line (Mastarr's addition, the subtitle on title pages): AFI's 100 Years...100 Movie Quotes, one
line a film, and other lines everyone knows, films and series. TMDB has no quotes and IMDb can't be read, so the list is
kept here; a title that isn't on it has no subtitle. Matched by title (or original title) and year, a year either way.
"""

from __future__ import annotations

import regex

# (media type, title, year): the line
QUOTES: dict[tuple[str, str, int], str] = {
    # AFI's 100 Years...100 Movie Quotes (one line a film: its highest)
    ("movie", "Gone with the Wind", 1939): "Frankly, my dear, I don't give a damn.",
    ("movie", "The Godfather", 1972): "I'm gonna make him an offer he can't refuse.",
    ("movie", "On the Waterfront", 1954): "I coulda been a contender.",
    ("movie", "The Wizard of Oz", 1939): "Toto, I've a feeling we're not in Kansas anymore.",
    ("movie", "Casablanca", 1942): "Here's looking at you, kid.",
    ("movie", "Sudden Impact", 1983): "Go ahead, make my day.",
    ("movie", "Sunset Boulevard", 1950): "All right, Mr. DeMille, I'm ready for my close-up.",
    ("movie", "Star Wars", 1977): "May the Force be with you.",
    ("movie", "All About Eve", 1950): "Fasten your seatbelts. It's going to be a bumpy night.",
    ("movie", "Taxi Driver", 1976): "You talkin' to me?",
    ("movie", "Cool Hand Luke", 1967): "What we've got here is failure to communicate.",
    ("movie", "Apocalypse Now", 1979): "I love the smell of napalm in the morning.",
    ("movie", "Love Story", 1970): "Love means never having to say you're sorry.",
    ("movie", "The Maltese Falcon", 1941): "The stuff that dreams are made of.",
    ("movie", "E.T. the Extra-Terrestrial", 1982): "E.T. phone home.",
    ("movie", "In the Heat of the Night", 1967): "They call me Mister Tibbs!",
    ("movie", "Citizen Kane", 1941): "Rosebud.",
    ("movie", "White Heat", 1949): "Made it, Ma! Top of the world!",
    ("movie", "Network", 1976): "I'm as mad as hell, and I'm not going to take this anymore!",
    ("movie", "The Silence of the Lambs", 1991): "A census taker once tried to test me. I ate his liver with some fava beans and a nice Chianti.",
    ("movie", "Dr. No", 1962): "Bond. James Bond.",
    ("movie", "Jerry Maguire", 1996): "Show me the money!",
    ("movie", "She Done Him Wrong", 1933): "Why don't you come up sometime and see me?",
    ("movie", "Midnight Cowboy", 1969): "I'm walking here! I'm walking here!",
    ("movie", "A Few Good Men", 1992): "You can't handle the truth!",
    ("movie", "Grand Hotel", 1932): "I want to be alone.",
    ("movie", "When Harry Met Sally...", 1989): "I'll have what she's having.",
    ("movie", "To Have and Have Not", 1944): "You know how to whistle, don't you, Steve? You just put your lips together and blow.",
    ("movie", "Jaws", 1975): "You're gonna need a bigger boat.",
    ("movie", "The Treasure of the Sierra Madre", 1948): "Badges? We ain't got no badges! We don't need no badges!",
    ("movie", "The Terminator", 1984): "I'll be back.",
    ("movie", "The Pride of the Yankees", 1942): "Today, I consider myself the luckiest man on the face of the earth.",
    ("movie", "Field of Dreams", 1989): "If you build it, he will come.",
    ("movie", "Forrest Gump", 1994): "My mama always said life was like a box of chocolates. You never know what you're gonna get.",
    ("movie", "Bonnie and Clyde", 1967): "We rob banks.",
    ("movie", "The Graduate", 1967): "Plastics.",
    ("movie", "The Sixth Sense", 1999): "I see dead people.",
    ("movie", "A Streetcar Named Desire", 1951): "Stella! Hey, Stella!",
    ("movie", "Now, Voyager", 1942): "Oh, Jerry, don't let's ask for the moon. We have the stars.",
    ("movie", "Shane", 1953): "Shane. Shane. Come back!",
    ("movie", "Some Like It Hot", 1959): "Well, nobody's perfect.",
    ("movie", "Frankenstein", 1931): "It's alive! It's alive!",
    ("movie", "Apollo 13", 1995): "Houston, we have a problem.",
    ("movie", "Dirty Harry", 1971): "You've got to ask yourself one question: 'Do I feel lucky?' Well, do ya, punk?",
    ("movie", "Animal Crackers", 1930): "One morning I shot an elephant in my pajamas. How he got in my pajamas, I don't know.",
    ("movie", "A League of Their Own", 1992): "There's no crying in baseball!",
    ("movie", "Annie Hall", 1977): "La-dee-da, la-dee-da.",
    ("movie", "Psycho", 1960): "A boy's best friend is his mother.",
    ("movie", "Wall Street", 1987): "Greed, for lack of a better word, is good.",
    ("movie", "The Godfather Part II", 1974): "Keep your friends close, but your enemies closer.",
    ("movie", "Sons of the Desert", 1933): "Well, here's another nice mess you've gotten me into!",
    ("movie", "Scarface", 1983): "Say hello to my little friend!",
    ("movie", "Dr. Strangelove or: How I Learned to Stop Worrying and Love the Bomb", 1964): "Gentlemen, you can't fight in here! This is the War Room!",
    ("movie", "Planet of the Apes", 1968): "Get your stinking paws off me, you damned dirty ape.",
    ("movie", "The Shining", 1980): "Here's Johnny!",
    ("movie", "Poltergeist", 1982): "They're here!",
    ("movie", "Marathon Man", 1976): "Is it safe?",
    ("movie", "The Jazz Singer", 1927): "Wait a minute, wait a minute. You ain't heard nothin' yet!",
    ("movie", "Mommie Dearest", 1981): "No wire hangers, ever!",
    ("movie", "Little Caesar", 1931): "Mother of mercy, is this the end of Rico?",
    ("movie", "Chinatown", 1974): "Forget it, Jake, it's Chinatown.",
    ("movie", "Batman", 1989): "Have you ever danced with the devil in the pale moonlight?",
    ("movie", "Soylent Green", 1973): "Soylent Green is people!",
    ("movie", "2001: A Space Odyssey", 1968): "Open the pod bay doors, HAL.",
    ("movie", "Airplane!", 1980): "I am serious... and don't call me Shirley.",
    ("movie", "Rocky", 1976): "Yo, Adrian!",
    ("movie", "Funny Girl", 1968): "Hello, gorgeous.",
    ("movie", "Animal House", 1978): "Toga! Toga!",
    ("movie", "National Lampoon's Animal House", 1978): "Toga! Toga!",
    ("movie", "Dracula", 1931): "Listen to them. Children of the night. What music they make.",
    ("movie", "King Kong", 1933): "It was Beauty killed the Beast.",
    ("movie", "The Lord of the Rings: The Two Towers", 2002): "My precious.",
    ("movie", "Dog Day Afternoon", 1975): "Attica! Attica!",
    ("movie", "42nd Street", 1933): "You're going out a youngster, but you've got to come back a star!",
    ("movie", "Knute Rockne, All American", 1940): "Win just one for the Gipper.",
    ("movie", "Goldfinger", 1964): "A martini. Shaken, not stirred.",
    ("movie", "Auntie Mame", 1958): "Life is a banquet, and most poor suckers are starving to death!",
    ("movie", "Top Gun", 1986): "I feel the need... the need for speed!",
    ("movie", "Dead Poets Society", 1989): "Carpe diem. Seize the day, boys. Make your lives extraordinary.",
    ("movie", "Moonstruck", 1987): "Snap out of it!",
    ("movie", "Yankee Doodle Dandy", 1942): "My mother thanks you. My father thanks you. My sister thanks you. And I thank you.",
    ("movie", "Dirty Dancing", 1987): "Nobody puts Baby in a corner.",
    ("movie", "Titanic", 1997): "I'm the king of the world!",
    ("movie", "Terminator 2: Judgment Day", 1991): "Hasta la vista, baby.",
    # lines everyone knows, after AFI's list
    ("movie", "The Empire Strikes Back", 1980): "No, I am your father.",
    ("movie", "The Dark Knight", 2008): "Why so serious?",
    ("movie", "The Shawshank Redemption", 1994): "Get busy living, or get busy dying.",
    ("movie", "Fight Club", 1999): "The first rule of Fight Club is: you do not talk about Fight Club.",
    ("movie", "Toy Story", 1995): "To infinity and beyond!",
    ("movie", "Back to the Future", 1985): "Roads? Where we're going, we don't need roads.",
    ("movie", "The Matrix", 1999): "There is no spoon.",
    ("movie", "Gladiator", 2000): "Are you not entertained?",
    ("movie", "300", 2006): "This is Sparta!",
    ("movie", "GoodFellas", 1990): "As far back as I can remember, I always wanted to be a gangster.",
    ("movie", "The Princess Bride", 1987): "Hello. My name is Inigo Montoya. You killed my father. Prepare to die.",
    ("movie", "Jurassic Park", 1993): "Life, uh, finds a way.",
    ("movie", "The Big Lebowski", 1998): "The Dude abides.",
    ("movie", "Taken", 2008): "I will find you, and I will kill you.",
    ("movie", "The Usual Suspects", 1995): "The greatest trick the Devil ever pulled was convincing the world he didn't exist.",
    ("movie", "Se7en", 1995): "What's in the box?",
    ("movie", "There Will Be Blood", 2007): "I drink your milkshake!",
    ("movie", "No Country for Old Men", 2007): "What's the most you ever lost on a coin toss?",
    ("movie", "Braveheart", 1995): "They may take our lives, but they'll never take our freedom!",
    ("movie", "Pulp Fiction", 1994): "Royale with cheese.",
    # series
    ("tv", "Breaking Bad", 2008): "I am the one who knocks!",
    ("tv", "Game of Thrones", 2011): "Winter is coming.",
    ("tv", "Battlestar Galactica", 2004): "So say we all.",
    ("tv", "The Wire", 2002): "You come at the king, you best not miss.",
    ("tv", "Seinfeld", 1989): "No soup for you!",
    ("tv", "Friends", 1994): "How you doin'?",
    ("tv", "The Office", 2005): "That's what she said.",
    ("tv", "Arrested Development", 2003): "There's always money in the banana stand.",
    ("tv", "The Simpsons", 1989): "D'oh!",
    ("tv", "Twin Peaks", 1990): "Damn fine cup of coffee.",
    ("tv", "The X-Files", 1993): "The truth is out there.",
}


def _clean(title: str) -> str:
    return regex.sub(r"[^\p{L}\p{N}]+", "", title.casefold())


_BY_TITLE: dict[tuple[str, str], list[tuple[int, str]]] = {}
for (media, title, year), line in QUOTES.items():
    _BY_TITLE.setdefault((media, _clean(title)), []).append((year, line))


def famous_line(media_type: str, titles: list[str | None], year: int) -> str | None:
    """The title's famous line, if it has one on the list: its title or original title, and its year a year either way
    (a remake of the same name is another film)."""
    for title in titles:
        for listed_year, line in _BY_TITLE.get((media_type, _clean(title or "")), []):
            if year and abs(listed_year - year) <= 1:
                return line
    return None
