import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Inbox,
  BarChart3,
  BedDouble,
  CloudDownload,
  History as HistoryIcon,
  Loader2,
  Moon,
  Repeat,
  Pencil,
  Search,
  Shuffle,
  Trophy,
  Users as UsersIcon,
} from "lucide-react";
import { lazy, Suspense, useEffect, useMemo, useRef, useState } from "react";
import { Link, Navigate, useLocation, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader, Pager } from "@/components/layout/shared";
import { RequestList } from "@/pages/requests/RequestsPage";
import { Insights } from "@/pages/stats/ExtrasPages";
import { Button } from "@/components/ui/button";
import { MediaLink } from "@/components/titles/TitleCard";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Card, Skeleton, UserAvatar } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import {
  bandwidth,
  CATEGORIES,
  DECISION_LABEL,
  type Overview,
  PERIODS,
  type Play,
  type PlayStream,
  playTitle,
  plexImage,
  type StatsCategory,
  type Superlative,
  type StatsUserRow,
  type TopItem,
  watchTime,
} from "@/lib/serverstats";
import { capitalized, cn, formatDateTime, relativeTime } from "@/lib/utils";
import { ShareBar } from "@/components/viz";
import { BarList, CATEGORY_COLOR, CategoryLegend, SimpleBars, StackedBars } from "@/pages/stats/charts";

const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const HOURS = Array.from({ length: 24 }, (_, h) => (h === 0 ? "12a" : h < 12 ? `${h}a` : h === 12 ? "12p" : `${h - 12}p`));

/** The period, kept in the URL (?days=30; 0 = all time). */
export function usePeriod(): [string, (days: string) => void] {
  const [params, setParams] = useSearchParams();
  const days = params.get("days") ?? "30";
  return [
    days,
    (value) =>
      setParams(
        (p) => {
          p.set("days", value);
          return p;
        },
        { replace: true },
      ),
  ];
}

export function PeriodSelect() {
  const [days, setDays] = usePeriod();
  return <Select aria-label="Period" value={days} onValueChange={setDays} options={PERIODS} className="h-9" />;
}

export function PlexPoster({ path, title, className }: { path: string | null; title: string; className?: string }) {
  const [failed, setFailed] = useState(false);
  const src = plexImage(path, 150, 225);
  return (
    <div className={cn("relative aspect-[2/3] shrink-0 overflow-hidden rounded-md bg-muted ring-1 ring-border", className)}>
      {src && !failed ? <img src={src} alt="" loading="lazy" decoding="async" onError={() => setFailed(true)} className="size-full object-cover" /> : null}
      <span className="sr-only">{title}</span>
    </div>
  );
}

// -- Overview ---------------------------------------------------------------------------------------------------------

function useImport() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: () => api("/serverstats/import", { method: "POST" }),
    onSuccess: () => {
      toast.success("Importing Plex watch history", { description: "The stats update when it's done." });
      setTimeout(() => qc.invalidateQueries({ queryKey: ["serverstats"] }), 4000);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
}

function TopList({ title, items, square = false, empty }: { title: string; items: TopItem[]; square?: boolean; empty: string }) {
  return (
    <Card className="flex flex-col gap-3 p-5">
      <h2 className="font-medium">{title}</h2>
      {items.length === 0 ? (
        <p className="text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ol className="flex flex-col gap-2.5">
          {items.slice(0, 5).map((item, i) => (
            <li key={item.title} className="flex items-center gap-3">
              <span className="w-4 shrink-0 text-right text-xs text-muted-foreground tabular-nums">{i + 1}</span>
              <MediaLink link={item.link} className="flex min-w-0 flex-1 items-center gap-3">
                <PlexPoster path={item.thumb} title={item.title} className={square ? "aspect-square w-9" : "w-8"} />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium" title={item.title}>
                    {item.title}
                  </span>
                  <span className="block text-xs text-muted-foreground tabular-nums">
                    {item.plays.toLocaleString()} play{item.plays === 1 ? "" : "s"} · {item.users} user{item.users === 1 ? "" : "s"} · {watchTime(item.watch_ms)}
                  </span>
                </span>
              </MediaLink>
            </li>
          ))}
        </ol>
      )}
    </Card>
  );
}

