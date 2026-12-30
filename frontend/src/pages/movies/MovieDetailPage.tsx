import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownToLine,
  Ban,
  Eye,
  EyeClosed,
  FileVideo,
  Film,
  FilePen,
  FolderInput,
  History,
  Loader2,
  Pencil,
  RefreshCw,
  Search,
  SearchCheck,
  Ship,
  Trash2,
  UserSearch,
} from "lucide-react";
import { type ContextType, type ReactNode, useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { CertificationBadge, Poster, PosterGlow, RatingBadges, formatRuntime } from "@/components/titles/TitleBits";
import { CastRow, Requests, SimilarRow, TitleFacts, TrailerButton, useTitlePage } from "@/components/titles/TitleSections";
import { useJellyfinWebUrl, usePlexWebUrl, WatchOnPlex } from "@/components/titles/WatchOnPlex";
import { DowngradeDialog } from "@/components/library/BulkDialogs";
import { FreesNote, useFrees } from "@/components/library/Frees";
import { GenreLinks } from "@/components/library/Genres";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton, Switch } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import { tmdbImage } from "@/lib/images";
import { posterImage } from "@/lib/posters";
import { CUTOFF_TIER, STATUS_CLASS, availabilityLabel, movieStatus, useCommandRunning, useMovie, useQueuedMovies, useRunCommand } from "@/lib/movies";
import type { BlocklistItem, HistoryPage, Movie, MovieReleaseResponse, Paged, RenamePreview, TitleDetails } from "@/lib/types";
import { cn, formatBytes, formatDateTime, formatEta, relativeTime } from "@/lib/utils";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import { HISTORY_LIST, HISTORY_ROW, HistoryRow } from "@/pages/activity/HistoryPage";
import { GrabTargetContext, Results, ResultsSkeleton } from "@/components/library/Releases";
import { DeleteMovieDialog, EditMovieDialog } from "@/pages/movies/MovieDialogs";
import { useSettingsSection } from "@/pages/settings/SchemaForm";
import { SubtitlesPanel } from "@/components/library/Subtitles";

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="truncate text-sm font-medium">{children}</dd>
    </div>
  );
}

