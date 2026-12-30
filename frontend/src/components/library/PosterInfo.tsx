import { SlidersHorizontal } from "lucide-react";
import { type ReactNode } from "react";
import { TRAY_HEIGHT } from "@/components/library/PosterBits";
import { CARD_TEXT_HEIGHT, POSTER_WIDTH } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger, Tooltip } from "@/components/ui/menus";
import { Checkbox } from "@/components/ui/misc";
import { usePreference } from "@/lib/preferences";
import { cn } from "@/lib/utils";

/** What the Movies and TV poster grids show under each poster besides the title and the year and content rating line
 * every card has (Radarr's poster options): IMDb's rating on that line (off unless turned on), and lines of their own.
 * And how big the posters are. Kept with the user (preferences), so it stays as they left it. Every card shows the same
 * lines, so the rows stay even. */
export interface InfoOption<K extends string> {
  key: K;
  label: string;
  /** Listed under "File details". */
  file?: boolean;
}

/** One line under a poster. */
export const INFO_LINE = 16;

export function infoHeight(lines: number): number {
  return lines ? lines * INFO_LINE + 4 : 0;
}

/** The lines an info choice takes. */
export function lineCount<K extends string>(options: readonly InfoOption<K>[], value: K[]): number {
  return options.filter((o) => value.includes(o.key)).length;
}

export function usePosterInfo<K extends string>(key: string, options: readonly InfoOption<K>[], defaults: K[] = []): [K[], (next: K[]) => void] {
  const known = (v: unknown): v is K[] => Array.isArray(v);
  const [saved, save] = usePreference<K[]>(key, defaults, known);
  const value = options.filter((o) => saved.includes(o.key)).map((o) => o.key);
  const set = (next: K[]) => save(options.filter((o) => next.includes(o.key)).map((o) => o.key));
  return [value, set];
}

export type PosterSize = "small" | "medium" | "large";

export const POSTER_SIZES: Record<PosterSize, { width: number; label: string }> = {
  small: { width: 124, label: "Small" },
  medium: { width: POSTER_WIDTH, label: "Medium" },
  large: { width: 200, label: "Large" },
};

export function usePosterSize(key: string): [PosterSize, (size: PosterSize) => void] {
  return usePreference<PosterSize>(key, "medium", (v): v is PosterSize => typeof v === "string" && v in POSTER_SIZES);
}

/** A library card's width: the poster's (its tray runs along the bottom). */
export function cardWidth(posterWidth: number): number {
  return posterWidth;
}

/** A library card's height at a poster width with this many info lines: the poster, its tray and the lines. */
export function cardHeight(posterWidth: number, lines: number): number {
  return Math.round(posterWidth * 1.5) + TRAY_HEIGHT + CARD_TEXT_HEIGHT + infoHeight(lines);
}

function Group({ title, children }: { title: string; children: ReactNode }) {
  return (
    <>
      <p className="px-2 pt-2 pb-1 text-xs font-medium text-muted-foreground">{title}</p>
      {children}
    </>
  );
}

export function PosterInfoMenu<K extends string>({
  options,
  value,
  onChange,
  size,
  onSize,
  imdb,
  onImdb,
  legend,
}: {
  options: readonly InfoOption<K>[];
  value: K[];
  onChange: (next: K[]) => void;
  size: PosterSize;
  onSize: (size: PosterSize) => void;
  imdb: boolean;
  onImdb: (on: boolean) => void;
  legend?: ReactNode;
}) {
  const row = (o: InfoOption<K>) => (
    <label key={o.key} className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
      <Checkbox checked={value.includes(o.key)} onCheckedChange={(on) => onChange(on ? [...value, o.key] : value.filter((k) => k !== o.key))} />
      {o.label}
    </label>
  );
  const files = options.filter((o) => o.file);
  return (
    <Popover>
      <Tooltip content="Poster options">
        <PopoverTrigger asChild>
          <Button variant="outline" size="icon-sm" aria-label="Poster options">
            <SlidersHorizontal />
          </Button>
        </PopoverTrigger>
      </Tooltip>
      <PopoverContent align="end" className="max-h-(--radix-popover-content-available-height) w-64 overflow-y-auto p-1.5">
        <p className="px-2 pt-1.5 pb-1.5 text-xs font-medium text-muted-foreground">Poster Size</p>
        <div role="radiogroup" aria-label="Poster size" className="mx-2 mb-1 flex rounded-lg bg-muted p-0.5">
          {(Object.keys(POSTER_SIZES) as PosterSize[]).map((s) => (
            <button
              key={s}
              type="button"
              role="radio"
              aria-checked={size === s}
              onClick={() => onSize(s)}
              className={cn("h-7 flex-1 rounded-md text-xs font-medium transition-colors", size === s ? "bg-thumb text-foreground" : "text-muted-foreground hover:text-foreground")}
            >
              {POSTER_SIZES[s].label}
            </button>
          ))}
        </div>
        <Group title="Under Each Poster">
          <label className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
            <Checkbox checked={imdb} onCheckedChange={(on) => onImdb(on === true)} />
            IMDb rating
          </label>
          {options.filter((o) => !o.file).map(row)}
        </Group>
        {files.length > 0 && <Group title="File Details">{files.map(row)}</Group>}
        {legend && (
          <>
            <div className="my-1.5 h-px bg-border" />
            <p className="px-2 pt-1 pb-1 text-xs font-medium text-muted-foreground">Marks Beside Each Poster</p>
            {legend}
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** The chosen lines under a poster: a short label and its value. */
export function InfoLines({ lines }: { lines: { key: string; label: ReactNode; value: ReactNode }[] }) {
  if (lines.length === 0) return null;
  return (
    <dl className="mt-1 text-xs" style={{ lineHeight: `${INFO_LINE}px` }}>
      {lines.map((line) => (
        <div key={line.key} className="flex items-center justify-center gap-1.5" style={{ height: INFO_LINE }}>
          <dt className="shrink-0 text-muted-foreground">{line.label}</dt>
          <dd className="min-w-0 truncate tabular-nums">{line.value}</dd>
        </div>
      ))}
    </dl>
  );
}

/** "Mar 4, 2024"; a bare date is a day, not midnight UTC. */
export function shortDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = /^\d{4}-\d{2}-\d{2}$/.test(value) ? new Date(`${value}T00:00:00`) : new Date(value);
  return Number.isNaN(date.getTime()) ? "—" : date.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
}

/** "5.1", "7.1", "2.0" from a channel count like 6 or 5.1. */
export function channels(value: number | null | undefined): string | null {
  if (value == null || value <= 0) return null;
  if (!Number.isInteger(value)) return value.toFixed(1);
  return value >= 3 ? `${value - 1}.1` : `${value}.0`;
}

/** A file's languages, short and without repeats ("ENG, FRE +2"). */
export function languageList(codes: string[] | null | undefined, max = 3): string {
  if (!codes?.length) return "—";
  const unique = [...new Set(codes.map((c) => c.toUpperCase().slice(0, 3)))];
  return unique.length > max ? `${unique.slice(0, max).join(", ")} +${unique.length - max}` : unique.join(", ");
}

/** "8.2 Mb/s" from bits a second. */
export function bitrate(bps: number | null | undefined): string | null {
  if (!bps) return null;
  return bps >= 1e6 ? `${(bps / 1e6).toFixed(1)} Mb/s` : `${Math.round(bps / 1e3)} kb/s`;
}
