"""A small in-memory TMDB v3 API for tests (served through httpx.MockTransport). Payloads follow TMDB's documented
shapes, trimmed to the fields Mastarr reads."""

from __future__ import annotations

from typing import Any

import httpx

V3_KEY = "0123456789abcdef0123456789abcdef"
V4_TOKEN = "eyJhbGciOiJIUzI1NiJ9.eyJhdWQiOiIwMTIzIiwic3ViIjoiNjU0MyJ9.c2lnbmF0dXJl"

HEAT = {
    "id": 949,
    "imdb_id": "tt0113277",
    "title": "Heat",
    "original_title": "Heat",
    "original_language": "en",
    "overview": "Obsessive master thief Neil McCauley leads a top-notch crew...",
    "tagline": "A Los Angeles crime saga",
    "release_date": "1995-12-15",
    "runtime": 170,
    "status": "Released",
    "genres": [{"id": 28, "name": "Action"}, {"id": 80, "name": "Crime"}, {"id": 18, "name": "Drama"}],
    "vote_average": 7.9,
    "vote_count": 7200,
    "popularity": 45.1,
    "poster_path": "/obpPQskaVpSksYi1aW0ZHnPQXnQ.jpg",
    "backdrop_path": "/rfEXNlql4CafRmtgp2VxH4YbHdF.jpg",
    "homepage": "",
    "belongs_to_collection": None,
    "production_companies": [{"id": 508, "name": "Regency Enterprises"}],
    "external_ids": {"imdb_id": "tt0113277"},
    "release_dates": {
        "results": [
            {
                "iso_3166_1": "US",
                "release_dates": [
                    {"certification": "", "type": 1, "release_date": "1995-12-06T00:00:00.000Z", "note": "Premiere"},
                    {"certification": "R", "type": 3, "release_date": "1995-12-15T00:00:00.000Z", "note": ""},
                    {"certification": "R", "type": 5, "release_date": "1996-06-04T00:00:00.000Z", "note": "VHS"},
                ],
            },
            {"iso_3166_1": "GB", "release_dates": [{"certification": "15", "type": 3, "release_date": "1996-02-23T00:00:00.000Z"}]},
            {"iso_3166_1": "DE", "release_dates": [{"certification": "16", "type": 4, "release_date": "2010-01-01T00:00:00.000Z"}]},
        ]
    },
    "videos": {
        "results": [
            {"site": "YouTube", "type": "Featurette", "key": "featurette", "official": True},
            {"site": "YouTube", "type": "Trailer", "key": "fan-trailer", "official": False},
            {"site": "YouTube", "type": "Trailer", "key": "2GfZl4kuVNI", "official": True},
        ]
    },
    "keywords": {"keywords": [{"id": 1, "name": "heist"}]},
    "credits": {
        "cast": [{"id": 1158, "name": "Al Pacino", "character": "Lt. Vincent Hanna", "profile_path": "/a.jpg"}, {"id": 380, "name": "Robert De Niro", "character": "Neil McCauley", "profile_path": None}],
        "crew": [{"id": 638, "name": "Michael Mann", "job": "Director", "department": "Directing"}, {"id": 1, "name": "Someone", "job": "Editor", "department": "Editing"}],
    },
    "recommendations": {"results": [{"id": 680, "title": "Pulp Fiction", "release_date": "1994-09-10", "poster_path": "/p.jpg", "vote_average": 8.5}]},
    "similar": {"results": []},
}

BREAKING_BAD = {
    "id": 1396,
    "name": "Breaking Bad",
    "original_name": "Breaking Bad",
    "original_language": "en",
    "overview": "Walter White, a New Mexico chemistry teacher...",
    "first_air_date": "2008-01-20",
    "last_air_date": "2013-09-29",
    "status": "Ended",
    "episode_run_time": [],
    "last_episode_to_air": {"runtime": 55},
    "genres": [{"id": 18, "name": "Drama"}, {"id": 80, "name": "Crime"}],
    "networks": [{"id": 174, "name": "AMC"}],
    "vote_average": 8.9,
    "vote_count": 14000,
    "popularity": 300.5,
    "poster_path": "/ztkUQFLlC19CCMYHW9o1zWhJRNq.jpg",
    "backdrop_path": "/tsRy63Mu5cu8etL1X7ZLyf7UP1M.jpg",
    "homepage": "https://www.sonypictures.com/tv/breakingbad",
    "external_ids": {"imdb_id": "tt0903747", "tvdb_id": 81189},
    "content_ratings": {"results": [{"iso_3166_1": "DE", "rating": "16"}, {"iso_3166_1": "US", "rating": "TV-MA"}]},
    "seasons": [
        {"season_number": 0, "name": "Specials", "episode_count": 9, "air_date": "2009-02-17", "poster_path": None},
        {"season_number": 1, "name": "Season 1", "episode_count": 7, "air_date": "2008-01-20", "poster_path": "/1.jpg"},
        {"season_number": 2, "name": "Season 2", "episode_count": 13, "air_date": "2009-03-08", "poster_path": "/2.jpg"},
    ],
    "videos": {"results": []},
    "created_by": [{"name": "Vince Gilligan"}],
    "keywords": {"results": [{"id": 2, "name": "drug dealer"}]},
    "credits": {"cast": [{"name": "Bryan Cranston", "character": "Walter White", "profile_path": "/b.jpg"}], "crew": []},
    "recommendations": {"results": []},
    "similar": {"results": []},
}

