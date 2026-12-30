import { type ClassValue, clsx } from "clsx";
import { twMerge } from "tailwind-merge";

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

const rtf = new Intl.RelativeTimeFormat(undefined, { numeric: "auto" });
const UNITS: [Intl.RelativeTimeFormatUnit, number][] = [
  ["year", 365 * 24 * 3600],
  ["month", 30 * 24 * 3600],
  ["week", 7 * 24 * 3600],
  ["day", 24 * 3600],
  ["hour", 3600],
  ["minute", 60],
  ["second", 1],
];

/** Capital first letters for a header built from lowercase words ("3 movies" -> "3 Movies"). */
export function capitalized(text: string): string {
  return text.replace(/(^|\s)(\p{Ll})/gu, (_, space: string, letter: string) => space + letter.toUpperCase());
}

export function relativeTime(value: string | Date | null | undefined): string {
  if (!value) return "Never";
  const date = typeof value === "string" ? new Date(value) : value;
  const diff = (date.getTime() - Date.now()) / 1000;
  for (const [unit, seconds] of UNITS) {
    if (Math.abs(diff) >= seconds || unit === "second") {
      return rtf.format(Math.round(diff / seconds), unit);
    }
  }
  return "";
}

export function formatDateTime(value: string | Date | null | undefined): string {
  if (!value) return "";
  const date = typeof value === "string" ? new Date(value) : value;
  return date.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

export function formatInterval(seconds: number | null): string {
  if (!seconds) return "Off";
  if (seconds % 86400 === 0) return seconds === 86400 ? "Daily" : `Every ${seconds / 86400} days`;
  if (seconds % 3600 === 0) return seconds === 3600 ? "Hourly" : `Every ${seconds / 3600} hours`;
  if (seconds % 60 === 0) return `Every ${seconds / 60} min`;
  return `Every ${seconds}s`;
}

export function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return "";
  if (ms < 1000) return `${ms} ms`;
  const s = ms / 1000;
  if (s < 60) return `${s.toFixed(1)} s`;
  return `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
}

export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  if (parts.length === 1) return parts[0].slice(0, 2).toUpperCase();
  return (parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

/** Decimal units (1 GB = 1,000 MB), as drive makers and the Dashboard count them; one unit system everywhere. */
export function formatBytes(bytes: number | null | undefined): string {
  if (bytes == null || bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB", "TB"];
  const i = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1000)));
  const value = bytes / 1000 ** i;
  return `${value >= 100 || i === 0 ? value.toFixed(0) : value.toFixed(1)} ${units[i]}`;
}

/** Release age the way Radarr's interactive search shows it (minutes, hours, then days). */
export function formatAge(hours: number): string {
  if (hours < 1) return `${Math.max(1, Math.round(hours * 60))} min`;
  if (hours < 48) return `${Math.round(hours)} h`;
  const days = Math.floor(hours / 24);
  return days === 1 ? "1 day" : `${days} days`;
}

export function formatSpeed(bytesPerSecond: number | null | undefined): string {
  if (!bytesPerSecond) return "0 B/s";
  return `${formatBytes(bytesPerSecond)}/s`;
}

/** Remaining time like qBittorrent: 2h 05m, 4m 10s, 30s. */
export function formatEta(seconds: number | null | undefined): string {
  if (seconds == null) return "∞";
  if (seconds <= 0) return "Done";
  const d = Math.floor(seconds / 86400);
  const h = Math.floor((seconds % 86400) / 3600);
  const m = Math.floor((seconds % 3600) / 60);
  const s = Math.floor(seconds % 60);
  if (d > 0) return `${d}d ${h}h`;
  if (h > 0) return `${h}h ${String(m).padStart(2, "0")}m`;
  if (m > 0) return `${m}m ${String(s).padStart(2, "0")}s`;
  return `${s}s`;
}

/** Sorting text: one Intl.Collator (localeCompare builds a new one on every call, thousands of times per sort). */
export const compareText = new Intl.Collator().compare;
/** The same with numbers in order (2 before 10) and case ignored. */
export const compareNatural = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" }).compare;
/** ISO dates and other plain strings compared as they are. */
export function compareRaw(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

let measure: CanvasRenderingContext2D | null | undefined;

/** px: how wide the widest of `texts` is in the page's font (`size` px, `weight`), plus `pad`, between `min` and `max`.
 * Virtualised tables size a column to its longest value with it, since their rows can't share a grid's columns. */
export function textWidth(texts: Iterable<string>, { size = 14, weight = 400, pad = 0, min = 0, max = 360 }: { size?: number; weight?: number; pad?: number; min?: number; max?: number } = {}): number {
  measure ??= typeof document === "undefined" ? null : document.createElement("canvas").getContext("2d");
  if (!measure) return min;
  measure.font = `${weight} ${size}px ${getComputedStyle(document.body).fontFamily}`;
  let widest = 0;
  for (const text of texts) widest = Math.max(widest, measure.measureText(text).width);
  return Math.round(Math.min(max, Math.max(min, Math.ceil(widest) + pad)));
}
