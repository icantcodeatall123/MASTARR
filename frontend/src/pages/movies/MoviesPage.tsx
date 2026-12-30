import {
  ArrowDownNarrowWide,
  ArrowDownToLine,
  ArrowUpNarrowWide,
  EllipsisVertical,
  FolderPen,
  Film,
  FolderInput,
  LayoutGrid,
  List,
  Pencil,
  Plus,
  RefreshCw,
  Rss,
  Search,
  SearchX,
  Star,
  Tags,
  Trash2,
  X,
} from "lucide-react";
import { type CSSProperties, type MouseEvent, type ReactNode, type Ref, useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { BulkDeleteDialog, DowngradeDialog, BulkEditMoviesDialog, BulkTagsDialog, RenameFoldersDialog, titles } from "@/components/library/BulkDialogs";
import { CutoffMark, InfoButton, LibraryMark, type LibraryState, MarkLegend, MonitoredIcon, MonitoredMark, PosterFrame } from "@/components/library/PosterBits";
import {
  InfoLines,
  type InfoOption,
  POSTER_SIZES,
  PosterInfoMenu,
  bitrate,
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
import { CertificationBadge, Poster, RatingBadges, TitleMeta, formatRuntime, useShowImdb } from "@/components/titles/TitleBits";
import { CardSkeleton } from "@/components/titles/TitleCard";
import { GenreSelect, hasGenre } from "@/components/library/Genres";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, Tooltip } from "@/components/ui/menus";
import { Badge, Card } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { STATUS_CLASS, availabilityLabel, movieStatus, releaseState, useMovies, useQueuedMovies, useRunCommand } from "@/lib/movies";
import { type CustomFilter, compareBy, isFilterList, matches as matchesFilter } from "@/lib/customFilters";
import { MOVIE_FIELDS, sortable } from "@/lib/libraryFields";
import { usePreference } from "@/lib/preferences";
import type { Movie, QueueItem } from "@/lib/types";
import { posterImage } from "@/lib/posters";
import { capitalized, cn, compareRaw, compareText, formatBytes, textWidth } from "@/lib/utils";
import { useTags } from "@/pages/movies/MovieDialogs";

type View = "posters" | "table";
type Filter = "all" | "monitored" | "unmonitored" | "missing" | "downloaded" | "cutoff" | "queued";
type SortKey = "title" | "year" | "added" | "size" | "imdb" | "release";

const FIELDS = new Map(MOVIE_FIELDS.map((f) => [f.key, f]));

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All movies" },
  { value: "monitored", label: "Monitored" },
  { value: "unmonitored", label: "Unmonitored" },
  { value: "missing", label: "Missing" },
  { value: "downloaded", label: "Downloaded" },
  { value: "cutoff", label: "Cutoff unmet" },
  { value: "queued", label: "In queue" },
];

const SORTS: { value: SortKey; label: string }[] = [
  { value: "title", label: "Title" },
  { value: "year", label: "Year" },
  { value: "added", label: "Date added" },
  { value: "release", label: "Release date" },
  { value: "size", label: "Size on disk" },
  { value: "imdb", label: "IMDb rating" },
];

/** The usual sorts, then every other field a custom filter knows (`f:<key>`). */
const SORT_OPTIONS = [
  ...SORTS.map((o) => ({ ...o, group: "Common" })),
  ...sortable(MOVIE_FIELDS)
    .filter((f) => !SORTS.some((o) => o.value === f.key))
    .map((f) => ({ value: `f:${f.key}`, label: f.label, group: f.group })),
];

type MovieInfo =
  | "tmdb"
  | "runtime"
  | "quality"
  | "profile"
  | "status"
  | "size"
  | "release"
  | "added"
  | "availability"
  | "resolution"
  | "video"
  | "hdr"
  | "audio"
  | "audio_languages"
  | "subtitles"
  | "bitrate"
  | "release_group"
  | "edition";

