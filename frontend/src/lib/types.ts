export interface User {
  id: number;
  name: string;
  username: string | null;
  display_name: string | null;
  email: string | null;
  avatar: string | null;
  user_type: "local" | "plex";
  plex_username: string | null;
  plex_linked: boolean;
  jellyfin_username: string | null;
  permissions: number;
  is_admin: boolean;
  movie_quota_limit: number | null;
  movie_quota_days: number | null;
  tv_quota_limit: number | null;
  tv_quota_days: number | null;
  min_imdb_rating: number | null;
  min_imdb_votes: number | null;
  allowed_certifications: string[] | null;
  content_rules_apply_manual: boolean;
  created_at: string;
}

/** Which media servers Mastarr works with (Settings > General). */
export interface MediaServers {
  plex: boolean;
  jellyfin: boolean;
}

export interface AuthStatus {
  setup_required: boolean;
  authenticated: boolean;
  user: User | null;
  via_api_key: boolean;
  servers: MediaServers;
  /** Settings > General: the app's language. */
  language: string;
}

export interface PermissionInfo {
  value: number;
  key: string;
  label: string;
  description: string;
}

export interface Tag {
  id: number;
  label: string;
}

export interface HealthItem {
  source: string;
  type: "ok" | "notice" | "warning" | "error";
  message: string;
  link: string | null;
}

export interface TaskInfo {
  name: string;
  title: string;
  interval_seconds: number | null;
  running: boolean;
  last_execution: string | null;
  last_duration_ms: number | null;
  last_status: "success" | "failed" | null;
  last_error: string | null;
  next_run: string | null;
}

export interface SystemStatus {
  app_name: string;
  version: string;
  python_version: string;
  os: string;
  is_docker: boolean;
  is_desktop: boolean;
  started_at: string;
  config_dir: string;
  database: string;
  realtime_clients: number;
}

export interface LogEntry {
  time: string;
  level: string;
  logger: string;
  message: string;
}

export interface AppNotification {
  id: number;
  kind: string;
  title: string;
  body: string | null;
  link: string | null;
  created_at: string;
  read_at: string | null;
}

export interface JsonSchemaProperty {
  type?: string;
  title?: string;
  description?: string;
  default?: unknown;
  enum?: string[];
  enum_labels?: Record<string, string>;
  /** A field drawn with its own control instead of a text box ("timezone"). */
  widget?: string;
  secret?: boolean;
  readonly?: boolean;
  /** A sub-option: shown under this switch, indented, and only changeable while it's on. */
  parent?: string;
  /** With it: the parent's value that turns this one on (a choice rather than a switch). */
  parent_value?: string;
  /** An info icon beside the label shows the description (settings that need explaining). */
  explain?: boolean;
  minLength?: number;
  maxLength?: number;
  minimum?: number;
  maximum?: number;
  anyOf?: JsonSchemaProperty[];
  $ref?: string;
}

export interface SettingsSection {
  key: string;
  title: string;
  values: Record<string, unknown>;
  json_schema: {
    properties: Record<string, JsonSchemaProperty>;
    $defs?: Record<string, { properties: Record<string, JsonSchemaProperty> }>;
  };
}

export type MediaType = "movie" | "tv";

export interface QualityInfo {
  id: number;
  name: string;
  source: string;
  resolution: number;
  modifier: string;
}

export interface QualityDefinition {
  id: number;
  media_type: MediaType;
  quality: QualityInfo;
  title: string;
  group_name: string | null;
  weight: number;
  min_size: number | null;
  max_size: number | null;
  preferred_size: number | null;
}

/** A single quality (no name; use quality.name) or a named group of qualities (id from 1000). */
export interface QualityProfileItem {
  id: number | null;
  name: string | null;
  quality: QualityInfo | null;
  allowed: boolean;
  items: QualityProfileItem[];
}

export interface QualityProfile {
  id: number;
  media_type: MediaType;
  name: string;
  upgrade_allowed: boolean;
  cutoff: number;
  cutoff_name: string;
  items: QualityProfileItem[];
  min_format_score: number;
  cutoff_format_score: number;
  min_upgrade_format_score: number;
  format_items: ProfileFormatItem[];
  language: number | null;
  /** Mastarr: the largest release it grabs, GiB (per episode for series); null = no limit. */
  max_file_size?: number | null;
}

export interface ProfileFormatItem {
  format_id: number;
  name: string;
  score: number;
}

export interface ParsedQuality {
  quality: QualityInfo;
  revision: { version: number; real: number; is_repack: boolean };
}

export interface ParseResult {
  title: string;
  media_type: MediaType;
  parsed: (Record<string, unknown> & { quality?: ParsedQuality; year?: number }) | null;
  custom_formats: { id: number; name: string }[];
  profile_scores: { id: number; name: string; score: number }[];
}

// -- custom formats ---------------------------------------------------------------------------

export interface CustomFormatField {
  name: string;
  label: string;
  type: "textbox" | "select" | "number" | "checkbox";
  value: unknown;
  unit?: string;
  helpText?: string;
  selectOptions?: { value: number; name: string }[];
}

/** One condition type from GET /customformat/schema (Radarr's CustomFormatSpecificationSchema). */
export interface CustomFormatConditionSchema {
  implementation: string;
  implementationName: string;
  infoLink: string;
  name: string;
  negate: boolean;
  required: boolean;
  fields: CustomFormatField[];
}

export interface CustomFormatCondition {
  name: string;
  implementation: string;
  implementation_name?: string;
  negate: boolean;
  required: boolean;
  fields: Record<string, unknown>;
}