function Tile({ label, value, detail, swatch }: { label: string; value: string; detail?: string; swatch?: string }) {
  return (
    <Card className="flex flex-col gap-0 p-4">
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        {swatch && <span className={cn("size-2.5 rounded-[3px]", swatch)} aria-hidden />}
        {label}
      </div>
      <div className="mt-1 text-2xl font-medium tabular-nums">{value}</div>
      {detail && <div className="text-xs text-muted-foreground tabular-nums">{detail}</div>}
    </Card>
  );
}

const WrappedDeck = lazy(() => import("@/pages/stats/Wrapped").then((m) => ({ default: m.WrappedDeck })));

/** Viewers > Overview: the stats for a period, or Wrapped (the year as a deck of slides) on its own tab. */
export function OverviewPage() {
  const [params, setParams] = useSearchParams();
  const tab = params.get("tab") === "wrapped" ? "wrapped" : "overview";
  const tabs = (
    <Tabs value={tab} onValueChange={(v) => setParams(v === "wrapped" ? { tab: v } : {}, { replace: true })}>
      <TabsList>
        <TabsTrigger value="overview">Overview</TabsTrigger>
        <TabsTrigger value="wrapped">Wrapped</TabsTrigger>
      </TabsList>
    </Tabs>
  );
  if (tab === "wrapped") {
    return (
      <>
        <PageHeader title="Overview" actions={tabs} />
        <Suspense fallback={<Skeleton className="mx-auto aspect-[4/5] w-full max-w-md rounded-xl" />}>
          <WrappedDeck />
        </Suspense>
      </>
    );
  }
  return <PeriodOverview tabs={tabs} />;
}

function PeriodOverview({ tabs }: { tabs: React.ReactNode }) {
  const [days] = usePeriod();
  const { data, isLoading, error } = useQuery({ queryKey: ["serverstats", "overview", days], queryFn: () => api<Overview>(`/serverstats/overview?days=${days}`), placeholderData: keepPreviousData });
  const runImport = useImport();
  const categoryPlays = useMemo(() => Object.fromEntries(CATEGORIES.map((c) => [c.key, data?.totals[c.key].plays ?? 0])) as Record<StatsCategory, number>, [data]);
  const actions = (
    <>
      {tabs}
      <PeriodSelect />
      <Button variant="secondary" onClick={() => runImport.mutate()} disabled={runImport.isPending}>
        {runImport.isPending ? <Loader2 className="animate-spin" /> : <CloudDownload />} Import now
      </Button>
    </>
  );
  if (isLoading) {
    return (
      <>
        <PageHeader title="Overview" actions={actions} />
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,180px),1fr))] gap-4">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-24 rounded-xl" />
          ))}
        </div>
        <Skeleton className="mt-4 h-64 rounded-xl" />
      </>
    );
  }
  if (error || !data) return <EmptyState icon={BarChart3} title="Couldn't Load the Stats" description={errorMessage(error)} />;
  if (!data.history_since) {
    return (
      <>
        <PageHeader title="Overview" actions={tabs} />
        <EmptyState
          icon={BarChart3}
          title="No Watch History Yet"
          action={
            <Button onClick={() => runImport.mutate()} disabled={runImport.isPending}>
              {runImport.isPending ? <Loader2 className="animate-spin" /> : <CloudDownload />} Import watch history
            </Button>
          }
        />
      </>
    );
  }
  const decisions = data.stream_types;
  return (
    <>
      <PageHeader
        title="Overview"
       
        actions={actions}
      />
      <div className="mb-4 grid grid-cols-[repeat(auto-fill,minmax(min(100%,170px),1fr))] gap-4">
        <Tile label="Plays" value={data.plays.toLocaleString()} detail={`${data.users_active} user${data.users_active === 1 ? "" : "s"}`} />
        <Tile label="Watch time" value={watchTime(data.watch_ms)} />
        {CATEGORIES.filter((c) => data.totals[c.key].plays > 0).map((c) => (
          <Tile key={c.key} label={c.label} swatch={c.swatch} value={data.totals[c.key].plays.toLocaleString()} detail={watchTime(data.totals[c.key].watch_ms)} />
        ))}
      </div>

      <Card className="mb-4 flex flex-col gap-4 p-5">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="font-medium">Plays per {capitalized(data.timeline.unit)}</h2>
          <CategoryLegend values={categoryPlays} />
        </div>
        <StackedBars buckets={data.timeline.buckets} unit={data.timeline.unit} />
      </Card>

      <div className="mb-4 grid grid-cols-[repeat(auto-fill,minmax(min(100%,420px),1fr))] gap-4">
        <Card className="flex flex-col gap-4 p-5">
          <h2 className="font-medium">By Day of the Week</h2>
          <SimpleBars values={data.weekdays} labels={WEEKDAYS} label="Plays by day of the week" />
        </Card>
        <Card className="flex flex-col gap-4 p-5">
          <h2 className="font-medium">By Hour of the Day</h2>
          <SimpleBars values={data.hours} labels={HOURS} label="Plays by hour of the day" />
        </Card>
      </div>

      <div className="mb-4 grid grid-cols-[repeat(auto-fill,minmax(min(100%,300px),1fr))] gap-4">
        <TopList title="Most Watched Movies" items={data.top_movies} empty="No movies played." />
        <TopList title="Most Watched Shows" items={data.top_shows} empty="No episodes played." />
        <TopList title="Most Played Artists" items={data.top_artists} square empty="No music played." />
        {data.top_other.length > 0 && <TopList title="Everything Else" items={data.top_other} empty="" />}
      </div>

      <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,300px),1fr))] gap-4">
        <Card className="flex flex-col gap-4 p-5">
          <h2 className="font-medium">Most Active Users</h2>
          <BarList items={data.top_users.map((u) => ({ key: String(u.id), label: u.name, value: u.plays, detail: watchTime(u.watch_ms) }))} />
        </Card>
        <Card className="flex flex-col gap-4 p-5">
          <h2 className="font-medium">Platforms</h2>
          <BarList items={data.platforms.map((p) => ({ key: p.name, label: p.name, value: p.plays }))} />
        </Card>
        <Card className="flex flex-col gap-4 p-5">
          <h2 className="font-medium">Libraries</h2>
          <BarList items={data.libraries.map((l) => ({ key: String(l.id), label: l.name, value: l.plays, detail: watchTime(l.watch_ms) }))} />
        </Card>
        <Card className="flex flex-col gap-4 p-5">
          <div>
            <h2 className="font-medium">How It Streamed</h2>
            <p className="text-xs text-muted-foreground">
              {data.streams_recorded
                ? `From the ${data.streams_recorded.toLocaleString()} stream${data.streams_recorded === 1 ? "" : "s"} Mastarr saw play.`
                : "Mastarr notes each stream as it plays (Settings › Schedules › Record Plex streams); none finished in this period yet."}
            </p>
          </div>
          <BarList
            empty="No streams recorded yet in this period."
            items={data.streams_recorded ? (["direct play", "copy", "transcode"] as const).map((d) => ({ key: d, label: DECISION_LABEL[d], value: decisions[d] })) : []}
          />
        </Card>
      </div>
      <Insights />
    </>
  );
}

