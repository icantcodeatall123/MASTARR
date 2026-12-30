import type { MediaLinkTarget } from "@/components/titles/TitleCard";
/** Server Stats (Mastarr's addition, after Tautulli): types, the categories' names and colors, and Plex images. */

export type StatsCategory = "movies" | "tv" | "music" | "live" | "other";

/** Tautulli's TV, Movies, Music and Live TV, plus everything else Plex plays (photos, clips, home videos as clips). */
export const CATEGORIES: { key: StatsCategory; label: string; swatch: string }[] = [
  { key: "movies", label: "Movies", swatch: "bg-viz-movies" },
  { key: "tv", label: "TV", swatch: "bg-viz-tv" },
  { key: "music", label: "Music", swatch: "bg-viz-music" },
  { key: "live", label: "Live TV", swatch: "bg-viz-live" },
  { key: "other", label: "Other", swatch: "bg-viz-other" },
];

export const PERIODS = [
  { value: "7", label: "7 days" },
  { value: "30", label: "30 days" },
  { value: "90", label: "90 days" },
  { value: "365", label: "1 year" },
  { value: "0", label: "All time" },
];

export interface StatsUser {
  id: number;
  /** The name you gave them (Server Stats > Users), else Plex's. */
  name: string;
  /** Plex's name for the account. */
  plex_name?: string;
  thumb: string | null;
}

export interface NowPlaying {
  session_key: string;
  /** What Plex needs to stop the stream. */
  session_id: string | null;
  rating_key: string;
  media_type: string;
  /** Episodes of this show in a row in this sitting, this one included (Settings > Extras: "Are you still watching?"). */
  binge?: number | null;
  category: StatsCategory;
  live: boolean;
  title: string;
  grandparent_title: string | null;
  parent_title: string | null;
  season: number | null;
  episode: number | null;
  year: number | null;
  thumb: string | null;
  library: string | null;
  /** The movie's or show's page, when Mastarr can place it. */
  link?: MediaLinkTarget | null;
  duration: number;
  view_offset: number;
  progress: number;
  state: "playing" | "paused" | "buffering" | string;
  user: StatsUser;
  player: { title: string; product: string; platform: string; device: string; ip: string; location: string; local: boolean; relayed: boolean; secure: boolean | null };
  decision: "direct play" | "copy" | "transcode";
  video_decision: string | null;
  audio_decision: string | null;
  subtitle_decision: string | null;
  source: { resolution: string | null; container: string | null; video_codec: string | null; audio_codec: string | null; bitrate: number | null };
  stream: { resolution: string | null; container: string | null; video_codec: string | null; audio_codec: string | null; bitrate: number | null };
  transcode: { speed: number; progress: number; throttled: boolean; hardware: boolean; hw_decoding?: boolean; hw_encoding?: boolean } | null;
  subtitle_codec?: string | null;
  /** Why it isn't played as it is (Mastarr: read off the file and what's sent). */
  why?: string[];
  bandwidth: number | null;
}

export interface Activity {
  configured: boolean;
  error: string | null;
  sessions: NowPlaying[];
  summary: { streams: number; direct_plays: number; direct_streams: number; transcodes: number; bandwidth: number; lan_bandwidth: number; wan_bandwidth: number };
}

export interface TopItem {
  title: string;
  plays: number;
  users: number;
  watch_ms: number;
  thumb: string | null;
  last_played: string | null;
  link?: MediaLinkTarget | null;
}

export type TimelineBucket = { key: string } & Record<StatsCategory, number>;

export interface Overview {
  days: number;
  totals: Record<StatsCategory, { plays: number; watch_ms: number }>;
  plays: number;
  watch_ms: number;
  users_active: number;
  timeline: { unit: "day" | "month"; buckets: TimelineBucket[] };
  weekdays: number[];
  hours: number[];
  top_movies: TopItem[];
  top_shows: TopItem[];
  top_artists: TopItem[];
  top_other: TopItem[];
  top_users: (StatsUser & { plays: number; watch_ms: number })[];
  platforms: { name: string; plays: number }[];
  libraries: { id: number | null; name: string; type: string | null; plays: number; watch_ms: number }[];
  stream_types: Record<"direct play" | "copy" | "transcode", number>;
  streams_recorded: number;
  history_since: string | null;
}