export interface CustomFormat {
  id: number;
  media_type: MediaType;
  name: string;
  include_when_renaming: boolean;
  specifications: CustomFormatCondition[];
}

export interface CustomFormatImportResult {
  name: string;
  action: "created" | "updated" | "skipped" | "error";
  id?: number;
  errors?: { field: string; message: string }[];
}

// -- indexers ---------------------------------------------------------------------------

export type IndexerImplementation = "TorrentLeech" | "Torznab" | "Cardigann";

export interface IndexerSchemaProperty extends JsonSchemaProperty {
  items?: JsonSchemaProperty;
  widget?: "categories" | "flags" | "info" | "captcha";
  flag_options?: { value: number; label: string }[];
  advanced?: boolean;
  hidden?: boolean;
  site?: boolean; // a Cardigann definition's own setting
}

/** A Cardigann definition (Prowlarr's indexer list). */
export interface IndexerDefinitionInfo {
  file: string;
  name: string;
  description: string;
  language: string;
  privacy: "public" | "private" | "semi-private";
  links: string[];
  custom: boolean;
}

export interface IndexerSchema {
  implementation: IndexerImplementation;
  name: string;
  description: string;
  info_link: string;
  supports_rss: boolean;
  supports_search: boolean;
  json_schema: { properties: Record<string, IndexerSchemaProperty>; required?: string[] };
  defaults: Record<string, unknown>;
  privacy?: string | null;
  language?: string | null;
}

export interface IndexerStatus {
  indexer_id: number;
  initial_failure: string | null;
  most_recent_failure: string | null;
  escalation_level: number;
  disabled_till: string | null;
  last_failure_message: string | null;
}

export interface Indexer {
  id: number;
  name: string;
  implementation: IndexerImplementation;
  enable: boolean;
  enable_rss: boolean;
  enable_automatic_search: boolean;
  enable_interactive_search: boolean;
  priority: number;
  settings: Record<string, unknown>;
  tags: number[];
  protocol: string;
  supports_rss: boolean;
  supports_search: boolean;
  status: IndexerStatus | null;
  created_at: string;
  updated_at: string;
}

export type IndexerInput = Pick<
  Indexer,
  "name" | "implementation" | "enable" | "enable_rss" | "enable_automatic_search" | "enable_interactive_search" | "priority" | "settings" | "tags"
>;

export interface IndexerTestFailure {
  field: string;
  message: string;
  is_warning: boolean;
  detail?: string | null;
}

export interface CategoryOption {
  value: number;
  name: string;
  hint: string;
  parent_value: number | null;
}

export interface CategoryTree {
  id: number;
  name: string;
  sub_categories: CategoryTree[];
}

export interface SearchRelease {
  guid: string;
  title: string;
  size: number;
  info_url: string | null;
  comment_url: string | null;
  indexer_id: number;
  indexer: string;
  indexer_priority: number;
  publish_date: string;
  age: number;
  age_hours: number;
  seeders: number | null;
  leechers: number | null;
  peers: number | null;
  grabs: number | null;
  categories: number[];
  category_names: string[];
  imdb_id: number;
  tmdb_id: number;
  tvdb_id: number;
  download_volume_factor: number;
  upload_volume_factor: number;
  indexer_flags: string[];
  flags: string[];
  freeleech: boolean;
  minimum_ratio: number | null;
  minimum_seed_time: number | null;
  media_type: MediaType;
  quality: ParsedQuality;
  quality_weight: number;
  release_group: string | null;
  languages: string[];
  rejections: string[];
  download_allowed: boolean;
  // Decision engine evaluation against a quality profile
  custom_formats: string[];
  custom_format_score: number;
  temporarily_rejected: boolean;
  /** The release comparer's rank within its media type (1 = best). */
  release_weight: number;
  /** Library episodes the release maps to (a series' interactive search). */
  episode_ids?: number[];
  profile_id: number | null;
}

export interface IndexerOutcome {
  indexer_id: number;
  name: string;
  count: number;
  elapsed_ms: number;
  cached: boolean;
  error: string | null;
}

export interface SearchResponse {
  releases: SearchRelease[];
  indexers: IndexerOutcome[];
  message?: string;
  /** The profile each media type was evaluated against. */
  profiles?: Partial<Record<MediaType, number>>;
}

// -- download client & queue --------------------------------------------------------------

export interface DownloadClientSchema {
  implementation: "QBittorrent";
  name: string;
  description: string;
  info_link: string;
  json_schema: { properties: Record<string, IndexerSchemaProperty>; required?: string[] };
  defaults: Record<string, unknown>;
}

export interface DownloadClientStatus {
  download_client_id: number;
  initial_failure: string | null;
  most_recent_failure: string | null;
  escalation_level: number;
  disabled_till: string | null;
  last_failure_message: string | null;
}

export interface DownloadClient {
  id: number;
  name: string;
  implementation: "QBittorrent";
  enable: boolean;
  priority: number;
  remove_completed_downloads: boolean;
  remove_failed_downloads: boolean;
  settings: Record<string, unknown>;
  tags: number[];
  protocol: string;
  status: DownloadClientStatus | null;
  created_at: string;
  updated_at: string;
}

export type DownloadClientInput = Pick<
  DownloadClient,
  "name" | "implementation" | "enable" | "priority" | "remove_completed_downloads" | "remove_failed_downloads" | "settings" | "tags"
>;

export interface DownloadClientInfo {
  version: string;
  is_localhost: boolean;
  removes_completed_downloads: boolean;
  output_root_folders: string[];
}

export interface RemotePathMapping {
  id: number;
  host: string;
  remote_path: string;
  local_path: string;
}

