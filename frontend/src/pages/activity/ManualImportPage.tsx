import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, CircleAlert, FolderInput, FolderOpen, FolderSearch, Loader2, Plus, RefreshCw } from "lucide-react";
import { MediaTabs } from "@/components/library/MediaTabs";
import { type CSSProperties, type FormEvent, useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger, Tooltip } from "@/components/ui/menus";
import { Badge, Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCommandRunning, useMovie, useMovies } from "@/lib/movies";
import { episodeCode, useSeries, useSeriesList } from "@/lib/tv";
import type { Episode, ManualImportEpisode, ManualImportItem, MediaType, ParsedQuality, QualityDefinition } from "@/lib/types";
import { cn, formatBytes, textWidth } from "@/lib/utils";
import { FolderBrowserDialog } from "@/pages/movies/MovieDialogs";

export type ImportMode = "auto" | "move" | "copy";

const MODES: { value: ImportMode; label: string }[] = [
  { value: "auto", label: "Automatic (hardlink/copy while seeding)" },
  { value: "move", label: "Move files" },
  { value: "copy", label: "Hardlink/copy files" },
];

export type Title = { id: number; title: string; year: number };

interface Edit {
  selected: boolean;
  /** The movie, or the series for TV items. */
  title: Title | null;
  episodes: ManualImportEpisode[];
  quality: ParsedQuality | null;
  languages: number[];
  release_group: string;
}