function MonitorToggle({ movie }: { movie: Movie }) {
  const qc = useQueryClient();
  const toggle = useMutation({
    mutationFn: () => api<Movie>(`/movie/${movie.id}`, { method: "PUT", body: { monitored: !movie.monitored } }),
    onSuccess: (updated) => {
      qc.setQueryData(["movies", movie.id], updated);
      qc.invalidateQueries({ queryKey: ["movies"] });
      qc.invalidateQueries({ queryKey: ["wanted"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Tooltip content={movie.monitored ? "Monitored" : "Unmonitored"}>
      <Button
        variant="ghost"
        size="icon"
        className="ml-1 size-12 -translate-y-1 align-middle"
        onClick={() => toggle.mutate()}
        disabled={toggle.isPending}
        aria-label={movie.monitored ? "Unmonitor" : "Monitor"}
        aria-pressed={movie.monitored}
      >
        {movie.monitored ? <Eye className="size-7 text-primary" /> : <EyeClosed className="size-7 text-muted-foreground" />}
      </Button>
    </Tooltip>
  );
}

const THESEUS = 3; // upgrades before a movie is the Ship of Theseus

/** Ship of Theseus (Settings > Extras > Easter eggs): a movie whose file has been replaced by a better one again and again. */
function Theseus({ movieId }: { movieId: number }) {
  const eggs = useExtras()?.easter_eggs ?? false;
  const { data } = useQuery({ queryKey: ["extras", "upgrades", movieId], queryFn: () => api<{ upgrades: number }>(`/extras/movie/${movieId}/upgrades`), enabled: eggs, staleTime: 5 * 60_000 });
  if (!eggs || !data || data.upgrades < THESEUS) return null;
  return (
    <Tooltip content={`Upgraded ${data.upgrades} times`}>
      <Badge variant="outline" className="cursor-default gap-1">
        <Ship className="size-3.5" /> Ship of Theseus
      </Badge>
    </Tooltip>
  );
}

function Header({ movie, details, actions }: { movie: Movie; details?: TitleDetails; actions: ReactNode }) {
  const quote = details?.quote;
  const queued = useQueuedMovies().get(movie.id);
  const status = movieStatus(movie, Boolean(queued));
  const poster = movie.poster_art ? posterImage(movie.poster_art, 400) : null;
  const runtime = formatRuntime(movie.runtime);
  return (
    <div className="dark relative isolate -mx-4 -mt-7 mb-8 overflow-hidden bg-tile text-foreground sm:-mx-6 lg:-mx-8">
      <PosterGlow src={poster ?? tmdbImage(movie.poster_path, "w342")} />
      <div className="relative flex flex-col gap-8 px-4 py-10 sm:flex-row sm:px-6 lg:px-8 xl:py-12">
        <Poster path={movie.poster_path} image={poster} title={movie.title} mediaType="movie" size="w342" className="w-32 self-start shadow-product sm:w-44" />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <div>
            <div className="min-w-0">
              <h1 className="text-4xl font-medium tracking-[-0.03em] xl:text-5xl">
                {movie.title} {movie.year > 0 && <span className="font-light text-muted-foreground">({movie.year})</span>}
                <MonitorToggle movie={movie} />
              </h1>
              {quote && <p className="mt-1.5 text-lg text-muted-foreground">“{quote}”</p>}
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
                <CertificationBadge value={movie.certification} />
                {[runtime, movie.genres.length ? <GenreLinks genres={movie.genres.slice(0, 3)} library="/movies" /> : null].filter(Boolean).map((f, i) => (
                  <span key={i} className="after:ml-2 after:content-['·'] last:after:hidden">
                    {f}
                  </span>
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={STATUS_CLASS[status.kind].badge}>{status.label}</Badge>
            {queued && (
              // a download waiting for a free slot in the client hasn't started: say so, and which release it is
              <Link to="/activity/queue" className="max-w-md truncate text-xs text-info hover:underline" title={queued.title}>
                {queued.status === "queued"
                  ? `Queued, not started · ${queued.title}`
                  : queued.status === "paused"
                    ? `Paused · ${queued.title}`
                    : `${Math.round(queued.progress * 100)}% · ${formatEta(queued.remaining_time)} left`}
              </Link>
            )}
            <RatingBadges ratings={movie.ratings} links={{ media_type: "movie", tmdb_id: movie.tmdb_id, imdb_id: movie.imdb_id }} />
            <Theseus movieId={movie.id} />
          </div>
          {movie.overview && <p className="max-w-3xl text-base text-foreground/90">{movie.overview}</p>}
          <dl className="grid max-w-3xl grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-3">
            <Fact label="Quality profile">{movie.quality_profile_name ?? "None (managed by hand)"}</Fact>
            <Fact label="Search from">{availabilityLabel(movie.minimum_availability)}</Fact>
            <Fact label="Size on disk">{movie.size_on_disk ? formatBytes(movie.size_on_disk) : "—"}</Fact>
            <div className="col-span-2 min-w-0 sm:col-span-3">
              <dt className="text-xs text-muted-foreground">Path</dt>
              <dd className="tabular-nums text-[13px] break-all">{movie.path}</dd>
            </div>
          </dl>
          <div className="flex flex-wrap gap-2 pt-1">{actions}</div>
          <div className="flex flex-wrap gap-3 text-xs text-muted-foreground">
            {movie.last_search_time && <span>Last searched {relativeTime(movie.last_search_time)}</span>}
            {movie.added && <span>Added {relativeTime(movie.added)}</span>}
          </div>
        </div>
        {details && <TitleFacts title={details} placement="side" className="hidden 2xl:flex" />}
      </div>
    </div>
  );
}

function FileInfo({ movie }: { movie: Movie }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [confirm, setConfirm] = useState(false);
  const run = useRunCommand();
  const file = movie.movie_file;
  const recycleDays = useRecycleDays();
  const frees = useFrees({ media_type: "movie", file_ids: file ? [file.id] : [] }, confirm && Boolean(file));
  const remove = useMutation({
    mutationFn: (id: number) => api(`/moviefile/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(false);
      qc.invalidateQueries({ queryKey: ["movies"] });
      toast.success("File deleted");
    },
    onError: (e) => toast.error("Couldn't delete the file", { description: errorMessage(e) }),
  });
  if (!file) {
    return (
      <EmptyState
        icon={FileVideo}
        title="No File Yet"
        description={movie.monitored ? "Search the indexers, or import a file you already have." : "This movie is unmonitored, so it isn't searched for automatically."}
        action={
          <div className="flex flex-wrap justify-center gap-2">
            <Button onClick={() => run.mutate({ name: "movies_search", movieIds: [movie.id] })}>
              <Search /> Search
            </Button>
            <Button variant="outline" onClick={() => navigate(`/activity/manual-import?movie_id=${movie.id}`)}>
              <FolderInput /> Manual import
            </Button>
          </div>
        }
      />
    );
  }
  const rows: [string, ReactNode][] = [
    [
      "Quality",
      <Tooltip content={file.cutoff_tier ? CUTOFF_TIER[file.cutoff_tier].label : "No quality profile"}>
        <Badge variant={file.cutoff_tier ? CUTOFF_TIER[file.cutoff_tier].badge : "outline"} className="cursor-default font-medium">
          {file.quality?.quality.name ?? "Unknown"}
          {(file.quality?.revision.version ?? 1) > 1 ? " Proper" : ""}
        </Badge>
      </Tooltip>,
    ],
    ["Size", formatBytes(file.size)],
    ["Languages", file.languages.join(", ") || "Unknown"],
    ["Release group", file.release_group ?? "—"],
    ["Edition", file.edition ?? "—"],
    ["Added", <Tooltip content={formatDateTime(file.date_added)}><span className="cursor-default">{relativeTime(file.date_added)}</span></Tooltip>],
    ["Scene name", <span className="tabular-nums text-[13px] break-all">{file.scene_name ?? "—"}</span>],
  ];
  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-start gap-3 border-b px-5 py-4">
        <FileVideo className="mt-0.5 size-5 shrink-0 text-primary" />
        <div className="min-w-0 flex-1">
          <div className="tabular-nums text-[13px] font-medium break-all">{file.relative_path}</div>
          {file.quality_cutoff_not_met && (
            <p className="mt-1 text-xs text-warning">Below the profile's cutoff: upgrades will be grabbed while the movie is monitored.</p>
          )}
          {file.cutoff_met_by_size && <p className="mt-1 text-xs text-muted-foreground">Best quality within the size limit</p>}
          {file.cutoff_waits_for_release && <p className="mt-1 text-xs text-muted-foreground">In theaters: upgrades wait for the home release</p>}
        </div>
        <div className="flex flex-wrap gap-1">
          <Button variant="ghost" size="sm" className="text-destructive hover:text-destructive" onClick={() => setConfirm(true)}>
            <Trash2 /> Delete file
          </Button>
        </div>
      </div>
      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 px-5 py-4 sm:grid-cols-2">
        {rows.map(([label, value]) => (
          <div key={label} className="grid grid-cols-[120px_minmax(0,1fr)] items-baseline gap-3 text-sm">
            <dt className="text-muted-foreground">{label}</dt>
            <dd className="min-w-0">{value}</dd>
          </div>
        ))}
      </dl>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Delete This File?"
        description={
          <>
            {recycleNote(recycleDays, "It")}
            <span className="mt-1 block tabular-nums text-xs break-all">{file.path}</span>
          </>
        }
        confirmLabel="Delete file"
        pending={remove.isPending}
        onConfirm={() => remove.mutate(file.id)}
      >
        <FreesNote frees={frees} />
      </ConfirmDialog>
    </Card>
  );
}

/** Interactive search in its own window: the releases, and the movie's blocklist beside them. Replace the file (a
 * switch while it has one): the pick takes the file's place whatever its quality (the file goes once it's
 * downloading), and the rejections only the file causes are left out. */
function SearchDialog({ movie, open, onOpenChange }: { movie: Movie; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const file = movie.movie_file;
  const [view, setView] = useState("releases");
  const [replaceOn, setReplaceOn] = useState(false);
  useEffect(() => {
    if (open) {
      setView("releases");
      setReplaceOn(false);
    }
  }, [open]);
  const replaceFile = replaceOn && file ? file.id : null;
  const replace = replaceFile
    ? {
        mediaType: "movie" as const,
        fileIds: [replaceFile],
        onReplaced: () => {
          onOpenChange(false);
          qc.invalidateQueries({ queryKey: ["movies"] });
        },
      }
    : undefined;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>Interactive Search</DialogTitle>
          <DialogDescription className="tabular-nums break-all">
            {replaceFile && file ? `${file.relative_path} · ${file.quality?.quality.name ?? "Unknown"} · ${formatBytes(file.size)}` : movie.year > 0 ? `${movie.title} (${movie.year})` : movie.title}
          </DialogDescription>
        </DialogHeader>
        <Tabs value={view} onValueChange={setView}>
          <TabsList className="mb-3">
            <TabsTrigger value="releases">Releases</TabsTrigger>
            <TabsTrigger value="blocklist">Blocklist</TabsTrigger>
          </TabsList>
          <TabsContent value="releases">
            {open && (
              <InteractiveSearch
                movie={movie}
                replace={replace}
                toolbar={
                  file && (
                    <label className="flex items-center gap-2 text-sm">
                      <Switch checked={replaceOn} onCheckedChange={setReplaceOn} />
                      Replace the file
                    </label>
                  )
                }
              />
            )}
          </TabsContent>
          <TabsContent value="blocklist">{view === "blocklist" && <MovieBlocklist movieId={movie.id} />}</TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

function RenameDialog({ movie, open, onOpenChange }: { movie: Movie; open: boolean; onOpenChange: (open: boolean) => void }) {
  const run = useRunCommand();
  const { data: naming } = useSettingsSection("naming");
  const { data, isLoading } = useQuery({
    queryKey: ["rename", movie.id],
    queryFn: () => api<RenamePreview[]>(`/rename?movie_id=${movie.id}`),
    enabled: open,
  });
  const renameOff = naming && naming.values.rename_movies === false;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Rename Files</DialogTitle>
          <DialogDescription>
            Folder: <span className="tabular-nums text-xs break-all">{movie.path}</span>
          </DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : !data?.length ? (
          <p className="rounded-lg border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
            {renameOff ? (
              <>
                Renaming is turned off.{" "}
                <Link to="/settings/media-management" className="font-medium text-foreground underline">
                  Turn on "Rename movies"
                </Link>{" "}
                to use the naming format.
              </>
            ) : (
              "Every file already matches the naming format."
            )}
          </p>
        ) : (
          <ul className="flex flex-col gap-2">
            {data.map((p) => (
              <li key={p.movie_file_id} className="rounded-lg border px-3 py-2.5 tabular-nums text-[13px]">
                <div className="break-all text-muted-foreground line-through decoration-destructive/60">{p.existing_path}</div>
                <div className="break-all text-success">{p.new_path}</div>
              </li>
            ))}
          </ul>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button
            disabled={!data?.length || run.isPending}
            onClick={() => run.mutate({ name: "rename_movie", movieIds: [movie.id] }, { onSuccess: () => onOpenChange(false) })}
          >
            <FilePen /> Rename {data?.length ? data.length : ""} file{data?.length === 1 ? "" : "s"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function MovieHistory({ movieId }: { movieId: number }) {
  const { data, isLoading } = useQuery({ queryKey: ["history", "movie", movieId], queryFn: () => api<HistoryPage>(`/history?movie_id=${movieId}&page_size=100`) });
  if (isLoading) return <Skeleton className="h-32 w-full" />;
  if (!data?.records.length) return <EmptyState icon={History} title="No History Yet" />;
  return (
    <Card className={cn("overflow-hidden", HISTORY_LIST)}>
      <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", HISTORY_ROW)}>
        <span>Event</span>
        <span>Title</span>
        <span>Details</span>
        <span className="text-right">When</span>
      </div>
      {data.records.map((r) => (
        <HistoryRow key={r.id} record={r} showMovie={false} />
      ))}
    </Card>
  );
}

function MovieBlocklist({ movieId }: { movieId: number }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["blocklist", "movie", movieId], queryFn: () => api<Paged<BlocklistItem>>(`/blocklist?movie_id=${movieId}&page_size=100`) });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/blocklist/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["blocklist"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (isLoading) return <Skeleton className="h-24 w-full" />;
  if (!data?.records.length) return <EmptyState icon={Ban} title="Nothing Blocklisted" />;
  return (
    <Card className="divide-y overflow-hidden">
      {data.records.map((b) => (
        <div key={b.id} className="flex items-start gap-3 px-5 py-3 text-sm">
          <div className="min-w-0 flex-1">
            <div className="font-medium [overflow-wrap:anywhere]">{b.source_title}</div>
            <div className="mt-0.5 text-xs text-muted-foreground">
              {[b.quality?.quality.name, b.indexer, b.message, relativeTime(b.date)].filter(Boolean).join(" · ")}
            </div>
          </div>
          <Tooltip content="Remove from blocklist">
            <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => remove.mutate(b.id)} aria-label={`Remove ${b.source_title} from the blocklist`}>
              <Trash2 />
            </Button>
          </Tooltip>
        </div>
      ))}
    </Card>
  );
}

function InteractiveSearch({ movie, replace, toolbar }: { movie: Movie; replace?: ContextType<typeof GrabTargetContext>["replace"]; toolbar?: ReactNode }) {
  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ["movie-releases", movie.id, Boolean(replace)],
    queryFn: () => api<MovieReleaseResponse>(`/release?movie_id=${movie.id}${replace ? "&replace=true" : ""}`),
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });
  return (
    <GrabTargetContext.Provider value={{ movieId: movie.id, replace }}>
      <div className="mb-3 flex items-center justify-end gap-4">
        {toolbar}
        <Button variant="outline" size="sm" disabled={isFetching} onClick={() => refetch()}>
          {isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Search again
        </Button>
      </div>
      {error ? (
        <EmptyState icon={UserSearch} title="Search Failed" description={errorMessage(error)} />
      ) : !data || (isFetching && !data.releases.length) ? (
        <ResultsSkeleton />
      ) : (
        <div className={cn("transition-opacity", isFetching && "opacity-60")}>
          <Results data={data} />
        </div>
      )}
    </GrabTargetContext.Provider>
  );
}

export function MovieDetailPage() {
  const plexUrl = usePlexWebUrl("movie", Number(useParams().id));
  const jellyfinUrl = useJellyfinWebUrl("movie", Number(useParams().id));
  const params = useParams();
  const navigate = useNavigate();
  const location = useLocation(); // a delete goes back where you came from (filters, scroll), as Back would
  const id = Number(params.id);
  const { data: movie, isLoading, error } = useMovie(id);
  const { data: details } = useTitlePage("movie", movie?.tmdb_id ?? 0);
  const run = useRunCommand();
  const searching = useCommandRunning("movies_search", id);
  const refreshing = useCommandRunning("refresh_movie", id);
  const [search] = useSearchParams();
  const [tab, setTab] = useState("file");
  const [searchOpen, setSearchOpen] = useState(() => search.get("tab") === "search"); // ?tab=search opens Interactive search
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [downgrading, setDowngrading] = useState(false);
  const [renaming, setRenaming] = useState(false);

  if (isLoading) {
    return (
      <div className="flex gap-5">
        <Skeleton className="aspect-[2/3] w-44 rounded-lg" />
        <div className="flex flex-1 flex-col gap-3">
          <Skeleton className="h-8 w-1/2" />
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-20 w-full" />
        </div>
      </div>
    );
  }
  if (error || !movie) {
    return (
      <EmptyState
        icon={Film}
        title="Movie Not Found"
        description={error ? errorMessage(error) : undefined}
        action={
          <Button variant="outline" asChild>
            <Link to="/movies">Back to movies</Link>
          </Button>
        }
      />
    );
  }

  const actions = (
    <>
      {plexUrl && <WatchOnPlex url={plexUrl} />}
      {jellyfinUrl && <WatchOnPlex url={jellyfinUrl} label="Watch on Jellyfin" variant={plexUrl ? "outline" : "default"} />}
      <TrailerButton youtubeId={movie.youtube_trailer_id} />
      <Tooltip content="Search">
        <Button variant="outline" size="icon" aria-label="Search" onClick={() => run.mutate({ name: "movies_search", movieIds: [movie.id] })} disabled={searching}>
          {searching ? <Loader2 className="animate-spin" /> : <Search />}
        </Button>
      </Tooltip>
      <Tooltip content="Interactive search">
        <Button variant="outline" size="icon" aria-label="Interactive search" onClick={() => setSearchOpen(true)}>
          <SearchCheck />
        </Button>
      </Tooltip>
      <Tooltip content="Refresh & scan">
        <Button variant="outline" size="icon" aria-label="Refresh & scan" onClick={() => run.mutate({ name: "refresh_movie", movieIds: [movie.id] })} disabled={refreshing}>
          {refreshing ? <Loader2 className="animate-spin" /> : <RefreshCw />}
        </Button>
      </Tooltip>
      {movie.movie_file && (
        <Tooltip content="Downgrade">
          <Button variant="outline" size="icon" aria-label="Downgrade" onClick={() => setDowngrading(true)}>
            <ArrowDownToLine />
          </Button>
        </Tooltip>
      )}
      <Tooltip content="Edit">
        <Button variant="outline" size="icon" aria-label="Edit" onClick={() => setEditing(true)}>
          <Pencil />
        </Button>
      </Tooltip>
      <Tooltip content="Delete">
        <Button variant="outline" size="icon" aria-label="Delete" className="text-destructive" onClick={() => setDeleting(true)}>
          <Trash2 />
        </Button>
      </Tooltip>
    </>
  );

  return (
    <>
      <Header movie={movie} details={details} actions={actions} />
      {details && (
        <div className="mb-8 flex flex-col gap-8">
          <TitleFacts title={details} className="2xl:hidden" />
          <CastRow title={details} />
        </div>
      )}
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="file">File</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>
        <TabsContent value="file" className="flex flex-col gap-4">
          <FileInfo movie={movie} />
          {movie.movie_file && <SubtitlesPanel kind="movie" fileId={movie.movie_file.id} command={{ name: "subtitles_search", movieIds: [movie.id] }} />}
        </TabsContent>
        <TabsContent value="history">
          <MovieHistory movieId={movie.id} />
        </TabsContent>
      </Tabs>
      <SearchDialog movie={movie} open={searchOpen} onOpenChange={setSearchOpen} />
      {details && <Requests title={details} className="mt-10" />}
      <SimilarRow mediaType="movie" tmdbId={movie.tmdb_id} className="mt-10" />
      <EditMovieDialog movie={movie} open={editing} onOpenChange={setEditing} onRename={movie.has_file ? () => setRenaming(true) : undefined} />
      {movie.movie_file && (
        <DowngradeDialog
          kind="movie"
          ids={[movie.id]}
          bytes={movie.movie_file.size}
          label={movie.title}
          open={downgrading}
          onOpenChange={setDowngrading}
          onDone={() => undefined}
        />
      )}
      <DeleteMovieDialog movie={movie} open={deleting} onOpenChange={setDeleting} onDeleted={() => (location.key !== "default" ? navigate(-1) : navigate("/movies"))} />
      <RenameDialog movie={movie} open={renaming} onOpenChange={setRenaming} />
    </>
  );
}