export interface Grab {
  id: number;
  created_at: string;
  status: "pending" | "grabbed" | "failed";
  message: string | null;
  media_type: MediaType | null;
  title: string;
  indexer_id: number | null;
  indexer: string;
  size: number;
  info_url: string | null;
  categories: number[];
  indexer_flags: string[];
  quality: ParsedQuality | null;
  download_client: string | null;
  download_id: string | null;
  rejections_overridden: string[];
}

export type QueueStatus = "queued" | "paused" | "downloading" | "completed" | "failed" | "warning";

export interface QueueItem {
  download_id: string;
  title: string;
  category: string | null;
  status: QueueStatus;
  state: string | null;
  message: string | null;
  progress: number;
  size: number;
  remaining_size: number;
  remaining_time: number | null;
  ratio: number | null;
  download_speed: number;
  upload_speed: number;
  seeds: number | null;
  leechers: number | null;
  added_on: string | null;
  output_path: string | null;
  can_be_removed: boolean;
  can_move_files: boolean;
  tags: string[];
  queue_position: number | null;
  media_type: MediaType | null;
  grab: Grab | null;
  /** Stalled/slow download (qBittorrent tools). */
  flag: { kind: "stalled" | "slow" | "stuck" | "noseeds"; reason: string } | null;
  /** Completed/failed download handling (phase 8). */
  tracked?: TrackedDownloadInfo | null;
}

export type TrackedDownloadState = "downloading" | "importBlocked" | "importPending" | "importing" | "imported" | "failedPending" | "failed" | "ignored";

export interface TrackedDownloadInfo {
  state: TrackedDownloadState;
  status: "ok" | "warning" | "error";
  status_messages: { title: string; messages: string[] }[];
  movie_id: number | null;
  movie_title: string | null;
  series_id?: number | null;
  series_title?: string | null;
  episodes?: { id: number; season_number: number; episode_number: number; title: string | null }[];
}

/** GET /downloadclient/transfer: the client as a whole; bytes a second, 0 = no limit. */
export interface TransferInfo {
  client: string;
  download_speed: number;
  upload_speed: number;
  download_limit: number;
  upload_limit: number;
  /** The client's alternative speed limits; null when it has none. */
  slow_mode: boolean | null;
  slow_download_limit: number;
  slow_upload_limit: number;
}

export interface QueueSnapshot {
  configured: boolean;
  client_id: number | null;
  client_name: string | null;
  /** QBittorrent, Transmission or Deluge: the queue tools need qBittorrent. */
  client_type: string | null;
  items: QueueItem[];
  error: string | null;
  blocked_until: string | null;
  updated_at: string | null;
}

// -- NAS (Settings > NAS) ----------------------------------------------------------------------------

export interface NasShareInput {
  letter: string;
  protocol: "smb" | "nfs";
  host: string;
  share: string;
  username: string;
  password: string;
  options: string;
  enabled: boolean;
}

export interface NasShare extends NasShareInput {
  id: number;
  /** "M:\\": how paths on the share look everywhere in Mastarr. */
  shown_as: string;
  status: { mounted: boolean; error: string | null; checked_at: string | null; free: number | null; total: number | null };
}

export interface NasTestResult {
  ok: boolean;
  message: string;
  can_write: boolean;
  hardlinks: boolean;
  folders: string[];
  free: number | null;
  total: number | null;
}

// -- History -------------------------------------------------------------------------------------------

export type HistoryEventType = "grabbed" | "imported" | "failed" | "deleted" | "folder_imported" | "renamed" | "ignored" | "port_changed" | "request_created";

export interface HistoryRecord {
  id: number;
  date: string;
  event_type: HistoryEventType;
  media_type: MediaType | null;
  source_title: string;
  quality: { quality?: { name: string } } | null;
  download_id: string | null;
  movie_id?: number | null;
  movie_title?: string | null;
  series_id?: number | null;
  series_title?: string | null;
  episode_label?: string | null;
  data: Record<string, unknown>;
}

export interface HistoryPage {
  page: number;
  page_size: number;
  total: number;
  records: HistoryRecord[];
}

// -- qBittorrent tools ---------------------------------------------------------------------------------

export interface LeftoverItem {
  path: string;
  display: string;
  size: number;
  reason: string;
  is_folder: boolean;
}

export interface LeftoverScan {
  roots: string[];
  skipped_roots: string[];
  protected_torrents: number;
  items: LeftoverItem[];
  total_size: number;
}

// -- Metadata (phase 6) --------------------------------------------------------------------------------

export interface RatingValue {
  value: number | null;
  votes: number | null;
}

export interface SeasonSummary {
  season_number: number;
  name: string | null;
  episode_count: number;
  air_date: string | null;
  poster_path: string | null;
}

/** Radarr MovieResource / Sonarr SeriesResource, trimmed: what lookups return. */
export interface TitleResource {
  media_type: MediaType;
  tmdb_id: number;
  imdb_id: string | null;
  title: string;
  original_title: string | null;
  year: number;
  overview: string | null;
  status: string | null;
  runtime: number;
  genres: string[];
  certification: string | null;
  ratings: { imdb: RatingValue | null; tmdb: RatingValue | null };
  popularity: number | null;
  poster_path: string | null;
  backdrop_path: string | null;
  youtube_trailer_id?: string | null;
  website?: string | null;
  // movies
  in_cinemas?: string | null;
  digital_release?: string | null;
  physical_release?: string | null;
  studio?: string | null;
  collection?: { tmdb_id: number; title: string | null } | null;
  // series
  tvdb_id?: number | null;
  first_aired?: string | null;
  last_aired?: string | null;
  network?: string | null;
  seasons?: SeasonSummary[];
  season_count?: number;
}

