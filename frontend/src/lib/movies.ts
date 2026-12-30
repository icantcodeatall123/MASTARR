import { queryOptions, useMutation, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useMemo } from "react";
import { toast } from "sonner";
import { api, errorMessage } from "@/lib/api";
import { fetchLibraryList, rowsOf, type LibraryList } from "@/lib/libraryList";
import type { CommandInfo, CutoffTier, MediaType, MinimumAvailability, Movie, QualityProfile, QueueSnapshot, RootFolder } from "@/lib/types";

/** Server state for the movie library. Realtime events (movie.updated, command.updated) invalidate these keys. */

/** The movie library: held with its version, and after a change only what changed is fetched (lib/libraryList). */
export function moviesQuery(qc: QueryClient) {
  return queryOptions({ queryKey: ["movies"], queryFn: () => fetchLibraryList<Movie>(qc, ["movies"], "/movie"), staleTime: 10 * 60_000 });
}

export function useMovies() {
  const qc = useQueryClient();
  return useQuery({ ...moviesQuery(qc), select: rowsOf<Movie> });
}

/** One movie with everything its page shows (also fetched ahead when a link to it is pointed at: lib/prefetch). */
export function movieQuery(id: number) {
  return queryOptions({ queryKey: ["movies", id], queryFn: () => api<Movie>(`/movie/${id}`) });
}

export function useMovie(id: number) {
  const qc = useQueryClient();
  return useQuery({
    ...movieQuery(id),
    enabled: id > 0,
    // the library list has the same movie: its page opens at once while the full one loads
    placeholderData: () => qc.getQueryData<LibraryList<Movie>>(["movies"])?.rows.find((m) => m.id === id),
  });
}

/** Root folders hardly change, and the server answers from memory and says when a new listing is in
 * ("rootfolder.scanned"), so a fetched list is good for minutes. */
export function rootFoldersQuery(mediaType: MediaType) {
  return { queryKey: ["rootfolders", mediaType], queryFn: () => api<RootFolder[]>(`/rootfolder?media_type=${mediaType}`), staleTime: 5 * 60_000 };
}

export function useRootFolders() {
  return useQuery(rootFoldersQuery("movie"));
}

export function useMovieProfiles() {
  return useQuery({
    queryKey: ["qualityprofiles"],
    queryFn: () => api<QualityProfile[]>("/qualityprofile"),
    staleTime: 10 * 60_000,
    select: (profiles) => profiles.filter((p) => p.media_type === "movie"),
  });
}

/** A title without a quality profile (Mastarr): managed by hand, nothing automatic searches or grabs for it. */
export const NO_PROFILE = { value: "none", label: "None: manage by hand" };

/** A profile id as a Select value ("none" for no profile, "" for none chosen yet), and back. */
export function profileValue(id: number | null | undefined): string {
  return id === null ? NO_PROFILE.value : id ? String(id) : "";
}

export function profileFrom(value: string): number | null {
  return value === NO_PROFILE.value ? null : Number(value);
}

export const AVAILABILITY_OPTIONS: { value: MinimumAvailability; label: string; hint: string }[] = [
  { value: "announced", label: "Announced", hint: "Search as soon as the movie is added to TMDB" },
  { value: "inCinemas", label: "In theaters", hint: "Search once the movie is in theaters" },
  { value: "released", label: "Streaming or disc", hint: "Search once the movie is out on streaming or disc" },
];

export function availabilityLabel(value: MinimumAvailability): string {
  return value === "tba" ? "TBA" : (AVAILABILITY_OPTIONS.find((o) => o.value === value)?.label ?? value);
}

// -- commands ------------------------------------------------------------------------------------

export type MovieCommand = "movies_search" | "missing_movies_search" | "cutoff_unmet_movies_search" | "refresh_movie" | "rescan_movie" | "rename_movie" | "rss_sync";
export type SeriesCommand = "refresh_series" | "rescan_series" | "episode_search" | "missing_episode_search" | "cutoff_unmet_episode_search" | "rename_series";
export type CommandName = MovieCommand | SeriesCommand | "subtitles_search";

const COMMAND_LABEL: Record<CommandName, string> = {
  movies_search: "Movie search",
  missing_movies_search: "Search for missing movies",
  cutoff_unmet_movies_search: "Search for cutoff unmet movies",
  refresh_movie: "Refresh and scan",
  rescan_movie: "Rescan",
  rename_movie: "Rename files",
  rss_sync: "RSS sync",
  refresh_series: "Refresh and scan",
  rescan_series: "Rescan",
  episode_search: "Episode search",
  missing_episode_search: "Search for missing episodes",
  cutoff_unmet_episode_search: "Search for cutoff unmet episodes",
  rename_series: "Rename files",
  subtitles_search: "Subtitle search",
};

