import { useMutation, useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { FileQuestion, FolderOpen, Loader2, ScanSearch, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Badge, Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { rootFoldersQuery } from "@/lib/movies";
import { usePreference } from "@/lib/preferences";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import type { MediaType } from "@/lib/types";
import { cn, formatBytes, relativeTime } from "@/lib/utils";

type Kind = "folder" | "video" | "subtitle" | "image" | "info" | "archive" | "partial" | "other";

interface TitleRef {
  media_type: MediaType;
  id: number;
  title: string;
  year: number | null;
}

/** A file or folder in the media folders that nothing in the library points to (`GET /orphans`). */
interface Orphan {
  path: string;
  kind: Kind;
  size: number;
  /** What deleting it frees: hardlinked files free nothing (their data stays under the other name). */
  frees: number;
  linked: boolean;
  /** The files in a folder; 1 for a file. */
  files: number;
  modified: string;
  /** "Extra copy", "Sample" or "Not an episode" for a video in a title's folder; "Named for …" in a root folder. */
  note: string | null;
  /** The library title a folder or file in a root folder is named for. */
  match: TitleRef | null;
  /** Its title's folder, or the root folder for what isn't any title's. */
  group: string;
}

interface OrphanGroup {
  key: string;
  root: string;
  title: (TitleRef & { poster_path: string | null }) | null;
}

interface Orphans {
  scanned_at: string | null;
  folders: string[];
  /** Root folders that were offline and weren't looked in. */
  skipped: string[];
  items: Orphan[];
  groups: OrphanGroup[];
  size: number;
  frees: number;
  running: boolean;
  checked: number;
  total: number;
}

const KIND_LABEL: Record<Kind, string> = {
  folder: "Folder",
  video: "Video",
  subtitle: "Subtitle",
  image: "Image",
  info: "Info file",
  archive: "Archive",
  partial: "Partial download",
  other: "Other",
};
const KIND_FILTER: Record<Kind, string> = {
  folder: "Folders",
  video: "Videos",
  subtitle: "Subtitles",
  image: "Images",
  info: "Info files",
  archive: "Archives",
  partial: "Partial downloads",
  other: "Other",
};

const titlePage = (t: TitleRef) => (t.media_type === "movie" ? `/movies/${t.id}` : `/tv/${t.id}`);
const titleName = (t: TitleRef) => (t.year ? `${t.title} (${t.year})` : t.title);
const baseName = (path: string) => path.replace(/[\\/]+$/, "").split(/[\\/]/).pop() ?? path;

/** The path inside its group's folder ("Sample\heat-sample.mkv"). */
function inside(group: string, path: string): string {
  const prefix = group.replace(/[\\/]+$/, "");
  return path.startsWith(prefix) && /[\\/]/.test(path.charAt(prefix.length)) ? path.slice(prefix.length + 1) : baseName(path);
}

const isStringList = (v: unknown): v is string[] => Array.isArray(v) && v.every((s) => typeof s === "string");

/** The root folders to look in: all of them unless some are picked (kept with the user). */
function useFolders() {
  const [movies, series] = useQueries({ queries: [rootFoldersQuery("movie"), rootFoldersQuery("tv")] });
  const roots = useMemo(() => [...(movies.data ?? []), ...(series.data ?? [])].map((r) => r.path), [movies.data, series.data]);
  const [picked, setPicked] = usePreference<string[]>("orphans.folders", [], isStringList);
  const chosen = roots.filter((r) => picked.includes(r));
  const included = chosen.length ? chosen : roots;
  const toggle = (root: string) => {
    const next = included.includes(root) ? included.filter((r) => r !== root) : [...included, root];
    if (next.length === 0) return; // at least one
    setPicked(next.length === roots.length ? [] : next);
  };
  return { roots, included, toggle, all: included.length === roots.length };
}

function FolderChips({ roots, included, onToggle }: { roots: string[]; included: string[]; onToggle: (root: string) => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {roots.map((root) => {
        const on = included.includes(root);
        return (
          <button
            key={root}
            type="button"
            aria-pressed={on}
            onClick={() => onToggle(root)}
            title={root}
            className={cn(
              "inline-flex h-8 max-w-full items-center gap-1.5 rounded-lg border px-3 text-[13px] font-medium transition-colors active:scale-[0.97]",
              on ? "border-transparent bg-action text-white" : "bg-card text-muted-foreground hover:bg-accent",
            )}
          >
            <FolderOpen className="size-3.5 shrink-0" />
            <span className="truncate">{root}</span>
          </button>
        );
      })}
    </div>
  );
}

function ScanButton({ data, onScan, pending }: { data: Orphans | undefined; onScan: () => void; pending: boolean }) {
  if (data?.running) {
    return (
      <span className="inline-flex items-center gap-2 text-sm text-muted-foreground tabular-nums">
        <Loader2 className="size-4 animate-spin" />
        {data.total ? `Checking folders: ${data.checked.toLocaleString()} of ${data.total.toLocaleString()}` : "Starting…"}
      </span>
    );
  }
  return (
    <Button onClick={onScan} disabled={pending}>
      {pending ? <Loader2 className="animate-spin" /> : <ScanSearch />}
      {data?.scanned_at ? "Scan again" : "Scan folders"}
    </Button>
  );
}

function OrphanRow({ item, selected, onSelect }: { item: Orphan; selected: boolean; onSelect: (on: boolean) => void }) {
  const name = inside(item.group, item.path);
  return (
    <label className={cn("flex cursor-pointer items-center gap-3 px-5 py-2 text-sm transition-colors hover:bg-accent/60", selected && "bg-primary/5")} title={item.path}>
      <Checkbox checked={selected} onCheckedChange={(on) => onSelect(on === true)} aria-label={`Select ${name}`} />
      <span className="min-w-0 flex-1">
        <span className="block truncate">{name}</span>
        {(item.note || item.kind === "folder") && (
          <span className="block truncate text-xs text-muted-foreground">
            {item.kind === "folder" && `${item.files.toLocaleString()} file${item.files === 1 ? "" : "s"}`}
            {item.kind === "folder" && item.note && " · "}
            {item.match ? (
              <Link to={titlePage(item.match)} className="text-primary hover:underline" onClick={(e) => e.stopPropagation()}>
                {item.note}
              </Link>
            ) : (
              item.note
            )}
          </span>
        )}
      </span>
      {item.linked && <Badge variant="info">Hardlinked</Badge>}
      <Badge variant={item.kind === "video" || item.kind === "folder" ? "secondary" : "outline"} className="hidden sm:inline-flex">
        {KIND_LABEL[item.kind]}
      </Badge>
      <span className="hidden w-24 text-right text-xs text-muted-foreground tabular-nums lg:block">{new Date(item.modified).toLocaleDateString()}</span>
      <span className="w-20 text-right tabular-nums">{formatBytes(item.size)}</span>
    </label>
  );
}

function GroupCard({ group, items, selected, onSelect }: { group: OrphanGroup; items: Orphan[]; selected: Set<string>; onSelect: (paths: string[], on: boolean) => void }) {
  const picked = items.filter((i) => selected.has(i.path)).length;
  const size = items.reduce((n, i) => n + i.size, 0);
  const label = group.title ? titleName(group.title) : "Not in the Library";
  return (
    <Card className="overflow-hidden [content-visibility:auto]">
      <div className="flex items-center gap-3 border-b px-5 py-3">
        <Checkbox
          checked={picked === items.length ? true : picked > 0 ? "indeterminate" : false}
          onCheckedChange={(on) => onSelect(items.map((i) => i.path), on === true)}
          aria-label={`Select everything in ${label}`}
        />
        {group.title ? (
          <Link to={titlePage(group.title)} className="group flex min-w-0 flex-1 items-center gap-3">
            <Poster path={group.title.poster_path} title={group.title.title} mediaType={group.title.media_type} size="w92" className="w-7 rounded" />
            <span className="truncate font-medium group-hover:text-primary">{label}</span>
          </Link>
        ) : (
          <span className="flex min-w-0 flex-1 items-center gap-3">
            <FolderOpen className="size-5 shrink-0 text-muted-foreground" />
            <span className="min-w-0">
              <span className="block truncate font-medium">{label}</span>
              <span className="block truncate text-xs text-muted-foreground">{group.root}</span>
            </span>
          </span>
        )}
        <span className="shrink-0 text-sm text-muted-foreground tabular-nums">
          {items.length.toLocaleString()} · <span className="font-medium text-foreground">{formatBytes(size)}</span>
        </span>
      </div>
      {items.map((item) => (
        <OrphanRow key={item.path} item={item} selected={selected.has(item.path)} onSelect={(on) => onSelect([item.path], on)} />
      ))}
    </Card>
  );
}

export function OrphansPage() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["orphans"], queryFn: () => api<Orphans>("/orphans") });
  const folders = useFolders();
  const [kind, setKind] = useState<Kind | "all">("all");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const recycleDays = useRecycleDays();
  // a new scan starts over: nothing picked
  useEffect(() => setSelected(new Set()), [data?.scanned_at]);

  const items = useMemo(() => data?.items ?? [], [data]);
  const counts = useMemo(() => {
    const out = new Map<Kind, number>();
    for (const i of items) out.set(i.kind, (out.get(i.kind) ?? 0) + 1);
    return out;
  }, [items]);
  const shown = kind === "all" ? items : items.filter((i) => i.kind === kind);
  const groupOf = useMemo(() => new Map((data?.groups ?? []).map((g) => [g.key, g])), [data?.groups]);
  const groups = useMemo(() => {
    const out = new Map<string, Orphan[]>();
    for (const item of shown) out.set(item.group, [...(out.get(item.group) ?? []), item]);
    return [...out].map(([key, list]) => ({ group: groupOf.get(key) ?? { key, root: key, title: null }, items: list }));
  }, [groupOf, shown]);
  const chosen = items.filter((i) => selected.has(i.path));
  const going = chosen.reduce((n, i) => n + i.size, 0);
  const freeing = chosen.reduce((n, i) => n + i.frees, 0);

  const select = (paths: string[], on: boolean) =>
    setSelected((s) => {
      const next = new Set(s);
      for (const p of paths) {
        if (on) next.add(p);
        else next.delete(p);
      }
      return next;
    });

  const scan = useMutation({
    mutationFn: () => api("/orphans/scan", { body: { folders: folders.all ? [] : folders.included } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["orphans"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: () => api<{ moved: number; freed: number; deleted: number; errors: string[]; recycle_days: number }>("/orphans/delete", { body: { paths: chosen.map((i) => i.path) } }),
    onSuccess: (r) => {
      setConfirming(false);
      setSelected(new Set());
      if (r.deleted) {
        const what = `${r.deleted.toLocaleString()} orphaned file${r.deleted === 1 ? "" : "s"} and folders`;
        toast.success(r.recycle_days ? `${formatBytes(r.moved)} moved to the Recycle Bin` : `${formatBytes(r.freed)} freed`, {
          description: r.recycle_days ? `${what}, kept for ${r.recycle_days} days.` : `${what} deleted.`,
          action: r.recycle_days ? { label: "Open", onClick: () => (window.location.href = "/files/recycle-bin") } : undefined,
        });
      }
      if (r.errors.length) toast.error(`${r.errors.length} couldn't be deleted`, { description: r.errors.join("\n") });
      for (const key of ["orphans", "drivespace", "recyclebin"]) qc.invalidateQueries({ queryKey: [key] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const allShown = shown.length > 0 && shown.every((i) => selected.has(i.path));
  const someShown = shown.some((i) => selected.has(i.path));

  return (
    <>
      <PageHeader title="Orphaned Files" actions={(data?.scanned_at || data?.running) && <ScanButton data={data} onScan={() => scan.mutate()} pending={scan.isPending} />} />
      {folders.roots.length > 1 && (
        <div className="mb-5">
          <FolderChips roots={folders.roots} included={folders.included} onToggle={folders.toggle} />
        </div>
      )}
      {isLoading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : error ? (
        <EmptyState icon={FileQuestion} title="Couldn't Load Orphaned Files" description={errorMessage(error)} />
      ) : !data?.scanned_at ? (
        <EmptyState
          icon={ScanSearch}
          title={data?.running ? "Scanning Your Folders…" : "Scan for Files the Library Doesn't Know"}
          action={!data?.running && <Button onClick={() => scan.mutate()}>Scan folders</Button>}
        />
      ) : (
        <>
          {data.skipped.length > 0 && <p className="mb-3 text-sm font-medium text-warning">Offline, not checked: {data.skipped.join(", ")}</p>}
          {items.length === 0 ? (
            <EmptyState icon={FileQuestion} title="No Orphaned Files" description={`Scanned ${relativeTime(data.scanned_at)}`} />
          ) : (
            <>
              <div className="mb-3 flex flex-wrap items-center gap-3">
                <span className="text-sm text-muted-foreground tabular-nums">
                  <span className="font-medium text-foreground">{items.length.toLocaleString()}</span> orphaned · <span className="font-medium text-foreground">{formatBytes(data.size)}</span>
                  {data.frees !== data.size && <> · frees {formatBytes(data.frees)}</>} · scanned {relativeTime(data.scanned_at)}
                </span>
                <div className="ml-auto flex items-center gap-3">
                  {chosen.length > 0 && (
                    <span className="text-sm text-muted-foreground tabular-nums">
                      {chosen.length.toLocaleString()} selected · frees {formatBytes(freeing)}
                    </span>
                  )}
                  <Button variant="outline" className="text-destructive" disabled={chosen.length === 0} onClick={() => setConfirming(true)}>
                    <Trash2 /> Delete selected
                  </Button>
                </div>
              </div>
              <div className="mb-4 flex flex-wrap items-center gap-2">
                <Checkbox checked={allShown ? true : someShown ? "indeterminate" : false} onCheckedChange={(on) => select(shown.map((i) => i.path), on === true)} aria-label="Select all shown" className="mr-1" />
                {(["all", ...(Object.keys(KIND_FILTER) as Kind[]).filter((k) => counts.has(k))] as const).map((k) => (
                  <button
                    key={k}
                    type="button"
                    aria-pressed={kind === k}
                    onClick={() => setKind(k)}
                    className={cn("h-8 rounded-lg border px-3 text-[13px] font-medium tabular-nums transition-colors active:scale-[0.97]", kind === k ? "border-transparent bg-action text-white" : "bg-card text-muted-foreground hover:bg-accent")}
                  >
                    {k === "all" ? `All ${items.length.toLocaleString()}` : `${KIND_FILTER[k]} ${counts.get(k)?.toLocaleString()}`}
                  </button>
                ))}
              </div>
              <div className="flex flex-col gap-4">
                {groups.map(({ group, items: list }) => (
                  <GroupCard key={group.key} group={group} items={list} selected={selected} onSelect={select} />
                ))}
              </div>
            </>
          )}
        </>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Delete ${chosen.length.toLocaleString()} Orphaned ${chosen.length === 1 ? "File" : "Files"}?`}
        description={
          <>
            {going === freeing ? `${formatBytes(going)} goes.` : `${formatBytes(going)} goes, freeing ${formatBytes(freeing)} (hardlinked files free nothing).`} {recycleNote(recycleDays)}
            <span className="mt-3 block max-h-56 overflow-y-auto rounded-lg border bg-muted/40 px-3 py-2 text-xs text-foreground">
              {chosen.map((i) => {
                const title = groupOf.get(i.group)?.title;
                return (
                  <span key={i.path} className="block truncate" title={i.path}>
                    {title ? `${titleName(title)} › ${inside(i.group, i.path)}` : inside(i.group, i.path)}
                  </span>
                );
              })}
            </span>
          </>
        }
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => remove.mutate()}
      />
    </>
  );
}
