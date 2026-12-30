import {
  ArrowDownNarrowWide,
  ArrowDownToLine,
  ArrowUpNarrowWide,
  EllipsisVertical,
  FolderPen,
  LayoutGrid,
  List,
  Pencil,
  Plus,
  RefreshCw,
  Search,
  SearchX,
  Star,
  Tags,
  Trash2,
  Tv,
  X,
} from "lucide-react";
import { type CSSProperties, type MouseEvent, type ReactNode, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { GenreSelect, hasGenre } from "@/components/library/Genres";
import { BulkDeleteDialog, DowngradeDialog, BulkEditSeriesDialog, BulkTagsDialog, RenameFoldersDialog, titles } from "@/components/library/BulkDialogs";
import { CutoffMark, InfoButton, LibraryMark, type LibraryState, MarkLegend, MonitoredIcon, MonitoredMark, PosterFrame, SeriesStatusMark } from "@/components/library/PosterBits";
import {
  InfoLines,
  type InfoOption,
  POSTER_SIZES,
  PosterInfoMenu,
  cardHeight,
  cardWidth,
  channels,
  languageList,
  lineCount,
  shortDate,
  usePosterInfo,
  usePosterSize,
} from "@/components/library/PosterInfo";
import { CustomFilterMenu } from "@/components/library/CustomFilters";
import { BarAction, SelectAllBox, SelectMark, type Selection, SelectionBar, SelectModeButton, SelectRow, useSelection } from "@/components/library/Selection";
import { LetterJump, useLetterRoom } from "@/components/library/LetterJump";
import { type ListPosition, VirtualGrid, VirtualRows } from "@/components/library/VirtualGrid";
import { CertificationBadge, Poster, RatingBadges, TitleMeta, formatRuntime, seriesYears, statusLabel, useShowImdb } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, Tooltip } from "@/components/ui/menus";
import { Card } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { useQueuedSeries, useRunCommand } from "@/lib/movies";
import { type CustomFilter, compareBy, isFilterList, matches as matchesFilter } from "@/lib/customFilters";
import { SERIES_FIELDS, sortable } from "@/lib/libraryFields";
import { usePreference } from "@/lib/preferences";
import { formatAirDate, useSeriesList } from "@/lib/tv";
import type { QueueItem, Series } from "@/lib/types";
import { posterImage } from "@/lib/posters";
import { capitalized, cn, compareRaw, compareText, formatBytes, textWidth } from "@/lib/utils";
import { useTags } from "@/pages/movies/MovieDialogs";
import { LibrarySkeleton } from "@/pages/movies/MoviesPage";

type Filter = "all" | "monitored" | "unmonitored" | "missing" | "complete" | "continuing" | "ended";
type SortKey = "title" | "year" | "added" | "next" | "size" | "imdb";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All series" },
  { value: "monitored", label: "Monitored" },
  { value: "unmonitored", label: "Unmonitored" },
  { value: "missing", label: "Missing episodes" },
  { value: "complete", label: "Complete" },
  { value: "continuing", label: "Continuing" },
  { value: "ended", label: "Ended" },
];
const SORTS: { value: SortKey; label: string }[] = [
  { value: "title", label: "Title" },
  { value: "year", label: "Year" },
  { value: "added", label: "Date added" },
  { value: "next", label: "Next airing" },
  { value: "size", label: "Size on disk" },
  { value: "imdb", label: "IMDb rating" },
];

const FIELDS = new Map(SERIES_FIELDS.map((f) => [f.key, f]));
const NO_QUEUE = new Set<number>();

/** The usual sorts, then every other field a custom filter knows (`f:<key>`). */
const SORT_OPTIONS = [
  ...SORTS.map((o) => ({ ...o, group: "Common" })),
  ...sortable(SERIES_FIELDS)
    .filter((f) => !SORTS.some((o) => o.value === f.key))
    .map((f) => ({ value: `f:${f.key}`, label: f.label, group: f.group })),
];
type SeriesInfo =
  | "tmdb"
  | "runtime"
  | "quality"
  | "profile"
  | "episodes"
  | "network"
  | "size"
  | "next"
  | "added"
  | "status"
  | "seasons"
  | "resolution"
  | "video"
  | "hdr"
  | "audio"
  | "audio_languages"
  | "subtitles"
  | "release_group";

