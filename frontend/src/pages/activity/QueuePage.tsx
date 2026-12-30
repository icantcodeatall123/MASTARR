import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, ArrowUpToLine, CircleAlert, CircleCheck, Download, Film, FolderInput, Gauge, Hourglass, Loader2, Pause, Play, RefreshCw, Snail, Trash2, Tv, TriangleAlert, UserX } from "lucide-react";
import { useMemo, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { BarAction, type Selection, SelectAllBox, SelectionBar, SelectModeButton, SelectRow, useSelection } from "@/components/library/Selection";
import { Badge, Card, Checkbox, Skeleton, Switch } from "@/components/ui/misc";
import { episodeLabel } from "@/lib/tv";
import { PairFilesDialog } from "@/pages/activity/ManualImportPage";
import { api, errorMessage } from "@/lib/api";
import { useRealtimeState } from "@/lib/realtime";
import type { QueueItem, QueueSnapshot, QueueStatus, TrackedDownloadState, TransferInfo } from "@/lib/types";
import { cn, formatBytes, formatEta, formatInterval, formatSpeed, relativeTime } from "@/lib/utils";
import { OutsideDownloads } from "@/pages/activity/OutsideDownloads";
import { QueueToolsMenu } from "@/pages/activity/QueueTools";
import { ScheduledMoves } from "@/pages/activity/ScheduledMoves";
import type { ScheduleItem } from "@/pages/settings/SchedulesPage";

const FLAG_LABEL: Record<NonNullable<QueueItem["flag"]>["kind"], string> = { stalled: "Stalled", slow: "Slow", stuck: "Stuck", noseeds: "No seeders" };

export function useQueue() {
  // Live updates arrive over SSE ("queue.updated"); this is the first load and a slow fallback.
  // "queue.updated" pushes every change; polling only covers a dropped realtime connection
  const live = useRealtimeState() === "open";
  return useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), refetchInterval: live ? false : 30_000 });
}

/** Completed download handling states (Radarr's TrackedDownloadState) worth showing next to the client's. */
const TRACKED: Partial<Record<TrackedDownloadState, { label: string; variant: "info" | "warning" | "success" | "destructive" }>> = {
  importPending: { label: "Import pending", variant: "info" },
  importing: { label: "Importing", variant: "info" },
  importBlocked: { label: "Import blocked", variant: "warning" },
  imported: { label: "Imported", variant: "success" },
  failedPending: { label: "Failing", variant: "destructive" },
  failed: { label: "Failed", variant: "destructive" },
  ignored: { label: "Ignored", variant: "info" },
};

const STATUS: Record<QueueStatus, { label: string; bar: string; text: string }> = {
  downloading: { label: "Downloading", bar: "bg-primary", text: "text-primary" },
  queued: { label: "Queued", bar: "bg-muted-foreground/50", text: "text-muted-foreground" },
  paused: { label: "Paused", bar: "bg-muted-foreground/40", text: "text-muted-foreground" },
  completed: { label: "Completed", bar: "bg-success", text: "text-success" },
  warning: { label: "Warning", bar: "bg-warning", text: "text-warning" },
  failed: { label: "Failed", bar: "bg-destructive", text: "text-destructive" },
};

function statusLabel(item: QueueItem): string {
  if (item.status === "completed") return item.upload_speed > 0 || item.state === "uploading" ? "Seeding" : "Completed";
  if (item.state === "metaDL" || item.state === "forcedMetaDL") return "Fetching metadata";
  if (item.state === "stalledDL") return "Stalled";
  if (item.state?.startsWith("checking")) return "Checking";
  if (item.state === "forcedDL") return "Downloading (forced)";
  return STATUS[item.status].label;
}

function ProgressBar({ item, label }: { item: QueueItem; label: string }) {
  const pct = Math.max(0, Math.min(100, item.progress * 100));
  return (
    <div
      className="h-1.5 w-full overflow-hidden rounded-full bg-muted"
      role="progressbar"
      aria-valuenow={Math.round(pct)}
      aria-valuemin={0}
      aria-valuemax={100}
      aria-label={`${label} progress`}
    >
      <div className={cn("h-full rounded-full transition-[width] duration-700 ease-out", STATUS[item.status].bar)} style={{ width: `${pct}%` }} />
    </div>
  );
}

