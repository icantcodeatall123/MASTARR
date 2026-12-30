"""Loading library series and episodes as domain objects, and Sonarr's SeriesService/EpisodeService lookups.

Ported from Sonarr src/NzbDrone.Core/Tv/{SeriesService,SeriesRepository,EpisodeService,EpisodeRepository}.cs
(FindByTitle, FindByTitleInexact, FindByTvdbId, FindByImdbId, FindEpisode, FindEpisodeByTitle, GetEpisodesBySeason).
`SeriesLibrary` wraps one session and caches profiles and custom formats for one pass.
"""

from __future__ import annotations

import os
from datetime import date
from typing import Any

from sqlalchemy import or_
from sqlalchemy.orm import Session

from mastarr.customformats import service as customformats
from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions import profile as profiles
from mastarr.decisions.tv.models import Episode, EpisodeFile, Season, Series
from mastarr.models import AlternativeTitleRow, EpisodeFileRow, EpisodeRow, QualityProfileRow, SeriesMetadataRow, SeriesRow
from mastarr.parser.tv import parser as tv_parser
from mastarr.parser.tv.languages import IsoLanguages, Language
from mastarr.parser.tv.qualities import QualityModel


class MultipleSeriesFoundError(Exception):
    """MultipleSeriesFoundException. `titles`: the matching series, as the message lists them."""

    def __init__(self, message: str, titles: str = "") -> None:
        super().__init__(message)
        self.titles = titles


def file_from_row(row: EpisodeFileRow, series_path: str | None = None) -> EpisodeFile:
    return EpisodeFile(
        id=row.id,
        series_id=row.series_id,
        season_number=row.season_number,
        quality=QualityModel.from_dict(row.quality) if row.quality else None,
        languages=[Language.find_by_id(i) for i in row.languages or []],
        release_group=row.release_group,
        size=row.size or 0,
        indexer_flags=row.indexer_flags or 0,
        scene_name=row.scene_name,
        relative_path=row.relative_path,
        original_file_path=row.original_file_path,
        date_added=row.date_added,
        path=os.path.join(series_path, row.relative_path) if series_path else None,
        media_info=row.media_info,
    )


def episode_from_row(row: EpisodeRow, file: EpisodeFile | None = None) -> Episode:
    return Episode(
        id=row.id,
        series_id=row.series_id,
        season_number=row.season_number,
        episode_number=row.episode_number,
        absolute_episode_number=row.absolute_episode_number,
        title=row.title,
        air_date=row.air_date,
        runtime=row.runtime or 0,
        monitored=row.monitored,
        episode_file_id=row.episode_file_id if file is not None else 0,
        episode_file=file,
        last_search_time=row.last_search_time,
        aired_at=row.air_date_utc,
    )