/** In the owner's order: runtime, file quality and profile first. File details are what most episode files are. */
const SERIES_INFO: readonly InfoOption<SeriesInfo>[] = [
  { key: "tmdb", label: "TMDB rating" },
  { key: "runtime", label: "Episode runtime" },
  { key: "quality", label: "File quality" },
  { key: "profile", label: "Quality profile" },
  { key: "episodes", label: "Episodes on disk" },
  { key: "network", label: "Network" },
  { key: "size", label: "Size on disk" },
  { key: "next", label: "Next airing" },
  { key: "added", label: "Date added" },
  { key: "status", label: "Status" },
  { key: "seasons", label: "Seasons" },
  { key: "resolution", label: "Resolution", file: true },
  { key: "video", label: "Video codec", file: true },
  { key: "hdr", label: "HDR", file: true },
  { key: "audio", label: "Audio", file: true },
  { key: "audio_languages", label: "Audio languages", file: true },
  { key: "subtitles", label: "Subtitles", file: true },
  { key: "release_group", label: "Release group", file: true },
];

const SERIES_STATES: LibraryState[] = ["downloaded", "partial", "downloading", "missing", "notOut", "notDownloaded"];

function tmdbRating(value: number | null | undefined): ReactNode {
  if (value == null) return "—";
  return (
    <span className="inline-flex items-center gap-0.5">
      <Star className="size-3 fill-info text-info" />
      {value.toFixed(1)}
    </span>
  );
}

function infoLines(s: Series, info: SeriesInfo[]) {
  const files = s.statistics.files;
  const value: Record<SeriesInfo, () => { label: ReactNode; value: ReactNode }> = {
    tmdb: () => ({ label: "TMDB", value: tmdbRating(s.ratings.tmdb?.value) }),
    runtime: () => ({ label: "Runtime", value: formatRuntime(s.runtime) ?? "—" }),
    quality: () => ({ label: "Quality", value: files?.quality ?? "—" }),
    profile: () => ({ label: "Profile", value: s.quality_profile_name ?? "None" }),
    episodes: () => ({ label: "Episodes", value: `${s.statistics.episode_file_count}/${s.statistics.episode_count}` }),
    network: () => ({ label: "Network", value: s.network ?? "—" }),
    size: () => ({ label: "Size", value: s.statistics.size_on_disk ? formatBytes(s.statistics.size_on_disk) : "—" }),
    next: () => ({ label: "Next", value: s.statistics.next_airing ? formatAirDate(s.statistics.next_airing.slice(0, 10)) : "—" }),
    added: () => ({ label: "Added", value: shortDate(s.added) }),
    status: () => ({ label: "Status", value: statusLabel(s.status) ?? "—" }),
    seasons: () => ({ label: "Seasons", value: s.seasons.filter((n) => n.season_number > 0).length }),
    resolution: () => ({ label: "Resolution", value: files?.resolution ?? "—" }),
    video: () => ({ label: "Video", value: files?.video_codec ?? "—" }),
    hdr: () => ({ label: "HDR", value: files?.resolution ? files.video_dynamic_range_type || "SDR" : "—" }),
    audio: () => ({ label: "Audio", value: [files?.audio_codec, channels(files?.audio_channels)].filter(Boolean).join(" ") || "—" }),
    audio_languages: () => ({ label: "Languages", value: languageList(files?.audio_languages) }),
    subtitles: () => ({ label: "Subtitles", value: languageList(files?.subtitles) }),
    release_group: () => ({ label: "Group", value: files?.release_group ?? "—" }),
  };
  return info.map((key) => ({ key, ...value[key]() }));
}

/** An ended series' last year on the air, for its years under the poster. */
function endYear(s: Series): number | null {
  return s.status === "ended" && s.last_aired ? Number(s.last_aired.slice(0, 4)) : null;
}

