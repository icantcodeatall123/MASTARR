# Porting log

What was ported from the reference repositories, what was skipped, and where behaviour intentionally differs. Updated each phase.

## Phase 2: release parser, qualities, default profiles

### Layout
Radarr and Sonarr use different quality IDs, quality sources, language IDs and parser rules, and TRaSH custom formats depend on those values. So the two parsers are kept as separate literal ports:

| Package | Ported from |
|---|---|
| `mastarr/parser/common.py` | .NET behaviour the C# relies on (Regex quirks, `int.TryParse`, `string.Remove/Insert` bounds, `Path.GetExtension`, `RemoveAccent`), `Parser/RegexReplace.cs`, Sonarr `Indexers/XmlCleaner.ReplaceUnicode` |
| `mastarr/parser/movie/` | Radarr `Parser/{Parser,QualityParser,LanguageParser,ReleaseGroupParser,ParserCommon,SceneChecker,IsoLanguage(s)}.cs`, `Parser/Model/{ParsedMovieInfo,SubtitleTitleInfo}.cs`, `Qualities/*.cs`, `Languages/Language.cs`, `MediaFiles/{FileExtensions,MediaFileExtensions}.cs`, `Organizer/FileNameBuilder.Iso639BTMap` |
| `mastarr/parser/tv/` | The Sonarr equivalents of all of the above, plus `Parser/Model/{ParsedEpisodeInfo,SeriesTitleInfo,ReleaseType}.cs` |
| `mastarr/profiles/` | `Qualities/QualityDefinitionService.cs` (seed + reset), `Profiles/Qualities/QualityProfileService.cs` (default profiles, `GetDefaultProfile`), `QualityProfile.GetIndex`, `QualityIndex`, `QualityModelComparer` |

### Tests
`backend/tools/port_testcases.py` extracts every `[TestCase(...)]` from the C# fixtures into `backend/tests/parser/data/{radarr,sonarr}/*.json`. Counts were checked against a grep of each file. The pytest modules hold the translated assertions.

| Suite | Fixtures | Cases |
|---|---|---|
| Radarr parser | Parser, QualityParser, LanguageParser, ReleaseGroupParser, Edition, Crap, HashedRelease, NormalizeTitle, SceneChecker, SlugParser, Url, IsoLanguages, ExtendedQualityParserRegex, AnimeVersion | 1,034 TestCases + TestCaseSource data |
| Sonarr parser | Parser, SingleEpisode, MultiEpisode, AbsoluteEpisodeNumber, DailyEpisode, Season, SeasonTitle, AnimeMetadata, Crap, HashedRelease, IsPossibleSpecialEpisode, MiniSeries, NormalizeEpisodeTitle, NormalizeSeriesTitle, ParsedEpisodeInfo, PathParser, QualityParser, LanguageParser, ReleaseGroupParser, SceneChecker, SubGroup, UnicodeRelease, Url, IsoLanguages, SeriesTitleInfo, ExtendedQualityParserRegex, AnimeVersion | 1,615 TestCases + TestCaseSource data |
| Qualities | Radarr/Sonarr QualityFinder, Quality (int conversions), RevisionComparable, Radarr QualityModelComparer, ProfileService (seeding tests) | all cases |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Radarr `ParserTests/ParsingServiceTests/*` (GetMovie, Map, ParseQualityDefinition) | Need the movie library and ParsingService. Phase 8. |
| Radarr `ParserTests/RomanNumeralTests/RomanNumeralConversionFixture` | Roman numerals are only used by ParsingService title matching. Ported with it in phase 8. |
| Sonarr `ParserTests/ParsingServiceTests/*` (GetEpisodes, GetSeries, Map) | Need series and episodes. Phase 9. |
| Sonarr `ParserTests/ValidateParsedEpisodeInfoFixture` | Validates against a `Series` (daily vs standard). Phase 9. |
| Sonarr `ParserTests/ReleaseComparerFixture` | Compares grabbed releases for the blocklist. Phase 8. |
| Radarr/Sonarr `Profiles/ProfileServiceFixture` delete-in-use tests, `GetAcceptableLanguages` | Need movies and import lists. Phase 8. |
| Radarr/Sonarr `Qualities/QualityDefinitionServiceFixture` | Mock-repository tests of the same insert/update/delete logic covered by `test_seeding_*`. |
| Sonarr `Qualities/QualityModelComparerFixture` | Same comparer and assertions as Radarr's, which is ported. |

