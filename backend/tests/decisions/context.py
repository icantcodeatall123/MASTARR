"""A MovieDecisionContext whose custom format lookups can be fixed, like Radarr's mocked ICustomFormatCalculationService."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import DecisionConfig, ProperDownloadTypes
from mastarr.decisions.movie.models import Movie, MovieFile, MovieHistory, RemoteMovie


@dataclass
class FakeContext(MovieDecisionContext):
    file_formats: list[CustomFormat] | None = None
    remote_formats: list[CustomFormat] | None = None
    history_formats: list[CustomFormat] | None = None

    def formats_for_file(self, movie_file: MovieFile, movie: Movie) -> list[CustomFormat]:
        return self.file_formats if self.file_formats is not None else super().formats_for_file(movie_file, movie)

    def formats_for_remote(self, remote: RemoteMovie, size: int) -> list[CustomFormat]:
        return self.remote_formats if self.remote_formats is not None else super().formats_for_remote(remote, size)

    def formats_for_history(self, history: MovieHistory, movie: Movie) -> list[CustomFormat]:
        return self.history_formats if self.history_formats is not None else super().formats_for_history(history, movie)


def context(propers: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade, **kwargs: Any) -> FakeContext:
    config = kwargs.pop("config", None) or DecisionConfig(download_propers_and_repacks=propers)
    return FakeContext(config=config, **kwargs)