/** Managed by hand: nothing is searched or grabbed for it automatically. */
const byHand = (s: Series) => !s.monitored || s.quality_profile_id === null;

/** The poster's library mark, from the episodes on disk out of the ones wanted (Sonarr's counts): all of them, some
 * (a dashed book), none (missing while Mastarr looks for them), nothing aired yet, or downloading now. */
function seriesMark(s: Series, queueItem?: QueueItem) {
  const { episode_file_count: have, episode_count: want } = s.statistics;
  if (queueItem) return <LibraryMark state="downloading" label={`Downloading ${Math.round(queueItem.progress * 100)}%`} />;
  if (want === 0) return have > 0 ? <LibraryMark state="downloaded" /> : <LibraryMark state="notOut" />;
  const state: LibraryState = have >= want ? "downloaded" : have > 0 ? "partial" : byHand(s) ? "notDownloaded" : "missing";
  return <LibraryMark state={state} label={state === "partial" ? `${have} of ${want} episodes` : undefined} />;
}

function cutoffMark(series: Series) {
  const unmet = series.statistics.cutoff_unmet_count ?? 0;
  const stopped = series.statistics.upgrade_stopped_count ?? 0;
  if (unmet === 0 || !series.monitored) return null;
  const episodes = (n: number) => `${n} episode${n === 1 ? "" : "s"}`;
  return stopped >= unmet ? (
    <CutoffMark stopped label={`${episodes(unmet)} below the profile's cutoff: the upgrade search found nothing better and stopped looking`} />
  ) : (
    <CutoffMark stopped={false} label={`${episodes(unmet)} below the profile's cutoff: upgrades are grabbed when they turn up${stopped ? ` (the upgrade search gave up on ${stopped})` : ""}`} />
  );
}

function sortTitle(s: Series): string {
  return s.sort_title; // SeriesTitleNormalizer, made by the server
}

function missing(s: Series): number {
  return Math.max(0, s.statistics.episode_count - s.statistics.episode_file_count);
}

function compare(a: Series, b: Series, key: SortKey): number {
  switch (key) {
    case "title":
      return compareText(sortTitle(a), sortTitle(b));
    case "year":
      return a.year - b.year;
    case "added":
      return compareRaw(a.added ?? "", b.added ?? "");
    case "next":
      return compareRaw(a.statistics.next_airing ?? "9999", b.statistics.next_airing ?? "9999");
    case "size":
      return a.statistics.size_on_disk - b.statistics.size_on_disk;
    case "imdb":
      return (a.ratings.imdb?.value ?? -1) - (b.ratings.imdb?.value ?? -1);
  }
}

function matches(s: Series, filter: Filter): boolean {
  switch (filter) {
    case "all":
      return true;
    case "monitored":
      return s.monitored;
    case "unmonitored":
      return !s.monitored;
    case "missing":
      return s.monitored && missing(s) > 0;
    case "complete":
      return s.statistics.episode_count > 0 && missing(s) === 0;
    case "continuing":
      return s.status === "continuing" || s.status === "upcoming";
    case "ended":
      return s.status === "ended";
  }
}

