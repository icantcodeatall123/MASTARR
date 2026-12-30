import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Check, ChevronDown, FolderInput, FolderOpen, FolderSearch, Loader2, RefreshCw, ScanSearch, Search, Settings2, Trash2 } from "lucide-react";
import { MediaTabs } from "@/components/library/MediaTabs";
import { type FormEvent, type ReactNode, useEffect, useMemo, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger, Tooltip } from "@/components/ui/menus";
import { Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCommands, useMovies, useRootFolders } from "@/lib/movies";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import { useSeriesList, useTvRootFolders } from "@/lib/tv";
import type { CommandInfo, FolderImportItem, MediaType, MovieInput, RootFolder, TitleResource } from "@/lib/types";
import { cn, formatBytes } from "@/lib/utils";
import { PairFilesDialog } from "@/pages/activity/ManualImportPage";
import { FolderBrowserDialog, MovieOptionsFields, useMovieDefaults } from "@/pages/movies/MovieDialogs";
import { SeriesOptionsFields, seriesInput, useSeriesDefaults } from "@/pages/tv/SeriesDialogs";

/** A few TMDB lookups at once (the server rate-limits TMDB anyway), leaving the browser's other connections to this
 * server (six, one held by the live updates) free for everything else. */
function createLimiter(max: number) {
  let active = 0;
  const waiting: (() => void)[] = [];
  return async function limit<T>(task: () => Promise<T>): Promise<T> {
    if (active >= max) await new Promise<void>((resolve) => waiting.push(resolve));
    active++;
    try {
      return await task();
    } finally {
      active--;
      waiting.shift()?.();
    }
  };
}

const limit = createLimiter(4);

function lookup(mediaType: MediaType, term: string, signal?: AbortSignal) {
  return limit(() => api<TitleResource[]>(`/${mediaType === "movie" ? "movie" : "series"}/lookup?term=${encodeURIComponent(term)}`, { signal }));
}

