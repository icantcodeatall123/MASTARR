import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Copy, Loader2, ScanSearch, Trash2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Badge, Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import type { MediaType } from "@/lib/types";
import { cn, formatBytes, relativeTime } from "@/lib/utils";

interface DuplicateFile {
  path: string;
  size: number;
  quality: string | null;
  /** The library's own file. */
  tracked: boolean;
  /** Set when the copy sits in a folder of its own that isn't in the library. */
  other_folder: string | null;
}

interface DuplicateGroup {
  key: string;
  media_type: MediaType;
  id: number;
  title: string;
  year: number;
  poster_path: string | null;
  /** The episode, for series ("S01E03"). */
  label: string | null;
  files: DuplicateFile[];
  keep: string;
  wasted: number;
}

interface Duplicates {
  scanned_at: string | null;
  groups: DuplicateGroup[];
  wasted: number;
  running: boolean;
  checked: number;
  total: number;
}

const fileName = (path: string) => path.split(/[\\/]/).pop() ?? path;
const folderName = (path: string) => fileName(path.replace(/[\\/]+$/, ""));

function ScanButton({ data, onScan, pending }: { data: Duplicates | undefined; onScan: () => void; pending: boolean }) {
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
      {data?.scanned_at ? "Scan again" : "Scan library"}
    </Button>
  );
}

function GroupRow({ group, keep, onKeep, selected, onSelect }: { group: DuplicateGroup; keep: string; onKeep: (path: string) => void; selected: boolean; onSelect: (on: boolean) => void }) {
  const frees = group.files.filter((f) => f.path !== keep).reduce((n, f) => n + f.size, 0);
  const name = `${group.title}${group.label ? ` · ${group.label}` : ""}`;
  return (
    <div className={cn("border-b px-5 py-4 last:border-b-0", selected && "bg-primary/5")}>
      <div className="flex items-center gap-3">
        <Checkbox checked={selected} onCheckedChange={(on) => onSelect(on === true)} aria-label={`Select ${name}`} />
        <Link to={group.media_type === "movie" ? `/movies/${group.id}` : `/tv/${group.id}`} className="group flex min-w-0 flex-1 items-center gap-3">
          <Poster path={group.poster_path} title={group.title} mediaType={group.media_type} size="w92" className="w-8 rounded" />
          <span className="min-w-0">
            <span className="block truncate font-medium group-hover:text-primary">{name}</span>
            <span className="text-xs text-muted-foreground">
              {group.year || "—"} · {group.files.length} copies
            </span>
          </span>
        </Link>
        <span className="shrink-0 text-sm text-muted-foreground tabular-nums">
          frees <span className="font-medium text-foreground">{formatBytes(frees)}</span>
        </span>
      </div>
      <fieldset className="mt-3 ml-7 flex min-w-0 flex-col gap-1">
        <legend className="sr-only">Which copy of {name} to keep</legend>
        {group.files.map((file) => {
          const kept = file.path === keep;
          return (
            <label
              key={file.path}
              className={cn("flex cursor-pointer items-center gap-3 rounded-lg px-3 py-2 text-sm transition-colors hover:bg-accent/60", kept ? "bg-accent/40" : "text-muted-foreground")}
              title={file.path}
            >
              <input type="radio" name={group.key} checked={kept} onChange={() => onKeep(file.path)} className="size-4 shrink-0 accent-[var(--action)]" />
              <span className="min-w-0 flex-1">
                <span className={cn("block truncate", kept && "font-medium text-foreground")}>{fileName(file.path)}</span>
                {file.other_folder && <span className="block truncate text-xs">In another folder: {folderName(file.other_folder)}</span>}
              </span>
              {file.tracked ? <Badge variant="secondary">Library file</Badge> : <Badge variant="outline">Copy</Badge>}
              <span className="hidden min-w-32 shrink-0 text-right whitespace-nowrap lg:block">{file.quality ?? "Unknown"}</span>
              <span className={cn("w-20 text-right tabular-nums", kept ? "font-medium text-foreground" : "line-through decoration-muted-foreground/50")}>{formatBytes(file.size)}</span>
            </label>
          );
        })}
      </fieldset>
    </div>
  );
}

