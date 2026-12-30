"""Magnet info hashes (Radarr QBittorrentFixture.Download_should_get_hash_from_magnet_url)."""

from __future__ import annotations

import pytest

from mastarr.downloadclients import magnet


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp", "CBC2F069FE8BB2F544EAE707D75BCD3DE9DCF951"),
        ("magnet:?xt=urn:btih:cbc2f069fe8bb2f544eae707d75bcd3de9dcf951&dn=x", "CBC2F069FE8BB2F544EAE707D75BCD3DE9DCF951"),
    ],
)
def test_info_hash(url: str, expected: str) -> None:
    assert magnet.info_hash(url) == expected


@pytest.mark.parametrize("url", ["magnet:?dn=no-hash", "magnet:?xt=urn:btih:tooshort", "http://not-a-magnet"])
def test_invalid_magnets(url: str) -> None:
    with pytest.raises(ValueError):
        magnet.info_hash(url)


def test_trackers() -> None:
    assert magnet.has_trackers("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR&tr=udp://abc")
    assert not magnet.has_trackers("magnet:?xt=urn:btih:ZPBPA2P6ROZPKRHK44D5OW6NHXU5Z6KR")
