"""Radarr's download decision specifications.

Ported from Radarr src/NzbDrone.Core/DecisionEngine/Specifications/*.cs, RssSync/*.cs and Search/MovieSpecification.cs,
with the same checks, order and messages. Each reads what it needs from the MovieDecisionContext.
TODO(ref): FreeSpaceSpecification (needs root folders, phase 8), ReleaseRestrictionsSpecification (release profiles
are deferred), RetentionSpecification and MinimumAge's delay (Usenet only), DelaySpecification and PendingSpecification
(delay profiles are deferred).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar

import regex

from mastarr.decisions.context import MovieDecisionContext
from mastarr.decisions.core import (
    DownloadSpecDecision,
    ProperDownloadTypes,
    RejectionType,
    ReleaseDecisionInformation,
    SpecificationPriority,
    UpgradeableRejectReason,
    concat,
    megabytes,
    size_suffix,
)
from mastarr.decisions.movie.models import DownloadRejectionReason as R
from mastarr.decisions.movie.models import MovieHistoryEventType, RemoteMovie
from mastarr.decisions.profile import QualityModelComparer
from mastarr.decisions.upgradable import UpgradableSpecification
from mastarr.indexers.release import DownloadProtocol, MovieIndexerFlags
from mastarr.parser.movie.languages import Language

log = logging.getLogger(__name__)

Decision = DownloadSpecDecision[R]


class Specification:
    priority: ClassVar[SpecificationPriority] = SpecificationPriority.Default
    type: ClassVar[RejectionType] = RejectionType.Permanent

    def __init__(self, context: MovieDecisionContext) -> None:
        self.context = context
        self.config = context.config
        self.upgradable = UpgradableSpecification(context.config)

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        raise NotImplementedError

    def __repr__(self) -> str:
        return type(self).__name__


# -- size --------------------------------------------------------------------------------------------------


class AcceptableSizeSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        quality = subject.parsed.quality.quality
        if subject.release.size == 0:
            return Decision.accept()
        definition = self.context.quality_size(quality)
        meta = subject.movie.metadata
        if meta.runtime == 0:
            log.warning("%s has no runtime information using median movie runtime of 110 minutes.", subject.movie)
            meta.runtime = 110
        if definition.min_size is not None:
            min_size = megabytes(definition.min_size) * meta.runtime
            # If the parsed size is smaller than minSize we don't want it
            if subject.release.size < min_size:
                return Decision.reject(R.BelowMinimumSize, "{0} is smaller than minimum allowed {1} (for {2})", size_suffix(subject.release.size), size_suffix(min_size), subject.movie.title)
        if not definition.max_size:
            pass
        elif meta.runtime == 0:
            return Decision.reject(R.UnknownRuntime, "Movie runtime is 0, unable to validate size until it is available")
        else:
            max_size = megabytes(definition.max_size) * meta.runtime
            # If the parsed size is greater than maxSize we don't want it
            if subject.release.size > max_size:
                return Decision.reject(R.AboveMaximumSize, "{0} is larger than maximum allowed {1} (for {2})", size_suffix(subject.release.size), size_suffix(max_size), subject.movie.title)
        return Decision.accept()


class ProfileMaximumSizeSpecification(Specification):
    """Mastarr's addition: the quality profile's maximum file size (Settings > Profiles), so a profile can keep a 1080p
    remux from taking a 4K's space. Radarr only has per-quality sizes and one maximum for every release."""

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        profile = subject.movie.quality_profile
        limit = profile.max_file_size if profile is not None else None
        size = subject.release.size
        if not limit or size == 0:
            return Decision.accept()
        maximum = int(limit * 1024**3)
        if size > maximum:
            return Decision.reject(R.ProfileMaximumSizeExceeded, "{0} is larger than {1}, the most the {2} profile grabs", size_suffix(size), size_suffix(maximum), profile.name)
        return Decision.accept()


class NotSampleSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if "sample" in subject.release.title.lower() and subject.release.size < megabytes(70):
            return Decision.reject(R.Sample, "Sample")
        return Decision.accept()


# -- indexer and release -----------------------------------------------------------------------------------


