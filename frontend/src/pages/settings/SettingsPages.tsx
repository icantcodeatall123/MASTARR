import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Eye, EyeOff, FlaskConical, FolderOpen, FolderPlus, HardDrive, Loader2, Pencil, Plus, RefreshCw, RotateCcw, Tag as TagIcon, Trash2, Upload, X } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router";
import { toast } from "sonner";
import { EmptyState, Logo, PageHeader, SECTIONS_GAP, Section } from "@/components/layout/shared";
import { NasSection } from "@/pages/settings/NasSettings";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle, Skeleton } from "@/components/ui/misc";
import { api, apiUpload, errorMessage } from "@/lib/api";
import { BRANDING_KEY, type Branding, useBranding } from "@/lib/branding";
import { rootFoldersQuery } from "@/lib/movies";
import type { ImdbDatasetStatus, MediaType, NamingExamples, PlexSettingsData, RootFolder, SubtitleProviderStatus, Tag, TvNamingExamples } from "@/lib/types";
import { formatBytes, relativeTime } from "@/lib/utils";
import { FieldRow, FolderBrowserDialog, MoveFilesOption, fieldErrors } from "@/pages/movies/MovieDialogs";
import { SchemaForm, type SchemaFormGroup, useSettingsSection } from "@/pages/settings/SchemaForm";
import { describeGoals, useSeedingGoals } from "@/pages/settings/SeedingGoals";
import type { SettingsSection } from "@/lib/types";
import { cn } from "@/lib/utils";

