# Mastarr

A self-hosted Python app that replaces Prowlarr, Radarr, Sonarr and Seerr. Private working notes (the spec, how one install is set up) are kept out of the repository: `docs/private/` and `CLAUDE.local.md`, both ignored by git. **This repository is public: never commit names, addresses, domains, e-mail addresses, folder names or logins from a real install; tests use made-up ones (192.168.1.50, example.com).**

## Stack
- **Backend** (`backend/`, package `mastarr`): Python 3.12, FastAPI, SQLAlchemy 2.x (sync engine, `Mapped[...]` models), Alembic, SQLite in WAL mode, APScheduler 3 (asyncio), httpx, Pydantic v2, `regex` (never `re`).
- **Frontend** (`frontend/`): React 19 + TypeScript, Vite, Tailwind CSS v4, shadcn/ui-style components on Radix (hand-written under `src/components/ui`), lucide-react, TanStack Query/Table/Virtual, FullCalendar, sonner, cmdk.
- **Realtime**: Server-Sent Events at `GET /api/v1/events` (in-process broker in `mastarr/realtime`).
- **Windows app** (the main way to run it): `packaging/windows/build.ps1` makes the server with PyInstaller (one folder, `packaging/windows/{server.py,mastarr-server.spec}`), the shell around it in Rust (`desktop/`: tao window with WebView2, tray icon, notifications) and an Inno Setup installer (`mastarr.iss`, per user, no admin). `.github/workflows/release.yml` tests, builds, installs once (`smoke.ps1`) and publishes release `v0.2.0.<run number>` on **every push to main** (not for docs only); running apps update themselves from it within the hour, so a push to main reaches users. There is no version to bump. The shell starts `mastarr-server.exe` and reads `@mastarr {json}` lines from its stdout (`desktop.send`: ready, port_in_use, update, restart, install); closing the server's stdin stops it. Data: `%LOCALAPPDATA%\Mastarr\data`.
- **Docker** (macOS, Linux, or Windows by choice): one Docker image (multi-stage: Node builds the UI, Python serves it), and `docker-compose.yml` runs only that container on Windows, macOS and Linux. The torrent client and the VPN are the user's own (Mastarr connects to the client's web UI; `host.docker.internal` is the host). Volumes: `/config` (DB, cache, logs, backups; the Docker volume `mastarr_config`, since SQLite hangs on Docker Desktop's Windows/macOS folder mounts) and `/data` (a local folder for media + downloads, `DATA_PATH`). NAS shares are mounted by Mastarr itself at `/nas/<letter>` (Settings > NAS: `cap_add` SYS_ADMIN + DAC_READ_SEARCH, `docker/mastarr-mount` through sudo); the container starts as root (`docker/start`) and runs Mastarr as `PUID:PGID` with `setpriv`.

## Layout
```
backend/
  mastarr/
    core/        config (env), logging + log cleanser, crypto (secret encryption), security (passwords, API key),
                 provider_status (Radarr backoff), ospath (Radarr OsPath), tls (shared SSL context),
                 paths (PathExtensions), disk (DiskProvider + DiskTransferService: hardlink/copy/move, free space)
    commands.py  background command queue (searches, refresh, rescan, rename, RSS sync); `command.updated` over SSE
    db/          engine (WAL pragmas), session helpers, declarative Base
    models/      SQLAlchemy models (one module per domain)
    auth/        permissions (Seerr bit values), FastAPI auth dependencies, sessions (admins only), plex.py (importing the
                 people the Plex server is shared with)
    settings/    typed settings sections (Pydantic) stored as JSON, secret fields encrypted + masked
    scheduler/   task registry, APScheduler wrapper, task status persistence
    realtime/    event broker + SSE
    health/      health checks (Radarr's Ok/Notice/Warning/Error result types)
    parser/      release parsing: common.py (.NET compat), movie/ (Radarr port), tv/ (Sonarr port)
    profiles/    quality definitions + profiles: seeding, defaults, GetIndex/comparer, validation.py (Radarr's profile validators)
    customformats/ conditions (specifications.py, Radarr + Sonarr), matching (calculation.py), CRUD + TRaSH import/export (service.py)
    decisions/   decision engine: core types, profile.py (domain QualityProfile), upgradable.py, context.py (what specs look up),
                 movie/ (Radarr specifications, comparer, DownloadDecisionMaker), tv/ (Sonarr: RemoteEpisode, SeriesDecisionContext,
                 episode specifications, comparer, maker), service.py (context from the DB, search evaluation)
    indexers/    TorrentLeech (Cardigann definition port) + Torznab: request generators (Radarr movie / Sonarr TV),
                 Torznab parser + caps, backoff (status.py), HTTP (rate limit, cookies, proxy), service.py (search, test, health),
                 prowlarr.py (Prowlarr's criteria/caps/cleanup shared by TorrentLeech and Cardigann), cardigann/ (the YAML engine:
                 definition.py, store.py, template.py, dates.py, selectors.py, settings.py, indexer.py), announce.py
                 (TorrentLeech's IRC announce channel: one `Listener` per indexer with `irc_announce`, each announce judged
                 by `movies.search`/`tv.search.decide_and_grab`; `reload()` after indexer edits)
    downloadclients/ base.py (TorrentClient: grabbing, the interface every client has), qBittorrent Web API v2
                 (qbittorrent/), Transmission RPC (transmission/), Deluge web JSON-RPC (deluge/), grabs and the live queue (service.py),
                 queue polling loop (monitor.py), remote path mappings, client backoff, tracked downloads and
                 completed/failed handling (tracking.py), import/fail/remove processing (processing.py), the speed
                 schedule (speedschedule.py: slow mode on/off each minute; clients' `transfer`/`set_slow_mode`)
    torrenttools/ QBitTools ports: stalled/slow tracker (every client; Mastarr adds no seeders and stuck), RAR guard, queue
                 order, leftovers (qBittorrent); service.py wires them in
    history/     Activity > History (record/page); notifications/  in-app alerts to admins
    metadata/    TMDB client (tmdb.py), details -> movie_metadata/series_metadata (mapping.py), add-new lookup
                 (lookup.py), IMDb ratings dataset (imdb.py), TMDB image cache (images.py), TVmaze air times (tvmaze.py),
                 Discover rows with availability (discover.py), collections (collections.py: the library's and popular
                 ones, filled in the background), Similar (similar.py: scored from stored metadata), service.py (key,
                 tasks, health)
    movies/      library (library.py: MovieLibrary, find by title/ids), ParsingService.Map (parsing.py), root folders,
                 add/update/delete + resources (service.py), search/RSS sync/process decisions (search.py), blocklist,
                 wanted, tasks.py (commands, scheduled RSS sync + refresh, root folder/disk space health checks)
                 collections.py (monitored collections: add their movies once in cinemas, `excluded`, daily sync)
    tv/          Sonarr's side: library.py (SeriesLibrary lookups), parsing.py (ParsingService), service.py (add/update/delete,
                 TMDB season refresh, monitoring, statistics, resources), imports.py (episode import decisions), files.py
                 (import, disk scan, rename, file rows), search.py (episode/season search, RSS), wanted.py, tasks.py, manual.py
    mediafiles/  media info (mediainfo.py: MediaInfo read into Radarr's ffprobe-shaped model + MediaInfoFormatter;
                 mediainfo_job.py: the background read), import decisions + aggregation (decisions.py), bad release detection
                 (inspection.py: unsafe files, passwords, runtime, audio language; archives.py reads RAR/ZIP/7z headers),
                 unpacking archived downloads (unpack.py), import/upgrade/subtitles (importer.py), downloaded
                 folders and disk scan (service.py), rename (rename.py), manual import (manual.py), folder moves (move.py)
    organizer/   FileNameBuilder ports: naming.py (movies), tv_naming.py (episodes, season folders), mediainfo_tokens.py
                 ({MediaInfo ...} for both), samples.py (examples)
    arrimport/   Radarr/Sonarr import over their v3 API (common.py: client, path mapping, tags/formats/profiles/definitions)
    calendar/    calendar events (service.py: movies per release type, episodes at their air time) and the iCal writer (ical.py)
    plex/        plex.tv (plextv.py: PIN sign-in, servers, shared users), the server API (server.py), availability scans
                 (scanner.py), watchlists and watchlist RSS (watchlist.py), service.py (settings, linking, servers,
                 libraries, scans, partial updates, health)
    jellyfin/    the server API (client.py), availability scans (scanner.py, Seerr's JellyfinScanner), service.py (connect
                 with an admin login or API key, libraries, scans, library updates, Watch on Jellyfin, health)
    availability.py  Seerr's media status (processMovie/processShow) for Plex and Jellyfin scans, the library and requests
    drivespace.py    File Management > Drive Space: the tracked drives' space and how much is movies and series (reports only)
    duplicates.py    File Management > Duplicates: extra copies of library titles (scan command, keep one, delete the rest)
    recyclebin.py    File Management > Recycle Bin: `discard(db, paths, Origin)` moves to the drive's .mastarr-recycle (or deletes
                     when it's off); restore, delete, empty, daily cleanup. Pass `recycle=Origin(...)` to the file delete helpers
    downgrade.py     the Movies and TV pages' Downgrade: picked titles switch to a smaller profile, files to the Recycle Bin, searched again
    library_hooks.py what runs after imports, renames and disk scans (availability, Plex library update)
    upgrades.py      the scheduled search for upgrades (cutoff unmet, a batch a run) and giving up after a few searches
                     without an upgrade (`upgrade_searches`, an admin alert, Wanted > Cutoff Unmet's Look again)
    requests/    Seerr's requests: service.py (create, quotas, content rules, approve/decline, availability), library.py
                 (approved requests into the library), notify.py, watchlist.py (watchlist + RSS auto-requests), lists.py
                 (Trakt, Letterboxd, TMDB, MDBList and Simkl lists through the same pipeline; IMDb only as an uploaded
                 CSV export, `imdb_csv`: IMDb blocks apps, never scrape around it)
    serverstats/ Server Stats (after Tautulli): activity.py (Now Playing, stream recorder), history.py (Plex's watch
                 history import), stats.py (Overview, Users, History queries), extras.py (Wrapped, superlatives,
                 binges, rewatches, gave up, Quality snob, You asked for it + request karma, library clock)
    occasions.py Settings > Extras' dates: Halloween week, Friday the 13th, December, ... (what the marquee bills)
    comingsoon.py    Discover's "Downloading Soon": monitored titles not on disk, by availability day / next episode
    subtitles/   Bazarr-style subtitles: providers.py (OpenSubtitles.com, SubDL, Addic7ed via Gestdown, YIFY), matching.py
                 (release details, Bazarr's scores, the OpenSubtitles hash), service.py (wanted languages, search, choose,
                 save next to the video, the `subtitles_search` command and scheduled search, manual search)
    posters/     Library > Posters (after Posterizarr, Pillow instead of ImageMagick): sources.py (TMDB, Fanart.tv,
                 TheTVDB, Plex; source and language order, textless "xx" first), compose.py (crop, gradient or PNG
                 overlay, border, text fitted to its box, logos, labels), fonts.py, service.py (runs, one title by hand,
                 preview, backup/restore/reset, the asset folder and `poster_assets`, uploads to Plex)
    people.py        people and studios: TMDB person/company pages, search (name or IMDb nm id), monitoring them
                     (`monitored_people`, departments + filters, the daily `refresh_people` sync, exclusions)
    watchnow.py  Library > Watch Now: shelves, the Movie Match matchmaker, Roulette (library movies with files)
    relocate.py  `python -m mastarr.relocate OLD NEW`: rewrite stored paths after a move (e.g. Windows M:\ into Docker's
                 /data), relative paths' separators, and point localhost download clients at host.docker.internal
    desktop.py   the Windows app: `enabled()` (run by the shell), `frozen()`/`bundle_dir()` (packaged), `build()` (version and
                 repository written at build time), `send()` (messages to the shell), bundled tools and data folder
    dockerimport.py `mastarr-server.exe import-docker`: a container's /config into the app's data folder, paths rewritten
    nas.py       Settings > NAS: SMB/NFS shares mounted at /nas/<letter> through sudo + docker/mastarr-mount, the share test
                 (read, write, hardlink), the "check_nas" reconnect task, the NAS health check
    offline.py   offline drive protection: `drive_down(path)` before acting on missing files; `sweep()` alerts (check_nas)
    backups.py   System > Backups: download, keep, restore (staged, applied at the next start by `apply_staged`)
    updates.py   System > Updates: the GitHub repository's releases against `__version__`, one alert per version; in the
                 Windows app also downloads the installer, checks GitHub's digest and runs it (`install`, `install_at_start`)
    achievements.py milestones, badges and secrets (`evaluate`, `unlock_secret`), `achievement.unlocked` over SSE; what
                 several progress functions read (keywords, imports, ended series) goes through `_shared`, read once a pass
    dashboard.py the Dashboard's drives (days until full), library growth, downloaded a day, recently added, Wanted totals,
                 Library Makeup (`library`), the Pipeline/Import Clock/Sources (`pipeline`), the Live tile's readouts
                 (`system`) and library titles' posters for its downloads (`titles`)
    throughput.py the Live graph: download speed in, Plex streams + upload out, kept in memory for a day (`Sampler`: every
                 few seconds while a Dashboard asks, `throughput.sample` over SSE; else once a minute; off with the queue monitor)
    summary.py   the weekly summary alert (`weekly_summary` schedule; a quiet week sends nothing)
    kodi.py      Kodi .nfo files and artwork next to imports (Media Management `kodi_metadata`, off), `write_kodi_metadata`
    explore.py   Watch Now's Six Degrees (BFS over `top_cast`)
    pathview.py  how paths look in the UI: /nas/<letter> as <letter>:\, /data as DATA_SHOWN_AS; an ASGI middleware rewrites
                 /api JSON and query strings both ways, realtime payloads go through `pathview.outgoing`
    api/v1/      routers (one module per resource)
    api/arrcompat.py the Radarr/Sonarr v3 API subset at /radarr/api/v3 and /sonarr/api/v3 (API key only)
                 for apps made for them: shapes follow Radarr/Sonarr's resources, writes go through the services
    mcp.py       the MCP server at /mcp (Streamable HTTP, JSON replies, stateless; API key as X-Api-Key, Bearer or
                 ?apikey): tools call /api/v1 in-process (`call_api` over `httpx.ASGITransport`), so permissions and
                 side effects are the API's; `api_routes`/`api_request` reach any route but BLOCKED_PATHS. Tests: tests/test_mcp.py
    migrations/  Alembic env + versions (render_as_batch for SQLite; shipped as package data)
  alembic.ini
  tests/
backend/tools/demo_library.py  a made-up library (invented titles, drawn posters) for the README's screenshots: the only
                   data screenshots may show
desktop/           the Windows shell (Rust): main.rs (window, tray, events), server.rs (runs the server), system.rs (Win32)
packaging/         windows/ (build, installer, smoke test), fonts/ (open fonts for posters, bundled in the app)
frontend/src/
  components/ui/   shadcn-style primitives
  components/layout/ app shell (sidebar, top bar, mobile nav, command palette)
  pages/           one folder per area
  lib/             api client, auth, realtime, theme, nav config
  i18n/            UI languages: index.ts (a DOM translator keyed by English text, `{n}` holes), flags.tsx, <code>.json
docs/PORTING.md   what was ported from where
reference/         read-only upstream sources (never modified, never imported, not in Docker context)
```

## Conventions
- Backend route handlers are plain `def` (run in FastAPI's threadpool) using the sync SQLAlchemy session from `Depends(get_db, scope="function")`: it commits before the response is sent (FastAPI's default commits after, which races the client's next request). Async code that needs the DB uses `session_scope()` inside `asyncio.to_thread`.
- All routes live under `/api/v1`. Auth: `X-Api-Key` header (or `apikey` query param, as Radarr allows) acting as admin, or the `mastarr_session` cookie set by the UI login. Permission checks use `require_permission(...)`, which mirrors Seerr's `hasPermission` (admin bit always passes).
- Settings: each section is a Pydantic model in `mastarr/settings/sections.py`. Fields annotated with `Secret` are encrypted at rest (Fernet, key derived from `APP_SECRET_KEY`), masked as `********` in API responses, and a masked value sent back on update means "keep the existing value".
- Logs go through the cleanser ported from Radarr's `CleanseLogMessage` before being written; never log secrets or Plex tokens directly anyway.
- Migrations run with SQLite foreign keys off (`migrations/env.py`), because a batch migration rebuilds the table and
  dropping the old one would cascade-delete its children; `tests/test_upgrades.py` checks a rebuild keeps them.
- Every schema change gets a new Alembic migration in `backend/mastarr/migrations/versions` (`alembic revision --autogenerate -m "..."`, then review it; `alembic check` must report no drift). Datetime columns use `UTCDateTime` from `mastarr.db`, never bare `DateTime`.
- Migrations run automatically on startup (`mastarr.db.migrate.upgrade_to_head`).
- Ported code keeps a header comment naming the reference file it came from. Simplifications get a `TODO(ref):` comment saying what was skipped. Record ports, skipped tests and deviations in [docs/PORTING.md](docs/PORTING.md).
- Movies and TV are separate stacks wherever Radarr and Sonarr differ (quality IDs, sources, language IDs, parser rules). Never merge them; select by `media_type` ("movie" | "tv") via `mastarr.profiles.QUALITY_MODULES`.
- Regexes from C#: compile with `mastarr.parser.common.net_regex` (handles `\k<name>`), use `RegexReplace` for .NET replacement strings, and `group_success/group_value/group_captures` for `Groups[...]` semantics.
- Ported C# tests: extract cases with `backend/tools/port_testcases.py <fixtures.cs> --out backend/tests/parser/data/<app>`, then translate the method bodies into pytest using `tests.parser.porting.cases(app, fixture, method, refs)`.
- Indexers: `fetch_releases` never raises; failures are recorded through `indexers.status` (Radarr's escalation backoff) and exposed as `indexer.last_error`. Indexer settings are a Pydantic model per implementation (`indexers/settings.py`) using the same `Secret` marker; session cookies are stored encrypted in `indexer_status.cookies`. Download URLs and magnets can carry passkeys, so the API never returns them; downloads go through `GET /api/v1/release/download?guid=` for GUIDs a recent search returned.
- Indexer tests replace HTTP with `mastarr.indexers.http.transport = httpx.MockTransport(...)` (`mock_http` fixture) and record rate-limit waits instead of sleeping. qBittorrent tests do the same with `mastarr.downloadclients.qbittorrent.proxy.transport` and `tests/downloads/fake_qbit.py` (an in-memory qBittorrent API).
- Decision engine: specifications run on plain dataclasses (`decisions/movie/models.py`) with a `MovieDecisionContext` (`decisions/context.py`) holding everything they look up; tests build one with `tests/decisions/context.py` and the builders in `tests/decisions/helpers.py`. `decisions.service.context_for(db, media_type)` fills it from the database. Custom formats are separate per media type and stored in the Radarr/TRaSH JSON shape. Interactive search evaluates every release against a profile (`profile_id`, default the first per media type) and stores the evaluation in `release_evaluations`.
- Grabs: `POST /api/v1/release {guid}` sends a release from a recent search to qBittorrent; the .torrent is fetched through the indexer and uploaded (magnet only when that is all the release has), tagged `mastarr-<grab id>`, and recorded in `grabs` with the info hash. The queue monitor (`downloadclients/monitor.py`, started in the app lifespan, off in tests via `MASTARR_QUEUE_MONITOR=false`) polls qBittorrent and pushes `queue.updated` over SSE.
- Outgoing HTTP clients pass `verify=mastarr.core.tls.ssl_context()`; building a fresh SSL context per client costs ~130 ms.
- Download clients: `TorrentClient` (`downloadclients/base.py`) is the interface; `service.IMPLEMENTATIONS` maps
  QBittorrent, Transmission and Deluge to their client and settings. Each reports `DownloadClientItem.state` in
  qBittorrent's words (the queue page and the stall tracker read those). Tools that need qBittorrent's API (RAR guard,
  queue order, leftovers, seeding goals, the leak test) check `isinstance(client, QBittorrent)`. Tests fake Transmission
  and Deluge with `transmission.proxy.transport` / `deluge.proxy.transport` (`tests/downloads/test_{transmission,deluge}.py`).
- Paths in the UI: the database and the code always hold container paths (`/nas/M/...`, `/data/...`); `mastarr.pathview`
  shows them as drive letters and turns typed ones back. Never format a shown path on the server; tests:
  `tests/test_pathview.py`. NAS tests fake the helper (`nas.run_helper`, `nas.is_mounted`, `nas.available`): `tests/test_nas.py`.
- No VPN management: the user's VPN app handles it (dropped for the one-container version). Mastarr only alerts when the download client stops answering for 2 minutes
  (`downloadclients.service._alert_unanswered`): it can't restart a client running outside its container.
- Offline drives: anything that acts on files missing from a folder asks `offline.drive_down(path)` first (scans skip,
  imports wait in the queue, renames/moves/subtitles/media info skip, the recycle bin's cleanup leaves it); actions a
  person asked for call `offline.check_writable` (raises `DriveOffline`, answered 409). Tests set `offline.TTL = 0`
  (tests/conftest.py) and fake a dropped share by patching `os.scandir` (tests/movies/test_offline.py).
- Bad releases: `tracking.FAKE_RELEASE_REASONS` fail a download (blocklist, search again) instead of asking for a
  manual import; the video checks only run for downloads (`item` set), never on files already in the library.
- Archived downloads (Media Management `unpack_archives`, on; the torrent tools' `rar_guard` is off by default, and
  migration 0031 turned it off where it was on): `tracking._waiting_to_unpack` asks `mediafiles.unpack.state(folder)`
  before an import; archives holding a video are unpacked in the background (one at a time) into the download's
  `_unpacked` folder, imported from there (hardlinked) and the folder removed by `unpack.cleanup` after the import. A
  broken archive fails a grabbed release. RAR and 7-Zip use `unar` (in the Docker image), else unrar, 7z or bsdtar;
  ZIP the standard library. Tests swap `unpack.which`/`unpack.run` and clear `unpack._jobs` (tests/movies/test_unpack.py).
- Deleting files the user would want back goes through `mastarr.recyclebin.discard` (or `recycle=` on `importer.delete_movie_file` /
  `tv.files.delete_episode_file`); tests point the bin at a temp folder (`recyclebin.volume_root`, in `tests/conftest.py`).
- Torrent tools tests use `tests/torrenttools/conftest.py` (`fakes` with the fake qBittorrent, `alerts()` for the admins' alerts).
- Metadata: TMDB access goes through `mastarr.metadata.service.client()` (Settings > Metadata key, else TMDB_API_KEY; v3 key or v4 token detected). Tests swap `mastarr.metadata.{tmdb,imdb,images}.transport` and use `tests/metadata/fake_tmdb.py`; the daily IMDb download is off in tests (`MASTARR_IMDB_REFRESH=false`). Store metadata with `lookup.store()` (serialized writes). Posters/backdrops in the UI use `tmdbImage(path, size)` from `src/lib/images.ts` (served from `/api/v1/imageproxy/tmdb/t/p/<size>/<file>`).
- Movies: background work goes through `mastarr.commands.commands.push(name, body)`; handlers are registered in `movies/tasks.register()` and `downloadclients/processing.register()` at startup, and the UI follows `command.updated` (lib/movies.ts `useRunCommand`, `useCommandRunning`). File operations use `mastarr.core.disk.transfer_file(..., TransferMode)` and paths `mastarr.core.paths`; imports hardlink when the download may still seed (never move a seeding file). Each queue poll runs `downloadclients.processing.track_items`, which queues `process_monitored_downloads` to import, fail (blocklist + search again) or remove finished downloads.
- Movie tests: `tests/movies/test_api.py` has `fakes` (fake TMDB, a Torznab feed, the fake qBittorrent) and `api` fixtures, and `settle(client)` waits for chained commands; `tests/movies/conftest.py` turns off size-based sample detection (test videos are tiny).
- TV: episodes come from TMDB seasons (`tv.service.refresh_episodes`); air dates are days (`Episode.air_date_utc` is midnight UTC). `RemoteEpisode.movie` returns the series so the shared release-level specifications run unchanged; Sonarr-only rejection reasons live in the shared enums (download 200+, import 100+). Grabs and history carry `series_id` + `episode_ids`/`episode_id`; a failed download's re-search is the `Redownload` tuple from `tracking.publish_download_failed`, pushed with `tracking.push_redownload`. TV tests use `tests/tv/conftest.py` (`api`, `qbit`, `Feed`, `settle`, `write_video`) and `tests/decisions/tv_helpers.py` for Sonarr's decision fixtures.
- Frontend TV: `src/lib/tv.ts` (series hooks, monitor options, episode status/labels), pages under `src/pages/tv`; Library Import (`src/pages/library/LibraryImportPage.tsx`) and Manual Import serve both media types. Commands go through `useRunCommand()` with `{name, movieIds | seriesIds | seriesId + seasonNumber/episodeIds}`; interactive search grabs use `GrabTargetContext`.
- Calendar: `GET /api/v1/calendar` returns raw events; the UI (`src/lib/calendar.ts`) computes the status colour from the event and the live queue. Episode air times come from TVmaze on series refresh (`metadata/tvmaze.py`, off in tests via `MASTARR_TVMAZE=false`; tests swap `tvmaze.transport` and `tvmaze.sleep`). Use `tv.service.aired_before(now)` for "has aired" filters.
- Only admins sign in (Mastarr is the server owner's): `auth.deps.resolve_principal` ignores anyone else's session and
  `/auth/login` refuses them; the people the server is shared with never sign in, their Plex watchlists (read through
  the owner's account) are their requests. No Plex or Jellyfin sign-in, no request portal (migration 0039 dropped the
  others' tokens, passwords and sessions); `main.FrameGuard` keeps Mastarr from being framed by other sites.
- Media servers: Settings > General's `use_plex` / `use_jellyfin` (asked at first-run setup) decide the nav (`/auth/status`
  `servers`; `server` on nav items and children, `visibleNav(permissions, servers)`).
  Jellyfin: section `jellyfin` (`JellyfinSettings`; `api_key` a Secret made on the server when an admin connects);
  titles' `media.jellyfin_id`, users' `jellyfin_user_id`; `library_hooks` tell both servers. Plex-only: Server Stats,
  watchlists, posters. Tests swap `mastarr.jellyfin.client.transport` (`tests/test_jellyfin.py`'s `FakeJellyfin`).
- Plex: settings section `plex` (`PlexSettings`; `url` = override or chosen connection); the linked admin's token is `User.plex_token` (encrypted), found through `owner_user_id`. Availability lives in `media`/`media_seasons` (`models/media.py`, `MediaStatus`); write it only through `mastarr.availability`. After an import call `library_hooks.imported(db, media_type, title_id, path)`. Tests swap `mastarr.plex.{plextv,server}.transport` and use `tests/plex/fakes.py`; patch `scanner.sleep` and reset `scanner.status`.
- Cardigann: definitions live in `<config>/definitions` (Prowlarr's package, refreshed by the `update_indexer_definitions` task, off in tests via `MASTARR_INDEXER_DEFINITIONS=false`) and `<config>/definitions/custom`; never edit them, the engine must run them as Prowlarr does. A Cardigann indexer is implementation `Cardigann` with `definition_file` in its settings; `cardigann.settings.settings_model(file)` builds its form (site settings marked `site`). Tests copy definitions into the config dir (`tests/indexers/cardigann/data` holds unchanged copies from the reference) and fake sites with `mock_http`.
- Requests: create through `requests.service.create(db, acting, RequestBody, ...)` (`source` manual|watchlist|rss; content rules judge `rules_user`), change status only through its approve/decline/delete/`media_changed`, and send approved ones with `requests.library.send(request_id)`. The UI's lifecycle label is `display_status`. `request.updated` and `media.updated` go over SSE. Watchlist items are processed once per owner (`user:<id>` or `rss:<feed id>`) in `watchlist_items` until reset.
  Friends' watchlists (shared users who never sign in): `RequestSettings.friend_watchlists` (user ids, read-only in the
  form; `/plex/friends` lists and follows, importing the user), read with the owner's token through Plex's GraphQL
  friends API (`plex.watchlist.friends`/`friend_watchlist`, after Pulsarr) under the same `user:<id>` owner, on the
  `friend_watchlists` schedule; the `watchlist_sync` reads only the admins' own watchlists. Tests fake community.plex.tv in `FakeDiscover` and patch `plex.watchlist.sleep`. Tests use `tests/requests/conftest.py` (`users`: `use(name)` stands in for that user through a `current_principal` override, as a watchlist sync acts for them; `link_owner`, `settle`) and swap `mastarr.plex.watchlist.transport`.
- Radarr/Sonarr import: `arrimport` reads the app's API with a session token (the API key stays in memory, never in commands or logs); `POST /arrimport/preview`, then `/arrimport/run` queues the `arr_import` command and publishes `arrimport.progress`. Tests fake the app with `mastarr.arrimport.common.transport`.
- History: write events with `mastarr.history.record(db, HistoryEventType.X, title, ...)`; it publishes `history.added`. Admin alerts go through `mastarr.notifications.alert(...)` (never raises; in the app only: Discord was removed at the owner's request); sync code uses `notifications.notify_admins(db, ...)`.
- Moving titles: change the path in the database, commit, then `mediafiles.move.queue(media_type, [(id, old, new)])`; the `move_titles` command moves each folder (`core.disk.transfer_folder`) and reverts the path when a move fails. Root folder edits go through `rootfolders.change` (returns the moves); root folder routes publish `rootfolder.updated` after committing. Plex scans of several folders go in one `plex.queue_update(db, media_type, [paths])`.
- Timings: every recurring job's interval lives in Settings > Schedules (`mastarr/schedules.py`: choices per job, stored in its own section or `ScheduleSettings`, 0 = off where offered). Register jobs with `schedules.interval(key)` (None = off: registered, runnable by hand, never scheduled) and add a `Schedule` for any new recurring job; `schedules.apply` reschedules live. The queue monitor polls at the download interval only while something is downloading, else at `queue_idle`.
- A movie or series may have no quality profile (`quality_profile_id` None: managed by hand, like unmonitored):
  the domain has `has_profile`, the libraries stand in `profiles.no_profile(media_type)`, and automatic searches skip it.
  Bulk changes go through `movies.service.edit_movies` / `tv.service.edit_series` (`/movie/editor`, `/series/editor`).
- Collections: the page lists them from `movie_metadata.collection_tmdb_id`; `movie_collections` rows exist only for
  collections set up through `movies.collections.save` (monitored + add options). `add_movie` / `delete_movie` keep
  their `excluded` list; the `refresh_collections` command syncs monitored ones (tests: `tests/movies/test_collections.py`).
- Large libraries: list endpoints preload what each row needs in a few queries (`MovieLibrary.preload()`, `tv.service.all_resources`); SQLAlchemy's identity map holds rows weakly, so per-row `db.get` in a loop is a query each time.
- Settings fields marked `json_schema_extra={"readonly": True}` are dropped from API updates (set by Mastarr only). `enum_labels` in `json_schema_extra` gives `SchemaForm` readable option names; `SchemaForm` takes `groups` for headed sections.
- Modular packages behind interfaces: parser, decision engine, indexers, download clients, metadata, Plex, requests, import, notifications.
- Frontend pages are lazy-loaded: add new ones to `App.tsx` with `page(() => import(...), "Name")`. Use `relative` on a scroll wrapper that holds `sr-only` text (absolutely positioned text escapes it and widens the page on phones), and `grid-cols-1` on form rows that are single-column on phones.
- Extras (Settings > Extras, `ExtrasSettings`: marquee, occasions, screensaver, easter eggs), all Mastarr's additions:
  `GET /api/v1/extras` returns the switches and today's occasion; the UI reads it with
  `useExtras()` (`src/lib/extras.ts`) and hides each extra that's off. `occasions.today()` honours `MASTARR_TODAY`
  (YYYY-MM-DD) to see an occasion out of season; tests patch it. An occasion that `bills` (a genre or a collection)
  changes what the Blockbusters row asks TMDB for. Oscars week's row reads Wikidata (`metadata/oscars.py`, never
  raises; tests swap `oscars.transport`). Server Stats' extras read `plex_plays`/`plex_streams` and match library
  titles by Plex rating key (`media.rating_key`) or title (`serverstats/extras.py`); tests: `tests/requests/test_extras.py`.
- Frontend look (DESIGN.md, after the owner's Apple reference): one font, Inter Variable (no monospace; numbers use `tabular-nums`), except League Gothic on the Blockbusters marquee (`font-marquee`); weights 400/600/700, never 500; one accent: `bg-action` for solid fills behind white text, `text-primary` for links and icons (it turns sky blue on dark); every button a pill, cards `rounded-xl` (18px), inputs `rounded-lg` (11px, `fieldClass` from `ui/input`); no shadows on chrome (`shadow-product` only on hero posters). `className="dark"` scopes the dark tokens to an element: the black sidebar and the black title tiles use it in the light theme. Desktop browsers: no phone layouts needed. Pages fill the window; posters are `POSTER_WIDTH` (156px, `components/titles/TitleCard.tsx`; the Movies and TV grids offer small/medium/large, `POSTER_SIZES`): grids add columns of cards (poster + tray) as the window widens (`repeat(auto-fill, ${CARD_WIDTH}px)`, `VirtualGrid`), never stretch; card grids use `repeat(auto-fill,minmax(min(100%,Npx),1fr))`. Horizontal rows are `ScrollRow` (edge fades, arrows at both sides).
- Charts: every chart is bklit-ui (https://ui.bklit.com, vendored under `components/charts`, never hand-drawn SVG; its
  README lists the local edits: weights 600 not 500, no monospace). Pages use the wrappers in `components/viz.tsx`
  (`TimeArea`, `ColumnBars`, `RankBars`, `ShareBar`, `Dial`, `NotchMeter`, `ProgressRing`, `HourDial`, `VizTip`,
  `VizLegend`); colours are the `--chart-*` tokens in index.css (mapped to the app's), series by entity, never by rank.
- Poster cards (everywhere a poster is a card): `PosterFrame` (`components/library/PosterBits.tsx`): the `Poster`
  with nothing on it but the select mark, and the tray down its right side, `TRAY_WIDTH` wide, with its marks from the
  top down. One vocabulary (the file's comment): `MediaMark` only where movies and series mix, then one `LibraryMark`
  (`LibraryState`: downloaded, partial, downloading, notOut, missing, notDownloaded; Discover-style cards derive it in
  `OwnershipMarks` from availability), `CutoffMark`, `UnmonitoredMark` (managed by hand); `MarkLegend` lists them in the
  poster options. No colour bar. The Movies and TV pages put an `InfoButton` at the tray's bottom (`PosterFrame`'s
  `info`): a click shows the title's details (no hover cards on posters). A card is `CARD_WIDTH` (poster + tray; library grids
  `cardWidth(posterWidth)`), so grids and rows lay out cards, not posters. Under it the title and `TitleMeta` (year,
  content rating; IMDb only when the one `posters.imdb` preference is on: `useShowImdb` in the poster options,
  `useImdbShown` on cards, both in `TitleBits`, off by default); TMDB and the other poster options are lines of their own.
  `CARD_TEXT_HEIGHT` and `cardHeight` keep virtualized rows exact; `CardSkeleton` is the placeholder. The info panel
  slides out beside the tray (anchored to the whole `PosterFrame`, as tall as it, `.poster-info` in index.css) and
  slides back on scroll or an outside click.
- Must see in 4K: `mastarr/cinematic.py` (`SHOWCASES` by IMDb id, then genres, TMDB keywords and acclaim) gives the
  movie and series resources `must_see_4k`, the Movies/TV Show list's "Must see in 4K" and a custom filter field.
  Tests: `tests/test_cinematic.py`.
- Now Playing's stop button: `POST /serverstats/activity/{session_id}/stop {message}` (Tautulli's terminate_session,
  `PlexServer.terminate`; Plex Pass servers only).
- Dashboard (`/dashboard`, admins' home; `/` sends everyone else to Discover): `pages/dashboard/`: a greeting and live
  numbers on top, then `BlockbustersRow` with its marquee (always first), then the Live tile (`Telemetry.tsx`: the in/out
  graphs from `/dashboard/throughput?window=900|3600|86400` + `lib/throughput.ts`, speeds in Mbps via `formatBits`
  (`FlowBits`, `FlowNumber` from `ui/flow.tsx` roll live numbers);
  `NowPlaying.tsx`'s `NowPlayingStreams` when Plex is in use and `Downloading.tsx`'s Downloading Now inside it), then
  `Panels.tsx` (attention strip, Downloading Soon, Recently Added, This Week on Plex, Wanted), `Insights.tsx` (Pipeline,
  Import Clock, Library Makeup, Sources), `Achievements.tsx`, `Library.tsx` (drives, library growth).
  Its own data is `mastarr/dashboard.py` (`/dashboard/{drives,growth,recent,wanted,library,pipeline,system,titles}`) and
  `mastarr/throughput.py`; tests: `tests/test_dashboard.py`, `tests/test_throughput.py`. Discover leaves the
  Blockbusters and Downloading Soon rows to the Dashboard for admins (`useMarqueeOnDashboard`). The sidebar's stream
  count sits on Dashboard; Requests (in Manage) turns green while requests wait for approval.
- Server Stats' title links (`serverstats/links.py`): a movie by Plex's rating key then title, a show by its rating key
  (an episode's `grandparent_rating_key`) then title, then the title without Plex's "(US)"/"(2009)".
- Custom filters (Movies and TV pages): `lib/customFilters.ts` (rules, operators, matching, `compareBy`), the fields in
  `lib/libraryFields.ts` (`MOVIE_FIELDS`, `SERIES_FIELDS`; every field but lists is also a sort, `f:<key>` in `?sort=`),
  the menu and builder in `components/library/CustomFilters.tsx`; saved per user as `movies.customFilters` /
  `series.customFilters` preferences, the active one in `?cf=`. Add a field there to make it filterable and sortable.
- UI preferences that should last (poster options and size, list views) go through `usePreference(key, fallback)`
  (`src/lib/preferences.ts`): kept with the user (`users.preferences`, `GET/PATCH /auth/me/preferences`), mirrored in
  localStorage for the first paint. localStorage alone is for per-browser conveniences.
- Media info: imports read it through the import context's `read_media_info` (tests leave it reading nothing; Settings
  > Media Management > Analyse video files); files already in the library are read by the `read_media_info` job
  (Settings > Schedules), and a rescan that sees a size change clears it to be read again. The API's shape is
  `mediainfo.resource()`; series lists carry `statistics.files` (`tv.service.file_summaries`). Tests:
  `tests/test_mediainfo.py` (Radarr's formatter and naming fixtures) — patch `mediainfo.read`/`available`.
- People: `/person/:id` and `/company/:id` (every user; monitoring is admin) come from `mastarr.people`; title details
  carry `director_people`, `creator_people`, `writer_people`, `companies` and cast `id`s so the cast and crew link there
  (`personPath`). Monitoring adds titles like monitored collections: `people.save`, `people.sync` (`refresh_people`),
  `note_added`/`note_deleted` from the movie and series add/delete. Tests: `tests/test_people.py` (FakeTmdb `people`,
  `companies`).
- Subtitles: Settings > Subtitles (`SubtitleSettings`: languages, which titles get them by themselves, minimum
  scores, the sites and their keys as `Secret`s). Searches go through `subtitles.service` (`run` for the
  `subtitles_search` command, `run_wanted` on the schedule, `after_import` from `library_hooks.imported`); saved files
  are `SubtitleFileRow`s and `subtitle_searches` keeps the back-off. Sites raise `ProviderUnavailable` to be paused.
  Tests swap `mastarr.subtitles.providers.transport` or `service.providers` (`tests/test_subtitles.py`).
- Posters: Settings section `posters` (`PosterSettings`: what to make, languages, sources, keys as `Secret`s, one
  `PosterStyle` per kind), edited on Library > Posters' Style and Sources tabs, not Settings. Images go to the asset
  folder (Kometa's layout) and `poster_assets`; a run keeps what's made (and anything `custom`, picked by hand) unless
  `force`, and uploads to Plex only when the file's hash changed. Runs are the `posters_run` command (`titles`,
  `kinds`, `force`), the `posters` schedule, and `posters_new_titles` for imports (`library_hooks.imported` ->
  `note_new`, made once Plex has a rating key). Progress goes out as `posters.progress`. Putting Plex's own artwork
  back checks it took (`_plex_own` reads Plex's choices again after the PUT) and marks only what went back `plex_own`;
  one title's goes straight through `POST /posters/title/{type}/{id}/plex`. Grids ask for small copies
  (`/posters/image/{id}?w=`, cached by hash) and for what Plex shows instead of `plex_own` ones (`/posters/plex/{id}`).
  The Movies and TV pages get `poster_art` (`posters.service.library_art`: Settings `in_library`, `hide_titles` with
  the row's `titled`). Tests swap `mastarr.posters.sources.transport` (image downloads), `tmdb.transport` and
  `plex.server.transport` (`tests/test_posters.py`).
- Celebrations and easter eggs (Settings > Extras `celebrations`, `easter_eggs`): the UI's side is `src/lib/eggs.ts`
  (the projector sound, loading lines, the `celebrate` bus fed by realtime) and `components/layout/Celebrations.tsx`.
  75 achievements, milestones and badges only (no secret ones); rows of removed ones stay in the table but count for
  nothing (`achievements._KEYS`).
  Imports record `previous_quality` on upgrades (the Glow Up). Tests: tests/test_achievements.py.
- Backups and updates: a restore never swaps the database under a running Mastarr (staged as `mastarr.db.restore`,
  then `backups.restart()`; tests patch `backups._stop`). Update checks read GitHub with `updates.transport`.
- Watch on Plex: Mastarr has no player; a title Plex has links to its Plex Web page (`plex.service.web_url`,
  `GET /api/v1/plex/web/{media_type}/{id}`, Watch Now's `plex_url`), opened in a new tab. Use
  `components/titles/WatchOnPlex.tsx`.
- Title pages (`/title/...`) are for titles you don't have: an admin opening a library title goes to its library page
  (`GET /discover/title/{type}/{id}/library`), and cards link there directly (`titlePath`, the cards' `library_id`,
  `LibraryMark` on the poster). Library pages show the title page's details too (`components/titles/TitleSections.tsx`:
  facts, cast, requests), then their tabs, then Similar. The only related-titles row anywhere is Similar
  (`metadata.similar`, `GET /discover/similar/...`; Discover is for recommendations): very similar titles you don't
  have first, with a Get/Request button, then yours, then the rest. Tests: `tests/requests/test_similar.py`.
- No explanatory text on pages, even for features that are only medium hard to figure out: no subtitles under
  headers, no field hints or setting descriptions under inputs, no help paragraphs in cards, dialogs or empty states.
  What stays: live data (counts, sizes, last checked, units, retention), errors, state notices (offline, not linked)
  and terse consequences in confirm dialogs. Explanations go in the User Guide instead. Settings fields keep their
  Pydantic `description`s: the forms don't show them, the guide's Settings Reference does.
- Headers are in title case (each word capitalised except a, an, and, as, at, but, by, for, from, in, of, on, or,
  the, to, via, with... unless first or last): page, card, dialog, section and empty-state titles, nav items, schema
  form groups, Discover rows. Buttons, form labels, options and body text stay in sentence case. Headers built from
  lowercase words use `capitalized()` from `src/lib/utils.ts`.
- User Guide (Settings > User Guide, `/settings/guide`): one Markdown chapter per area in
  `frontend/src/pages/settings/guide/*.md` (`# Chapter`, `## Section`; a new file shows up by itself, `ORDER` in
  `UserGuidePage.tsx` places it), rendered by `guide/markdown.tsx`, then the Settings Reference built live from
  `GET /settings/{key}` and `/schedules`. Every user-facing change updates the chapter it touches in the same change.
  `tests/test_user_guide.py` fails when a nav page isn't in the guide or a guide link points nowhere.
- Discover's filters and its Settings > Extras switches sit behind the cog in its header.
- Languages (Settings > General `language` for everyone, the `language` preference per user, Profile page): the UI
  stays written in English and `src/i18n` translates what renders (text, placeholder, title, aria-label) from
  `<code>.json` (English -> translation, lazy-loaded). Write whole sentences with values in `${}` holes, never English
  words picked at runtime (`${n === 1 ? "is" : "are"}` leaves English in every translation: write two sentences); a
  plural suffix glued to a word (`day${s}`) is fine. After adding text run `node frontend/tools/extract-strings.mjs`
  (writes `strings.json`) and add the new strings to every `<code>.json`. Elements with `data-no-translate` are left
  alone. RTL languages (ar, ur, fa) keep the LTR layout; `data-script="rtl"` runs each line in its own direction.
  Flags are drawn in `i18n/flags.tsx` (Persian: the Lion and Sun, at the owner's request).
- Frontend: TanStack Query for all server state, `api()` helper in `src/lib/api.ts`, toasts through sonner, destructive actions behind a confirm dialog, every list has a skeleton and an empty state. Nav visibility comes from `src/lib/nav.ts` + the user's permissions; the server enforces the same permissions.

## Reference repository rules
Sources in `./reference`: Radarr, Sonarr, Prowlarr, Indexers (Prowlarr definitions), Seerr, Tautulli (Server Stats).
- Copy as much as possible: code, regexes, constants, enums, mappings, defaults, API call sequences and test cases.
- Translate C# and TypeScript as literally as practical: same rules, check order and edge cases. Use the `regex` package so .NET patterns work with minimal changes.
- **Never modify `./reference`. Never import from it at runtime.** It is excluded from Docker via `.dockerignore`.
- Don't read the repos broadly. Use grep and targeted reads for the current phase only, and list the reference files you plan to use at the start of each phase.
- The spec decides scope; the reference decides behavior. When the spec asks for something simpler than the reference, implement the simplest version that behaves the same in the common case and leave a `TODO(ref):`.
- Where to look: Radarr/Sonarr `src/NzbDrone.Core/{Parser,Qualities,CustomFormats,DecisionEngine,MediaFiles,Organizer,Download/Clients/QBittorrent,Notifications/Plex}` and `src/NzbDrone.Core.Test/ParserTests`; Prowlarr TorrentLeech, Newznab categories, Torznab parser, indexer status/backoff, Cardigann; Seerr `server/` (Plex OAuth, watchlist, scanners, requests, permissions, quotas, TMDB discover) and `src/` for UX.

## Run (development, Windows)
Python 3.12 is the target. This machine has 3.13 via the `py` launcher, which also works for development.
```bash
py -3.13 -m venv backend/.venv
backend/.venv/Scripts/python -m pip install -e "backend[dev]"
cp .env.example .env            # then set APP_SECRET_KEY
backend/.venv/Scripts/python -m mastarr      # API + built UI on http://localhost:5656 (runs migrations on start)
npm --prefix frontend install
npm --prefix frontend run dev                # UI with hot reload on http://localhost:5173, proxies /api to :5656
```
Dev config (DB, logs) goes to `./config` unless `MASTARR_CONFIG_DIR` is set.

## Windows app
```powershell
packaging\windows\build.ps1 -Python backend\.venv\Scripts\python.exe   # -SkipUi when only the server or shell changed
dist\windows\app\Mastarr.exe                                             # MASTARR_CONFIG_DIR and MASTARR_PORT for a test copy
```
The shell takes `--tray` and `--quit`. Only one Mastarr runs per Windows account.

## Docker
```bash
docker compose up -d --build
docker compose logs -f mastarr
```
Its data is the `mastarr_config` volume. The `APP_SECRET_KEY` an install started with decrypts its stored secrets: never
replace it or print it. Moving a library between machines or into Docker: stop Mastarr, copy the config, then
`docker compose run --rm mastarr python -m mastarr.relocate "M:\" /nas/M --client-host host.docker.internal --nas //nas/media`.

## Test
```bash
backend/.venv/Scripts/python -m pytest backend/tests -q
npm --prefix frontend run typecheck
npm --prefix frontend run build
```

## Migrations (run from `backend/`; uses `MASTARR_CONFIG_DIR` or `./config` for the DB)
```bash
.venv/Scripts/alembic revision --autogenerate -m "describe change"
.venv/Scripts/alembic upgrade head
.venv/Scripts/alembic check
```

## Known environment notes
- The root `.gitignoregit` file predates the scaffold and looks like a mangled command; it's unused (`.gitignore` is the real one).
