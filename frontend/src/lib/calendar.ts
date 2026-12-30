import type { CalendarEvent } from "@/lib/types";

/** The spec's calendar colors. */
export type CalendarStatus = "downloaded" | "downloading" | "missing" | "onAir" | "unaired" | "unmonitored" | "requested";

export const STATUS_STYLE: Record<CalendarStatus, { label: string; chip: string; dot: string }> = {
  downloaded: { label: "Downloaded", chip: "border-success bg-success/12", dot: "bg-success" },
  downloading: { label: "Downloading", chip: "border-info bg-info/12", dot: "bg-info" },
  missing: { label: "Aired, missing", chip: "border-destructive bg-destructive/12", dot: "bg-destructive" },
  onAir: { label: "On air", chip: "border-warning bg-warning/15", dot: "bg-warning" },
  unaired: { label: "Unaired", chip: "border-primary bg-primary/10", dot: "bg-primary" },
  unmonitored: { label: "Unmonitored", chip: "border-muted-foreground/50 bg-muted text-muted-foreground", dot: "bg-muted-foreground/60" },
  requested: { label: "Requested, pending", chip: "border-dashed border-primary bg-transparent", dot: "border border-primary bg-transparent" },
};

export const RELEASE_LABEL = { cinemas: "In theaters", digital: "Digital", physical: "Physical" } as const;

/**
 * Radarr's and Sonarr's getStatusStyle. Movies: downloading, then the file (monitored or not), then available
 * ("missing") or not yet ("unaired"). Episodes: the file, downloading, unmonitored, on air, aired, unaired.
 */
export function calendarStatus(e: CalendarEvent, downloading: boolean, now = new Date()): CalendarStatus {
  if (e.requested) return "requested";
  if (e.kind === "movie") {
    if (downloading) return "downloading";
    if (e.has_file) return e.monitored ? "downloaded" : "unmonitored";
    if (!e.monitored) return "unmonitored";
    return e.is_available ? "missing" : "unaired";
  }
  if (e.has_file) return "downloaded";
  if (downloading) return "downloading";
  if (!e.monitored) return "unmonitored";
  const start = eventStart(e);
  const end = e.end ? new Date(e.end) : new Date(start.getTime() + (e.all_day ? 86_400_000 : 0));
  if (!e.all_day && now >= start && now < end) return "onAir";
  return end <= now ? "missing" : "unaired";
}

/** All-day events are local days; timed ones are UTC instants shown in the browser's time zone. */
export function eventStart(e: CalendarEvent): Date {
  return e.all_day ? new Date(`${e.start.slice(0, 10)}T00:00:00`) : new Date(e.start);
}

export function eventSubtitle(e: CalendarEvent): string {
  if (e.kind === "movie") return RELEASE_LABEL[e.release_type];
  const code = `S${String(e.season_number).padStart(2, "0")}E${String(e.episode_number).padStart(2, "0")}`;
  return e.series_type === "daily" ? (e.episode_title ?? code) : code;
}
