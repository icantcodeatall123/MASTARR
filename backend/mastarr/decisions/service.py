"""Running the decision engine on Mastarr's data.

`decision_config` reads Settings > Indexers > Options and Media Management into DecisionConfig.
`context_for` builds the decision context from the database: custom formats, quality definitions, indexers (minimum
seeders, required flags, tags), indexers in backoff and the VPN grab block. Library searches add the queue, blocklist
and history (`movies.search.library_context`, `tv.files`); without them the specifications that read them accept.

`evaluate_search` evaluates the Indexers page's free-text search, which has no library title: each release is checked
with the release-level specifications against a stand-in title carrying the chosen profile, ranked with the release
comparer, and every evaluation is stored in release_evaluations with its rejection reasons. Searches from a movie or
series page run the full engine instead (`movies.search`, `tv.search`).
"""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from mastarr import settings
from mastarr.customformats import calculation
from mastarr.customformats import service as customformats
from mastarr.decisions import profile as profiles
from mastarr.decisions.context import IndexerInfo, MovieDecisionContext, QualitySize
from mastarr.decisions.core import DecisionConfig, DownloadDecision, ProperDownloadTypes, Rejection, ReleaseDecisionInformation, SearchCriteria
from mastarr.decisions.movie import specifications as specs
from mastarr.decisions.movie.comparer import prioritize
from mastarr.decisions.movie.maker import DownloadDecisionMaker, release_source
from mastarr.decisions.movie.models import DownloadRejectionReason, Movie, MovieMetadata, RemoteMovie
from mastarr.indexers import service as indexer_service
from mastarr.indexers import status as indexer_status
from mastarr.indexers.describe import guess_media_type
from mastarr.indexers.release import ReleaseInfo
from mastarr.models import MovieMetadataRow, QualityDefinitionRow, QualityProfileRow, ReleaseEvaluationRow
from mastarr.parser.movie.languages import IsoLanguages
from mastarr.parser.tv import parser as tv_parser
from mastarr.settings.sections import DownloadClientsConfig, IndexerOptions, MediaManagementSettings

log = logging.getLogger(__name__)

# Release-level specifications: everything that doesn't need a library title, file, queue or history.
MOVIE_RELEASE_SPECIFICATIONS: tuple[type[specs.Specification], ...] = (
    specs.BlockedIndexerSpecification,
    specs.CustomFormatAllowedByProfileSpecification,
    specs.HardcodeSubsSpecification,
    specs.MinimumAgeSpecification,
    specs.NotSampleSpecification,
    specs.ProfileMaximumSizeSpecification,  # the size limit lives in the profile (none on Settings > Indexers)
    specs.ProtocolSpecification,
    specs.QualityAllowedByProfileSpecification,
    specs.RawDiskSpecification,
    specs.RequiredIndexerFlagsSpecification,
    specs.TorrentSeedingSpecification,
)
# Need the movie's runtime and original language, so they only run when its metadata is known.
MOVIE_METADATA_SPECIFICATIONS: tuple[type[specs.Specification], ...] = (specs.AcceptableSizeSpecification, specs.LanguageSpecification)
# The same checks exist in Sonarr with the same rules (Sonarr DecisionEngine/Specifications).
TV_RELEASE_SPECIFICATIONS: tuple[type[specs.Specification], ...] = (
    specs.BlockedIndexerSpecification,
    specs.CustomFormatAllowedByProfileSpecification,
    specs.NotSampleSpecification,
    specs.ProtocolSpecification,
    specs.QualityAllowedByProfileSpecification,
    specs.RawDiskSpecification,
    specs.TorrentSeedingSpecification,
)