// -- Users ------------------------------------------------------------------------------------------------------------

function CategoryBar({ values }: { values: Record<StatsCategory, number> }) {
  return <ShareBar title="Plays" height={8} parts={CATEGORIES.map((c) => ({ key: c.key, label: c.label, value: values[c.key], color: CATEGORY_COLOR[c.key] }))} />;
}

const AWARD_ICON: Record<Superlative["id"], typeof Moon> = {
  night_owl: Moon,
  completionist: Trophy,
  serial_starter: Shuffle,
  comfort_rewatcher: Repeat,
  dozer: BedDouble,
};

/** The period's awards (Settings > Extras > Easter eggs): Night Owl, Completionist, Serial Starter, Comfort Rewatcher
 * and Dozer, each once someone has enough plays to win it. */
function Superlatives({ days }: { days: string }) {
  const eggs = useExtras()?.easter_eggs ?? false;
  const { data } = useQuery({ queryKey: ["serverstats", "superlatives", days], queryFn: () => api<Superlative[]>(`/serverstats/superlatives?days=${days}`), enabled: eggs, placeholderData: keepPreviousData });
  if (!eggs || !data?.length) return null;
  return (
    <div className="mb-4 grid grid-cols-[repeat(auto-fill,minmax(min(100%,230px),1fr))] gap-4">
      {data.map((s) => {
        const Icon = AWARD_ICON[s.id] ?? Trophy;
        return (
          <Card key={s.id} className="flex flex-col gap-2.5 p-4">
            <div className="flex items-center gap-2">
              <Icon className="size-4 text-primary" />
              <span className="font-medium">{s.title}</span>
            </div>
            <div className="flex items-center gap-2">
              <UserAvatar name={s.user.name} src={s.user.thumb} className="size-7" />
              <span className="truncate font-medium">{s.user.name}</span>
            </div>
            <div className="text-sm tabular-nums">{s.value}</div>
            <div className="text-xs text-muted-foreground">{s.description}</div>
          </Card>
        );
      })}
    </div>
  );
}

