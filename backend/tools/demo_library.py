"""A made-up library for the README's screenshots: invented films, shows and people, with posters drawn here.

    python tools/demo_library.py <config folder> <media folder>     fill a new, empty config folder
    python tools/demo_library.py <config folder> <media folder> --serve [port]

Never point it at a real config folder: it refuses one that has a database. The server it runs answers poster requests
from the folder of drawn images and doesn't talk to the internet for them.
"""

from __future__ import annotations

import math
import os
import random
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))
FONTS = ROOT / "packaging" / "fonts"

# title, year, minutes, genres, certification, rating, scene, colours (sky top, sky bottom, land, light), overview
MOVIES = [
    ("The Lantern Coast", 2023, 118, ["Drama", "Mystery"], "PG-13", 7.8, "sea", ("#0b1d3a", "#e8895b", "#0a1424", "#ffd9a0"), "A lighthouse keeper finds letters addressed to her in a stranger's hand, dated thirty years from now."),
    ("Midnight in Marrow Bay", 2021, 104, ["Thriller"], "R", 7.1, "sea", ("#120b22", "#4b2a6b", "#0a0713", "#e7d7ff"), "Every boat in the harbor slips its rope on the same night, and only the ferry pilot saw who did it."),
    ("Paper Satellites", 2024, 112, ["Science Fiction", "Drama"], "PG", 8.1, "planet", ("#050914", "#1d3b63", "#0b1626", "#f6c177"), "Two sisters build a radio telescope out of scrap and hear someone asking for directions."),
    ("The Orchard Thieves", 2019, 97, ["Comedy", "Family"], "PG", 7.4, "hills", ("#f3c969", "#f7ead0", "#5c7a3a", "#c8452f"), "Four cousins plan the perfect apple heist. The apples have other plans."),
    ("Iron Meridian", 2022, 131, ["Action", "Adventure"], "PG-13", 7.0, "peaks", ("#7c1f1a", "#f2a65a", "#26100f", "#fff1d6"), "The last train over the mountains carries mail, a witness and a bomb nobody has found yet."),
    ("A Quiet Parade", 2020, 101, ["Drama"], "PG-13", 7.6, "city", ("#334b5e", "#c9d6d3", "#1c2a35", "#ffffff"), "A town that has banned music hires a new drum major."),
    ("Neon Harvest", 2025, 109, ["Science Fiction", "Action"], "R", 7.3, "city", ("#0c0420", "#c2185b", "#07020f", "#22e1ff"), "In a city that farms electricity from sleep, one woman can't stay asleep."),
    ("The Ninth Tide", 2018, 124, ["Fantasy", "Adventure"], "PG-13", 7.9, "sea", ("#02302f", "#7fd1b9", "#021a1a", "#fdf3c4"), "The sea goes out one morning and doesn't come back for nine days."),
    ("Dust and Daylight", 2017, 115, ["Western", "Drama"], "R", 7.5, "desert", ("#d9622b", "#ffd38a", "#6b2a16", "#fff4d8"), "A map maker crosses the desert to erase the one town she drew by mistake."),
    ("Little Comets", 2024, 88, ["Animation", "Family"], "G", 8.3, "planet", ("#2a1a5e", "#f45d8f", "#160d36", "#ffe066"), "Three small comets are late for school, which is on the other side of the sun."),
    ("The Clockmaker's Alibi", 2022, 106, ["Mystery", "Crime"], "PG-13", 7.7, "city", ("#2b2118", "#c79a5b", "#120d09", "#ffe9bf"), "Every clock in the house stopped at a different time. One of them is lying."),
    ("Snowblind Summer", 2023, 99, ["Horror"], "R", 6.8, "peaks", ("#aebfd0", "#f4f8fb", "#40566b", "#ffffff"), "It snows in July, only on one house, and only when someone is home."),
    ("Hollow Pines", 2016, 93, ["Horror", "Mystery"], "R", 6.9, "forest", ("#0d1f1c", "#5f8f7a", "#04100e", "#d9f2e3"), "The trees have been counted every year since 1911. This year there is one more."),
    ("Second Violin", 2021, 110, ["Drama", "Romance"], "PG-13", 7.7, "hills", ("#5a1e3a", "#f0a08a", "#2a0d1b", "#ffe2cf"), "She has played beside him for eleven years and never once been asked what she hears."),
    ("Cartographers", 2025, 128, ["Adventure"], "PG-13", 7.9, "peaks", ("#10434d", "#e9c46a", "#0a262c", "#fffbe6"), "Rival explorers discover they have been mapping the same island from opposite sides."),
    ("The Long Porch", 2015, 95, ["Comedy", "Drama"], "PG", 7.2, "hills", ("#3f6fa3", "#fbe3b9", "#2f4a2b", "#fff7dc"), "Three generations, one porch swing, and a summer with nowhere to be."),
    ("Echo Station", 2024, 121, ["Science Fiction", "Thriller"], "PG-13", 7.6, "planet", ("#000814", "#003566", "#000409", "#ffc300"), "A relay crew gets tomorrow's messages a day early, until the morning there are none."),
    ("Good Morning, Atlas", 2020, 90, ["Animation", "Comedy"], "G", 7.8, "desert", ("#58b4d1", "#fdf0c2", "#c9803f", "#ffffff"), "A mountain wakes up and would like to see the ocean."),
    ("Velvet Static", 2019, 102, ["Music", "Drama"], "R", 7.4, "city", ("#1b0b2e", "#f72585", "#0c0516", "#f8edff"), "A late-night radio host takes a request from a song that hasn't been written."),
    ("The Weather House", 2026, 114, ["Fantasy", "Drama"], "PG", 0, "forest", ("#264653", "#e9c46a", "#122329", "#ffffff"), "Whoever lives in the last house on the lane decides tomorrow's weather. It has just been sold."),
]
SHOWS = [
    ("Harbor & Vine", 2022, 3, 8, ["Drama"], "Continuing", 8.2, "sea", ("#123047", "#f2b880", "#0a1b28", "#fff3da"), "A family restaurant on a working pier, and the tide that keeps moving the tables."),
    ("Third Shift", 2023, 2, 10, ["Comedy"], "Continuing", 8.0, "city", ("#1a1a40", "#7a4fd0", "#0c0c22", "#ffe27a"), "Nothing happens at the all-night bakery between one and five. That's when it gets good."),
    ("The Copper Line", 2021, 4, 8, ["Crime", "Thriller"], "Continuing", 8.4, "desert", ("#7a2e12", "#f5b971", "#35130a", "#fff0d9"), "Two detectives, one border railway and forty years of missing freight."),
    ("Starlings", 2024, 1, 6, ["Science Fiction"], "Ended", 7.9, "planet", ("#0a0f2c", "#5672c9", "#05081a", "#fbd1a2"), "Six strangers dream the same flight path."),
    ("Fernwood Elementary", 2019, 5, 12, ["Comedy", "Family"], "Ended", 7.7, "hills", ("#76b5c5", "#fff1c9", "#4f7942", "#ffffff"), "The substitute teachers have been running the school since March."),
    ("Low Orbit", 2025, 1, 8, ["Science Fiction", "Drama"], "Continuing", 8.1, "planet", ("#020617", "#334155", "#01030b", "#fb7185"), "The night janitors of a space station see everything the crew doesn't log."),
    ("Bramble Lane", 2020, 3, 6, ["Mystery"], "Continuing", 7.8, "forest", ("#1b3a2f", "#b7c68b", "#0b1b15", "#fdf6d8"), "A village with one road, one shop and a remarkable number of locked rooms."),
    ("Kings of Nowhere", 2018, 4, 10, ["Drama", "Western"], "Ended", 8.3, "peaks", ("#3b2a4a", "#e07a5f", "#1a1222", "#f4f1de"), "Two brothers inherit a railway town the railway forgot."),
]
USERS = [("avery", "Avery Stone"), ("marisol", "Marisol Vega"), ("theo", "Theo Lindqvist"), ("priya", "Priya Raman")]
GROUPS = ["ORBIT", "LANTERN", "NORTHLINE"]