def decision_config(db: Session) -> DecisionConfig:
    options = settings.get(db, IndexerOptions)
    media = settings.get(db, MediaManagementSettings)
    downloads = settings.get(db, DownloadClientsConfig)
    return DecisionConfig(
        download_propers_and_repacks=ProperDownloadTypes(media.download_propers_and_repacks),
        enable_completed_download_handling=downloads.enable_completed_download_handling,
        availability_delay=options.availability_delay,
        allow_hardcoded_subs=options.allow_hardcoded_subs,
        whitelisted_hardcoded_subs=options.whitelisted_hardcoded_subs,
        reject_upscaled=options.reject_upscaled,
        reject_3d=options.reject_3d,
        prefer_indexer_flags=options.prefer_indexer_flags,
        auto_unmonitor_previously_downloaded_episodes=media.auto_unmonitor_previously_downloaded_episodes,
        episode_search_delay=options.episode_search_delay,
        season_pack_upgrade=media.season_pack_upgrade,
        season_pack_upgrade_threshold=media.season_pack_upgrade_threshold,
    )


def context_for(db: Session, media_type: str, config: DecisionConfig | None = None) -> MovieDecisionContext:
    sizes = {
        row.quality_id: QualitySize(row.min_size, row.max_size, row.preferred_size)
        for row in db.query(QualityDefinitionRow).filter_by(media_type=media_type)
    }
    definitions, _ = indexer_service.load_definitions(db, None, filter_blocked=False)
    indexers = {
        d.id: IndexerInfo(d.id, d.name, d.settings.minimum_seeders, tuple(d.settings.required_flags), frozenset(d.tags)) for d in definitions
    }
    now = datetime.now(UTC)
    blocked = {
        s.provider_id: s.disabled_till for s in indexer_status.all_statuses(db) if s.disabled_till is not None and _aware(s.disabled_till) > now
    }
    return MovieDecisionContext(
        config=config or decision_config(db),
        formats=customformats.load(db, media_type),
        quality_sizes=sizes,
        indexers=indexers,
        blocked_indexers=blocked,
    )


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


def default_profile(db: Session, media_type: str) -> QualityProfileRow | None:
    return db.query(QualityProfileRow).filter_by(media_type=media_type).order_by(QualityProfileRow.id).first()


def _movie_metadata(db: Session, tmdb_id: int | None, imdb_id: str | None) -> MovieMetadata | None:
    row = None
    if tmdb_id:
        row = db.query(MovieMetadataRow).filter_by(tmdb_id=tmdb_id).first()
    if row is None and imdb_id:
        row = db.query(MovieMetadataRow).filter_by(imdb_id=imdb_id).first()
    if row is None:
        return None
    iso = IsoLanguages.find(row.original_language) if row.original_language else None

    def at(value: Any) -> datetime | None:
        return datetime(value.year, value.month, value.day, tzinfo=UTC) if value else None

    return MovieMetadata(
        tmdb_id=row.tmdb_id,
        imdb_id=row.imdb_id,
        title=row.title,
        year=row.year,
        runtime=row.runtime,
        in_cinemas=at(row.in_cinemas),
        physical_release=at(row.physical_release),
        digital_release=at(row.digital_release),
        original_language=iso.language if iso else None,  # type: ignore[arg-type]
    )


def _stand_in(profile: profiles.QualityProfile, metadata: MovieMetadata | None) -> Movie:
    """The title a release is judged against until it can be mapped to the library."""
    # Unknown metadata: no original language, so Original language conditions don't match by accident.
    return Movie(id=0, quality_profile=profile, metadata=metadata or MovieMetadata(original_language=None))  # type: ignore[arg-type]


def _tv_decisions(context: MovieDecisionContext, title: Movie, releases: list[ReleaseInfo], criteria: SearchCriteria) -> list[DownloadDecision[RemoteMovie]]:
    maker = DownloadDecisionMaker(context, lambda *_: title, [cls(context) for cls in TV_RELEASE_SPECIFICATIONS])
    source = release_source(False, criteria)
    decisions: list[DownloadDecision[RemoteMovie]] = []
    for release in releases:
        try:
            parsed = tv_parser.parse_title(release.title)
            if parsed is None or not parsed.series_title:
                parsed = calculation.tv_parse(release.title)
                remote = RemoteMovie(release=release, parsed=parsed, languages=list(parsed.languages), release_source=source)
                decisions.append(DownloadDecision(remote, [Rejection(DownloadRejectionReason.UnableToParse, "Unable to parse release")]))
                continue
            remote = RemoteMovie(release=release, parsed=parsed, movie=title, languages=list(parsed.languages), release_source=source, download_allowed=True)
            remote.custom_formats = calculation.parse_custom_formats(calculation.tv_input(parsed, release.size, int(release.tv_flags())), context.formats)
            remote.custom_format_score = title.quality_profile.calculate_custom_format_score(remote.custom_formats)
            decisions.append(maker.decision_for_report(remote, ReleaseDecisionInformation(False, criteria)))
        except Exception:  # noqa: BLE001 - DownloadDecisionMaker: one bad release must not stop the others
            log.exception("Couldn't process release.")
            remote = RemoteMovie(release=release, release_source=source)
            decisions.append(DownloadDecision(remote, [Rejection(DownloadRejectionReason.Error, "Unexpected error processing release")]))
    return decisions