/** A person or studio behind a title, with their TMDB id (their page: /person/:id, /company/:id). */
export interface PersonRef {
  id: number;
  name: string;
}

export interface TitleDetails extends TitleResource {
  cast: { id?: number | null; name: string; character: string | null; profile_path: string | null }[];
  directors: string[];
  creators: string[];
  tagline: string | null;
  /** Mastarr: the title's most famous line (metadata/quotes.py), the subtitle on its pages; null when it has none. */
  quote?: string | null;
  director_people?: PersonRef[];
  creator_people?: PersonRef[];
  writer_people?: PersonRef[];
  companies?: PersonRef[];
  networks?: PersonRef[];
  // Mastarr: what a cinephile looks for, from TMDB's details (metadata/lookup.py film_facts)
  /** ISO 639-1 codes. */
  original_language?: string | null;
  spoken_languages?: string[];
  /** ISO 3166-1 codes: where it comes from. */
  countries?: string[];
  cinematographer_people?: PersonRef[];
  composer_people?: PersonRef[];
  editor_people?: PersonRef[];
  /** A few telling TMDB keywords, worded: "Based on a book", "Post-credits scene". */
  highlights?: string[];
  budget?: number | null;
  revenue?: number | null;
  /** Its first premiere, with the festival TMDB names for it. */
  premiere?: { date: string; country: string | null; note: string | null } | null;
  episode_count?: number | null;
  /** TMDB's kind of series: Scripted, Miniseries, Documentary, Reality... */
  series_kind?: string | null;
  episode_runtime?: number | null;
}

export interface CertificationList {
  country: string;
  certifications: { certification: string; meaning: string }[];
}

export interface ImdbDatasetStatus {
  count: number | null;
  imported_at: string | null;
  duration_s: number | null;
  running: boolean;
  last_error: string | null;
  source: string;
  next_run: string | null;
  last_run: string | null;
  images: { images: number; size: number };
}

// -- movies (phase 8) ----------------------------------------------------------------------------------

export type MinimumAvailability = "tba" | "announced" | "inCinemas" | "released";

/** What a video file holds (Radarr's MediaInfoResource), read by Mastarr's media info scan; null until it's read. */
export interface MediaInfo {
  resolution: string | null; // "1920x1080"
  width: number;
  height: number;
  video_codec: string | null; // "x265", "AVC"
  video_bit_depth: number;
  video_bitrate: number; // bits a second
  video_fps: number;
  video_dynamic_range: string | null; // "HDR"
  video_dynamic_range_type: string | null; // "DV HDR10", "HDR10"
  audio_codec: string | null; // "EAC3 Atmos", "DTS-HD MA"
  audio_channels: number; // 5.1
  audio_bitrate: number;
  audio_stream_count: number;
  audio_languages: string[];
  subtitles: string[];
  run_time: number; // seconds
  scan_type: string | null;
}

export type CutoffTier = "met" | "source" | "resolution";

export interface MovieFile {
  /** Mastarr: against the profile's cutoff, for its quality's color: met, the right resolution from a lesser source, or
   * fewer pixels. Null without a profile. */
  cutoff_tier?: CutoffTier | null;
  id: number;
  movie_id: number;
  relative_path: string;
  path: string;
  size: number;
  date_added: string | null;
  scene_name: string | null;
  release_group: string | null;
  edition: string | null;
  quality: ParsedQuality | null;
  languages: string[];
  custom_formats: string[];
  custom_format_score: number;
  quality_cutoff_not_met: boolean;
  /** Below the cutoff, but every better release was over a size limit: counts as met (mastarr/upgrades.py). */
  cutoff_met_by_size?: boolean;
  /** Below the cutoff, but the movie isn't out at home yet (in theaters): upgrades wait for its home release. */
  cutoff_waits_for_release?: boolean;
  original_file_path: string | null;
  media_info: MediaInfo | null;
  /** Subtitle files next to it (language codes). */
  subtitle_languages?: string[];
}

/** Radarr's MovieResource, trimmed. */
/** A poster made in Library > Posters, as the Movies and TV pages get it. */
export interface LibraryPosterArt {
  id: number;
  version: string;
  /** The title is on the poster and Settings say to leave it out under it. */
  hide_title: boolean;
}

export interface Movie {
  id: number;
  tmdb_id: number;
  imdb_id: string | null;
  title: string;
  original_title: string | null;
  sort_title: string;
  year: number;
  overview: string | null;
  runtime: number;
  status: string | null;
  certification: string | null;
  genres: string[];
  studio: string | null;
  collection_title: string | null;
  in_cinemas: string | null;
  digital_release: string | null;
  physical_release: string | null;
  poster_path: string | null;
  /** The poster made in Library > Posters, when Settings say to show it here. */
  poster_art: LibraryPosterArt | null;
  backdrop_path: string | null;
  youtube_trailer_id: string | null;
  ratings: { imdb: RatingValue | null; tmdb: RatingValue | null };
  monitored: boolean;
  minimum_availability: MinimumAvailability;
  is_available: boolean;
  quality_profile_id: number | null; // null: no profile, managed by hand
  quality_profile_name: string | null;
  path: string;
  root_folder_path: string | null;
  folder_name: string;
  added: string | null;
  last_search_time: string | null;
  tags: number[];
  has_file: boolean;
  size_on_disk: number;
  movie_file: MovieFile | null;
  /** Mastarr: searches that found nothing while it had no file; a movie released before this year is removed at
   * Settings > Indexers' "Remove missing movies after (searches)". */
  missing_searches?: number;
  /** Mastarr: below the cutoff and the upgrade searches gave up (Settings > Schedules). */
  upgrade_stopped?: boolean;
  /** Wanted > Cutoff Unmet: Cutoff Unmet searches without an upgrade for this file, and whether that's enough to count
   * as not upgrading (Settings > Indexers > Options). */
  upgrade_searches?: number;
  not_upgrading?: boolean;
}