def _rgb(color: str) -> tuple[int, int, int]:
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))  # type: ignore[return-value]


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(round(x + (y - x) * t) for x, y in zip(a, b, strict=True))  # type: ignore[return-value]


def _ridge(rng: random.Random, width: int, base: float, height: float, rough: float) -> list[tuple[float, float]]:
    waves = [(rng.uniform(0.6, 5) * rough, rng.uniform(0, 7), 1 / (i + 1)) for i in range(6)]
    return [(x, base - height * (0.5 + sum(a * math.sin(f * x / width * 6 + p) for f, p, a in waves) / 4)) for x in range(0, width + 8, 8)]


def scene(kind: str, colors: tuple[str, str, str, str], width: int, height: int, seed: str) -> Image.Image:
    """A landscape in flat layers: sky, sun or moon, then sea, hills, peaks, forest, desert, a skyline or a planet."""
    rng = random.Random(seed)
    top, low, land, light = (_rgb(c) for c in colors)
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        draw.line([(0, y), (width, y)], fill=_mix(top, low, min(1, y / (height * 0.72)) ** 1.3))
    unit = min(width, height)
    if kind == "planet":
        for _ in range(170):
            x, y, r = rng.random() * width, rng.random() * height * 0.75, rng.choice([1, 1, 1, 2, 3]) * unit / 1000
            draw.ellipse([x - r, y - r, x + r, y + r], fill=_mix(top, (255, 255, 255), rng.uniform(0.4, 1)))
    cx, cy = width * rng.uniform(0.3, 0.7), height * rng.uniform(0.3, 0.42)
    radius = unit * (0.27 if kind == "planet" else rng.uniform(0.11, 0.18))
    glow = Image.new("RGB", (width, height))
    ImageDraw.Draw(glow).ellipse([cx - radius * 1.7, cy - radius * 1.7, cx + radius * 1.7, cy + radius * 1.7], fill=_mix((0, 0, 0), light, 0.45))
    image = ImageChops.screen(image, glow.filter(ImageFilter.GaussianBlur(radius * 0.7)))
    draw = ImageDraw.Draw(image)
    draw.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=light)
    if kind == "planet":
        for i in range(5):
            draw.arc([cx - radius * (1.5 + i * 0.09), cy - radius * 0.32, cx + radius * (1.5 + i * 0.09), cy + radius * 0.42], 8, 172, fill=_mix(low, light, 0.35 + i * 0.12), width=max(2, int(unit / 160)))
    horizon = height * 0.64
    if kind == "sea":
        draw.rectangle([0, horizon, width, height], fill=_mix(low, land, 0.55))
        for i in range(44):
            y = horizon + (height - horizon) * (i / 44) ** 1.5
            half = radius * (0.35 + i / 26) * rng.uniform(0.5, 1.1)
            draw.line([(cx - half, y), (cx + half, y)], fill=_mix(low, light, 0.75 - i / 80), width=max(2, int(unit / 260 * (1 + i / 12))))
        draw.polygon([*_ridge(rng, width, height * 0.97, height * 0.1, 0.5), (width, height), (0, height)], fill=land)
    elif kind == "city":
        for depth in range(3):
            tint, x = _mix(low, land, 0.35 + depth * 0.32), -10.0
            while x < width:
                w, h = unit * rng.uniform(0.07, 0.17), height * rng.uniform(0.14, 0.36) * (1.15 - depth * 0.22)
                ground = height * (0.74 + depth * 0.1)
                draw.rectangle([x, ground - h, x + w, height], fill=tint)
                step = unit / 42
                for wy in range(int((h - step) / step / 1.6)):
                    for wx in range(int(w / step) - 1):
                        if rng.random() < 0.26:
                            left, up = x + step * (wx + 0.7), ground - h + step * (wy * 1.6 + 0.9)
                            draw.rectangle([left, up, left + step * 0.42, up + step * 0.72], fill=_mix(tint, light, 0.8))
                x += w + unit * rng.uniform(0, 0.025)
    else:
        rough = {"peaks": 1.7, "hills": 0.45, "desert": 0.35, "forest": 0.7, "planet": 0.8}[kind]
        for depth in range(4):
            tint = _mix(low, land, 0.28 + depth * 0.24)
            ridge = _ridge(rng, width, height * (0.68 + depth * 0.09), height * (0.24 if kind == "peaks" else 0.13), rough)
            draw.polygon([*ridge, (width, height), (0, height)], fill=tint)
            if kind == "forest":
                for x, y in ridge[:: 2 + (3 - depth)]:
                    tall = height * rng.uniform(0.05, 0.11) * (0.6 + depth * 0.3)
                    draw.polygon([(x, y - tall), (x - tall * 0.22, y + 12), (x + tall * 0.22, y + 12)], fill=tint)
    noise = Image.effect_noise((width, height), 16).convert("RGB")
    return Image.blend(image, ImageChops.overlay(image, noise), 0.35)


