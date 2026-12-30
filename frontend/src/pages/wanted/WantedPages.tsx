import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCheck, ChevronsDown, Download, Eye, EyeClosed, Hourglass, Loader2, Pause, Pencil, RotateCcw, Search } from "lucide-react";
import { MediaTabs } from "@/components/library/MediaTabs";
import { type ReactNode, useMemo, useState } from "react";
import { toast } from "sonner";
import { Link, useSearchParams } from "react-router";
import { EmptyState, PageHeader, Pager } from "@/components/layout/shared";
import { BulkEditMoviesDialog, BulkEditSeriesDialog, titles } from "@/components/library/BulkDialogs";
import { MonitoredIcon } from "@/components/library/PosterBits";
import { BarAction, type Selection, SelectAllBox, SelectionBar, SelectModeButton, SelectRow, useSelection } from "@/components/library/Selection";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import { type CommandName, availabilityLabel, homeReleaseLine, releaseState, useCommandRunning, useEpisodeSearchRunning, useQueuedMovies, useRunCommand } from "@/lib/movies";
import { episodeCode, formatAirDate } from "@/lib/tv";
import { LowerProfilesDialog } from "@/pages/wanted/LowerProfiles";
import { scheduleLabel } from "@/pages/settings/SchedulesPage";
import { Select } from "@/components/ui/select";
import type { Episode, MediaType, Movie, Paged, QueueSnapshot } from "@/lib/types";
import { capitalized, cn, formatDateTime, formatEta, relativeTime } from "@/lib/utils";

const PAGE_SIZE = 50;
type Kind = "missing" | "cutoff";

interface Copy {
  command: CommandName;
  noun: [string, string];
  confirm: string;
}

const TITLES: Record<Kind, { title: string; empty: string }> = {
  missing: { title: "Missing", empty: "Nothing missing" },
  cutoff: { title: "Cutoff Unmet", empty: "Everything meets its cutoff" },
};

const COPY: Record<Kind, Record<MediaType, Copy>> = {
  missing: {
    movie: {
      command: "missing_movies_search",
      noun: ["movie", "movies"],
      confirm: "Each monitored movie is searched on every indexer, oldest searched first.",
    },
    tv: {
      command: "missing_episode_search",
      noun: ["episode", "episodes"],
      confirm: "Episodes are searched per season where several are missing, otherwise one by one.",
    },
  },
  cutoff: {
    movie: {
      command: "cutoff_unmet_movies_search",
      noun: ["movie", "movies"],
      confirm: "Each monitored movie is searched on every indexer, oldest searched first.",
    },
    tv: {
      command: "cutoff_unmet_episode_search",
      noun: ["episode", "episodes"],
      confirm: "Episodes are searched per season where several qualify, otherwise one by one.",
    },
  },
};

// The list sets the columns and every row (the header too) shares them (subgrid): a column grows to its widest entry
// while the window has room, so "Streaming and on disc" stays on one line, and shrinks back when it hasn't
const LIST = "md:grid md:grid-cols-[minmax(160px,1fr)_minmax(140px,max-content)_minmax(110px,max-content)_minmax(120px,max-content)_44px] md:gap-x-4";
// select mode (as the Movies and TV lists): a check first, the row's own search button gone. The check's column is 36px:
// a row's 20px padding comes out of its first column (subgrid), and the 16px check needs the rest
const SELECT_LIST =
  "md:grid md:grid-cols-[36px_minmax(160px,1fr)_minmax(140px,max-content)_minmax(110px,max-content)_minmax(120px,max-content)_44px] md:gap-x-4";
const ROW = "md:col-span-full md:grid md:grid-cols-subgrid md:items-center md:gap-x-4"; // the list's gap, not the row's own

/** A row: its title links to the title's page, or in select mode the whole row picks it (the Movies and TV lists'
 * select mode). `children` are the cells after the title. */
