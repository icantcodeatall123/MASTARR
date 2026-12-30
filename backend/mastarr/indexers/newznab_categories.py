"""Newznab/Torznab standard categories.

Generated from Prowlarr src/NzbDrone.Core/Indexers/NewznabStandardCategory.cs. Do not edit by hand.
"""

from __future__ import annotations

from mastarr.indexers.categories import IndexerCategory

ZedOther = IndexerCategory(0, "Other")
ZedOtherMisc = IndexerCategory(10, "Other/Misc")
ZedOtherHashed = IndexerCategory(20, "Other/Hashed")
Console = IndexerCategory(1000, "Console")
ConsoleNDS = IndexerCategory(1010, "Console/NDS")
ConsolePSP = IndexerCategory(1020, "Console/PSP")
ConsoleWii = IndexerCategory(1030, "Console/Wii")
ConsoleXBox = IndexerCategory(1040, "Console/XBox")
ConsoleXBox360 = IndexerCategory(1050, "Console/XBox 360")
ConsoleWiiware = IndexerCategory(1060, "Console/Wiiware")
ConsoleXBox360DLC = IndexerCategory(1070, "Console/XBox 360 DLC")
ConsolePS3 = IndexerCategory(1080, "Console/PS3")
ConsoleOther = IndexerCategory(1090, "Console/Other")
Console3DS = IndexerCategory(1110, "Console/3DS")
ConsolePSVita = IndexerCategory(1120, "Console/PS Vita")
ConsoleWiiU = IndexerCategory(1130, "Console/WiiU")
ConsoleXBoxOne = IndexerCategory(1140, "Console/XBox One")
ConsolePS4 = IndexerCategory(1180, "Console/PS4")
Movies = IndexerCategory(2000, "Movies")
MoviesForeign = IndexerCategory(2010, "Movies/Foreign")
MoviesOther = IndexerCategory(2020, "Movies/Other")
MoviesSD = IndexerCategory(2030, "Movies/SD")
MoviesHD = IndexerCategory(2040, "Movies/HD")
MoviesUHD = IndexerCategory(2045, "Movies/UHD")
MoviesBluRay = IndexerCategory(2050, "Movies/BluRay")
Movies3D = IndexerCategory(2060, "Movies/3D")
MoviesDVD = IndexerCategory(2070, "Movies/DVD")
MoviesWEBDL = IndexerCategory(2080, "Movies/WEB-DL")
Moviesx265 = IndexerCategory(2090, "Movies/x265")
Audio = IndexerCategory(3000, "Audio")
AudioMP3 = IndexerCategory(3010, "Audio/MP3")
AudioVideo = IndexerCategory(3020, "Audio/Video")
AudioAudiobook = IndexerCategory(3030, "Audio/Audiobook")
AudioLossless = IndexerCategory(3040, "Audio/Lossless")
AudioOther = IndexerCategory(3050, "Audio/Other")
AudioForeign = IndexerCategory(3060, "Audio/Foreign")
PC = IndexerCategory(4000, "PC")
PC0day = IndexerCategory(4010, "PC/0day")
PCISO = IndexerCategory(4020, "PC/ISO")
PCMac = IndexerCategory(4030, "PC/Mac")
PCMobileOther = IndexerCategory(4040, "PC/Mobile-Other")
PCGames = IndexerCategory(4050, "PC/Games")
PCMobileiOS = IndexerCategory(4060, "PC/Mobile-iOS")
PCMobileAndroid = IndexerCategory(4070, "PC/Mobile-Android")
TV = IndexerCategory(5000, "TV")
TVWEBDL = IndexerCategory(5010, "TV/WEB-DL")
TVForeign = IndexerCategory(5020, "TV/Foreign")
TVSD = IndexerCategory(5030, "TV/SD")
TVHD = IndexerCategory(5040, "TV/HD")
TVUHD = IndexerCategory(5045, "TV/UHD")
TVOther = IndexerCategory(5050, "TV/Other")
TVSport = IndexerCategory(5060, "TV/Sport")
TVAnime = IndexerCategory(5070, "TV/Anime")
TVDocumentary = IndexerCategory(5080, "TV/Documentary")
TVx265 = IndexerCategory(5090, "TV/x265")
XXX = IndexerCategory(6000, "XXX")
XXXDVD = IndexerCategory(6010, "XXX/DVD")
XXXWMV = IndexerCategory(6020, "XXX/WMV")
XXXXviD = IndexerCategory(6030, "XXX/XviD")
XXXx264 = IndexerCategory(6040, "XXX/x264")
XXXUHD = IndexerCategory(6045, "XXX/UHD")
XXXPack = IndexerCategory(6050, "XXX/Pack")
XXXImageSet = IndexerCategory(6060, "XXX/ImageSet")
XXXOther = IndexerCategory(6070, "XXX/Other")
XXXSD = IndexerCategory(6080, "XXX/SD")
XXXWEBDL = IndexerCategory(6090, "XXX/WEB-DL")
Books = IndexerCategory(7000, "Books")
BooksMags = IndexerCategory(7010, "Books/Mags")
BooksEBook = IndexerCategory(7020, "Books/EBook")
BooksComics = IndexerCategory(7030, "Books/Comics")
BooksTechnical = IndexerCategory(7040, "Books/Technical")
BooksOther = IndexerCategory(7050, "Books/Other")
BooksForeign = IndexerCategory(7060, "Books/Foreign")
Other = IndexerCategory(8000, "Other")
OtherMisc = IndexerCategory(8010, "Other/Misc")
OtherHashed = IndexerCategory(8020, "Other/Hashed")