def poster(title: str, year: int, kind: str, colors: tuple[str, str, str, str]) -> Image.Image:
    width, height = 1000, 1500
    image = scene(kind, colors, width, height, title)
    shade = Image.linear_gradient("L").resize((width, height)).point(lambda v: max(0, v - 120))
    image = Image.composite(Image.new("RGB", (width, height), _mix(_rgb(colors[2]), (0, 0, 0), 0.4)), image, shade)
    draw = ImageDraw.Draw(image)
    face = random.Random(title).choice(["BebasNeue-Bold.otf", "LeagueSpartan-ExtraBold.otf", "Montserrat-Black.ttf"])
    words, lines = title.upper().split(), [""]
    for word in words:  # at most about 13 letters a line
        if lines[-1] and len(lines[-1]) + len(word) > 12:
            lines.append("")
        lines[-1] = (lines[-1] + " " + word).strip()
    size = 230
    while max(ImageFont.truetype(FONTS / face, size).getlength(line) for line in lines) > width - 140:
        size -= 6
    font, y = ImageFont.truetype(FONTS / face, size), height - 130 - len(lines) * size * 0.98
    for line in lines:
        draw.text((width / 2, y), line, font=font, fill="white", anchor="mt")
        y += size * 0.98
    draw.text((width / 2, height - 78), str(year), font=ImageFont.truetype(FONTS / "Montserrat-SemiBold.ttf", 34), fill=_mix(_rgb(colors[3]), (255, 255, 255), 0.5), anchor="mm")
    return image