export function DuplicatesPage() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["duplicates"], queryFn: () => api<Duplicates>("/duplicates") });
  const groups = useMemo(() => data?.groups ?? [], [data]);
  const [keep, setKeep] = useState<Record<string, string>>({});
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirming, setConfirming] = useState(false);
  const recycleDays = useRecycleDays();
  // a new scan starts over: the library's file kept, nothing selected
  useEffect(() => {
    setKeep(Object.fromEntries(groups.map((g) => [g.key, g.keep])));
    setSelected(new Set());
  }, [data?.scanned_at]); // eslint-disable-line react-hooks/exhaustive-deps

  const scan = useMutation({
    mutationFn: () => api("/duplicates/scan", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["duplicates"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const chosen = groups.filter((g) => selected.has(g.key));
  const keepOf = (g: DuplicateGroup) => keep[g.key] ?? g.keep;
  const freeing = chosen.reduce((n, g) => n + g.files.filter((f) => f.path !== keepOf(g)).reduce((m, f) => m + f.size, 0), 0);
  const replacing = chosen.filter((g) => g.files.some((f) => f.tracked) && !g.files.find((f) => f.path === keepOf(g))?.tracked).length;
  const resolve = useMutation({
    mutationFn: () => api<{ freed: number; resolved: number; errors: string[]; recycle_days: number }>("/duplicates/resolve", { body: { groups: chosen.map((g) => ({ key: g.key, keep: keepOf(g) })) } }),
    onSuccess: (r) => {
      setConfirming(false);
      setSelected(new Set());
      if (r.resolved) {
        const copies = `Extra copies of ${r.resolved} title${r.resolved === 1 ? "" : "s"}`;
        toast.success(r.recycle_days ? `${formatBytes(r.freed)} moved to the Recycle Bin` : `${formatBytes(r.freed)} freed`, {
          description: r.recycle_days ? `${copies}, kept for ${r.recycle_days} days.` : `${copies} deleted.`,
          action: r.recycle_days ? { label: "Open", onClick: () => (window.location.href = "/files/recycle-bin") } : undefined,
        });
      }
      if (r.errors.length) toast.error(`${r.errors.length} couldn't be sorted out`, { description: r.errors.join("\n") });
      for (const key of ["duplicates", "movies", "series", "drivespace"]) qc.invalidateQueries({ queryKey: [key] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const allChosen = groups.length > 0 && chosen.length === groups.length;

  return (
    <>
      <PageHeader
        title="Duplicates"
       
        actions={(data?.scanned_at || data?.running) && <ScanButton data={data} onScan={() => scan.mutate()} pending={scan.isPending} />}
      />
      {isLoading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : error ? (
        <EmptyState icon={Copy} title="Couldn't Load Duplicates" description={errorMessage(error)} />
      ) : !data?.scanned_at ? (
        <EmptyState
          icon={ScanSearch}
          title={data?.running ? "Scanning Your Library…" : "Scan Your Library for Extra Copies"}
          action={!data?.running && <Button onClick={() => scan.mutate()}>Scan library</Button>}
        />
      ) : groups.length === 0 ? (
        <EmptyState icon={Copy} title="No Duplicates" description={`Scanned ${relativeTime(data.scanned_at)}`} />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-3">
            <span className="text-sm text-muted-foreground tabular-nums">
              <span className="font-medium text-foreground">{groups.length.toLocaleString()}</span> title{groups.length === 1 ? "" : "s"} with extra copies ·{" "}
              <span className="font-medium text-foreground">{formatBytes(data.wasted)}</span> to free · scanned {relativeTime(data.scanned_at)}
            </span>
            <div className="ml-auto flex items-center gap-3">
              {chosen.length > 0 && <span className="text-sm text-muted-foreground tabular-nums">{chosen.length} selected</span>}
              <Button variant="outline" className="text-destructive" disabled={chosen.length === 0} onClick={() => setConfirming(true)}>
                <Trash2 /> Delete extra copies
              </Button>
            </div>
          </div>
          <Card className="overflow-hidden">
            <div className="flex items-center gap-3 border-b px-5 py-3 text-xs font-medium text-muted-foreground">
              <Checkbox
                checked={allChosen ? true : chosen.length > 0 ? "indeterminate" : false}
                onCheckedChange={(on) => setSelected(on === true ? new Set(groups.map((g) => g.key)) : new Set())}
                aria-label="Select all"
              />
              Biggest first. The library's file is kept unless you pick another copy.
            </div>
            {groups.map((group) => (
              <GroupRow
                key={group.key}
                group={group}
                keep={keepOf(group)}
                onKeep={(path) => {
                  setKeep((k) => ({ ...k, [group.key]: path }));
                  setSelected((s) => new Set(s).add(group.key));
                }}
                selected={selected.has(group.key)}
                onSelect={(on) =>
                  setSelected((s) => {
                    const next = new Set(s);
                    if (on) next.add(group.key);
                    else next.delete(group.key);
                    return next;
                  })
                }
              />
            ))}
          </Card>
        </>
      )}
      <ConfirmDialog
        open={confirming}
        onOpenChange={setConfirming}
        title={`Delete Extra Copies of ${chosen.length} Title${chosen.length === 1 ? "" : "s"}?`}
        description={
          <>
            {formatBytes(freeing)} of files go, keeping the one you picked for each. {recycleNote(recycleDays)}
            {replacing > 0 && ` For ${replacing} of them you kept a copy instead of the library's file: it's imported (moved into the title's folder, and renamed if Media Management renames files) and the library's file goes too.`}
          </>
        }
        confirmLabel="Delete copies"
        pending={resolve.isPending}
        onConfirm={() => resolve.mutate()}
      />
    </>
  );
}