### Deviations
- **TV size limits.** Current Sonarr moved size limits onto each profile item. Mastarr keeps them global per quality (Radarr's model) for both media types, as the spec describes. Seeded Sonarr default sizes are on the TV quality definitions. `TODO(ref)` in `mastarr/profiles`.
- **Radarr reversed-title bug.** Radarr interpolates a reversed `char[]` (producing `"System.Char[]"`). Mastarr reverses the title as intended, the way Sonarr does.
- **`RemoveDiacritics` (Sonarr).** Sonarr uses the Diacritical.Net package. Mastarr uses Unicode decomposition plus a small table for letters without a decomposition (ß, æ, ø, œ, đ, ł, ð, þ, ı, ħ). All ported normalisation tests pass.
- **Path semantics.** .NET path helpers are reproduced with Linux behaviour (Docker): `/` is the separator for `Path.GetExtension`, and only `\0` is an invalid path character. File and folder name helpers accept `\` as well, so Windows-style test paths still work.
- **Random-title tests.** `should_not_parse_random` uses a seeded RNG instead of `System.Random` so failures are reproducible.
- **Quality definition seeding.** Like Radarr, missing definitions are inserted and obsolete ones removed on startup. Mastarr also keeps `weight` and `group_name` in step with the defaults, since neither is user-editable.
- **.NET regex differences handled.** `\k<name>` is rewritten to `(?P=name)`, and replacement strings (`$1`, `${name}`) are converted. Mid-pattern `(?i)` is written as scoped `(?i:...)`. References to group names that don't exist are treated as unsuccessful, as in .NET.

## Phase 3: indexers (TorrentLeech, Torznab), interactive search, health and backoff

### What was ported
Prowlarr no longer has a native TorrentLeech class: it runs `reference/Indexers/definitions/v11/torrentleech.yml` through its Cardigann engine. Mastarr ports that definition together with the parts of the engine it uses, and puts Radarr/Sonarr's Torznab request building in front of it, so a search produces the same TorrentLeech URL that Radarr -> Prowlarr -> TorrentLeech would.

| Module | Ported from |
|---|---|
| `indexers/newznab_categories.py` | Prowlarr `Indexers/NewznabStandardCategory.cs` (generated) |
| `indexers/categories.py` | Prowlarr `Indexers/{IndexerCategory,CategoryMapping,IndexerCapabilitiesCategories}.cs` |
| `indexers/parse_util.py` | Prowlarr `Parser/ParseUtil.cs`, Radarr `Indexers/RssParser.ParseSize`, .NET `WebUtility.UrlEncode` / `Uri.EscapeDataString` |
| `indexers/release.py` | Radarr `Parser/Model/{ReleaseInfo,TorrentInfo,IndexerFlags}.cs`, Sonarr `IndexerFlags.cs`, Prowlarr `IndexerFlag.cs`, Radarr/Sonarr `TorznabRssParser.GetFlags` |
| `indexers/status.py` | Radarr `ThingiProvider/Status/{ProviderStatusServiceBase,EscalationBackOff,ProviderStatusBase}.cs`, `Indexers/{IndexerStatusService,IndexerStatus}.cs` |
| `indexers/generators.py` | Radarr and Sonarr `Indexers/Newznab/NewznabRequestGenerator.cs`, `IndexerPageableRequestChain.cs`, `IndexerSearch/Definitions/*SearchCriteria*.cs`, `NewznabCapabilities.cs` (both) |
| `indexers/torznab_parser.py` | Radarr/Sonarr `Indexers/{RssParser,TorrentRssParser,XmlCleaner,XElementExtensions}.cs`, `Torznab/TorznabRssParser.cs`, `Newznab/NewznabCapabilitiesProvider.ParseCapabilities` |
| `indexers/torznab.py` | Radarr/Sonarr `Indexers/Torznab/Torznab.cs`, `Newznab/NewznabCapabilitiesProvider.cs` (7-day cache) |
| `indexers/template.py` | Prowlarr `Definitions/Cardigann/CardigannBase.{ApplyGoTemplateText,ApplyFilters}` |
| `indexers/torrentleech.py` | `torrentleech.yml`; Prowlarr Cardigann `CardigannRequestGenerator` (template variables, `GetRequest`, form `DoLogin`, `CheckForError`, `CheckIfLoginIsNeeded`, `DownloadRequest`), `CardigannParser` (JSON rows, `ParseFields`), `Cardigann.ParseCardigannCapabilities`; Prowlarr `IndexerBase.CleanupReleases`, `HttpIndexerBase.Fetch*` gates and `FetchIndexerResponse`, `IndexerSearch/ReleaseSearchService` (criteria from a Torznab query, category filter), `IndexerCapabilities.GetXDocument` (the caps Radarr/Sonarr would see), `TvSearchCriteria.EpisodeSearchString` |
| `indexers/base.py` | Radarr `Indexers/{IndexerBase,HttpIndexerBase}.cs` (`FetchReleases` tiers/paging, failure recording, `TestConnection` messages, `CleanupReleases`), Prowlarr `HttpIndexerBase.Download` |
| `indexers/http.py` | Radarr `NzbDrone.Common/Http/{HttpClient,HttpResponse,HttpAccept}.cs`, `TPL/RateLimitService.cs`, Prowlarr `Http/CloudFlare/CloudFlareDetectionService.cs` |
| `indexers/bencode.py` | Stands in for MonoTorrent `Torrent.Load` (Prowlarr `TorrentIndexerBase.ValidateDownloadData`) |
| `indexers/service.py` | Radarr `IndexerFactory` (enabled/blocked filtering), `ReleaseSearchService.Dispatch`, `HealthCheck/Checks/Indexer{Status,LongTermStatus,Rss,Search,JackettAll}Check.cs` |
| `api/v1/indexers.py` | Radarr `ProviderControllerBase` (test on save unless `forceSave`, unique names), `NewznabCategoryFieldOptionsConverter`, Prowlarr `/api/v1/search` |

### Tests
| Suite | Ported from |
|---|---|
| `tests/indexers/test_status.py` | Radarr `ThingiProviderTests/ProviderStatusServiceFixture`, `IndexerTests/IndexerStatusServiceFixture` |
| `tests/indexers/test_categories.py` | Prowlarr `IndexerTests/IndexerCapabilitiesCategoriesFixture` |
| `tests/indexers/test_parse_util.py` | Prowlarr `ParserTests/ParseUtilFixture`, Radarr `IndexerTests/BasicRssParserFixture` (ParseSize), `XElementExtensionsFixture` |
| `tests/indexers/test_generators.py` | Radarr and Sonarr `NewznabTests/NewznabRequestGeneratorFixture` |
| `tests/indexers/test_torznab.py` | Radarr/Sonarr `TorznabTests/TorznabFixture` (fixture XML copied to `tests/indexers/data`), Radarr `NewznabCapabilitiesProviderFixture` |
| `tests/indexers/test_torrentleech.py` | No upstream fixture (the definition is YAML). A fake TorrentLeech site checks the login form post, URLs, JSON field mapping, flags, errors and downloads against the YAML and engine code. |
| `tests/indexers/test_api.py` | Mastarr API behaviour (secrets, test on save, search, guarded download, health) |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Sonarr `NewznabRequestGeneratorFixture` anime tests (absolute numbering, anime season titles) | Anime search is deferred in the spec. `TODO(ref)` in `generators.py`. |
| Radarr `IndexerTests/NewznabTests/{NewznabFixture,NewznabSettingFixture}` | Usenet/Newznab indexers are out of scope. |
| Radarr `BasicRssParserFixture.should_handle_relative_url` | Plain RSS parser (non-Torznab) isn't used. Relative URLs are covered by the Torznab parser's `ParseUrl`. |
| Radarr `IndexerServiceFixture`, `SeedConfigProviderFixture` | Need the download client (phase 4). |
| Radarr `TorznabFixture` URL validation via `TorznabSettingsValidator` | Validation is the Pydantic model instead; invalid URL/API path/additional parameters are covered in `test_api.py`. |

### Deviations
- **Login cookies.** Cardigann keeps only the cookies set by the login response. Mastarr merges the landing page's cookies with every `Set-Cookie` in the login redirect chain, so a session cookie set on the 302 isn't lost. This only adds cookies.
- **One status record per indexer.** In Radarr -> Prowlarr, Prowlarr records the TorrentLeech failure and Radarr usually sees an empty result. Here there is one indexer, so the failure is recorded once, with Radarr's backoff rules.
- **Rate limit per indexer.** Radarr keys its limiter on host plus indexer id; Mastarr keys on indexer id (and host), as the spec asks for a per-indexer limit. TorrentLeech's floor is the definition's `requestDelay` of 4.1 s; Torznab defaults to Radarr's 2 s.
- **TorrentLeech dates.** Cardigann reads `addedTimestamp` as the Prowlarr host's local time. Mastarr uses the timezone from Settings > General (default `TZ`), so it should match the timezone in your TorrentLeech profile.
- **Sonarr title decoding.** Sonarr HTML-decodes titles read from Prowlarr's feed; Mastarr applies the same decode to TorrentLeech results for TV searches.
- **Categories.** Mastarr keeps movie and TV categories on the same indexer (Radarr and Sonarr each had their own). Torznab's capability test warns about categories the feed doesn't list across both.
- **Interactive search.** "Any" sends a single Torznab query like Prowlarr's search page. "Movie" and "TV" build the full Radarr/Sonarr request chain from the fields you enter. Phase 7 runs the decision engine on every result (see below).
- **Release downloads.** The API doesn't return download or magnet URLs (they can carry passkeys or API keys). `GET /api/v1/release/download?guid=` fetches a release returned by a search in the last 30 minutes (Radarr's ReleaseController cache window).
- **VPN routing.** "Route through the VPN" uses gluetun's HTTP proxy (`HTTPPROXY=on` added to `docker-compose.yml`, address in `VPN_HTTP_PROXY`). Phase 5 moves this into the VPN settings.
- **Health.** The Radarr-style RSS and search checks also fire when there are no indexers at all, as in Radarr.

## Phase 4: qBittorrent, live queue, remote path mappings

### What was ported
| Module | Ported from |
|---|---|
| `core/ospath.py` | Radarr `NzbDrone.Common/Disk/OsPath.cs` |
| `core/provider_status.py` | Radarr `ThingiProvider/Status/{ProviderStatusServiceBase,EscalationBackOff}.cs` (moved out of `indexers/status.py`; now shared) |
| `downloadclients/qbittorrent/proxy.py` | Radarr `Download/Clients/QBittorrent/{QBittorrentProxyV2,QBittorrentProxySelector,QBittorrentTorrent,QBittorrentPreferences,QBittorrentLabel}.cs` |
| `downloadclients/qbittorrent/client.py` | Radarr `Download/Clients/QBittorrent/QBittorrent.cs`, `Download/TorrentClientBase.cs`, `Organizer/FileNameBuilder.CleanFileName` |
| `downloadclients/settings.py` | Radarr `QBittorrentSettings`, `QBittorrentState`, `QBittorrentContentLayout` (+ Sonarr's TV category) |
| `downloadclients/models.py` | Radarr `Download/{DownloadClientItem,DownloadItemStatus,DownloadClientInfo}.cs`, `Clients/TorrentSeedConfiguration.cs` |
| `downloadclients/magnet.py` | MonoTorrent `MagnetLink.Parse(...).InfoHashes.V1OrV2.ToHex()` as used by `TorrentClientBase` |
| `downloadclients/remote_path_mappings.py` | Radarr `RemotePathMappings/RemotePathMappingService.cs` |
| `downloadclients/status.py` | Radarr `Download/DownloadClientStatusService.cs` |
| `downloadclients/service.py` | Radarr `Download/DownloadService.DownloadReport`, `Indexers/SeedConfigProvider`, `TrackedDownloads/DownloadMonitoringService.ProcessClientDownloads`, `HealthCheck/Checks/{DownloadClientCheck,DownloadClientStatusCheck}.cs` |
| `api/v1/downloads.py` | Radarr `/api/v3/downloadclient` (test unless `forceSave`), `/remotepathmapping`, `/queue`, `POST /release` |

### Tests
| Suite | Ported from |
|---|---|
| `tests/downloads/test_ospath.py` | Radarr `NzbDrone.Common.Test/OsPathFixture` (all cases) |
| `tests/downloads/test_remote_path_mappings.py` | Radarr `RemotePathMappingsTests/RemotePathMappingServiceFixture` (Linux `AsOsAgnostic`) |
| `tests/downloads/test_qbittorrent.py` | Radarr `QBittorrentTests/QBittorrentFixture` + `DownloadClientFixtureBase` |
| `tests/downloads/test_magnet.py` | `QBittorrentFixture.Download_should_get_hash_from_magnet_url` and magnet edge cases |
| `tests/downloads/test_proxy.py` | QBittorrentProxyV2 request/auth behaviour against a fake qBittorrent |
| `tests/downloads/test_api.py` | Mastarr API: settings, test on save, grab from search, queue actions, backoff, health, path remapping |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| `QBittorrentFixture.Download_should_set_top_priority`, `..._not_fail_if_top_priority_not_available` | Recent/older priority needs movie and episode air dates. `TODO(ref)` in `client.py`; phases 8 and 9. |
| `QBittorrentFixture` "seed time cache" via `ICacheManager` | Covered by `should_not_fetch_details_twice` with an in-module cache. |
| Radarr `QBittorrentProxyV1` tests | The spec asks for Web API v2 (qBittorrent 4.1+). `TODO(ref)` in `proxy.py`. |
| Radarr `TrackedDownloads/*`, `CompletedDownloadServiceFixture`, `FailedDownloadServiceFixture` | Tracking, import and failed-download handling need movies (phase 8). |

### Deviations
- **Torrent file first.** The spec says to upload the .torrent and use the magnet only when that is all the release has. Radarr's qBittorrent prefers magnets; Mastarr behaves like Radarr's `PreferTorrentFile` path, except a failed .torrent download is reported instead of silently returning nothing (Radarr's catch block only rethrows when a magnet exists).
- **Fetching the .torrent.** Radarr downloads it in `TorrentClientBase`; Mastarr uses the indexer's own download (Prowlarr's `Download`), so TorrentLeech's session cookies are used and redirects to magnets are handled the same way.
- **Two categories.** One client carries Radarr's movie category and Sonarr's TV category; the queue polls both. Post-import categories are stored for phase 8.
- **Grab tag and record.** Each torrent gets a `mastarr-<grab id>` tag and a `grabs` row with the info hash (spec). Queue items are linked to grabs by tag, then by hash.
- **Queue polling.** Radarr refreshes downloads every minute; the spec asks for a few seconds, so a background loop polls at Settings › Download Client › queue refresh interval (default 5 s) and pushes changes over SSE. Like Radarr, a client in backoff isn't polled until its backoff ends.
- **DownloadClientCheck** reads the queue monitor's last result instead of calling qBittorrent again during the health run.
- **Pause and resume** are Mastarr additions (Radarr has none): `torrents/stop|start` from API 2.11 (qBittorrent 5), `pause|resume` before that.
- **Remote path mapping updates** clean the paths the same way Add does (Radarr only cleans on Add).
- **Remove completed** is stored and `CanBeRemoved`/`CanMoveFiles` are computed exactly as Radarr does, but nothing is removed until importing exists (phase 8).
- **VPN banner** on the queue page and grab blocking when VPN protection trips come with phase 5.

## Phase 5: VPN (gluetun, port forwarding, leak protection) and the QBitTools qBittorrent tools

QBitTools isn't in `reference/QBitTools` yet; it was read (read-only, never imported) from the user's
that utility's source and its tests in that utility's source.
gluetun's routes, env names and auth were checked against the gluetun wiki (setup/advanced/control-server.md,
setup/options/control-server.md, setup/advanced/vpn-port-forwarding.md, setup/providers/protonvpn.md) in October 2026 (v3.41).

### What was ported
| Module | Ported from |
|---|---|
| `vpn/gluetun.py` | gluetun wiki: `/v1/vpn/status` (GET/PUT), `/v1/publicip/ip`, `/v1/portforward` (fallback `/v1/openvpn/portforwarded`), `X-API-Key` |
| `vpn/portsync.py` | QBitTools `PortSync.cs` (`PortSyncLogic.Decide`), `QBitWebClient.cs` (`SetListenPortAsync`/`GetListenPortAsync`, `app/setPreferences json={"listen_port":N}`); method B is new (spec) |
| `vpn/protection.py`, `vpn/leaktest.py`, `vpn/monitor.py` | New (QBitTools has no leak protection). Leak test reads qBittorrent `sync/maindata` `server_state.last_external_address_v4/v6` (qBittorrent `src/webui/api/synccontroller.cpp`) |
| `vpn/docker.py` | Docker Engine API `POST /containers/{id}/{start,stop,restart}` through Tecnativa docker-socket-proxy |
| `torrenttools/watchdog.py` | QBitTools `WatchdogCore.cs` |
| `torrenttools/stall.py` | QBitTools `TorrentCleanup.cs` (`TorrentCleanupTracker`); Mastarr adds no seeders (swarm seeds and availability) and stuck (a percentage that doesn't move, at any progress) |
| `torrenttools/rar.py` | QBitTools `RarRelease.cs` |
| `torrenttools/queue_order.py` | QBitTools `TorrentQueue.cs` |
| `torrenttools/leftovers.py` | QBitTools `DownloadJanitor.cs`, `QBitWebClient.GetSaveFoldersAsync` |
| `torrenttools/service.py` | QBitTools `TorrentToolsService.cs` (`CheckRarAsync`, `DeleteRarAsync`, `CheckTorrentsAsync`, `RemoveAsync`, `SortQueueBySizeAsync`, leftovers) |
| `models/history.py`, `history/__init__.py`, `api/v1/history.py` | Radarr `History/History.cs` (`MovieHistory`, `MovieHistoryEventType`), `HistoryService` (grabbed event), `/api/v3/history` paging |
| `notifications/discord.py` | Radarr `Notifications/Discord/{DiscordProxy,DiscordColors,Payloads/*}.cs`, the `OnHealthIssue` embed |
| `downloadclients/qbittorrent/proxy.py` additions | qBittorrent WebUI API: `app/setPreferences`, `sync/maindata`, `torrents/bottomPrio`, `torrents/reannounce`; preference and torrent fields `listen_port`, `max_active_downloads`, `temp_path(_enabled)`, `downloaded`, `time_active`, `priority`, file `size`/`priority` |

### Tests
| Suite | Ported from |
|---|---|
| `tests/torrenttools/test_utility_ports.py` | QBitTools `WatchdogCoreTests` (hang, reset, grace, paused/force, rate limit), `TorrentCleanupTests` (all), `RarReleaseTests` (Inspect, IsArchivePart, FormatBytes), `TorrentQueueTests.Smallest_first...`, `DownloadJanitorTests` (all) |
| `tests/torrenttools/test_service.py` | QBitTools `TorrentQueueTests` sort/ordered/queueing-off cases against the fake qBittorrent; Mastarr integration: RAR deletion, stall flags and removal, keep tag, leftovers API, watchdog |
| `tests/vpn/test_gluetun.py` | gluetun client, Docker proxy client, real IP lookup |
| `tests/vpn/test_portsync.py` | `set_session_port`, method A (verify, retries, crash after push), method B |
| `tests/vpn/test_monitor.py` | The check end to end: protection trip/threshold/enforce/recovery (only what Mastarr paused), restart persistence, port sync A/B/fallback/delay/retry wait, external and none modes, tunnel restart grace |
| `tests/vpn/test_leaktest.py`, `tests/vpn/test_api.py` | Leak test outcomes; VPN/history/settings/Discord routes |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| QBitTools `WatchdogCoreTests.Exit_code_classification`, `Normal_exit_is_left_alone`, `Crash_exit_relaunches_unless_disabled`, `Crash_dialog_recovers` | Windows-only signals (exit codes, crash dialogs, WerFault). In Docker the restart policy handles crashes; Mastarr only sees whether the API answers. |
| QBitTools `QBitMonitorLiveTests`, `LiveReadOnlyTests`, `LifecycleTests` | Windows process control and the tray module (inventory rows 9, 11–13: not applicable). |
| QBitTools `TorrentToolsTests` Proton log and `ResolveBaseUri` cases | Replaced by gluetun's control server and the phase 4 client settings (inventory rows 1, 2, 8). |
| QBitTools `RarReleaseTests.Scope_is_categories_or_video_named_torrents...`, `TorrentCleanupTests` excluded categories | Mastarr only looks at its own categories, so category and video-name scoping don't apply; the "keep" tag part is covered. |
| QBitTools `TorrentQueueTests.Queue_entries_describe_state_and_size` | Display text for QBitTools's page; the queue page shows position and state itself. |
| QBitTools `ArrClientTests`, `SeedAndArrQueueTests` | Mastarr is the *arr: marking failed, import checks and stuck queue items are its own (phases 8–9). |

### Deviations
- **Leak test.** The spec asks for a test through qBittorrent itself. qBittorrent 5 reports the address libtorrent learned from its torrent traffic (trackers, DHT, peers); Mastarr reads it, re-announces when it's empty, and compares it with gluetun's VPN IP and the real IP. A tracker-based test (ipleak.net) has no documented way to read the result back, so it isn't used. qBittorrent 4 can't be tested this way (reported as inconclusive).
- **Docker access** goes through a docker-socket-proxy that allows only start/stop/restart, instead of mounting the socket into Mastarr. Method B and the watchdog therefore can't inspect containers; they rely on qBittorrent's API answering.
- **Delay and debounce are one rule.** A new forwarded port must stay the same for the delay (default 10 s) before it's applied; a port that failed isn't retried on its own for 10 minutes ("Sync now" retries at once).
- **Fallback to method B is sticky**: Mastarr switches the setting to method B, stores the reason (read-only setting) and shows a health warning until method A is chosen again.
- **Uptime** is the time since Mastarr first saw the tunnel up with its current IP; gluetun doesn't report connection time.
- **Planned downtime.** While method B or the watchdog restarts qBittorrent, "qBittorrent unreachable" doesn't count as a leak-protection failure; a tunnel restart the user asks for isn't a failure for 60 s. gluetun's firewall still blocks traffic meanwhile.
- **External mode** monitors only: Mastarr's own public IP (the gateway's), qBittorrent reachability and the leak test; it never pauses torrents.
- **Real IP** is fetched every 10 minutes from a configurable URL (default api.ipify.org) because the check runs every 15 s.
- **Watchdog pause** stays until resumed on System › VPN, like QBitTools; the restart rate limit window is QBitTools's 10 minutes.
- **Leftovers**: category folders without their own save path (`<default>/<category>`) are scanned too, and a save folder inside another is never listed or deleted (QBitTools could list it twice). Deleting is permanent (`TODO(ref)`: QBitTools uses the Recycle Bin; Mastarr's recycling bin comes with media management in phase 8). Save folders with fewer than two levels (`/`, `/data`) are never scanned because they would reach into the library.
- **History** starts here with grabbed, failed (RAR/stall removals) and port changed events; movie/episode links come in phases 8–9.
- **Discord** is a minimal webhook (title, description, colour by severity) for critical alerts; the per-event options are phase 14.

## Phase 6: metadata (TMDB, IMDb ratings, certifications, image cache, add-new search)

### What was ported
| Module | Ported from |
|---|---|
| `metadata/tmdb.py` | Seerr `server/api/themoviedb/index.ts` (endpoints, append_to_response lists, cache TTLs: 5 min default, 12 h details, 7 days certification lists) and `server/api/externalapi.ts` (TTL cache, 20 in flight / 50 per second) |
| `metadata/mapping.py` | Radarr `MetadataSource/SkyHook/SkyHookProxy.MapMovie` (status rules, certification country, TMDB rating), `Movies/{MovieMetadata,MovieStatusType,Ratings}.cs`; Sonarr `Tv/SeriesStatusType.cs`; Seerr `MovieDetails`/`TvDetails` certification pick |
| `metadata/lookup.py` | Radarr `SkyHookProxy.SearchForNewMovie` (links, release parser, imdb:/tmdb: prefixes, trailing ", The"), Sonarr `SkyHookProxy.SearchForNewSeries` (tvdb:), Seerr `server/lib/search.ts` (imdb:/tmdb: providers via /find) |
| `metadata/images.py`, `api/v1/metadata.py` image route | Seerr `server/lib/imageproxy.ts`, `server/routes/imageproxy.ts`, the image-cache-cleanup job |
| `metadata/imdb.py` | New (spec): IMDb's title.ratings.tsv.gz into `imdb_ratings`, joined by imdb_id |
| `models/metadata.py` | Radarr `MovieMetadata` (movie_metadata), the metadata half of Sonarr's `Series` (series_metadata) |
| `api/v1/metadata.py` | Radarr `GET /api/v3/movie/lookup`, `/movie/lookup/tmdb`; Sonarr `GET /api/v3/series/lookup` |

### Tests
| Suite | Ported from |
|---|---|
| `tests/metadata/test_lookup.py` | Radarr `MetadataSource/SkyHook/SkyHookProxySearchFixture` and Sonarr's (all terms, as parsing cases: they call the live servers), plus lookup enrichment and storage against a fake TMDB |
| `tests/metadata/test_tmdb_and_mapping.py` | TMDB auth (v3/v4), cache, 429 retry; Radarr MapMovie status rules; certification and release-date picks |
| `tests/metadata/test_imdb_images_api.py` | Dataset import, image cache (miss/hit, stale revalidate, cleanup, path whitelist), routes |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Radarr `SkyHookProxyFixture`, `SkyHookProxySearchFixture` live assertions (titles returned) | They query Radarr's/Sonarr's metadata servers over the network; the same terms are tested as parsing cases with a fake TMDB. |
| Radarr `MediaCoverServiceFixture` | Library covers come with the movie library (phase 8). |
| Radarr alternative titles / translations fixtures | Not mapped yet (`TODO(ref)` in `mapping.py`). |

### Deviations
- **TMDB directly.** Radarr and Sonarr use their own metadata servers (built on TMDB/TVDB); Mastarr calls TMDB v3 with the user's key (spec). Release dates come straight from `release_dates`: in cinemas = theatrical (types 2, 3), digital = 4, physical = 5, for the certification country, else the earliest anywhere.
- **Series from TMDB, not TVDB.** TVDB ids come from TMDB's external ids; TMDB's status maps onto Sonarr's continuing/ended/upcoming.
- **Thumbnails are TMDB's renditions** (w185/w342/w500/w1280 cached locally) instead of Radarr's local resize; images go through the cache (Seerr's image proxy) and need a signed-in user.
- **Lookup enrichment.** TMDB search results have no IMDb id or certification, so each result's details are fetched (20 at most, 8 at a time) and stored in movie_metadata/series_metadata for a day, which is what makes rating and certification filters possible.
- **Bare IMDb ids** (`tt0113277`) are accepted for movies and series (Sonarr's servers accept them; Radarr's parser doesn't).
- **Stores are serialized.** Concurrent metadata writes go through one lock, each in its own short session: SQLite can't make a session that already read wait for the write lock.
- **IMDb import** stages the rows in a TEMP table, so the main database is locked only for the final copy.
- **Metadata refresh every 12 hours** applies to monitored items, which arrive with the libraries in phases 8 and 9 (the task is registered then).
- **Adding** to the library is phase 8 (movies) and 9 (TV); the Add buttons are disabled until then.

## Phase 7: quality profiles, custom formats (TRaSH import), decision engine

### What was ported
| Module | Ported from |
|---|---|
| `customformats/specifications.py` | Radarr and Sonarr `CustomFormats/Specifications/*.cs`: Release Title, Edition (Radarr), Language, Indexer Flag, Source, Resolution, Quality Modifier (Radarr), Size, Release Group, Year (Radarr), Release Type (Sonarr); `CustomFormatSpecificationBase`, `RegexSpecificationBase`; select options as `Radarr.Http/ClientSchema/SchemaBuilder.GetSelectOptions` builds them |
| `customformats/calculation.py` | `CustomFormats/CustomFormatCalculationService.cs` (matching grouped by condition type, `ParseCustomFormat` for a release, a movie file and a history item), `CustomFormatInput` |
| `customformats/service.py` | Radarr.Api.V3 `CustomFormatController` (validation), `QualityProfileService.Handle(CustomFormatAddedEvent/DeletedEvent)`, the JSON of Radarr's import/export modals |
| `decisions/core.py` | Radarr `DecisionEngine/{DownloadDecision,DownloadRejection,DownloadSpecDecision,Rejection,RejectionType,ReleaseDecisionInformation,SpecificationPriority,UpgradeableRejectReason}.cs`, `Configuration/ProperDownloadTypes.cs`, `NumberExtensions.SizeSuffix` |
| `decisions/profile.py` | `Profiles/Qualities/{QualityProfile,QualityProfileQualityItem,QualityIndex}.cs`, `Profiles/ProfileFormatItem.cs`, `Qualities/QualityModelComparer.cs` |
| `decisions/upgradable.py` | `DecisionEngine/Specifications/UpgradableSpecification.cs` (identical in Sonarr) |
| `decisions/movie/specifications.py` | Radarr `DecisionEngine/Specifications/*.cs`: AcceptableSize, AlreadyImported, BlockedIndexer, Blocklist, CustomFormatAllowedByProfile, HardcodeSubs, Language, MaximumSize, MinimumAge, NotSample, Protocol, QualityAllowedByProfile, Queue, RawDisk, Repack, RequiredIndexerFlags, TorrentSeeding, UpgradeAllowed, UpgradeDisk; `RssSync/{Availability,History,IndexerTag,MonitoredMovie,Proper}`; `Search/MovieSpecification`; `DownloadRejectionReason.cs` |
| `decisions/movie/comparer.py` | `DecisionEngine/{DownloadDecisionComparer,DownloadDecisionPriorizationService}.cs` |
| `decisions/movie/maker.py` | `DecisionEngine/DownloadDecisionMaker.cs` |
| `decisions/service.py` | New: builds the context from the database, evaluates interactive search results, stores evaluations |
| `profiles/validation.py` | Radarr.Api.V3 `Profiles/Quality/{QualityProfileController,QualityItemsValidator,QualityCutoffValidator}.cs` |
| `api/v1/qualities.py` | `QualityProfileController` (CRUD), `QualityProfileSchemaController`, `Profiles/Languages/LanguageController`, `ParseController` (custom formats and score) |
| `api/v1/customformats.py` | `CustomFormatController` (CRUD, `/schema`) plus import/export endpoints for the modals' JSON |
| `settings/sections.py` | The `IndexerConfigController` and `MediaManagementConfigController` values the specifications read; `indexers/settings.py` gains `TorznabSettings.RequiredFlags` |
| Frontend | Radarr `frontend/src/Settings/Profiles/Quality/*` (ensureCutoff, group ids from 1000, Edit Groups), `Settings/CustomFormats/*` (condition editor, import/export), `InteractiveSearch/*` (score column, rejected rows) |

### Tests
| Suite | Ported from |
|---|---|
| `tests/decisions/test_upgradable.py` | `DecisionEngineTests/UpgradeSpecificationFixture` |
| `tests/decisions/test_upgrade_disk_queue.py` | `UpgradeAllowedSpecificationFixture`, `UpgradeDiskSpecificationFixture`, `QueueSpecificationFixture` |
| `tests/decisions/test_history_and_rss.py` | `HistorySpecificationFixture`, `AlreadyImportedSpecificationFixture`, `RepackSpecificationFixture`, `RssSync/{ProperSpecificationFixture,IndexerTagSpecificationFixture}`, `Search/{MovieSpecificationFixture,TorrentSeedingSpecificationFixture}` |
| `tests/decisions/test_release_specifications.py` | `AcceptableSize`, `BlockedIndexer`, `CustomFormatAllowedByProfile`, `Language`, `MaximumSize`, `MinimumAge`, `MonitoredMovie`, `Protocol`, `QualityAllowedByProfile`, `RawDisk` specification fixtures |
| `tests/decisions/test_maker_and_prioritize.py` | `DownloadDecisionMakerFixture`, `PrioritizeDownloadDecisionFixture` |
| `tests/customformats/test_specifications.py` | Radarr and Sonarr `CustomFormats/Specifications/LanguageSpecification/{Single,Multi,Original}LanguageFixture` (identical, run against both ports), plus TRaSH JSON building and matching |
| `tests/customformats/test_api.py`, `tests/test_profiles_api.py`, `tests/indexers/test_search_decisions.py` | New: the controllers' validation rules, TRaSH import/export round trip, profile scores kept in step with formats, interactive search evaluation and storage |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Radarr `FreeSpaceSpecificationFixture` | Needs root folders and disk space checks. Phase 8. |
| Radarr `ReleaseRestrictionsSpecificationFixture` | Release profiles (must/must not contain) aren't in the spec; custom formats cover the same need. |
| Radarr `RetentionSpecificationFixture` | Usenet only. |
| Radarr `RssSync/DelaySpecificationFixture`, `PendingSpecificationFixture` | Delay profiles and pending releases are deferred (spec). |
| Sonarr `DecisionEngineTests/*` | Episode specifications (aired, season packs, full season), Sonarr's comparer (episode count and number) and its upgrade specs. Phase 9. Sonarr's `UpgradableSpecification` is the same code as Radarr's and is covered. |

### Deviations
- **Interactive search without a library.** Releases are judged against a stand-in title that carries the chosen profile (the first profile per media type by default), with the release-level specifications only: blocked indexer, custom format minimum score, hardcoded subs (movies), maximum size, minimum age (Usenet), sample, protocol, quality allowed, raw disk, required flags (movies), minimum seeders and VPN protection. Acceptable size and language also run when the movie's metadata is cached (a TMDB or IMDb id search for a title looked up before). Mapping a release to the searched title (`ParsingService.Map`) and the library checks (file, queue, history) arrive with the library in phase 8. `TODO(ref)` in `decisions/service.py`.
- **TV in phase 7** uses the release-level checks Sonarr shares with Radarr (same rules and messages) and Radarr's comparer without the episode ordering. Required flags use Radarr's flag values; Sonarr's are mapped in phase 9.
- **Custom formats are per media type**, like profiles: Radarr and Sonarr have different condition types and values (sources, release types, languages), and TRaSH publishes separate Radarr and Sonarr JSON.
- **Every evaluation is stored** (spec) in `release_evaluations` with its rejection reasons; housekeeping removes rows older than 30 days.
- **VPN protection** is a Mastarr specification (temporary rejection) next to Radarr's.
- **Profile groups** are edited without drag and drop: Edit groups mode creates a group from a quality, adds and removes qualities, renames and ungroups; up/down buttons reorder. Groups can't contain groups (Radarr's model can't either).
- **Validation.** "All Custom Formats and no extra ones" also rejects unknown or repeated format ids (Radarr's check only looks for missing ones). Radarr's "Minimum Custom Format Score can never be satisfied" throws on a profile without format items; Mastarr treats that as a best score of 0. Profile names are unique per media type.
- **Delete in use.** Deleting a profile used by a movie, series or import list is refused in Radarr; nothing used profiles until phase 8, which adds the movie check.
- **Settings.** Indexer options keep the values the engine reads (maximum size, prefer indexer flags, availability delay, hardcoded subs); minimum age and retention are Usenet only and RSS sync interval comes with RSS sync. Media Management only has propers and repacks so far. Completed download handling stays on (Radarr's default) until importing exists.
- **Rank.** The search table's default "Best" order is the release comparer's (Radarr sorts interactive search by its release weight the same way).
- **Checkbox.** The shared checkbox didn't fill when checked in dark mode (the dark background class won); fixed while building the profile editor.

## Phase 8: movies end to end (library, search, grab, import, rename, wanted, blocklist)

### What was ported
| Module | Ported from |
|---|---|
| `models/movie.py`, `models/blocklist.py`, migration `0008` | Radarr `Movies/{Movie,MovieMetadata}`, `MediaFiles/MovieFile`, `Extras/Subtitles/SubtitleFile`, `RootFolders/RootFolder`, `Blocklisting/Blocklist`, `Movies/AlternativeTitles/AlternativeTitle` (columns trimmed to what Mastarr uses) |
| `organizer/naming.py` | `Organizer/{FileNameBuilder,FileNameBuilderTokenEqualityComparer,NamingConfig}.cs` (title tokens, edition, quality, custom formats, ids, colon replacement, truncation, reserved names, `GetMovieFolder`) |
| `organizer/samples.py` | `Organizer/FileNameSampleService.cs` and `NamingConfigController.GetExamples` |
| `core/paths.py`, `core/disk.py` | `Common/Extensions/PathExtensions.cs` (clean path, parent and relative paths), `Common/Disk/{DiskProviderBase,DiskTransferService}.cs` (hardlink, copy, move, `HardLinkOrCopy`, free space) |
| `commands.py` | `Messaging/Commands/{CommandQueueManager,CommandExecutor}.cs`, reduced to an in-process queue (see deviations) |
| `movies/library.py`, `movies/parsing.py` | `Movies/MovieService.cs` (`FindByTitle` with roman numerals and alternative titles, `FindByImdbId`, `FindByTmdbId`), `Parser/ParsingService.cs` (`Map`, `GetMovie`, `ParseMinimalPathMovieInfo`) |
| `movies/rootfolders.py` | `RootFolders/RootFolderService.cs` (validation, unmapped folders, `GetBestRootFolderPath`) |
| `movies/service.py` | `Movies/{AddMovieService,MovieService,MovieAddedHandler,MoveMovieService}.cs`, Radarr.Api.V3 `Movies/{MovieController,MovieImportController,MovieResource}` |
| `movies/search.py` | `IndexerSearch/{ReleaseSearchService,MovieSearchService}.cs` (search, missing, cutoff unmet), `Download/ProcessDownloadDecisions.cs`, `Indexers/RssSyncService.cs` |
| `movies/blocklist.py` | `Blocklisting/BlocklistService.cs` (`Blocklisted`, torrent hash match, `Handle(DownloadFailedEvent)`) |
| `movies/wanted.py` | `Movies/MovieCutoffService.cs`, Radarr.Api.V3 `Wanted/{MissingController,CutoffController}` |
| `movies/tasks.py` | `Movies/{RefreshMovieService,ShouldRefreshMovie,MovieScannedHandler}.cs`, the command handlers, `HealthCheck/Checks/{RootFolderCheck,ImportMechanismCheck}.cs` |
| `mediafiles/decisions.py` | `MediaFiles/MovieImport/ImportDecisionMaker.cs`, `Aggregation/Aggregators/{AggregateQuality,AggregateLanguage,AggregateReleaseGroup,AggregateEdition}.cs`, `Specifications/{AlreadyImported,FreeSpace,MatchesGrab,NotMultiPart,NotSample,NotUnpacking,Upgrade}Specification.cs` |
| `mediafiles/importer.py` | `MediaFiles/MovieImport/ImportApprovedMovie.cs`, `MediaFiles/{UpgradeMediaFileService,MovieFileMovingService,MediaFileDeletionService}.cs`, `Extras/Subtitles/SubtitleService.cs`, `History/HistoryService.Handle(MovieImportedEvent)` |
| `mediafiles/service.py` | `MediaFiles/{DownloadedMovieImportService,DiskScanService}.cs` (exclusion regexes, folder deletion rules, missing-from-disk cleanup) |
| `mediafiles/rename.py` | `MediaFiles/RenameMovieFileService.cs` (previews, rename with subtitles following) |
| `mediafiles/manual.py` | `MediaFiles/MovieImport/Manual/ManualImportService.cs` |
| `downloadclients/tracking.py` | `Download/TrackedDownloads/{TrackedDownload,TrackedDownloadService,DownloadMonitoringService}.cs`, `Download/{CompletedDownloadService,FailedDownloadService,RedownloadFailedDownloadService,IgnoredDownloadService}.cs` |
| `downloadclients/processing.py` | `Download/{DownloadProcessingService,DownloadEventHub}.cs` (import, fail, remove completed downloads once seeding goals are met) |
| `decisions/movie/maker.py` | `Download/Aggregation/Aggregators/AggregateLanguages.cs` (a TODO in phase 7) |
| `api/v1/movies.py`, `api/v1/library.py` | Radarr.Api.V3 `MovieController`, `MovieImportController`, `MovieFileController`, `RenameMovieController`, `ReleaseController` (movie search), `Wanted/*`, `CommandController`, `RootFolderController`, `BlocklistController`, `ManualImportController`, `FileSystemController`, `NamingConfigController` (examples); `QueueActionController.Remove` (blocklist, skip redownload, ignore); `QualityProfileService.Delete` (in-use check) |
| Frontend | Radarr `frontend/src/Movie/Index` (posters, table, filters, sort), `Movie/Details`, `AddMovie/AddNewMovie` and `AddMovie/ImportMovie` (library import), `InteractiveImport` (manual import), `Wanted/{Missing,CutoffUnmet}`, `Activity/Blocklist`, `Activity/Queue/RemoveQueueItemModal`, `Settings/MediaManagement` (root folders, naming with examples, importing) |

### Tests
| Suite | Ported from |
|---|---|
| `tests/organizer/test_naming.py` | `OrganizerTests/FileNameBuilderTests/*`: `CleanTitleFixture`, `CleanTitleTheFixture`, `TitleTheFixture`, `CollectionTheFixture`, `ColonReplacementFixture`, `EditionTagsFixture`, `IdFixture`, `FileNameBuilderFixture`, `OriginalTitleFixture`, `ReservedDeviceNameFixture`, `TruncatedReleaseGroupFixture`, `TruncatedMovieTitlesFixture`, `CustomFormatsFixture`, `TitleFirstCharacterFixture`; `GetMovieFolderFixture`, `CleanFilenameFixture` |
| `tests/movies/test_library_and_import.py` | `ParserTests/ParsingServiceTests/MapFixture` (title, alternative title, IMDb and TMDB matching), plus imports: hardlink while seeding, subtitles, upgrade and lower-quality rejection, unknown and unsupported files, disk scan |
| `tests/movies/test_api.py` | New, end to end through the API with fake TMDB, a Torznab feed and the fake qBittorrent: add with search, grab, completed download handling (hardlink import), removal once the seeding goal is met, remove-and-blocklist with a new search, errored downloads failing after the stall timeout, RSS sync, manual import, library import, rename, wanted, root folders, the folder browser, health checks, naming examples, the profile in-use check |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Radarr `MediaFiles/MovieImport/Specifications/*Fixture`, `ImportDecisionMakerFixture`, `ImportApprovedMovieFixture`, `DiskScanServiceTests/*`, `DownloadedMovieImportServiceFixture` | Mock-heavy (Moq setups of every service), not ported one by one. The behaviour is covered by the import and API tests above. Worth porting later. |
| Radarr `Download/{CompletedDownloadServiceTests,FailedDownloadServiceTests,TrackedDownloads}/*`, `Blocklisting/BlocklistServiceFixture` | Same: covered end to end by `tests/movies/test_api.py` instead. |
| Radarr `NotSampleSpecificationFixture`, `DetectSampleFixture` | Sample detection by runtime needs media info at decision time; still size-based. |
| Radarr `RootFolderServiceFixture` | Partly covered by `test_root_folder_add_rules` and the API test; the remaining cases mock the disk provider. |
| Radarr `MediaFiles/RecycleBinProviderTests/*` | Recycle bin is deferred. |
| Radarr collections, credits, import lists, `MovieTitleSlugValidatorFixture` | Not in phase 8. |

### Deviations
- **No ffprobe.** Sample detection uses the size limit (under 70 MB, or "sample" in the name). Media info is read with MediaInfo instead (see "Addendum: media info").
- **Failed download handling also covers qBittorrent errors.** Radarr only warns about qBittorrent's `error` and `missingFiles` states. The spec says an error fails the download, so one that lasts the stall timeout (Settings > Download Client > qBittorrent tools) is blocklisted and searched again. Stalled, slow and RAR removals by the QBitTools tools now do the same.
- **Commands** run in an in-process queue (at most 3 at once, identical commands deduplicated) and aren't persisted across restarts; progress goes out as `command.updated` over SSE.
- **Translations** aren't stored; the title, original title and TMDB alternative titles are used for matching and searching.
- **Default release group** for naming is "Mastarr" (Radarr uses "Radarr").
- **Recycle bin** is deferred: deleting files is permanent.
- **Pending releases and delay profiles** are deferred: temporarily rejected releases are tried again by the next search or RSS sync.
- **Extra files** import is on by default for subtitle extensions (Radarr defaults to off and "srt").
- **Import history data** uses snake_case keys (`imported_path`, `dropped_path`, ...) like the rest of Mastarr's history.
- **Queue in decisions.** Radarr's queue is a copy made on each refresh; Mastarr reads the live tracked downloads, so downloads that became imported, failed or ignored since the last refresh are left out the way the next refresh would.
- **Interactive search for a library movie** returns the same shape as `GET /search` (indexer outcomes, profile), so the UI reuses the release table.
- **Library import** looks up each folder name on TMDB from the browser, three at a time.
- **AggregateLanguages** doesn't have the indexers' MULTi language setting yet (`TODO(ref)`).
- **Long copies** run inside a database transaction (hardlinks are instant; copies only happen across volumes).
- **Profile in use.** Deleting a movie profile that a movie uses is refused (`QualityProfile [Any] is in use.`); series and import lists join the check in phases 9 and 11.
- **Command palette** searches library movies and links to Add New with the typed text.

## Phase 9: TV end to end (series, episodes, season packs, search, import, rename, wanted)

### What was ported
| Module | Ported from |
|---|---|
| `models/series.py`, migration `0009` | Sonarr `Tv/{Series,Episode,Season}`, `MediaFiles/EpisodeFile`; series columns on history, blocklist, grabs, subtitles and alternative titles |
| `decisions/tv/models.py`, `context.py` | `Parser/Model/RemoteEpisode`, `Tv/Episode`, `History/EpisodeHistory`; the context adds Sonarr's `IEpisodeService.GetEpisodesByFileId/GetEpisodesBySeason` lookups |
| `decisions/tv/specifications.py` | `DecisionEngine/Specifications/{AcceptableSize,FullSeason,MultiSeason,SplitEpisode,SameEpisodesGrab,UpgradeAllowed,UpgradeDisk,Queue,AlreadyImported,Repack}Specification.cs`, `RssSync/{MonitoredEpisode,History,Proper,DeletedEpisodeFile}Specification.cs`, `Search/{EpisodeRequested,SeasonMatch,SingleEpisodeSearchMatch,Series}Specification.cs`; the release-level checks are the movie classes (same rules and messages) |
| `decisions/tv/comparer.py`, `maker.py` | `DecisionEngine/{DownloadDecisionComparer,DownloadDecisionPriorizationService,DownloadDecisionMaker}.cs`, `Download/Aggregation/Aggregators/AggregateLanguages.cs` |
| `organizer/tv_naming.py`, `organizer/samples.py` | `Organizer/{FileNameBuilder,NamingConfig,FileNameSampleService}.cs` (series, season and episode tokens, the six multi-episode styles, episode title cleanup and truncation, air dates, season and specials folders) |
| `tv/library.py`, `tv/parsing.py` | `Tv/{SeriesService,EpisodeService}.cs` (title, TVDB/TMDB/IMDb and alternative title lookups, `FindEpisodeByTitle`), `Parser/ParsingService.cs` (`GetSeries`, `Map`, `GetEpisodes`, `GetStandardEpisodes`, `GetDailyEpisode`, `ParseSpecialEpisodeTitle`) |
| `tv/service.py` | `Tv/{AddSeriesService,SeriesService,RefreshEpisodeService,EpisodeMonitoredService,EpisodeAddedService,MoveSeriesService}.cs`, `Tv/SeriesStatistics`, Sonarr.Api.V3 `Series/{SeriesController,SeriesResource}`, `Episodes/EpisodeResource` |
| `tv/imports.py`, `tv/files.py`, `tv/manual.py` | `MediaFiles/EpisodeImport/{ImportDecisionMaker,ImportApprovedEpisodes}.cs`, `Aggregation/Aggregators/*`, `Specifications/{FullSeason,MatchesFolder,MatchesGrab,NotSample,SameEpisodes,SplitEpisode,Unverified,Upgrade,AlreadyImported,EpisodeTitle,FreeSpace,NotUnpacking}Specification.cs`, `MediaFiles/{DiskScanService,RenameEpisodeFileService,UpgradeMediaFileService,EpisodeFileMovingService,MediaFileDeletionService}.cs`, `Manual/ManualImportService.cs` |
| `tv/search.py`, `tv/wanted.py`, `tv/tasks.py` | `IndexerSearch/{ReleaseSearchService,EpisodeSearchService,SeasonSearchService,SeriesSearchService}.cs`, `Indexers/RssSyncService.cs`, `Tv/EpisodeCutoffService.cs`, `Wanted/{MissingController,CutoffController}`, `Tv/{RefreshSeriesService,ShouldRefreshSeries,SeriesScannedHandler}.cs` |
| `downloadclients/tracking.py`, `service.py` (TV parts) | `Download/TrackedDownloads/TrackedDownloadService.cs` (episode mapping), `CompletedDownloadService`, `FailedDownloadService`, `RedownloadFailedDownloadService` (season pack fails over to single episodes), per-episode grab history |
| `api/v1/series.py` | Sonarr.Api.V3 `SeriesController`, `SeriesImportController`, `EpisodeController` (monitoring), `EpisodeFileController`, `RenameEpisodeController`, `ReleaseController` (episode and season interactive search), `Wanted/*`, `NamingConfigController` (examples) |
| Frontend | Sonarr `frontend/src/Series/Index` (posters with episode progress, table, filters, sort), `Series/Details` (seasons, episodes, monitoring toggles, season and episode search), `AddSeries/AddNewSeries` and `AddSeries/ImportSeries`, `InteractiveImport` (series and episode pickers), `InteractiveSearch` (episode and season), `Wanted/{Missing,CutoffUnmet}` (TV tabs), `Settings/MediaManagement/Naming` (episode naming with examples), `Calendar` comes in phase 10 |

### Tests
| Suite | Ported from |
|---|---|
| `tests/decisions/test_tv_specifications.py` | `DecisionEngineTests/{PrioritizeDownloadDecision,AcceptableSizeSpecification,FullSeasonSpecification,MultiSeasonSpecification,MonitoredEpisodeSpecification,SameEpisodesSpecification}Fixture` |
| `tests/organizer/test_tv_naming.py` | Selected cases of `OrganizerTests/FileNameBuilderTests/{FileNameBuilderFixture,MultiEpisodeFixture,EpisodeTitleCollapseFixture}` (space titles, the six multi-episode styles, separators and brackets, multi-part title collapse), season and specials folders, the daily format, renaming off; the naming examples. The rest of Sonarr's naming fixtures (truncation, colon replacement, ids, anime) are worth porting later. |
| `tests/tv/test_api.py` | New, end to end through the API with fake TMDB (seasons), a Torznab feed and the fake qBittorrent: add with monitor options, season pack grab and hardlink import, a failed pack falling back to single episodes, library import, rename, wanted, manual import |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Sonarr `ParserTests/*` | Ported in phase 2 with the parser. |
| `AirDateSpecificationFixture`, `ReleaseRestrictionsSpecificationFixture`, the release profile cases of `FullSeasonSpecificationFixture` | Release profiles are deferred. |
| `AnimeVersionUpgradeSpecificationFixture`, anime naming fixtures | Anime numbering is deferred. |
| `RssSync/{Delay,Pending}SpecificationFixture` | Delay profiles and pending releases are deferred (as for movies). |
| `EpisodeImport/*Fixture`, `RefreshEpisodeServiceFixture`, `EpisodeMonitoredServiceFixture` | Mock-heavy; the behaviour is covered end to end by `tests/tv/test_api.py`. Worth porting later. |
| `SceneMappingServiceFixture`, `XemServiceFixture` | Scene numbering (TheXEM) is deferred. |

### Deviations
- **Episodes come from TMDB seasons**, not TVDB. TMDB has air dates without times, so `air_date_utc` is midnight UTC of the air date; "aired" checks are a day coarser than Sonarr's. TVDB ids come from TMDB's external ids for searching indexers.
- **Size limits** stay on Settings > Quality (per media type). Sonarr's newest versions keep them per quality profile but set them for every profile at once from the same page, so the common case behaves the same. `TODO(ref)` in `decisions/tv/specifications.py`.
- **Monitoring on add** is applied after the first disk scan (Sonarr's `SeriesScannedHandler`), so "existing" and "missing" see the files.
- **Wanted › Missing** leaves out specials (season 0), as Sonarr does.
- **Grabs** record one history row per episode, so a season pack shows on each episode's history.
- **Search**: several missing episodes in one season are searched as a season, otherwise episode by episode (Sonarr's `EpisodeSearchService` grouping).
- **Rejection reasons**: Sonarr's are added to the shared enums (download 200+, import 100+) so the shared specifications and the UI handle both media types.
- **Deferred**: release profiles, anime absolute numbering, scene numbering (TheXEM), delay profiles and pending releases, MediaInfo (ffprobe), recycle bin, series credits and episode images.
- **Interactive search** for a season or an episode returns the same shape as `GET /search`, so the UI reuses the release table; grabs carry the series and the release's episodes.

## Phase 10: Calendar and iCal feed

### What was ported
| Module | Ported from |
|---|---|
| `calendar/service.py` | Radarr `Api.V3/Calendar/{CalendarController,CalendarFeedController,CalendarReleaseType}.cs` + `MovieRepository.MoviesBetweenDates`; Sonarr `Api.V3/Calendar/{CalendarController,CalendarFeedController}.cs` + `EpisodeRepository.EpisodesBetweenDates` (UIDs, summaries, statuses, `premieresOnly`, `asAllDay`, tags, release types) |
| `calendar/ical.py` | Stands in for Ical.Net: VCALENDAR/VEVENT output with escaping and 75-octet folding |
| `metadata/tvmaze.py`, migration `0010` | New: episode air times (`airstamp`) from TVmaze, looked up by TVDB then IMDb id; the show id is kept on `series_metadata.tvmaze_id` |
| `api/v1/calendar.py` | `GET /calendar` (events for the UI) and `GET /calendar/mastarr.ics` (the feed, API key in the query string) |
| Frontend | Radarr/Sonarr `frontend/src/Calendar` (month, week and agenda views, `getStatusStyle`, the iCal link modal), built on FullCalendar |

### Tests
| Suite | Ported from |
|---|---|
| `tests/tv/test_calendar.py` | New: episode events at TVmaze air times (and all-day where TVmaze disagrees with TMDB), movie events per release type, the monitored filter, tags, the feed (UIDs, timed and all-day events, premieres only, release types, categories), the API key on the feed, the calendar permission, iCal escaping and folding |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Radarr/Sonarr `CalendarFixture` (integration tests) | They drive a running app; the API tests above cover the same requests. |

### Deviations
- **Air times come from TVmaze**, because TMDB only has air dates. TVmaze's time is used when its date is within a day of TMDB's (the two number some shows differently); otherwise the episode is an all-day event. `MASTARR_TVMAZE=false` turns the lookup off. Sonarr gets the same data through its SkyHook service.
- **"Aired" checks** (Wanted › Missing, missing episode search, the decision engine) use the TVmaze time when there is one, so an episode counts as aired at its air time rather than at midnight UTC.
- **One feed** for movies and TV (`media=movie|tv` narrows it). Its URL is `/api/v1/calendar/mastarr.ics`, and all-day movie events end the next day (RFC 5545), where Radarr writes the same date.
- **Status colours** are computed in the UI from the event, the live queue (downloading, with progress) and the time, like Radarr's and Sonarr's `getStatusStyle`. "On air" is Sonarr's onAir. "Requested but pending" joins with requests in phase 12.
- **Non-admin users** with the View Calendar permission see the calendar, but events only link to the library for admins.
- **Agenda** is a four-week list view starting from the shown date.

## Phase 11: Plex (admin sign-in, server and libraries, availability scans, library updates)

### What was ported
| Module | Ported from |
|---|---|
| `models/media.py`, migration `0011` | Seerr `server/entity/{Media,Season}.ts`, `server/constants/media.ts` (`MediaStatus`), without the 4K and Jellyfin columns |
| `availability.py` | Seerr `server/lib/scanners/baseScanner.ts` (`processMovie`, `processShow`: season statuses, the rollup, `lastSeasonChange`) and the Radarr/Sonarr scanners (`processRadarrMovie`, `processSonarrSeries`), run on Mastarr's own library after imports and disk scans |
| `plex/plextv.py` | Seerr `server/api/plextv.ts` (`getUser`, `getDevices`, `getUsers`, `checkUserAccess`, `pingToken`) and the PIN flow of `src/utils/plex.ts` (`/api/v2/pins?strong=true`, the app.plex.tv URL with the device context, polling) |
| `plex/server.py` | Seerr `server/api/plexapi.ts` (`getStatus`, `getLibraries`, `getLibraryContents`, `getMetadata`, `getChildrenMetadata`, `getRecentlyAdded`); Radarr/Sonarr `Notifications/Plex/Server/PlexServerProxy.cs` (sections with locations, `library/sections/{id}/refresh?path=`) |
| `plex/scanner.py` | Seerr `server/lib/scanners/plex/index.ts` (`run`, `paginateLibrary`, `processItem`, `processPlexMovie`, `processPlexShow`, `getMediaIds` with every GUID form, recently-added bundling, the 10 minute buffer) |
| `plex/service.py` | Seerr `server/routes/settings/index.ts` (`/plex`, `/plex/devices/servers` with the plex.direct handling and connection tests, `/plex/library`, `/plex/sync`), `server/job/schedule.ts` (the Plex jobs and default intervals); Radarr/Sonarr `PlexServerService.UpdateLibrary` / `UpdateSections` (the title folder in matching section locations through the path mapping, else in every section) |
| `library_hooks.py` | Radarr/Sonarr `PlexServer` notification triggers (`OnDownload`, upgrade, `OnRename`) and the spec's "after every import" steps |
| `api/v1/plex.py`, `pages/settings/PlexSettings.tsx` | Seerr `src/components/Settings/SettingsPlex.tsx` (account, server list with connection status, libraries, scan buttons), restyled; path mappings from Radarr/Sonarr's Plex connection |

### Tests
| Suite | Ported from |
|---|---|
| `tests/plex/test_plex.py` | New, with a fake plex.tv and a fake Plex Media Server (`tests/plex/fakes.py`): the PIN link (token encrypted at rest, one client identifier, expired pins), server discovery (owned servers only, plex.direct variants, connection tests), choosing a server and the URL override, the full scan (new and legacy agents, a title without ids, season availability), the recently-added scan (last-scan buffer, episodes bundled per show), Seerr's processMovie/processShow status rules, the partial update with path mapping and Sonarr's fallback, Windows Plex paths, the health check |
| `tests/movies/test_api.py` | Now also checks that an import marks the movie available |
| `tests/plex/test_plex.py` (the `update_targets` cases) | Sonarr `NotificationTests/Plex/PlexServerServiceFixture` (all four cases: every matching section, only the matching one, one update per section, the fallback) |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Seerr `baseScanner.test.ts`, `plex/plex.test.ts` | They test the request decline gate (`declineRequestsOnStatusReset`), which isn't ported (phase 12). |
| Seerr `plextv.test.ts`, Radarr/Sonarr `ImportListTests/Plex/PlexParserFixture` | Watchlist parsing; see phase 12. |

### Deviations
- **The PIN flow runs on the server.** Seerr's browser code creates and polls the PIN and posts the token back; Mastarr's server does the same calls, so the token never passes through the browser. The popup still opens on the click, as in Seerr.
- **Schedules are intervals**: recently added every 5 minutes, the full scan and the token ping daily (Seerr: 03:00 and 05:00 cron times).
- **No 4K, HAMA or AniDB handling**, and specials are left out of season availability (Seerr's `enableSpecialEpisodes` default). `TODO(ref)` in `plex/scanner.py` and `availability.py`.
- **Seerr's availability-sync job** (marking titles removed from Plex as deleted) and the request decline on status reset aren't ported.
- **Availability from the library**: Mastarr is its own Radarr/Sonarr, so imports and disk scans run Seerr's Radarr/Sonarr scanner rules on the title right away instead of on a schedule.
- **Library updates** happen only when Plex is set up and "Update library after import" is on, so imports don't queue commands otherwise. Path mappings are a list (Radarr/Sonarr have one MapFrom/MapTo pair).
- **The URL override** replaces Seerr's ip/port/SSL fields; the chosen connection's URL is kept beside it.

## Phase 12: Requests, Discover, Plex sign-in, watchlists and the request portal

### What was ported
| Module | Ported from |
|---|---|
| `models/request.py`, migration `0012` | Seerr `server/entity/{MediaRequest,SeasonRequest}.ts`, `server/constants/media.ts` (`MediaRequestStatus`); `watchlist_items` / `watchlist_syncs` are new (the spec's once-per-user processing and sync counts) |
| `requests/service.py` | Seerr `MediaRequest.request` (permissions, the quota check, duplicate and already-requested seasons, "all" seasons without specials, auto-approval), `User.getQuota`, `MediaRequestSubscriber` (`updateParentStatus`, `handleRemoveParentUpdate`) and `MediaSubscriber` (`updateChildRequestStatus`, `updateRelatedMediaRequest`) |
| `requests/library.py` | Seerr `MediaRequestSubscriber.sendToRadarr` / `sendToSonarr` (request overrides, else the defaults; an existing title is monitored and searched; failures mark the request failed and notify) |
| `requests/notify.py` | Seerr `MediaRequest.sendNotification` (the MEDIA_PENDING / APPROVED / AUTO_APPROVED / AUTO_REQUESTED / DECLINED / AVAILABLE / FAILED events) |
| `requests/watchlist.py` | Seerr `server/lib/watchlistsync.ts` (users with a token and an auto-request permission, items already requested or available left alone, expected request errors only logged) |
| `plex/watchlist.py` | Seerr `PlexTvAPI.getWatchlist` (discover.provider.plex.tv paging, metadata for the Guids five at a time); Radarr/Sonarr `ImportLists/Rss/Plex/PlexRssImportParser.cs` (category movie/show, imdb/tmdb/tvdb guids) |
| `auth/plex.py`, `api/v1/auth.py` (`/auth/plex`) | Seerr `server/routes/auth.ts` (`POST /auth/plex`: existing user by Plex id or email, the owner or a user with access via `checkUserAccess`, new users with the default permissions when "new Plex sign-in" is on); Seerr `server/routes/user/index.ts` (`/import-from-plex`) for `api/v1/users.py` |
| `metadata/discover.py`, `api/v1/discover.py` | Seerr `server/routes/discover.ts` (trending, popular, upcoming from today by popularity, genre, studio and network discovery), `Media.getRelatedMedia` (each card's status), `server/routes/{movie,tv}.ts` (the title page with recommendations and similar); studio and network ids and logos from Seerr `src/components/Discover/{StudioSlider,NetworkSlider}` |
| `api/v1/requests.py`, `pages/requests/RequestsPage.tsx` | Seerr `server/routes/request.ts` (filters, paging, `/count`, approve/decline/retry/delete with the same permission checks) and `src/components/RequestList`, restyled |
| `pages/discover/*`, `components/titles/TitleCard.tsx` | Seerr `src/components/{Discover,MovieDetails,TvDetails,RequestModal,TitleCard}` (the advanced options only for request managers), restyled |
| `portal.py`, `api/v1/portal.py` | New (spec addendum): portal hostnames, the API allowlist, `frame-ancestors` |

### Tests
| Suite | Ported from |
|---|---|
| `tests/requests/test_requests.py` | New, after Seerr's request rules: pending then approved into the library, then completed by the import; auto-approval; a title already in the library; decline and delete (`handleRemoveParentUpdate`); permissions, quota and content rules; TV season selection and monitoring only the requested seasons; the title page and Discover statuses |
| `tests/requests/test_signin_watchlist_portal.py` | New, with the fake plex.tv: Plex sign-in (owner, shared user, unshared user, "new Plex sign-in" off), importing Plex users, watchlist sync (processed once, reset, Seerr's declined auto-request block), skip reasons and cancel-on-removal, the RSS parser (Radarr/Sonarr `PlexRssImportParser` rules), an RSS feed with another user's rules, the portal hostnames (404s, CSP, forwarded headers, settings applying at once) |
| `tests/plex/test_watchlist.py` | Seerr `server/api/plextv.test.ts` (getWatchlist: no MediaContainer, a failed fetch, metadata concurrency, partial results, auth errors, 404s, empty metadata) |
| `tests/metadata/fake_tmdb.py` | Gained discover, trending and genre lists |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| Seerr `server/entity/MediaRequest.test.ts`, `server/routes/request.test.ts` | They run against a TypeORM database and Seerr's Radarr/Sonarr clients; the same rules are covered by the new API tests above. |
| Seerr `baseScanner.test.ts` (`declineRequestsOnStatusReset`) | The decline-on-reset path isn't ported (see below). |
| Seerr `plextv.test.ts` ETag cache cases (4) | Mastarr doesn't cache watchlists; each item is processed once instead. |
| Radarr/Sonarr `ImportListTests/Plex/PlexParserFixture` | Radarr's Plex watchlist import list reads the Guids from the watchlist response; Mastarr follows Seerr and reads each item's metadata, which `test_watchlist.py` covers. |

### Deviations
- **Plex PIN flows run on the server** for sign-in too, as for the admin link in phase 11; the browser only opens the popup.
- **The whole watchlist** is read (all pages); Seerr reads the first 20 items. A failed or malformed watchlist fetch fails that user's sync instead of reading as empty (Seerr), so cancel-on-removal never fires on a Plex hiccup. Each item is processed once per user until an admin resets it (spec).
- **`source`** (manual, watchlist, rss) replaces Seerr's `isAutoRequest` flag; watchlist and RSS requests are the auto requests.
- **Content rules** (minimum IMDb rating and votes, allowed certifications) apply to watchlist and RSS requests, and to manual ones when the user's rule says so. Seerr has no equivalent.
- **Available titles can't be requested** at all (Seerr allows a 4K request); there is **no 4K** anywhere.
- **Advanced request options** (profile, root folder, availability or series type) are shown only to request managers; Seerr shows them to users with the advanced-request permission.
- **Discover cards** carry the IMDb rating and certification (spec) and can be filtered by them.
- **Seerr's request decline when a title's status resets** and the availability-sync job aren't ported. `TODO(ref)` in `availability.py`.
- **The request portal** (addendum) is new: on a portal hostname only the portal's API exists, the UI hides admin pages and the local sign-in, and the page carries the portal's name, logo and accent colour.
- Notifications are Mastarr's in-app ones plus Discord; Seerr's per-agent and per-user notification settings aren't ported (`TODO(ref)` in `requests/notify.py`).

## Phase 13: the Cardigann engine (Prowlarr's YAML definitions, unchanged)

### What was ported
| Module | Ported from |
|---|---|
| `indexers/cardigann/definition.py` | Prowlarr `Indexers/Definitions/Cardigann/CardigannDefinition.cs` (every YAML class) and `IndexerVersions/IndexerDefinitionUpdateService.cs` (YamlDotNet with camelCase keys and unknown keys ignored, `CleanIndexerDefinition`); repeated `fields` keys kept in order (`KeyValuePairList`) |
| `indexers/cardigann/store.py` | `IndexerDefinitionUpdateService`: the version 12 package from indexers.prowlarr.com unpacked on start and daily, custom definitions, the C# blocklist |
| `indexers/cardigann/template.py` | `CardigannBase.ApplyGoTemplateText` (moved from `indexers/template.py`) and `ApplyFilters` (every filter), `ParseUtil.GetArgumentFromQueryString`, `StringUtil.MakeValidFileName`, .NET's `HttpUtility.UrlEncode` / `WebUtility.HtmlEncode` / `WebEncoders.Base64Url*` |
| `indexers/cardigann/dates.py` | `Parser/DateTimeUtil.cs` (`FromTimeAgo`, `FromUnknown`, `ParseDateTimeGoLang`, the Rfc1123Z pattern), `Parser/DateTimeRoutines.cs` (the fuzzy date parser) and the part of .NET `DateTime.ParseExact` the layouts need (`CheckDefaultDateTime`'s rules for missing parts) |
| `indexers/cardigann/selectors.py` | `CardigannBase.QuerySelector` (`:root`), `JsonParseRowsSelector`, `JsonParseFieldSelector`; Newtonsoft `SelectToken`, `Value<string>()`, `ToString()` and its ISO date handling |
| `indexers/cardigann/settings.py` | `CardigannSettings`, `IndexerResource.MapCardigannField` (field types, select options by key, the info texts), `Cardigann.GetDefinition` (the CAPTCHA field) |
| `indexers/cardigann/indexer.py` | `Cardigann.cs`, `CardigannBase.cs` (`GetBaseTemplateVariables`, `HandleSelector`, `HandleJsonSelector`, `ParseCustomHeaders`, `AddTemplateVariablesFromUri`, the category mappings), `CardigannRequestGenerator.cs` (search requests, the post/form/cookie/get/oneurl logins, `CheckForError`, `CheckIfLoginIsNeeded`, `GetConfigurationForSetup`, image captchas, simpleCaptcha, `DownloadRequest` with before/infohash/selectors, `HandleRequest`, `MatchSelector`), `CardigannParser.cs` (JSON, XML and HTML rows, `after`, `dateheaders`, `ParseFields`, row filters), `IndexerCapabilities.ParseCardigannSearchModes`, `IndexerBase.FilterReleasesByQuery` (andmatch), `MagnetLinkBuilder`, `CookieUtil.CookieHeaderToDictionary`, `HttpIndexerBase.FetchReleases`/`FetchIndexerResponse` (paging with PageSize 1, re-login, cookies for 30 days) |
| `indexers/prowlarr.py` | Shared with TorrentLeech: `ReleaseSearchService` (criteria, dispatch filter), `HttpIndexerBase.Fetch` capability gates, `IndexerBase.CleanupReleases`, the Torznab caps Prowlarr advertises, `new Uri(base, relative)` |
| `api/v1/indexers.py`, `pages/settings/IndexersSettings.tsx` | Prowlarr's add-indexer list (`/indexer/definitions`, searchable), a settings form per definition, `RequestAction("checkCaptcha")` (`/indexer/captcha`) and `IndexerDefinitionUpdateCommand` (`/indexer/definitions/update`) |

### Tests
| Suite | Ported from |
|---|---|
| `tests/indexers/cardigann/test_dates.py` | Prowlarr `ParserTests/DateTimeRoutinesFixture` (all 27 cases), `ParserTests/DateTimeUtilFixture` (`parse_datetime_golang`, all 8; `should_format_date_invariant`), plus FromUnknown's other shapes |
| `tests/indexers/cardigann/test_template.py` | Prowlarr `IndexerTests/CardigannTests/ApplyGoTemplateTextFixture` (all 8 cases); new: logic functions, every filter, the Newtonsoft date quirk, JSON row filters, the CSS dialect |
| `tests/indexers/cardigann/test_definitions.py` | New: every definition in `reference/Indexers/definitions/v11` and `v12` loads unchanged and gets search modes, categories and a settings form (skipped when `reference/` isn't there); YamlDotNet's reading rules; the package update, custom definitions and blocklist |
| `tests/indexers/cardigann/test_engine.py` | New, with three definitions copied unchanged from the reference (`data/`: 1337x for HTML, 0dayfiles-api for a UNIT3D JSON API, showrss for XML) against fake sites, and a custom definition for form, cookie and captcha logins, merged rows, date headers and a passkey link; the API (definition list, schema, secrets encrypted and masked) |

### Skipped tests (and why)
| Fixture | Reason |
|---|---|
| `Prowlarr.Benchmark.Test/ParserTests/DateTimeUtilFixture` | Benchmarks, not behaviour. |

### Deviations
- **Definitions come from the package only.** Prowlarr lists definitions from the server's index and fetches a missing one on demand; Mastarr unpacks the package (version 12, which falls back to 11 for each file) into `<config>/definitions` on start and daily, plus `<config>/definitions/custom`. `TODO(ref)` in `store.py`. TorrentLeech is left out of the list because Mastarr has it built in.
- **HTML and XML.** AngleSharp is replaced by html5lib (same HTML5 tree, implied `<tbody>` included) and soupsieve; AngleSharp's `:contains()` becomes `:-soup-contains()`. XML is read with Python's HTML parser with no void elements, so tag names match case-insensitively (AngleSharp's XML parser is case-sensitive).
- **Settings** are a Pydantic model per definition: a select stores its option's key instead of its index, and passwords plus credential-like text settings (cookie, apikey, passkey, pin, 2FA codes...) are `Secret` (encrypted, masked). Info texts are shown as plain text, not HTML. The standard FlareSolverr text says Mastarr can't solve Cloudflare.
- **No FlareSolverr.** Definitions that need it work only while the site isn't behind a challenge; a challenge is reported as a Cloudflare error.
- **Form logins keep the login page's cookies** with the login response's (Prowlarr keeps only the latter), as for TorrentLeech. `TODO(ref)` in `indexer.py`. The search response's new cookies are saved with the ones sent.
- **The login page (and its captcha) is kept per definition file for 5 minutes**, as Prowlarr's generator cache does, so the captcha the UI shows is the one the next test submits.
- **Release GUIDs** that are the download link (Prowlarr's rule) are replaced by a hash, because the API hands GUIDs out and private trackers put passkeys in download links.
- **Multipart form posts** are only built for login forms that ask for them (Prowlarr also switches to multipart for values over 1 KB).
- Parsing runs in a worker thread so large HTML pages don't hold up the event loop.

## Phase 14: polish (health checks, Discord, backups, mobile, large libraries)

### What was ported
| Module | Ported from |
|---|---|
| `notifications/discord.py` | Radarr `Notifications/Discord/{DiscordProxy,DiscordColors,DiscordSettings}.cs` and `Discord.CreatePayload` (username, avatar, author) |
| `notifications/events.py` | Radarr `Discord.cs` (`OnGrab`, `OnDownload` with "Movie Imported"/"Movie Upgraded", the default grab and import fields, `GetTitle`, `GetLinksString`, `BytesToString`) and Sonarr's (episode titles, TheTVDB links); called from `history.record` for grabs, imports and failed downloads |
| `settings/sections.py` `NotificationSettings` | Radarr `DiscordSettings` (webhook, username, avatar, author) and NotificationDefinition's per-event switches (OnGrab, OnDownload, OnUpgrade), plus the spec's failure, VPN and request switches |
| `mediafiles/importer.py`, `tv/files.py` | The upgrade flag is Radarr's `MovieFileMoveResult.OldFiles` / Sonarr's `EpisodeFileMoveResult.OldFiles`, kept in the import's history data |

### Tests
| Suite | Ported from |
|---|---|
| `tests/movies/test_discord.py` | New: a search grab and its import post Radarr-shaped embeds (title, fields, poster, username, avatar), an upgrade's embed, switched-off events, `BytesToString` |
| `tests/test_api.py::test_large_responses_are_compressed` | New |

### Deviations
- **Health checks** were already in place for everything the spec lists (indexers, download client, VPN, Plex, root folders, disk space, plus TMDB, IMDb and import checks); nothing new was needed.
- **Backups** were already in place (daily, seven kept, `<config>/backups`); a restore UI is deferred by the spec.
- **Discord fields aren't selectable**: every message uses Radarr's default field set. Codecs, languages, subtitles and custom format names aren't shown; failed downloads (a spec event Radarr doesn't have) use the same embed with a Reason field. TV imports and failures are recorded per episode, so one message is sent per download.
- **Large libraries**: the movie and series lists load alternative titles, files and episode counts in a few queries for the whole library (Radarr and Sonarr keep these in memory caches). With 3,000 movies and 300 series of 60 episodes: movies 2.5 s → 0.2 s, series 1.3 s → 0.12 s. Responses over 1 KB are gzipped (event streams and images aren't). A daily availability sync now only updates requests and pushes `media.updated` for titles whose status changed.
- **Mobile**: every page was checked at 375 px; form rows and the task table no longer push the page wider than the screen.

## Final sweep: efficiency and dead code

- **UI bundle**: pages load on first visit (`page()` in `App.tsx`, one Suspense boundary in the shell). The first
  script went from 1,302 KB to 688 KB (mostly React DOM, React Router and TanStack Query); FullCalendar (246 KB) loads
  only on the calendar. Unused `@fullcalendar/interaction` and `@tanstack/react-table` were removed: lists are
  hand-built with TanStack Virtual, so the spec's TanStack Table isn't used.
- **Server dependencies**: `uvicorn[standard]` became uvicorn plus httptools and uvloop (no websockets or file
  watching; the UI uses SSE). PyYAML and html5lib are listed explicitly (Cardigann).
- **Dead code**: 13 unreferenced functions (unused ports such as `simplify_title` and `parse_minimal_path_movie_info`,
  TMDB calls nothing made) and 10 unused module constants (some compiled regexes at import) were removed, plus an
  unused hook and two types in the UI. Ported functions still covered by ported tests were kept.
- **Gaps found and closed**: the qBittorrent post-import category setting now works (Radarr's `MarkItemAsImported`,
  called after a completed import as DownloadEventHub does); the calendar shows pending requests ("requested but
  pending", spec) from the metadata stored with the request (each user their own, request managers everyone's);
  stale "later phase" wording was removed from the UI and docstrings.

## Addendum: Radarr and Sonarr import

### What was ported
| Module | Ported from |
|---|---|
| `arrimport/common.py` | Reads Radarr.Api.V3 / Sonarr.Api.V3 resources: `Tags/TagResource`, `CustomFormats/CustomFormatResource` (fed to the TRaSH import), `Profiles/Quality/QualityProfileResource` (same item tree as Mastarr's), `RootFolders/RootFolderResource`, `PagingResource` (history, blocklist), `System/SystemResource` (app name check) |
| `arrimport/radarr.py` | `Movies/MovieResource` + `MovieFiles/MovieFileResource`, `History/HistoryResource` (`MovieHistoryEventType` mapped to Mastarr's events, data keys to snake_case), `Blocklist/BlocklistResource`, `Config/{NamingConfigResource,MediaManagementConfigResource}`, `Qualities/QualityDefinitionResource` (titles and sizes) |
| `arrimport/sonarr.py` | Sonarr.Api.V3 `Series/SeriesResource` (+ seasons' monitoring), `Episodes/EpisodeResource`, `EpisodeFiles/EpisodeFileResource`, `History/HistoryResource` (`EpisodeHistoryEventType`), `Blocklist/BlocklistResource`, `Config/{NamingConfigResource,MediaManagementConfigResource}` (colon replacement and multi-episode style enums mapped to names), `Qualities/QualityDefinitionResource`; series without a TMDB id are found through TMDB's `/find` by TVDB id |
| `api/v1/arrimport.py`, `pages/settings/ImportPage.tsx` | New: preview, path mappings, run as the `arr_import` command with `arrimport.progress` over SSE |

### Tests
| Suite | Ported from |
|---|---|
| `tests/movies/test_radarr_import.py` | New: a fake Radarr v3 API; preview (statuses, suggested mappings, nothing written), import (movies, files, profiles, formats, tags, history, blocklist, settings, quality definitions), re-run is a no-op, connection errors, path mapping |
| `tests/tv/test_sonarr_import.py` | New: a fake Sonarr v3 API; preview, import (series, season and episode monitoring, files attached to TMDB's episodes, history, blocklist, naming, quality definitions), idempotent re-run |

### Deviations
- Reads the API, not `radarr.db` / `sonarr.db`, so any v3+ works and the schema history doesn't matter. The app must be running.
- The API key lives in memory for the import session only (a token in the command body), so it never appears in `/command`, logs or responses.
- Profiles and custom formats with the same name as Mastarr's are replaced by Radarr's versions; profiles get every Mastarr custom format, scored as in Radarr (0 for formats Radarr doesn't have).
- Files are trusted as Radarr recorded them (quality, languages, group) when they exist at the mapped path; movies whose file isn't found are imported and then rescanned.
- Downloads Radarr grabbed aren't adopted; let its queue finish first.
- Sonarr: episodes come from TMDB, so Sonarr's episode files are attached by season and episode number; a file whose episodes TMDB numbers differently is rescanned instead. Series are added unmonitored-by-option ("skip") and then get Sonarr's exact season and episode monitoring.
- Quality definition sizes beyond Mastarr's slider range are clamped to it.

## Addendum: changing root folders

### What was ported
| Module | Ported from |
|---|---|
| `mediafiles/move.py` | Radarr `Movies/MoveMovieService.cs` (MoveSingleMovie, RevertPath, BulkMoveMovieCommand) and Sonarr's MoveSeriesService, as the `move_titles` command for both media types |
| `core/disk.py` `transfer_folder` | Radarr `NzbDrone.Common/Disk/DiskTransferService.cs` TransferFolder (case-only rename, same-volume rename, file-by-file merge, "large files still exist" guard) and ShouldIgnore |
| `movies/rootfolders.py` `change`, `PUT /api/v1/rootfolder/{id}` | New: point a root folder at another folder; its titles keep their folder below the root and either move there or are only repointed |
| `movies/rootfolders.py` `_validate` | Radarr `RootFolderController` path validators added for add and change: `StartupFolderValidator`, `SystemFolderValidator` (`SystemFolders.GetSystemFolders`) |
| `plex/service.py` `update_library` | Radarr `PlexServer.ProcessQueue` batch: one update takes several title folders and reads the sections once |
| `pages/settings/SettingsPages.tsx` (Change root folder dialog), Root folder picker in the movie and series Edit dialogs | New |

### Tests
| Suite | Ported from |
|---|---|
| `tests/movies/test_move.py` | New: Edit dialog move to another root, failed move reverts the path, path-only change, root folder change with and without moving, validation (system, startup and title folders), TransferFolder (rename, merge across volumes, ignored files, case-only rename) |
| `tests/plex/test_plex.py` | New: moved folders scanned in one Plex update |
| `tests/test_api.py` | New: a settings section saved for the first time from two sessions at once |
| `tests/tv/test_move.py` | New: series moved to another root from Edit, TV root folder change |

### Deviations
- Radarr has no "edit root folder"; Mastarr adds it. Without "move files" only the paths change, for when the folder was moved outside Mastarr.
- Moves run as a background command after the request is saved (Radarr does the same with MoveMovieCommand). Earlier Mastarr moved synchronously inside the request.
- The command ends as failed when any move failed (Radarr logs and completes), so the UI shows it; the failed titles keep their old path.
- Moved folders are sent to Plex for partial scans in one update, as after a rename (Radarr doesn't notify Plex of moves).
- A root folder can't be changed to a folder inside one of its titles (the move would go into itself).
- `MappedNetworkDriveValidator` (Windows services) and `RecycleBinValidator` (no recycle bin yet) aren't ported.
- Settings saves are an upsert, so two tasks saving a section for the first time can't collide; the Plex client id is
  created at startup.
- An edited path's root folder comes from GetBestRootFolderPath unless the chosen root folder holds the path.

## Addendum: Windows desktop app

Not in the spec (which packages Mastarr as a Docker image): the user runs Mastarr on Windows, where Docker can't see
their mapped NAS drive. `desktop/` follows their QBitTools (that utility): .NET WPF, H.NotifyIcon tray
icon, close to tray, single instance over a named pipe, HKCU Run entry with `--autostart`, self-contained uncompressed
single-file publish, `GC.ConserveMemory`, working set trimmed when hidden; install to `%LocalAppData%\Programs`.

### Deviations
- The server is the same FastAPI app, packaged with PyInstaller (`backend/packaging/`) and run hidden by Mastarr.exe at
  below-normal priority; `MASTARR_EXIT_WITH_PARENT` makes it shut down when the app closes its stdin.
- The window shows the web UI in WebView2 and releases it 30 seconds after going to the tray, so an idle Mastarr is the
  tray app plus the server. Links to other sites open in the default browser; the Plex sign-in pop-up stays in-app.
- `APP_SECRET_KEY` is generated per install and kept DPAPI-encrypted (`desktop\environment.dat`), not in a .env.
- VPN network mode starts as External (`MASTARR_DEFAULT_VPN_MODE`): no gluetun; the PC's VPN app protects qBittorrent.

## Addendum: Settings > Schedules

Seerr lets each job's schedule be changed (Settings > Jobs & Cache); Mastarr puts every recurring job's interval on one
page (`mastarr/schedules.py`, `GET/PUT /api/v1/schedules`, `pages/settings/SchedulesPage.tsx`) with a list of sensible
intervals per job and Off where it's safe (not backups, library refresh or health checks).

### Deviations
- RSS sync, the download check and the VPN check keep their settings where Radarr and the spec put them; the page reads
  and writes those, so both places agree. The rest are in `ScheduleSettings`.
- The download check polls at its interval only while something is downloading; otherwise every 2 minutes by default
  (Radarr checks every minute). A grab or a queue action still refreshes at once.
- Gentler defaults: Plex watchlist every 5 minutes (Seerr 3), Plex recently added every 15 (Seerr 5), health checks
  every 15 (was 5), the download check every 10 seconds while downloading (was 5, always), the VPN check every 2 minutes
  with an External VPN on the desktop app. Indexer definitions and library availability run when due, not at every start.
- Watchlist sync: users are chosen with Seerr's hasPermission (the admin has every permission), so the admin's own
  watchlist is synced; before, only users with the auto-request bits set were.

## Addendum: library import matching and unsaved indexer cookies

### Deviations
- Series folder names (`metadata/lookup.py` `_series_folder`): Sonarr sends the folder name to its metadata server,
  which Mastarr doesn't have. An id in Sonarr/Radarr's tag styles (`[imdb-tt…]`, `{tvdb-…}`, `[tmdbid-…]`) is an exact
  match; otherwise the title is searched without tags and the (sometimes repeated) year. An id TMDB doesn't know falls
  back to that title, for movies too (Radarr's parser already finds ids in movie folder names).
- `indexers/status.update_cookies` and `update_rss_sync_status` skip unsaved indexers (id 0), as Prowlarr's
  IndexerStatusService does (`indexerId > 0`); testing a new TorrentLeech indexer stored its login cookies under id 0.

## Addendum: bulk jobs, SQLite's write lock and memory

A 308-series library import showed the write lock held for up to 19 s per series (episodes written, then the NAS
folder scanned in the same transaction), so other saves ("Mark all read", a movie Library Import) waited out the 10 s
busy timeout and failed. Radarr and Sonarr don't hit this because their repositories commit statement by statement.

### Deviations
- Shorter transactions: the series refresh commits the episodes before the disk scan; a scan commits what the cleanup
  removed before deciding about files; importing a download commits each file before copying the next. The busy timeout
  is 30 s, and failed statements never log their parameters (`hide_parameters`).
- Disk scans: the ffprobe lookup is kept for 10 minutes (`shutil.which` walked the PATH for every file), files on disk
  are matched against rows through a set (`paths.path_key`) instead of pair by pair, one stat per file for sizes, and
  one `series.updated` / `movie.updated` per title instead of one per file.
- Refreshes and library imports fetch the next few titles' TMDB (and TVmaze) data while the current one is written
  (`core/aio.prefetch`); TMDB and TVmaze keep their connections alive (`core/httpclient`).
- Bulk commands (refresh, rescan, rename, move, Radarr/Sonarr import) raise the desktop server from below normal to
  normal priority while they run (`core/priority`); the scheduled refresh stays below normal.
- The TMDB response cache keeps raw JSON within 16 MB (Seerr: 2000 parsed entries), and every hit is its own copy.
- Database backups (daily and before an upgrade) leave out `imdb_ratings`, which is downloaded again every day.

## Addendum: Proton VPN port sync and the queue kept smallest first

- External mode on the desktop app reads the Proton VPN app's forwarded port from its client log, as QBitTools does
  (`vpn/proton.py`, from PortSync.cs: the last "Port pair" line, current while under 2 minutes old), and syncs it into
  qBittorrent's listening port with method A (no container to restart, so no method B). System > VPN shows the
  forwarded port feeding qBittorrent's. TODO(ref): QBitTools also checks for a Proton network adapter; the line's age covers it.
- The smallest-first queue order (QBitTools TorrentQueue.SortBySizeAsync) orders every download in qBittorrent's queue, as
  QBitTools does, not only Mastarr's. Mastarr's addition: "Keep downloads smallest first" (on by default) re-checks the order
  after each grab and about once a minute during queue refreshes; it stays quiet when qBittorrent's queueing is off.

## Addendum: downloads on a NAS and seeding goals

- Media Management > "Downloads on a NAS" (`copied_download_handling`): when an import had to copy a download (hardlinks
  don't reach a network share), keep it, remove it right after the import, or remove it once it reaches the seeding
  goals (default). Hardlinked downloads are untouched. Radarr only has "Remove completed", which treats both alike.
- Settings > Download Client > Seeding goals reads and writes qBittorrent's own share limits (ratio, seeding time,
  inactive time), which Radarr's removal already waits for; saving sets the action to "stop" so qBittorrent never
  removes a download before it's imported. The NAS option links there instead of keeping goals of its own.

## Addendum: deleting a quality profile in use

Radarr refuses (QualityProfileInUseException). Mastarr asks for a replacement instead: `DELETE /qualityprofile/{id}?replacement_id=`
switches the movies or series, the requests not yet sent to the library and the Settings > Requests default to it first
(`GET /qualityprofile/{id}/usage` lists them), then deletes the profile. Series now count as in use too (before, a TV
profile in use hit the database's foreign key).

## Addendum: waiting for better releases, and searching again

- Settings > Indexers > Options > Waiting for better releases: Radarr's availability delay (movies, days) plus an
  episode delay (hours after an episode airs, `AiredDelaySpecification`, rejection `EpisodeAiredRecently`). Both hold
  automatic grabs only; searches you start aren't held.
- Settings > Schedules > "Search again for released titles not downloaded yet" (`research_missing`, daily by default):
  an automatic search for monitored movies and episodes without a file that are past those delays and came out within
  Options > "Search again for titles out in the last (days)" (30; 0 = all). Radarr and Sonarr only search missing
  titles when asked.
- Discover > "Available to download now": cards carry `released` (a movie Radarr would call released, a series whose
  first episode aired), from release dates alone.
- Discover > "Domestic only" (remembered in the browser, `mastarr.discover.domestic`): cards carry `domestic`, made in
  the Settings > Metadata country. Stored titles use `origin_countries` (TMDB `origin_country`, else the production
  countries; migration 0013); titles not stored yet use the result's `origin_country`, else its original language
  (`COUNTRY_LANGUAGES`).
- Discover leaves out titles you have (Seerr shows them with an "Available" badge): cards carry `in_library` (in the
  movie or series library, or on Plex, available or partly), and a row keeps loading TMDB pages until it has 20 cards
  (4 pages at most; "See all" 40 more per "Load more", 6 pages at most). Seerr's "Recently added" row is gone from
  Discover for the same reason.

## Addendum: Collections

Radarr has a Collections page; Mastarr's is simpler and leans on TMDB directly (`metadata/collections.py`,
`GET /collections`, `GET /collections/{id}`, sidebar Library > Collections above Wanted).
- Your collections come from `movie_metadata.collection_tmdb_id` straight away; each one's movies (`/collection/{id}`)
  are fetched in the background, 8 at a time, kept 12 hours in memory, and `collections.updated` tells the page. A
  failed fetch is asked again after 5 minutes; the page shows TMDB's error.
- "Missing" counts released movies of the collection that aren't in the library; ones still to come aren't counted,
  but can be ticked and added.
- Popular collections: those of TMDB's 100 most-voted films plus this week's trending ones, most voted first, up to
  30, leaving out collections you've started.
- Adding uses the Add New options (root folder, profile, availability, tags, monitored, search), one `POST /movie` per
  movie.
- TODO(ref): Radarr's collection monitoring (add new movies of a monitored collection automatically) and its per-
  collection defaults aren't ported.

## Addendum: Drive Space and Old and in the Way

Neither has a Radarr/Sonarr counterpart (Radarr only lists root folders' free space).
- File Management > Drive Space (`drivespace.py`, `GET/PUT /drivespace`, `GET /drivespace/drives`, settings section `storage`):
  the drives you choose (Windows drive letters, mapped network drives with their share; elsewhere the real mounts, or
  any path typed in), with total, used and free space and how much of the used space is the library's movie and
  episode files. Drives holding a root folder are suggested. It only reports. A network drive reports its whole
  volume, so other shares on it count as Other.
- (Removed in October 2026: its Replace became the Movies and TV pages' Downgrade, `downgrade.py`, `POST /downgrade`, for
  any titles you select; the list and its Delete went.) File Management > Old and in the Way (`oldintheway.py`): movies
  released before a year whose file is over a size, or seasons that started airing before it whose files add up to
  over it (defaults 2000 and 20 GiB, remembered in the browser; sizes in binary units, as the UI shows them).
  - Delete: the files go (history records `deleted`) and the movie or season is unmonitored, so it isn't downloaded
    again.
  - Replace: the movie or series switches to the chosen profile, the files are deleted, and it's searched again
    (movies_search, or episode_search for the season). The file goes first because a smaller release never counts as
    an upgrade of the one on disk, so until the new copy arrives the title has no file.
  - Both ask Plex to scan the folder (`library_hooks.deleted`).
- File Management > Duplicates (`duplicates.py`, command `find_duplicates`, `GET /duplicates`, `POST /duplicates/scan|resolve`):
  extra copies of library titles: other videos in a movie's folder, videos in a series folder for an episode that
  already has a different file, and videos in root-folder folders that aren't in the library but are named for a title
  that is. Extras folders and suffixes, samples, multi-part files, Plex Versions and files under 50 MiB don't count; a
  file for an episode without one isn't a copy (a disk scan imports it). The scan lists folders 8 at a time (about 90 s
  for 3,200 folders on the owner's NAS) and keeps its result in memory. Resolving keeps one file per group: the
  library's, or a copy, imported (moved) in its place as an upgrade would; the rest, and their subtitles, are deleted,
  and a stray folder left empty goes too. Only paths from the last scan are accepted.

## Addendum: Get, Choose release, and a profile's maximum file size

- Title pages say "Get" (and the dialog "Get <title>") for users whose requests skip approval (Seerr's auto-approve
  rule: admin, Manage Requests, Auto-approve), since nothing is asked of anyone; others still "Request", and the
  Requests page keeps the word for everyone.
- Title pages have "Choose release" for admins: a library title opens its interactive search (`/movies/<id>?tab=search`,
  or the series page with its per-season and per-episode search); any other is added first with the Add New defaults
  and no automatic search, then its search opens.
- Quality profiles have a maximum file size (`quality_profiles.max_file_size`, GiB, migration 0014; for series per
  episode, a season pack by its size per episode). `ProfileMaximumSizeSpecification` (movie and TV) rejects bigger
  releases with `ProfileMaximumSizeExceeded` (215). Radarr only has per-quality sizes (MB per minute) and one global
  maximum; neither can tell a 1080p remux from a 4K by size.
- Default quality profiles are created once per media type, at the first start (settings row `profile_defaults`), not
  whenever a media type has none: deleting every profile never brings Radarr's defaults back.

## Addendum: Server Stats (after Tautulli)

Reference: `reference/Tautulli` (plexpy/pmsconnect.py, activity_pinger.py, activity_processor.py, datafactory.py,
graphs.py, common.py). Manage > Server Stats: Now Playing, Overview, Users, History.
- History comes from Plex itself (`/status/sessions/history/all`, imported newest-first every 15 minutes, settings row
  markers `plex_accounts`, `plex_devices`, `plex_sections` name accounts, devices and libraries): every account and
  every kind of media (movies, episodes, tracks, photos, clips) from the server's first play, where Tautulli only knows
  what it watched happen. Plex's history has no play length, so watch time is the items' lengths (fetched once per
  new play from `/library/metadata`).
- Now Playing ports get_session_each (user, player, platform overrides, LAN/WAN and relay, video and audio decisions,
  the combined transcode decision, Tautulli's stream resolution, hardware transcoding, bandwidth); the source
  resolution comes from the library item. Library images go through `/serverstats/image` (library paths only) so the
  Plex token stays on the server.
- The stream recorder (`record_plex_streams`, every 30 s in Settings > Schedules) keeps what's playing in memory and
  writes `plex_streams` when a stream stops: paused time as set_session_last_paused counts it, movie and episode plays
  under 120 s and skipped tracks aren't logged. The Overview's "How it streamed" reads it.
- Categories: Tautulli's Movies, TV, Music and Live TV, plus Other; charts per day (or month past 90 days), weekday
  and hour in the server's local time; top movies, shows, artists and everything else; users, platforms, libraries.
- TODO(ref): in-progress streams don't survive a restart; no grouping of resumed plays, websocket, notifications,
  newsletters, IP lookups, stream termination, per-library or per-user history switches, or "most concurrent".

## Addendum: the qBittorrent crash monitor (qBittorrent on this Windows PC)

Ported from QBitTools QBitMonitor.cs, WatchdogCore.cs and NativeMethods.cs (that utility, read-only) into
`torrenttools/crashmonitor.py` (the loop), `torrenttools/winproc.py` (ctypes: Toolhelp process list, exit codes through
a kept handle, visible windows, IsHungAppWindow/SendMessageTimeout, TerminateProcess) and
`watchdog.WatchdogCore.observe_process` (QBitTools's Observe: crash exit codes relaunch, a crash dialog or a "Not Responding"
window past the hang limit ends it and relaunches, a normal exit is left alone, grace and MaxRestarts per 10 minutes).
- It runs when qBittorrent's host is this PC (localhost) on Windows, polling every 2 s. The Web API check (VPN loop)
  shares its count and grace, restarts the program instead of a container, and ignores a qBittorrent that isn't
  running (closed on purpose).
- qBittorrent is started at normal priority and detached (the server runs below normal and Windows passes that on),
  so closing or updating Mastarr never touches it; its path is remembered from the running program, else the usual
  install folders (ResolveExe). "Start qBittorrent with Mastarr" is QBitTools's LaunchOnStartup (10 s after start).
- TODO(ref): Windows Error Reporting dialogs are matched by title, not their WMI command line; QBitTools's restart history
  list and its own toast notifications aren't ported (Mastarr's alerts are used).

## Addendum: Recycle Bin

After Radarr's RecycleBinProvider (`reference/Radarr/src/NzbDrone.Core/MediaFiles/RecycleBinProvider.cs`), with one
bin per drive instead of one folder: a hidden `.mastarr-recycle` at the root of the file's drive (else of its root
folder), so recycling is a rename on the same drive, and every deletion is a row in `recycle_bin` (migration 0016) with
where its files were, so File Management > Recycle Bin lists them and puts them back.
- Recycled: files deleted by Duplicates and Old and in the Way (with their subtitles), a file deleted on a movie's or
  episode's page, and a movie or series deleted with its files (its folder). Duplicates' "keep a copy" recycles the
  library's file before importing the copy, and restores it when the import fails.
- Kept `StorageSettings.recycle_days` days (7; 0 deletes for good, as before), then the `recycle_bin_cleanup` task
  (Settings > Schedules, daily) deletes them. Delete now and Empty as Radarr's.
- A restore never overwrites, moves everything back, asks Plex to scan the folder and rescans the title.
- TODO(ref): Radarr also recycles the file an upgrade replaces and judges age by the files' write time; Mastarr deletes
  replaced files (upgrades are routine) and keeps the deletion date in the database. Download-folder leftovers
  (Activity > Queue) aren't recycled.

## Addendum: Copy quality profiles between movies and TV

Radarr and Sonarr each keep their own profiles, and so does Mastarr (`media_type`), so a profile made on the Movies tab
never shows up when getting a series. Each profile card has Copy to TV / Copy to Movies
(`POST /api/v1/qualityprofile/{id}/copy {media_type, name}`, `profiles.copy_profile_values`): a new profile of the other
kind with the same allowed qualities, matched by name (Radarr's Remux-1080p/2160p are Sonarr's Bluray-1080p/2160p
Remux; every other name is shared), the same cutoff and the same upgrade setting, laid out in the target's default order
and groups. Custom format scores, the language and the size limit aren't copied: formats are separate per media type,
Sonarr profiles have no language, and the size limit means a file for movies but an episode for series. A name the
other kind already uses is refused (422).

## Addendum: season packs first

Sonarr searches a season as a season whenever more than one of its episodes is wanted, and its comparer prefers a
season pack only when the quality and custom format score tie. Mastarr (`tv/search.py`) puts packs first:
- An automatic search searches a season as a season ("S01") only once it has finished airing: every episode aired or
  airing within a day, Sonarr's `allEpisodesAiredOrAiringSoon` from `SearchAnimeSeason`. Then it searches one by one
  the wanted episodes (aired, monitored or asked for, no file or below the cutoff) that nothing the season search found
  covers, so indexers whose "S01" search finds only packs (TorrentLeech) still get every episode.
- A season still airing is searched episode by episode. Interactive Search of a season is unchanged (one season search).
- `process_decisions` grabs full-season releases before single episodes, even a better single one; within each kind
  the order is Sonarr's comparer.

## Addendum: the library lists' select mode, poster info and bars

- Select mode on Movies and TV (posters and table), after Radarr's and Sonarr's: click to select, shift-click for a
  range, Select all (what the filter shows), Escape to leave. Bulk Search, Refresh, Edit, Tags and Delete go through
  `PUT/DELETE /api/v1/movie/editor` and `/series/editor` (MovieEditorController / SeriesEditorController: monitored,
  profile, minimum availability or series type, season folders, new seasons, root folder, tags with ApplyTags
  add/remove/replace, delete with files to the Recycle Bin). A new root folder keeps each title's folder unless the
  files move, when the folder is built from the naming settings (`MovieService.UpdateMovie(movies, !MoveFiles)`);
  `rootfolders.paths_in_root` refuses paths another title has. Several series are searched with `episode_search`
  and `series_ids`. One `movie.updated` / `series.updated` event carries every id.
- Poster info (Radarr's poster options): lines under each poster picked per page and remembered on this computer
  (IMDb, TMDB, profile, size, dates, runtime, certification, availability; TV: network, next airing, status, seasons).
- Poster bars: monitored titles green (all on disk), blue (still airing), red (missing), light blue (downloading);
  unmonitored titles and titles without a profile are managed by hand: purple when all on disk, brown when not. A
  round mark bottom right when a file is below its profile's cutoff: an amber arrow, or a red pause once the scheduled
  upgrade search gave up. Series count it with EpisodeCutoffService's quality check (`statistics.cutoff_unmet_count`).

## Addendum: the scheduled upgrade search, and titles without a quality profile

- `mastarr.upgrades` (Mastarr's addition): the `upgrade_search` job (Settings > Schedules, off by default) searches
  monitored movies and episodes below their profile's cutoff, `IndexerOptions.upgrade_batch` movies and seasons a run,
  those searched longest ago first. A search that grabs nothing counts against the movie or episode (table
  `upgrade_searches`, migration 0017); after `upgrade_search_limit` (3; 0 never) it's left alone and the admins get
  one alert per run linking to Wanted > Cutoff Unmet, where "Look again" starts the count over. The count belongs to
  the file and the profile's cutoff at the time, so a new file or a changed profile starts again.
- Wanted > Cutoff Unmet for TV now uses Sonarr's EpisodeCutoffService check (quality alone, like Radarr's movies):
  the full check with custom formats parsed every file name and took 7 s on a 20,000-episode library.
- `quality_profile_id` is nullable (migration 0017): Library Import, Edit and bulk edit can leave a title without a
  profile ("None: manage by hand"). `no_profile(media_type)` stands in when you search for it or import a file
  yourself (every quality, upgrades on); MonitoredMovieSpecification / MonitoredEpisodeSpecification reject automatic
  grabs (RSS, scheduled and missing searches) with `NoQualityProfile`, and the missing searches leave such titles out.
- Migrations run with SQLite's foreign keys off (`migrations/env.py`): 0017 rebuilds `movies` and `series`, and with
  them on, dropping the old `series` table cascaded to every episode. Afterwards `foreign_key_check` must find nothing
  the migration broke.

## Addendum: Discover's Blockbusters row and toned logos

- Blockbusters (Mastarr's addition), above Trending: TMDB discover for theatrical releases (`with_release_type=2|3`) in
  the metadata region from the last `IN_CINEMAS_DAYS` (45, like TMDB's now playing) with great reviews
  (`vote_average.gte` 7 from at least 50 votes), most popular first, leaving out titles already out on digital or disc
  (Radarr's released status). They aren't out to download yet, so the page folds the row away while "Available to
  download now" is on.
- Studio and network tiles show logos as one-colour silhouettes; logos with letters cut out of a box (Marvel Studios,
  Cinemax: `discover.TONED_LOGOS`) keep their tones instead (grayscale at 3x contrast), or the letters fill in.

## Addendum: monitored collections

- `mastarr.movies.collections` ports Radarr's collection monitoring: Movies/Collections/MovieCollection.cs (the row,
  `movie_collections`, migration 0018), RefreshCollectionService.SyncCollectionMovies (a monitored collection adds its
  movies that are in cinemas or released, not in the library and not excluded, monitored, with the collection's quality
  profile, root folder, minimum availability, tags and search on add), the daily RefreshCollectionsCommand (Settings >
  Schedules, `refresh_collections`) and MovieCollectionRootFolderCheck. `PUT /api/v1/collections/{tmdb id}` is
  CollectionController.UpdateCollection; monitoring syncs that collection straight away.
- Deviations: Radarr keeps a row for every collection in the library; Mastarr only for collections you set up (the page
  still lists collections from the movies' metadata). Instead of import list exclusions, a movie deleted from a monitored
  collection, or a released one you untick when monitoring it, goes on the collection's `excluded` list; adding it by
  hand takes it off. The scheduled run alerts the admins with what it added; failures alert on any run. QualityProfile
  deletion counts collections as uses, as Radarr's QualityProfileService.Delete does, and switches them with the rest.
- TODO(ref): Radarr's "Movie and Collection" monitor option on Add Movie, and the collection editor (bulk changes).

## Addendum: extras (Settings > Extras)

Mastarr's own additions, with no reference to port: Discover's Blockbusters marquee (bulbs all the way round, the row's
name and subtitle on the letterboard, as many whole posters as fit on a backlit board, League Gothic letters), occasions (`mastarr/occasions.py`: Halloween week and Friday
the 13th bill well-reviewed horror, May the 4th and Back to the Future Day bill their TMDB collections, December snows
over the top bar, national holidays follow the metadata country), On this day (library movies first in cinemas on
today's date), Oscars week's Best Picture row (Wikidata's ceremonies and nominations, TMDB `/find` by IMDb id; the
nominations Wikidata has can be incomplete), Server Stats > Wrapped and Insights, the Users page's superlatives, "Are you
still watching?" on Now Playing, rewatches on a series page, Ship of Theseus (a
movie's upgrades: imports marked as upgrades, or download imports after the first), Waiting for Godot on Wanted >
Missing, request karma (Settings > Requests: extra requests by the share of on-Plex requests the person has watched),
the DVD screensaver, Great Scott! on a 1.21 GB grab, and a few lines of copy. Plays find library titles by Plex rating
key or title, shows by title; plays carry no play length, so watch time is the items' lengths, as in Server Stats.

## Addendum: Watch Now and Watch on Plex

Mastarr's own additions. Library > Watch Now (`mastarr.watchnow`) picks from library movies with files: shelves, the
Movie Match profile (moods as TMDB genres, time, company as certifications, eras, seen or not, rating), Roulette and
Six Degrees (I'm Feeling Lucky, Comfort Picks and the Shelf of Shame were removed in October 2026). What you've seen is Plex's watch history for your Plex account. Watch on Plex opens
a title Plex has on Plex Web (`https://app.plex.tv/desktop/#!/server/{machine id}/details?key=/library/metadata/{key}`);
Plex has no documented link that starts playback, so Play is a click away there.

## Addendum: Similar, and library titles open their library page

Mastarr's own additions. Seerr's title page shows TMDB's Recommendations and Similar rows; Mastarr shows one Similar
row (on title pages, library pages and the Add New sheet) and leaves recommendations to Discover. TMDB's similar list
matches on genres and keywords alone and often has nothing to do with the title, so `metadata.similar` scores each
candidate itself: TMDB recommending one for the other (either way, weighted by rank), shared keywords weighted by how
rare they are in the library, and shared genres scaling the rest; the same collection scores 1. Candidates are the
library's titles plus TMDB's recommendations, similar titles and the rest of a movie's collection (lookups now append
keywords so these have them). The row is the very similar ones you don't have (0.5 and up, with a Get/Request button),
then yours, then the rest above 0.1. An admin never sees the title page of a library title: cards carry `library_id`
and link to the library page, and the title page redirects. Library pages show the title page's facts, cast and
requests above their tabs.

## Addendum: media info

Ported from Radarr `MediaFiles/MediaInfo/{MediaInfoModel,HdrFormat,MediaInfoFormatter,VideoFileInfoReader,
UpdateMediaInfoService}.cs`, the media info tokens of `Organizer/FileNameBuilder.cs` (`AddMediaInfoTokens`,
`GetLanguagesToken`; Sonarr's are the same) and `MediaInfoResource`. Radarr reads files with ffprobe; Mastarr uses
MediaInfo (pymediainfo, whose wheels bundle the library for Windows, Linux and macOS) and maps its names onto ffprobe's
in `mediainfo.parse` (format names, x264/x265 from the writing library, Atmos from E-AC-3's JOC and TrueHD's 16-ch,
DTS profiles from the additional features, colour primaries and transfer, Dolby Vision's compatibility as ffprobe's
signal id), so the model and the formatter stay Radarr's. Checked against the user's files, whose names Radarr built
from ffprobe: the same codec, channel and HDR names. Deviations: when MediaInfo gives no channel positions, the layout is
ffprobe's default for the count (6 is 5.1); languages map to two letters through a full ISO 639 table
(`core/languages.py`) where Radarr asks .NET's CultureInfo. Ported tests: FormatAudioCodecFixture,
FormatVideoCodecFixture, FormatVideoDynamicRange(Type)Fixture and FileNameBuilderFixture's MediaInfo cases
(`tests/test_mediainfo.py`). Imports read the file as Radarr's AggregationService does; the library's other files are
read by a background job (`read_media_info`, Settings > Schedules), a few minutes a run, and a failed read is marked so
it isn't retried until the file changes. TODO(ref): AugmentQualityFromMediaInfo and runtime-based sample detection.

## Addendum: poster cards, preferences, the image cache and Coming to your library

Mastarr's own. Every poster card has a tray under the poster with its marks (media type, in your library, below the
cutoff) and a line with the year, content rating and IMDb rating. The Movies and TV grids add runtime, file quality,
profile and the file details (resolution, codecs, HDR, audio, languages, subtitles, bitrate, release group, custom
format score) as options, off by default, and offer three poster sizes; the choices are kept with the user
(`users.preferences`). The image cache keeps TMDB images longer than Seerr (30 days before a check, 180 days after
expiry before deletion, a year in the browser since TMDB paths never change) and fetches the library's posters ahead of
time. Discover's "Coming to your library" row lists monitored titles not on disk by the day Radarr's IsAvailable starts
the searches (movies) or their next monitored episode (series), with the download's progress for admins.

## Addendum: Discord removed, and the time zone

At the owner's request Mastarr no longer posts to Discord: Settings > Notifications, the webhook client and the
history embeds are gone, and alerts reach admins in the app (the top bar's bell) only. Settings > General's time zone is
a dropdown of IANA zones (city, abbreviation, UTC offset); a stored abbreviation such as CDT becomes its zone, and a
value no zone matches becomes this computer's, so a bad value can never reset the rest of the section.

## Addendum: people and studios

Mastarr's own, after Radarr's TMDb Person and TMDb Company import lists and Seerr's person page. A person's page is
TMDB's combined credits merged per title (every part they had in it); a studio's is TMDB's discover by company.
Monitoring one adds their titles like a monitored collection: the chosen departments (Radarr's list has cast, directing,
producing, sound and writing; Mastarr offers every TMDB department), movies once in cinemas and series once aired,
filtered by year and TMDB rating, without appearances as themselves, uncredited parts, archive footage or series an
actor was in for fewer than four episodes unless asked. A preview says what it adds before you save. Titles monitoring
added that you delete are excluded (Radarr's import list exclusions); adding one yourself lifts that. The daily
`refresh_people` sync (Settings > Schedules) adds new ones. People are searched by name or IMDb id in the top bar and on
Library > People; cast and crew on title and library pages link to their pages.

## Addendum: subtitles

Mastarr's own, after Bazarr. Ported from Bazarr's custom_libs: the providers opensubtitlescom.py (login for a token,
search by IMDb id and the OpenSubtitles hash with sorted parameters, download through a link), subdl.py (search by
IMDb id, zip downloads), gestdown.py (Addic7ed by TVDB id, then season, episode and language) and yifysubtitles.py
(movie page by IMDb id, zip downloads); subliminal_patch/score.py's DEFAULT_SCORES and ComputeScore (a hash match
alone, ids standing for title, year, season and episode, hearing-impaired preference +1) and subliminal's
hash_opensubtitles. Bazarr's minimum scores (70% movies, 90% episodes) are its defaults; a percentage is of the hash
score. Deviations: release details come from a few regexes instead of guessit; Podnapisi was left out (Bazarr dropped
it); a file found wanting waits 1, 2, 4... up to 30 days before the scheduled search tries it again; one language
profile for the whole library (Settings > Subtitles) instead of Bazarr's profiles per title; subtitles are saved as
UTF-8 with Windows line endings. TODO(ref): forced-only languages, subtitle syncing, upgrades, embedded-track
extraction and more providers.


## Addendum: one Docker image, Transmission and Deluge, NAS shares (October 2026)

Mastarr became a single container for Windows, macOS and Linux; the Windows desktop app and its packaging went away.

| Mastarr | Ported from |
| --- | --- |
| `downloadclients/base.py` | Radarr `Download/TorrentClientBase.cs` (grabbing, moved out of the qBittorrent client) and `DownloadClientBase.cs` |
| `downloadclients/transmission/` | Radarr `Download/Clients/Transmission/{TransmissionBase,Transmission,TransmissionProxy,TransmissionSettings,TransmissionTorrent,TransmissionConfig,TransmissionTorrentStatus}.cs` |
| `downloadclients/deluge/` | Radarr `Download/Clients/Deluge/{Deluge,DelugeProxy,DelugeSettings,DelugeTorrent,DelugeLabel,DelugeError}.cs`, `NzbDrone.Common/Http/JsonRpcRequestBuilder.cs` |
| `tests/downloads/test_transmission.py` | Radarr `TransmissionFixture.cs`: status cases (queued, downloading, completed), seed ratio and idle limits, version parsing, negative ETAs |
| `tests/downloads/test_deluge.py` | Radarr `DelugeFixture.cs`: status cases, share ratio removal, items without a hash, output folders |

Deviations:
- One client, two categories: Transmission's category is a label (Transmission 4) or a subfolder, per media type; Deluge's
  is a label per media type. Neither set: every torrent is shown, as in Radarr.
- A stopped, unfinished Transmission torrent is Paused (Radarr: Downloading). Every client reports `state` in
  qBittorrent's words so the queue page and the stall tracker work for all three.
- When no Deluge daemon is on 127.0.0.1, Mastarr connects to the only one there is (Radarr gives up).
- ETAs over a year are shown as unknown (Radarr reads huge values as milliseconds).
- TODO(ref): Radarr's recent/older priority (move to the top of the queue) for Transmission and Deluge.
- The RAR guard, queue order, leftovers, seeding goals and the leak test need qBittorrent's API; they're off for the
  other clients.

Removed (they can't work inside one container, or the user dropped them):
- VPN management (phase 5): gluetun, leak protection, the leak test, Proton port sync, System › VPN, Settings › VPN.
  Migration 0022 drops `vpn_paused_torrents` and the settings row. Old `port_changed` history rows still show.
- QBitTools's watchdog and the Windows crash monitor (they restarted qBittorrent). What's left: an alert when the download
  client hasn't answered for 2 minutes, and when it's back (`downloadclients.service._alert_unanswered`).
- The desktop app's process priority switch (`core/priority.py`) and `MASTARR_EXIT_WITH_PARENT`.
- `VPN_HTTP_PROXY` is now `INDEXER_PROXY` (a plain HTTP proxy for indexers set to "Use the proxy").

Added:
- Settings › NAS (`nas.py`, migration 0023): SMB or NFS shares mounted by Mastarr at `/nas/<letter>` through sudo and
  `docker/mastarr-mount`, tested for reading, writing and hardlinks, reconnected by the `check_nas` task.
- Paths shown as drive letters (`pathview.py`): `/nas/M/...` is `M:\...` in every response, live update and typed path.
- `python -m mastarr.relocate OLD NEW` rewrites stored paths after a move (Windows `M:\` into `/nas/M`), with
  `--client-host` and `--nas` for moving into Docker.
- Edge and Chrome can install the UI as an app (`manifest.json`): its own window, so the Back/Forward buttons stay.

## Mastarr's own additions (October 2026)

Not ports: offline drive protection (`offline.py`, built on Radarr's disk scan failsafe), bad release detection
(`mediafiles/inspection.py`; Radarr's executable and dangerous-file checks extended to every download, archives read
by `mediafiles/archives.py` from the RAR 4/5, ZIP and 7-Zip header formats), backups and restore (`backups.py`, after
Radarr's System › Backup), the update check (`updates.py`), Trakt and Letterboxd lists (`requests/lists.py`, through
Seerr's watchlist pipeline), achievements (`achievements.py`) and Explore (`explore.py`).

Library › Posters (`posters/`, migration 0026) is after Posterizarr (not in `./reference`; rewritten from how it
behaves, in Python with Pillow instead of PowerShell and ImageMagick): its search order (sources, then languages with
textless first, a fallback flag for anything past the first source), its default sizes and text boxes, the text fitted
between a smallest and largest size, new lines at symbols, the skip label, the Kometa asset folder layout, uploads to
Plex, and its backup, restore and poster reset modes. Its testing mode is the Style tab's live preview; Tautulli and
arr triggers are `library_hooks.imported`. TODO(ref): TheTVDB artwork for movies (Mastarr has no TheTVDB movie ids),
and per-library overlay files.

Posters, later: Put Plex's Own Back follows Posterizarr's PosterReset, but skips upload:// choices (Posterizarr takes
the first poster, which can be an upload) and covers backgrounds and collections too; reset images are marked
`plex_own` (migration 0027) so runs leave them. Import a Folder is Posterizarr's ManualAssetPath / UploadExistingAssets
for one folder at a time, reading Kometa's and Posterizarr's names and ThePosterDB's set names.

## Jellyfin (October 2026)

Ported from Seerr (`reference/Seerr/server`): `api/jellyfin.ts` (`jellyfin/client.py`: the MediaBrowser header,
login with and without X-Forwarded-For, server info, users, libraries and mapLibraries, contents, recently added,
items, seasons, episodes, createApiToken), `lib/scanners/jellyfin/index.ts` (`jellyfin/scanner.py`, on top of
`availability` like the Plex scanner) and `routes/auth.ts` POST /auth/jellyfin (`auth/jellyfin.py`, for a server
that's already connected). Deviations: connecting is Settings › Jellyfin (an admin's login makes the API key and links
the admin's Jellyfin account; an API key works too) instead of Seerr's first sign-in; Plex and Jellyfin can both be
in use (Settings › General, asked at setup). Mastarr's additions: library refreshes after imports
(`/Library/Media/Updated`, what Radarr and Sonarr's Emby/Jellyfin connection sends) with path mappings, Watch on
Jellyfin, paged library contents. TODO(ref): Quick Connect, Emby, AniDB and 4K detection; Server Stats, watchlists
and posters stay Plex-only.

## Season searches ask for TV itself (October 2026)

Mastarr's deviation from Sonarr's `NewznabRequestGenerator.GetSearchRequests(SeasonSearchCriteria)`: the season request's
categories are the indexer's TV categories plus 5000 (`generators._with_parent_tv`). Prowlarr's category mapping expands
a parent to its children but never a child to its parent, so with the usual TV/SD + TV/HD categories a tracker's
season-pack category mapped to plain TV (TorrentLeech's TV Boxsets, 27) was never searched, and seasons were grabbed
episode by episode. Episode and daily searches are unchanged.

## After Mediarium: lists, client panel, Kodi metadata, Radarr/Sonarr API, IRC, languages (October 2026)

Features the owner picked from a comparison with Mediarium; no reference app holds most of them, so they're Mastarr's own:

- Sort titles: `sort_title` is the parser's `normalize_title` (Radarr's `Parser.NormalizeTitle`), so leading articles drop out.
- Raising a title's profile searches at once (`upgrades.after_profile_change`); a finished series with every aired
  episode on disk is unmonitored (`tv.service.unmonitor_if_finished`, Media Management `unmonitor_finished_series`).
- Queue: move to top (qBittorrent `topPrio`, Transmission `queue-move-top`, Deluge `queue_top`; pinned hashes stay first
  when the smallest-first order runs), bulk pause/resume/top, the client panel and the speed schedule (alternative speed
  limits: qBittorrent's `speedLimitsMode`, Transmission's `alt-speed-enabled`; Deluge has none).
- Unwanted versions: `UnwantedVersionSpecification` (upscaled, 3D) for both media types, and Sonarr gets Radarr's
  hardcoded subs check. TODO(ref): neither Radarr nor Sonarr rejects upscales or 3D; the patterns are Mastarr's.
- Lists: TMDB v4 list pages, MDBList's public JSON, Simkl's PIN sign-in and `/sync/all-items`. IMDb answers apps with
  a WAF challenge (list pages) or 403 (GraphQL), so its lists come in only as the CSV export, never scraped.
- Kodi metadata: Radarr's/Sonarr's `XbmcMetadata` file names and the common .nfo elements. TODO(ref): no episode
  thumbnails, actors' images or `movieset` sets.
- `/radarr/api/v3` and `/sonarr/api/v3`: the subset apps read and the add/edit calls, shaped like Radarr's
  `MovieResource` and Sonarr's `SeriesResource`/`EpisodeResource`. TODO(ref): no releases, history, manual import,
  custom formats or notifications endpoints.
- IRC announces: TorrentLeech's announce format as autobrr's definition reads it; the invite command is configurable
  because it isn't verified against the live channel yet.
- UI languages: a DOM translator over an English dictionary instead of rewriting every string through `t()`, so
  untouched pages translate too; text built from English words at runtime stays partly English. The User Guide and
  server-made text (alerts, achievements, health) stay English.

## Friends' watchlists (October 2026)

Seerr only syncs the watchlists of users who signed in (it needs their token). Mastarr also reads the watchlists of
people the server is shared with who never sign in, as Pulsarr does: community.plex.tv's GraphQL API with the owner's
token (`allFriendsV2`, then `userV2(user: {id}).watchlist`, 100 a page with 5-15 s between pages), each entry's ids
from discover.provider.plex.tv, then Seerr's watchlist pipeline under the user's own `user:<id>` owner. Followed users
are imported like Seerr's Import Plex Users. TODO(ref): Pulsarr's RSS-driven instant sync and its rate limiter
(Mastarr reads on a 20-minute schedule instead); a private watchlist reads as empty, as in Pulsarr.
