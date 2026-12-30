import { useQuery } from "@tanstack/react-query";
import { ArrowRight, Ban, CircleAlert, FolderInput, Inbox, Snail, TriangleAlert, Unplug } from "lucide-react";
import { type ReactNode, useMemo } from "react";
import { Link } from "react-router";
import { useHealth } from "@/components/layout/Sidebar";
import { Poster } from "@/components/titles/TitleBits";
import { titlePath } from "@/components/titles/TitleCard";
import { Card, Skeleton, UserAvatar } from "@/components/ui/misc";
import { ColumnBars } from "@/components/viz";
import { api } from "@/lib/api";
import { posterImage } from "@/lib/posters";
import { useRequestCounts } from "@/lib/requests";
import { type Overview, watchTime } from "@/lib/serverstats";
import type { DiscoverCard, LibraryPosterArt, MediaType, QueueSnapshot } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { parts, target, useNow, what } from "@/pages/calendar/Countdowns";
import { PlexPoster } from "@/pages/stats/ServerStatsPages";

/** The dashboard's smaller panels: what needs attention, Downloading Soon, Recently Added, this week on Plex and the
 * Wanted totals (drives and library growth are in `Library.tsx`). */

/** A dashboard card: a section title, an optional link to the page it summarizes, then the body. */
export function Panel({ title, to, action, className, children }: { title: string; to?: string; action?: string; className?: string; children: ReactNode }) {
  return (
    <Card className={cn("flex min-w-0 flex-col gap-4 p-5", className)}>
      <div className="flex items-center gap-3">
        <h2 className="mr-auto text-[19px] font-medium">{title}</h2>
        {to && (
          <Link to={to} className="flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-primary">
            {action ?? "See all"} <ArrowRight className="size-3.5" />
          </Link>
        )}
      </div>
      {children}
    </Card>
  );
}

// -- needs attention ---------------------------------------------------------------------------------------------------

const OFFLINE_SOURCES = new Set(["OfflineDriveCheck", "NasCheck"]);

/** One strip of counts that each open their page, shown only while something needs you: drives offline, other health
 * problems, stalled or failed downloads, downloads waiting for a manual import, requests waiting for approval. */
export function AttentionStrip() {
  const { data: health } = useHealth(true);
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const { data: counts } = useRequestCounts(true);
  const problems = (health ?? []).filter((h) => h.type === "warning" || h.type === "error");
  const items = queue?.items ?? [];
  const offline = problems.filter((h) => OFFLINE_SOURCES.has(h.source)).length;
  const failed = items.filter((i) => i.status === "failed" || i.tracked?.state === "failed" || i.tracked?.state === "failedPending").length;
  const stalled = items.filter((i) => i.flag && i.flag.kind !== "slow").length;
  const blocked = items.filter((i) => i.tracked?.state === "importBlocked").length;
  const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;
  const chips = [
    { n: offline, label: plural(offline, "drive offline", "drives offline"), to: "/system/status", icon: Unplug, tone: "bg-destructive/15 text-destructive" },
    { n: problems.length - offline, label: plural(problems.length - offline, "health warning", "health warnings"), to: "/system/status", icon: TriangleAlert, tone: "bg-warning/15 text-warning" },
    { n: failed, label: plural(failed, "failed download", "failed downloads"), to: "/activity/queue", icon: Ban, tone: "bg-destructive/15 text-destructive" },
    { n: stalled, label: plural(stalled, "stalled download", "stalled downloads"), to: "/activity/queue", icon: Snail, tone: "bg-warning/15 text-warning" },
    { n: blocked, label: plural(blocked, "download needs a manual import", "downloads need a manual import"), to: "/activity/queue", icon: FolderInput, tone: "bg-warning/15 text-warning" },
    { n: counts?.pending ?? 0, label: plural(counts?.pending ?? 0, "request to approve", "requests to approve"), to: "/requests?filter=pending", icon: Inbox, tone: "bg-success/15 text-success" },
  ].filter((c) => c.n > 0);
  if (chips.length === 0) return null;
  return (
    <section aria-label="Needs attention" className="flex flex-wrap items-center gap-2">
      <CircleAlert className="mr-1 size-5 text-muted-foreground" aria-hidden />
      {chips.map((c) => (
        <Link key={c.label} to={c.to} className={cn("inline-flex h-8 items-center gap-1.5 rounded-lg px-3 text-[13px] font-medium tabular-nums transition-opacity hover:opacity-80", c.tone)}>
          <c.icon className="size-4" />
          {c.label}
        </Link>
      ))}
    </section>
  );
}

// -- Downloading Soon --------------------------------------------------------------------------------------------------

const SOON = 6;