function MatchPicker({ mediaType, term: initial, value, onChange }: { mediaType: MediaType; term: string; value: TitleResource | null; onChange: (t: TitleResource) => void }) {
  const [open, setOpen] = useState(false);
  const [term, setTerm] = useState(initial);
  const [submitted, setSubmitted] = useState(initial);
  const { data, isFetching } = useQuery({
    queryKey: ["lookup", mediaType, submitted],
    queryFn: ({ signal }) => lookup(mediaType, submitted, signal),
    enabled: open && submitted.length > 0,
    staleTime: 5 * 60_000,
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSubmitted(term.trim());
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className="h-auto min-h-8 w-full justify-between py-1 text-left font-normal">
          <span className="min-w-0 truncate">{value ? `${value.title} (${value.year || "TBA"})` : `Choose a ${mediaType === "movie" ? "movie" : "series"}`}</span>
          <ChevronDown className="opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-[min(26rem,90vw)] p-2">
        <form onSubmit={submit} className="mb-2 flex gap-2">
          <Input value={term} onChange={(e) => setTerm(e.target.value)} placeholder={mediaType === "movie" ? "Title, imdb:tt… or tmdb:…" : "Title, tvdb:…, imdb:tt… or tmdb:…"} className="h-8" aria-label="Search TMDB" />
          <Button type="submit" size="sm" variant="outline" aria-label="Search">
            {isFetching ? <Loader2 className="animate-spin" /> : <Search />}
          </Button>
        </form>
        <div className="flex max-h-80 flex-col overflow-y-auto">
          {!data ? (
            <Skeleton className="h-12 w-full" />
          ) : data.length === 0 ? (
            <p className="px-2 py-4 text-center text-sm text-muted-foreground">No matches on TMDB.</p>
          ) : (
            data.map((t) => (
              <button
                key={t.tmdb_id}
                type="button"
                onClick={() => {
                  onChange(t);
                  setOpen(false);
                }}
                className={cn("flex items-center gap-3 rounded-md px-2 py-1.5 text-left hover:bg-accent", value?.tmdb_id === t.tmdb_id && "bg-accent")}
              >
                <Poster path={t.poster_path} title={t.title} mediaType={mediaType} size="w92" className="w-8 rounded" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate text-sm font-medium">{t.title}</span>
                  <span className="text-xs text-muted-foreground">{t.year || "TBA"}</span>
                </span>
                {value?.tmdb_id === t.tmdb_id && <Check className="size-4 text-primary" />}
              </button>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** A library movie or series, by its TMDB id. */
type LibraryTitle = { id: number; title: string; year: number; path: string };

interface RowState {
  selected: boolean;
  match: TitleResource | null;
  /** TMDB found nothing for the folder's name. */
  unmatched?: boolean;
}

/** One thing to import: a root folder's unmapped folder, or, from another folder, a movie's folder or file, or
 * everything of one series (its season folders and loose episodes). `term` is what TMDB is asked for. */
interface ImportRow {
  key: string;
  name: string;
  path: string;
  paths: string[];
  detail: string;
  term: string;
}

function FolderRow({
  mediaType,
  row,
  fromFolder,
  state,
  library,
  onChange,
  onDelete,
  onAnalyze,
}: {
  mediaType: MediaType;
  row: ImportRow;
  /** From another folder: a title already in the library takes the files (its folder isn't added again). */
  fromFolder: boolean;
  state: RowState;
  library: Map<number, { path: string }>;
  onChange: (next: Partial<RowState>) => void;
  onDelete?: () => void;
  /** Its files one by one, to pair with a library title by hand. */
  onAnalyze: () => void;
}) {
  // Radarr's ImportMovieSelectMovie / Sonarr's ImportSeriesSelectSeries: the first TMDB result for the folder name is the suggestion.
  const { data, isLoading, error } = useQuery({
    queryKey: ["lookup", mediaType, row.term],
    queryFn: ({ signal }) => lookup(mediaType, row.term, signal),
    staleTime: 30 * 60_000,
    retry: 1,
  });
  useEffect(() => {
    if (data && state.match === null && data.length > 0) {
      const first = data[0];
      onChange({ match: first, selected: fromFolder || !library.has(first.tmdb_id) });
    }
    if (data && state.match === null && data.length === 0) onChange({ unmatched: true });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);
  const existing = state.match ? library.get(state.match.tmdb_id) : undefined;
  return (
    <div className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-x-3 gap-y-2 border-b px-4 py-3 last:border-b-0 sm:px-5 md:grid-cols-[auto_minmax(0,1fr)_minmax(0,1.1fr)_auto]">
      <Checkbox checked={state.selected} disabled={Boolean(existing) && !fromFolder} onCheckedChange={(on) => onChange({ selected: on === true })} aria-label={`Import ${row.name}`} />
      <div className="min-w-0">
        <div className="truncate text-sm font-medium" title={row.paths.join("\n")}>
          {row.name}
        </div>
        <div className="truncate tabular-nums text-[11px] text-muted-foreground">{row.detail}</div>
      </div>
      <div className="col-span-3 min-w-0 md:col-span-1">
        {isLoading ? (
          <Skeleton className="h-8 w-full" />
        ) : (
          <MatchPicker mediaType={mediaType} term={row.term} value={state.match} onChange={(t) => onChange({ match: t, selected: fromFolder || !library.has(t.tmdb_id), unmatched: false })} />
        )}
        {existing ? (
          <p className={cn("mt-1 text-xs", fromFolder ? "text-muted-foreground" : "text-warning")}>
            {fromFolder ? "In the library at " : "Already in the library at "}
            <span className="tabular-nums">{existing.path}</span>
          </p>
        ) : error ? (
          <p className="mt-1 text-xs text-destructive">Lookup failed: {errorMessage(error)}</p>
        ) : data && data.length === 0 && !state.match ? (
          <p className="mt-1 text-xs text-muted-foreground">No match found; search by another title.</p>
        ) : null}
      </div>
      <div className="row-start-1 flex items-center gap-1 md:row-start-auto">
        <Tooltip content="Analyze">
          <Button variant="ghost" size="icon-sm" className="text-muted-foreground" onClick={onAnalyze} aria-label={`Analyze ${row.name}`}>
            <ScanSearch />
          </Button>
        </Tooltip>
        {onDelete && (
          <Tooltip content="Delete this folder">
            <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={onDelete} aria-label={`Delete ${row.name}`}>
              <Trash2 />
            </Button>
          </Tooltip>
        )}
      </div>
    </div>
  );
}

/** What differs between the movie and series imports. */
interface ImportConfig {
  mediaType: MediaType;
  roots: RootFolder[] | undefined;
  rootsLoading: boolean;
  library: Map<number, LibraryTitle>;
  /** The Add New options; with the root folder to add new titles to when importing from another folder. */
  options: (showRootFolder: boolean) => ReactNode;
  /** The root folder new titles go to, from the options. */
  destination: string | undefined;
  ready: boolean;
  /** A title to add: in place at `path` (a root folder's), or (no path) in a folder named in `rootPath`. */
  body: (path: string | undefined, match: TitleResource, rootPath: string, search: boolean) => unknown;
}

/** Library Import: a root folder's unmapped folders, added where they are (Radarr's and Sonarr's), or any other folder
 * (`?folder=`): what it holds is matched the same way, then the new titles are added and the files moved (or copied)
 * in, renamed, by the `folder_import` command. */
function LibraryImport({ mediaType, roots, rootsLoading, library, options, destination, ready, body }: ImportConfig) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const [rows, setRows] = useState<Record<string, RowState>>({});
  const [search, setSearch] = useState(false);
  const [deleting, setDeleting] = useState<ImportRow[] | null>(null);
  const [analyzing, setAnalyzing] = useState<ImportRow | null>(null);
  const recycleDays = useRecycleDays();
  const rootPath = (params.get("root") && roots?.some((r) => r.path === params.get("root")) ? params.get("root") : null) ?? roots?.[0]?.path ?? "";
  const root = roots?.find((r) => r.path === rootPath);
  const [noun, plural, base] = mediaType === "movie" ? ["movie", "movies", "/movies"] : ["series", "series", "/tv"];
  const typeParam: Record<string, string> = mediaType === "tv" ? { type: "tv" } : {};

  // another folder
  const folder = params.get("folder");
  const fromFolder = folder !== null;
  const [typed, setTyped] = useState(folder ?? "");
  const [browsing, setBrowsing] = useState(false);
  const [mode, setMode] = useState<"move" | "copy">("move");
  const [running, setRunning] = useState<number | null>(null);
  const scan = useQuery({
    queryKey: ["folderimport", mediaType, folder],
    queryFn: () => api<FolderImportItem[]>(`/folderimport/scan?folder=${encodeURIComponent(folder ?? "")}&media_type=${mediaType}`),
    enabled: Boolean(folder),
    staleTime: Infinity,
    retry: false,
  });
  const openFolder = (path: string) => {
    setRows({});
    setTyped(path);
    setParams({ ...typeParam, folder: path }, { replace: true });
  };

  const items: ImportRow[] = fromFolder
    ? (scan.data ?? []).map((i) => ({
        key: i.key,
        name: i.name,
        path: i.paths[0],
        paths: i.paths,
        term: i.term,
        detail: `${i.files} file${i.files === 1 ? "" : "s"} · ${formatBytes(i.size)}${i.paths.length > 1 ? ` · ${i.paths.length} places` : ""}`,
      }))
    : (root?.unmapped_folders ?? []).map((f) => ({ key: f.path, name: f.name, path: f.path, paths: [f.path], term: f.name, detail: f.relative_path }));

  const update = (key: string, next: Partial<RowState>) => setRows((prev) => ({ ...prev, [key]: { ...(prev[key] ?? { selected: false, match: null }), ...next } }));
  const chosen = items.filter((f) => rows[f.key]?.selected && rows[f.key]?.match);
  const unmatched = items.filter((f) => rows[f.key]?.unmatched);
  const unpaired = items.filter((f) => rows[f.key]?.selected && !rows[f.key]?.match);
  const allSelectable = items.filter((f) => rows[f.key]?.match && (fromFolder || !library.has(rows[f.key]!.match!.tmdb_id)));

  const run = useMutation({
    mutationFn: () =>
      api<{ added: unknown[]; errors: { tmdb_id: number; path: string; errors: unknown }[] }>(`/${mediaType === "movie" ? "movie" : "series"}/import`, {
        body: chosen.map((f) => body(f.path, rows[f.key]!.match!, rootPath, search)),
      }),
    onSuccess: (result) => {
      qc.invalidateQueries({ queryKey: [mediaType === "movie" ? "movies" : "series"] });
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      setRows({});
      if (result.errors.length) {
        toast.warning(`${result.added.length} imported, ${result.errors.length} failed`, {
          description: result.errors.map((e) => `${e.path}: ${Array.isArray(e.errors) ? (e.errors as { message?: string }[]).map((x) => x.message).join(", ") : String(e.errors)}`).join("\n"),
        });
      } else {
        toast.success(`${result.added.length} ${result.added.length === 1 ? noun : plural} imported`, {
          description: "Their folders are being scanned.",
          action: { label: `View ${plural}`, onClick: () => navigate(base) },
        });
      }
    },
    onError: (e) => toast.error("Import failed", { description: errorMessage(e) }),
  });

  const runFromFolder = useMutation({
    mutationFn: () =>
      api<CommandInfo>("/folderimport", {
        body: {
          media_type: mediaType,
          mode,
          add: body(undefined, rows[chosen[0].key]!.match!, destination ?? "", false),
          items: chosen.map((f) => ({ tmdb_id: rows[f.key]!.match!.tmdb_id, paths: f.paths, name: rows[f.key]!.match!.title })),
        },
      }),
    onSuccess: (command) => {
      setRunning(command.id);
      toast(`Importing ${chosen.length} ${chosen.length === 1 ? noun : plural}`);
    },
    onError: (e) => toast.error("Import failed", { description: errorMessage(e) }),
  });
  // the command's outcome, when it's done: what was imported, and what wasn't and why
  const { data: commands } = useCommands();
  const job = running !== null ? commands?.find((c) => c.id === running) : undefined;
  useEffect(() => {
    if (!job || (job.status !== "completed" && job.status !== "failed")) return;
    setRunning(null);
    setRows({});
    qc.invalidateQueries({ queryKey: [mediaType === "movie" ? "movies" : "series"] });
    qc.invalidateQueries({ queryKey: ["folderimport"] });
    if (job.status === "failed") {
      toast.error("Import failed", { description: job.message ?? undefined });
      return;
    }
    const [done, missed] = (job.message ?? "").split(". Not imported: ");
    const show = missed ? toast.warning : toast.success;
    show(done, { description: missed ? `Not imported: ${missed}` : undefined, action: { label: `View ${plural}`, onClick: () => navigate(base) } });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [job?.status]);
  const importing = run.isPending || runFromFolder.isPending || running !== null;

  const remove = useMutation({
    mutationFn: (gone: ImportRow[]) => api<{ deleted: string[]; errors: string[] }>(`/rootfolder/${root?.id}/unmapped/delete`, { body: { paths: gone.map((f) => f.path) } }),
    onSuccess: (result) => {
      setDeleting(null);
      setRows((prev) => Object.fromEntries(Object.entries(prev).filter(([path]) => !result.deleted.includes(path))));
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      qc.invalidateQueries({ queryKey: ["recyclebin"] });
      const n = result.deleted.length;
      if (result.errors.length) toast.warning(`${n} deleted, ${result.errors.length} not`, { description: result.errors.join("\n") });
      else toast.success(`${n} folder${n === 1 ? "" : "s"} deleted`, recycleDays ? { description: "In the Recycle Bin", action: { label: "Recycle Bin", onClick: () => navigate("/files/recycle-bin") } } : undefined);
    },
    onError: (e) => toast.error("Couldn't delete", { description: errorMessage(e) }),
  });

  const listLoading = fromFolder ? scan.isFetching && !scan.data : root?.scanning;
  return (
    <>
      <PageHeader
        title="Library Import"
        actions={
          <MediaTabs
            value={mediaType}
            onChange={(v) => {
              setRows({});
              setParams(v === "tv" ? { type: "tv", ...(fromFolder ? { folder: folder ?? "" } : {}) } : fromFolder ? { folder: folder ?? "" } : {}, { replace: true });
            }}
          />
        }
      />
      {rootsLoading ? (
        <Skeleton className="h-40 w-full" />
      ) : !roots?.length ? (
        <EmptyState
          icon={FolderSearch}
          title="Add a Root Folder First"
          action={
            <Button asChild>
              <Link to="/settings/media-management">
                <Settings2 /> Media Management
              </Link>
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-5">
          <Card className="flex flex-col gap-4 p-4 sm:p-5">
            {/* where from: a root folder's folders that aren't in the library (added where they are), or any other
                folder, a torrents folder or an old drive (matched, then moved into a root folder) */}
            <Tabs
              value={fromFolder ? "folder" : "root"}
              onValueChange={(v) => {
                setRows({});
                if (v === "folder") setParams({ ...typeParam, folder: typed }, { replace: true });
                else setParams({ ...typeParam, root: rootPath }, { replace: true });
              }}
            >
              <TabsList className="self-start">
                <TabsTrigger value="root">
                  <FolderSearch /> In a root folder
                </TabsTrigger>
                <TabsTrigger value="folder">
                  <FolderInput /> From another folder
                </TabsTrigger>
              </TabsList>
            </Tabs>
            {!fromFolder && (
              <div className="flex flex-wrap items-end gap-3">
                <div className="flex min-w-64 flex-1 flex-col gap-1.5">
                  <span className="text-sm font-medium">Root folder</span>
                  <Select
                    value={rootPath}
                    onValueChange={(v) => {
                      setRows({});
                      setParams({ ...typeParam, root: v }, { replace: true });
                    }}
                    options={roots.map((r) => ({ value: r.path, label: r.scanning ? r.path : `${r.path} · ${r.unmapped_folders.length} unmapped` }))}
                    aria-label="Root folder"
                  />
                </div>
                {root?.free_space != null && <span className="pb-2 text-xs text-muted-foreground">{formatBytes(root.free_space)} free</span>}
              </div>
            )}
            {fromFolder && (
              <form
                className="flex flex-wrap gap-2"
                onSubmit={(e) => {
                  e.preventDefault();
                  if (typed.trim()) openFolder(typed.trim());
                }}
              >
                <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="Folder" aria-label="Folder" className="h-9 min-w-64 flex-1 tabular-nums" />
                <Button type="button" variant="outline" onClick={() => setBrowsing(true)}>
                  <FolderOpen /> Browse
                </Button>
                <Button type="submit" variant="outline" disabled={!typed.trim() || scan.isFetching}>
                  {scan.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Scan
                </Button>
              </form>
            )}
            {options(fromFolder)}
          </Card>

          {listLoading ? (
            <Skeleton className="h-40 w-full" />
          ) : fromFolder && !folder ? (
            <EmptyState icon={FolderSearch} title="Choose a Folder" />
          ) : fromFolder && scan.error ? (
            <EmptyState icon={AlertTriangle} title="Couldn't Read the Folder" description={errorMessage(scan.error)} />
          ) : items.length === 0 ? (
            <EmptyState icon={Check} title="Nothing to Import" />
          ) : (
            <Card className="overflow-hidden">
              <div className="flex flex-wrap items-center gap-3 border-b px-4 py-3 sm:px-5">
                <Checkbox
                  checked={chosen.length === 0 ? false : chosen.length === allSelectable.length ? true : "indeterminate"}
                  onCheckedChange={(on) => allSelectable.forEach((f) => update(f.key, { selected: on === true }))}
                  aria-label="Select all"
                />
                <span className="text-sm font-medium">
                  {fromFolder ? `${items.length} ${items.length === 1 ? noun : plural} found` : `${items.length} unmapped folder${items.length === 1 ? "" : "s"}`}
                </span>
                <span className="text-xs text-muted-foreground">{chosen.length} selected</span>
                {!fromFolder && unmatched.length > 0 && (
                  <Button variant="ghost" size="sm" className="ml-auto text-destructive hover:text-destructive" onClick={() => setDeleting(unmatched)}>
                    <Trash2 /> Delete {unmatched.length} with no match
                  </Button>
                )}
              </div>
              {items.map((f) => (
                <FolderRow
                  key={`${folder ?? rootPath}:${f.key}`}
                  mediaType={mediaType}
                  row={f}
                  fromFolder={fromFolder}
                  state={rows[f.key] ?? { selected: false, match: null }}
                  library={library}
                  onChange={(next) => update(f.key, next)}
                  onDelete={fromFolder ? undefined : () => setDeleting([f])}
                  onAnalyze={() => setAnalyzing(f)}
                />
              ))}
            </Card>
          )}

          {items.length > 0 && (
            <div className="sticky bottom-20 z-10 flex flex-wrap items-center gap-3 rounded-xl border bg-card px-4 py-3 md:bottom-4">
              {fromFolder ? (
                <Select
                  aria-label="Move or copy"
                  value={mode}
                  onValueChange={(v) => setMode(v as "move" | "copy")}
                  options={[
                    { value: "move", label: "Move the files" },
                    { value: "copy", label: "Copy the files" },
                  ]}
                  className="h-8 w-40"
                />
              ) : (
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox checked={search} onCheckedChange={(on) => setSearch(on === true)} />
                  Start search for missing {mediaType === "movie" ? "movies" : "episodes"}
                </label>
              )}
              {unpaired.length > 0 && (
                <span className="flex items-center gap-1 text-xs text-warning">
                  <AlertTriangle className="size-3.5" /> Some folders have no match
                </span>
              )}
              <Button
                className="ml-auto"
                disabled={chosen.length === 0 || !ready || importing || (fromFolder && !destination)}
                onClick={() => (fromFolder ? runFromFolder.mutate() : run.mutate())}
              >
                {importing ? <Loader2 className="animate-spin" /> : <FolderInput />}
                Import {chosen.length || ""} {chosen.length === 1 ? noun : plural}
              </Button>
            </div>
          )}
        </div>
      )}
      <PairFilesDialog
        open={analyzing !== null}
        onClose={() => setAnalyzing(null)}
        mediaType={mediaType}
        name={analyzing?.name ?? ""}
        folders={analyzing?.paths}
        match={analyzing ? (rows[analyzing.key]?.match ?? null) : null}
        addBody={(m) => body(undefined, m as TitleResource, destination ?? rootPath, false) as object}
        defaultMode="move"
        onImported={() => qc.invalidateQueries({ queryKey: ["folderimport"] })}
      />
      <FolderBrowserDialog open={browsing} onOpenChange={setBrowsing} initialPath={typed} title="Folder to import from" onSelect={openFolder} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(open) => !open && setDeleting(null)}
        title={deleting?.length === 1 ? `Delete ${deleting[0].name}?` : `Delete ${deleting?.length ?? 0} Folders?`}
        description={
          <>
            {deleting && deleting.length > 1 && <span className="mb-2 block max-h-40 overflow-y-auto tabular-nums">{deleting.map((f) => f.name).join(", ")}</span>}
            {recycleNote(recycleDays, deleting?.length === 1 ? "It" : "They")}
          </>
        }
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </>
  );
}

function MovieLibraryImport() {
  const { data: roots, isLoading } = useRootFolders();
  const { data: movies } = useMovies();
  const [options, setOptions] = useMovieDefaults();
  const library = useMemo(() => new Map((movies ?? []).map((m) => [m.tmdb_id, m])), [movies]);
  return (
    <LibraryImport
      mediaType="movie"
      roots={roots}
      rootsLoading={isLoading}
      library={library}
      options={(showRootFolder) => <MovieOptionsFields value={options} onChange={setOptions} showRootFolder={showRootFolder} allowNoProfile />}
      destination={options.root_folder_path}
      ready={options.quality_profile_id !== undefined}
      body={(path, match, rootPath, search): MovieInput => ({
        tmdb_id: match.tmdb_id,
        quality_profile_id: options.quality_profile_id ?? null,
        root_folder_path: rootPath,
        path,
        monitored: options.monitored,
        minimum_availability: options.minimum_availability,
        tags: options.tags,
        search_for_movie: search,
      })}
    />
  );
}

function SeriesLibraryImport() {
  const { data: roots, isLoading } = useTvRootFolders();
  const { data: series } = useSeriesList();
  const [options, setOptions] = useSeriesDefaults();
  const library = useMemo(() => new Map((series ?? []).map((s) => [s.tmdb_id, s])), [series]);
  return (
    <LibraryImport
      mediaType="tv"
      roots={roots}
      rootsLoading={isLoading}
      library={library}
      options={(showRootFolder) => <SeriesOptionsFields value={options} onChange={setOptions} showRootFolder={showRootFolder} allowNoProfile />}
      destination={options.root_folder_path}
      ready={options.quality_profile_id !== undefined}
      body={(path, match, rootPath, search) =>
        seriesInput(match.tmdb_id, { ...options, search_for_missing_episodes: search, search_for_cutoff_unmet_episodes: false }, { root_folder_path: rootPath, path })
      }
    />
  );
}

/** Library Import: the movie or the series root folders (`?type=tv`), from the tabs at the top right, or another
 * folder (`?folder=`). */
export function LibraryImportPage() {
  const [params] = useSearchParams();
  return params.get("type") === "tv" ? <SeriesLibraryImport key="tv" /> : <MovieLibraryImport key="movie" />;
}