/** In the owner's order: runtime, file quality and profile first. */
const MOVIE_INFO: readonly InfoOption<MovieInfo>[] = [
  { key: "tmdb", label: "TMDB rating" },
  { key: "runtime", label: "Runtime" },
  { key: "quality", label: "File quality" },
  { key: "profile", label: "Quality profile" },
  { key: "status", label: "Status" },
  { key: "size", label: "Size on disk" },
  { key: "release", label: "Release date" },
  { key: "added", label: "Date added" },
  { key: "availability", label: "Search from" },
  { key: "resolution", label: "Resolution", file: true },
  { key: "video", label: "Video codec", file: true },
  { key: "hdr", label: "HDR", file: true },
  { key: "audio", label: "Audio", file: true },
  { key: "audio_languages", label: "Audio languages", file: true },
  { key: "subtitles", label: "Subtitles", file: true },
  { key: "bitrate", label: "Bitrate", file: true },
  { key: "release_group", label: "Release group", file: true },
  { key: "edition", label: "Edition", file: true },
];

const MOVIE_STATES: LibraryState[] = ["downloaded", "downloading", "missing", "notOut", "notDownloaded"];

function tmdbRating(value: number | null | undefined): ReactNode {
  if (value == null) return "—";
  return (
    <span className="inline-flex items-center gap-0.5">
      <Star className="size-3 fill-info text-info" />
      {value.toFixed(1)}
    </span>
  );
}

function infoLines(m: Movie, info: MovieInfo[], queued: boolean) {
  const file = m.movie_file;
  const media = file?.media_info;
  const value: Record<MovieInfo, () => { label: ReactNode; value: ReactNode }> = {
    tmdb: () => ({ label: "TMDB", value: tmdbRating(m.ratings.tmdb?.value) }),
    runtime: () => ({ label: "Runtime", value: formatRuntime(m.runtime) ?? "—" }),
    quality: () => ({ label: "Quality", value: file?.quality?.quality.name ?? "—" }),
    profile: () => ({ label: "Profile", value: m.quality_profile_name ?? "None" }),
    status: () => ({ label: "Status", value: movieStatus(m, queued).label }),
    size: () => ({ label: "Size", value: m.size_on_disk ? formatBytes(m.size_on_disk) : "—" }),
    release: () => {
      const { label, date, next, waiting } = releaseState(m);
      // not out to download yet: when it will be
      return waiting ? { label: next?.label ?? "At home", value: next ? shortDate(next.date) : "TBD" } : { label, value: shortDate(date) };
    },
    added: () => ({ label: "Added", value: shortDate(m.added) }),
    availability: () => ({ label: "Search from", value: availabilityLabel(m.minimum_availability) }),
    resolution: () => ({ label: "Resolution", value: media?.resolution ?? "—" }),
    video: () => ({ label: "Video", value: media ? [media.video_codec, media.video_bit_depth ? `${media.video_bit_depth}-bit` : null].filter(Boolean).join(" ") || "—" : "—" }),
    hdr: () => ({ label: "HDR", value: media ? media.video_dynamic_range_type || "SDR" : "—" }),
    audio: () => ({ label: "Audio", value: media ? [media.audio_codec, channels(media.audio_channels)].filter(Boolean).join(" ") || "—" : "—" }),
    audio_languages: () => ({ label: "Languages", value: languageList(media?.audio_languages.length ? media.audio_languages : file?.languages) }),
    subtitles: () => ({ label: "Subtitles", value: languageList([...(media?.subtitles ?? []), ...(file?.subtitle_languages ?? [])]) }),
    bitrate: () => ({ label: "Bitrate", value: bitrate(media ? media.video_bitrate + media.audio_bitrate : null) ?? "—" }),
    release_group: () => ({ label: "Group", value: file?.release_group ?? "—" }),
    edition: () => ({ label: "Edition", value: file?.edition || "—" }),
  };
  // a line saved before it was taken away (custom formats) is left out
  return info.filter((key) => key in value).map((key) => ({ key, ...value[key]() }));
}

/** Managed by hand: nothing is searched or grabbed for it automatically. */
const byHand = (m: Movie) => !m.monitored || m.quality_profile_id === null;