def _slug(title: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in title.lower()).strip("-").replace("--", "-")


def _placeholder(path: str, size: int) -> None:
    """A file that says it's `size` long without using the space (the disk scan reads the sizes)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb"):
        pass
    if os.name == "nt":  # Python's truncate() writes the zeros out on Windows
        subprocess.run(["fsutil", "sparse", "setflag", path], check=True, capture_output=True)
        subprocess.run(["fsutil", "file", "seteof", path, str(size)], check=True, capture_output=True)
    else:
        os.truncate(path, size)


def seed(config: Path, media: Path) -> None:
    from mastarr import settings
    from mastarr.core.security import hash_password
    from mastarr.db import init_engine, session_scope, utcnow
    from mastarr.db.migrate import upgrade_to_head
    from mastarr import models as m
    from mastarr.models.media import MediaRow, MediaStatus
    from mastarr.models.request import MediaRequestRow
    from mastarr.models.serverstats import PlexPlayRow, PlexStreamRow
    from mastarr.parser.movie import qualities as mq
    from mastarr.parser.tv import qualities as tq
    from mastarr import profiles
    from mastarr.settings.sections import GeneralSettings, MetadataSettings, StorageSettings

    config.mkdir(parents=True, exist_ok=True)
    art = config / "art"
    art.mkdir()
    for title, year, kind, colors in [(x[0], x[1], x[6], x[7]) for x in MOVIES] + [(x[0], x[1], x[7], x[8]) for x in SHOWS]:
        poster(title, year, kind, colors).save(art / f"{_slug(title)}-poster.jpg", quality=90)
        scene(kind, colors, 1920, 1080, title + " wide").save(art / f"{_slug(title)}-backdrop.jpg", quality=88)
    upgrade_to_head(config / "mastarr.db")
    init_engine(config / "mastarr.db")
    rng, now, today = random.Random(7), utcnow(), date.today()
    movie_root, tv_root = str(media / "Movies"), str(media / "TV")
    os.makedirs(movie_root, exist_ok=True)
    os.makedirs(tv_root, exist_ok=True)

    with session_scope() as db:
        profiles.seed_quality_definitions(db)
        profiles.seed_default_profiles(db)
        db.flush()
        profile = {kind: db.query(m.QualityProfileRow).filter_by(media_type=kind).order_by(m.QualityProfileRow.id).first() for kind in ("movie", "tv")}
        users = []
        for i, (name, shown) in enumerate(USERS):
            user = m.User(username=name, display_name=shown, email=f"{name}@example.com", permissions=2 if i == 0 else 32, user_type="local")
            if i == 0:
                user.password_hash = hash_password("demo-library")
            db.add(user)
            users.append(user)
        db.add(m.RootFolderRow(media_type="movie", path=movie_root))
        db.add(m.RootFolderRow(media_type="tv", path=tv_root))
        db.flush()

        def imported(title: str, when: datetime, size: int, quality: dict, path: str, **where: object) -> None:
            _placeholder(path, size)
            for kind, before in (("grabbed", timedelta(minutes=rng.randint(9, 70))), ("imported", timedelta())):
                db.add(m.HistoryRow(date=when - before, event_type=kind, media_type="movie" if "movie_id" in where else "tv", source_title=title, quality=quality, download_id=f"DEMO{abs(hash((title, str(where)))) % 10**9}", data={"indexer": rng.choice(["Meadowlark", "Tidepool"]), "size": size, "imported_path": path, "download_client": "qBittorrent"}, **where))

        for i, (title, year, minutes, genres, cert, rating, _kind, _colors, overview) in enumerate(MOVIES):
            upcoming, missing = year > today.year - 1 and rating == 0, i in (6, 14)
            released = date(year, rng.randint(1, 12), rng.randint(1, 28)) if not upcoming else today + timedelta(days=9)
            meta = m.MovieMetadataRow(
                tmdb_id=9_000_000 + i, imdb_id=None, title=title, original_title=title, original_language="en", clean_title=title.lower().replace(" ", ""), year=year, overview=overview,
                status="released" if not upcoming else "inCinemas", runtime=minutes, genres=genres, certification=cert, certification_country="US", tmdb_rating=rating or None, tmdb_votes=rng.randint(400, 9000) if rating else 0,
                imdb_rating=round(rating - 0.2, 1) if rating else None, imdb_votes=rng.randint(4000, 90000) if rating else None, popularity=rng.random() * 90, poster_path=f"/{_slug(title)}-poster.jpg", backdrop_path=f"/{_slug(title)}-backdrop.jpg",
                in_cinemas=released - timedelta(days=60), digital_release=released, physical_release=released + timedelta(days=45), studio=rng.choice(["Larkspur Pictures", "Tin Kite", "Blue Hour Films"]), last_info_sync=now, origin_countries=["US"], spoken_languages=["en"], top_cast=[],
            )
            db.add(meta)
            db.flush()
            folder = f"{movie_root}{os.sep}{title} ({year})"
            added = now - timedelta(days=i * 4 + rng.random() * 3, hours=rng.randint(0, 20))
            row = m.MovieRow(movie_metadata_id=meta.id, quality_profile_id=profile["movie"].id, path=folder, root_folder_path=movie_root, added=added, monitored=True)
            db.add(row)
            db.flush()
            state = MediaStatus.PROCESSING
            if not (upcoming or missing):
                quality = mq.QualityModel(rng.choice([mq.Quality.Bluray1080p, mq.Quality.WEBDL1080p, mq.Quality.WEBDL2160p, mq.Quality.Bluray2160p])).to_dict()
                size, name = int(rng.uniform(4, 28) * 1024**3), f"{title} ({year}).mkv"
                file = m.MovieFileRow(movie_id=row.id, relative_path=name, size=size, date_added=added, quality=quality, release_group=rng.choice(GROUPS), languages=[1])
                db.add(file)
                db.flush()
                row.movie_file_id = file.id
                imported(f"{title.replace(' ', '.')}.{year}.{rng.choice(GROUPS)}", added, size, quality, folder + os.sep + name, movie_id=row.id)
                state = MediaStatus.AVAILABLE
            entry = MediaRow(media_type="movie", tmdb_id=meta.tmdb_id, status=state, media_added_at=added)
            db.add(entry)
            db.flush()
            if i % 3 == 0:
                db.add(MediaRequestRow(media_id=entry.id, media_type="movie", status=5 if state == MediaStatus.AVAILABLE else 2, requested_by_id=rng.choice(users).id, created_at=added - timedelta(hours=2)))

        for i, (title, year, seasons, episodes, genres, status, rating, _kind, _colors, overview) in enumerate(SHOWS):
            running = status == "Continuing"
            meta = m.SeriesMetadataRow(
                tmdb_id=9_100_000 + i, tvdb_id=9_200_000 + i, title=title, original_title=title, original_language="en", clean_title=title.lower().replace(" ", ""), year=year, overview=overview, status="continuing" if running else "ended",
                runtime=rng.choice([28, 46, 55]), genres=genres, certification="TV-14", certification_country="US", tmdb_rating=rating, tmdb_votes=rng.randint(200, 4000), imdb_rating=rating, imdb_votes=rng.randint(3000, 60000), popularity=rng.random() * 90,
                poster_path=f"/{_slug(title)}-poster.jpg", backdrop_path=f"/{_slug(title)}-backdrop.jpg", network=rng.choice(["Northlight", "Channel 9", "Parade+"]), first_aired=date(year, 3, 4), last_info_sync=now, origin_countries=["US"], spoken_languages=["en"],
                seasons=[{"season_number": s, "name": f"Season {s}", "episode_count": episodes, "air_date": f"{year + s - 1}-03-04", "poster_path": f"/{_slug(title)}-poster.jpg"} for s in range(1, seasons + 1)],
            )
            db.add(meta)
            db.flush()
            folder = f"{tv_root}{os.sep}{title} ({year})"
            row = m.SeriesRow(series_metadata_id=meta.id, quality_profile_id=profile["tv"].id, path=folder, root_folder_path=tv_root, added=now - timedelta(days=200 - i * 20), seasons=[{"season_number": s, "monitored": True} for s in range(1, seasons + 1)])
            db.add(row)
            db.flush()
            for s in range(1, seasons + 1):
                for e in range(1, episodes + 1):
                    # the running shows air weekly around today, one weekday each
                    left = (seasons - s) * episodes + (episodes // 2 + 1 - e)
                    aired = today - timedelta(days=left * 7 - i % 7) if running and s == seasons else date(year + s - 1, 3, 4) + timedelta(days=7 * e)
                    episode = m.EpisodeRow(series_id=row.id, season_number=s, episode_number=e, title=rng.choice(["The Long Way Round", "Salt", "Open Late", "What the Tide Left", "Borrowed Light", "Two Keys", "Nobody's Tuesday", "The Good Chairs", "Static", "Half a Map", "Homecoming", "Paper Boats"]), air_date=aired, air_date_utc=datetime(aired.year, aired.month, aired.day, 1 + i % 4, tzinfo=now.tzinfo) + timedelta(days=1), runtime=meta.runtime, monitored=True)
                    db.add(episode)
                    if aired < today and not (i == 2 and s == seasons and e == 2):
                        quality = tq.QualityModel(tq.Quality.WEBDL1080p).to_dict()
                        when = datetime(aired.year, aired.month, aired.day, 7, tzinfo=now.tzinfo) + timedelta(days=1)
                        name = f"Season {s:02}{os.sep}{title} - S{s:02}E{e:02}.mkv"
                        size = int(rng.uniform(1.1, 3.4) * 1024**3)
                        file = m.EpisodeFileRow(series_id=row.id, season_number=s, relative_path=name, size=size, date_added=min(when, now), quality=quality, release_group=rng.choice(GROUPS), languages=[1])
                        db.add(file)
                        db.flush()
                        episode.episode_file_id = file.id
                        if when <= now - timedelta(days=200):
                            _placeholder(folder + os.sep + name, size)
                        else:
                            imported(f"{title.replace(' ', '.')}.S{s:02}E{e:02}.1080p.WEB-DL.{rng.choice(GROUPS)}", min(when, now), size, quality, folder + os.sep + name, series_id=row.id, episode_id=episode.id)
            db.add(MediaRow(media_type="tv", tmdb_id=meta.tmdb_id, status=MediaStatus.AVAILABLE if not running else MediaStatus.PARTIALLY_AVAILABLE, media_added_at=row.added))

        for n in range(420):
            when, who = now - timedelta(days=rng.random() ** 1.4 * 180, hours=rng.randint(0, 5)), rng.randrange(len(USERS))
            is_movie = rng.random() < 0.35
            work = rng.choice(MOVIES[:-1]) if is_movie else rng.choice(SHOWS)
            title = {"media_type": "movie", "title": work[0]} if is_movie else {"media_type": "episode", "title": "Borrowed Light", "grandparent_title": work[0], "parent_title": "Season 1"}
            length = 6_000_000 if is_movie else 2_800_000
            db.add(PlexPlayRow(id=n + 1, viewed_at=when, account_id=who + 1, library_section_id=1 if is_movie else 2, duration=length, stream_id=n + 1, **title))
            db.add(PlexStreamRow(id=n + 1, session_key=str(n), started=when - timedelta(milliseconds=length), stopped=when, account_id=who + 1, user_name=USERS[who][1], library_section_id=1 if is_movie else 2, player=rng.choice(["Living Room TV", "Tablet", "Phone"]), product="Plex", platform=rng.choice(["Android", "iOS", "webOS"]), location="lan", decision=rng.choice(["direct play", "direct play", "copy", "transcode"]), bandwidth=rng.randint(4000, 22000), duration=length, view_offset=length, **title))

        general = settings.get(db, GeneralSettings)
        settings.save(db, general)
        meta_settings = settings.get(db, MetadataSettings)
        meta_settings.tmdb_api_key = "demo"
        settings.save(db, meta_settings)
        storage = settings.get(db, StorageSettings)
        settings.save(db, storage)
    print(f"{len(MOVIES)} movies and {len(SHOWS)} shows in {config}. Sign in as {USERS[0][0]} / demo-library")


def serve(config: Path, port: int) -> None:
    os.environ["MASTARR_PORT"], os.environ["MASTARR_HOST"] = str(port), "127.0.0.1"
    from mastarr.__main__ import main
    from mastarr.metadata import images

    async def drawn(path: str, key: str) -> images.CachedImage:
        file = config / "art" / path.rsplit("/", 1)[-1]
        if not file.is_file():
            raise images.ImageError("Not drawn")
        size = path.split("/")[3]
        image = Image.open(file)
        if size.startswith("w") and size[1:].isdigit() and int(size[1:]) < image.width:
            image = image.resize((int(size[1:]), round(image.height * int(size[1:]) / image.width)), Image.Resampling.LANCZOS)
        import io

        out = io.BytesIO()
        image.save(out, "JPEG", quality=90)
        return images.CachedImage(out.getvalue(), "image/jpeg", 86400, key, cache_miss=True, stale=False)

    images._fetch = drawn  # type: ignore[assignment]
    main()


if __name__ == "__main__":
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    folder, library = Path(sys.argv[1]).resolve(), Path(sys.argv[2])
    os.environ["MASTARR_CONFIG_DIR"] = str(folder)
    for name in ("IMDB_REFRESH", "TVMAZE", "COMPLETE_DETAILS", "DISCOVER_PREFETCH", "INDEXER_DEFINITIONS", "IMAGE_PREFETCH"):
        os.environ[f"MASTARR_{name}"] = "false"
    os.environ["TMDB_API_KEY"], os.environ["APP_SECRET_KEY"] = "", "demo"
    if "--serve" in sys.argv:
        serve(folder, int(sys.argv[4]) if len(sys.argv) > 4 else 5757)
    elif (folder / "mastarr.db").exists():
        sys.exit(f"{folder} already has a database: use a new folder")
    else:
        seed(folder, library)