/** A name for a Plex account, shown instead of Plex's everywhere Mastarr names people; blank goes back to Plex's. */
function RenameDialog({ user, onOpenChange }: { user: StatsUserRow | null; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  const [shown, setShown] = useState<number | null>(null);
  if (user && shown !== user.id) {
    setShown(user.id);
    setName(user.name !== user.plex_name ? user.name : "");
  }
  const save = useMutation({
    mutationFn: (value: string) => api(`/serverstats/accounts/${user?.id}/name`, { method: "PUT", body: { name: value.trim() || null } }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["serverstats"] });
      onOpenChange(false);
    },
    onError: (e) => toast.error("Couldn't rename", { description: errorMessage(e) }),
  });
  return (
    <Dialog open={user !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-sm">
        <DialogHeader>
          <DialogTitle>Rename {user?.plex_name || user?.name}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate(name);
          }}
        >
          <Input value={name} onChange={(e) => setName(e.target.value)} placeholder={user?.plex_name || user?.name} maxLength={64} autoFocus aria-label="Name" />
          <DialogFooter>
            {user && user.name !== user.plex_name && (
              <Button type="button" variant="ghost" className="mr-auto" disabled={save.isPending} onClick={() => save.mutate("")}>
                Use the Plex name
              </Button>
            )}
            <Button type="submit" disabled={save.isPending}>
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