/** Radarr's queue removal: remove from the download client, and/or blocklist the release (then search again unless skipped). */
function RemoveDialog({ item, client, onClose }: { item: QueueItem | null; client: string; onClose: () => void }) {
  const qc = useQueryClient();
  const [removeFromClient, setRemoveFromClient] = useState(true);
  const [deleteData, setDeleteData] = useState(false);
  const [blocklist, setBlocklist] = useState(false);
  const [skipRedownload, setSkipRedownload] = useState(false);
  const reset = () => {
    setRemoveFromClient(true);
    setDeleteData(false);
    setBlocklist(false);
    setSkipRedownload(false);
  };
  const remove = useMutation({
    mutationFn: () =>
      api<QueueSnapshot>(
        `/queue/${item?.download_id}?remove_from_client=${removeFromClient}&delete_data=${removeFromClient && deleteData}&blocklist=${blocklist}&skip_redownload=${blocklist && skipRedownload}`,
        { method: "DELETE" },
      ),
    onSuccess: (snapshot) => {
      qc.setQueryData(["queue"], snapshot);
      qc.invalidateQueries({ queryKey: ["blocklist"] });
      toast.success(
        blocklist ? (skipRedownload ? "Blocklisted" : "Blocklisted; searching for another release") : removeFromClient ? `Removed from ${client}` : "Download ignored",
      );
      reset();
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  // Blocklisting (and the replacement search) needs the library title the download belongs to.
  const inLibrary = Boolean(item?.tracked?.movie_id || item?.tracked?.series_id);
  return (
    <Dialog
      open={item !== null}
      onOpenChange={(o) => {
        if (!o) {
          reset();
          onClose();
        }
      }}
    >
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Remove from Queue?</DialogTitle>
          <DialogDescription className="break-all">{item?.grab?.title ?? item?.title}</DialogDescription>
        </DialogHeader>
        <div className="flex flex-col gap-2">
          <label className="flex items-start gap-3 rounded-lg border p-3 text-sm">
            <Checkbox className="mt-0.5" checked={removeFromClient} onCheckedChange={(c) => setRemoveFromClient(c === true)} />
            <span>
              Remove from {client}
              <span className="block text-xs text-muted-foreground">Otherwise the torrent keeps running and Mastarr stops tracking it.</span>
            </span>
          </label>
          {removeFromClient && (
            <label className="ml-6 flex items-start gap-3 rounded-lg border p-3 text-sm">
              <Checkbox className="mt-0.5" checked={deleteData} onCheckedChange={(c) => setDeleteData(c === true)} />
              <span>
                Also delete the downloaded files
                <span className="block text-xs text-muted-foreground">Files already imported to the library are not touched.</span>
              </span>
            </label>
          )}
          {inLibrary && (
            <label className="flex items-start gap-3 rounded-lg border p-3 text-sm">
              <Checkbox className="mt-0.5" checked={blocklist} onCheckedChange={(c) => setBlocklist(c === true)} />
              <span>
                Blocklist the release
                <span className="block text-xs text-muted-foreground">It won't be grabbed again, and Mastarr searches for another one.</span>
              </span>
            </label>
          )}
          {inLibrary && blocklist && (
            <label className="ml-6 flex items-start gap-3 rounded-lg border p-3 text-sm">
              <Checkbox className="mt-0.5" checked={skipRedownload} onCheckedChange={(c) => setSkipRedownload(c === true)} />
              <span>Don't search for a replacement</span>
            </label>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button variant="destructive" disabled={remove.isPending} onClick={() => remove.mutate()}>
            {remove.isPending ? <Loader2 className="animate-spin" /> : <Trash2 />}
            {removeFromClient || blocklist ? "Remove" : "Ignore download"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// The list sets the columns and every row shares them (subgrid): the figures grow to their longest entry instead of
// wrapping
const LIST =
  "xl:grid xl:grid-cols-[minmax(0,1fr)_minmax(200px,max-content)_minmax(120px,max-content)_minmax(110px,max-content)_minmax(80px,max-content)_minmax(70px,max-content)_minmax(140px,max-content)] xl:gap-x-4";
const SELECT_LIST =
  "xl:grid xl:grid-cols-[36px_minmax(0,1fr)_minmax(200px,max-content)_minmax(120px,max-content)_minmax(110px,max-content)_minmax(80px,max-content)_minmax(70px,max-content)_minmax(140px,max-content)] xl:gap-x-4";
const ROW = "xl:col-span-full xl:grid xl:grid-cols-subgrid xl:items-center xl:gap-x-4"; // the list's gap, not the row's own

/** The download client as a whole (Mediarium's Download clients tab): live speeds and limits, the alternative speed limits, pause all. */
function ClientPanel() {
  const qc = useQueryClient();
  const { data, error } = useQuery({ queryKey: ["queue", "transfer"], queryFn: () => api<TransferInfo>("/downloadclient/transfer"), refetchInterval: 5000 });
  const act = useMutation({
    mutationFn: (verb: "pause-all" | "resume-all" | "slow-on" | "slow-off") =>
      verb.startsWith("slow")
        ? api<TransferInfo>("/downloadclient/slow-mode", { method: "PUT", body: { on: verb === "slow-on" } })
        : api<TransferInfo>(`/downloadclient/${verb}`, { method: "POST" }),
    onSuccess: (info, verb) => {
      qc.setQueryData(["queue", "transfer"], info);
      void qc.invalidateQueries({ queryKey: ["queue"], exact: true });
      if (verb === "pause-all") toast.success("Everything paused");
      if (verb === "resume-all") toast.success("Everything resumed");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (error || !data) return null;
  const limit = (bytes: number) => (bytes > 0 ? formatSpeed(bytes) : "no limit");
  return (
    <Card className="flex flex-wrap items-center gap-x-6 gap-y-3 px-5 py-4">
      <div className="flex min-w-0 items-center gap-3">
        <Gauge className="size-5 shrink-0 text-muted-foreground" />
        <span className="font-medium">{data.client}</span>
      </div>
      <div className="flex items-baseline gap-4 text-sm tabular-nums">
        <span className={cn(data.download_speed > 0 && "text-foreground")}>
          <ArrowDown className="mr-1 inline size-3.5" aria-label="Download speed" />
          <span className="font-medium">{formatSpeed(data.download_speed)}</span>
          <span className="text-muted-foreground"> / {limit(data.slow_mode ? data.slow_download_limit : data.download_limit)}</span>
        </span>
        <span>
          <ArrowUp className="mr-1 inline size-3.5" aria-label="Upload speed" />
          <span className="font-medium">{formatSpeed(data.upload_speed)}</span>
          <span className="text-muted-foreground"> / {limit(data.slow_mode ? data.slow_upload_limit : data.upload_limit)}</span>
        </span>
      </div>
      <div className="ml-auto flex flex-wrap items-center gap-2">
        {data.slow_mode !== null && (
          <label className="mr-2 flex items-center gap-2 text-sm font-medium">
            <Gauge className="size-4 text-muted-foreground" />
            Alternative speed
            <Switch checked={data.slow_mode} disabled={act.isPending} onCheckedChange={(on) => act.mutate(on ? "slow-on" : "slow-off")} />
          </label>
        )}
        <Button variant="outline" size="sm" disabled={act.isPending} onClick={() => act.mutate("pause-all")}>
          <Pause />
          Pause all
        </Button>
        <Button variant="outline" size="sm" disabled={act.isPending} onClick={() => act.mutate("resume-all")}>
          <Play />
          Resume all
        </Button>
      </div>
    </Card>
  );
}

function useQueueAction() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: ({ ids, action }: { ids: string[]; action: "pause" | "resume" | "top" }) =>
      ids.length === 1 && action !== "top"
        ? api<QueueSnapshot>(`/queue/${ids[0]}/${action}`, { method: "POST" })
        : api<QueueSnapshot>("/queue/bulk", { method: "POST", body: { download_ids: ids, action } }),
    onSuccess: (snapshot, { ids, action }) => {
      qc.setQueryData(["queue"], snapshot);
      if (action === "top") toast.success(ids.length === 1 ? "Moved to the top of the queue" : `${ids.length} downloads moved to the top`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
}

function QueueRow({ item, onRemove, selection }: { item: QueueItem; onRemove: () => void; selection: Selection<string> }) {
  const paused = item.status === "paused";
  const action = useQueueAction();
  const MediaIcon = item.media_type === "tv" ? Tv : Film;
  const title = item.grab?.title ?? item.title;
  const quality = item.grab?.quality?.quality.name;
  const done = item.size - item.remaining_size;
  const tracked = item.tracked ? (TRACKED[item.tracked.state] ? { ...TRACKED[item.tracked.state]!, state: item.tracked.state } : null) : null;
  // a finished download that isn't imported (blocked, waiting, or not recognized): its files paired by hand, here
  const canImport = item.status === "completed" && item.tracked?.state !== "imported";
  const blocked = canImport && (item.tracked?.state === "importBlocked" || item.tracked?.status === "warning" || item.tracked?.status === "error");
  const [pairing, setPairing] = useState(false);
  const qc = useQueryClient();

  const body = (
    <>
      <div className="flex min-w-0 items-start gap-3">
        <MediaIcon className="mt-0.5 size-4 shrink-0 text-muted-foreground" aria-label={item.media_type === "tv" ? "TV" : "Movie"} />
        <div className="min-w-0">
          <div className="font-medium [overflow-wrap:anywhere] xl:line-clamp-2" title={title}>
            {title}
          </div>
          <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
            {quality && (
              <Badge variant="outline" className="px-1.5 py-0 text-[10px] font-medium">
                {quality}
              </Badge>
            )}
            {item.grab?.indexer_flags.includes("freeleech") && (
              <Badge variant="success" className="px-1.5 py-0 text-[10px]">
                Freeleech
              </Badge>
            )}
            {item.grab?.indexer && <span>{item.grab.indexer}</span>}
            {item.category && <span className="tabular-nums">{item.category}</span>}
            {item.status === "queued" && item.queue_position && <span>#{item.queue_position} in queue</span>}
            {tracked && <Badge variant={tracked.variant} className="px-1.5 py-0 text-[10px]">{tracked.state === "imported" && <CircleCheck className="size-2.5" />}{tracked.label}</Badge>}
          </div>
          {item.tracked?.movie_id && item.tracked.movie_title && (
            <Link to={`/movies/${item.tracked.movie_id}`} className="mt-1 inline-block text-xs font-medium text-primary hover:underline">
              {item.tracked.movie_title}
            </Link>
          )}
          {item.tracked?.series_id && item.tracked.series_title && (
            <Link to={`/tv/${item.tracked.series_id}`} className="mt-1 inline-block text-xs font-medium text-primary hover:underline">
              {item.tracked.series_title}
              {item.tracked.episodes?.length ? ` · ${episodeLabel(item.tracked.episodes)}` : ""}
            </Link>
          )}
          {item.tracked && item.tracked.status !== "ok" && item.tracked.status_messages.length > 0 && (
            <div className={cn("mt-1.5 flex items-start gap-1.5 text-xs", item.tracked.status === "error" ? "text-destructive" : "text-warning")}>
              <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
              <div className="min-w-0">
                {item.tracked.status_messages.flatMap((m) => m.messages.map((text, i) => (
                  <p key={`${m.title}-${i}`} className="[overflow-wrap:anywhere]">
                    {item.tracked!.status_messages.length > 1 && <span className="font-medium">{m.title}: </span>}
                    {text}
                  </p>
                )))}
              </div>
            </div>
          )}
          {blocked && !selection.active && (
            <Button variant="outline" size="sm" className="mt-2" onClick={() => setPairing(true)}>
              <FolderInput /> Pair files
            </Button>
          )}
          {item.flag && (
            <p className="mt-1.5 flex items-start gap-1.5 text-xs font-medium text-warning">
              {item.flag.kind === "slow" ? <Snail className="mt-0.5 size-3.5 shrink-0" /> : item.flag.kind === "noseeds" ? <UserX className="mt-0.5 size-3.5 shrink-0" /> : <Hourglass className="mt-0.5 size-3.5 shrink-0" />}
              {FLAG_LABEL[item.flag.kind]}: {item.flag.reason}
            </p>
          )}
          {item.message && (
            <p className={cn("mt-1.5 flex items-start gap-1.5 text-xs", item.status === "warning" ? "text-warning" : "text-muted-foreground")}>
              <TriangleAlert className="mt-0.5 size-3.5 shrink-0" />
              {item.message}
            </p>
          )}
        </div>
      </div>

      <div className="flex flex-col gap-1.5">
        <div className="flex items-baseline justify-between gap-2 text-xs">
          <span className={cn("font-medium", STATUS[item.status].text)}>{statusLabel(item)}</span>
          <span className="text-muted-foreground tabular-nums">{(item.progress * 100).toFixed(item.progress < 1 ? 1 : 0)}%</span>
        </div>
        <ProgressBar item={item} label={title} />
      </div>

      {/* below xl these collapse into one line of facts */}
      <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-xs text-muted-foreground tabular-nums xl:contents xl:text-sm">
        <span title="Downloaded / size">
          {item.remaining_size > 0 ? `${formatBytes(done)} / ` : ""}
          {formatBytes(item.size)}
        </span>
        <span className="flex flex-col leading-tight">
          <span className={cn(item.download_speed > 0 && "text-foreground")}>
            <ArrowDown className="mr-0.5 inline size-3" aria-label="Download speed" />
            {formatSpeed(item.download_speed)}
          </span>
          <span>
            <ArrowUp className="mr-0.5 inline size-3" aria-label="Upload speed" />
            {formatSpeed(item.upload_speed)}
          </span>
        </span>
        <span title="Time left">{item.status === "completed" ? "Done" : formatEta(item.remaining_time)}</span>
        <Tooltip content={`Ratio ${item.ratio?.toFixed(3) ?? "0"} · ${item.seeds ?? 0} seeds · ${item.leechers ?? 0} peers`}>
          <span className="cursor-default">{(item.ratio ?? 0).toFixed(2)}</span>
        </Tooltip>
      </div>

      {selection.active ? <span /> : <div className="flex items-center gap-1 xl:justify-end">
        <Tooltip content={paused ? "Resume" : "Pause"}>
          <Button
            variant="ghost"
            size="icon-sm"
            disabled={action.isPending || item.status === "completed"}
            onClick={() => action.mutate({ ids: [item.download_id], action: paused ? "resume" : "pause" })}
            aria-label={paused ? `Resume ${title}` : `Pause ${title}`}
          >
            {action.isPending ? <Loader2 className="animate-spin" /> : paused ? <Play /> : <Pause />}
          </Button>
        </Tooltip>
        {item.status !== "completed" && (
          <Tooltip content="Move to the top of the queue">
            <Button variant="ghost" size="icon-sm" disabled={action.isPending} onClick={() => action.mutate({ ids: [item.download_id], action: "top" })} aria-label={`Move ${title} to the top`}>
              <ArrowUpToLine />
            </Button>
          </Tooltip>
        )}
        {canImport && (
          <Tooltip content="Pair files">
            <Button variant="ghost" size="icon-sm" onClick={() => setPairing(true)} aria-label={`Pair files of ${title}`}>
              <FolderInput />
            </Button>
          </Tooltip>
        )}
        <Tooltip content="Remove">
          <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={onRemove} aria-label={`Remove ${title}`}>
            <Trash2 />
          </Button>
        </Tooltip>
      </div>}
    </>
  );
  const row = cn("flex flex-col gap-3 border-b px-4 py-4 transition-colors hover:bg-accent/60 last:border-b-0 sm:px-5", ROW);
  const pair = canImport && (
    <PairFilesDialog
      open={pairing}
      onClose={() => setPairing(false)}
      mediaType={item.media_type === "tv" ? "tv" : "movie"}
      name={title}
      downloadId={item.download_id}
      pairedId={item.tracked?.movie_id ?? item.tracked?.series_id ?? null}
      defaultMode="auto"
      onImported={() => {
        setPairing(false);
        qc.invalidateQueries({ queryKey: ["queue"] });
      }}
    />
  );
  return selection.active ? (
    <SelectRow selection={selection} id={item.download_id} label={title} className={row} interactive>
      {body}
    </SelectRow>
  ) : (
    <>
      <div className={row}>{body}</div>
      {pair}
    </>
  );
}

export function QueuePage() {
  const qc = useQueryClient();
  const { data, isLoading } = useQueue();
  const [removing, setRemoving] = useState<QueueItem | null>(null);
  const bulk = useQueueAction();
  const refresh = useMutation({
    mutationFn: () => api<QueueSnapshot>("/queue/refresh", { method: "POST" }),
    onSuccess: (snapshot) => qc.setQueryData(["queue"], snapshot),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const items = useMemo(() => data?.items ?? [], [data]);
  // in queue order, so "move to top" keeps the order they're listed in
  const selection = useSelection(useMemo(() => items.map((i) => i.download_id), [items]));
  const picked = selection.ids;
  const active = items.filter((i) => i.status !== "completed");
  // while the queue is open Mastarr asks the download client at its downloading pace (Settings > Schedules)
  const { data: schedules } = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleItem[]>("/schedules") });
  const pace = schedules?.find((s) => s.key === "queue_active")?.seconds;
  const description = data?.configured
    ? [items.length > 0 ? `${active.length} active` : null, pace ? `Refreshes ${formatInterval(pace).toLowerCase()}` : null].filter(Boolean).join(" · ") || undefined
    : undefined;
  const runBulk = (action: "pause" | "resume" | "top") => bulk.mutate({ ids: picked, action });

  return (
    <>
      <PageHeader
        title="Queue"
        description={description}
        actions={
          data?.configured ? (
            <>
              {items.length > 0 && <SelectModeButton selection={selection} />}
              {data.client_type === "QBittorrent" && <QueueToolsMenu />}
              <Button variant="outline" onClick={() => refresh.mutate()} disabled={refresh.isPending}>
                {refresh.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
                Refresh
              </Button>
            </>
          ) : null
        }
      />
      {isLoading ? (
        <Card>
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex flex-col gap-2 border-b px-5 py-4 last:border-0">
              <Skeleton className="h-4 w-2/3" />
              <Skeleton className="h-1.5 w-full" />
            </div>
          ))}
        </Card>
      ) : !data?.configured ? (
        <EmptyState
          icon={Download}
          title="No Download Client"
          action={
            <Button asChild>
              <Link to="/settings/download-client">Set up a download client</Link>
            </Button>
          }
        />
      ) : (
        <div className="flex flex-col gap-4">
          {!data.error && <ClientPanel />}
          {data.error && (
            <div className="flex items-start gap-3 rounded-xl border border-destructive/40 bg-destructive/10 px-4 py-3 text-sm text-destructive" role="alert">
              <CircleAlert className="mt-0.5 size-4 shrink-0" />
              <div>
                <p className="font-medium">Can't reach {data.client_name}</p>
                <p className="mt-0.5 opacity-90">
                  {data.error}
                  {data.blocked_until ? ` Mastarr tries again ${relativeTime(data.blocked_until)}.` : ""}
                </p>
              </div>
            </div>
          )}
          {items.length === 0 ? (
            <EmptyState icon={Download} title="Nothing in the Queue" />
          ) : (
            <Card className={cn("overflow-hidden", selection.active ? SELECT_LIST : LIST)}>
              <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", ROW)}>
                {selection.active && <SelectAllBox selection={selection} total={items.length} />}
                <span>Title</span>
                <span>Progress</span>
                <span>Size</span>
                <span>Speed</span>
                <span>Time left</span>
                <span>Ratio</span>
                <span className="sr-only">Actions</span>
              </div>
              {items.map((item) => (
                <QueueRow key={item.download_id} item={item} onRemove={() => setRemoving(item)} selection={selection} />
              ))}
            </Card>
          )}
          {data.client_type === "QBittorrent" && !data.error && <OutsideDownloads />}
        </div>
      )}
      <div className="mt-4">
        <ScheduledMoves />
      </div>
      <SelectionBar selection={selection} total={items.length}>
        <BarAction icon={ArrowUpToLine} label="Move to top" disabled={bulk.isPending || picked.length === 0} onClick={() => runBulk("top")} />
        <BarAction icon={Pause} label="Pause" disabled={bulk.isPending || picked.length === 0} onClick={() => runBulk("pause")} />
        <BarAction icon={Play} label="Resume" disabled={bulk.isPending || picked.length === 0} onClick={() => runBulk("resume")} />
      </SelectionBar>
      <RemoveDialog item={removing} client={data?.client_name ?? "the download client"} onClose={() => setRemoving(null)} />
    </>
  );
}
