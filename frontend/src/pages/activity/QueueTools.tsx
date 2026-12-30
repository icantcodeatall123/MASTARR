import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArrowDownWideNarrow, Brush, FileX, Folder, Loader2, Trash2 } from "lucide-react";
import { EmptyState } from "@/components/layout/shared";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Checkbox, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import type { LeftoverScan } from "@/lib/types";
import { formatBytes } from "@/lib/utils";

function LeftoversDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState(false);
  const scan = useMutation({
    mutationFn: () => api<LeftoverScan>("/queue/leftovers"),
    onSuccess: (r) => setSelected(new Set(r.items.map((i) => i.path))),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const remove = useMutation({
    mutationFn: (paths: string[]) => api<{ deleted: number; bytes: number; errors: string[] }>("/queue/leftovers/delete", { method: "POST", body: { paths } }),
    onSuccess: (r) => {
      setConfirm(false);
      if (r.errors.length) toast.warning(`Deleted ${r.deleted} (${formatBytes(r.bytes)}); ${r.errors.length} skipped`, { description: r.errors.slice(0, 3).join("\n") });
      else toast.success(`Deleted ${r.deleted} leftover${r.deleted === 1 ? "" : "s"} (${formatBytes(r.bytes)})`);
      scan.mutate();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const { mutate: runScan, reset } = scan;
  useEffect(() => {
    if (open) runScan();
    else reset();
  }, [open, runScan, reset]);

  const items = scan.data?.items ?? [];
  const chosen = items.filter((i) => selected.has(i.path));
  const chosenSize = chosen.reduce((sum, i) => sum + i.size, 0);
  const toggle = (path: string, on: boolean) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (on) next.add(path);
      else next.delete(path);
      return next;
    });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="max-h-[92dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Download Folder Leftovers</DialogTitle>
        </DialogHeader>
        {scan.isPending ? (
          <div className="flex flex-col gap-2">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : scan.data ? (
          <div className="flex flex-col gap-3">
            <p className="text-xs text-muted-foreground">
              Scanned {scan.data.roots.length ? scan.data.roots.map((r) => <code key={r} className="mx-0.5 rounded bg-muted px-1 py-0.5">{r}</code>) : "no folders"}
              {" · "}
              {scan.data.protected_torrents} torrent{scan.data.protected_torrents === 1 ? "" : "s"} in qBittorrent left alone
              {scan.data.skipped_roots.length > 0 && <> · skipped {scan.data.skipped_roots.join(", ")} (too broad)</>}
            </p>
            {items.length === 0 ? (
              <EmptyState icon={Brush} title="Nothing to Clean Up" className="py-10" />
            ) : (
              <ul className="flex max-h-[50dvh] flex-col overflow-y-auto rounded-lg border">
                {items.map((item) => {
                  const Icon = item.is_folder ? Folder : FileX;
                  return (
                    <li key={item.path} className="border-b last:border-b-0">
                      <label className="flex cursor-pointer items-start gap-3 px-3 py-2.5 text-sm hover:bg-accent/50">
                        <Checkbox className="mt-0.5" checked={selected.has(item.path)} onCheckedChange={(c) => toggle(item.path, c === true)} />
                        <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                        <span className="min-w-0 flex-1">
                          <span className="block font-medium [overflow-wrap:anywhere]">{item.display}</span>
                          <span className="text-xs text-muted-foreground">{item.reason}</span>
                        </span>
                        <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{formatBytes(item.size)}</span>
                      </label>
                    </li>
                  );
                })}
              </ul>
            )}
          </div>
        ) : null}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button variant="destructive" disabled={chosen.length === 0 || remove.isPending} onClick={() => setConfirm(true)}>
            <Trash2 />
            Delete {chosen.length || ""} {chosen.length ? `(${formatBytes(chosenSize)})` : ""}
          </Button>
        </DialogFooter>
      </DialogContent>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title={`Delete ${chosen.length} Leftover${chosen.length === 1 ? "" : "s"}?`}
        description={`${formatBytes(chosenSize)} is deleted for good. Mastarr checks qBittorrent's torrent list again first and skips anything a torrent uses now.`}
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => remove.mutate(chosen.map((i) => i.path))}
      />
    </Dialog>
  );
}

/** QBitTools's "Queue downloads smallest first": every download in qBittorrent's queue, smallest on top. Mastarr also keeps
 * the queue in that order on its own (Settings > Download Clients > Keep downloads smallest first). */
function SortQueueButton() {
  const qc = useQueryClient();
  const sort = useMutation({
    mutationFn: () => api<{ downloads: number; changed: boolean; in_order: boolean }>("/queue/sort", { method: "POST" }),
    onSuccess: (r) => {
      if (r.downloads === 0) toast.info("No downloads are waiting in qBittorrent's queue");
      else if (!r.changed) toast.success("The queue is already smallest first");
      else toast.success(r.in_order ? `Ordered ${r.downloads} downloads smallest first` : "Moved the downloads, but the queue changed meanwhile");
      qc.invalidateQueries({ queryKey: ["queue"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Tooltip content="Smallest first">
      <Button variant="outline" onClick={() => sort.mutate()} disabled={sort.isPending}>
        {sort.isPending ? <Loader2 className="animate-spin" /> : <ArrowDownWideNarrow />}
        Smallest first
      </Button>
    </Tooltip>
  );
}

export function QueueToolsMenu() {
  const [leftovers, setLeftovers] = useState(false);
  return (
    <>
      <SortQueueButton />
      <Button variant="outline" onClick={() => setLeftovers(true)}>
        <Brush />
        Find leftovers
      </Button>
      <LeftoversDialog open={leftovers} onOpenChange={setLeftovers} />
    </>
  );
}