class BlockedIndexerSpecification(Specification):
    priority = SpecificationPriority.Database
    type = RejectionType.Temporary

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        disabled_till = self.context.blocked_indexers.get(subject.release.indexer_id)
        if disabled_till is not None:
            return Decision.reject(R.IndexerDisabled, f"Indexer {subject.release.indexer} is blocked till {disabled_till} due to failures, cannot grab release.")
        return Decision.accept()


class BlocklistSpecification(Specification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if self.context.blocklisted(subject.movie.id, subject.release):
            return Decision.reject(R.Blocklisted, "Release is blocklisted")
        return Decision.accept()


class MinimumAgeSpecification(Specification):
    type = RejectionType.Temporary

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if subject.release.download_protocol != "usenet":
            return Decision.accept()
        age = subject.release.age_minutes
        minimum = self.config.minimum_age
        if minimum == 0:
            return Decision.accept()
        if age < minimum:
            return Decision.reject(R.MinimumAge, "Only {0} minutes old, minimum age is {1} minutes", round(age, 1), minimum)
        return Decision.accept()


class ProtocolSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        profile = self.context.delay_profile_for_tags(subject.movie.tags)
        if subject.release.download_protocol == "usenet" and not profile.enable_usenet:
            return Decision.reject(R.ProtocolDisabled, "Usenet is not enabled for this movie")
        if subject.release.download_protocol == DownloadProtocol.TORRENT and not profile.enable_torrent:
            return Decision.reject(R.ProtocolDisabled, "Torrent is not enabled for this movie")
        return Decision.accept()


class RawDiskSpecification(Specification):
    DISC_REGEX: ClassVar[list[regex.Pattern[str]]] = [
        regex.compile(r"(?:dis[ck])(?:[-_. ]\d+[-_. ])(?:(?:(?:480|720|1080|2160)[ip]|)[-_. ])?(?:Blu\-?ray)", regex.IGNORECASE),
        regex.compile(r"(?:(?:480|720|1080|2160)[ip]|)[-_. ](?:full)[-_. ](?:Blu\-?ray)", regex.IGNORECASE),
        regex.compile(r"(?:\d?x?M?DVD-?[R59])(?:[ ._]|$)", regex.IGNORECASE),
    ]
    DVD_CONTAINERS: ClassVar[tuple[str, ...]] = ("vob", "iso")
    BLURAY_CONTAINERS: ClassVar[tuple[str, ...]] = ("m2ts",)

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if subject.release is None:
            return Decision.accept()
        for pattern in self.DISC_REGEX:
            if pattern.search(subject.release.title):
                return Decision.reject(R.Raw, "Raw Bluray/DVD release")
        container = subject.release.container
        if not container or not container.strip():
            return Decision.accept()
        if container.lower() in self.DVD_CONTAINERS:
            return Decision.reject(R.Raw, "Raw DVD release")
        if container.lower() in self.BLURAY_CONTAINERS:
            return Decision.reject(R.Raw, "Raw Bluray release")
        return Decision.accept()


class RequiredIndexerFlagsSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        release = subject.release
        indexer = self.context.indexers.get(release.indexer_id) if release is not None else None
        if release is None or indexer is None or not indexer.required_flags:
            return Decision.accept()
        flags = release.movie_flags()
        required = MovieIndexerFlags(0)
        for flag in indexer.required_flags:
            if flags & flag == flag:
                return Decision.accept()
            required |= flag
        return Decision.reject(R.RequiredFlags, "None of the required indexer flags {0} where found. Found flags: {1}", _flag_string(required), _flag_string(flags))


def _flag_string(flags: MovieIndexerFlags) -> str:
    """Enum.ToString of a [Flags] value ("G_Freeleech, G_Internal", or "0")."""
    names = [f.name for f in MovieIndexerFlags if f in flags and f.name]
    return ", ".join(names) if names else "0"


class TorrentSeedingSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        release = subject.release
        if release is None or release.download_protocol != DownloadProtocol.TORRENT or release.indexer_id == 0:
            return Decision.accept()
        indexer = self.context.indexers.get(release.indexer_id)
        if indexer is None:
            return Decision.accept()
        if release.seeders is not None and release.seeders < indexer.minimum_seeders:
            return Decision.reject(R.MinimumSeeders, "Not enough seeders: {0}. Minimum seeders: {1}", release.seeders, indexer.minimum_seeders)
        return Decision.accept()


class HardcodeSubsSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        hardcode_subs = subject.parsed.hardcoded_subs
        if self.config.allow_hardcoded_subs or not hardcode_subs or not hardcode_subs.strip():
            return Decision.accept()
        whitelisted = self.config.whitelisted_hardcoded_subs.split(",")
        if any(t.strip() and t.lower() in hardcode_subs.lower() for t in whitelisted):
            return Decision.accept()
        return Decision.reject(R.HardcodeSubtitles, "Hardcode subs found: {0}", hardcode_subs)


# TRaSH Guides' "Upscaled" and "3D" custom formats (Mediarium skips both out of the box). A movie's 3D tag must come
# after its year, so titles like Step Up 3D aren't caught; a series has no year, so anywhere counts.
UPSCALED_REGEX = regex.compile(r"\b(?<!re)(?:upscaled?|up-scaled?|ai[ ._-]?(?:upscaled?|enhanced?)|regraded?)\b|(?-i:\bUPS\b)", regex.IGNORECASE)
_THREE_D = r"\b(?:3d|h?sbs|half[ ._-]?(?:ou|sbs|tab)|full[ ._-]?sbs)\b"
THREE_D_REGEX = regex.compile(_THREE_D, regex.IGNORECASE)
MOVIE_THREE_D_REGEX = regex.compile(r"\b(?:19|20)\d{2}\b.*" + _THREE_D, regex.IGNORECASE)


class UnwantedVersionSpecification(Specification):
    """Mastarr's (after Mediarium's "skip bad releases"): upscaled and 3D releases, by their names. Settings >
    Indexers > Options turns each off."""

    three_d = MOVIE_THREE_D_REGEX

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        title = subject.release.title if subject.release is not None else ""
        if self.config.reject_upscaled and UPSCALED_REGEX.search(title):
            return Decision.reject(R.Upscaled, "Upscaled release")
        if self.config.reject_3d and self.three_d.search(title):
            return Decision.reject(R.ThreeD, "3D release")
        return Decision.accept()


# -- profile -----------------------------------------------------------------------------------------------


class QualityAllowedByProfileSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        profile = subject.movie.quality_profile
        quality_or_group = profile.item_at(profile.get_index(subject.parsed.quality.quality))
        if not quality_or_group.allowed:
            return Decision.reject(R.QualityNotWanted, "{0} is not wanted in profile", subject.parsed.quality.quality)
        return Decision.accept()


class CustomFormatAllowedByProfileSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        minimum = subject.movie.quality_profile.min_format_score
        score = subject.custom_format_score
        if score < minimum:
            return Decision.reject(R.CustomFormatMinimumScore, "Custom Formats {0} have score {1} below Movie's profile minimum {2}", concat(subject.custom_formats), score, minimum)
        return Decision.accept()


class LanguageSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        wanted = subject.movie.quality_profile.language
        if wanted is None or wanted == Language.Any:
            return Decision.accept()
        original = subject.movie.metadata.original_language
        if wanted == Language.Original:
            if original not in subject.languages:
                return Decision.reject(R.WantedLanguage, "Original Language ({0}) is wanted, but found {1}", original.name, _languages(subject.languages))
            return Decision.accept()
        if wanted not in subject.languages:
            return Decision.reject(R.WantedLanguage, "{0} is wanted, but found {1}", wanted.name, _languages(subject.languages))
        return Decision.accept()


def _languages(languages: list[Any]) -> str:
    """ToExtendedString."""
    return ", ".join(lang.name for lang in languages)


# -- upgrades ----------------------------------------------------------------------------------------------


class UpgradeAllowedSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        profile = subject.movie.quality_profile
        if subject.movie.movie_file_id != 0:
            file = subject.movie.movie_file
            if file is None:
                return Decision.accept()
            formats = self.context.formats_for_file(file, subject.movie)
            if not self.upgradable.is_upgrade_allowed(profile, file.quality, formats, subject.parsed.quality, subject.custom_formats):
                return Decision.reject(R.QualityUpgradesDisabled, "Existing file and the Quality profile does not allow upgrades")
        return Decision.accept()


class UpgradeDiskSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        profile = subject.movie.quality_profile
        file = subject.movie.movie_file
        if file is None:
            return Decision.accept()
        formats = self.context.formats_for_file(file, subject.movie)
        if not self.upgradable.cutoff_not_met(profile, file.quality, formats, subject.parsed.quality):
            cutoff = profile.cutoff if profile.upgrade_allowed else profile.first_allowed_quality().id
            quality_cutoff = profile.item_at(profile.get_index(cutoff))
            return Decision.reject(R.DiskCutoffMet, "Existing file meets cutoff: {0} [{1}]", quality_cutoff, concat(formats))
        reason = self.upgradable.is_upgradable(profile, file.quality, formats, subject.parsed.quality, subject.custom_formats)
        return _upgrade_rejection(reason, profile, file.quality, formats, DISK)


class QueueSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        matching = [q for q in self.context.queue() if q.remote_movie is not None and q.remote_movie.movie is not None and q.remote_movie.movie.id == subject.movie.id]
        for item in matching:
            remote = item.remote_movie
            assert remote is not None
            profile = subject.movie.quality_profile
            # To avoid a race make sure it's not FailedPending (failed awaiting removal/search).
            if item.tracked_download_state == "failedPending":
                continue
            queued_formats = self.context.formats_for_remote(remote, item.size)
            if not self.upgradable.cutoff_not_met(profile, remote.parsed.quality, queued_formats, subject.parsed.quality):
                return naming_queued(Decision.reject(R.QueueCutoffMet, "Quality for release in queue already meets cutoff: {0}", remote.parsed.quality), remote)
            reason = self.upgradable.is_upgradable(profile, remote.parsed.quality, queued_formats, subject.parsed.quality, subject.custom_formats)
            if reason != UpgradeableRejectReason.None_:
                return naming_queued(_upgrade_rejection(reason, profile, remote.parsed.quality, queued_formats, QUEUE), remote)
            if self.upgradable.is_revision_upgrade(remote.parsed.quality, subject.parsed.quality) and self.config.download_propers_and_repacks == ProperDownloadTypes.DoNotUpgrade:
                return Decision.reject(R.QueuePropersDisabled, "Proper downloading is disabled")
        return Decision.accept()


def naming_queued(decision: Decision, queued: Any) -> Decision:
    """Mastarr: a rejection because of a download in the queue names that download, so it can be found in Activity >
    Queue (one waiting for a free slot in the download client hasn't started and is easy to miss)."""
    release = getattr(queued, "release", None)
    title = release.title if release is not None else None
    if decision.accepted or not title:
        return decision
    return DownloadSpecDecision(False, decision.reason, f"{decision.message} ({title})")


class AlreadyImportedSpecification(Specification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if not self.config.enable_completed_download_handling:
            return Decision.accept()
        movie = subject.movie
        if movie is None or not movie.has_file:
            return Decision.accept()
        history = sorted(self.context.history_for_movie(movie.id), key=lambda h: h.date, reverse=True)
        last_grabbed = next((h for h in history if h.event_type == MovieHistoryEventType.Grabbed), None)
        if last_grabbed is None:
            return Decision.accept()
        imported = next((h for h in history if h.event_type == MovieHistoryEventType.DownloadFolderImported and h.download_id == last_grabbed.download_id), None)
        if imported is None:
            return Decision.accept()
        # This is really only a guard against redownloading the same release over and over when the grabbed and
        # imported qualities do not match, if they do match skip this check.
        if last_grabbed.quality == imported.quality:
            return Decision.accept()
        release = subject.release
        if release.download_protocol == DownloadProtocol.TORRENT and release.info_hash is not None and release.info_hash.upper() == last_grabbed.download_id:
            return Decision.reject(R.AlreadyImportedSameHash, "Has same torrent hash as a grabbed and imported release")
        # Only based on title because a release with the same title on another indexer/released at a different time
        # very likely has the exact same content and we don't need to also try it.
        if release.title.casefold() == last_grabbed.source_title.casefold():
            return Decision.reject(R.AlreadyImportedSameName, "Has same release name as a grabbed and imported release")
        return Decision.accept()


class RepackSpecification(Specification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        propers = self.config.download_propers_and_repacks
        if not subject.parsed.quality.revision.is_repack:
            return Decision.accept()
        if propers == ProperDownloadTypes.DoNotPrefer:
            return Decision.accept()
        if subject.movie.movie_file_id != 0:
            file = subject.movie.movie_file
            if file is not None and self.upgradable.is_revision_upgrade(file.quality, subject.parsed.quality):
                group = subject.parsed.release_group
                file_group = file.release_group
                if propers == ProperDownloadTypes.DoNotUpgrade:
                    return Decision.reject(R.RepackDisabled, "Repack downloading is disabled")
                if not file_group or not file_group.strip():
                    return Decision.reject(R.RepackUnknownReleaseGroup, "Unable to determine release group for the existing file")
                if not group or not group.strip():
                    return Decision.reject(R.RepackUnknownReleaseGroup, "Unable to determine release group for this release")
                if file_group.casefold() != group.casefold():
                    return Decision.reject(
                        R.RepackReleaseGroupDoesNotMatch, "Release is a repack for a different release group. Release Group: {0}. File release group: {1}", group, file_group
                    )
        return Decision.accept()


# -- RSS sync and search -----------------------------------------------------------------------------------


class AvailabilitySpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if information.search_criteria is not None and information.search_criteria.user_invoked_search:
            return Decision.accept()
        delay = self.config.availability_delay
        if not subject.movie.is_available(delay):
            return Decision.reject(R.Availability, "Movie {0} will only be considered available {1} days after {2}", subject.movie, delay, subject.movie.minimum_availability.name)
        return Decision.accept()


class MonitoredMovieSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if information.search_criteria is not None and information.search_criteria.user_invoked_search:
            return Decision.accept()
        if not subject.movie.monitored:
            return Decision.reject(R.MovieNotMonitored, "Movie is not monitored")
        if not subject.movie.has_profile:
            return Decision.reject(R.NoQualityProfile, "Movie has no quality profile (managed by hand)")
        return Decision.accept()


class ProperSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if information.search_criteria is not None:
            return Decision.accept()
        propers = self.config.download_propers_and_repacks
        if propers == ProperDownloadTypes.DoNotPrefer:
            return Decision.accept()
        file = subject.movie.movie_file
        if file is None:
            return Decision.accept()
        if self.upgradable.is_revision_upgrade(file.quality, subject.parsed.quality):
            if propers == ProperDownloadTypes.DoNotUpgrade:
                return Decision.reject(R.PropersDisabled, "Proper downloading is disabled")
            today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            if _aware(file.date_added) < today - timedelta(days=7):
                return Decision.reject(R.ProperForOldFile, "Proper for old file")
        return Decision.accept()


class IndexerTagSpecification(Specification):
    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if subject.release is None or subject.movie is None or subject.movie.tags is None or subject.release.indexer_id == 0:
            return Decision.accept()
        indexer = self.context.indexers.get(subject.release.indexer_id)
        if indexer is None:
            return Decision.accept()
        # If indexer has tags, check that at least one of them is present on the movie
        if indexer.tags and not (indexer.tags & set(subject.movie.tags)):
            return Decision.reject(R.NoMatchingTag, "Movie tags do not match any of the indexer tags")
        return Decision.accept()


class HistorySpecification(Specification):
    priority = SpecificationPriority.Database

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        if information.search_criteria is not None:
            return Decision.accept()
        cdh = self.config.enable_completed_download_handling
        profile = subject.movie.quality_profile
        recent_grab = self.context.most_recent_for_movie(subject.movie.id)
        if recent_grab is None or recent_grab.event_type != MovieHistoryEventType.Grabbed:
            return Decision.accept()
        recent = _aware(recent_grab.date) > datetime.now(UTC) - timedelta(hours=12)
        if not recent and cdh:
            return Decision.accept()
        formats = self.context.formats_for_history(recent_grab, subject.movie)
        cutoff_unmet = self.upgradable.cutoff_not_met(profile, recent_grab.quality, formats, subject.parsed.quality)
        reason = self.upgradable.is_upgradable(profile, recent_grab.quality, formats, subject.parsed.quality, subject.custom_formats)
        if not cutoff_unmet:
            if recent:
                return Decision.reject(R.HistoryRecentCutoffMet, "Recent grab event in history already meets cutoff: {0}", recent_grab.quality)
            return Decision.reject(R.HistoryCdhDisabledCutoffMet, "CDH is disabled and grab event in history already meets cutoff: {0}", recent_grab.quality)
        subject_text = "Recent" if recent else "CDH is disabled and"
        return _upgrade_rejection(reason, profile, recent_grab.quality, formats, HISTORY, subject_text)


class BetterQualitySpecification(Specification):
    """Mastarr: Cutoff Unmet searches (and the scheduled search for upgrades) are for a better quality than the file.
    A proper, a repack or a better custom format score at the same quality is left to RSS and ordinary searches."""

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        criteria = information.search_criteria
        file = subject.movie.movie_file
        if criteria is None or not criteria.quality_upgrades_only or file is None:
            return Decision.accept()
        if QualityModelComparer(subject.movie.quality_profile).compare_qualities(subject.parsed.quality.quality, file.quality.quality) > 0:
            return Decision.accept()
        return Decision.reject(R.NotBetterQuality, "Not a better quality than the file ({0}): Cutoff Unmet searches only grab better quality", file.quality.quality)


class MovieSpecification(Specification):
    """Search/MovieSpecification."""

    def is_satisfied_by(self, subject: RemoteMovie, information: ReleaseDecisionInformation) -> Decision:
        criteria = information.search_criteria
        if criteria is None or criteria.movie is None:
            return Decision.accept()
        if subject.movie.id != criteria.movie.id:
            return Decision.reject(R.WrongMovie, "Wrong movie")
        return Decision.accept()


# -- shared rejection messages (UpgradeDisk / Queue / History) ---------------------------------------------


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)


DISK, QUEUE, HISTORY = "disk", "queue", "history"

_UPGRADE_MESSAGES: dict[str, dict[UpgradeableRejectReason, tuple[R, str]]] = {
    DISK: {
        UpgradeableRejectReason.BetterQuality: (R.DiskHigherPreference, "Existing file on disk is of equal or higher preference: {0}"),
        UpgradeableRejectReason.BetterRevision: (R.DiskHigherRevision, "Existing file on disk is of equal or higher revision: {0}"),
        UpgradeableRejectReason.QualityCutoff: (R.DiskCutoffMet, "Existing file on disk meets quality cutoff: {0}"),
        UpgradeableRejectReason.CustomFormatCutoff: (R.DiskCustomFormatCutoffMet, "Existing file on disk meets Custom Format cutoff: {0}"),
        UpgradeableRejectReason.CustomFormatScore: (R.DiskCustomFormatScore, "Existing file on disk has a equal or higher Custom Format score: {0}"),
        UpgradeableRejectReason.MinCustomFormatScore: (R.DiskCustomFormatScoreIncrement, "Existing file on disk has Custom Format score within Custom Format score increment: {0}"),
        UpgradeableRejectReason.UpgradesNotAllowed: (R.DiskUpgradesNotAllowed, "Existing file on disk and Quality Profile '{0}' does not allow upgrades"),
    },
    QUEUE: {
        UpgradeableRejectReason.BetterQuality: (R.QueueHigherPreference, "Release in queue is of equal or higher preference: {0}"),
        UpgradeableRejectReason.BetterRevision: (R.QueueHigherRevision, "Release in queue is of equal or higher revision: {0}"),
        UpgradeableRejectReason.QualityCutoff: (R.QueueCutoffMet, "Release in queue meets quality cutoff: {0}"),
        UpgradeableRejectReason.CustomFormatCutoff: (R.QueueCustomFormatCutoffMet, "Release in queue meets Custom Format cutoff: {0}"),
        UpgradeableRejectReason.CustomFormatScore: (R.QueueCustomFormatScore, "Release in queue has an equal or higher Custom Format score: {0}"),
        UpgradeableRejectReason.MinCustomFormatScore: (R.QueueCustomFormatScoreIncrement, "Release in queue has Custom Format score within Custom Format score increment: {0}"),
        UpgradeableRejectReason.UpgradesNotAllowed: (R.QueueUpgradesNotAllowed, "Release in queue and Quality Profile '{0}' does not allow upgrades"),
    },
    HISTORY: {
        UpgradeableRejectReason.BetterQuality: (R.HistoryHigherPreference, "{0} grab event in history is of equal or higher preference: {1}"),
        UpgradeableRejectReason.BetterRevision: (R.HistoryHigherRevision, "{0} grab event in history is of equal or higher revision: {1}"),
        UpgradeableRejectReason.QualityCutoff: (R.HistoryCutoffMet, "{0} grab event in history meets quality cutoff: {1}"),
        UpgradeableRejectReason.CustomFormatCutoff: (R.HistoryCustomFormatCutoffMet, "{0} grab event in history meets Custom Format cutoff: {1}"),
        UpgradeableRejectReason.CustomFormatScore: (R.HistoryCustomFormatScore, "{0} grab event in history has an equal or higher Custom Format score: {1}"),
        UpgradeableRejectReason.MinCustomFormatScore: (R.HistoryCustomFormatScoreIncrement, "{0} grab event in history has Custom Format score within Custom Format score increment: {1}"),
        UpgradeableRejectReason.UpgradesNotAllowed: (R.HistoryUpgradesNotAllowed, "{0} grab event in history and Quality Profile '{1}' does not allow upgrades"),
    },
}


def _upgrade_rejection(reason: UpgradeableRejectReason, profile: Any, quality: Any, formats: list[Any], where: str, subject_text: str | None = None) -> Decision:
    if reason == UpgradeableRejectReason.None_:
        return Decision.accept()
    detail = {
        UpgradeableRejectReason.BetterQuality: quality,
        UpgradeableRejectReason.BetterRevision: quality.revision,
        UpgradeableRejectReason.QualityCutoff: profile.item_at(profile.get_index(profile.cutoff)),
        UpgradeableRejectReason.CustomFormatCutoff: profile.cutoff_format_score,
        UpgradeableRejectReason.CustomFormatScore: profile.calculate_custom_format_score(formats),
        UpgradeableRejectReason.MinCustomFormatScore: profile.min_upgrade_format_score,
        UpgradeableRejectReason.UpgradesNotAllowed: profile.name,
    }[reason]
    rejection, message = _UPGRADE_MESSAGES[where][reason]
    args = (subject_text, detail) if subject_text is not None else (detail,)
    return Decision.reject(rejection, message, *args)


def default_specifications(context: MovieDecisionContext) -> list[Specification]:
    """Every specification Radarr registers (IDownloadDecisionEngineSpecification implementations), plus VPN protection."""
    return [
        cls(context)
        for cls in (
            AcceptableSizeSpecification,
            AlreadyImportedSpecification,
            BlockedIndexerSpecification,
            BlocklistSpecification,
            CustomFormatAllowedByProfileSpecification,
            HardcodeSubsSpecification,
            UnwantedVersionSpecification,
            LanguageSpecification,
            MinimumAgeSpecification,
            NotSampleSpecification,
            ProfileMaximumSizeSpecification,
            ProtocolSpecification,
            QualityAllowedByProfileSpecification,
            QueueSpecification,
            RawDiskSpecification,
            RepackSpecification,
            RequiredIndexerFlagsSpecification,
            TorrentSeedingSpecification,
            UpgradeAllowedSpecification,
            UpgradeDiskSpecification,
            AvailabilitySpecification,
            HistorySpecification,
            IndexerTagSpecification,
            MonitoredMovieSpecification,
            ProperSpecification,
            MovieSpecification,
            BetterQualitySpecification,
        )
    ]