export interface CommandRequest {
  name: CommandName;
  movieIds?: number[];
  seriesIds?: number[];
  /** episode_search: the series, then a season or episodes (none = every monitored episode). */
  seriesId?: number;
  seasonNumber?: number;
  episodeIds?: number[];
  /** Searches from Wanted > Cutoff Unmet: grab only a better quality than the file. */
  qualityUpgradesOnly?: boolean;
  /** Missing's Search all with Available to download on: only the movies out on digital or disc. */
  availableOnly?: boolean;
}

export function useCommands() {
  return useQuery({ queryKey: ["commands"], queryFn: () => api<CommandInfo[]>("/command"), staleTime: 10_000 });
}

const covers = (ids: number[] | undefined, id: number | undefined) => id === undefined || !ids?.length || ids.includes(id);

/** Whether a command (optionally for one movie or series) is queued or running. */
export function useCommandRunning(name: CommandName, movieId?: number, seriesId?: number): boolean {
  const { data = [] } = useCommands();
  return data.some(
    (c) =>
      c.name === name &&
      (c.status === "queued" || c.status === "started") &&
      covers(c.body.movie_ids, movieId) &&
      covers(c.body.series_ids ?? (c.body.series_id != null ? [c.body.series_id] : undefined), seriesId),
  );
}

/** Whether an episode search for this episode (or this whole season) is queued or running. */
export function useEpisodeSearchRunning(seriesId: number, target: { episodeId: number } | { seasonNumber: number }): boolean {
  const { data = [] } = useCommands();
  return data.some((c) => {
    if (c.name !== "episode_search" || (c.status !== "queued" && c.status !== "started") || c.body.series_id !== seriesId) return false;
    const episodes = (c.body.episode_ids as number[] | undefined) ?? [];
    return "episodeId" in target ? episodes.includes(target.episodeId) : episodes.length === 0 && c.body.season_number === target.seasonNumber;
  });
}

export function upsertCommand(list: CommandInfo[] | undefined, command: CommandInfo): CommandInfo[] {
  const rest = (list ?? []).filter((c) => c.id !== command.id);
  return [command, ...rest].sort((a, b) => b.id - a.id).slice(0, 200);
}

/** A file's quality against its profile's cutoff (`cutoff_tier`): the pill's color, and what it means on hover. */
export const CUTOFF_TIER: Record<CutoffTier, { badge: "success" | "warning" | "destructive"; label: string }> = {
  met: { badge: "success", label: "Cutoff met" },
  source: { badge: "warning", label: "Cutoff resolution, lesser source" },
  resolution: { badge: "destructive", label: "Below the cutoff resolution" },
};

export function useRunCommand() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ name, movieIds, seriesIds, seriesId, seasonNumber, episodeIds, qualityUpgradesOnly, availableOnly }: CommandRequest) =>
      api<CommandInfo>("/command", {
        body: {
          name,
          movie_ids: movieIds ?? [],
          series_ids: seriesIds ?? [],
          series_id: seriesId,
          season_number: seasonNumber,
          episode_ids: episodeIds ?? [],
          ...(qualityUpgradesOnly ? { quality_upgrades_only: true } : {}),
          ...(availableOnly ? { available_only: true } : {}),
        },
      }),
    onSuccess: (command, { name }) => {
      qc.setQueryData<CommandInfo[]>(["commands"], (list) => upsertCommand(list, command));
      toast(`${COMMAND_LABEL[name]} started`);
    },
    onError: (e, { name }) => toast.error(`${COMMAND_LABEL[name]} failed`, { description: errorMessage(e) }),
  });
}

/** Library movies that have a download in the queue, by movie id. */
export function useQueuedMovies(): Map<number, QueueSnapshot["items"][number]> {
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  return useMemo(() => {
    const map = new Map<number, QueueSnapshot["items"][number]>();
    for (const item of queue?.items ?? []) {
      const id = item.tracked?.movie_id;
      if (id && item.tracked?.state !== "imported" && item.tracked?.state !== "failed" && item.tracked?.state !== "ignored") map.set(id, item);
    }
    return map;
  }, [queue]);
}

