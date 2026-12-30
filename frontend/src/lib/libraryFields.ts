import type { FilterField } from "@/lib/customFilters";
import { availabilityLabel, movieStatus } from "@/lib/movies";
import type { Movie, Series } from "@/lib/types";

/** What the Movies and TV pages can filter and sort by (custom filters): everything a title has, its file's details,
 * and a few worked out from them (release decade and month, added weekday, ...). */

const GB = 1e9;
const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
const WEEKDAYS = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

const round = (n: number, places = 2) => Math.round(n * 10 ** places) / 10 ** places;
const date = (s: string | null | undefined) => {
  if (!s) return null;
  const d = /^\d{4}-\d{2}-\d{2}$/.test(s) ? new Date(`${s}T00:00:00`) : new Date(s);
  return Number.isNaN(d.getTime()) ? null : d;
};
const decade = (year: number) => (year > 0 ? `${Math.floor(year / 10) * 10}s` : null);

function common<T extends { title: string; original_title: string | null; year: number; runtime: number; certification: string | null; genres: string[]; overview: string | null; ratings: Movie["ratings"]; monitored: boolean; quality_profile_name: string | null; path: string; root_folder_path: string | null; folder_name: string; added: string | null; tags: number[]; poster_art: Movie["poster_art"] }>(): FilterField<T>[] {
  return [
    { key: "title", label: "Title", group: "Title", type: "text", get: (t) => t.title },
    { key: "original_title", label: "Original title", group: "Title", type: "text", get: (t) => t.original_title },
    { key: "foreign_title", label: "Original title differs", group: "Title", type: "bool", get: (t) => Boolean(t.original_title && t.original_title !== t.title) },
    { key: "year", label: "Year", group: "Title", type: "number", get: (t) => t.year || null },
    { key: "decade", label: "Decade", group: "Title", type: "choice", get: (t) => decade(t.year) },
    { key: "runtime", label: "Runtime", group: "Title", type: "number", unit: "min", get: (t) => t.runtime || null },
    { key: "certification", label: "Content rating", group: "Title", type: "choice", get: (t) => t.certification },
    { key: "genres", label: "Genre", group: "Title", type: "list", get: (t) => t.genres },
    { key: "overview", label: "Overview", group: "Title", type: "text", get: (t) => t.overview },
    { key: "imdb", label: "IMDb rating", group: "Ratings", type: "number", get: (t) => t.ratings.imdb?.value ?? null },
    { key: "imdb_votes", label: "IMDb votes", group: "Ratings", type: "number", get: (t) => t.ratings.imdb?.votes ?? null },
    { key: "tmdb", label: "TMDB rating", group: "Ratings", type: "number", get: (t) => t.ratings.tmdb?.value ?? null },
    { key: "tmdb_votes", label: "TMDB votes", group: "Ratings", type: "number", get: (t) => t.ratings.tmdb?.votes ?? null },
    {
      key: "rating_gap",
      label: "IMDb minus TMDB rating",
      group: "Ratings",
      type: "number",
      get: (t) => (t.ratings.imdb?.value != null && t.ratings.tmdb?.value != null ? round(t.ratings.imdb.value - t.ratings.tmdb.value, 1) : null),
    },
    { key: "monitored", label: "Monitored", group: "Library", type: "bool", get: (t) => t.monitored },
    { key: "profile", label: "Quality profile", group: "Library", type: "choice", get: (t) => t.quality_profile_name ?? "None" },
    { key: "tags", label: "Tag", group: "Library", type: "list", get: (t, ctx) => t.tags.map((id) => ctx.tags.get(id) ?? String(id)) },
    { key: "root_folder", label: "Root folder", group: "Library", type: "choice", get: (t) => t.root_folder_path },
    { key: "path", label: "Path", group: "Library", type: "text", get: (t) => t.path },
    { key: "folder", label: "Folder name", group: "Library", type: "text", get: (t) => t.folder_name },
    { key: "added", label: "Date added", group: "Library", type: "date", get: (t) => t.added },
    { key: "added_weekday", label: "Added on a", group: "Library", type: "choice", get: (t) => (date(t.added) ? WEEKDAYS[date(t.added)!.getDay()] : null) },
    { key: "custom_poster", label: "Has a custom poster", group: "Library", type: "bool", get: (t) => t.poster_art != null },
  ];
}

const releaseDate = (m: Movie) => m.physical_release ?? m.digital_release ?? m.in_cinemas;