/** The poster's library mark: downloading, on disk, not out yet, or not on disk (missing while Mastarr looks for it). */
function movieMark(m: Movie, queueItem?: QueueItem) {
  const state: LibraryState = queueItem ? "downloading" : m.has_file ? "downloaded" : !m.is_available ? "notOut" : byHand(m) ? "notDownloaded" : "missing";
  const label = queueItem ? `Downloading ${Math.round(queueItem.progress * 100)}%` : undefined;
  return <LibraryMark state={state} label={label} />;
}

function cutoffMark(m: Movie) {
  if (!m.movie_file?.quality_cutoff_not_met || byHand(m)) return null; // no cutoff without a profile, as on Wanted
  return m.upgrade_stopped ? (
    <CutoffMark stopped label="Upgrade search stopped" />
  ) : (
    <CutoffMark stopped={false} label="Below cutoff" />
  );
}

/** Radarr's sort title (MovieTitleNormalizer, made by the server): "The Matrix" sorts under M. */
function sortTitle(m: Movie): string {
  return m.sort_title;
}

function releaseDate(m: Movie): string {
  return m.physical_release ?? m.digital_release ?? m.in_cinemas ?? "";
}

function compare(a: Movie, b: Movie, key: SortKey): number {
  switch (key) {
    case "title":
      return compareText(sortTitle(a), sortTitle(b));
    case "year":
      return a.year - b.year;
    case "added":
      return compareRaw(a.added ?? "", b.added ?? "");
    case "release":
      return compareRaw(releaseDate(a), releaseDate(b));
    case "size":
      return a.size_on_disk - b.size_on_disk;
    case "imdb":
      return (a.ratings.imdb?.value ?? -1) - (b.ratings.imdb?.value ?? -1);
  }
}

function matches(m: Movie, filter: Filter, queued: Set<number>): boolean {
  switch (filter) {
    case "all":
      return true;
    case "monitored":
      return m.monitored;
    case "unmonitored":
      return !m.monitored;
    case "missing":
      return m.monitored && !m.has_file;
    case "downloaded":
      return m.has_file;
    case "cutoff":
      return !byHand(m) && Boolean(m.movie_file?.quality_cutoff_not_met);
    case "queued":
      return queued.has(m.id);
  }
}

function StatusBadge({ movie, queued }: { movie: Movie; queued: boolean }) {
  const status = movieStatus(movie, queued);
  return (
    <Badge variant={STATUS_CLASS[status.kind].badge} className="px-1.5 py-0 text-[10px]">
      {status.label}
    </Badge>
  );
}

function MovieDetails({ movie, queueItem }: { movie: Movie; queueItem?: QueueItem }) {
  const runtime = formatRuntime(movie.runtime);
  const file = movie.movie_file;
  return (
    <div className="flex flex-col gap-2.5 text-sm">
      <div>
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="font-medium">{movie.title}</span>
          <span className="text-muted-foreground">{movie.year || ""}</span>
          <CertificationBadge value={movie.certification} />
        </div>
        <div className="mt-0.5 text-xs text-muted-foreground">{[runtime, movie.genres.slice(0, 3).join(", "), movie.studio].filter(Boolean).join(" · ")}</div>
      </div>
      <RatingBadges ratings={movie.ratings} />
      {movie.overview && <p className="text-xs text-foreground/85">{movie.overview}</p>}
      <dl className="grid grid-cols-[88px_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
        <dt className="text-muted-foreground">Status</dt>
        <dd>
          <StatusBadge movie={movie} queued={Boolean(queueItem)} />
          {queueItem && <span className="ml-1.5 tabular-nums">{Math.round(queueItem.progress * 100)}%</span>}
        </dd>
        <dt className="text-muted-foreground">Profile</dt>
        <dd>{movie.quality_profile_name ?? "—"}</dd>
        <dt className="text-muted-foreground">Availability</dt>
        <dd>{availabilityLabel(movie.minimum_availability)}</dd>
        {file && (
          <>
            <dt className="text-muted-foreground">File</dt>
            <dd>
              {file.quality?.quality.name ?? "Unknown"} · {formatBytes(file.size)}
            </dd>
          </>
        )}
      </dl>
    </div>
  );
}