function ApiKeyCard() {
  const [revealed, setRevealed] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const reveal = useMutation({
    mutationFn: () => api<{ api_key: string }>("/settings/general/api-key"),
    onSuccess: (r) => setRevealed(r.api_key),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const regenerate = useMutation({
    mutationFn: () => api<{ api_key: string }>("/settings/general/api-key", { method: "POST" }),
    onSuccess: (r) => {
      setRevealed(r.api_key);
      setConfirm(false);
      toast.success("API key regenerated", { description: "Update any apps that use the old key." });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const copy = async () => {
    const key = revealed ?? (await reveal.mutateAsync()).api_key;
    await navigator.clipboard.writeText(key);
    toast.success("API key copied");
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>API Key</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center gap-2">
        <Input readOnly value={revealed ?? "••••••••••••••••••••••••••••••••"} className="max-w-md tabular-nums text-[13px]" aria-label="API key" />
        <Button variant="outline" size="icon" onClick={() => (revealed ? setRevealed(null) : reveal.mutate())} aria-label={revealed ? "Hide API key" : "Show API key"}>
          {revealed ? <EyeOff /> : <Eye />}
        </Button>
        <Button variant="outline" size="icon" onClick={copy} aria-label="Copy API key">
          <Copy />
        </Button>
        <Button variant="outline" onClick={() => setConfirm(true)}>
          <RefreshCw /> Regenerate
        </Button>
      </CardContent>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Regenerate API Key?"
        description="Anything using the current key stops working until you update it."
        confirmLabel="Regenerate"
        pending={regenerate.isPending}
        onConfirm={() => regenerate.mutate()}
      />
    </Card>
  );
}

function TagsCard() {
  const qc = useQueryClient();
  const [label, setLabel] = useState("");
  const [toDelete, setToDelete] = useState<Tag | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["tags"], queryFn: () => api<Tag[]>("/tags") });
  const create = useMutation({
    mutationFn: (l: string) => api<Tag>("/tags", { body: { label: l } }),
    onSuccess: () => {
      setLabel("");
      qc.invalidateQueries({ queryKey: ["tags"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/tags/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setToDelete(null);
      qc.invalidateQueries({ queryKey: ["tags"] });
      toast.success("Tag deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (label.trim()) create.mutate(label.trim());
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle>Tags</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <form onSubmit={submit} className="flex max-w-md gap-2">
          <Input value={label} onChange={(e) => setLabel(e.target.value)} placeholder="new-tag" aria-label="New tag label" />
          <Button type="submit" disabled={!label.trim() || create.isPending}>
            <Plus /> Add
          </Button>
        </form>
        {isLoading ? (
          <div className="flex gap-2">
            <Skeleton className="h-7 w-20" />
            <Skeleton className="h-7 w-16" />
          </div>
        ) : data && data.length > 0 ? (
          <div className="flex flex-wrap gap-2">
            {data.map((t) => (
              <span key={t.id} className="group inline-flex items-center gap-1.5 rounded-md border bg-muted/50 py-1 pr-1.5 pl-3 text-sm font-medium">
                {t.label}
                <button
                  type="button"
                  onClick={() => setToDelete(t)}
                  className="rounded-sm p-0.5 text-muted-foreground hover:bg-accent hover:text-destructive"
                  aria-label={`Delete tag ${t.label}`}
                >
                  <X className="size-3" />
                </button>
              </span>
            ))}
          </div>
        ) : (
          <p className="flex items-center gap-2 text-sm text-muted-foreground">
            <TagIcon className="size-4" /> No tags yet.
          </p>
        )}
      </CardContent>
      <ConfirmDialog
        open={toDelete !== null}
        onOpenChange={(o) => !o && setToDelete(null)}
        title={`Delete Tag “${toDelete?.label}”?`}
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => toDelete && remove.mutate(toDelete.id)}
      />
    </Card>
  );
}

const SUBTITLE_GROUPS: SchemaFormGroup[] = [
  { title: "Languages", fields: ["languages"] },
  { title: "By Themselves", fields: ["movies", "series"] },
  { title: "How They Must Fit", fields: ["hearing_impaired", "skip_embedded", "minimum_score_movie", "minimum_score_episode"] },
  { title: "OpenSubtitles.com", fields: ["opensubtitles", "opensubtitles_username", "opensubtitles_password", "opensubtitles_api_key"] },
  { title: "SubDL", fields: ["subdl", "subdl_api_key"] },
  { title: "No Account Needed", fields: ["addic7ed", "yify"] },
];

function SubtitleSites() {
  const { data } = useQuery({ queryKey: ["subtitles", "providers"], queryFn: () => api<SubtitleProviderStatus[]>("/subtitles/providers") });
  if (!data) return null;
  return (
    <p className="mb-4 text-sm text-muted-foreground">
      {data.length === 0
        ? "No subtitle sites are switched on."
        : data.map((p, i) => (
            <span key={p.name}>
              {i > 0 && " · "}
              <span className={p.paused ? "text-warning" : "text-foreground"}>{p.label}</span>
              {p.paused && ` paused for ${p.minutes} min: ${p.reason}`}
            </span>
          ))}
    </p>
  );
}

export function SubtitleSettingsPage() {
  return (
    <>
      <PageHeader title="Subtitles" />
      <SubtitleSites />
      <SchemaForm sectionKey="subtitles" groups={SUBTITLE_GROUPS} />
    </>
  );
}

export function ExtrasSettingsPage() {
  return (
    <>
      <PageHeader title="Extras" />
      <SchemaForm sectionKey="extras" />
    </>
  );
}

/** Your logo in place of Mastarr's (the sidebar and the sign-in page); the name is the instance name above. */
function LogoCard() {
  const qc = useQueryClient();
  const brand = useBranding();
  const input = useRef<HTMLInputElement>(null);
  const done = (next: Branding) => {
    qc.setQueryData(BRANDING_KEY, next);
    toast.success(next.logo ? "Logo saved" : "Mastarr's logo is back");
  };
  const upload = useMutation({ mutationFn: (file: File) => apiUpload<Branding>("/branding/logo", file), onSuccess: done, onError: (e) => toast.error("Couldn't use that image", { description: errorMessage(e) }) });
  const reset = useMutation({ mutationFn: () => api<Branding>("/branding/logo", { method: "DELETE" }), onSuccess: done, onError: (e) => toast.error(errorMessage(e)) });
  return (
    <Card>
      <CardContent className="flex flex-wrap items-center gap-4">
        <span className="flex size-14 shrink-0 items-center justify-center rounded-xl bg-muted">
          {brand?.logo ? <img src={brand.logo} alt="" className="size-10 rounded-lg object-contain" /> : <Logo collapsed />}
        </span>
        <div className="flex flex-wrap gap-2">
          <input
            ref={input}
            type="file"
            accept="image/png,image/jpeg,image/webp,image/gif,image/svg+xml"
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) upload.mutate(file);
              e.target.value = "";
            }}
          />
          <Button variant="outline" disabled={upload.isPending} onClick={() => input.current?.click()}>
            {upload.isPending ? <Loader2 className="animate-spin" /> : <Upload />} {brand?.logo ? "Replace logo" : "Upload logo"}
          </Button>
          {brand?.logo && (
            <Button variant="ghost" disabled={reset.isPending} onClick={() => reset.mutate()}>
              <RotateCcw /> Use Mastarr's
            </Button>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

export function GeneralSettingsPage() {
  return (
    <>
      <PageHeader title="General" />
      <div className={cn("flex flex-col", SECTIONS_GAP)}>
        <Section title="Instance">
          <SchemaForm sectionKey="general" exclude={["api_key"]} />
        </Section>
        <Section title="Logo">
          <LogoCard />
        </Section>
        <Section title="Security">
          <ApiKeyCard />
        </Section>
        <Section title="Tags">
          <TagsCard />
        </Section>
      </div>
    </>
  );
}

function TmdbTestButton({ apiKey }: { apiKey: unknown }) {
  const test = useMutation({
    mutationFn: () => api<{ ok: boolean; key_type: "v3" | "v4" }>("/metadata/test", { method: "POST", body: { tmdb_api_key: apiKey || null } }),
    onSuccess: (r) => toast.success(`TMDB accepted the ${r.key_type === "v4" ? "v4 read access token" : "v3 API key"}`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Button type="button" variant="outline" disabled={test.isPending} onClick={() => test.mutate()}>
      {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
      Test TMDB
    </Button>
  );
}

function ImdbDatasetCard() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["metadata", "imdb"],
    queryFn: () => api<ImdbDatasetStatus>("/metadata/imdb"),
    refetchInterval: (q) => (q.state.data?.running ? 3000 : false),
  });
  const run = useMutation({
    mutationFn: () => api<{ message: string }>("/system/tasks/refresh_imdb_ratings/run", { method: "POST" }),
    onSuccess: () => {
      toast.success("Refreshing IMDb ratings");
      window.setTimeout(() => qc.invalidateQueries({ queryKey: ["metadata", "imdb"] }), 800);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const rows: [string, string][] = data
    ? [
        ["Titles", data.count != null ? data.count.toLocaleString() : "—"],
        ["Last import", data.imported_at || data.last_run ? `${relativeTime(data.imported_at ?? data.last_run)}${data.duration_s ? ` (${data.duration_s}s)` : ""}` : "Not yet"],
        ["Next import", data.next_run ? relativeTime(data.next_run) : "—"],
        ["Image cache", `${data.images.images.toLocaleString()} images, ${formatBytes(data.images.size)}`],
      ]
    : [];
  return (
    <Card>
      <CardHeader className="flex-row items-start justify-between gap-3">
        <div>
          <CardTitle>IMDb Ratings</CardTitle>
        </div>
        <Button variant="outline" size="sm" disabled={run.isPending || data?.running} onClick={() => run.mutate()}>
          {run.isPending || data?.running ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          Refresh now
        </Button>
      </CardHeader>
      <CardContent>
        {isLoading || !data ? (
          <Skeleton className="h-24 w-full" />
        ) : (
          <>
            {data.last_error && <p className="mb-3 text-sm text-destructive">{data.last_error}</p>}
            <dl className="grid grid-cols-[120px_minmax(0,1fr)] gap-x-4 gap-y-2 text-sm">
              {rows.map(([k, v]) => (
                <div key={k} className="contents">
                  <dt className="text-muted-foreground">{k}</dt>
                  <dd className="font-medium">{v}</dd>
                </div>
              ))}
            </dl>
          </>
        )}
      </CardContent>
    </Card>
  );
}

export function MetadataSettingsPage() {
  return (
    <>
      <PageHeader title="Metadata" />
      <div className="flex max-w-4xl flex-col gap-6">
        <SchemaForm sectionKey="metadata" footer={(values) => <TmdbTestButton apiKey={values.tmdb_api_key} />} />
        <ImdbDatasetCard />
      </div>
    </>
  );
}

function RootFolderRow({ folder, mediaType, onEdit, onDelete }: { folder: RootFolder; mediaType: MediaType; onEdit: () => void; onDelete: () => void }) {
  const used = folder.total_space && folder.free_space != null ? 1 - folder.free_space / folder.total_space : null;
  return (
    <div className="flex flex-wrap items-center gap-3 px-5 py-3">
      <HardDrive className={folder.accessible ? "size-4 text-primary" : "size-4 text-destructive"} />
      <div className="min-w-0 flex-1">
        <div className="tabular-nums text-[13px] font-medium break-all">{folder.path}</div>
        <div className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs text-muted-foreground">
          {folder.accessible ? (
            <>
              <span>{folder.free_space != null ? `${formatBytes(folder.free_space)} free` : "Free space unknown"}</span>
              {folder.scanning && <span>Reading folders…</span>}
              {folder.unmapped_folders.length > 0 && (
                <Link to={`/import?${mediaType === "tv" ? "type=tv&" : ""}root=${encodeURIComponent(folder.path)}`} className="text-primary hover:underline">
                  {folder.unmapped_folders.length} unmapped folder{folder.unmapped_folders.length === 1 ? "" : "s"}
                </Link>
              )}
            </>
          ) : (
            <span className="text-destructive">Not reachable</span>
          )}
        </div>
        {used != null && (
          <div className="mt-1.5 h-1 w-full max-w-xs overflow-hidden rounded-full bg-muted">
            <div className={used > 0.9 ? "h-full bg-destructive" : "h-full bg-primary"} style={{ width: `${Math.round(used * 100)}%` }} />
          </div>
        )}
      </div>
      <div className="flex gap-1">
        <Button variant="ghost" size="icon-sm" onClick={onEdit} aria-label={`Change ${folder.path}`}>
          <Pencil />
        </Button>
        <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={onDelete} aria-label={`Remove ${folder.path}`}>
          <Trash2 />
        </Button>
      </div>
    </div>
  );
}

/** Point a root folder at another folder. Its titles keep their folder names under it, moved there or (when the user
 * already moved them) only repointed. */
function ChangeRootFolderDialog({ folder, mediaType, onOpenChange }: { folder: RootFolder | null; mediaType: MediaType; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  // Kept while the dialog animates closed, so its text doesn't blank out.
  const [current, setCurrent] = useState<RootFolder | null>(null);
  const [path, setPath] = useState("");
  const [moveFiles, setMoveFiles] = useState(true);
  const [browsing, setBrowsing] = useState(false);
  const { data: plex } = useQuery({ queryKey: ["plex", "settings"], queryFn: () => api<PlexSettingsData>("/plex/settings"), enabled: folder !== null });
  const titles = mediaType === "movie" ? "movies" : "series";
  const change = useMutation({
    mutationFn: (id: number) => api<RootFolder & { titles: number }>(`/rootfolder/${id}`, { method: "PUT", body: { path: path.trim(), move_files: moveFiles } }),
    onSuccess: (result) => {
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      qc.invalidateQueries({ queryKey: [mediaType === "movie" ? "movies" : "series"] });
      onOpenChange(false);
      const count = `${result.titles} ${result.titles === 1 ? (mediaType === "movie" ? "movie" : "series") : titles}`;
      toast.success("Root folder changed", {
        description:
          result.titles === 0
            ? `There were no ${titles} in it.`
            : moveFiles
              ? `Moving ${count} in the background.`
              : `${count} now ${result.titles === 1 ? "points" : "point"} at the new folder.`,
      });
    },
  });
  const { reset } = change;
  useEffect(() => {
    if (folder) {
      setCurrent(folder);
      setPath(folder.path);
      setMoveFiles(true);
      reset();
    }
  }, [folder, reset]);
  const error = change.error ? (fieldErrors(change.error).path ?? errorMessage(change.error)) : undefined;
  const unchanged = !path.trim() || path.trim() === current?.path;
  return (
    <Dialog open={folder !== null} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (current && !unchanged) change.mutate(current.id);
          }}
          className="flex flex-col gap-5"
        >
          <DialogHeader>
            <DialogTitle>Change Root Folder</DialogTitle>
            <DialogDescription>
              The {titles} in <span className="tabular-nums break-all">{current?.path}</span> keep their folder names under the new folder.
            </DialogDescription>
          </DialogHeader>
          <div>
            <FieldRow id="change-root" label="New folder" error={error}>
              <div className="flex gap-2">
                <Input id="change-root" value={path} onChange={(e) => setPath(e.target.value)} className="min-w-0 flex-1 tabular-nums text-[13px]" />
                <Button type="button" variant="outline" onClick={() => setBrowsing(true)}>
                  <FolderOpen /> Browse
                </Button>
              </div>
            </FieldRow>
            <MoveFilesOption checked={moveFiles} onCheckedChange={setMoveFiles} />
            {plex?.url && (
              <p className="mt-3 text-xs text-muted-foreground">
                Plex reads its own folders: add the new folder to the Plex library, and update the path mappings in Settings &gt; Plex if they use the old one.
              </p>
            )}
          </div>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={unchanged || change.isPending}>
              {change.isPending && <Loader2 className="animate-spin" />}
              {moveFiles ? "Change and move files" : "Change"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
      <FolderBrowserDialog open={browsing} onOpenChange={setBrowsing} initialPath={path} title="Choose the new root folder" onSelect={setPath} />
    </Dialog>
  );
}

function RootFoldersCard({ mediaType }: { mediaType: MediaType }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery(rootFoldersQuery(mediaType));
  const example = mediaType === "movie" ? "/data/media/movies" : "/data/media/tv";
  const [path, setPath] = useState("");
  const [browsing, setBrowsing] = useState(false);
  const [deleting, setDeleting] = useState<RootFolder | null>(null);
  const [editing, setEditing] = useState<RootFolder | null>(null);
  const add = useMutation({
    mutationFn: (p: string) => api<RootFolder>("/rootfolder", { body: { path: p, media_type: mediaType } }),
    onSuccess: () => {
      setPath("");
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      toast.success("Root folder added");
    },
  });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/rootfolder/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const error = add.error ? (fieldErrors(add.error).path ?? errorMessage(add.error)) : null;
  return (
    <Card>
      <CardHeader>
        <CardTitle>{mediaType === "movie" ? "Movie" : "TV"} Root Folders</CardTitle>
      </CardHeader>
      <div className="mt-2 divide-y border-t">
        {isLoading ? (
          <div className="px-5 py-4">
            <Skeleton className="h-10 w-full" />
          </div>
        ) : !data?.length ? (
          <EmptyState icon={FolderOpen} title="No Root Folders" className="m-5 py-8" />
        ) : (
          data.map((f) => <RootFolderRow key={f.id} folder={f} mediaType={mediaType} onEdit={() => setEditing(f)} onDelete={() => setDeleting(f)} />)
        )}
      </div>
      <CardContent className="pt-4">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            if (path.trim()) add.mutate(path.trim());
          }}
          className="flex flex-wrap gap-2"
        >
          <Input value={path} onChange={(e) => setPath(e.target.value)} placeholder={example} className="min-w-64 flex-1 tabular-nums text-[13px]" aria-label={`${mediaType === "movie" ? "Movie" : "TV"} root folder path`} />
          <Button type="button" variant="outline" onClick={() => setBrowsing(true)}>
            <FolderOpen /> Browse
          </Button>
          <Button type="submit" disabled={!path.trim() || add.isPending}>
            {add.isPending ? <Loader2 className="animate-spin" /> : <FolderPlus />} Add
          </Button>
        </form>
        {error && <p className="mt-2 text-sm text-destructive">{error}</p>}
      </CardContent>
      <FolderBrowserDialog open={browsing} onOpenChange={setBrowsing} initialPath={path} title="Choose a root folder" onSelect={setPath} />
      <ChangeRootFolderDialog folder={editing} mediaType={mediaType} onOpenChange={(o) => !o && setEditing(null)} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Remove This Root Folder?"
        description={
          <span>
            {mediaType === "movie" ? "Movies" : "Series"} and files in <span className="tabular-nums">{deleting?.path}</span> stay where they are; Mastarr just stops offering the folder.
          </span>
        }
        confirmLabel="Remove"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </Card>
  );
}

/** Live examples for the unsaved naming formats (Radarr's and Sonarr's naming examples). */
function NamingExamplesPreview({ values, mediaType }: { values: Record<string, unknown>; mediaType: MediaType }) {
  const [debounced, setDebounced] = useState(values);
  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(values), 300);
    return () => window.clearTimeout(id);
  }, [values]);
  const { data, error } = useQuery({
    queryKey: ["naming", "examples", mediaType, debounced],
    queryFn: () => api<NamingExamples & TvNamingExamples>(mediaType === "movie" ? "/naming/examples" : "/naming/tv/examples", { body: debounced }),
    placeholderData: (prev) => prev,
  });
  const rows: [string, string | null | undefined, string][] =
    mediaType === "movie"
      ? [
          ["File", data?.movie_example, ".mkv"],
          ["Folder", data?.movie_folder_example, ""],
        ]
      : [
          ["Single episode", data?.single_episode_example, ".mkv"],
          ["Multi-episode", data?.multi_episode_example, ".mkv"],
          ["Daily", data?.daily_episode_example, ".mkv"],
          ["Series folder", data?.series_folder_example, ""],
          ["Season folder", data?.season_folder_example, ""],
          ["Specials folder", data?.specials_folder_example, ""],
        ];
  return (
    <div className="flex min-w-0 flex-col gap-1 text-xs">
      {error ? (
        <span className="text-destructive">{errorMessage(error)}</span>
      ) : (
        rows.map(([label, value, ext]) => (
          <span key={label} className="text-muted-foreground">
            {label}: <span className="tabular-nums text-foreground [overflow-wrap:anywhere]">{value === undefined ? "…" : value ? `${value}${ext}` : ""}</span>
          </span>
        ))
      )}
    </div>
  );
}

function TokenList({ tokens }: { tokens: string[] }) {
  return (
    <details className="rounded-lg border px-4 py-3 text-sm">
      <summary className="cursor-pointer font-medium">Available tokens</summary>
      <div className="mt-3 flex flex-wrap gap-1.5">
        {tokens.map((t) => (
          <code key={t} className="rounded bg-muted px-1.5 py-0.5 text-xs">
            {t}
          </code>
        ))}
      </div>
    </details>
  );
}

const TV_TOKENS = [
  "{Series Title}",
  "{Series CleanTitle}",
  "{Series TitleYear}",
  "{Series TitleThe}",
  "{Series TitleWithoutYear}",
  "{season:00}",
  "{episode:00}",
  "{Air-Date}",
  "{Episode Title}",
  "{Episode CleanTitle}",
  "{Quality Full}",
  "{Quality Title}",
  "{Release Group}",
  "{ImdbId}",
  "{TvdbId}",
  "{TmdbId}",
  "{Original Title}",
];

const TOKENS = [
  "{Movie Title}",
  "{Movie CleanTitle}",
  "{Movie TitleThe}",
  "{Movie OriginalTitle}",
  "{Movie Collection}",
  "{Movie Certification}",
  "{Release Year}",
  "{Edition Tags}",
  "{Quality Full}",
  "{Quality Title}",
  "{Release Group}",
  "{ImdbId}",
  "{TmdbId}",
  "{Original Title}",
];

type CopiedHandling = "keep" | "remove" | "seeding_goals";

/** Media Management > Downloads on a NAS: what happens to a download whose import had to copy it (a hardlink
 * can't reach a network share). "Remove after seeding" uses the seeding goals on Settings > Download Client. */
function CopiedDownloadsCard() {
  const qc = useQueryClient();
  const { data } = useSettingsSection("media_management");
  const goals = useSeedingGoals();
  const value = data?.values.copied_download_handling as CopiedHandling | undefined;
  const save = useMutation({
    mutationFn: (v: CopiedHandling) => api<SettingsSection>("/settings/media_management", { method: "PUT", body: { copied_download_handling: v } }),
    onSuccess: (section) => {
      qc.setQueryData(["settings", "media_management"], section);
      toast.success("Saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const summary = goals.data ? describeGoals(goals.data) : null;
  const options: { value: CopiedHandling; label: string; description?: React.ReactNode }[] = [
    { value: "keep", label: "Keep seeding" },
    { value: "remove", label: "Remove after import" },
    {
      value: "seeding_goals",
      label: "Remove after seeding",
      description: goals.isLoading ? null : (
        <>
          {goals.isError ? "Needs qBittorrent connected" : summary ? summary : "No seeding goals set"} ·{" "}
          <Link to="/settings/download-client#seeding-goals" onClick={(e) => e.stopPropagation()} className="font-medium text-primary hover:underline">
            Seeding goals
          </Link>
        </>
      ),
    },
  ];
  return (
    <Section title="Copied Downloads">
      <Card>
        <div role="radiogroup" aria-label="Downloads that had to be copied" className="divide-y">
          {options.map((o) => {
            const checked = value === o.value;
            return (
              <div key={o.value} className="flex items-start gap-3 px-5 py-3.5">
                <button
                  type="button"
                  role="radio"
                  aria-checked={checked}
                  aria-label={o.label}
                  disabled={!data || save.isPending}
                  onClick={() => !checked && save.mutate(o.value)}
                  className={cn(
                    "mt-0.5 flex size-[18px] shrink-0 items-center justify-center rounded-full border transition-colors",
                    checked ? "border-action bg-action" : "border-input bg-card hover:border-ring",
                  )}
                >
                  {checked && <span className="size-1.5 rounded-full bg-white" />}
                </button>
                <div className="min-w-0 cursor-pointer" onClick={() => !checked && data && !save.isPending && save.mutate(o.value)}>
                  <div className="text-sm font-medium">{o.label}</div>
                  {o.description && <div className="text-sm text-muted-foreground">{o.description}</div>}
                </div>
              </div>
            );
          })}
        </div>
      </Card>
    </Section>
  );
}

export function MediaManagementSettingsPage() {
  // /settings/media-management#nas (the NAS health check's link, the old NAS page): straight to that section
  const { hash } = useLocation();
  useEffect(() => {
    if (hash) requestAnimationFrame(() => document.getElementById(hash.slice(1))?.scrollIntoView({ block: "start" }));
  }, [hash]);
  return (
    <>
      <PageHeader title="Media Management" />
      <div className={cn("flex max-w-4xl flex-col", SECTIONS_GAP)}>
        <RootFoldersCard mediaType="movie" />
        <RootFoldersCard mediaType="tv" />
        <NasSection />
        <CopiedDownloadsCard />
        <Section title="Movie Naming">
          <SchemaForm
            sectionKey="naming"
            groups={[
              { title: "Renaming", fields: ["rename_movies", "replace_illegal_characters", "colon_replacement_format"] },
              { title: "Formats", fields: ["standard_movie_format", "movie_folder_format"] },
            ]}
            footer={(values) => <NamingExamplesPreview values={values} mediaType="movie" />}
          />
          <TokenList tokens={TOKENS} />
        </Section>
        <Section title="Episode Naming">
          <SchemaForm
            sectionKey="tv_naming"
            groups={[
              { title: "Renaming", fields: ["rename_episodes", "replace_illegal_characters", "colon_replacement_format", "multi_episode_style"] },
              { title: "Formats", fields: ["standard_episode_format", "daily_episode_format", "series_folder_format", "season_folder_format", "specials_folder_format"] },
            ]}
            footer={(values) => <NamingExamplesPreview values={values} mediaType="tv" />}
          />
          <TokenList tokens={TV_TOKENS} />
        </Section>
        <Section title="Importing and Files">
          <SchemaForm
            sectionKey="media_management"
            groups={[
              {
                title: "Importing",
                fields: ["copy_using_hardlinks", "unpack_archives", "import_extra_files", "kodi_metadata", "extra_file_extensions", "skip_free_space_check_when_importing", "minimum_free_space_when_importing"],
              },
              {
                title: "Fake and Bad Releases",
                fields: ["reject_unsafe_downloads", "reject_runtime_mismatch", "reject_missing_audio_language", "foreign_audio", "audio_languages"],
              },
              { title: "Folders", fields: ["create_empty_movie_folders", "create_empty_series_folders", "delete_empty_folders", "late_moves_at"] },
              { title: "File Management", fields: ["auto_unmonitor_previously_downloaded_movies", "auto_unmonitor_previously_downloaded_episodes", "unmonitor_finished_series"] },
              { title: "Upgrades", fields: ["season_pack_upgrade", "season_pack_upgrade_threshold", "download_propers_and_repacks"] },
            ]}
          />
        </Section>
      </div>
    </>
  );
}
