"""SQLAlchemy models. Importing this package registers every table on Base.metadata."""

from mastarr.models.achievement import AchievementRow
from mastarr.models.blocklist import BlocklistRow
from mastarr.models.collection import MovieCollectionRow
from mastarr.models.customformat import CustomFormatRow
from mastarr.models.decision import ReleaseEvaluationRow
from mastarr.models.download import DownloadClientRow, DownloadClientStatusRow, GrabRow, RemotePathMappingRow
from mastarr.models.history import HistoryEventType, HistoryRow
from mastarr.models.indexer import IndexerRow, IndexerStatusRow
from mastarr.models.media import MediaRow, MediaSeasonRow, MediaStatus
from mastarr.models.moves import ScheduledMoveRow
from mastarr.models.recyclebin import RecycledRow
from mastarr.models.upgrades import UpgradeSearchRow
from mastarr.models.serverstats import PlexPlayRow, PlexStreamRow
from mastarr.models.metadata import AlternativeTitleRow, ImdbRatingRow, MovieMetadataRow, SeriesMetadataRow
from mastarr.models.movie import MovieFileRow, MovieRow, RootFolderRow, SubtitleFileRow
from mastarr.models.notification import Notification
from mastarr.models.people import MonitoredPersonRow
from mastarr.models.poster import PosterAssetRow
from mastarr.models.quality import QualityDefinitionRow, QualityProfileRow
from mastarr.models.request import MediaRequestRow, MediaRequestStatus, SeasonRequestRow, WatchlistItemRow, WatchlistSyncRow
from mastarr.models.series import EpisodeFileRow, EpisodeRow, SeriesRow
from mastarr.models.setting import Setting
from mastarr.models.nas import NasShareRow
from mastarr.models.subtitles import SubtitleSearchRow
from mastarr.models.tag import Tag
from mastarr.models.task import ScheduledTask
from mastarr.models.user import User, UserSession

__all__ = [
    "PosterAssetRow",
    "AchievementRow",
    "AlternativeTitleRow",
    "BlocklistRow",
    "CustomFormatRow",
    "DownloadClientRow",
    "DownloadClientStatusRow",
    "EpisodeFileRow",
    "EpisodeRow",
    "GrabRow",
    "HistoryEventType",
    "HistoryRow",
    "MediaRequestRow",
    "MediaRequestStatus",
    "MediaRow",
    "PlexPlayRow",
    "PlexStreamRow",
    "RecycledRow",
    "ScheduledMoveRow",
    "UpgradeSearchRow",
    "MediaSeasonRow",
    "MediaStatus",
    "ImdbRatingRow",
    "IndexerRow",
    "IndexerStatusRow",
    "MonitoredPersonRow",
    "MovieCollectionRow",
    "MovieFileRow",
    "MovieMetadataRow",
    "MovieRow",
    "Notification",
    "QualityDefinitionRow",
    "QualityProfileRow",
    "ReleaseEvaluationRow",
    "RemotePathMappingRow",
    "RootFolderRow",
    "ScheduledTask",
    "SeriesMetadataRow",
    "NasShareRow",
    "SubtitleSearchRow",
    "SeasonRequestRow",
    "SeriesRow",
    "Setting",
    "SubtitleFileRow",
    "Tag",
    "User",
    "UserSession",
    "WatchlistItemRow",
    "WatchlistSyncRow",
]