export const MOVIE_FIELDS: FilterField<Movie>[] = [
  ...common<Movie>(),
  { key: "studio", label: "Studio", group: "Title", type: "choice", get: (m) => m.studio },
  { key: "collection", label: "Collection", group: "Title", type: "text", get: (m) => m.collection_title },
  { key: "in_collection", label: "In a collection", group: "Title", type: "bool", get: (m) => Boolean(m.collection_title) },
  { key: "tmdb_status", label: "TMDB status", group: "Title", type: "choice", get: (m) => m.status },
  { key: "in_cinemas", label: "In theaters", group: "Dates", type: "date", get: (m) => m.in_cinemas },
  { key: "digital_release", label: "Digital release", group: "Dates", type: "date", get: (m) => m.digital_release },
  { key: "physical_release", label: "Physical release", group: "Dates", type: "date", get: (m) => m.physical_release },
  { key: "release", label: "Release date", group: "Dates", type: "date", get: (m) => releaseDate(m) },
  { key: "release_month", label: "Release month", group: "Dates", type: "choice", get: (m) => (date(releaseDate(m)) ? MONTHS[date(releaseDate(m))!.getMonth()] : null) },
  { key: "file_added", label: "File imported", group: "Dates", type: "date", get: (m) => m.movie_file?.date_added },
  { key: "last_search", label: "Last searched", group: "Dates", type: "date", get: (m) => m.last_search_time },
  { key: "status", label: "Status", group: "Library", type: "choice", get: (m, ctx) => movieStatus(m, ctx.queued.has(m.id)).label },
  { key: "has_file", label: "Downloaded", group: "Library", type: "bool", get: (m) => m.has_file },
  { key: "queued", label: "Downloading now", group: "Library", type: "bool", get: (m, ctx) => ctx.queued.has(m.id) },
  { key: "available", label: "Out to download", group: "Library", type: "bool", get: (m) => m.is_available },
  { key: "minimum_availability", label: "Search from", group: "Library", type: "choice", get: (m) => availabilityLabel(m.minimum_availability) },
  { key: "cutoff_unmet", label: "Cutoff unmet", group: "Library", type: "bool", get: (m) => Boolean(m.movie_file?.quality_cutoff_not_met) },
  { key: "upgrade_stopped", label: "Upgrade search gave up", group: "Library", type: "bool", get: (m) => Boolean(m.upgrade_stopped) },
  { key: "size", label: "Size on disk", group: "File", type: "number", unit: "GB", get: (m) => (m.size_on_disk ? round(m.size_on_disk / GB) : null) },
  { key: "quality", label: "Quality", group: "File", type: "choice", get: (m) => m.movie_file?.quality?.quality.name },
  { key: "resolution", label: "Resolution", group: "File", type: "choice", get: (m) => m.movie_file?.media_info?.resolution },
  { key: "video_codec", label: "Video codec", group: "File", type: "choice", get: (m) => m.movie_file?.media_info?.video_codec },
  { key: "hdr", label: "HDR", group: "File", type: "choice", get: (m) => (m.movie_file?.media_info ? m.movie_file.media_info.video_dynamic_range_type || "SDR" : null) },
  {
    key: "audio_languages",
    label: "Audio language",
    group: "File",
    type: "list",
    get: (m) => (m.movie_file?.media_info?.audio_languages.length ? m.movie_file.media_info.audio_languages : (m.movie_file?.languages ?? [])),
  },
  { key: "subtitles", label: "Subtitle language", group: "File", type: "list", get: (m) => [...new Set([...(m.movie_file?.media_info?.subtitles ?? []), ...(m.movie_file?.subtitle_languages ?? [])])] },
];

export const SERIES_FIELDS: FilterField<Series>[] = [
  ...common<Series>(),
  { key: "network", label: "Network", group: "Title", type: "choice", get: (s) => s.network },
  { key: "tmdb_status", label: "Status", group: "Title", type: "choice", get: (s) => s.status },
  { key: "series_type", label: "Series type", group: "Title", type: "choice", get: (s) => s.series_type },
  { key: "first_aired", label: "First aired", group: "Dates", type: "date", get: (s) => s.first_aired },
  { key: "last_aired", label: "Last aired", group: "Dates", type: "date", get: (s) => s.last_aired },
  { key: "next_airing", label: "Next episode", group: "Dates", type: "date", get: (s) => s.statistics.next_airing },
  { key: "previous_airing", label: "Last episode aired", group: "Dates", type: "date", get: (s) => s.statistics.previous_airing },
  { key: "seasons", label: "Seasons", group: "Episodes", type: "number", get: (s) => s.seasons.filter((x) => x.season_number > 0).length },
  { key: "episodes_on_disk", label: "Episodes downloaded", group: "Episodes", type: "number", get: (s) => s.statistics.episode_file_count },
  { key: "episodes_wanted", label: "Episodes monitored", group: "Episodes", type: "number", get: (s) => s.statistics.episode_count },
  { key: "episodes_total", label: "Episodes in all", group: "Episodes", type: "number", get: (s) => s.statistics.total_episode_count },
  { key: "episodes_missing", label: "Episodes missing", group: "Episodes", type: "number", get: (s) => Math.max(0, s.statistics.episode_count - s.statistics.episode_file_count) },
  { key: "complete", label: "Percent downloaded", group: "Episodes", type: "number", unit: "%", get: (s) => Math.round(s.statistics.percent_of_episodes) },
  { key: "cutoff_unmet", label: "Episodes below cutoff", group: "Episodes", type: "number", get: (s) => s.statistics.cutoff_unmet_count ?? 0 },
  { key: "season_folder", label: "Season folders", group: "Library", type: "bool", get: (s) => s.season_folder },
  { key: "size", label: "Size on disk", group: "Files", type: "number", unit: "GB", get: (s) => (s.statistics.size_on_disk ? round(s.statistics.size_on_disk / GB) : null) },
  { key: "quality", label: "Quality (most files)", group: "Files", type: "choice", get: (s) => s.statistics.files?.quality },
  { key: "resolution", label: "Resolution (most files)", group: "Files", type: "choice", get: (s) => s.statistics.files?.resolution },
  { key: "video_codec", label: "Video codec (most files)", group: "Files", type: "choice", get: (s) => s.statistics.files?.video_codec },
  { key: "hdr", label: "HDR (most files)", group: "Files", type: "choice", get: (s) => s.statistics.files?.video_dynamic_range_type },
  { key: "audio_languages", label: "Audio language", group: "Files", type: "list", get: (s) => s.statistics.files?.audio_languages ?? [] },
  { key: "subtitles", label: "Subtitle language", group: "Files", type: "list", get: (s) => s.statistics.files?.subtitles ?? [] },
];

/** The fields a library sort offers: all but lists and long text. */
export function sortable<T>(fields: FilterField<T>[]): FilterField<T>[] {
  return fields.filter((f) => f.type !== "list" && f.key !== "overview");
}
