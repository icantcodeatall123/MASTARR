import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowRight, Pause } from "lucide-react";
import { Link } from "react-router";
import { Poster } from "@/components/titles/TitleBits";
import { Skeleton } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { tmdbImage } from "@/lib/images";
import { posterImage } from "@/lib/posters";
import { formatBits } from "@/lib/throughput";
import { episodeLabel } from "@/lib/tv";
import type { LibraryPosterArt, QueueItem, QueueSnapshot } from "@/lib/types";
import { cn, formatEta } from "@/lib/utils";
import { pairedRow } from "./NowPlaying";

/** The Live tile's Downloading Now, under Now Playing: what the download client is working on, with the library
 * title's poster (`/dashboard/titles`), how far along, the speed and time left (live: the queue arrives over SSE).
 * Activity > Queue has the rest. */

interface TitleInfo {
  tmdb_id: number;
  title: string;
  year: number;
  poster_path: string | null;
  poster_art: LibraryPosterArt | null;
}

const SHOWN = 6;

function libraryKey(item: QueueItem): string | null {
  const t = item.tracked;
  if (t?.movie_id) return `movie:${t.movie_id}`;
  if (t?.series_id) return `tv:${t.series_id}`;
  return null;
}

function DownloadRow({ item, info, pair }: { item: QueueItem; info: TitleInfo | undefined; pair: boolean }) {
  const t = item.tracked;
  const key = libraryKey(item);
  const mediaType = key?.startsWith("tv:") || item.media_type === "tv" ? "tv" : "movie";
  const title = info?.title ?? t?.series_title ?? t?.movie_title ?? item.grab?.title ?? item.title;
  const detail = t?.episodes?.length ? episodeLabel(t.episodes) : (item.grab?.quality?.quality.name ?? null);
  const paused = item.status === "paused";
  const pct = Math.round(item.progress * 100);
  const state = paused ? "Paused" : item.download_speed > 0 ? formatBits(item.download_speed) : item.status === "queued" ? "Queued" : "Waiting";
  const backdrop = tmdbImage(info?.poster_path, "w92");
  const poster = <Poster path={info?.poster_path} image={info?.poster_art ? posterImage(info.poster_art, 150) : null} title={title} mediaType={mediaType} size="w92" className="w-10 rounded" />;
  const to = key ? `/${mediaType === "tv" ? "tv" : "movies"}/${key.split(":")[1]}` : null;
  return (
    <li className={cn("relative isolate flex items-center gap-3.5 overflow-hidden px-5 py-3", pairedRow(pair))}>
      {backdrop && <img src={backdrop} alt="" aria-hidden className="absolute inset-0 -z-10 size-full scale-125 object-cover opacity-[0.16] blur-2xl" />}
      {to ? (
        <Link to={to} className="shrink-0">
          {poster}
        </Link>
      ) : (
        <span className="shrink-0">{poster}</span>
      )}
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-3">
          {to ? (
            <Link to={to} className="min-w-0 flex-1 truncate text-sm font-medium hover:underline" title={item.title}>
              {title}
            </Link>
          ) : (
            <p className="min-w-0 flex-1 truncate text-sm font-medium" title={item.title}>
              {title}
            </p>
          )}
          <span className="shrink-0 text-sm font-medium tabular-nums">{pct}%</span>
        </div>
        <p className="mt-0.5 flex items-center gap-1.5 truncate text-xs text-muted-foreground tabular-nums">
          {paused && <Pause className="size-3 shrink-0" aria-hidden />}
          {[detail, state, !paused && item.remaining_time ? formatEta(item.remaining_time) : null].filter(Boolean).join(" · ")}
        </p>
        <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-secondary" aria-hidden>
          <div
            className={cn("h-full origin-left rounded-full transition-transform duration-700", paused ? "bg-muted-foreground" : "bg-primary")}
            style={{ transform: `scaleX(${item.progress})` }}
          />
        </div>
      </div>
    </li>
  );
}

export function DownloadingNow() {
  const { data, isLoading } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const active = (data?.items ?? []).filter((i) => i.status !== "completed" && i.status !== "failed");
  const shown = [...active].sort((a, b) => (b.download_speed > 0 ? 1 : 0) - (a.download_speed > 0 ? 1 : 0) || b.progress - a.progress).slice(0, SHOWN);
  const speed = active.reduce((sum, i) => sum + i.download_speed, 0);
  const keys = [...new Set(shown.map(libraryKey).filter((k): k is string => k !== null))].sort();
  const ids = (type: string) =>
    keys
      .filter((k) => k.startsWith(`${type}:`))
      .map((k) => k.split(":")[1])
      .join(",");
  const movie = ids("movie");
  const tv = ids("tv");
  const { data: titles } = useQuery({
    queryKey: ["dashboard", "titles", movie, tv],
    queryFn: () => api<Record<string, TitleInfo>>(`/dashboard/titles?movie=${movie}&tv=${tv}`),
    enabled: keys.length > 0,
    staleTime: 10 * 60_000,
    placeholderData: keepPreviousData,
  });
  const pair = shown.length > 1;
  return (
    <div className="relative border-t" aria-label="Downloading Now">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3">
        <h3 className="flex items-center gap-2 text-[15px] font-medium">
          <ArrowDown className="size-4 text-muted-foreground" aria-hidden />
          Downloading Now
        </h3>
        {active.length > 0 ? (
          <span className="text-sm text-muted-foreground tabular-nums">{speed > 0 ? `${active.length} in the queue · ${formatBits(speed)}` : `${active.length} in the queue`}</span>
        ) : (
          !isLoading && <span className="text-sm text-muted-foreground">Nothing downloading</span>
        )}
        <Link to="/activity/queue" className="ml-auto flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-primary">
          {active.length > SHOWN ? `${active.length - SHOWN} more` : "Queue"} <ArrowRight className="size-3.5" />
        </Link>
      </div>
      {isLoading ? (
        <div className="grid gap-3 px-5 pb-5 xl:grid-cols-2">
          <Skeleton className="h-16 rounded-lg" />
          <Skeleton className="h-16 rounded-lg" />
        </div>
      ) : (
        shown.length > 0 && (
          <ul className={cn("grid border-t", pair && "xl:grid-cols-2")}>
            {shown.map((item) => (
              <DownloadRow key={item.download_id} item={item} info={titles?.[libraryKey(item) ?? ""]} pair={pair} />
            ))}
          </ul>
        )
      )}
    </div>
  );
}