/** Ticks by itself, so only the digits render again each second, not the panel. */
function Countdown({ at }: { at: number }) {
  const now = useNow();
  if (at <= now) return <span className="shrink-0 text-xs font-medium text-primary">Out now</span>;
  const [days, hours, minutes, seconds] = parts(at - now);
  const shown = days[0] === "0" ? [hours, minutes, seconds] : [days, hours, minutes];
  return (
    <span className="flex gap-2" role="timer" aria-label={parts(at - now).map(([v, u]) => `${v} ${u}`).join(" ")}>
      {shown.map(([value, unit]) => (
        <span key={unit} className="flex w-7 flex-col items-center">
          <span className="text-base leading-none font-medium tabular-nums">{value}</span>
          <span className="text-[10px] text-muted-foreground uppercase">{unit}</span>
        </span>
      ))}
    </span>
  );
}

/** What's about to arrive (Discover's Downloading Soon): the next few titles you're waiting on, counting down to the
 * second, and the ones already downloading with their progress. */
export function DownloadingSoonPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["discover", "coming-soon"], queryFn: () => api<DiscoverCard[]>("/discover/coming-soon"), staleTime: 10 * 60_000 });
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const now = useNow(60_000); // the order only; each countdown keeps its own second
  const next = useMemo(() => {
    const progress = (c: DiscoverCard) =>
      queue?.items.find((q) => q.tracked && (c.media_type === "movie" ? q.tracked.movie_id === c.library_id : q.tracked.series_id === c.library_id))?.progress;
    return (data ?? [])
      .map((card) => ({ card, at: target(card) ?? now, progress: progress(card) }))
      .sort((a, b) => (a.progress !== undefined ? 0 : 1) - (b.progress !== undefined ? 0 : 1) || a.at - b.at)
      .slice(0, SOON);
  }, [data, queue, now]);
  return (
    <Panel title="Downloading Soon" to="/calendar" action="Calendar" className={className}>
      {isLoading ? (
        <Skeleton className="h-56 rounded-xl" />
      ) : next.length === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing on its way.</p>
      ) : (
        <ul className="-my-1 flex flex-col">
          {next.map(({ card, at, progress: p }) => (
            <li key={`${card.media_type}-${card.tmdb_id}`}>
              <Link to={titlePath(card, true)} className="group flex items-center gap-3 rounded-lg py-1.5">
                <Poster path={card.poster_path} title={card.title} mediaType={card.media_type} size="w92" className="w-9 rounded" />
                <div className="min-w-0 flex-1">
                  <p className="truncate text-sm font-medium group-hover:text-primary">{card.title}</p>
                  <p className="truncate text-xs text-muted-foreground">{what(card)}</p>
                  {p !== undefined && (
                    <div className="mt-1 h-1 overflow-hidden rounded-full bg-secondary" aria-hidden>
                      <div className="h-full rounded-full bg-info" style={{ width: `${Math.round(p * 100)}%` }} />
                    </div>
                  )}
                </div>
                {p !== undefined ? (
                  <span className="shrink-0 text-sm font-medium text-info tabular-nums">{Math.round(p * 100)}%</span>
                ) : (
                  <Countdown at={at} />
                )}
              </Link>
            </li>
          ))}
        </ul>
      )}
    </Panel>
  );
}

// -- Recently Added ----------------------------------------------------------------------------------------------------

interface RecentCard {
  media_type: MediaType;
  id: number;
  tmdb_id: number;
  title: string;
  year: number;
  poster_path: string | null;
  poster_art: LibraryPosterArt | null;
  date: string;
  quality: string | null;
  episodes: string[];
}

function episodesLine(episodes: string[]): string | null {
  if (episodes.length === 0) return null;
  if (episodes.length === 1) return episodes[0];
  return `${episodes.length} episodes`;
}

/** What downloads brought in new lately, newest first; upgrades aren't new (Activity > History has every import). */
export function RecentlyAddedPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", "recent"], queryFn: () => api<RecentCard[]>("/dashboard/recent"), staleTime: 60_000 });
  return (
    <Panel title="Recently Added" to="/activity/history" action="History" className={className}>
      {isLoading ? (
        <Skeleton className="h-56 rounded-xl" />
      ) : !data?.length ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing imported yet.</p>
      ) : (
        <div className="-mx-1 flex gap-3 overflow-x-auto px-1 pb-1 scrollbar-none">
          {data.map((c) => (
            <Link key={`${c.media_type}-${c.id}`} to={`/${c.media_type === "movie" ? "movies" : "tv"}/${c.id}`} className="group flex w-[104px] shrink-0 flex-col gap-1 text-center">
              <Poster path={c.poster_path} image={c.poster_art ? posterImage(c.poster_art, 300) : null} title={c.title} mediaType={c.media_type} size="w185" className="w-full" highlight />
              <p className="mt-0.5 truncate text-xs font-medium group-hover:text-primary" title={c.title}>
                {c.title}
              </p>
              <p className="truncate text-[11px] text-muted-foreground">
                {episodesLine(c.episodes) ?? c.quality ?? ""}
              </p>
              <p className="text-[11px] text-muted-foreground tabular-nums">{relativeTime(c.date)}</p>
            </Link>
          ))}
        </div>
      )}
    </Panel>
  );
}

