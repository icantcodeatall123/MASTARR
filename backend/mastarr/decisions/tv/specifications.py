"""Sonarr's download decision specifications.

The release-level checks are the same classes the movie engine uses (Sonarr's versions have the same rules and
messages): blocked indexer, blocklist, custom format minimum, maximum size, minimum age, sample, protocol, quality
allowed, raw disk, torrent seeding, indexer tags, repack, VPN protection. The episode-level ones are ported from Sonarr
src/NzbDrone.Core/DecisionEngine/Specifications/{AcceptableSize,FullSeason,MultiSeason,SplitEpisode,SameEpisodesGrab,
UpgradeAllowed,UpgradeDisk,Queue,AlreadyImported}Specification.cs, RssSync/{MonitoredEpisode,History,Proper,
DeletedEpisodeFile}Specification.cs and Search/{EpisodeRequested,SeasonMatch,SingleEpisodeSearchMatch,Series}Specification.cs.
TODO(ref): release profiles are deferred, so AirDateSpecification accepts everything and season packs always need every
episode aired; SeasonPackOnly needs the indexer's season search maximum single episode age (not offered); scene
numbering and anime (AnimeVersionUpgrade) are deferred. Size limits come from the quality definitions (Settings > Quality);
Sonarr keeps them per profile item but sets every profile from that page, so only hand-edited profiles differ.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from mastarr.decisions.core import (
    DownloadSpecDecision,
    ProperDownloadTypes,
    ReleaseDecisionInformation,
    SpecificationPriority,
    UpgradeableRejectReason,
    megabytes,
    size_suffix,
)
from mastarr.decisions.movie import specifications as shared
from mastarr.decisions.movie.models import DownloadRejectionReason as R
from mastarr.decisions.movie.specifications import DISK, HISTORY, QUEUE, Specification, _aware, _upgrade_rejection, naming_queued
from mastarr.decisions.tv.context import SeriesDecisionContext
from mastarr.decisions.profile import QualityModelComparer
from mastarr.decisions.tv.models import EpisodeHistoryEventType, RemoteEpisode
from mastarr.indexers.release import DownloadProtocol

Decision = DownloadSpecDecision[R]


class TvSpecification(Specification):
    context: SeriesDecisionContext

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        raise NotImplementedError


class AcceptableSizeSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        quality = subject.parsed.quality.quality
        if subject.parsed.special or subject.release.size == 0:
            return Decision.accept()
        series = subject.series
        assert series is not None
        series_runtime = series.runtime
        if series_runtime == 0:
            first_season = min((s.season_number for s in series.seasons if s.season_number > 0), default=None)
            # Sonarr only assumes 45 minutes for a new show's first season, within a day of the pilot airing.
            season = self.context.episodes_in_season(series.id, first_season) if first_season is not None else []
            in_release = sorted((e for e in subject.episodes if e.season_number == first_season), key=lambda e: e.episode_number)
            pilot = season[0] if season else (in_release[0] if in_release else None)
            if pilot is not None and subject.episodes and subject.episodes[0].season_number == pilot.season_number:
                grace_end = (pilot.air_date_utc or _aware(subject.release.publish_date)) + timedelta(hours=24)
                if all(e.air_date_utc is None or e.air_date_utc < grace_end for e in subject.episodes):
                    series_runtime = 45
        runtime = sum(e.runtime if e.runtime > 0 else series_runtime for e in subject.episodes)
        if runtime == 0:
            return Decision.reject(R.UnknownRuntime, "Runtime of all episodes is 0, unable to validate size until it is available")
        definition = self.context.quality_size(quality)
        runtime_message = f"{runtime}min" if len(subject.episodes) == 1 else f"{len(subject.episodes)} episodes totalling {runtime}min"
        if definition.min_size is not None:
            min_size = int(megabytes(definition.min_size) * runtime)
            if subject.release.size < min_size:
                return Decision.reject(R.BelowMinimumSize, "{0} is smaller than minimum allowed {1} (for {2})", size_suffix(subject.release.size), size_suffix(min_size), runtime_message)
        if definition.max_size:
            max_size = int(megabytes(definition.max_size) * runtime)
            if subject.release.size > max_size:
                return Decision.reject(R.AboveMaximumSize, "{0} is larger than maximum allowed {1} (for {2})", size_suffix(subject.release.size), size_suffix(max_size), runtime_message)
        return Decision.accept()


class ProfileMaximumSizeSpecification(TvSpecification):
    """Mastarr's addition: a TV profile's size limit is per episode, and a release may be that times the episodes it
    holds (a season pack: the limit times the season's episodes), like Sonarr's per-quality sizes."""

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        series = subject.series
        profile = series.quality_profile if series is not None else None
        limit = profile.max_file_size if profile is not None else None
        if not limit or subject.release.size == 0 or not subject.episodes:
            return Decision.accept()
        per_episode = int(limit * 1024**3)
        count = len(subject.episodes)
        allowed = per_episode * count
        if subject.release.size > allowed:
            if count == 1:
                return Decision.reject(R.ProfileMaximumSizeExceeded, "{0} is larger than {1}, the most the {2} profile grabs an episode", size_suffix(subject.release.size), size_suffix(allowed), profile.name)
            return Decision.reject(
                R.ProfileMaximumSizeExceeded,
                "{0} is larger than {1}, the most the {2} profile grabs for {3} episodes ({4} an episode)",
                size_suffix(subject.release.size), size_suffix(allowed), profile.name, count, size_suffix(per_episode),
            )
        return Decision.accept()


class FullSeasonSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if subject.parsed.full_season:
            limit = datetime.now(UTC) + timedelta(hours=24)
            if any(e.air_date_utc is None or e.air_date_utc > limit for e in subject.episodes):
                return Decision.reject(R.FullSeasonNotAired, "Full season release rejected. All episodes haven't aired yet.")
        return Decision.accept()


class MultiSeasonSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if subject.parsed.is_multi_season:
            return Decision.reject(R.MultiSeason, "Multi-season releases are not supported")
        return Decision.accept()


class SplitEpisodeSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if subject.parsed.is_split_episode:
            return Decision.reject(R.SplitEpisode, "Split episode releases are not supported")
        return Decision.accept()


class SameEpisodesGrabSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        ids = {e.id for e in subject.episodes}
        for file_id in {e.episode_file_id for e in subject.episodes if e.episode_file_id != 0}:
            if {e.id for e in self.context.episodes_in_file(file_id)} - ids:
                return Decision.reject(R.ExistingFileHasMoreEpisodes, "Episode file on disk contains more episodes than this release contains")
        return Decision.accept()


def _files(subject: RemoteEpisode) -> list[Any]:
    return [e.episode_file for e in subject.episodes if e.episode_file_id != 0 and e.episode_file is not None]


class UpgradeAllowedSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        series = subject.series
        assert series is not None
        # Mastarr: with season pack upgrades set to Any, a pack that brings a missing episode is grabbed even when the
        # profile doesn't allow upgrades (Sonarr still rejects it here)
        if subject.parsed.full_season and self.context.config.season_pack_upgrade == "any" and any(e.episode_file_id == 0 for e in subject.episodes):
            return Decision.accept()
        for file in _files(subject):
            formats = self.context.formats_for_file(file, series)
            if not self.upgradable.is_upgrade_allowed(series.quality_profile, file.quality, formats, subject.parsed.quality, subject.custom_formats):
                return Decision.reject(R.QualityUpgradesDisabled, "Existing file and the Quality profile does not allow upgrades")
        return Decision.accept()


class UpgradeDiskSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        series = subject.series
        assert series is not None
        profile = series.quality_profile
        if subject.parsed.full_season:
            total = len(subject.episodes)
            if total == 0:
                return Decision.accept()
            # Count missing episodes as upgradable
            upgraded = sum(1 for e in subject.episodes if e.episode_file_id == 0)
            existing = _files(subject)
            if not existing:
                return Decision.accept()
            for file in existing:
                formats = self.context.formats_for_file(file, series)
                if not self.upgradable.cutoff_not_met(profile, file.quality, formats, subject.parsed.quality):
                    continue
                if self.upgradable.is_upgradable(profile, file.quality, formats, subject.parsed.quality, subject.custom_formats) == UpgradeableRejectReason.None_:
                    upgraded += 1
            mode = self.context.config.season_pack_upgrade
            threshold = self.context.config.season_pack_upgrade_threshold
            percentage = upgraded / total * 100
            if mode == "any":
                if upgraded > 0:
                    return Decision.accept()
            elif percentage >= (100.0 if mode == "all" else threshold):
                return Decision.accept()
            shown = f"{percentage:.2f}".rstrip("0").rstrip(".")  # .NET "0.##"
            limit = f"{threshold:g}"
            return Decision.reject(
                R.DiskNotUpgrade, f"Season pack does not meet the upgrade criteria. Upgradable: {upgraded}/{total} ({shown}%), Mode: {mode.capitalize()}, Threshold: {limit}%"
            )
        for file in _files(subject):
            formats = self.context.formats_for_file(file, series)
            if not self.upgradable.cutoff_not_met(profile, file.quality, formats, subject.parsed.quality):
                cutoff = profile.cutoff if profile.upgrade_allowed else profile.first_allowed_quality().id
                return Decision.reject(R.DiskCutoffMet, "Existing file meets cutoff: {0}", profile.item_at(profile.get_index(cutoff)))
            reason = self.upgradable.is_upgradable(profile, file.quality, formats, subject.parsed.quality, subject.custom_formats)
            if reason != UpgradeableRejectReason.None_:
                return _upgrade_rejection(reason, profile, file.quality, formats, DISK)
        return Decision.accept()


class BetterQualitySpecification(TvSpecification):
    """Mastarr: Cutoff Unmet searches (and the scheduled search for upgrades) are for a better quality than every file
    the release would replace (episodes without one are fine). Propers, repacks and better custom format scores at the
    same quality are left to RSS and ordinary searches."""

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is None or not criteria.quality_upgrades_only:
            return Decision.accept()
        series = subject.series
        assert series is not None
        comparer = QualityModelComparer(series.quality_profile)
        for file in _files(subject):
            if comparer.compare_qualities(subject.parsed.quality.quality, file.quality.quality) <= 0:
                return Decision.reject(R.NotBetterQuality, "Not a better quality than the file ({0}): Cutoff Unmet searches only grab better quality", file.quality.quality)
        return Decision.accept()


class QueueSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        series = subject.series
        assert series is not None
        ids = {e.id for e in subject.episodes}
        profile = series.quality_profile
        for item in self.context.queue():
            remote = item.remote_episode
            if remote is None or remote.series is None or remote.series.id != series.id or not ids & {e.id for e in remote.episodes}:
                continue
            if item.tracked_download_state == "failedPending":
                continue
            queued_formats = self.context.formats_for_remote(remote, item.size)
            if not self.upgradable.cutoff_not_met(profile, remote.parsed.quality, queued_formats, subject.parsed.quality):
                return naming_queued(Decision.reject(R.QueueCutoffMet, "Release in queue already meets cutoff: {0}", remote.parsed.quality), remote)
            reason = self.upgradable.is_upgradable(profile, remote.parsed.quality, queued_formats, subject.parsed.quality, subject.custom_formats)
            if reason != UpgradeableRejectReason.None_:
                return naming_queued(_upgrade_rejection(reason, profile, remote.parsed.quality, queued_formats, QUEUE), remote)
            if self.upgradable.is_revision_upgrade(remote.parsed.quality, subject.parsed.quality) and self.config.download_propers_and_repacks == ProperDownloadTypes.DoNotUpgrade:
                return Decision.reject(R.QueuePropersDisabled, "Proper downloading is disabled")
        return Decision.accept()


class AlreadyImportedSpecification(TvSpecification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if not self.config.enable_completed_download_handling:
            return Decision.accept()
        for episode in subject.episodes:
            if not episode.has_file:
                continue
            history = sorted(self.context.history_for_episode(episode.id), key=lambda h: h.date, reverse=True)
            last_grabbed = next((h for h in history if h.event_type == EpisodeHistoryEventType.Grabbed), None)
            if last_grabbed is None:
                continue
            imported = next((h for h in history if h.event_type == EpisodeHistoryEventType.DownloadFolderImported and h.download_id == last_grabbed.download_id), None)
            if imported is None or last_grabbed.quality == imported.quality:
                continue
            release = subject.release
            if release.download_protocol == DownloadProtocol.TORRENT and release.info_hash and release.info_hash.upper() == last_grabbed.download_id:
                return Decision.reject(R.AlreadyImportedSameHash, "Has same torrent hash as a grabbed and imported release")
            if release.title.casefold() == last_grabbed.source_title.casefold():
                return Decision.reject(R.AlreadyImportedSameName, "Has same release name as a grabbed and imported release")
        return Decision.accept()


class RepackSpecification(TvSpecification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        propers = self.config.download_propers_and_repacks
        if not subject.parsed.quality.revision.is_repack or propers == ProperDownloadTypes.DoNotPrefer:
            return Decision.accept()
        group = subject.parsed.release_group
        for file in _files(subject):
            if not self.upgradable.is_revision_upgrade(file.quality, subject.parsed.quality):
                continue
            if propers == ProperDownloadTypes.DoNotUpgrade:
                return Decision.reject(R.RepackDisabled, "Repack downloading is disabled")
            if not file.release_group or not file.release_group.strip():
                return Decision.reject(R.RepackUnknownReleaseGroup, "Unable to determine release group for the existing file")
            if not group or not group.strip():
                return Decision.reject(R.RepackUnknownReleaseGroup, "Unable to determine release group for this release")
            if file.release_group.casefold() != group.casefold():
                return Decision.reject(R.RepackReleaseGroupDoesNotMatch, "Release is a repack for a different release group. Release Group: {0}. File release group: {1}", group, file.release_group)
        return Decision.accept()


# -- RSS sync and search -----------------------------------------------------------------------------------


class MonitoredEpisodeSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is not None and not getattr(criteria, "monitored_episodes_only", True):
            return Decision.accept()
        assert subject.series is not None
        if not subject.series.monitored:
            return Decision.reject(R.SeriesNotMonitored, "Series is not monitored")
        if not subject.series.has_profile:
            return Decision.reject(R.NoQualityProfile, "Series has no quality profile (managed by hand)")
        monitored = sum(1 for e in subject.episodes if e.monitored)
        if monitored == len(subject.episodes):
            return Decision.accept()
        if len(subject.episodes) == 1:
            return Decision.reject(R.EpisodeNotMonitored, "Episode is not monitored")
        return Decision.reject(R.EpisodeNotMonitored, "One or more episodes is not monitored")


class ProperSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if information.search_criteria is not None:
            return Decision.accept()
        propers = self.config.download_propers_and_repacks
        if propers == ProperDownloadTypes.DoNotPrefer:
            return Decision.accept()
        today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
        for file in _files(subject):
            if self.upgradable.is_revision_upgrade(file.quality, subject.parsed.quality):
                if propers == ProperDownloadTypes.DoNotUpgrade:
                    return Decision.reject(R.PropersDisabled, "Proper downloading is disabled")
                if _aware(file.date_added) < today - timedelta(days=7):
                    return Decision.reject(R.ProperForOldFile, "Proper for old file")
        return Decision.accept()


class DeletedEpisodeFileSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if not self.config.auto_unmonitor_previously_downloaded_episodes or information.search_criteria is not None:
            return Decision.accept()
        missing = [f for f in {id(f): f for f in _files(subject)}.values() if f.path and not self.context.file_exists(f.path)]
        if missing:
            return Decision.reject(R.EpisodeNotMonitored, "Episode is not monitored")
        return Decision.accept()


class HistorySpecification(TvSpecification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        if information.search_criteria is not None:
            return Decision.accept()
        series = subject.series
        assert series is not None
        cdh = self.config.enable_completed_download_handling
        profile = series.quality_profile
        for episode in subject.episodes:
            recent_grab = self.context.most_recent_for_episode(episode.id)
            if recent_grab is None or recent_grab.event_type != EpisodeHistoryEventType.Grabbed:
                continue
            recent = _aware(recent_grab.date) > datetime.now(UTC) - timedelta(hours=12)
            if not recent and cdh:
                continue
            formats = self.context.formats_for_history(recent_grab, series)
            cutoff_unmet = self.upgradable.cutoff_not_met(profile, recent_grab.quality, formats, subject.parsed.quality)
            reason = self.upgradable.is_upgradable(profile, recent_grab.quality, formats, subject.parsed.quality, subject.custom_formats)
            if not cutoff_unmet:
                if recent:
                    return Decision.reject(R.HistoryRecentCutoffMet, "Recent grab event in history already meets cutoff: {0}", recent_grab.quality)
                return Decision.reject(R.HistoryCdhDisabledCutoffMet, "CDH is disabled and grab event in history already meets cutoff: {0}", recent_grab.quality)
            if reason != UpgradeableRejectReason.None_:
                return _upgrade_rejection(reason, profile, recent_grab.quality, formats, HISTORY, "Recent" if recent else "CDH is disabled and")
        return Decision.accept()


class SeriesSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is None or getattr(criteria, "series", None) is None:
            return Decision.accept()
        if subject.series is None or subject.series.id != criteria.series.id:
            return Decision.reject(R.WrongSeries, "Wrong series")
        return Decision.accept()


class EpisodeRequestedSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is None or not hasattr(criteria, "episodes"):
            return Decision.accept()
        if not {e.id for e in criteria.episodes} & {e.id for e in subject.episodes}:
            if not subject.episodes:
                return Decision.reject(R.WrongEpisode, "Episode wasn't requested")
            episodes = sorted(subject.episodes, key=lambda e: (e.season_number, e.episode_number))
            first, last = episodes[0], episodes[-1]
            if len(episodes) > 1:
                return Decision.reject(R.WrongEpisode, f"Episode wasn't requested: {first.season_number}x{first.episode_number}-{last.episode_number}")
            return Decision.reject(R.WrongEpisode, f"Episode wasn't requested: {first.season_number}x{first.episode_number}")
        return Decision.accept()


class AiredDelaySpecification(TvSpecification):
    """Mastarr's addition, the TV side of Radarr's availability delay: automatic grabs (RSS, scheduled searches) wait
    Settings > Indexers > Options > Episode delay hours after an episode airs, so better releases have time to
    appear. Searches you start yourself aren't held."""

    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        delay = self.config.episode_search_delay
        criteria = information.search_criteria
        if delay <= 0 or (criteria is not None and criteria.user_invoked_search):
            return Decision.accept()
        now = datetime.now(UTC)
        for episode in subject.episodes:
            aired = episode.air_date_utc
            if aired is not None and now < aired + timedelta(hours=delay):
                return Decision.reject(R.EpisodeAiredRecently, "Episode aired less than {0} hours ago; automatic grabs wait until {1}", delay, aired + timedelta(hours=delay))
        return Decision.accept()


def _season_matches(subject: RemoteEpisode, season_number: int) -> bool:
    seasons = subject.parsed.season_numbers
    return season_number in seasons if seasons else season_number == subject.mapped_season_number


class SeasonMatchSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is None or getattr(criteria, "kind", None) != "season":
            return Decision.accept()
        if not _season_matches(subject, criteria.season_number):
            return Decision.reject(R.WrongSeason, "Wrong season")
        return Decision.accept()


class SingleEpisodeSearchMatchSpecification(TvSpecification):
    def is_satisfied_by(self, subject: RemoteEpisode, information: ReleaseDecisionInformation) -> Decision:  # type: ignore[override]
        criteria = information.search_criteria
        if criteria is None or getattr(criteria, "kind", None) != "episode":
            return Decision.accept()
        if not _season_matches(subject, criteria.season_number):
            return Decision.reject(R.WrongSeason, "Wrong season")
        if not subject.parsed.episode_numbers:
            return Decision.reject(R.FullSeason, "Full season pack")
        if criteria.episode_number not in subject.parsed.episode_numbers:
            return Decision.reject(R.WrongEpisode, "Wrong episode")
        return Decision.accept()


class TvUnwantedVersionSpecification(shared.UnwantedVersionSpecification):
    three_d = shared.THREE_D_REGEX


class TvHardcodeSubsSpecification(Specification):
    """Radarr's HardcodeSubsSpecification for episodes too (Sonarr has none; Mastarr after Mediarium): the release
    name is read with Radarr's hardcoded subs pattern."""

    def is_satisfied_by(self, subject: RemoteEpisode, information: Any) -> Decision:
        from mastarr.parser.movie.parser import parse_hardcode_subs

        hardcode_subs = parse_hardcode_subs(subject.release.title) if subject.release is not None else None
        if self.config.allow_hardcoded_subs or not hardcode_subs or not hardcode_subs.strip():
            return Decision.accept()
        whitelisted = self.config.whitelisted_hardcoded_subs.split(",")
        if any(t.strip() and t.lower() in hardcode_subs.lower() for t in whitelisted):
            return Decision.accept()
        return Decision.reject(R.HardcodeSubtitles, "Hardcode subs found: {0}", hardcode_subs)


SHARED = (
    shared.BlockedIndexerSpecification,
    shared.BlocklistSpecification,
    shared.CustomFormatAllowedByProfileSpecification,
    shared.IndexerTagSpecification,
    shared.MinimumAgeSpecification,
    shared.NotSampleSpecification,
    shared.ProtocolSpecification,
    shared.QualityAllowedByProfileSpecification,
    shared.RawDiskSpecification,
    shared.TorrentSeedingSpecification,
)


def default_specifications(context: SeriesDecisionContext) -> list[Specification]:
    """Every specification Sonarr registers that Mastarr offers, plus VPN protection."""
    tv = (
        AcceptableSizeSpecification,
        AiredDelaySpecification,
        AlreadyImportedSpecification,
        DeletedEpisodeFileSpecification,
        EpisodeRequestedSpecification,
        FullSeasonSpecification,
        HistorySpecification,
        MonitoredEpisodeSpecification,
        MultiSeasonSpecification,
        ProfileMaximumSizeSpecification,
        ProperSpecification,
        QueueSpecification,
        RepackSpecification,
        SameEpisodesGrabSpecification,
        SeasonMatchSpecification,
        SeriesSpecification,
        SingleEpisodeSearchMatchSpecification,
        SplitEpisodeSpecification,
        TvHardcodeSubsSpecification,
        TvUnwantedVersionSpecification,
        UpgradeAllowedSpecification,
        UpgradeDiskSpecification,
        BetterQualitySpecification,
    )
    return [cls(context) for cls in (*SHARED, *tv)]