function SeriesCard({ series, queueItem, info, imdb, selection }: { series: Series; queueItem?: QueueItem; info: SeriesInfo[]; imdb: boolean; selection: Selection }) {
  const selected = selection.has(series.id);
  const body = (
    <>
      <PosterFrame
        poster={
          <Poster
            path={series.poster_path}
            image={series.poster_art ? posterImage(series.poster_art, 400) : null}
            title={series.title}
            mediaType="tv"
            size="w342"
            className="w-full"
            highlight={!selection.active}
          >
            {selection.active && <SelectMark selected={selected} />}
          </Poster>
        }
        marks={
          <>
            <MonitoredMark monitored={series.monitored} profile={series.quality_profile_id !== null} />
            {seriesMark(series, queueItem)}
            {cutoffMark(series)}
            <SeriesStatusMark status={series.status} />
          </>
        }
        info={
          <InfoButton title={series.title}>
            <SeriesDetails series={series} />
          </InfoButton>
        }
      />
      {series.poster_art?.hide_title ? (
        <div className="mt-1.5" />
      ) : (
        <div className={cn("mt-1.5 truncate text-sm font-medium", !selection.active && "group-hover:text-primary")} title={series.title}>
          {series.title}
        </div>
      )}
      <TitleMeta year={series.year} endYear={endYear(series)} certification={series.certification} imdb={imdb ? series.ratings.imdb?.value : undefined} />
      <InfoLines lines={infoLines(series, info)} />
    </>
  );
  if (selection.active) {
    return (
      // a div, so the tray's info button isn't a button inside a button
      <div
        role="button"
        tabIndex={0}
        onClick={(e: MouseEvent) => selection.toggle(series.id, e.shiftKey)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            selection.toggle(series.id, e.shiftKey);
          }
        }}
        aria-pressed={selected}
        aria-label={`Select ${series.title}`}
        className="group block w-full cursor-pointer rounded-md text-center select-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {body}
      </div>
    );
  }
  return (
    <Link to={`/tv/${series.id}`} className="group block rounded-md text-center">
      {body}
    </Link>
  );
}

function SeriesDetails({ series }: { series: Series }) {
  return (
    <div className="flex flex-col gap-2.5 text-sm">
      <div>
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="font-medium">{series.title}</span>
          <span className="text-muted-foreground tabular-nums">{seriesYears(series)}</span>
          <CertificationBadge value={series.certification} />
        </div>
        <div className="mt-0.5 text-xs text-muted-foreground">{[series.network, statusLabel(series.status), series.genres.slice(0, 3).join(", ")].filter(Boolean).join(" · ")}</div>
      </div>
      <RatingBadges ratings={series.ratings} />
      {series.overview && <p className="text-xs text-foreground/85">{series.overview}</p>}
      <dl className="grid grid-cols-[96px_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">Episodes</dt>
        <dd>
          {series.statistics.episode_file_count} of {series.statistics.episode_count} on disk
        </dd>
        <dt className="text-muted-foreground">Next airing</dt>
        <dd>{series.statistics.next_airing ?? "—"}</dd>
        <dt className="text-muted-foreground">Profile</dt>
        <dd>{series.quality_profile_name ?? "—"}</dd>
        <dt className="text-muted-foreground">Size</dt>
        <dd>{formatBytes(series.statistics.size_on_disk)}</dd>
      </dl>
    </div>
  );
}

// The rows are virtualised, so they can't share a grid's columns: the network and profile columns are measured to
// their longest value instead (--table-cols on the card), so nothing wraps or cuts off while there's room
const TABLE_GRID = "lg:grid lg:[grid-template-columns:var(--table-cols)] lg:items-center lg:gap-4";