export interface MovieInput {
  tmdb_id: number;
  quality_profile_id: number | null; // null: no profile, managed by hand
  root_folder_path?: string | null;
  path?: string | null;
  monitored: boolean;
  minimum_availability: MinimumAvailability;
  tags: number[];
  search_for_movie?: boolean;
}

export interface UnmappedFolder {
  name: string;
  path: string;
  relative_path: string;
}

/** Library Import from another folder: a movie's folder or file, or everything of one series, with what to look it
 * up by on TMDB (`term`). */
export interface FolderImportItem {
  key: string;
  name: string;
  term: string;
  paths: string[];
  files: number;
  size: number;
}

export interface RootFolder {
  id: number;
  path: string;
  accessible: boolean;
  free_space: number | null;
  total_space: number | null;
  unmapped_folders: UnmappedFolder[];
  /** Its folders are still being read (a snapshot is being made): `unmapped_folders` is empty until then. */
  scanning: boolean;
}

export interface Paged<T> {
  page: number;
  page_size: number;
  total: number;
  records: T[];
  /** Wanted > Cutoff Unmet: how many the scheduled upgrade search gave up on, and how many aren't upgrading. */
  stopped_total?: number;
  stuck_total?: number;
  /** Wanted > Missing (movies): how many are out on digital or disc, to download now. */
  available_total?: number;
  /** Missing (Mastarr): how many have no download in the queue. */
  not_queued_total?: number;
  /** Wanted > Missing (Settings > Extras): the released movie missing the longest. */
  godot?: { movie_id: number; since: string } | null;
}

export interface BlocklistItem {
  id: number;
  movie_id: number | null;
  media_type: MediaType | null;
  source_title: string;
  quality: ParsedQuality | null;
  date: string;
  published_date: string | null;
  size: number | null;
  protocol: string | null;
  indexer: string | null;
  indexer_flags: number;
  message: string | null;
  torrent_info_hash: string | null;
  languages: number[] | null;
  movie_title?: string | null;
  series_id?: number | null;
  series_title?: string | null;
}

export interface RenamePreview {
  movie_id: number;
  movie_file_id: number;
  existing_path: string;
  new_path: string;
}

export interface ImportRejectionInfo {
  reason: string;
  message: string;
}

export interface ManualImportEpisode {
  id: number;
  season_number: number;
  episode_number: number;
  title: string | null;
}

export interface ManualImportItem {
  path: string;
  relative_path: string;
  folder_name: string | null;
  name: string;
  size: number;
  movie?: { id: number; title: string; year: number } | null;
  /** TV items (media_type=tv, a series or a TV download) carry the series and its matched episodes instead. */
  series?: { id: number; title: string; year: number } | null;
  season_number?: number | null;
  episodes?: ManualImportEpisode[];
  quality: ParsedQuality | null;
  languages: { id: number; name: string }[];
  release_group: string | null;
  download_id: string | null;
  custom_formats: string[];
  custom_format_score: number;
  indexer_flags: number;
  rejections: ImportRejectionInfo[];
}

export interface CommandInfo {
  id: number;
  name: string;
  body: { movie_ids?: number[]; series_ids?: number[]; series_id?: number } & Record<string, unknown>;
  trigger: string;
  status: "queued" | "started" | "completed" | "failed";
  message: string | null;
  queued: string;
  started: string | null;
  ended: string | null;
}

export interface NamingExamples {
  movie_example: string | null;
  movie_folder_example: string | null;
}

export interface TvNamingExamples {
  single_episode_example: string | null;
  multi_episode_example: string | null;
  daily_episode_example: string | null;
  series_folder_example: string | null;
  season_folder_example: string | null;
  specials_folder_example: string | null;
}

export interface FileSystemListing {
  parent: string | null;
  directories: { name: string; path: string }[];
  files: { name: string; path: string; size: number }[];
}

export interface MovieReleaseResponse extends SearchResponse {
  releases: (SearchRelease & { movie_id: number | null })[];
}

// -- TV (phase 9) ----------------------------------------------------------------------------------------

export type SeriesType = "standard" | "daily" | "anime";
export type MonitorOption = "all" | "future" | "missing" | "existing" | "pilot" | "firstSeason" | "lastSeason" | "recent" | "monitorSpecials" | "unmonitorSpecials" | "none";

export interface SeriesStatistics {
  episode_file_count: number;
  episode_count: number;
  total_episode_count: number;
  size_on_disk: number;
  percent_of_episodes: number;
  next_airing: string | null;
  previous_airing: string | null;
  /** Mastarr: monitored episodes whose files are below the profile's cutoff, and those whose upgrade searches gave up. */
  cutoff_unmet_count?: number;
  upgrade_stopped_count?: number;
  /** Mastarr: what most of its episode files are (each the most common value), for the poster grid. */
  files?: SeriesFileSummary | null;
}

export interface SeriesFileSummary {
  quality: string | null;
  resolution: string | null;
  video_codec: string | null;
  video_dynamic_range_type: string | null;
  audio_codec: string | null;
  audio_channels: number | null;
  audio_languages: string[];
  subtitles: string[];
  release_group: string | null;
}