export interface Play {
  id: number;
  viewed_at: string;
  user: StatsUser;
  media_type: string;
  category: StatsCategory;
  title: string;
  grandparent_title: string | null;
  parent_title: string | null;
  season: number | null;
  episode: number | null;
  thumb: string | null;
  duration: number | null;
  device: string | null;
  platform: string | null;
  library: string | null;
  link?: MediaLinkTarget | null;
  /** How it streamed, from the stream Mastarr recorded for it (none from before the recorder, or when it was off). */
  stream?: PlayStream | null;
}

export type StreamDecision = "direct play" | "copy" | "transcode";

export interface PlayStream {
  decision: StreamDecision;
  video_decision: string | null;
  audio_decision: string | null;
  source_resolution: string | null;
  stream_resolution: string | null;
  bandwidth: number | null;
  player: string;
  product: string;
  location: string;
}

export interface StatsUserRow extends StatsUser {
  /** The Mastarr user behind the Plex account (their requests), when there is one. */
  user_id: number | null;
  plays: number;
  watch_ms: number;
  plays_all_time: number;
  categories: Record<StatsCategory, number>;
  last: Play | null;
  platform: string | null;
  /** Plays in the period by how they streamed (the ones Mastarr recorded the stream of). */
  streams: Record<StreamDecision, number>;
}

/** A Plex library image through Mastarr (the Plex token stays on the server), resized by Plex. */
export function plexImage(path: string | null | undefined, width = 150, height = 225): string | undefined {
  if (!path) return undefined;
  return `/api/v1/serverstats/image?path=${encodeURIComponent(path)}&width=${width}&height=${height}`;
}

/** "1,234 h" or "45 min": watch time. */
export function watchTime(ms: number | null | undefined): string {
  const minutes = Math.round((ms ?? 0) / 60_000);
  if (minutes < 60) return `${minutes} min`;
  const hours = minutes / 60;
  return `${hours >= 100 ? Math.round(hours).toLocaleString() : hours.toFixed(1)} h`;
}

/** "12.4 Mbps" from kbps. */
export function bandwidth(kbps: number | null | undefined): string {
  if (!kbps) return "0 Mbps";
  return kbps >= 1000 ? `${(kbps / 1000).toFixed(1)} Mbps` : `${kbps} kbps`;
}

/** "Breaking Bad · S01E03 · Pilot", "An Artist · Song", or the title. */
export function playTitle(p: { media_type: string; title: string; grandparent_title: string | null; season: number | null; episode: number | null }): { primary: string; secondary: string | null } {
  if (p.media_type === "episode" && p.grandparent_title) {
    const code = p.season != null && p.episode != null ? `S${String(p.season).padStart(2, "0")}E${String(p.episode).padStart(2, "0")} · ` : "";
    return { primary: p.grandparent_title, secondary: `${code}${p.title}` };
  }
  if (p.media_type === "track" && p.grandparent_title) return { primary: p.title, secondary: p.grandparent_title };
  return { primary: p.title, secondary: null };
}

export const DECISION_LABEL: Record<string, string> = { "direct play": "Direct Play", copy: "Direct Stream", transcode: "Transcode" };

/** Server Stats > Users' awards (Settings > Extras). */
export interface Superlative {
  id: "night_owl" | "completionist" | "serial_starter" | "comfort_rewatcher" | "dozer";
  title: string;
  description: string;
  user: { id: number; name: string; thumb: string | null };
  value: string;
}

/** "Are you still watching?" from this episode of a sitting. */
export const STILL_WATCHING = 6;
