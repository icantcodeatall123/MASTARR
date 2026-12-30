"""Torrent tools ported from QBitTools (an earlier Windows utility for qBittorrent), approved in phase 5.

- stall.py        TorrentCleanup.cs: flag (and optionally remove) stalled or slow downloads (every client)
- rar.py          RarRelease.cs: delete releases packed in RAR archives (qBittorrent)
- queue_order.py  TorrentQueue.cs: order the download queue smallest first (qBittorrent)
- leftovers.py    DownloadJanitor.cs: find and delete what removed torrents left in the save folders (qBittorrent)
- service.py      wires them into the queue refresh and the API

All of them work on Mastarr's own categories, and skip torrents with a never-touch tag (default "keep").
"""