export interface EpisodeFile {
  /** Mastarr: against the profile's cutoff, for its quality's color: met, the right resolution from a lesser source, or
   * fewer pixels. Null without a profile. */
  cutoff_tier?: CutoffTier | null;
  id: number;
  series_id: number;
  season_number: number;
  relative_path: string;
  path: string;
  size: number;
  date_added: string | null;
  scene_name: string | null;
  release_group: string | null;
  quality: ParsedQuality | null;
  languages: string[];
  quality_cutoff_not_met: boolean;
  original_file_path: string | null;
  media_info?: MediaInfo | null;
  subtitle_languages?: string[];
}

export interface Episode {
  id: number;
  series_id: number;
  season_number: number;
  episode_number: number;
  title: string | null;
  overview: string | null;
  air_date: string | null;
  runtime: number;
  monitored: boolean;
  has_file: boolean;
  episode_file_id: number;
  episode_file: EpisodeFile | null;
  last_search_time: string | null;
  series?: { id: number; title: string; year: number; poster_path: string | null; monitored: boolean; series_type: SeriesType };
  /** Wanted > Cutoff Unmet: the scheduled upgrade search gave up on it. */
  upgrade_stopped?: boolean;
  upgrade_searches?: number;
  not_upgrading?: boolean;
}

export interface SeasonInfo {
  season_number: number;
  monitored: boolean;
  statistics: SeriesStatistics;
}

/** Sonarr's SeriesResource, trimmed. */
export interface Series {
  id: number;
  tmdb_id: number;
  tvdb_id: number | null;
  imdb_id: string | null;
  title: string;
  original_title: string | null;
  sort_title: string;
  year: number;
  overview: string | null;
  runtime: number;
  status: string | null;
  network: string | null;
  certification: string | null;
  genres: string[];
  first_aired: string | null;
  last_aired: string | null;
  poster_path: string | null;
  poster_art: LibraryPosterArt | null;
  backdrop_path: string | null;
  youtube_trailer_id: string | null;
  ratings: { imdb: RatingValue | null; tmdb: RatingValue | null };
  monitored: boolean;
  monitor_new_items: "all" | "none";
  quality_profile_id: number | null; // null: no profile, managed by hand
  quality_profile_name: string | null;
  series_type: SeriesType;
  season_folder: boolean;
  path: string;
  root_folder_path: string | null;
  folder_name: string;
  added: string | null;
  tags: number[];
  seasons: SeasonInfo[];
  statistics: SeriesStatistics;
  episodes?: Episode[];
}

export interface SeriesInput {
  tmdb_id: number;
  quality_profile_id: number | null; // null: no profile, managed by hand
  root_folder_path?: string | null;
  path?: string | null;
  monitored: boolean;
  series_type: SeriesType;
  season_folder: boolean;
  tags: number[];
  monitor: MonitorOption;
  monitor_new_items: "all" | "none";
  search_for_missing_episodes?: boolean;
  search_for_cutoff_unmet_episodes?: boolean;
}

export interface EpisodeRenamePreview {
  series_id: number;
  season_number: number;
  episode_numbers: number[];
  episode_file_id: number;
  existing_path: string;
  new_path: string;
}

export interface EpisodeReleaseResponse extends SearchResponse {
  releases: (SearchRelease & { series_id: number | null; episode_ids: number[]; full_season: boolean })[];
}

// -- Calendar (phase 10) ---------------------------------------------------------------------------------

interface CalendarEventBase {
  id: string;
  tmdb_id: number;
  title: string;
  year: number;
  /** A day (all-day events) or an ISO time in UTC. */
  start: string;
  end: string | null;
  all_day: boolean;
  monitored: boolean;
  has_file: boolean;
  quality: string | null;
  certification: string | null;
  imdb_rating: number | null;
  imdb_votes: number | null;
  poster_path: string | null;
  overview: string | null;
  /** A pending request's title, not in the library yet. */
  requested?: boolean;
}

export interface MovieCalendarEvent extends CalendarEventBase {
  kind: "movie";
  release_type: "cinemas" | "digital" | "physical";
  movie_id: number | null;
  is_available: boolean;
  status: string | null;
  studio: string | null;
}

export interface EpisodeCalendarEvent extends CalendarEventBase {
  kind: "episode";
  series_id: number | null;
  episode_id: number | null;
  series_type: SeriesType;
  episode_title: string | null;
  season_number: number;
  episode_number: number;
  premiere: boolean;
  network: string | null;
}

export type CalendarEvent = MovieCalendarEvent | EpisodeCalendarEvent;

// -- Plex (phase 11) -------------------------------------------------------------------------------------

export interface PlexLibrary {
  id: string;
  name: string;
  type: "movie" | "show";
  enabled: boolean;
  last_scan: string | null;
}

export interface JellyfinLibrary {
  id: string;
  name: string;
  type: "movie" | "show";
  enabled: boolean;
}

export interface JellyfinSettingsData {
  url: string;
  external_url: string;
  name: string;
  server_id: string;
  owner_user_id: number | null;
  libraries: JellyfinLibrary[];
  update_library: boolean;
  path_mappings: { source: string; target: string }[];
  connected: boolean;
  account: { user_id: number; username: string } | null;
  last_error: string | null;
  scan: PlexScanStatus;
}

export interface PlexScanStatus {
  running: boolean;
  recent_only: boolean;
  progress: number;
  total: number;
  current_library: string | null;
  started: string | null;
  finished: string | null;
  last_error: string | null;
  processed: number;
  failed: number;
}

export interface PlexSettingsData {
  owner_user_id: number | null;
  name: string;
  machine_id: string;
  server_url: string;
  url_override: string;
  url: string;
  libraries: PlexLibrary[];
  update_library: boolean;
  path_mappings: { source: string; target: string }[];
  account: { user_id: number; username: string | null; email: string | null; avatar: string | null } | null;
  last_error: string | null;
  scan: PlexScanStatus;
}

