"""Radarr DecisionEngineTests/UpgradeSpecificationFixture.cs and Qualities/QualityModelComparerFixture-style checks."""

from __future__ import annotations

import pytest

from mastarr.customformats.calculation import CustomFormat
from mastarr.customformats.specifications import Resolution
from mastarr.decisions.core import DecisionConfig, ProperDownloadTypes, UpgradeableRejectReason
from mastarr.decisions.profile import FormatItem
from mastarr.decisions.upgradable import UpgradableSpecification

from .helpers import Q, FormatHelper, default_qualities, profile, qm, resolution_format

FORMAT_1 = resolution_format(1, "My Format 1", Resolution.R1080p)
FORMAT_2 = resolution_format(2, "My Format 2", Resolution.R480p)
FORMATS = FormatHelper(FORMAT_1, FORMAT_2)
N = UpgradeableRejectReason

IS_UPGRADE_CASES = [
    # Quality upgrade trumps custom format
    (Q.SDTV, 1, [], Q.SDTV, 2, [], N.None_),
    (Q.SDTV, 1, [FORMAT_1], Q.SDTV, 2, [FORMAT_1], N.None_),
    (Q.SDTV, 1, [FORMAT_1], Q.SDTV, 2, [FORMAT_2], N.None_),
    (Q.SDTV, 1, [FORMAT_2], Q.SDTV, 2, [FORMAT_1], N.None_),
    # Revision upgrade trumps custom format
    (Q.WEBDL720p, 1, [], Q.WEBDL720p, 2, [], N.None_),
    (Q.WEBDL720p, 1, [FORMAT_1], Q.WEBDL720p, 2, [FORMAT_1], N.None_),
    (Q.WEBDL720p, 1, [FORMAT_1], Q.WEBDL720p, 2, [FORMAT_2], N.None_),
    (Q.WEBDL720p, 1, [FORMAT_2], Q.WEBDL720p, 2, [FORMAT_1], N.None_),
    # Custom formats apply if quality same
    (Q.SDTV, 1, [], Q.SDTV, 1, [], N.CustomFormatScore),
    (Q.SDTV, 1, [FORMAT_1], Q.SDTV, 1, [FORMAT_1], N.CustomFormatScore),
    (Q.SDTV, 1, [FORMAT_1], Q.SDTV, 1, [FORMAT_2], N.CustomFormatCutoff),
    (Q.SDTV, 1, [FORMAT_2], Q.SDTV, 1, [FORMAT_1], N.CustomFormatScore),
    (Q.WEBDL720p, 1, [], Q.HDTV720p, 2, [], N.BetterQuality),
    (Q.WEBDL720p, 1, [], Q.HDTV720p, 2, [], N.BetterQuality),
    (Q.WEBDL720p, 1, [], Q.WEBDL720p, 1, [], N.CustomFormatScore),
    (Q.WEBDL1080p, 1, [], Q.WEBDL1080p, 1, [], N.CustomFormatScore),
]


def spec(propers: ProperDownloadTypes = ProperDownloadTypes.PreferAndUpgrade) -> UpgradableSpecification:
    return UpgradableSpecification(DecisionConfig(download_propers_and_repacks=propers))


@pytest.mark.parametrize(("current", "current_version", "current_formats", "new", "new_version", "new_formats", "expected"), IS_UPGRADE_CASES)
def test_is_upgrade(current, current_version, current_formats, new, new_version, new_formats, expected) -> None:  # type: ignore[no-untyped-def]
    p = profile(upgrade_allowed=True, items=default_qualities(), format_items=FORMATS.sample_format_items(FORMAT_1.name, FORMAT_2.name))
    assert spec().is_upgradable(p, qm(current, current_version), current_formats, qm(new, new_version), new_formats) == expected


def test_should_return_true_if_proper_and_download_propers_is_do_not_download() -> None:
    assert spec(ProperDownloadTypes.DoNotUpgrade).is_upgradable(profile(), qm(Q.DVD, 1), [], qm(Q.DVD, 2), []) == N.None_


def test_should_return_false_if_proper_and_auto_download_propers_is_do_not_prefer() -> None:
    assert spec(ProperDownloadTypes.DoNotPrefer).is_upgradable(profile(), qm(Q.DVD, 1), [], qm(Q.DVD, 2), []) == N.UpgradesNotAllowed


def test_should_return_false_if_release_and_existing_file_are_the_same() -> None:
    assert spec().is_upgradable(profile(), qm(Q.HDTV720p), [], qm(Q.HDTV720p), []) == N.UpgradesNotAllowed


def test_should_return_true_if_release_has_higher_quality_and_cutoff_is_not_already_met() -> None:
    p = profile(upgrade_allowed=True, cutoff=Q.HDTV1080p.id)
    assert spec().is_upgradable(p, qm(Q.HDTV720p), [], qm(Q.HDTV1080p), []) == N.None_


def test_should_return_false_if_release_has_higher_quality_and_cutoff_is_already_met() -> None:
    p = profile(upgrade_allowed=True, cutoff=Q.HDTV720p.id)
    assert spec().is_upgradable(p, qm(Q.HDTV720p), [], qm(Q.HDTV1080p), []) == N.QualityCutoff


def _score_profile(min_upgrade: int) -> tuple[object, CustomFormat, CustomFormat]:
    one, two = CustomFormat(1, "One"), CustomFormat(2, "Two")
    p = profile(upgrade_allowed=True, min_upgrade_format_score=min_upgrade, cutoff_format_score=100, format_items=[FormatItem(one, 10), FormatItem(two, 20)])
    return p, one, two


def test_should_return_false_if_minimum_custom_score_is_not_met() -> None:
    p, one, two = _score_profile(11)
    assert spec().is_upgradable(p, qm(Q.DVD), [one], qm(Q.DVD), [two]) == N.MinCustomFormatScore  # type: ignore[arg-type]


def test_should_return_true_if_minimum_custom_score_is_met() -> None:
    p, one, two = _score_profile(10)
    assert spec().is_upgradable(p, qm(Q.DVD), [one], qm(Q.DVD), [two]) == N.None_  # type: ignore[arg-type]
