"""Six Degrees (Mastarr's addition, on Watch Now): the shortest chain of shared films between two actors, through the
films on disk only, using each movie's first-billed cast (`movie_metadata.top_cast`, stored on a full refresh).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from mastarr.models import MovieMetadataRow, MovieRow

MAX_DEGREES = 6


@dataclass
class _Graph:
    films: dict[int, dict[str, Any]] = field(default_factory=dict)  # movie id -> title, year, poster, cast ids
    people: dict[int, dict[str, Any]] = field(default_factory=dict)  # person id -> name, profile_path
    roles: dict[int, list[int]] = field(default_factory=dict)  # person id -> movie ids
    without_cast: int = 0


def _graph(db: Session) -> _Graph:
    graph = _Graph()
    rows = (
        db.query(MovieRow.id, MovieMetadataRow.tmdb_id, MovieMetadataRow.title, MovieMetadataRow.year, MovieMetadataRow.poster_path, MovieMetadataRow.top_cast)
        .join(MovieMetadataRow, MovieMetadataRow.id == MovieRow.movie_metadata_id)
        .filter(MovieRow.movie_file_id > 0)
    )
    for movie_id, tmdb_id, title, year, poster, cast in rows:
        if not cast:
            graph.without_cast += 1
            continue
        ids = []
        for person in cast:
            pid = person.get("id")
            if not pid:
                continue
            ids.append(pid)
            graph.people.setdefault(pid, {"id": pid, "name": person.get("name") or "", "profile_path": person.get("profile_path")})
            graph.roles.setdefault(pid, []).append(movie_id)
        graph.films[movie_id] = {"id": movie_id, "tmdb_id": tmdb_id, "title": title, "year": year, "poster_path": poster, "cast": ids}
    return graph


def cast_search(db: Session, term: str, limit: int = 12) -> dict[str, Any]:
    """Actors in the library's films whose name has `term`, those in the most films first."""
    graph = _graph(db)
    needle = term.strip().casefold()
    found = [p for pid, p in graph.people.items() if needle and needle in p["name"].casefold()]
    found.sort(key=lambda p: (-len(graph.roles[p["id"]]), p["name"]))
    return {
        "people": [{**p, "films": len(graph.roles[p["id"]])} for p in found[:limit]],
        "films": len(graph.films),
        "without_cast": graph.without_cast,
    }


def six_degrees(db: Session, start: int, goal: int) -> dict[str, Any]:
    """The shortest chain from one actor to another: person, film, person, film, ... person."""
    graph = _graph(db)
    coverage = {"films": len(graph.films), "without_cast": graph.without_cast}
    if start not in graph.people or goal not in graph.people:
        missing = graph.people.get(goal if start in graph.people else start)
        return {"path": None, "degrees": None, "reason": "not_in_library", "missing": missing, **coverage}
    if start == goal:
        return {"path": [{"kind": "person", **graph.people[start]}], "degrees": 0, **coverage}
    previous: dict[int, tuple[int, int] | None] = {start: None}  # person -> (the person before, the film between)
    depth = {start: 0}
    queue = deque([start])
    while queue:
        person = queue.popleft()
        if depth[person] >= MAX_DEGREES:
            continue
        for movie_id in graph.roles.get(person, []):
            for other in graph.films[movie_id]["cast"]:
                if other in previous:
                    continue
                previous[other] = (person, movie_id)
                depth[other] = depth[person] + 1
                if other == goal:
                    queue.clear()
                    break
                queue.append(other)
            if goal in previous:
                break
    if goal not in previous:
        return {"path": None, "degrees": None, "reason": "no_link", **coverage}
    chain: list[dict[str, Any]] = []
    node: int | None = goal
    while node is not None:
        chain.append({"kind": "person", **graph.people[node]})
        step = previous[node]
        if step is None:
            break
        before, movie_id = step
        film = graph.films[movie_id]
        chain.append({"kind": "movie", **{k: v for k, v in film.items() if k != "cast"}})
        node = before
    chain.reverse()
    return {"path": chain, "degrees": depth[goal], **coverage}