export interface PlexServerConnection {
  url: string;
  protocol: string;
  address: string;
  port: number;
  uri: string;
  local: boolean;
  status: number | null;
  message: string | null;
}

export interface PlexServerDevice {
  name: string;
  client_identifier: string;
  connections: PlexServerConnection[];
}

// -- Requests and Discover (phase 12) -------------------------------------------------------------------

export type Availability = "available" | "partially_available" | "processing" | "requested" | "blocklisted";

export interface DiscoverCard {
  media_type: MediaType;
  tmdb_id: number;
  title: string;
  year: number;
  /** An ended series' last year: its card shows its years ("2004–2009"). */
  end_year?: number | null;
  overview: string | null;
  poster_path: string | null;
  backdrop_path: string | null;
  tmdb_rating: number | null;
  imdb_rating: number | null;
  imdb_votes: number | null;
  certification: string | null;
  availability: Availability | null;
  /** Out on digital or disc (a series: its first episode aired), from release dates alone. */
  released: boolean;
  /** A movie showing in cinemas that isn't out to download yet. */
  in_cinemas?: boolean;
  /** A movie's digital and disc release days, when TMDB has them. */
  digital_release?: string | null;
  physical_release?: string | null;
  /** Made in the metadata country (Settings > Metadata). */
  domestic: boolean;
  /** In the movie or series library, or on Plex: Discover leaves it out. */
  in_library: boolean;
  /** In the movie or series library: the card opens its library page (admins). */
  library_id: number | null;
  /** A library title's mark, as its library page shows it (downloading only while it's in the queue). */
  library_state?: "downloaded" | "partial" | "downloading" | "notOut" | "missing" | "notDownloaded" | null;
  /** Similar: 0 to 1, and whether it's very similar (first in the row when you don't have it). */
  similarity?: number;
  very_similar?: boolean;
  /** On this day: years since it was first in cinemas. */
  anniversary?: number;
  /** Pad My Letterboxd Stats: the short's runtime in minutes. */
  runtime?: number | null;
  /** Oscars week: won Best Picture. */
  won?: boolean;
  /** Coming to your library: when it's due, and which release or episode. */
  coming?: ComingSoon;
  /** A person's page: their parts in it ("Ellen Ripley", "Director"), the departments those are in, whether they're
   * only in it as themselves or uncredited, and how many episodes of a series. */
  roles?: string[];
  characters?: string[];
  jobs?: string[];
  departments?: string[];
  appearance?: boolean;
  episodes?: number | null;
}

/** How a monitored person or studio is set up (backend mastarr.people.resource). */
export interface PersonMonitor {
  kind: "person" | "company";
  tmdb_id: number;
  name: string;
  image_path: string | null;
  monitored: boolean;
  departments: string[];
  movies: boolean;
  series: boolean;
  movie_quality_profile_id: number | null;
  movie_root_folder_path: string;
  minimum_availability: MinimumAvailability;
  tv_quality_profile_id: number | null;
  tv_root_folder_path: string;
  search_on_add: boolean;
  tags: number[];
  min_year: number | null;
  min_rating: number | null;
  appearances: boolean;
  added_count: number;
  excluded: string[];
  last_sync: string | null;
}

export interface PersonPageData {
  kind: "person" | "company";
  tmdb_id: number;
  name: string;
  image_path: string | null;
  biography: string | null;
  birthday?: string | null;
  deathday?: string | null;
  place_of_birth?: string | null;
  known_for?: string | null;
  also_known_as?: string[];
  imdb_id?: string | null;
  homepage: string | null;
  headquarters?: string | null;
  origin_country?: string | null;
  parent?: { tmdb_id: number; name: string } | null;
  departments: string[];
  credits: DiscoverCard[];
  monitor: PersonMonitor | null;
  /** The studio whose colors the header takes: the studio itself, or the one behind most of a person's films. */
  studio?: string | null;
}

export interface PeopleSearchResult {
  people: { kind: "person"; tmdb_id: number; name: string; image_path: string | null; known_for: string | null; known_titles: string[] }[];
  companies: { kind: "company"; tmdb_id: number; name: string; image_path: string | null; origin_country: string | null }[];
}

export interface PeoplePreview {
  total: number;
  in_library: number;
  to_add: number;
  titles: { media_type: MediaType; tmdb_id: number; title: string; year: number; poster_path: string | null }[];
}

export interface ComingSoon {
  kind: "movie" | "episode";
  date: string;
  release?: "digital" | "physical" | "cinemas" | "released";
  air_time?: string | null;
  season_number?: number;
  episode_number?: number;
  episode_title?: string | null;
  more?: number;
}

/** Oscars week's Best Picture nominees (Settings > Extras). */
export interface OscarsRow {
  ceremony: string;
  date: string;
  results: DiscoverCard[];
}

export interface DiscoverRowDef {
  id: string;
  title: string;
  subtitle?: string;
  tiles?: "genre" | "studio" | "network";
  media_type?: MediaType;
  /** In cinemas, not out to download yet: folded away while "Available to download now" is on. */
  in_cinemas?: boolean;
  /** Blockbusters: the occasion billed instead of what's in cinemas (Halloween, May the 4th, ...). */
  occasion?: string;
}

export interface DiscoverTile {
  id: number;
  name: string;
  logo_path: string | null;
  /** The logo for the dark theme's tiles; `dark_lift`: its black parts shown white. */
  dark_logo_path?: string;
  dark_lift?: boolean;
}

export interface DiscoverPage {
  page: number;
  total_pages: number;
  total_results: number;
  results: DiscoverCard[];
}

