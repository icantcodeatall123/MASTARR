"""UpgradableSpecification.

Ported from Radarr src/NzbDrone.Core/DecisionEngine/Specifications/UpgradableSpecification.cs (Sonarr's is the same
code): whether a new quality and set of custom formats upgrade what is on disk, in the queue or in history.
"""

from __future__ import annotations

import logging
from typing import Any

from mastarr.customformats.calculation import CustomFormat
from mastarr.decisions.core import DecisionConfig, ProperDownloadTypes, UpgradeableRejectReason
from mastarr.decisions.profile import QualityModelComparer, QualityProfile

log = logging.getLogger(__name__)


class UpgradableSpecification:
    def __init__(self, config: DecisionConfig) -> None:
        self.config = config

    def is_upgradable(
        self,
        profile: QualityProfile,
        current_quality: Any,
        current_formats: list[CustomFormat],
        new_quality: Any,
        new_formats: list[CustomFormat],
    ) -> UpgradeableRejectReason:
        quality_compare = QualityModelComparer(profile).compare_qualities(new_quality.quality if new_quality else None, current_quality.quality)
        propers = self.config.download_propers_and_repacks

        if quality_compare > 0 and self.quality_cutoff_not_met(profile, current_quality, new_quality):
            return UpgradeableRejectReason.None_
        if quality_compare < 0:
            return UpgradeableRejectReason.BetterQuality

        revision_compare = new_quality.revision.compare_to(current_quality.revision) if new_quality else None
        # Accept unless the user doesn't want to prefer propers, optionally they can
        # use preferred words to prefer propers/repacks over non-propers/repacks.
        if propers != ProperDownloadTypes.DoNotPrefer and revision_compare is not None and revision_compare > 0:
            return UpgradeableRejectReason.None_
        if not profile.upgrade_allowed:
            return UpgradeableRejectReason.UpgradesNotAllowed
        # Reject unless the user does not prefer propers/repacks and it's a revision downgrade.
        if propers != ProperDownloadTypes.DoNotPrefer and revision_compare is not None and revision_compare < 0:
            return UpgradeableRejectReason.BetterRevision
        if quality_compare > 0:
            log.debug("Existing item meets cut-off for quality, skipping. %s", current_quality)
            return UpgradeableRejectReason.QualityCutoff

        current_score = profile.calculate_custom_format_score(current_formats)
        new_score = profile.calculate_custom_format_score(new_formats)
        if new_score <= current_score:
            return UpgradeableRejectReason.CustomFormatScore
        if current_score >= profile.cutoff_format_score:
            return UpgradeableRejectReason.CustomFormatCutoff
        if new_score < current_score + profile.min_upgrade_format_score:
            return UpgradeableRejectReason.MinCustomFormatScore
        return UpgradeableRejectReason.None_

    def quality_cutoff_not_met(self, profile: QualityProfile, current_quality: Any, new_quality: Any = None) -> bool:
        cutoff = profile.cutoff if profile.upgrade_allowed else profile.first_allowed_quality().id
        cutoff_compare = QualityModelComparer(profile).compare_ids(current_quality.quality.id, cutoff)
        if cutoff_compare < 0:
            return True
        return new_quality is not None and self.is_revision_upgrade(current_quality, new_quality)

    @staticmethod
    def _custom_format_cutoff_not_met(profile: QualityProfile, current_formats: list[CustomFormat]) -> bool:
        score = profile.calculate_custom_format_score(current_formats)
        cutoff = profile.cutoff_format_score if profile.upgrade_allowed else profile.min_format_score
        return score < cutoff

    def cutoff_not_met(self, profile: QualityProfile, current_quality: Any, current_formats: list[CustomFormat], new_quality: Any = None) -> bool:
        if self.quality_cutoff_not_met(profile, current_quality, new_quality):
            return True
        return self._custom_format_cutoff_not_met(profile, current_formats)

    @staticmethod
    def is_revision_upgrade(current_quality: Any, new_quality: Any) -> bool:
        compare = new_quality.revision.compare_to(current_quality.revision)
        # Comparing the quality directly because we don't want to upgrade to a proper for a webrip from a webdl or vice versa
        return current_quality.quality == new_quality.quality and compare > 0

    def is_upgrade_allowed(
        self,
        profile: QualityProfile,
        current_quality: Any,
        current_formats: list[CustomFormat],
        new_quality: Any,
        new_formats: list[CustomFormat],
    ) -> bool:
        is_quality_upgrade = QualityModelComparer(profile).compare(new_quality, current_quality) > 0
        is_format_upgrade = profile.calculate_custom_format_score(new_formats) > profile.calculate_custom_format_score(current_formats)
        if self.is_revision_upgrade(current_quality, new_quality):
            return True
        if (is_quality_upgrade or is_format_upgrade) and profile.upgrade_allowed:
            return True
        return not ((is_quality_upgrade or is_format_upgrade) and not profile.upgrade_allowed)