function WantedRowFrame({ id, to, label, selection, title, children, action }: { id: number; to: string; label: string; selection: Selection; title: ReactNode; children: ReactNode; action: ReactNode }) {
  const row = "flex items-start gap-3 border-b px-4 py-3 text-sm transition-colors hover:bg-accent/60 last:border-b-0 sm:px-5";
  if (selection.active) {
    return (
      <SelectRow selection={selection} id={id} label={label} className={cn(row, ROW)}>
        <span className="flex min-w-0 flex-1 items-center gap-3">{title}</span>
        {children}
        <span />
      </SelectRow>
    );
  }
  return (
    <div className={cn(row, ROW)}>
      <Link to={to} className="flex min-w-0 flex-1 items-center gap-3">
        {title}
      </Link>
      {children}
      {action}
    </div>
  );
}


function LastSearched({ value }: { value: string | null }) {
  return (
    <span className="hidden text-muted-foreground md:block">
      {value ? (
        <Tooltip content={formatDateTime(value)}>
          <span className="cursor-default">{relativeTime(value)}</span>
        </Tooltip>
      ) : (
        "Never"
      )}
    </span>
  );
}

/** Cutoff Unmet searches that found nothing better for the file; red once that's enough to count as not upgrading
 * (Settings > Indexers > Options), with a pause mark when the scheduled upgrade search gave up on it. */
function UpgradeSearches({ title }: { title: Movie | Episode }) {
  const count = title.upgrade_searches ?? 0;
  if (count === 0 && !title.upgrade_stopped) return null;
  const mark = (
    <span className={cn("mt-1 flex w-fit cursor-default items-center gap-1 text-xs", title.not_upgrading || title.upgrade_stopped ? "font-medium text-destructive" : "text-muted-foreground")}>
      {title.upgrade_stopped && <Pause className="size-3" strokeWidth={3} />}
      {count === 0 ? "Stopped looking" : count === 1 ? "1 search, no upgrade" : `${count} searches, no upgrade`}
    </span>
  );
  return title.upgrade_stopped ? <Tooltip content="Upgrade search stopped">{mark}</Tooltip> : mark;
}

/** Settings > Indexers' "Remove missing movies after (searches)" (0: never). */
function useMissingSearchLimit(): number {
  const { data } = useQuery({ queryKey: ["settings", "indexer_options"], queryFn: () => api<{ values: { missing_search_limit?: number } }>("/settings/indexer_options"), staleTime: 60_000 });
  return data?.values?.missing_search_limit ?? 0;
}

/** Missing: searches that found nothing for the movie, out of the limit when it's one that gets removed (released
 * before this year); red with one search left. */
function MissingSearches({ movie, limit }: { movie: Movie; limit: number }) {
  const count = movie.missing_searches ?? 0;
  if (count === 0) return null;
  const removable = limit > 0 && movie.year > 0 && movie.year < new Date().getFullYear();
  const last = removable && count >= limit - 1;
  const text = removable ? `${count} of ${limit} searches, nothing found` : count === 1 ? "1 search, nothing found" : `${count} searches, nothing found`;
  const mark = <span className={cn("mt-1 w-fit cursor-default text-xs tabular-nums", last ? "font-medium text-destructive" : "text-muted-foreground")}>{text}</span>;
  return last ? <Tooltip content="Removed from the library after the next search that finds nothing">{mark}</Tooltip> : mark;
}

type QueueEntry = QueueSnapshot["items"][number];

/** Episodes with a download in the queue (not yet imported, failed or ignored), by episode id. */
function useQueuedEpisodes(): Map<number, QueueEntry> {
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  return useMemo(() => {
    const map = new Map<number, QueueEntry>();
    for (const item of queue?.items ?? []) {
      const state = item.tracked?.state;
      if (state === "imported" || state === "failed" || state === "ignored") continue;
      for (const e of item.tracked?.episodes ?? []) map.set(e.id, item);
    }
    return map;
  }, [queue]);
}

/** A download for the title is already in the queue: what it's doing, so a row doesn't look forgotten (Cutoff Unmet:
 * the upgrade). Links to the queue; the release's name on hover. */