/** Mastarr splits Seerr's "processing" by the download client and history: "queued" (on its way), "download_failed",
 * "not_found" (searched, nothing grabbed), "processing" (waiting for its first search). */
export type RequestDisplayStatus = "pending" | "approved" | "declined" | "processing" | "queued" | "download_failed" | "not_found" | "partially_available" | "available" | "failed";

export interface RequestPerson {
  id: number;
  name: string;
  avatar: string | null;
}

export interface RequestRecord {
  id: number;
  media_type: MediaType;
  tmdb_id: number;
  title: string | null;
  year: number | null;
  poster_path: string | null;
  backdrop_path: string | null;
  status: "pending" | "approved" | "declined" | "failed" | "completed";
  display_status: RequestDisplayStatus;
  seasons: { season_number: number; status: string }[];
  source: "manual" | "watchlist" | "rss" | "list";
  requested_by: RequestPerson | null;
  modified_by: RequestPerson | null;
  created_at: string;
  updated_at: string;
  failure: string | null;
  /** Processing (or partly available) requests: where the title stands in the download client's queue. */
  download: RequestDownload | null;
  overrides?: { profile_id: number | null; root_folder: string | null; minimum_availability: string | null; series_type: string | null; tags: number[] | null };
}

export interface RequestDownload {
  state: "downloading" | "queued" | "paused" | "importing" | "waiting";
  items: number;
  progress?: number | null;
  remaining_time?: number | null;
}

export interface QuotaInfo {
  days: number | null;
  limit: number;
  used: number;
  remaining: number | null;
  restricted: boolean;
}

export interface TitleMediaInfo {
  availability: Availability | null;
  plex_rating_key: string | null;
  requests: RequestRecord[];
  library_id: number | null;
  in_library: boolean;
  season_status: Record<string, string>;
  requested_seasons: number[];
  quota: { movie: QuotaInfo; tv: QuotaInfo } | null;
}

export interface TitlePageData extends TitleDetails {
  media_info: TitleMediaInfo;
}


export interface WatchlistStat {
  owner: string;
  label: string;
  synced_at: string | null;
  error: string | null;
  requested: number;
  cancelled: number;
  skipped: { reason: string; label: string; count: number }[];
}

// -- collections (Mastarr's addition) --------------------------------------------------------------

export interface CollectionCard {
  tmdb_id: number;
  title: string;
  poster_path: string | null;
  /** Movies in the collection; null until TMDB has said. */
  total: number | null;
  in_library: number;
  /** Released movies not in the library (and not left out of a monitored collection); null until known. */
  missing: number | null;
  /** Adds its movies to the library by itself once they're in cinemas. */
  monitored: boolean;
  /** Still being fetched from TMDB. */
  loading?: boolean;
}

export interface CollectionsOverview {
  library: CollectionCard[];
  /** Popular collections you have none of; null while they're being worked out. */
  popular: CollectionCard[] | null;
  loading: boolean;
  error: string | null;
}

export interface CollectionPart {
  tmdb_id: number;
  title: string;
  year: number;
  release_date: string | null;
  poster_path: string | null;
  overview: string | null;
  released: boolean;
  library: { movie_id: number; has_file: boolean; monitored: boolean } | null;
  /** Left out of the monitored collection: you deleted it or unticked it. */
  excluded: boolean;
}

/** What a collection is set to (Radarr's MovieCollection); null on one never set up. */
export interface CollectionSettings {
  monitored: boolean;
  quality_profile_id: number | null;
  root_folder_path: string;
  minimum_availability: MinimumAvailability;
  search_on_add: boolean;
  tags: number[];
  excluded: number[];
  last_sync: string | null;
}

export interface CollectionDetail {
  tmdb_id: number;
  title: string;
  overview: string | null;
  poster_path: string | null;
  backdrop_path: string | null;
  parts: CollectionPart[];
  total: number;
  in_library: number;
  missing: number;
  settings: CollectionSettings | null;
}

// -- Subtitles (mastarr.subtitles) ------------------------------------------------------------------------------

export interface FileSubtitles {
  kind: "movie" | "episode";
  file_id: number;
  external: { id: number; path: string; language: string | null; tags: string[]; exists: boolean }[];
  embedded: string[];
  wanted: string[];
  searches: Record<string, { last_search: string | null; result: string | null }>;
}

export interface SubtitleProviderStatus {
  name: string;
  label: string;
  paused: boolean;
  reason: string | null;
  minutes: number;
}

export interface SubtitleResult {
  id: string;
  provider: string;
  language: string;
  releases: string[];
  hearing_impaired: boolean;
  forced: boolean;
  score: number;
  percent: number;
  downloads: number;
  page_link: string | null;
}

export interface SubtitleSearch {
  minimum: number;
  release: string;
  results: SubtitleResult[];
  providers: SubtitleProviderStatus[];
}

/** System > Backups (GET /system/backups). */
export interface BackupItem {
  name: string;
  kind: "scheduled" | "manual" | "before an update" | "before a restore" | "other";
  size: number;
  created: string;
}

export interface BackupListing {
  backups: BackupItem[];
  restore_pending: boolean;
  folder: string;
}

/** System > Updates (GET /system/updates). */
export interface UpdateStatus {
  current: string;
  /** run by the Windows app, which downloads its updates and installs them on a restart */
  desktop: boolean;
  /** the version downloaded and waiting for a restart (the Windows app) */
  ready: string | null;
  repository: string;
  prereleases: boolean;
  latest: string | null;
  latest_name: string | null;
  latest_url: string | null;
  latest_notes: string | null;
  published_at: string | null;
  checked_at: string | null;
  error: string | null;
  update_available: boolean;
}