CERTIFICATIONS = {
    "certifications": {
        "US": [
            {"certification": "NC-17", "meaning": "No One 17 and Under Admitted.", "order": 5},
            {"certification": "G", "meaning": "All ages admitted.", "order": 1},
            {"certification": "PG", "meaning": "Some material may not be suitable for children.", "order": 2},
            {"certification": "R", "meaning": "Under 17 requires accompanying parent.", "order": 4},
            {"certification": "PG-13", "meaning": "Some material may be inappropriate for children under 13.", "order": 3},
        ],
        "GB": [{"certification": "15", "meaning": "", "order": 5}],
    }
}


def search_result(details: dict[str, Any]) -> dict[str, Any]:
    keep = ("id", "title", "name", "original_title", "original_name", "overview", "release_date", "first_air_date", "poster_path", "backdrop_path", "vote_average", "vote_count", "popularity")
    return {k: details[k] for k in keep if k in details}


class FakeTmdb:
    def __init__(self, key: str = V3_KEY) -> None:
        self.key = key
        self.movies: dict[int, dict[str, Any]] = {949: HEAT}
        self.tv: dict[int, dict[str, Any]] = {1396: BREAKING_BAD}
        # (tv id, season number) -> season details; generated from the show's season summary when missing
        self.seasons: dict[tuple[int, int], dict[str, Any]] = {}
        self.collections: dict[int, dict[str, Any]] = {}  # /collection/{id}: {id, name, poster_path, parts: [...]}
        # /person/{id} with combined_credits and external_ids; /company/{id}
        self.people: dict[int, dict[str, Any]] = {}
        self.companies: dict[int, dict[str, Any]] = {}
        self.requests: list[httpx.Request] = []
        self.throttle_once = False

    def _authorized(self, request: httpx.Request) -> bool:
        if self.key.startswith("eyJ"):
            return request.headers.get("authorization") == f"Bearer {self.key}"
        return request.url.params.get("api_key") == self.key

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if not self._authorized(request):
            return httpx.Response(401, json={"status_code": 7, "status_message": "Invalid API key: You must be granted a valid key."})
        if self.throttle_once:
            self.throttle_once = False
            return httpx.Response(429, headers={"retry-after": "0"}, json={"status_code": 25})
        path = request.url.path.removeprefix("/3")
        params = request.url.params
        if path == "/configuration":
            return httpx.Response(200, json={"images": {"base_url": "http://image.tmdb.org/t/p/"}})
        if path == "/search/movie":
            query = params["query"].lower()
            year = params.get("primary_release_year")
            hits = [search_result(m) for m in self.movies.values() if query in m["title"].lower() and (not year or m["release_date"].startswith(year))]
            return httpx.Response(200, json={"page": 1, "results": hits, "total_pages": 1, "total_results": len(hits)})
        if path == "/search/tv":
            query = params["query"].lower()
            year = params.get("first_air_date_year")
            hits = [search_result(t) for t in self.tv.values() if query in t["name"].lower() and (not year or t["first_air_date"].startswith(year))]
            return httpx.Response(200, json={"page": 1, "results": hits, "total_pages": 1, "total_results": len(hits)})
        if path.startswith("/find/"):
            external = path.removeprefix("/find/")
            source = params["external_source"]
            movies = [search_result(m) for m in self.movies.values() if source == "imdb_id" and m["external_ids"].get("imdb_id") == external]
            shows = [search_result(t) for t in self.tv.values() if t["external_ids"].get(source) in (external, int(external) if external.isdigit() else None)]
            people = [p for p in self.people.values() if source == "imdb_id" and (p.get("external_ids") or {}).get("imdb_id") == external]
            return httpx.Response(200, json={"movie_results": movies, "tv_results": shows, "person_results": people})
        if path == "/search/person":
            hits = [p for p in self.people.values() if params["query"].lower() in p["name"].lower()]
            return httpx.Response(200, json={"page": 1, "results": hits, "total_pages": 1, "total_results": len(hits)})
        if path == "/search/company":
            hits = [c for c in self.companies.values() if params["query"].lower() in c["name"].lower()]
            return httpx.Response(200, json={"page": 1, "results": hits, "total_pages": 1, "total_results": len(hits)})
        if path.startswith("/person/") and path.count("/") == 2:
            person = self.people.get(int(path.split("/")[2]))
            return httpx.Response(200, json=person) if person else httpx.Response(404, json={"status_code": 34})
        if path.startswith("/company/") and path.count("/") == 2:
            company = self.companies.get(int(path.split("/")[2]))
            return httpx.Response(200, json=company) if company else httpx.Response(404, json={"status_code": 34})
        if path.startswith("/movie/") and path.count("/") == 2:
            movie = self.movies.get(int(path.split("/")[2]))
            return httpx.Response(200, json=self._appended(movie, params)) if movie else httpx.Response(404, json={"status_code": 34})
        if path.startswith("/tv/") and path.count("/") == 2:
            show = self.tv.get(int(path.split("/")[2]))
            return httpx.Response(200, json=self._appended(show, params)) if show else httpx.Response(404, json={"status_code": 34})
        if path.startswith("/tv/") and path.count("/") == 4 and path.split("/")[3] == "season":
            tv_id, number = int(path.split("/")[2]), int(path.split("/")[4])
            season = self.seasons.get((tv_id, number)) or self._season(tv_id, number)
            return httpx.Response(200, json=season) if season else httpx.Response(404, json={"status_code": 34})
        if path.startswith("/collection/"):
            collection = self.collections.get(int(path.split("/")[2]))
            return httpx.Response(200, json=collection) if collection else httpx.Response(404, json={"status_code": 34})
        if path in ("/certification/movie/list", "/certification/tv/list"):
            return httpx.Response(200, json=CERTIFICATIONS)
        if path in ("/discover/movie", "/discover/tv"):
            titles = self.movies.values() if path.endswith("movie") else self.tv.values()
            if params.get("primary_release_date.gte"):  # one day, as On This Day asks
                titles = [t for t in titles if params["primary_release_date.gte"] <= (t.get("release_date") or "") <= params.get("primary_release_date.lte", "9999")]
            if params.get("with_companies"):
                company = int(params["with_companies"])
                titles = [t for t in titles if company in {c["id"] for c in t.get("production_companies") or []}]
                if params.get("primary_release_date.lte"):
                    titles = [t for t in titles if (t.get("release_date") or "9999") <= params["primary_release_date.lte"]]
            if params.get("with_genres"):
                wanted = {int(g) for g in params["with_genres"].replace("|", ",").split(",")}
                titles = [t for t in titles if wanted & {g["id"] for g in t.get("genres") or []}]
            if params.get("with_runtime.lte"):  # short films, as Pad My Letterboxd Stats asks
                titles = [t for t in titles if int(params.get("with_runtime.gte", 0)) <= (t.get("runtime") or 0) <= int(params["with_runtime.lte"])]
            hits = [search_result(t) for t in titles]
            return httpx.Response(200, json={"page": int(params.get("page", 1)), "results": hits, "total_pages": 1, "total_results": len(hits)})
        if path.startswith("/trending/"):
            hits = [{**search_result(m), "media_type": "movie"} for m in self.movies.values()] + [{**search_result(t), "media_type": "tv"} for t in self.tv.values()]
            return httpx.Response(200, json={"page": 1, "results": hits + [{"id": 1, "media_type": "person", "name": "Someone"}], "total_pages": 1, "total_results": len(hits) + 1})
        if path in ("/genre/movie/list", "/genre/tv/list"):
            return httpx.Response(200, json={"genres": [{"id": 28, "name": "Action"}, {"id": 18, "name": "Drama"}]})
        return httpx.Response(404, json={"status_code": 34, "status_message": "The resource you requested could not be found."})

    def _season(self, tv_id: int, number: int) -> dict[str, Any] | None:
        """TMDB /tv/{id}/season/{n}: weekly episodes from the season's first air date, 47 minutes each."""
        from datetime import date, timedelta

        show = self.tv.get(tv_id)
        summary = next((s for s in (show or {}).get("seasons", []) if s["season_number"] == number), None)
        if summary is None:
            return None
        start = date.fromisoformat(summary["air_date"]) if summary.get("air_date") else None
        episodes = [
            {
                "id": tv_id * 10000 + number * 100 + n,
                "season_number": number,
                "episode_number": n,
                "name": "Pilot" if (number, n) == (1, 1) else f"Episode {n}",
                "overview": "",
                "air_date": (start + timedelta(days=7 * (n - 1))).isoformat() if start else None,
                "runtime": 47,
            }
            for n in range(1, summary["episode_count"] + 1)
        ]
        return {"id": tv_id * 100 + number, "season_number": number, "name": summary["name"], "episodes": episodes}

    @staticmethod
    def _appended(details: dict[str, Any], params: httpx.QueryParams) -> dict[str, Any]:
        """Only include the append_to_response parts that were asked for, like TMDB."""
        appendable = {"credits", "external_ids", "videos", "keywords", "release_dates", "content_ratings", "recommendations", "similar", "aggregate_credits"}
        wanted = set((params.get("append_to_response") or "").split(","))
        return {k: v for k, v in details.items() if k not in appendable or k in wanted}

    def paths(self) -> list[str]:
        return [r.url.path.removeprefix("/3") for r in self.requests]