ZedOther.sub_categories.extend(
    [ZedOtherMisc, ZedOtherHashed]
)
Console.sub_categories.extend(
    [ConsoleNDS, ConsolePSP, ConsoleWii, ConsoleXBox, ConsoleXBox360, ConsoleWiiware, ConsoleXBox360DLC,
     ConsolePS3, ConsoleOther, Console3DS, ConsolePSVita, ConsoleWiiU, ConsoleXBoxOne, ConsolePS4]
)
Movies.sub_categories.extend(
    [MoviesForeign, MoviesOther, MoviesSD, MoviesHD, MoviesUHD, MoviesBluRay, Movies3D, MoviesDVD,
     MoviesWEBDL, Moviesx265]
)
Audio.sub_categories.extend(
    [AudioMP3, AudioVideo, AudioAudiobook, AudioLossless, AudioOther, AudioForeign]
)
PC.sub_categories.extend(
    [PC0day, PCISO, PCMac, PCMobileOther, PCGames, PCMobileiOS, PCMobileAndroid]
)
TV.sub_categories.extend(
    [TVWEBDL, TVForeign, TVSD, TVHD, TVUHD, TVOther, TVSport, TVAnime, TVDocumentary, TVx265]
)
XXX.sub_categories.extend(
    [XXXDVD, XXXWMV, XXXXviD, XXXx264, XXXUHD, XXXPack, XXXImageSet, XXXOther, XXXSD, XXXWEBDL]
)
Books.sub_categories.extend(
    [BooksMags, BooksEBook, BooksComics, BooksTechnical, BooksOther, BooksForeign]
)
Other.sub_categories.extend(
    [OtherMisc, OtherHashed]
)

ALL_CATS: tuple[IndexerCategory, ...] = (
    Console, ConsoleNDS, ConsolePSP, ConsoleWii, ConsoleXBox, ConsoleXBox360, ConsoleWiiware,
    ConsoleXBox360DLC, ConsolePS3, ConsoleOther, Console3DS, ConsolePSVita, ConsoleWiiU, ConsoleXBoxOne,
    ConsolePS4, Movies, MoviesForeign, MoviesOther, MoviesSD, MoviesHD, MoviesUHD, MoviesBluRay,
    Movies3D, MoviesDVD, MoviesWEBDL, Moviesx265, Audio, AudioMP3, AudioVideo, AudioAudiobook,
    AudioLossless, AudioOther, AudioForeign, PC, PC0day, PCISO, PCMac, PCMobileOther, PCGames,
    PCMobileiOS, PCMobileAndroid, TV, TVWEBDL, TVForeign, TVSD, TVHD, TVUHD, TVOther, TVSport, TVAnime,
    TVDocumentary, TVx265, XXX, XXXDVD, XXXWMV, XXXXviD, XXXx264, XXXUHD, XXXPack, XXXImageSet,
    XXXOther, XXXSD, XXXWEBDL, Books, BooksMags, BooksEBook, BooksComics, BooksTechnical, BooksOther,
    BooksForeign, Other, OtherMisc, OtherHashed, ZedOther, ZedOtherHashed, ZedOtherMisc,
)
PARENT_CATS: tuple[IndexerCategory, ...] = (
    Console, Movies, Audio, PC, TV, XXX, Books, Other, ZedOther,
)


def get_cat_desc(torznab_cat_id: int) -> str:
    return next((c.name for c in ALL_CATS if c.id == torznab_cat_id), "")


def get_cat_by_name(name: str) -> IndexerCategory | None:
    return next((c for c in ALL_CATS if c.name == name), None)