/** Series with a download in the queue (not yet imported, failed or ignored), by series id. */
export function useQueuedSeries(): Map<number, QueueSnapshot["items"][number]> {
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  return useMemo(() => {
    const map = new Map<number, QueueSnapshot["items"][number]>();
    for (const item of queue?.items ?? []) {
      const id = item.tracked?.series_id;
      if (id && item.tracked?.state !== "imported" && item.tracked?.state !== "failed" && item.tracked?.state !== "ignored") map.set(id, item);
    }
    return map;
  }, [queue]);
}

export type MovieStatusKind = "downloaded" | "upgrade" | "queued" | "missing" | "unmonitored" | "unavailable";

/** Radarr's poster status colors: downloaded, downloading, missing (monitored and available), unmonitored. */
export function movieStatus(movie: Movie, queued: boolean): { kind: MovieStatusKind; label: string } {
  if (queued) return { kind: "queued", label: "Downloading" };
  if (movie.has_file) {
    return movie.movie_file?.quality_cutoff_not_met && movie.monitored ? { kind: "upgrade", label: "Cutoff unmet" } : { kind: "downloaded", label: "Downloaded" };
  }
  if (!movie.monitored) return { kind: "unmonitored", label: "Unmonitored" };
  if (!movie.is_available) return { kind: "unavailable", label: "Not available yet" };
  return { kind: "missing", label: "Missing" };
}

export const STATUS_CLASS: Record<MovieStatusKind, { bar: string; badge: "success" | "warning" | "info" | "destructive" | "secondary" }> = {
  downloaded: { bar: "bg-success", badge: "success" },
  upgrade: { bar: "bg-warning", badge: "warning" },
  queued: { bar: "bg-info", badge: "info" },
  missing: { bar: "bg-destructive", badge: "destructive" },
  unmonitored: { bar: "bg-muted-foreground/40", badge: "secondary" },
  unavailable: { bar: "bg-muted-foreground/60", badge: "secondary" },
};

/** Where a movie can be watched today, from its release dates: "Streaming" (a digital release: what can be
 * downloaded), "On disc", "In theaters", "Coming to theaters" or "Announced". `date` is when that began (or begins);
 * `next` is the home release a movie in or coming to theaters has a date for. A movie TMDB has no home release date for
 * counts as out 90 days after theaters (Radarr's rule): "Likely streaming". `waiting`: in or coming to theaters, or
 * only announced, so not out to download until `next` (none: TBD). */
export interface ReleaseState {
  label: string;
  date: string | null;
  next: { label: string; date: string } | null;
  waiting?: boolean;
}

/** A movie's first home release, streaming or disc, among the dates TMDB has. */
export function firstHomeRelease(digital: string | null | undefined, disc: string | null | undefined): ReleaseState["next"] {
  const home = [digital, disc].filter((d): d is string => Boolean(d)).sort()[0] ?? null;
  return home === null ? null : { label: home === digital ? "Streaming" : "On disc", date: home };
}

export function releaseState(m: Pick<Movie, "status" | "in_cinemas" | "digital_release" | "physical_release">, today = new Date().toLocaleDateString("en-CA")): ReleaseState {
  const out = (d: string | null) => d !== null && d.slice(0, 10) <= today;
  const { digital_release: digital, physical_release: disc } = m;
  const next = firstHomeRelease(digital, disc);
  // out at home: since its first home release
  if (out(digital) && out(disc)) return { label: "Streaming and on disc", date: next?.date ?? null, next: null };
  if (out(digital)) return { label: "Streaming", date: digital, next: null };
  if (out(disc)) return { label: "On disc", date: disc, next: null };
  if (m.status === "released") return { label: "Likely streaming", date: m.in_cinemas, next: null };
  if (out(m.in_cinemas)) return { label: "In theaters", date: m.in_cinemas, next, waiting: true };
  if (m.in_cinemas) return { label: "Coming to theaters", date: m.in_cinemas, next, waiting: true };
  if (next) return { label: next.label === "Streaming" ? "Coming to streaming" : "Coming on disc", date: next.date, next: null };
  return { label: "Announced", date: null, next: null, waiting: true };
}

/** A release day as people say it: "Nov 12, 2026". */
export function releaseDay(day: string): string {
  return new Date(`${day.slice(0, 10)}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" });
}

/** When a movie that isn't out to download yet will be, and so downloaded: its first streaming or disc release
 * ("Streaming Nov 12, 2026"), or TBD while TMDB has neither date. */
export function homeReleaseLine(next: ReleaseState["next"]): string {
  return next ? `${next.label} ${releaseDay(next.date)}` : "Streaming or disc TBD";
}