export function StatsUsersPage() {
  const [days] = usePeriod();
  const [renaming, setRenaming] = useState<StatsUserRow | null>(null);
  const historyLink = useHistoryLink();
  const { data, isLoading, error } = useQuery({ queryKey: ["serverstats", "users", days], queryFn: () => api<StatsUserRow[]>(`/serverstats/users?days=${days}`), placeholderData: keepPreviousData });
  return (
    <>
      <PageHeader title="Users" actions={<PeriodSelect />} />
      <Superlatives days={days} />
      {isLoading ? (
        <Skeleton className="h-72 rounded-xl" />
      ) : error ? (
        <EmptyState icon={UsersIcon} title="Couldn't Load Users" description={errorMessage(error)} />
      ) : !data?.length ? (
        <EmptyState icon={UsersIcon} title="No Plays Yet" />
      ) : (
        <Card className="overflow-hidden">
          <table className="fit-table text-sm">
            <thead>
              <tr className="border-b text-left text-xs font-medium text-muted-foreground">
                <th className="px-5 py-3">User</th>
                <th className="px-2.5 py-3 text-right">Plays</th>
                <th className="px-2.5 py-3 text-right">Watch time</th>
                <th className="hidden w-40 min-w-40 px-2.5 py-3 xl:table-cell">Mix</th>
                <th className="hidden px-2.5 py-3 2xl:table-cell">Platform</th>
                <th className="hidden px-2.5 py-3 xl:table-cell">Transcodes</th>
                <th className="fill py-3 pr-5 pl-2.5">Last played</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.map((u) => {
                const last = u.last ? playTitle(u.last) : null;
                return (
                  <tr key={u.id}>
                    <td className="px-5 py-3">
                      <div className="group/name flex min-w-0 items-center gap-1">
                        <Link to={historyLink({ user: String(u.id) })} className="flex min-w-0 items-center gap-2.5 hover:text-primary">
                          <UserAvatar name={u.name} src={u.thumb} className="size-8" />
                          <span className="min-w-0">
                            <span className="block truncate font-medium">{u.name}</span>
                            {u.plex_name && u.plex_name !== u.name && <span className="block truncate text-xs text-muted-foreground">{u.plex_name} on Plex</span>}
                          </span>
                        </Link>
                        <Tooltip content="Rename">
                          <Button variant="ghost" size="icon-sm" className="size-7 shrink-0 opacity-0 group-hover/name:opacity-100 focus-visible:opacity-100" onClick={() => setRenaming(u)} aria-label={`Rename ${u.name}`}>
                            <Pencil className="size-3.5" />
                          </Button>
                        </Tooltip>
                      </div>
                    </td>
                    <td className="px-2.5 py-3 text-right tabular-nums">
                      <span className="font-medium">{u.plays.toLocaleString()}</span>
                      <div className="text-xs text-muted-foreground">{u.plays_all_time.toLocaleString()} total</div>
                    </td>
                    <td className="px-2.5 py-3 text-right tabular-nums">{watchTime(u.watch_ms)}</td>
                    <td className="hidden px-2.5 py-3 xl:table-cell">
                      <CategoryBar values={u.categories} />
                    </td>
                    <td className="hidden px-2.5 py-3 text-muted-foreground 2xl:table-cell">{u.platform ?? "—"}</td>
                    <td className="hidden px-2.5 py-3 xl:table-cell">
                      <StreamCounts user={u.id} streams={u.streams} />
                    </td>
                    <td className="fill py-3 pr-5 pl-2.5">
                      {last && u.last ? (
                        <>
                          <MediaLink link={u.last.link} className="block truncate" title={[last.primary, last.secondary].filter(Boolean).join(" · ")}>
                            {last.primary}
                            {last.secondary && <span className="text-muted-foreground"> · {last.secondary}</span>}
                          </MediaLink>
                          <div className="text-xs text-muted-foreground">{relativeTime(u.last.viewed_at)}</div>
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
      )}
      <RenameDialog user={renaming} onOpenChange={(open) => !open && setRenaming(null)} />
      <PlayHistory />
    </>
  );
}

/** How someone's plays streamed (the ones Mastarr recorded): the transcodes, a link to them in History. */
function StreamCounts({ user, streams }: { user: number; streams: StatsUserRow["streams"] }) {
  const historyLink = useHistoryLink();
  const recorded = streams["direct play"] + streams.copy + streams.transcode;
  if (!recorded) return <span className="text-muted-foreground">—</span>;
  const transcoded = streams.transcode;
  return (
    <Tooltip
      content={
        <div className="flex flex-col gap-0.5 text-xs tabular-nums">
          {(["direct play", "copy", "transcode"] as const).map((d) => (
            <span key={d}>
              {DECISION_LABEL[d]}: {streams[d].toLocaleString()}
            </span>
          ))}
          <span>Recorded: {recorded.toLocaleString()}</span>
        </div>
      }
    >
      <span className="block min-w-0 tabular-nums">
        {transcoded ? (
          <Link to={historyLink({ user: String(user), stream: "transcode" })} className="block truncate font-medium hover:text-primary">
            {transcoded.toLocaleString()} transcoded
          </Link>
        ) : (
          <span className="block truncate">None transcoded</span>
        )}
        <span className="block truncate text-xs text-muted-foreground">
          {Math.round((streams["direct play"] / recorded) * 100)}% direct play
        </span>
      </span>
    </Tooltip>
  );
}

// -- History ----------------------------------------------------------------------------------------------------------

const STREAM_OPTIONS = [{ value: "all", label: "All streams" }, ...(["direct play", "copy", "transcode"] as const).map((d) => ({ value: d, label: DECISION_LABEL[d] }))];
const LOCATION_LABEL: Record<string, string> = { lan: "Local", wan: "Remote" };

/** "4K → 1080p", or the one resolution when it didn't change. */
function resolutions(s: PlayStream): string | null {
  if (s.source_resolution && s.stream_resolution && s.source_resolution !== s.stream_resolution) return `${s.source_resolution} → ${s.stream_resolution}`;
  return s.stream_resolution ?? s.source_resolution;
}

/** How a play streamed: direct play, direct stream or transcode (what changed in the tooltip); a dash when it wasn't recorded. */
function StreamCell({ stream }: { stream: PlayStream | null | undefined }) {
  if (!stream) return <span className="text-muted-foreground">—</span>;
  const changed = resolutions(stream);
  return (
    <Tooltip
      content={
        <div className="flex flex-col gap-0.5 text-xs">
          <span className="font-medium">{DECISION_LABEL[stream.decision] ?? stream.decision}</span>
          {stream.video_decision && (
            <span>
              Video: {DECISION_LABEL[stream.video_decision] ?? stream.video_decision}
              {changed ? ` (${changed})` : ""}
            </span>
          )}
          {stream.audio_decision && <span>Audio: {DECISION_LABEL[stream.audio_decision] ?? stream.audio_decision}</span>}
          {stream.bandwidth ? <span className="tabular-nums">{bandwidth(stream.bandwidth)}</span> : null}
          <span>{[stream.player, stream.product, LOCATION_LABEL[stream.location]].filter(Boolean).join(" · ")}</span>
        </div>
      }
    >
      <span className={cn("block truncate", stream.decision === "transcode" ? "font-medium" : "text-muted-foreground")}>
        {DECISION_LABEL[stream.decision] ?? stream.decision}
        {stream.decision === "transcode" && changed?.includes("→") && <span className="font-normal text-muted-foreground"> · {changed}</span>}
      </span>
    </Tooltip>
  );
}

const PAGE_SIZE = 50;

/** "Oct 23, 1:41 AM" (with the year when it isn't this one). */
function when(value: string): string {
  const d = new Date(value);
  return d.toLocaleString(undefined, { month: "short", day: "numeric", year: d.getFullYear() === new Date().getFullYear() ? undefined : "numeric", hour: "numeric", minute: "2-digit" });
}

/** /stats/history: the history lives under Users now. */
export function StatsHistoryPage() {
  const { search } = useLocation();
  return <Navigate to={`/stats/users${search}#history`} replace />;
}

/** Where the Users page's links into the history go: its filters set, the page kept, scrolled down to it. */
function useHistoryLink() {
  const [params] = useSearchParams();
  return (patch: Record<string, string>) => {
    const next = new URLSearchParams(params);
    next.delete("page");
    next.delete("q");
    for (const [k, v] of Object.entries(patch)) next.set(k, v);
    return { search: `?${next}`, hash: "history" };
  };
}

/** Server Stats > Users' history: every play, newest first, with its filters (in the page's address). */
function PlayHistory() {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const section = useRef<HTMLElement>(null);
  useEffect(() => {
    if (location.hash === "#history") section.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  }, [location.key, location.hash]);
  const page = Number(params.get("page") ?? 1);
  const user = params.get("user") ?? "";
  const category = params.get("category") ?? "all";
  const stream = params.get("stream") ?? "all";
  const view = params.get("view") === "requests" ? "requests" : "plays";
  const [text, setText] = useState(params.get("q") ?? "");
  const set = (patch: Record<string, string | null>) =>
    setParams(
      (p) => {
        for (const [k, v] of Object.entries(patch)) {
          if (v === null || v === "" || v === "all") p.delete(k);
          else p.set(k, v);
        }
        if (!("page" in patch)) p.delete("page");
        return p;
      },
      { replace: true },
    );
  const query = new URLSearchParams({ page: String(page), page_size: String(PAGE_SIZE) });
  if (user) query.set("user", user);
  if (category !== "all") query.set("category", category);
  if (stream !== "all") query.set("stream", stream);
  if (params.get("q")) query.set("search", params.get("q") ?? "");
  const { data, isLoading, isFetching, error } = useQuery({
    queryKey: ["serverstats", "history", query.toString()],
    queryFn: () => api<{ total: number; records: Play[] }>(`/serverstats/history?${query}`),
    placeholderData: keepPreviousData,
    enabled: view === "plays",
  });
  const { data: users } = useQuery({ queryKey: ["serverstats", "users", "0"], queryFn: () => api<StatsUserRow[]>("/serverstats/users?days=0"), staleTime: 60_000 });
  const pages = Math.max(1, Math.ceil((data?.total ?? 0) / PAGE_SIZE));
  const chosen = (users ?? []).find((u) => String(u.id) === user);
  const userSelect = (
    <Select
      aria-label="User"
      value={user || "all"}
      onValueChange={(v) => set({ user: v })}
      options={[{ value: "all", label: "Everyone" }, ...(users ?? []).map((u) => ({ value: String(u.id), label: u.name }))]}
      className="h-9"
    />
  );
  return (
    <section ref={section} id="history" className="mt-10 scroll-mt-6">
      <div className="mb-3 flex items-center gap-3">
        <h2 className="text-lg font-medium">History</h2>
        <Tabs value={view} onValueChange={(v) => set({ view: v === "plays" ? null : v })}>
          <TabsList>
            <TabsTrigger value="plays">Plays</TabsTrigger>
            <TabsTrigger value="requests">Requests</TabsTrigger>
          </TabsList>
        </Tabs>
      </div>
      {view === "requests" ? (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-3">{userSelect}</div>
          {user && !chosen?.user_id ? (
            <EmptyState icon={Inbox} title="No Requests Yet" />
          ) : (
            <RequestList requestedBy={chosen?.user_id ? String(chosen.user_id) : ""} page={page} onPage={(next) => set({ page: String(next) })} />
          )}
        </>
      ) : (
        <>
      <div className="mb-4 flex flex-wrap items-center gap-3">
        <Tabs value={category} onValueChange={(v) => set({ category: v })}>
          <TabsList>
            <TabsTrigger value="all">All</TabsTrigger>
            {CATEGORIES.filter((c) => c.key !== "live").map((c) => (
              <TabsTrigger key={c.key} value={c.key}>
                {c.label}
              </TabsTrigger>
            ))}
          </TabsList>
        </Tabs>
        {userSelect}
        <Select aria-label="Stream" value={stream} onValueChange={(v) => set({ stream: v })} options={STREAM_OPTIONS} className="h-9" />
        <form
          className="relative w-60"
          onSubmit={(e) => {
            e.preventDefault();
            set({ q: text.trim() || null });
          }}
        >
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={text} onChange={(e) => setText(e.target.value)} onBlur={() => set({ q: text.trim() || null })} placeholder="Search titles" aria-label="Search titles" className="h-9 pl-8" />
        </form>
        {isFetching && !isLoading && <Loader2 className="size-4 animate-spin text-muted-foreground" />}
        <span className="ml-auto text-sm text-muted-foreground tabular-nums">{(data?.total ?? 0).toLocaleString()} plays</span>
      </div>
      {isLoading ? (
        <Skeleton className="h-96 rounded-xl" />
      ) : error ? (
        <EmptyState icon={HistoryIcon} title="Couldn't Load the History" description={errorMessage(error)} />
      ) : !data?.records.length ? (
        <EmptyState icon={HistoryIcon} title="No Plays" />
      ) : (
        <>
        <Card className="overflow-hidden">
          <table className="fit-table text-sm">
            <thead>
              <tr className="border-b text-left text-xs font-medium text-muted-foreground">
                <th className="px-5 py-3">When</th>
                <th className="px-2.5 py-3">User</th>
                <th className="fill px-2.5 py-3">Title</th>
                <th className="hidden px-2.5 py-3 xl:table-cell">Played on</th>
                <th className="hidden px-2.5 py-3 2xl:table-cell">Library</th>
                <th className="hidden px-2.5 py-3 lg:table-cell">Stream</th>
                <th className="py-3 pr-5 pl-2.5 text-right">Length</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.records.map((p) => {
                const { primary, secondary } = playTitle(p);
                const category = CATEGORIES.find((c) => c.key === p.category);
                return (
                  <tr key={p.id}>
                    <td className="px-5 py-2.5 text-muted-foreground tabular-nums" title={formatDateTime(p.viewed_at)}>
                      {when(p.viewed_at)}
                    </td>
                    <td className="px-2.5 py-2.5">
                      <span className="flex items-center gap-2">
                        <UserAvatar name={p.user.name} src={p.user.thumb} className="size-6" />
                        <span>{p.user.name}</span>
                      </span>
                    </td>
                    <td className="fill px-2.5 py-2.5">
                      <span className="flex min-w-0 items-center gap-2.5">
                        <span className={cn("size-2 shrink-0 rounded-[2px]", category?.swatch)} title={category?.label} />
                        <MediaLink link={p.link} className="min-w-0 truncate" title={[primary, secondary].filter(Boolean).join(" · ")}>
                          <span className="font-medium">{primary}</span>
                          {secondary && <span className="text-muted-foreground"> · {secondary}</span>}
                        </MediaLink>
                      </span>
                    </td>
                    <td className="hidden px-2.5 py-2.5 text-muted-foreground xl:table-cell">{[p.device, p.platform].filter(Boolean).join(" · ") || "—"}</td>
                    <td className="hidden px-2.5 py-2.5 text-muted-foreground 2xl:table-cell">{p.library ?? "—"}</td>
                    <td className="hidden px-2.5 py-2.5 lg:table-cell">
                      <StreamCell stream={p.stream} />
                    </td>
                    <td className="py-2.5 pr-5 pl-2.5 text-right text-muted-foreground tabular-nums">{p.duration ? watchTime(p.duration) : "—"}</td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </Card>
        <Pager page={page} pages={pages} onPage={(next) => set({ page: String(next) })} />
        </>
      )}
        </>
      )}
    </section>
  );
}