def evaluate_search(
    db: Session,
    releases: Iterable[ReleaseInfo],
    requested_type: str,
    profile_id: int | None = None,
    tmdb_id: int | None = None,
    imdb_id: str | None = None,
) -> dict[str, Any]:
    """Evaluate interactive search results. Returns {"profiles": {media_type: id}, "evaluations": {guid: {...}}}."""
    by_type: dict[str, list[ReleaseInfo]] = {"movie": [], "tv": []}
    for release in releases:
        by_type[guess_media_type(release, requested_type)].append(release)

    chosen = db.get(QualityProfileRow, profile_id) if profile_id else None
    config = decision_config(db)
    criteria = SearchCriteria(user_invoked_search=True, interactive_search=True)
    evaluations: dict[str, dict[str, Any]] = {}
    used: dict[str, int] = {}
    rows: list[ReleaseEvaluationRow] = []

    for media_type, items in by_type.items():
        if not items:
            continue
        row = chosen if chosen is not None and chosen.media_type == media_type else default_profile(db, media_type)
        if row is None:
            continue
        used[media_type] = row.id
        context = context_for(db, media_type, config)
        profile = profiles.from_row(row, context.formats)
        if media_type == "movie":
            metadata = _movie_metadata(db, tmdb_id, imdb_id)
            classes = MOVIE_RELEASE_SPECIFICATIONS + (MOVIE_METADATA_SPECIFICATIONS if metadata is not None else ())
            title = _stand_in(profile, metadata)
            maker = DownloadDecisionMaker(context, lambda *_: title, [cls(context) for cls in classes])
            decisions = maker.get_search_decision(items, criteria)
        else:
            title = _stand_in(profile, None)
            decisions = _tv_decisions(context, title, items, criteria)

        for weight, decision in enumerate(prioritize(decisions, context), start=1):
            remote = decision.subject
            evaluation = _evaluation(remote, decision, weight, row.id, media_type)
            evaluations[remote.release.guid] = evaluation
            rows.append(
                ReleaseEvaluationRow(
                    source=remote.release_source,
                    media_type=media_type,
                    guid=remote.release.guid,
                    title=remote.release.title,
                    indexer_id=remote.release.indexer_id or None,
                    indexer=remote.release.indexer or "",
                    profile_id=row.id,
                    quality=evaluation["quality_name"],
                    custom_formats=evaluation["custom_formats"],
                    custom_format_score=evaluation["custom_format_score"],
                    approved=decision.approved,
                    rejections=[r.to_dict() for r in decision.rejections],
                )
            )
    db.add_all(rows)
    db.flush()
    return {"profiles": used, "evaluations": evaluations}


def _evaluation(remote: RemoteMovie, decision: DownloadDecision[RemoteMovie], weight: int, profile_id: int, media_type: str) -> dict[str, Any]:
    quality = remote.parsed.quality if remote.parsed is not None else None
    return {
        "media_type": media_type,
        "profile_id": profile_id,
        "quality_name": quality.quality.name if quality is not None else None,
        "custom_formats": [f.name for f in remote.custom_formats],
        "custom_format_score": remote.custom_format_score,
        "approved": decision.approved,
        "temporarily_rejected": decision.temporarily_rejected,
        "rejections": [r.message for r in decision.rejections],
        "rejection_details": [r.to_dict() for r in decision.rejections],
        "release_weight": weight,
    }