// -- this week on Plex -------------------------------------------------------------------------------------------------

function Big({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="text-2xl leading-tight font-medium tabular-nums">{value}</dd>
    </div>
  );
}

/** The last seven days of Server Stats: plays, hours watched and people, plays a day, the most watched title and the
 * most active person. */
export function PlexWeekPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["serverstats", "overview", "7"], queryFn: () => api<Overview>("/serverstats/overview?days=7"), staleTime: 5 * 60_000 });
  const days = (data?.timeline.buckets ?? []).slice(-7).map((b) => ({ key: b.key, plays: b.movies + b.tv + b.music + b.live + b.other }));
  const top = [...(data?.top_movies ?? []).slice(0, 1), ...(data?.top_shows ?? []).slice(0, 1)].sort((a, b) => b.plays - a.plays)[0];
  const person = data?.top_users[0];
  return (
    <Panel title="This Week on Plex" to="/stats/overview" action="Viewers" className={className}>
      {isLoading ? (
        <Skeleton className="h-56 rounded-xl" />
      ) : !data || data.plays === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing watched this week.</p>
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-3">
            <Big label="Plays" value={data.plays.toLocaleString()} />
            <Big label="Watched" value={watchTime(data.watch_ms)} />
            <Big label="People" value={String(data.users_active)} />
          </dl>
          <ColumnBars
            data={days.map((d) => ({ ...d, day: new Date(`${d.key}T12:00:00`).toLocaleDateString(undefined, { weekday: "short" }), long: new Date(`${d.key}T12:00:00`).toLocaleDateString(undefined, { weekday: "long" }) }))}
            xKey="day"
            series={[{ key: "plays", label: "Plays", color: "var(--viz-quiet-2)" }]}
            title={(row) => String(row.long)}
            height={96}
            maxLabels={7}
            ariaLabel={`Plays a day: ${days.map((d) => d.plays).join(", ")}`}
          />
          <div className="flex flex-col gap-2.5">
            {top && (
              <div className="flex items-center gap-3">
                <PlexPoster path={top.thumb} title={top.title} className="w-8" />
                <div className="min-w-0 text-sm">
                  <p className="text-xs text-muted-foreground">Most watched</p>
                  <p className="truncate font-medium">{top.title}</p>
                </div>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">{top.plays} play{top.plays === 1 ? "" : "s"}</span>
              </div>
            )}
            {person && (
              <div className="flex items-center gap-3">
                <UserAvatar name={person.name} src={person.thumb} className="size-8" />
                <div className="min-w-0 text-sm">
                  <p className="text-xs text-muted-foreground">Most active</p>
                  <p className="truncate font-medium">{person.name}</p>
                </div>
                <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">{watchTime(person.watch_ms)}</span>
              </div>
            )}
          </div>
        </>
      )}
    </Panel>
  );
}

// -- Wanted ------------------------------------------------------------------------------------------------------------

type WantedTotals = Record<MediaType, { missing: number; cutoff: number; stopped: number }>;

/** Wanted's totals for movies and episodes: missing, below the cutoff, and the upgrades the search gave up on. */
export function WantedPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["wanted", "totals"], queryFn: () => api<WantedTotals>("/dashboard/wanted"), staleTime: 60_000 });
  const rows: { key: keyof WantedTotals["movie"]; label: string; page: string; tone: string }[] = [
    { key: "missing", label: "Missing", page: "/wanted/missing", tone: "text-destructive" },
    { key: "cutoff", label: "Below the cutoff", page: "/wanted/cutoff", tone: "text-warning" },
    { key: "stopped", label: "Upgrade search gave up", page: "/wanted/cutoff", tone: "text-destructive" },
  ];
  const cell = (media: MediaType, row: (typeof rows)[number]) => {
    const n = data?.[media][row.key] ?? 0;
    return (
      <Link to={`${row.page}${media === "tv" ? "?media=tv" : ""}`} className={cn("text-right text-lg font-medium tabular-nums hover:underline", n > 0 ? row.tone : "text-muted-foreground")}>
        {n.toLocaleString()}
      </Link>
    );
  };
  return (
    <Panel title="Wanted" to="/wanted/missing" className={className}>
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : (
        <div className="grid grid-cols-[minmax(0,1fr)_auto_auto] items-baseline gap-x-6 gap-y-2.5">
          <span />
          <span className="text-right text-xs font-medium text-muted-foreground">Movies</span>
          <span className="text-right text-xs font-medium text-muted-foreground">Episodes</span>
          {rows.map((row) => (
            <div key={row.key} className="contents">
              <span className="text-sm">{row.label}</span>
              {cell("movie", row)}
              {cell("tv", row)}
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}
