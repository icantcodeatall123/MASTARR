import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FileVideo, Folder, Loader2, RotateCcw, Trash2 } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { KEEP_OPTIONS, type RecycledItem, useRecycleBin } from "@/lib/recyclebin";
import { formatBytes, formatDateTime, relativeTime } from "@/lib/utils";

/** "in 3 days", "today" or "in 5 hours": when it goes for good. */
function goesFor(expires: string | null): string {
  if (!expires) return "When emptied";
  const ms = new Date(expires).getTime() - Date.now();
  if (ms <= 0) return "At the next cleanup";
  const hours = Math.round(ms / 3_600_000);
  return hours < 24 ? `In ${Math.max(1, hours)} hour${hours === 1 ? "" : "s"}` : `In ${Math.round(hours / 24)} day${Math.round(hours / 24) === 1 ? "" : "s"}`;
}

function titleLink(item: RecycledItem): string | null {
  if (!item.title_id || item.is_folder) return null; // a deleted title's folder: the title isn't in the library any more
  return item.media_type === "movie" ? `/movies/${item.title_id}` : item.media_type === "tv" ? `/tv/${item.title_id}` : null;
}

export function RecycleBinPage() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useRecycleBin();
  const [emptying, setEmptying] = useState(false);
  const [deleting, setDeleting] = useState<RecycledItem | null>(null);
  const refresh = () => {
    for (const key of ["recyclebin", "movies", "series", "drivespace", "duplicates"]) qc.invalidateQueries({ queryKey: [key] });
  };
  const keep = useMutation({
    mutationFn: (days: number) => api("/recyclebin/settings", { method: "PUT", body: { days } }),
    onSuccess: (_, days) => {
      toast.success(days ? `Deleted files are kept for ${days} day${days === 1 ? "" : "s"}` : "The Recycle Bin is off", {
        description: days ? undefined : "From now on deletions are for good. What's in the bin stays until you empty it.",
      });
      qc.invalidateQueries({ queryKey: ["recyclebin"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const restore = useMutation({
    mutationFn: (item: RecycledItem) => api<{ restored: string }>(`/recyclebin/${item.id}/restore`, { method: "POST" }),
    onSuccess: (r, item) => {
      toast.success(`${item.title || "It"} is back`, {
        description: item.title_id && !item.is_folder ? "Mastarr is rescanning it into the library." : item.is_folder ? `Restored to ${r.restored}. Add it again with Library Import if you want it in the library.` : r.restored,
      });
      refresh();
    },
    onError: (e) => toast.error("Couldn't put it back", { description: errorMessage(e) }),
  });
  const remove = useMutation({
    mutationFn: (item: RecycledItem) => api<{ freed: number }>(`/recyclebin/${item.id}`, { method: "DELETE" }),
    onSuccess: (r) => {
      setDeleting(null);
      toast.success(`${formatBytes(r.freed)} freed`);
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const empty = useMutation({
    mutationFn: () => api<{ freed: number }>("/recyclebin/empty", { method: "POST" }),
    onSuccess: (r) => {
      setEmptying(false);
      toast.success("Recycle Bin emptied", { description: `${formatBytes(r.freed)} freed.` });
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const days = data?.days ?? 7;
  const items = data?.items ?? [];

  return (
    <>
      <PageHeader
        title="Recycle Bin"
        description={days > 0 ? `Kept ${days} day${days === 1 ? "" : "s"}` : "Off"}
        actions={
          <>
            <Select
              aria-label="Keep deleted files for"
              value={String(days)}
              onValueChange={(v) => keep.mutate(Number(v))}
              options={KEEP_OPTIONS.some((o) => o.value === String(days)) ? KEEP_OPTIONS : [...KEEP_OPTIONS, { value: String(days), label: `${days} days` }]}
              className="h-9"
            />
            <Button variant="outline" className="text-destructive" disabled={items.length === 0} onClick={() => setEmptying(true)}>
              <Trash2 /> Empty
            </Button>
          </>
        }
      />
      {isLoading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : error ? (
        <EmptyState icon={Trash2} title="Couldn't Read the Recycle Bin" description={errorMessage(error)} />
      ) : items.length === 0 ? (
        <EmptyState
          icon={Trash2}
          title="The Recycle Bin Is Empty"
        />
      ) : (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-1 text-sm text-muted-foreground tabular-nums">
            <span>
              <span className="font-medium text-foreground">{items.length.toLocaleString()}</span> item{items.length === 1 ? "" : "s"} ·{" "}
              <span className="font-medium text-foreground">{formatBytes(data?.total_size)}</span>
            </span>
            {data?.bins.map((b) => (
              <span key={b.path} className="truncate" title={b.path}>
                {b.path} · {formatBytes(b.size)}
              </span>
            ))}
          </div>
          <Card className="overflow-hidden">
            <table className="fit-table text-sm">
              <thead>
                <tr className="border-b text-left text-xs font-medium text-muted-foreground">
                  <th className="fill px-5 py-3">What</th>
                  <th className="hidden px-2.5 py-3 lg:table-cell">From</th>
                  <th className="px-2.5 py-3">Deleted</th>
                  <th className="hidden px-2.5 py-3 xl:table-cell">Gone for good</th>
                  <th className="px-2.5 py-3 text-right">Size</th>
                  <th className="py-3 pr-5 pl-2.5 text-right">
                    <span className="sr-only">Actions</span>
                  </th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {items.map((item) => {
                  const link = titleLink(item);
                  const Icon = item.is_folder ? Folder : FileVideo;
                  const name = item.original_path.split(/[\\/]/).pop();
                  return (
                    <tr key={item.id}>
                      <td className="fill px-5 py-3">
                        <div className="flex min-w-0 items-start gap-2.5">
                          <Icon className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
                          <div className="min-w-0">
                            {link ? (
                              <Link to={link} className="block truncate font-medium hover:text-primary">
                                {item.title || name}
                              </Link>
                            ) : (
                              <div className="truncate font-medium">{item.title || name}</div>
                            )}
                            <div className="truncate text-xs text-muted-foreground" title={item.original_path}>
                              {item.original_path}
                              {item.files > 1 && ` (+${item.files - 1} more)`}
                            </div>
                          </div>
                        </div>
                      </td>
                      <td className="hidden px-2.5 py-3 lg:table-cell">
                        <Badge variant="secondary">{item.source}</Badge>
                      </td>
                      <td className="px-2.5 py-3 text-muted-foreground" title={formatDateTime(item.deleted_at)}>
                        {relativeTime(item.deleted_at)}
                      </td>
                      <td className="hidden px-2.5 py-3 text-muted-foreground xl:table-cell">{goesFor(item.expires_at)}</td>
                      <td className="px-2.5 py-3 text-right font-medium tabular-nums">{formatBytes(item.size)}</td>
                      <td className="py-3 pr-5 pl-2.5">
                        <div className="flex justify-end gap-1">
                          <Button variant="secondary" size="sm" disabled={restore.isPending} onClick={() => restore.mutate(item)}>
                            {restore.isPending && restore.variables?.id === item.id ? <Loader2 className="animate-spin" /> : <RotateCcw />} Restore
                          </Button>
                          <Tooltip content="Delete for good now">
                            <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => setDeleting(item)} aria-label={`Delete ${item.title || name} for good`}>
                              <Trash2 />
                            </Button>
                          </Tooltip>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </Card>
        </>
      )}
      <ConfirmDialog
        open={emptying}
        onOpenChange={setEmptying}
        title="Empty the Recycle Bin?"
        description={`${items.length.toLocaleString()} item${items.length === 1 ? "" : "s"} (${formatBytes(data?.total_size)}) are deleted for good. This can't be undone.`}
        confirmLabel="Empty"
        pending={empty.isPending}
        onConfirm={() => empty.mutate()}
      />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.title || "This"} for Good?`}
        description={`${formatBytes(deleting?.size)} is deleted now instead of ${deleting?.expires_at ? goesFor(deleting.expires_at).toLowerCase() : "later"}. This can't be undone.`}
        confirmLabel="Delete for good"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting)}
      />
    </>
  );
}