function InQueue({ item, kind }: { item: QueueEntry; kind: Kind }) {
  const what = kind === "cutoff" ? "upgrade" : "release";
  const text =
    item.status === "queued"
      ? `Queued ${what}, not started`
      : item.status === "paused"
        ? `Paused ${what}`
        : item.status === "completed"
          ? `${capitalized(what)} downloaded, importing`
          : `Downloading ${what} · ${Math.round(item.progress * 100)}% · ${formatEta(item.remaining_time)} left`;
  return (
    <Tooltip content={item.title}>
      <Link to="/activity/queue" className="mt-1 flex w-fit items-center gap-1 text-xs font-medium text-info hover:underline">
        <Download className="size-3" strokeWidth={2.5} /> {text}
      </Link>
    </Tooltip>
  );
}

interface ScheduleItem {
  key: string;
  seconds: number;
  choices: number[];
}

/** Cutoff Unmet's automatic search: Settings > Schedules' "Search Cutoff Unmet", set from here too. */
function AutomaticSearch() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleItem[]>("/schedules") });
  const item = data?.find((i) => i.key === "upgrade_search");
  const save = useMutation({
    mutationFn: (seconds: number) => api<ScheduleItem[]>("/schedules", { method: "PUT", body: { upgrade_search: seconds } }),
    onSuccess: (items, seconds) => {
      qc.setQueryData(["schedules"], items);
      qc.invalidateQueries({ queryKey: ["system", "tasks"] });
      toast.success(seconds ? `Searching Cutoff Unmet ${scheduleLabel(seconds).toLowerCase()}` : "Cutoff Unmet isn't searched automatically");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (!item) return null;
  return (
    <label className="flex items-center gap-2 text-sm">
      Automatic search
      <Select
        aria-label="Automatic search"
        value={String(item.seconds)}
        onValueChange={(v) => save.mutate(Number(v))}
        options={item.choices.map((s) => ({ value: String(s), label: scheduleLabel(s) }))}
      />
    </label>
  );
}

/** How long Godot has kept us waiting: "8 months", "2 years". */
function waited(since: string): string {
  const months = Math.floor((Date.now() - new Date(since).getTime()) / (30.44 * 86_400_000));
  if (months < 24) return months === 1 ? "Waiting 1 month" : `Waiting ${months} months`;
  return `Waiting ${Math.floor(months / 12)} years`;
}

/** Waiting for Godot (Settings > Extras > Easter eggs): the released movie missing the longest since it was out to
 * download (half a year at least: the server's pick). */
function Godot({ since }: { since: string }) {
  return (
    <Tooltip content="Waiting for Godot">
      <span className="mt-0.5 flex w-fit cursor-default items-center gap-1 text-xs font-medium text-warning tabular-nums">
        <Hourglass className="size-3" strokeWidth={2.5} /> {waited(since)}
      </span>
    </Tooltip>
  );
}

function MovieRow({ movie, kind, godot, selection, queued }: { movie: Movie; kind: Kind; godot?: string | null; selection: Selection; queued?: QueueEntry }) {
  const run = useRunCommand();
  const missingLimit = useMissingSearchLimit();
  const searching = useCommandRunning("movies_search", movie.id);
  const state = releaseState(movie);
  return (
    <WantedRowFrame
      id={movie.id}
      to={`/movies/${movie.id}`}
      label={movie.title}
      selection={selection}
      action={
        <Tooltip content="Automatic search">
          <Button variant="ghost" size="icon-sm" disabled={searching} onClick={() => run.mutate({ name: "movies_search", movieIds: [movie.id], qualityUpgradesOnly: kind === "cutoff" })} aria-label={`Search for ${movie.title}`}>
            {searching ? <Loader2 className="animate-spin" /> : <Search />}
          </Button>
        </Tooltip>
      }
      title={
        <>
          <Poster path={movie.poster_path} title={movie.title} mediaType="movie" size="w92" className="w-9 rounded" />
          <span className="min-w-0">
            <span className="flex min-w-0 items-center gap-2 font-medium hover:text-primary">
              <MonitoredIcon monitored={movie.monitored} />
              <span className="truncate">{movie.title}</span>
            </span>
            <span className="text-xs text-muted-foreground">
              {movie.year || "TBA"} · {movie.quality_profile_name ?? "No profile"}
            </span>
            {queued && <InQueue item={queued} kind={kind} />}
            {godot && <Godot since={godot} />}
          </span>
        </>
      }
    >
      <span className="hidden text-muted-foreground md:block">
        {kind === "cutoff" ? (
          <>
            <Badge variant="warning" className="font-medium">
              {movie.movie_file?.quality?.quality.name ?? "Unknown"}
            </Badge>
            <UpgradeSearches title={movie} />
          </>
        ) : (
          // where it can be watched today; and, while it isn't out to download, when it will be
          <span className="flex flex-col">
            <span className="text-foreground">{state.label}</span>
            {state.waiting && <span className="text-xs tabular-nums">{homeReleaseLine(state.next)}</span>}
            {!movie.is_available && <span className="text-xs">Search from: {availabilityLabel(movie.minimum_availability)}</span>}
            <MissingSearches movie={movie} limit={missingLimit} />
          </span>
        )}
      </span>
      <span className="hidden text-muted-foreground tabular-nums md:block">
        {kind === "cutoff" ? (
          movie.year || "TBA"
        ) : state.date ? (
          <Tooltip content={`In theaters ${movie.in_cinemas ?? "—"} · Streaming ${movie.digital_release ?? "—"} · Disc ${movie.physical_release ?? "—"}`}>
            <span className="cursor-default">{/^\d{4}-\d{2}-\d{2}$/.test(state.date) ? new Date(`${state.date}T12:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" }) : state.date}</span>
          </Tooltip>
        ) : (
          "—"
        )}
      </span>
      <LastSearched value={movie.last_search_time} />
    </WantedRowFrame>
  );
}

function EpisodeRow({ episode, kind, selection, queued }: { episode: Episode; kind: Kind; selection: Selection; queued?: QueueEntry }) {
  const run = useRunCommand();
  const series = episode.series!;
  const searching = useEpisodeSearchRunning(series.id, { episodeId: episode.id });
  return (
    <WantedRowFrame
      id={episode.id}
      to={`/tv/${series.id}`}
      label={`${series.title} ${episodeCode(episode)}`}
      selection={selection}
      action={
        <Tooltip content="Automatic search">
          <Button variant="ghost" size="icon-sm" disabled={searching} onClick={() => run.mutate({ name: "episode_search", seriesId: series.id, episodeIds: [episode.id], qualityUpgradesOnly: kind === "cutoff" })} aria-label={`Search for ${series.title} ${episodeCode(episode)}`}>
            {searching ? <Loader2 className="animate-spin" /> : <Search />}
          </Button>
        </Tooltip>
      }
      title={
        <>
          <Poster path={series.poster_path} title={series.title} mediaType="tv" size="w92" className="w-9 rounded" />
          <span className="min-w-0">
            <span className="flex min-w-0 items-center gap-2 font-medium hover:text-primary">
              <MonitoredIcon monitored={series.monitored && episode.monitored} />
              <span className="truncate">{series.title}</span>
            </span>
            <span className="block truncate text-xs text-muted-foreground">
              {episodeCode(episode)} · {episode.title || "TBA"}
            </span>
            {queued && <InQueue item={queued} kind={kind} />}
          </span>
        </>
      }
    >
      <span className="hidden text-muted-foreground md:block">
        {kind === "cutoff" ? (
          <>
            <Badge variant="warning" className="font-medium">
              {episode.episode_file?.quality?.quality.name ?? "Unknown"}
            </Badge>
            <UpgradeSearches title={episode} />
          </>
        ) : (
          <span className="tabular-nums">{episodeCode(episode)}</span>
        )}
      </span>
      <span className="hidden text-muted-foreground tabular-nums md:block">{kind === "cutoff" ? series.year || "TBA" : formatAirDate(episode.air_date)}</span>
      <LastSearched value={episode.last_search_time} />
    </WantedRowFrame>
  );
}

function WantedPage({ kind }: { kind: Kind }) {
  const [params, setParams] = useSearchParams();
  const media: MediaType = params.get("media") === "tv" ? "tv" : "movie";
  const copy = COPY[kind][media];
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const monitored = params.get("monitored") !== "false";
  // Missing's Available to download (movies): only the ones out on digital or disc, for Search all too
  const available = kind === "missing" && media === "movie" && params.get("available") === "true";
  // Missing's Not queued: only the ones without a download in the queue (Search all leaves those out anyway)
  const notQueued = kind === "missing" && params.get("not_queued") === "true";
  // Cutoff Unmet's Not upgrading: searched without an upgrade too many times
  const stuck = kind === "cutoff" && params.get("stuck") === "true";
  const [confirm, setConfirm] = useState(false);
  const run = useRunCommand();
  const searchingAll = useCommandRunning(copy.command);
  const eggs = useExtras()?.easter_eggs ?? false;
  const queuedMovies = useQueuedMovies();
  const queuedEpisodes = useQueuedEpisodes();
  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ["wanted", media, kind, page, monitored, stuck, available, notQueued],
    queryFn: () =>
      api<Paged<Movie | Episode>>(`/wanted/${media === "tv" ? "tv/" : ""}${kind}?page=${page}&page_size=${PAGE_SIZE}&monitored=${monitored}${stuck ? "&stuck=true" : ""}${available ? "&available=true" : ""}${notQueued ? "&not_queued=true" : ""}`),
    // the last page stays up while the next loads, but never movies for episodes or the other way round
    placeholderData: (previous, query) => (query?.queryKey[1] === media ? keepPreviousData(previous) : undefined),
  });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const go = (next: { page?: number; monitored?: boolean; media?: MediaType; stuck?: boolean; available?: boolean; notQueued?: boolean }) => {
    const p = new URLSearchParams(params);
    if (next.page !== undefined) {
      if (next.page <= 1) p.delete("page");
      else p.set("page", String(next.page));
    }
    if (next.monitored !== undefined) {
      if (next.monitored) p.delete("monitored");
      else p.set("monitored", "false");
      p.delete("page");
    }
    if (next.media !== undefined) {
      if (next.media === "movie") p.delete("media");
      else p.set("media", next.media);
      p.delete("page");
    }
    if (next.stuck !== undefined) {
      if (next.stuck) p.set("stuck", "true");
      else p.delete("stuck");
      p.delete("page");
    }
    if (next.available !== undefined) {
      if (next.available) p.set("available", "true");
      else p.delete("available");
      p.delete("page");
    }
    if (next.notQueued !== undefined) {
      if (next.notQueued) p.set("not_queued", "true");
      else p.delete("not_queued");
      p.delete("page");
    }
    setParams(p);
  };
  const [one, many] = copy.noun;
  const qc = useQueryClient();
  const stopped = kind === "cutoff" ? (data?.stopped_total ?? 0) : 0;
  const stuckTotal = kind === "cutoff" ? (data?.stuck_total ?? 0) : 0;
  // Lower profile: the picked titles, or (null) every one not upgrading; undefined: closed
  const [lower, setLower] = useState<number[] | null | undefined>(undefined);
  // select mode, as on the Movies and TV pages: search, edit (profile, monitoring, ...) and for episodes monitor
  const records = useMemo(() => data?.records ?? [], [data]);
  const shownIds = useMemo(() => records.map((r) => r.id), [records]);
  const selection = useSelection(shownIds);
  const chosen = selection.ids;
  const [bulk, setBulk] = useState<"edit" | "search" | null>(null);
  const chosenEpisodes = useMemo(() => (media === "tv" ? (records as Episode[]).filter((e) => chosen.includes(e.id) && e.series) : []), [media, records, chosen]);
  const chosenSeries = useMemo(() => [...new Set(chosenEpisodes.map((e) => e.series!.id))], [chosenEpisodes]);
  const searchChosen = () => {
    // Cutoff Unmet's searches only grab a better quality than the file
    const qualityUpgradesOnly = kind === "cutoff";
    if (media === "movie") run.mutate({ name: "movies_search", movieIds: chosen, qualityUpgradesOnly });
    else
      for (const seriesId of chosenSeries) {
        run.mutate({ name: "episode_search", seriesId, episodeIds: chosenEpisodes.filter((e) => e.series!.id === seriesId).map((e) => e.id), qualityUpgradesOnly });
      }
    setBulk(null);
  };
  const monitor = useMutation({
    mutationFn: (monitored: boolean) => api<{ episode_ids: number[] }>("/episode/monitor", { method: "PUT", body: { episode_ids: chosen, monitored } }),
    onSuccess: (r, monitored) => {
      for (const key of ["wanted", "series", "calendar"]) qc.invalidateQueries({ queryKey: [key] });
      toast.success(`${r.episode_ids.length.toLocaleString()} episode${r.episode_ids.length === 1 ? "" : "s"} ${monitored ? "monitored" : "unmonitored"}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const lookAgain = useMutation({
    mutationFn: () => api<{ reset: number }>("/wanted/cutoff/look-again", { body: { media_type: media } }),
    onSuccess: () => {
      for (const key of ["wanted", "movies", "series"]) qc.invalidateQueries({ queryKey: [key] });
      toast.success(`The upgrade search will look for ${stopped.toLocaleString()} ${stopped === 1 ? one : many} again`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <>
      <PageHeader
        title={TITLES[kind].title}
        description={data ? `${data.total.toLocaleString()} ${data.total === 1 ? one : many}` : undefined}
        actions={
          <>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={!monitored} onCheckedChange={(on) => go({ monitored: !on })} />
              Unmonitored
            </label>
            {kind === "missing" && media === "movie" && (
              <label className="flex items-center gap-2 text-sm">
                <Switch checked={available} onCheckedChange={(on) => go({ available: on })} />
                Available to download
                {data?.available_total !== undefined && <span className="text-muted-foreground tabular-nums">{data.available_total.toLocaleString()}</span>}
              </label>
            )}
            {kind === "missing" && (
              <label className="flex items-center gap-2 text-sm">
                <Switch checked={notQueued} onCheckedChange={(on) => go({ notQueued: on })} />
                Not queued
                {data?.not_queued_total !== undefined && <span className="text-muted-foreground tabular-nums">{data.not_queued_total.toLocaleString()}</span>}
              </label>
            )}
            {kind === "cutoff" && <AutomaticSearch />}
            {(stuck || stuckTotal > 0) && (
              <label className="flex items-center gap-2 text-sm">
                <Switch checked={stuck} onCheckedChange={(on) => go({ stuck: on })} />
                Not upgrading <span className="text-muted-foreground tabular-nums">{stuckTotal.toLocaleString()}</span>
              </label>
            )}
            {stuck && stuckTotal > 0 && (
              <Button variant="outline" onClick={() => setLower(null)}>
                <ChevronsDown /> Lower profiles
              </Button>
            )}
            {stopped > 0 && (
              <Tooltip content="Look again">
                <Button variant="outline" disabled={lookAgain.isPending} onClick={() => lookAgain.mutate()}>
                  {lookAgain.isPending ? <Loader2 className="animate-spin" /> : <RotateCcw />} Look again ({stopped.toLocaleString()})
                </Button>
              </Tooltip>
            )}
            {records.length > 0 && <SelectModeButton selection={selection} />}
            <Button disabled={!data?.total || searchingAll} onClick={() => setConfirm(true)}>
              {searchingAll ? <Loader2 className="animate-spin" /> : <Search />} Search all
            </Button>
          </>
        }
      />
      <MediaTabs value={media} onChange={(v) => go({ media: v })} className="mb-4" />
      {isLoading ? (
        <Card>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex items-center gap-3 border-b px-5 py-3 last:border-0">
              <Skeleton className="h-12 w-9 rounded" />
              <Skeleton className="h-4 flex-1" />
              <Skeleton className="h-4 w-24" />
            </div>
          ))}
        </Card>
      ) : !data || data.records.length === 0 ? (
        <EmptyState icon={CheckCheck} title={stuck ? "Everything Is Upgrading" : TITLES[kind].empty} description={monitored ? undefined : `None among unmonitored ${many} either`} />
      ) : (
        <>
          <Card className={cn("overflow-hidden transition-opacity", selection.active ? SELECT_LIST : LIST, isPlaceholderData && "opacity-70")}>
            <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", ROW)}>
              {selection.active && <SelectAllBox selection={selection} total={records.length} />}
              <span>{media === "movie" ? "Movie" : "Series"}</span>
              <span>{kind === "cutoff" ? "Current quality" : media === "movie" ? "Release" : "Episode"}</span>
              <span>{kind === "cutoff" ? "Year" : media === "movie" ? "Date" : "Air date"}</span>
              <span>Last searched</span>
              <span />
            </div>
            {media === "movie"
              ? (data.records as Movie[]).map((m) => <MovieRow key={m.id} movie={m} kind={kind} godot={eggs && data.godot?.movie_id === m.id ? data.godot.since : null} selection={selection} queued={queuedMovies.get(m.id)} />)
              : (data.records as Episode[]).map((e) => <EpisodeRow key={e.id} episode={e} kind={kind} selection={selection} queued={queuedEpisodes.get(e.id)} />)}
          </Card>
          <Pager page={page} pages={pages} onPage={(next) => go({ page: next })} />
        </>
      )}
      <SelectionBar selection={selection} total={records.length}>
        <BarAction icon={Search} label="Search" disabled={chosen.length === 0} onClick={() => (chosen.length > 25 ? setBulk("search") : searchChosen())} />
        {media === "tv" && (
          <>
            <BarAction icon={Eye} label="Monitor" disabled={chosen.length === 0 || monitor.isPending} onClick={() => monitor.mutate(true)} />
            <BarAction icon={EyeClosed} label="Unmonitor" disabled={chosen.length === 0 || monitor.isPending} onClick={() => monitor.mutate(false)} />
          </>
        )}
        {kind === "cutoff" && <BarAction icon={ChevronsDown} label="Lower profile" disabled={chosen.length === 0} onClick={() => setLower(chosen)} />}
        <BarAction icon={Pencil} label={media === "movie" ? "Edit" : "Edit series"} disabled={chosen.length === 0} onClick={() => setBulk("edit")} />
      </SelectionBar>
      {lower !== undefined && <LowerProfilesDialog media={media} ids={lower} monitored={monitored} onClose={() => setLower(undefined)} />}
      {bulk === "edit" &&
        (media === "movie" ? (
          <BulkEditMoviesDialog ids={chosen} open onOpenChange={(o) => setBulk(o ? "edit" : null)} />
        ) : (
          <BulkEditSeriesDialog ids={chosenSeries} open onOpenChange={(o) => setBulk(o ? "edit" : null)} />
        ))}
      <ConfirmDialog
        open={bulk === "search"}
        onOpenChange={(o) => setBulk(o ? "search" : null)}
        title={media === "movie" ? `Search for ${capitalized(titles("movie", chosen.length))}?` : `Search for ${chosen.length.toLocaleString()} Episodes?`}
        description={media === "movie" ? "The best release is grabbed for each one that's missing or below its cutoff." : "The best releases are grabbed for every monitored episode."}
        confirmLabel="Search"
        destructive={false}
        onConfirm={searchChosen}
      />
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Search for All ${data?.total ?? ""} ${kind === "missing" ? (available ? "Available Missing" : "Missing") : "Cutoff Unmet"} ${capitalized(many)}?`}
        description={`${copy.confirm}${kind === "cutoff" ? " Titles that stopped looking after their searches are skipped." : ""} Large libraries take a while and use your indexers' API limits.`}
        confirmLabel="Search all"
        destructive={false}
        pending={run.isPending}
        onConfirm={() => run.mutate({ name: copy.command, availableOnly: available }, { onSuccess: () => setConfirm(false) })}
      />
    </>
  );
}

export const WantedMissingPage = () => <WantedPage key="missing" kind="missing" />;
export const WantedCutoffPage = () => <WantedPage key="cutoff" kind="cutoff" />;