export function SeriesPage() {
  const { data: series, isLoading } = useSeriesList();
  const run = useRunCommand();
  const [params, setParams] = useSearchParams();
  const [view, changeView] = usePreference<"posters" | "table">("series.view", "posters", (v): v is "posters" | "table" => v === "posters" || v === "table");
  const [info, setInfo] = usePosterInfo<SeriesInfo>("series.posterInfo", SERIES_INFO);
  const [size, setSize] = usePosterSize("series.posterSize");
  const [imdb, setImdb] = useShowImdb();
  const queued = useQueuedSeries();
  const width = POSTER_SIZES[size].width;
  const [bulk, setBulk] = useState<"edit" | "tags" | "delete" | "search" | "downgrade" | "folders" | null>(null);
  const [text, setText] = useState(params.get("q") ?? "");
  const filter = (params.get("filter") as Filter) ?? "all";
  const sort = params.get("sort") ?? "title";
  const descending = params.get("dir") === "desc";
  const list = useRef<ListPosition>(null);
  const [customFilters, setCustomFilters] = usePreference<CustomFilter[]>("series.customFilters", [], isFilterList);
  const custom = customFilters.find((f) => f.id === params.get("cf")) ?? null;
  const genre = params.get("genre");
  const { data: tags } = useTags();
  const ctx = useMemo(() => ({ tags: new Map((tags ?? []).map((t) => [t.id, t.label])), queued: NO_QUEUE }), [tags]);
  const setParam = (key: string, value: string | null) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (!value) next.delete(key);
        else next.set(key, value);
        return next;
      },
      { replace: true },
    );
  useEffect(() => {
    const id = window.setTimeout(() => setParam("q", text.trim() || null), 200);
    return () => window.clearTimeout(id);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [text]);
  const shown = useMemo(() => {
    const needle = (params.get("q") ?? "").toLowerCase();
    const rows = (series ?? []).filter(
      (s) => matches(s, filter) && hasGenre(s, genre) && (!custom || matchesFilter(custom, s, FIELDS, ctx)) && (!needle || s.title.toLowerCase().includes(needle) || (s.network ?? "").toLowerCase().includes(needle)),
    );
    const field = sort.startsWith("f:") ? FIELDS.get(sort.slice(2)) : undefined;
    const order = (a: Series, b: Series) => (field ? compareBy(field, a, b, ctx, descending) : (descending ? -1 : 1) * compare(a, b, (SORTS.some((o) => o.value === sort) ? sort : "title") as SortKey));
    return rows.sort((a, b) => order(a, b) || compareText(sortTitle(a), sortTitle(b)));
  }, [series, filter, sort, descending, params, custom, ctx]);
  const { room, toolbar: toolbarRoom } = useLetterRoom(sort === "title" ? shown.length : 0);
  const shownIds = useMemo(() => shown.map((s) => s.id), [shown]);
  const selection = useSelection(shownIds);
  const chosen = selection.ids;
  const names = useMemo(() => {
    const byId = new Map(shown.map((s) => [s.id, s.title]));
    return chosen.map((id) => byId.get(id) ?? "");
  }, [shown, chosen]);
  const chosenBytes = useMemo(() => {
    const picked = new Set(chosen);
    return shown.filter((s) => picked.has(s.id)).reduce((sum, s) => sum + s.statistics.size_on_disk, 0);
  }, [shown, chosen]);
  const search = () => {
    run.mutate({ name: "episode_search", seriesIds: chosen });
    setBulk(null);
  };
  const grid = TABLE_GRID;
  const columns = useMemo(() => {
    const network = textWidth(shown.map((s) => s.network ?? "—"), { min: 88, max: 240 });
    const profile = textWidth(shown.map((s) => s.quality_profile_name ?? "None"), { min: 88, max: 260 });
    // A run of years ("2008–2013") is wider than one year; tabular figures run a little wider than the canvas measures
    const years = textWidth(shown.map((s) => (s.year ? seriesYears(s) : "TBA")), { min: 56, max: 120, pad: 4 });
    return `${selection.active ? "20px " : ""}minmax(0,1fr) ${years}px ${network}px ${profile}px 100px 88px`;
  }, [shown, selection.active]);
  const total = series?.length ?? 0;
  const episodes = (series ?? []).reduce((n, s) => n + s.statistics.episode_file_count, 0);
  const onDisk = (series ?? []).reduce((n, s) => n + s.statistics.size_on_disk, 0);

  return (
    <>
      <PageHeader
        title="TV"
        description={series ? `${total} series · ${episodes.toLocaleString()} episodes · ${formatBytes(onDisk)} on disk` : undefined}
        actions={
          <>
            <Button asChild>
              <Link to="/tv/add">
                <Plus /> Add New
              </Link>
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon" aria-label="More actions">
                  <EllipsisVertical />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onSelect={() => run.mutate({ name: "refresh_series" })}>
                  <RefreshCw /> Refresh and scan all
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => run.mutate({ name: "missing_episode_search" })}>
                  <Search /> Search all missing
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />
      <div data-list-toolbar className="sticky top-16 z-20 -mx-4 mb-5 flex flex-wrap items-center gap-2 border-b bg-background px-4 py-2.5 sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8" style={{ paddingRight: toolbarRoom }}>
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Filter by title or network" aria-label="Filter series" className="h-8 pr-8 pl-8" />
          {text && (
            <button type="button" onClick={() => setText("")} className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground" aria-label="Clear filter">
              <X className="size-3.5" />
            </button>
          )}
        </div>
        <Select aria-label="Show" value={filter} onValueChange={(v) => setParam("filter", v === "all" ? null : v)} options={FILTERS} className="h-8" />
        <GenreSelect items={series ?? []} value={genre} onChange={(g) => setParam("genre", g)} />
        <CustomFilterMenu
          filters={customFilters}
          onFiltersChange={setCustomFilters}
          active={custom}
          onActive={(id) => setParam("cf", id)}
          fields={SERIES_FIELDS}
          items={series ?? []}
          ctx={ctx}
          noun="series"
        />
        <Select aria-label="Sort by" value={SORT_OPTIONS.some((o) => o.value === sort) ? sort : "title"} onValueChange={(v) => setParam("sort", v === "title" ? null : v)} options={SORT_OPTIONS} className="h-8" />
        <Tooltip content={descending ? "Descending" : "Ascending"}>
          <Button variant="outline" size="icon-sm" onClick={() => setParam("dir", descending ? null : "desc")} aria-label={descending ? "Sort ascending" : "Sort descending"}>
            {descending ? <ArrowDownNarrowWide /> : <ArrowUpNarrowWide />}
          </Button>
        </Tooltip>
        <div className="ml-auto flex items-center gap-2">
          {total > 0 && <SelectModeButton selection={selection} />}
          {view === "posters" && <PosterInfoMenu options={SERIES_INFO} value={info} onChange={setInfo} size={size} onSize={setSize} imdb={imdb} onImdb={setImdb} legend={<MarkLegend states={SERIES_STATES} seriesStatus />} />}
        <div className="flex items-center gap-1 rounded-lg border p-0.5">
          <Button variant={view === "posters" ? "secondary" : "ghost"} size="icon-sm" className="size-7" onClick={() => changeView("posters")} aria-label="Poster view" aria-pressed={view === "posters"}>
            <LayoutGrid />
          </Button>
          <Button variant={view === "table" ? "secondary" : "ghost"} size="icon-sm" className="size-7" onClick={() => changeView("table")} aria-label="Table view" aria-pressed={view === "table"}>
            <List />
          </Button>
        </div>
        </div>
      </div>
      <div style={{ paddingRight: room }}>
      {isLoading ? (
        <LibrarySkeleton posterWidth={width} />
      ) : total === 0 ? (
        <EmptyState
          icon={Tv}
          title="No Series Yet"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button asChild>
                <Link to="/tv/add">
                  <Plus /> Add New
                </Link>
              </Button>
            </div>
          }
        />
      ) : shown.length === 0 ? (
        <EmptyState
          icon={SearchX}
          title="No Series Match"
          description={`${total} series in the library`}
          action={
            <Button
              variant="outline"
              onClick={() => {
                setText("");
                setParams(new URLSearchParams(), { replace: true });
              }}
            >
              Clear filters
            </Button>
          }
        />
      ) : view === "posters" ? (
        <VirtualGrid ref={list} items={shown} itemKey={(s) => s.id} itemWidth={cardWidth(width)} itemHeight={cardHeight(width, lineCount(SERIES_INFO, info))} renderItem={(s) => <SeriesCard series={s} queueItem={queued.get(s.id)} info={info} imdb={imdb} selection={selection} />} />
      ) : (
        <Card className="overflow-hidden" style={{ "--table-cols": columns } as CSSProperties}>
          <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground lg:grid", grid)}>
            {selection.active && <SelectAllBox selection={selection} total={shown.length} />}
            <span>Title</span>
            <span>Year</span>
            <span>Network</span>
            <span>Profile</span>
            <span>Episodes</span>
            <span className="text-right">Size</span>
          </div>
          <VirtualRows
            ref={list}
            items={shown}
            itemKey={(s) => s.id}
            renderItem={(s) => {
              const cells = (
                <>
                <span className="flex min-w-0 items-center gap-2 font-medium">
                  <MonitoredIcon monitored={s.monitored} />
                  <span className="truncate">{s.title}</span>
                </span>
                <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground lg:contents lg:text-sm">
                  <span className="tabular-nums">{s.year ? seriesYears(s) : "TBA"}</span>
                  <span className="truncate">{s.network ?? "—"}</span>
                  <span className="truncate">{s.quality_profile_name ?? "None"}</span>
                  <span className="tabular-nums">
                    {s.statistics.episode_file_count}/{s.statistics.episode_count}
                  </span>
                  <span className="tabular-nums lg:text-right">{formatBytes(s.statistics.size_on_disk)}</span>
                </span>
                </>
              );
              const row = cn("flex flex-col gap-1.5 border-b px-4 py-3 text-sm transition-colors hover:bg-accent/60 sm:px-5", grid);
              return selection.active ? (
                <SelectRow selection={selection} id={s.id} label={s.title} className={row}>
                  {cells}
                </SelectRow>
              ) : (
                <Link to={`/tv/${s.id}`} className={row}>
                  {cells}
                </Link>
              );
            }}
          />
        </Card>
      )}
      </div>
      {sort === "title" && <LetterJump items={shown} title={sortTitle} list={list} descending={descending} />}
      <SelectionBar selection={selection} total={shown.length}>
        <BarAction icon={Search} label="Search" disabled={chosen.length === 0} onClick={() => (chosen.length > 10 ? setBulk("search") : search())} />
        <BarAction icon={RefreshCw} label="Refresh" disabled={chosen.length === 0} onClick={() => run.mutate({ name: "refresh_series", seriesIds: chosen })} />
        <BarAction icon={Pencil} label="Edit" disabled={chosen.length === 0} onClick={() => setBulk("edit")} />
        <BarAction icon={FolderPen} label="Rename folders" disabled={chosen.length === 0} onClick={() => setBulk("folders")} />
        <BarAction icon={Tags} label="Tags" disabled={chosen.length === 0} onClick={() => setBulk("tags")} />
        <BarAction icon={ArrowDownToLine} label="Downgrade" disabled={chosen.length === 0 || chosenBytes === 0} onClick={() => setBulk("downgrade")} />
        <BarAction icon={Trash2} label="Delete" destructive disabled={chosen.length === 0} onClick={() => setBulk("delete")} />
      </SelectionBar>
      {bulk === "edit" && <BulkEditSeriesDialog ids={chosen} open={bulk === "edit"} onOpenChange={(o) => setBulk(o ? "edit" : null)} />}
      {bulk === "folders" && <RenameFoldersDialog kind="tv" ids={chosen} open={bulk === "folders"} onOpenChange={(o) => setBulk(o ? "folders" : null)} onDone={() => selection.setAll(false)} />}
      {bulk === "tags" && <BulkTagsDialog kind="tv" ids={chosen} open={bulk === "tags"} onOpenChange={(o) => setBulk(o ? "tags" : null)} />}
      {bulk === "downgrade" && <DowngradeDialog kind="tv" ids={chosen} bytes={chosenBytes} open={bulk === "downgrade"} onOpenChange={(o) => setBulk(o ? "downgrade" : null)} onDone={() => selection.setAll(false)} />}
      {bulk === "delete" && <BulkDeleteDialog kind="tv" ids={chosen} names={names} open={bulk === "delete"} onOpenChange={(o) => setBulk(o ? "delete" : null)} onDeleted={() => selection.setAll(false)} />}
      <ConfirmDialog
        open={bulk === "search"}
        onOpenChange={(o) => setBulk(o ? "search" : null)}
        title={`Search for ${capitalized(titles("tv", chosen.length))}?`}
        description="The best releases are grabbed for every monitored episode."
        confirmLabel="Search"
        destructive={false}
        onConfirm={search}
      />
    </>
  );
}