/** Library movies or series to match a file to. */
export function TitlePicker({ mediaType, value, onChange }: { mediaType: MediaType; value: Title | null; onChange: (t: Title) => void }) {
  const { data: movies = [] } = useMovies();
  const { data: series = [] } = useSeriesList();
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const noun = mediaType === "movie" ? "movie" : "series";
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const titles: Title[] = mediaType === "movie" ? movies : series;
    return titles.filter((t) => !needle || t.title.toLowerCase().includes(needle) || String(t.year) === needle).slice(0, 50);
  }, [movies, series, mediaType, filter]);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" className={cn("w-full justify-between font-normal", !value && "border-warning/60 text-muted-foreground")}>
          <span className="truncate">{value ? `${value.title} (${value.year})` : `Choose ${noun}`}</span>
          <ChevronDown className="opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-2">
        <Input autoFocus value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter library" className="mb-2 h-8" aria-label={`Filter ${noun}`} />
        <div className="flex max-h-72 flex-col overflow-y-auto">
          {shown.length === 0 ? (
            <p className="px-2 py-3 text-center text-sm text-muted-foreground">No {noun} match.</p>
          ) : (
            shown.map((t) => (
              <button
                key={t.id}
                type="button"
                onClick={() => {
                  onChange({ id: t.id, title: t.title, year: t.year });
                  setOpen(false);
                }}
                className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-left text-sm hover:bg-accent"
              >
                <span className="truncate">
                  {t.title} <span className="text-muted-foreground">({t.year})</span>
                </span>
                {value?.id === t.id && <Check className="size-4 text-primary" />}
              </button>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

/** Sonarr's SelectEpisodeModal: one or more episodes of the chosen series (a multi-episode file). */
function EpisodePicker({ seriesId, value, onChange }: { seriesId: number | undefined; value: ManualImportEpisode[]; onChange: (e: ManualImportEpisode[]) => void }) {
  const [open, setOpen] = useState(false);
  const [filter, setFilter] = useState("");
  const { data: episodes, isLoading } = useQuery({
    queryKey: ["episodes", seriesId],
    queryFn: () => api<Episode[]>(`/episode?series_id=${seriesId}`),
    enabled: open && Boolean(seriesId),
    staleTime: 60_000,
  });
  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    return (episodes ?? []).filter((e) => !needle || episodeCode(e).toLowerCase().includes(needle) || (e.title ?? "").toLowerCase().includes(needle));
  }, [episodes, filter]);
  const chosen = new Set(value.map((e) => e.id));
  const toggle = (e: Episode) =>
    onChange(
      chosen.has(e.id)
        ? value.filter((v) => v.id !== e.id)
        : [...value, { id: e.id, season_number: e.season_number, episode_number: e.episode_number, title: e.title }].sort((a, b) => a.season_number - b.season_number || a.episode_number - b.episode_number),
    );
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button variant="outline" size="sm" disabled={!seriesId} className={cn("w-full justify-between font-normal", seriesId && value.length === 0 && "border-warning/60 text-muted-foreground")}>
          <span className="truncate">{value.length ? value.map(episodeCode).join(", ") : "Choose episodes"}</span>
          <ChevronDown className="opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-80 p-2">
        <Input autoFocus value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="S01E05 or title" className="mb-2 h-8" aria-label="Filter episodes" />
        <div className="flex max-h-72 flex-col overflow-y-auto">
          {isLoading ? (
            <Skeleton className="h-10 w-full" />
          ) : shown.length === 0 ? (
            <p className="px-2 py-3 text-center text-sm text-muted-foreground">No episodes match.</p>
          ) : (
            shown.map((e) => (
              <label key={e.id} className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
                <Checkbox checked={chosen.has(e.id)} onCheckedChange={() => toggle(e)} />
                <span className="w-16 shrink-0 tabular-nums text-xs tabular-nums">{episodeCode(e)}</span>
                <span className="truncate">{e.title || "TBA"}</span>
                {e.has_file && <Badge variant="secondary" className="ml-auto px-1.5 py-0 text-[10px]">Has file</Badge>}
              </label>
            ))
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

function FolderForm({ initial, onSubmit }: { initial: string; onSubmit: (folder: string) => void }) {
  const [path, setPath] = useState(initial);
  const [browsing, setBrowsing] = useState(false);
  useEffect(() => setPath(initial), [initial]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (path.trim()) onSubmit(path.trim());
  };
  return (
    <form onSubmit={submit} className="flex flex-1 flex-wrap gap-2">
      <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="/data/downloads/mastarr-movies" className="min-w-64 flex-1 tabular-nums text-[13px]" aria-label="Folder" />
      <Button type="button" variant="outline" onClick={() => setBrowsing(true)}>
        <FolderOpen /> Browse
      </Button>
      <Button type="submit" disabled={!path.trim()}>
        <FolderSearch /> Show files
      </Button>
      <FolderBrowserDialog open={browsing} onOpenChange={setBrowsing} initialPath={path} title="Folder to import from" onSelect={(p) => (setPath(p), onSubmit(p))} />
    </form>
  );
}

/** The select-all box: ticked when every row is, a dash when some are. */
function selectAllState(picked: boolean[]): boolean | "indeterminate" {
  const n = picked.filter(Boolean).length;
  return n === 0 ? false : n === picked.length ? true : "indeterminate";
}

/** The files of one or more folders (or a download) with the movie, or the series and episodes, Mastarr reads from
 * each, its quality and why it wouldn't be imported; any can be paired by hand, and the ticked ones imported. Manual
 * Import's list, and Library Import's Analyze (`folders` from a scan, the title chosen there in `movieId`/`seriesId`). */
export function ManualImportFiles({
  folders,
  downloadId = "",
  movieId = 0,
  seriesId = 0,
  media,
  defaultMode = "auto",
  onImported,
}: {
  folders: string[];
  downloadId?: string;
  movieId?: number;
  seriesId?: number;
  /** TV when the files are episodes (a series' download is told apart by the server). */
  media?: MediaType;
  defaultMode?: ImportMode;
  onImported?: () => void;
}) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<ImportMode>(defaultMode);
  const [edits, setEdits] = useState<Record<string, Edit>>({});

  const query = new URLSearchParams();
  for (const f of folders) query.append("folder", f);
  if (downloadId) query.set("download_id", downloadId);
  if (movieId) query.set("movie_id", String(movieId));
  if (seriesId) query.set("series_id", String(seriesId));
  if (media === "tv") query.set("media_type", "tv");
  const { data: items, isFetching, error, refetch } = useQuery({
    queryKey: ["manualimport", query.toString()],
    queryFn: () => api<ManualImportItem[]>(`/manualimport?${query}`),
    enabled: folders.length > 0 || Boolean(downloadId),
  });
  // TV items carry "series"; a TV download is detected by the server.
  const mediaType: MediaType = seriesId || media === "tv" || items?.some((i) => "series" in i) ? "tv" : "movie";
  const { data: qualities = [] } = useQuery({
    queryKey: ["qualitydefinitions", mediaType],
    queryFn: () => api<QualityDefinition[]>(`/qualitydefinition?media_type=${mediaType}`),
    staleTime: 5 * 60_000,
  });
  const { data: languages = [] } = useQuery({
    queryKey: ["languages", mediaType],
    queryFn: () => api<{ id: number; name: string }[]>(`/language?media_type=${mediaType}`),
    staleTime: 60 * 60_000,
  });

  useEffect(() => {
    if (!items) return;
    setEdits(
      Object.fromEntries(
        items.map((i) => {
          const title = i.series ?? i.movie ?? null;
          const episodes = i.episodes ?? [];
          return [
            i.path,
            {
              selected: i.rejections.length === 0 && title !== null && (!("series" in i) || episodes.length > 0),
              title,
              episodes,
              quality: i.quality,
              languages: i.languages.map((l) => l.id),
              release_group: i.release_group ?? "",
            },
          ];
        }),
      ),
    );
  }, [items]);

  const ready = (e: Edit | undefined) => Boolean(e?.title && (mediaType === "movie" || e.episodes.length > 0));
  const update = (path: string, patch: Partial<Edit>) => setEdits((prev) => ({ ...prev, [path]: { ...prev[path], ...patch } }));
  const chosen = (items ?? []).filter((i) => edits[i.path]?.selected && ready(edits[i.path]));

  const run = useMutation({
    mutationFn: () =>
      api<{ path: string; imported: boolean; errors: string[] }[]>("/manualimport", {
        body: {
          import_mode: mode,
          files: chosen.map((i) => {
            const e = edits[i.path];
            return {
              path: i.path,
              ...(mediaType === "movie" ? { movie_id: e.title!.id } : { series_id: e.title!.id, episode_ids: e.episodes.map((x) => x.id) }),
              quality: e.quality,
              languages: e.languages,
              release_group: e.release_group || null,
              download_id: i.download_id,
              folder_name: i.folder_name,
              indexer_flags: i.indexer_flags,
            };
          }),
        },
      }),
    onSuccess: (results) => {
      const ok = results.filter((r) => r.imported).length;
      const failed = results.filter((r) => !r.imported);
      if (failed.length) toast.warning(`${ok} imported, ${failed.length} failed`, { description: failed.map((f) => `${f.path}: ${f.errors.join(", ")}`).join("\n") });
      else toast.success(`${ok} file${ok === 1 ? "" : "s"} imported`);
      qc.invalidateQueries({ queryKey: [mediaType === "movie" ? "movies" : "series"] });
      refetch();
      if (ok > 0) onImported?.();
    },
    onError: (e) => toast.error("Import failed", { description: errorMessage(e) }),
  });

  const qualityOptions = qualities.map((q) => ({ value: String(q.quality.id), label: q.title || q.quality.name }));
  // The quality and language menus are as wide as their longest choice (plus the trigger's padding and chevron), so
  // "Bluray-2160p Remux" or a long language name shows whole; the path and title columns give up the room
  const pickers = {
    "--quality-col": `${textWidth(qualityOptions.map((o) => o.label), { pad: 46, min: 130, max: 230 })}px`,
    "--language-col": `${textWidth(languages.filter((l) => l.id >= 0).map((l) => l.name), { pad: 46, min: 130, max: 210 })}px`,
  } as CSSProperties;

  if (error) return <EmptyState icon={CircleAlert} title="Couldn't Read the Folder" description={errorMessage(error)} />;
  if (!items) {
    return (
      <Card className="p-5">
        <Skeleton className="h-6 w-1/3" />
        <Skeleton className="mt-3 h-10 w-full" />
        <Skeleton className="mt-2 h-10 w-full" />
      </Card>
    );
  }
  if (items.length === 0) return <EmptyState icon={FolderSearch} title="No Video Files Found" />;
  return (
    <>
      <Card className="overflow-hidden" style={pickers}>
        <div className="flex flex-wrap items-center gap-3 border-b px-4 py-3 sm:px-5">
          <Checkbox
            checked={selectAllState(items.filter((i) => ready(edits[i.path])).map((i) => Boolean(edits[i.path]?.selected)))}
            onCheckedChange={(on) => items.forEach((i) => ready(edits[i.path]) && update(i.path, { selected: on === true }))}
            aria-label="Select all"
          />
          <span className="text-sm font-medium">
            {items.length} file{items.length === 1 ? "" : "s"}
          </span>
          <span className="text-xs text-muted-foreground">{chosen.length} selected</span>
          <Button variant="ghost" size="sm" className="ml-auto" disabled={isFetching} onClick={() => refetch()}>
            {isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Reload
          </Button>
        </div>
        {items.map((item) => {
          const e = edits[item.path];
          if (!e) return null;
          return (
            <div
              key={item.path}
              className={cn(
                "grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-2 border-b px-4 py-3 last:border-b-0 sm:px-5 lg:items-center",
                mediaType === "movie"
                  ? "lg:grid-cols-[auto_minmax(0,1.4fr)_minmax(0,1fr)_var(--quality-col)_var(--language-col)_110px]"
                  : "lg:grid-cols-[auto_minmax(0,1.3fr)_minmax(0,0.8fr)_minmax(0,0.8fr)_var(--quality-col)_var(--language-col)_100px]",
              )}
            >
              <Checkbox checked={e.selected} disabled={!ready(e)} onCheckedChange={(on) => update(item.path, { selected: on === true })} aria-label={`Import ${item.relative_path}`} className="mt-1 lg:mt-0" />
              <div className="min-w-0">
                <div className="flex items-start gap-1.5">
                  {item.rejections.length > 0 && (
                    <Tooltip content={item.rejections.map((r) => r.message).join(" · ")}>
                      <CircleAlert className="mt-0.5 size-4 shrink-0 text-warning" aria-label="Rejected" />
                    </Tooltip>
                  )}
                  <span className="tabular-nums text-[13px] [overflow-wrap:anywhere]">{item.relative_path}</span>
                </div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
                  <span className="tabular-nums">{formatBytes(item.size)}</span>
                  {item.rejections.length > 0 && <span className="text-warning">{item.rejections[0].message}</span>}
                </div>
              </div>
              <div className={cn("col-span-2 lg:col-span-1", mediaType === "tv" && "grid grid-cols-2 gap-2 lg:contents")}>
                <TitlePicker
                  mediaType={mediaType}
                  value={e.title}
                  onChange={(t) => update(item.path, { title: t, episodes: t.id === e.title?.id ? e.episodes : [], selected: mediaType === "movie" })}
                />
                {mediaType === "tv" && <EpisodePicker seriesId={e.title?.id} value={e.episodes} onChange={(episodes) => update(item.path, { episodes, selected: episodes.length > 0 })} />}
              </div>
              <div className={cn("col-span-2 grid grid-cols-3 gap-2 lg:col-span-3", mediaType === "movie" ? "lg:grid-cols-[var(--quality-col)_var(--language-col)_110px]" : "lg:grid-cols-[var(--quality-col)_var(--language-col)_100px]")}>
                <Select
                  aria-label="Quality"
                  value={e.quality ? String(e.quality.quality.id) : ""}
                  onValueChange={(v) => {
                    const def = qualities.find((q) => String(q.quality.id) === v);
                    if (def) update(item.path, { quality: { quality: def.quality, revision: e.quality?.revision ?? { version: 1, real: 0, is_repack: false } } });
                  }}
                  options={qualityOptions}
                  placeholder="Quality"
                  className="h-8 w-full"
                />
                <Select
                  aria-label="Language"
                  value={String(e.languages[0] ?? 0)}
                  onValueChange={(v) => update(item.path, { languages: [Number(v)] })}
                  options={languages.filter((l) => l.id >= 0).map((l) => ({ value: String(l.id), label: l.name }))}
                  className="h-8 w-full"
                />
                <Input value={e.release_group} onChange={(ev) => update(item.path, { release_group: ev.target.value })} placeholder="Group" aria-label="Release group" className="h-8" />
              </div>
            </div>
          );
        })}
      </Card>
      <div className="sticky bottom-20 z-10 mt-4 flex flex-wrap items-center gap-3 rounded-xl border bg-card px-4 py-3 md:bottom-4">
        <Select aria-label="Import mode" value={mode} onValueChange={(v) => setMode(v as ImportMode)} options={MODES} className="h-9" />
        <Button className="ml-auto" disabled={chosen.length === 0 || run.isPending} onClick={() => run.mutate()}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <FolderInput />}
          Import {chosen.length || ""} file{chosen.length === 1 ? "" : "s"}
        </Button>
      </div>
    </>
  );
}

/** Pair files with the library, in a window: what's in a folder (Library Import's Analyze) or a finished download
 * (the queue's blocked imports), file by file, paired with the library movie or series chosen at the top; for a series
 * every file is matched to its episodes, and any one can be changed by hand (a season, a single episode). `match`
 * (Library Import's TMDB match not in the library yet) can be added first, with `addBody`. */
export function PairFilesDialog({
  open,
  onClose,
  mediaType,
  name,
  folders = [],
  downloadId,
  pairedId,
  match,
  addBody,
  defaultMode,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  mediaType: MediaType;
  /** What's being paired, under the title. */
  name: string;
  folders?: string[];
  downloadId?: string;
  /** The library movie or series to start with. */
  pairedId?: number | null;
  match?: { tmdb_id: number; title: string; year: number } | null;
  addBody?: (match: { tmdb_id: number }) => object;
  defaultMode: ImportMode;
  onImported?: () => void;
}) {
  const qc = useQueryClient();
  const { data: movies = [] } = useMovies();
  const { data: series = [] } = useSeriesList();
  const titles: { id: number; title: string; year: number; tmdb_id: number }[] = mediaType === "movie" ? movies : series;
  const start = pairedId ? titles.find((t) => t.id === pairedId) : match ? titles.find((t) => t.tmdb_id === match.tmdb_id) : undefined;
  const [pinned, setPinned] = useState<Title | null>(null);
  useEffect(() => {
    if (open) setPinned(start ? { id: start.id, title: start.title, year: start.year } : null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, start?.id]);
  const add = useMutation({
    mutationFn: (m: { tmdb_id: number }) => api<{ id: number; title: string; year: number }>(`/${mediaType === "movie" ? "movie" : "series"}`, { body: addBody!(m) }),
    onSuccess: (added) => {
      setPinned({ id: added.id, title: added.title, year: added.year });
      qc.invalidateQueries({ queryKey: [mediaType === "movie" ? "movies" : "series"] });
    },
    onError: (e) => toast.error("Couldn't add it", { description: errorMessage(e) }),
  });
  // a series just added has no episodes until its refresh is done
  const refreshing = useCommandRunning("refresh_series", undefined, mediaType === "tv" ? (pinned?.id ?? -1) : -1);
  const waiting = mediaType === "tv" && add.isSuccess && refreshing;
  return (
    <Dialog open={open} onOpenChange={(next) => !next && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>Pair Files</DialogTitle>
          <DialogDescription className="truncate tabular-nums">{name}</DialogDescription>
        </DialogHeader>
        {open && (
          <div className="flex flex-col gap-4">
            <div className="flex flex-wrap items-end gap-3">
              <div className="flex min-w-64 flex-col gap-1.5">
                <span className="text-sm font-medium">Pair with</span>
                <TitlePicker mediaType={mediaType} value={pinned} onChange={setPinned} />
              </div>
              {match && addBody && !start && !pinned && (
                <Button variant="outline" disabled={add.isPending} onClick={() => add.mutate(match)}>
                  {add.isPending ? <Loader2 className="animate-spin" /> : <Plus />} Add {match.title} ({match.year || "TBA"})
                </Button>
              )}
            </div>
            {waiting ? (
              <Skeleton className="h-40 w-full" />
            ) : (
              <ManualImportFiles
                key={pinned?.id ?? 0}
                folders={folders}
                downloadId={downloadId}
                movieId={mediaType === "movie" ? pinned?.id : undefined}
                seriesId={mediaType === "tv" ? pinned?.id : undefined}
                media={mediaType}
                defaultMode={defaultMode}
                onImported={onImported}
              />
            )}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function ManualImportPage() {
  const [params, setParams] = useSearchParams();
  const folder = params.get("folder") ?? "";
  const downloadId = params.get("download_id") ?? "";
  const movieId = Number(params.get("movie_id") ?? 0);
  const seriesId = Number(params.get("series_id") ?? 0);
  const { data: forMovie } = useMovie(movieId);
  const { data: forSeries } = useSeries(seriesId);
  const media: MediaType = seriesId || params.get("media") === "tv" ? "tv" : "movie";
  const setParam = (key: string, value: string | null, drop: string[] = []) => {
    const p = new URLSearchParams(params);
    if (value === null) p.delete(key);
    else p.set(key, value);
    drop.forEach((k) => p.delete(k));
    setParams(p);
  };
  const target = forMovie ? { to: `/movies/${forMovie.id}`, label: `${forMovie.title} (${forMovie.year})` } : forSeries ? { to: `/tv/${forSeries.id}`, label: `${forSeries.title} (${forSeries.year})` } : null;
  const free = !movieId && !seriesId && !downloadId;

  return (
    <>
      <PageHeader
        title="Manual Import"
        description={
          target ? (
            <>
              Import files for{" "}
              <Link to={target.to} className="font-medium text-foreground hover:underline">
                {target.label}
              </Link>
              .
            </>
          ) : undefined
        }
      />
      <Card className="mb-5 flex flex-wrap items-center gap-3 p-4 sm:p-5">
        {free && <MediaTabs value={media} onChange={(v) => setParam("media", v === "tv" ? "tv" : null)} />}
        {downloadId ? (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            Files from download <span className="tabular-nums text-xs">{downloadId}</span>
            <Button variant="ghost" size="sm" onClick={() => setParams(movieId ? { movie_id: String(movieId) } : seriesId ? { series_id: String(seriesId) } : {})}>
              Choose a folder instead
            </Button>
          </div>
        ) : (
          <FolderForm initial={folder} onSubmit={(next) => setParam("folder", next, ["download_id"])} />
        )}
      </Card>

      {!folder && !downloadId ? (
        <EmptyState icon={FolderInput} title="Choose a Folder" />
      ) : (
        <ManualImportFiles folders={folder ? [folder] : []} downloadId={downloadId} movieId={movieId} seriesId={seriesId} media={params.get("media") === "tv" ? "tv" : undefined} />
      )}
    </>
  );
}