function PosterCard({ movie, queueItem, info, imdb, selection }: { movie: Movie; queueItem?: QueueItem; info: MovieInfo[]; imdb: boolean; selection: Selection }) {
  const selected = selection.has(movie.id);
  const body = (
    <>
      <PosterFrame
        poster={
          <Poster
            path={movie.poster_path}
            image={movie.poster_art ? posterImage(movie.poster_art, 400) : null}
            title={movie.title}
            mediaType="movie"
            size="w342"
            className="w-full"
            highlight={!selection.active}
          >
            {selection.active && <SelectMark selected={selected} />}
          </Poster>
        }
        marks={
          <>
            <MonitoredMark monitored={movie.monitored} profile={movie.quality_profile_id !== null} />
            {movieMark(movie, queueItem)}
            {cutoffMark(movie)}
          </>
        }
        info={
          <InfoButton title={movie.title}>
            <MovieDetails movie={movie} queueItem={queueItem} />
          </InfoButton>
        }
      />
      {movie.poster_art?.hide_title ? (
        <div className="mt-1.5" />
      ) : (
        <div className={cn("mt-1.5 truncate text-sm font-medium", !selection.active && "group-hover:text-primary")} title={movie.title}>
          {movie.title}
        </div>
      )}
      <TitleMeta year={movie.year} certification={movie.certification} imdb={imdb ? movie.ratings.imdb?.value : undefined} />
      <InfoLines lines={infoLines(movie, info, Boolean(queueItem))} />
    </>
  );
  if (selection.active) {
    return (
      // a div, so the tray's info button isn't a button inside a button
      <div
        role="button"
        tabIndex={0}
        onClick={(e: MouseEvent) => selection.toggle(movie.id, e.shiftKey)}
        onKeyDown={(e) => {
          if (e.key === "Enter" || e.key === " ") {
            e.preventDefault();
            selection.toggle(movie.id, e.shiftKey);
          }
        }}
        aria-pressed={selected}
        aria-label={`Select ${movie.title}`}
        className="group block w-full cursor-pointer rounded-md text-center select-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
      >
        {body}
      </div>
    );
  }
  return (
    <Link to={`/movies/${movie.id}`} className="group block rounded-md text-center">
      {body}
    </Link>
  );
}

// The rows are virtualised, so they can't share a grid's columns: the profile and quality columns are measured to
// their longest value instead (--table-cols on the card), so nothing wraps or cuts off while there's room
const TABLE_GRID = "lg:grid lg:[grid-template-columns:var(--table-cols)] lg:items-center lg:gap-4";

function MovieTable({ movies, queued, selection, ref }: { movies: Movie[]; queued: Map<number, QueueItem>; selection: Selection; ref?: Ref<ListPosition> }) {
  const grid = TABLE_GRID;
  const columns = useMemo(() => {
    const profile = textWidth(movies.map((m) => m.quality_profile_name ?? "None"), { min: 88, max: 260 });
    const quality = textWidth(movies.map((m) => m.movie_file?.quality?.quality.name ?? "—"), { min: 88, max: 260 });
    return `${selection.active ? "20px " : ""}minmax(0,1fr) 56px ${profile}px ${quality}px 88px 120px`;
  }, [movies, selection.active]);
  return (
    <Card className="overflow-hidden" style={{ "--table-cols": columns } as CSSProperties}>
      <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground lg:grid", grid)}>
        {selection.active && <SelectAllBox selection={selection} total={movies.length} />}
        <span>Title</span>
        <span>Year</span>
        <span>Profile</span>
        <span>Quality</span>
        <span className="text-right">Size</span>
        <span>Status</span>
      </div>
      <VirtualRows
        ref={ref}
        items={movies}
        itemKey={(m) => m.id}
        renderItem={(m) => {
          const cells = (
            <>
            <span className="flex min-w-0 items-center gap-2 font-medium">
              <MonitoredIcon monitored={m.monitored} />
              <span className="truncate">{m.title}</span>
            </span>
            {/* below lg: one line of facts under the title */}
            <span className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground lg:contents lg:text-sm">
              <span className="tabular-nums lg:text-foreground">{m.year || "TBA"}</span>
              <span className="truncate">{m.quality_profile_name ?? "None"}</span>
              <span className="lg:text-foreground">{m.movie_file?.quality?.quality.name ?? "—"}</span>
              <span className="tabular-nums lg:text-right">{m.size_on_disk ? formatBytes(m.size_on_disk) : "—"}</span>
              <span>
                <StatusBadge movie={m} queued={queued.has(m.id)} />
              </span>
            </span>
            </>
          );
          const row = cn("flex flex-col gap-1.5 border-b px-4 py-3 text-sm transition-colors hover:bg-accent/60 sm:px-5", grid);
          return selection.active ? (
            <SelectRow selection={selection} id={m.id} label={m.title} className={row}>
              {cells}
            </SelectRow>
          ) : (
            <Link to={`/movies/${m.id}`} className={row}>
              {cells}
            </Link>
          );
        }}
      />
    </Card>
  );
}

