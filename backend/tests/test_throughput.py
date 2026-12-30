"""The dashboard's Live graph (mastarr/throughput.py)."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest
from mastarr import throughput
from mastarr.downloadclients import service
from mastarr.serverstats import activity

NOW = 1_800_000_000.0  # a multiple of every step


@pytest.fixture(autouse=True)
def empty():
    throughput.samples.clear()
    yield
    throughput.samples.clear()


def test_series_means_points_and_peaks():
    for at, down, stream in [(NOW - 7200, 9e9, 0), (NOW - 899, 100, 10), (NOW - 896, 300, 30), (NOW - 10, None, 50), (NOW - 1, None, 70)]:
        throughput.add(throughput.Sample(at, down, down and 5, stream, 1))
    out = throughput.series(900, now=NOW)
    # two samples a step apart share a point (their mean); the sample from two hours ago is outside the window
    assert [(p["down"], p["stream"]) for p in out["points"]] == [(200, 20), (None, 50), (None, 70)]
    assert out["points"][0]["at"] == (NOW - 897.5) * 1000
    assert out["peak"] == {"down": 300, "up": 5, "stream": 70, "out": 70}
    assert out["latest"]["stream"] == 70


def test_samples_older_than_a_day_go():
    throughput.add(throughput.Sample(NOW - throughput.KEEP - 5, 1, 1, None))
    throughput.add(throughput.Sample(NOW, 2, 2, None))
    assert [s.down for s in throughput.samples] == [2]


def test_sample_reads_the_client_and_the_recorders_plex_poll(monkeypatch):
    class Client:
        async def transfer(self):
            return SimpleNamespace(download_speed=1000, upload_speed=200)

    async def client_or_none():
        return Client()

    monkeypatch.setattr(service, "client_or_none", client_or_none)
    monkeypatch.setattr(service, "current_queue", lambda: service.QueueSnapshot(configured=True))
    monkeypatch.setattr(activity, "current", [{"bandwidth": 8000}, {"bandwidth": None}])
    monkeypatch.setattr(activity, "polled_within", lambda seconds: True)
    published = []
    monkeypatch.setattr(throughput.broker, "publish", lambda *a, **k: published.append(a))
    sampler = throughput.Sampler()
    s = asyncio.run(sampler.sample())
    assert (s.down, s.up, s.stream, s.streams) == (1000, 200, 1_000_000, 2)
    assert published == []  # nobody's watching
    # a client that isn't answering is a gap, and so is Plex when the recorder hasn't polled lately
    monkeypatch.setattr(service, "current_queue", lambda: service.QueueSnapshot(configured=True, error="refused"))
    monkeypatch.setattr(activity, "polled_within", lambda seconds: False)
    s = asyncio.run(sampler.sample())
    assert (s.down, s.up, s.stream) == (None, None, None)


def test_api_window(admin_client):
    assert admin_client.get("/api/v1/dashboard/throughput?window=60").status_code == 422
    r = admin_client.get("/api/v1/dashboard/throughput?window=86400")
    assert r.status_code == 200 and r.json()["step"] == 360
    assert throughput.sampler.watching()