class SeriesLibrary:
    def __init__(self, db: Session) -> None:
        self.db = db
        self._formats: list[CustomFormat] | None = None
        self._profiles: dict[int, profiles.QualityProfile] = {}
        self._series: dict[int, Series] = {}

    def formats(self) -> list[CustomFormat]:
        if self._formats is None:
            self._formats = customformats.load(self.db, "tv")
        return self._formats

    def profile(self, profile_id: int | None) -> profiles.QualityProfile:
        profile_id = profile_id or 0
        if profile_id == 0 and 0 not in self._profiles:
            from mastarr.profiles import no_profile

            self._profiles[0] = profiles.from_row(no_profile("tv"), self.formats())
        if profile_id not in self._profiles:
            row = self.db.get(QualityProfileRow, profile_id)
            if row is None:
                raise LookupError(f"Quality profile {profile_id} not found")
            self._profiles[profile_id] = profiles.from_row(row, self.formats())
        return self._profiles[profile_id]

    def to_domain(self, row: SeriesRow, meta: SeriesMetadataRow | None = None) -> Series:
        if row.id in self._series:
            return self._series[row.id]
        meta = meta or self.db.get(SeriesMetadataRow, row.series_metadata_id)
        assert meta is not None
        iso = IsoLanguages.find(meta.original_language) if meta.original_language else None
        series = Series(
            id=row.id,
            tvdb_id=meta.tvdb_id or 0,
            tmdb_id=meta.tmdb_id,
            imdb_id=meta.imdb_id,
            title=meta.title,
            clean_title=meta.clean_title,
            original_title=meta.original_title,
            year=meta.year or 0,
            runtime=meta.runtime or 0,
            status=meta.status,
            network=meta.network,
            certification=meta.certification,
            monitored=row.monitored,
            quality_profile=self.profile(row.quality_profile_id),
            quality_profile_id=row.quality_profile_id or 0,
            has_profile=row.quality_profile_id is not None,
            series_type=row.series_type,
            season_folder=row.season_folder,
            path=row.path,
            root_folder_path=row.root_folder_path,
            tags=set(row.tags or []),
            seasons=[Season(int(s["season_number"]), bool(s.get("monitored", True))) for s in row.seasons or []],
            alternative_titles=[t for (t,) in self.db.query(AlternativeTitleRow.clean_title).filter_by(series_metadata_id=meta.id)],
            original_language=iso.language if iso else None,
            spoken_languages=meta.spoken_languages,
            added=row.added,
            series_metadata_id=meta.id,
        )
        self._series[row.id] = series
        return series

    def get(self, series_id: int) -> Series | None:
        row = self.db.get(SeriesRow, series_id)
        return self.to_domain(row) if row is not None else None

    def all(self) -> list[Series]:
        rows = self.db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).all()
        return [self.to_domain(s, m) for s, m in rows]

    # -- episodes ---------------------------------------------------------------------------------------------

    def _episodes(self, series: Series, rows: list[EpisodeRow]) -> list[Episode]:
        file_ids = {r.episode_file_id for r in rows if r.episode_file_id}
        files = {f.id: file_from_row(f, series.path) for f in self.db.query(EpisodeFileRow).filter(EpisodeFileRow.id.in_(file_ids))} if file_ids else {}
        return [episode_from_row(r, files.get(r.episode_file_id)) for r in rows]

    def episodes(self, series: Series, season_number: int | None = None) -> list[Episode]:
        query = self.db.query(EpisodeRow).filter_by(series_id=series.id)
        if season_number is not None:
            query = query.filter_by(season_number=season_number)
        return self._episodes(series, query.order_by(EpisodeRow.season_number, EpisodeRow.episode_number).all())

    def episodes_by_ids(self, ids: list[int]) -> list[Episode]:
        rows = self.db.query(EpisodeRow).filter(EpisodeRow.id.in_(ids)).order_by(EpisodeRow.season_number, EpisodeRow.episode_number).all()
        out: list[Episode] = []
        for series_id in dict.fromkeys(r.series_id for r in rows):
            series = self.get(series_id)
            if series is not None:
                out += self._episodes(series, [r for r in rows if r.series_id == series_id])
        return out

    def episodes_in_file(self, episode_file_id: int) -> list[Episode]:
        rows = self.db.query(EpisodeRow).filter_by(episode_file_id=episode_file_id).all()
        return [episode_from_row(r) for r in rows]

    def episodes_in_season(self, series_id: int, season_number: int) -> list[Episode]:
        """GetEpisodesBySeason without the files (the size check only needs the pilot's air date)."""
        rows = self.db.query(EpisodeRow).filter_by(series_id=series_id, season_number=season_number).order_by(EpisodeRow.episode_number).all()
        return [episode_from_row(r) for r in rows]

    def find_episode(self, series: Series, season_number: int, episode_number: int) -> Episode | None:
        row = self.db.query(EpisodeRow).filter_by(series_id=series.id, season_number=season_number, episode_number=episode_number).one_or_none()
        return self._episodes(series, [row])[0] if row is not None else None

    def find_daily_episode(self, series: Series, air_date: str, part: int | None = None) -> Episode | None:
        """EpisodeService.FindEpisode(seriesId, airDate, part): the part picks among episodes on the same day."""
        rows = self.db.query(EpisodeRow).filter_by(series_id=series.id, air_date=date.fromisoformat(air_date)).order_by(EpisodeRow.episode_number).all()
        rows = [r for r in rows if r.season_number > 0] or rows
        if not rows:
            return None
        if len(rows) == 1:
            return self._episodes(series, rows)[0]
        if part is not None and 0 < part <= len(rows):
            return self._episodes(series, [rows[part - 1]])[0]
        return None

    def find_episode_by_title(self, series: Series, season_number: int, release_title: str) -> Episode | None:
        """EpisodeService.FindEpisodeByTitle: the special whose normalized title appears in the release title."""
        normalized_release = tv_parser.normalize_episode_title(release_title).replace(".", " ")
        candidates = []
        for row in self.db.query(EpisodeRow).filter_by(series_id=series.id, season_number=season_number):
            if not row.title:
                continue
            title = tv_parser.normalize_episode_title(row.title).replace(".", " ")
            if title and normalized_release.find(title) >= 0:
                candidates.append((len(title), row))
        if not candidates:
            return None
        return self._episodes(series, [max(candidates, key=lambda c: c[0])[1]])[0]

    # -- SeriesService lookups --------------------------------------------------------------------------------

    def _by(self, condition: Any) -> Series | None:
        row = self.db.query(SeriesRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id).filter(condition).first()
        return self.to_domain(row) if row is not None else None

    def find_by_tvdb_id(self, tvdb_id: int) -> Series | None:
        return self._by(SeriesMetadataRow.tvdb_id == tvdb_id) if tvdb_id > 0 else None

    def find_by_tmdb_id(self, tmdb_id: int) -> Series | None:
        return self._by(SeriesMetadataRow.tmdb_id == tmdb_id) if tmdb_id > 0 else None

    def find_by_imdb_id(self, imdb_id: str) -> Series | None:
        return self._by(SeriesMetadataRow.imdb_id == imdb_id) if imdb_id else None

    def find_by_clean_title(self, clean: str, year: int | None = None) -> Series | None:
        """SeriesRepository.FindByTitle (clean title, alternative titles), optionally with the year."""
        alt = {i for (i,) in self.db.query(AlternativeTitleRow.series_metadata_id).filter(AlternativeTitleRow.clean_title == clean, AlternativeTitleRow.series_metadata_id.is_not(None))}
        query = self.db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id)
        query = query.filter(or_(SeriesMetadataRow.clean_title == clean, SeriesMetadataRow.id.in_(alt)))
        if year:
            query = query.filter(SeriesMetadataRow.year == year)
        rows = query.all()
        if len(rows) > 1:
            exact = [r for r in rows if r[1].clean_title == clean]
            rows = exact or rows
        if len(rows) > 1:
            titles = ", ".join(m.title for _, m in rows)
            raise MultipleSeriesFoundError(f"Expected one series, but found {len(rows)}. Matching series: {titles}", titles)
        return self.to_domain(*rows[0]) if rows else None

    def find_by_title(self, title: str, year: int | None = None) -> Series | None:
        return self.find_by_clean_title(tv_parser.clean_series_title(title) or "", year)

    def find_by_title_inexact(self, title: str) -> Series | None:
        """FindByTitleInexact: the leftmost, longest series clean title inside the release title."""
        clean = tv_parser.clean_series_title(title) or ""
        found = [(clean.find(m.clean_title), -len(m.clean_title), s, m) for s, m in self.db.query(SeriesRow, SeriesMetadataRow).join(SeriesMetadataRow, SeriesRow.series_metadata_id == SeriesMetadataRow.id) if m.clean_title and m.clean_title in clean]
        if not found:
            return None
        _, _, row, meta = min(found, key=lambda f: (f[0], f[1]))
        return self.to_domain(row, meta)
