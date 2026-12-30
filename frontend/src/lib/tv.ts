import { queryOptions, useQuery, useQueryClient, type QueryClient } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { fetchLibraryList, rowsOf } from "@/lib/libraryList";
import { rootFoldersQuery } from "@/lib/movies";
import type { Episode, MonitorOption, QualityProfile, QueueSnapshot, Series } from "@/lib/types";

/** Server state for the TV library. series.updated / command.updated events invalidate these keys. */

/** The series library: held with its version, and after a change only what changed is fetched (lib/libraryList). */
export function seriesListQuery(qc: QueryClient) {
  return queryOptions({ queryKey: ["series"], queryFn: () => fetchLibraryList<Series>(qc, ["series"], "/series"), staleTime: 10 * 60_000 });
}

export function useSeriesList() {
  const qc = useQueryClient();
  return useQuery({ ...seriesListQuery(qc), select: rowsOf<Series> });
}

/** One series with its episodes (also fetched ahead when a link to it is pointed at: lib/prefetch). */
export function seriesQuery(id: number) {
  return queryOptions({ queryKey: ["series", id], queryFn: () => api<Series>(`/series/${id}`) });
}

export function useSeries(id: number) {
  return useQuery({ ...seriesQuery(id), enabled: id > 0 });
}

export function useTvRootFolders() {
  return useQuery(rootFoldersQuery("tv"));
}

export function useTvProfiles() {
  return useQuery({
    queryKey: ["qualityprofiles"],
    queryFn: () => api<QualityProfile[]>("/qualityprofile"),
    staleTime: 10 * 60_000,
    select: (profiles) => profiles.filter((p) => p.media_type === "tv"),
  });
}

export const MONITOR_OPTIONS: { value: MonitorOption; label: string; hint: string }[] = [
  { value: "all", label: "All episodes", hint: "Everything except specials" },
  { value: "future", label: "Future episodes", hint: "Episodes that haven't aired yet" },
  { value: "missing", label: "Missing episodes", hint: "Episodes without files, plus future ones" },
  { value: "existing", label: "Existing episodes", hint: "Episodes that already have files" },
  { value: "recent", label: "Recent episodes", hint: "Aired in the last 90 days, plus future ones" },
  { value: "pilot", label: "Pilot episode", hint: "Only the first episode" },
  { value: "firstSeason", label: "First season", hint: "Every episode of the first season" },
  { value: "lastSeason", label: "Last season", hint: "Every episode of the latest season" },
  { value: "none", label: "None", hint: "Nothing is searched for automatically" },
];

export const SERIES_TYPES = [
  { value: "standard", label: "Standard", hint: "Episodes released with season and episode numbers (S01E05)" },
  { value: "daily", label: "Daily", hint: "Episodes released with an air date (2024-03-01)" },
];

/** Episodes with a download in the queue, by episode id. */
export function useQueuedEpisodes(): Map<number, QueueSnapshot["items"][number]> {
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const map = new Map<number, QueueSnapshot["items"][number]>();
  for (const item of queue?.items ?? []) {
    const state = item.tracked?.state;
    if (state === "imported" || state === "failed" || state === "ignored") continue;
    for (const e of item.tracked?.episodes ?? []) map.set(e.id, item);
  }
  return map;
}

/** S01E01-E03 for a run in one season, otherwise the codes joined (Sonarr's queue episode column). */
export function episodeLabel(episodes: Pick<Episode, "season_number" | "episode_number">[]): string {
  if (episodes.length === 0) return "";
  const sorted = [...episodes].sort((a, b) => a.season_number - b.season_number || a.episode_number - b.episode_number);
  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  if (sorted.length > 1 && sorted.every((e, i) => e.season_number === first.season_number && e.episode_number === first.episode_number + i)) {
    return `${episodeCode(first)}-E${String(last.episode_number).padStart(2, "0")}`;
  }
  return sorted.map(episodeCode).join(", ");
}

export function episodeCode(e: Pick<Episode, "season_number" | "episode_number">): string {
  return `S${String(e.season_number).padStart(2, "0")}E${String(e.episode_number).padStart(2, "0")}`;
}

/** A TMDB air date (a plain day, no time zone shift). */
export function formatAirDate(date: string | null): string {
  if (!date) return "TBA";
  return new Date(`${date}T00:00:00`).toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

export type EpisodeStatusKind = "downloaded" | "upgrade" | "queued" | "missing" | "unaired" | "unmonitored";

export function episodeStatus(e: Episode, queued: boolean, today = new Date().toISOString().slice(0, 10)): { kind: EpisodeStatusKind; label: string } {
  if (queued) return { kind: "queued", label: "Downloading" };
  if (e.has_file) return e.episode_file?.quality_cutoff_not_met && e.monitored ? { kind: "upgrade", label: e.episode_file?.quality?.quality.name ?? "Cutoff unmet" } : { kind: "downloaded", label: e.episode_file?.quality?.quality.name ?? "Downloaded" };
  if (!e.air_date || e.air_date > today) return { kind: "unaired", label: e.air_date ? "Unaired" : "TBA" };
  if (!e.monitored) return { kind: "unmonitored", label: "Unmonitored" };
  return { kind: "missing", label: "Missing" };
}