export function LibrarySkeleton({ posterWidth = POSTER_SIZES.medium.width }: { posterWidth?: number }) {
  return (
    <div className="grid justify-between gap-4" style={{ gridTemplateColumns: `repeat(auto-fill, ${cardWidth(posterWidth)}px)` }}>
      {Array.from({ length: 18 }).map((_, i) => (
        <CardSkeleton key={i} posterWidth={posterWidth} />
      ))}
    </div>
  );
}

export function MoviesPage() {
  const navigate = useNavigate();
  const { data: movies, isLoading } = useMovies();
  const queued = useQueuedMovies();
  const run = useRunCommand();
  const [params, setParams] = useSearchParams();
  const [view, changeView] = usePreference<View>("movies.view", "posters", (v): v is View => v === "posters" || v === "table");
  const [info, setInfo] = usePosterInfo<MovieInfo>("movies.posterInfo", MOVIE_INFO);
  const [size, setSize] = usePosterSize("movies.posterSize");
  const [imdb, setImdb] = useShowImdb();
  const width = POSTER_SIZES[size].width;
  const [bulk, setBulk] = useState<"edit" | "tags" | "delete" | "search" | "downgrade" | "folders" | null>(null);
  const [text, setText] = useState(params.get("q") ?? "");
  const filter = (params.get("filter") as Filter) ?? "all";
  const sort = params.get("sort") ?? "title";
  const [customFilters, setCustomFilters] = usePreference<CustomFilter[]>("movies.customFilters", [], isFilterList);
  const custom = customFilters.find((f) => f.id === params.get("cf")) ?? null;
  const genre = params.get("genre");
  const { data: tags } = useTags();
  const queuedKey = [...queued.keys()].join(",");
  const ctx = useMemo(
    () => ({ tags: new Map((tags ?? []).map((t) => [t.id, t.label])), queued: new Set(queued.keys()) }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [tags, queuedKey],
  );
  const descending = params.get("dir") === "desc";
  const list = useRef<ListPosition>(null);

  const setParam = (key: string, value: string | null) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value === null || value === "") next.delete(key);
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
    const rows = (movies ?? []).filter(
      (m) =>
        matches(m, filter, ctx.queued) &&
        hasGenre(m, genre) &&
        (!custom || matchesFilter(custom, m, FIELDS, ctx)) &&
        (!needle || m.title.toLowerCase().includes(needle) || (m.original_title ?? "").toLowerCase().includes(needle) || String(m.year) === needle),
    );
    const field = sort.startsWith("f:") ? FIELDS.get(sort.slice(2)) : undefined;
    const order = (a: Movie, b: Movie) => (field ? compareBy(field, a, b, ctx, descending) : (descending ? -1 : 1) * compare(a, b, (SORTS.some((o) => o.value === sort) ? sort : "title") as SortKey));
    return rows.sort((a, b) => order(a, b) || compareText(sortTitle(a), sortTitle(b)));
  }, [movies, filter, sort, descending, params, custom, ctx]);
  const { room, toolbar: toolbarRoom } = useLetterRoom(sort === "title" ? shown.length : 0);

  const shownIds = useMemo(() => shown.map((m) => m.id), [shown]);
  const selection = useSelection(shownIds);
  const chosen = selection.ids;
  const names = useMemo(() => {
    const byId = new Map(shown.map((m) => [m.id, m.title]));
    return chosen.map((id) => byId.get(id) ?? "");
  }, [shown, chosen]);
  const chosenBytes = useMemo(() => {
    const picked = new Set(chosen);
    return shown.filter((m) => picked.has(m.id)).reduce((sum, m) => sum + m.size_on_disk, 0);
  }, [shown, chosen]);
  const search = () => {
    run.mutate({ name: "movies_search", movieIds: chosen });
    setBulk(null);
  };

  const total = movies?.length ?? 0;
  const missing = (movies ?? []).filter((m) => m.monitored && !m.has_file).length;
  const onDisk = (movies ?? []).reduce((sum, m) => sum + m.size_on_disk, 0);

  return (
    <>
      <PageHeader
        title="Movies"
        description={movies ? `${total.toLocaleString()} movie${total === 1 ? "" : "s"} · ${missing} missing · ${formatBytes(onDisk)} on disk` : undefined}
        actions={
          <>
            <Button asChild>
              <Link to="/movies/add">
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
                <DropdownMenuItem onSelect={() => run.mutate({ name: "refresh_movie" })}>
                  <RefreshCw /> Refresh and scan all
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => run.mutate({ name: "missing_movies_search" })}>
                  <Search /> Search all missing
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => run.mutate({ name: "rss_sync" })}>
                  <Rss /> RSS sync
                </DropdownMenuItem>
                <DropdownMenuItem onSelect={() => navigate("/activity/manual-import")}>
                  <FolderInput /> Manual import
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />

      <div data-list-toolbar className="sticky top-16 z-20 -mx-4 mb-5 flex flex-wrap items-center gap-2 border-b bg-background px-4 py-2.5 sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8" style={{ paddingRight: toolbarRoom }}>
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Filter by title" aria-label="Filter by title" className="h-8 pr-8 pl-8" />
          {text && (
            <button type="button" onClick={() => setText("")} className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground" aria-label="Clear filter">
              <X className="size-3.5" />
            </button>
          )}
        </div>
        <Select aria-label="Show" value={filter} onValueChange={(v) => setParam("filter", v === "all" ? null : v)} options={FILTERS} className="h-8" />
        <GenreSelect items={movies ?? []} value={genre} onChange={(g) => setParam("genre", g)} />
        <CustomFilterMenu
          filters={customFilters}
          onFiltersChange={setCustomFilters}
          active={custom}
          onActive={(id) => setParam("cf", id)}
          fields={MOVIE_FIELDS}
          items={movies ?? []}
          ctx={ctx}
          noun="movie"
        />
        <Select aria-label="Sort by" value={SORT_OPTIONS.some((o) => o.value === sort) ? sort : "title"} onValueChange={(v) => setParam("sort", v === "title" ? null : v)} options={SORT_OPTIONS} className="h-8" />
        <Tooltip content={descending ? "Descending" : "Ascending"}>
          <Button variant="outline" size="icon-sm" onClick={() => setParam("dir", descending ? null : "desc")} aria-label={descending ? "Sort ascending" : "Sort descending"}>
            {descending ? <ArrowDownNarrowWide /> : <ArrowUpNarrowWide />}
          </Button>
        </Tooltip>
        <div className="ml-auto flex items-center gap-2">
          {total > 0 && <SelectModeButton selection={selection} />}
          {view === "posters" && <PosterInfoMenu options={MOVIE_INFO} value={info} onChange={setInfo} size={size} onSize={setSize} imdb={imdb} onImdb={setImdb} legend={<MarkLegend states={MOVIE_STATES} />} />}
        <div className="flex items-center gap-1 rounded-lg border p-0.5">
          <Tooltip content="Posters">
            <Button variant={view === "posters" ? "secondary" : "ghost"} size="icon-sm" className="size-7" onClick={() => changeView("posters")} aria-label="Poster view" aria-pressed={view === "posters"}>
              <LayoutGrid />
            </Button>
          </Tooltip>
          <Tooltip content="Table">
            <Button variant={view === "table" ? "secondary" : "ghost"} size="icon-sm" className="size-7" onClick={() => changeView("table")} aria-label="Table view" aria-pressed={view === "table"}>
              <List />
            </Button>
          </Tooltip>
        </div>
        </div>
      </div>

      <div style={{ paddingRight: room }}>
      {isLoading ? (
        <LibrarySkeleton posterWidth={width} />
      ) : total === 0 ? (
        <EmptyState
          icon={Film}
          title="No Movies Yet"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button asChild>
                <Link to="/movies/add">
                  <Plus /> Add New
                </Link>
              </Button>
            </div>
          }
        />
      ) : shown.length === 0 ? (
        <EmptyState
          icon={SearchX}
          title="No Movies Match"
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
        <VirtualGrid
          ref={list}
          items={shown}
          itemKey={(m) => m.id}
          itemWidth={cardWidth(width)}
          itemHeight={cardHeight(width, lineCount(MOVIE_INFO, info))}
          renderItem={(m) => <PosterCard movie={m} queueItem={queued.get(m.id)} info={info} imdb={imdb} selection={selection} />}
        />
      ) : (
        <MovieTable ref={list} movies={shown} queued={queued} selection={selection} />
      )}
      </div>
      {sort === "title" && <LetterJump items={shown} title={sortTitle} list={list} descending={descending} />}
      {shown.length > 0 && <p className="mt-6 text-center text-xs text-muted-foreground">{shown.length === total ? `${total} movies` : `${shown.length} of ${total} movies`}</p>}
      <SelectionBar selection={selection} total={shown.length}>
        <BarAction icon={Search} label="Search" disabled={chosen.length === 0} onClick={() => (chosen.length > 25 ? setBulk("search") : search())} />
        <BarAction icon={RefreshCw} label="Refresh" disabled={chosen.length === 0} onClick={() => run.mutate({ name: "refresh_movie", movieIds: chosen })} />
        <BarAction icon={Pencil} label="Edit" disabled={chosen.length === 0} onClick={() => setBulk("edit")} />
        <BarAction icon={FolderPen} label="Rename folders" disabled={chosen.length === 0} onClick={() => setBulk("folders")} />
        <BarAction icon={Tags} label="Tags" disabled={chosen.length === 0} onClick={() => setBulk("tags")} />
        <BarAction icon={ArrowDownToLine} label="Downgrade" disabled={chosen.length === 0 || chosenBytes === 0} onClick={() => setBulk("downgrade")} />
        <BarAction icon={Trash2} label="Delete" destructive disabled={chosen.length === 0} onClick={() => setBulk("delete")} />
      </SelectionBar>
      {bulk === "edit" && <BulkEditMoviesDialog ids={chosen} open={bulk === "edit"} onOpenChange={(o) => setBulk(o ? "edit" : null)} />}
      {bulk === "folders" && <RenameFoldersDialog kind="movie" ids={chosen} open={bulk === "folders"} onOpenChange={(o) => setBulk(o ? "folders" : null)} onDone={() => selection.setAll(false)} />}
      {bulk === "tags" && <BulkTagsDialog kind="movie" ids={chosen} open={bulk === "tags"} onOpenChange={(o) => setBulk(o ? "tags" : null)} />}
      {bulk === "downgrade" && <DowngradeDialog kind="movie" ids={chosen} bytes={chosenBytes} open={bulk === "downgrade"} onOpenChange={(o) => setBulk(o ? "downgrade" : null)} onDone={() => selection.setAll(false)} />}
      {bulk === "delete" && <BulkDeleteDialog kind="movie" ids={chosen} names={names} open={bulk === "delete"} onOpenChange={(o) => setBulk(o ? "delete" : null)} onDeleted={() => selection.setAll(false)} />}
      <ConfirmDialog
        open={bulk === "search"}
        onOpenChange={(o) => setBulk(o ? "search" : null)}
        title={`Search for ${capitalized(titles("movie", chosen.length))}?`}
        description="The best release is grabbed for each one that's missing or below its cutoff."
        confirmLabel="Search"
        destructive={false}
        onConfirm={search}
      />
    </>
  );
}
