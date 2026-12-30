import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CircleAlert, Inbox, RotateCcw, Trash2, X } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader, Pager } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { hasPermission, Permission } from "@/lib/permissions";
import { REQUEST_STATUS, SOURCE_LABEL } from "@/lib/requests";
import type { Paged, RequestDownload, RequestRecord, User } from "@/lib/types";
import { cn, formatDateTime, formatEta, relativeTime } from "@/lib/utils";

const PAGE_SIZE = 20;

const FILTERS = [
  { value: "all", label: "All requests" },
  { value: "pending", label: "Pending approval" },
  { value: "approved", label: "Approved" },
  { value: "processing", label: "Waiting" },
  { value: "queued", label: "Queued" },
  { value: "download_failed", label: "Download failed" },
  { value: "not_found", label: "Not found" },
  { value: "partially_available", label: "Partially downloaded" },
  { value: "available", label: "Downloaded" },
  { value: "declined", label: "Declined" },
  { value: "failed", label: "Failed" },
];
const MEDIA = [
  { value: "all", label: "Movies and TV" },
  { value: "movie", label: "Movies" },
  { value: "tv", label: "TV" },
];
const SOURCES = [
  { value: "all", label: "Any source" },
  { value: "manual", label: "Manual" },
  { value: "watchlist", label: "Plex Watchlist" },
  { value: "rss", label: "Watchlist feed" },
  { value: "list", label: "Trakt or Letterboxd list" },
];

function Avatar({ src, name }: { src: string | null | undefined; name: string }) {
  return src ? (
    <img src={src} alt="" className="size-6 rounded-full" />
  ) : (
    <span className="flex size-6 items-center justify-center rounded-full bg-muted text-[10px] font-medium text-muted-foreground">{name.slice(0, 1).toUpperCase()}</span>
  );
}

const DOWNLOAD_LABEL: Record<RequestDownload["state"], string> = {
  downloading: "Downloading",
  queued: "Queued",
  paused: "Paused",
  importing: "Importing",
  waiting: "Waiting for a release",
};

/** A processing request's download: its progress bar, or that nothing has been found yet. */
function DownloadLine({ download }: { download: RequestDownload }) {
  const pct = download.progress != null ? Math.floor(download.progress * 100) : null;
  const moving = download.state !== "waiting";
  const detail = [
    DOWNLOAD_LABEL[download.state],
    moving && pct != null && download.state !== "importing" ? `${pct}%` : null,
    download.state === "downloading" && download.remaining_time ? formatEta(download.remaining_time) : null,
    download.items > 1 ? `${download.items} downloads` : null,
  ].filter(Boolean);
  return (
    <div className="flex max-w-sm flex-col gap-1">
      <span className={cn("text-xs tabular-nums", moving ? "text-primary" : "text-muted-foreground")}>{detail.join(" · ")}</span>
      {moving && pct != null && (
        <div className="h-1 w-full overflow-hidden rounded-full bg-muted">
          <div className={cn("h-full rounded-full", download.state === "downloading" ? "bg-action" : "bg-muted-foreground/50")} style={{ width: `${Math.max(2, pct)}%` }} />
        </div>
      )}
    </div>
  );
}

function RequestRow({ request, manager, onConfirm }: { request: RequestRecord; manager: boolean; onConfirm: (action: "decline" | "delete", request: RequestRecord) => void }) {
  const qc = useQueryClient();
  const user = useCurrentUser();
  const base = REQUEST_STATUS[request.display_status];
  // on its way: what the client is doing with it (Downloading, Importing, Paused), else Queued
  const status = request.display_status === "queued" && request.download && request.download.state !== "queued" ? { ...base, label: DOWNLOAD_LABEL[request.download.state] } : base;
  const act = useMutation({
    mutationFn: (action: "approve" | "retry") => api<RequestRecord>(`/request/${request.id}/${action}`, { body: {} }),
    onSuccess: (_, action) => {
      qc.invalidateQueries({ queryKey: ["requests"] });
      toast.success(action === "approve" ? `Approved ${request.title}` : `Sent ${request.title} to the library again`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const own = request.requested_by?.id === user.id;
  return (
    <div className="flex gap-3 border-b px-3 py-3 last:border-b-0 sm:px-4">
      <Link to={`/title/${request.media_type}/${request.tmdb_id}`} className="shrink-0">
        <Poster path={request.poster_path} title={request.title ?? ""} mediaType={request.media_type} size="w185" className="w-14 sm:w-16" />
      </Link>
      <div className="flex min-w-0 flex-1 flex-col gap-1.5">
        <div className="flex flex-wrap items-baseline gap-x-2">
          <Link to={`/title/${request.media_type}/${request.tmdb_id}`} className="truncate font-medium hover:text-primary">
            {request.title ?? `TMDB ${request.tmdb_id}`}
          </Link>
          {request.year ? <span className="text-sm text-muted-foreground">{request.year}</span> : null}
        </div>
        <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
          <Badge variant={status.badge}>{status.label}</Badge>
          <Badge variant="outline" className="px-1.5 py-0 text-[10px]">
            {request.media_type === "movie" ? "Movie" : "Series"}
          </Badge>
          <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">
            {SOURCE_LABEL[request.source]}
          </Badge>
          {request.seasons.length > 0 && <span>Season{request.seasons.length > 1 ? "s" : ""} {request.seasons.map((s) => s.season_number).join(", ")}</span>}
        </div>
        <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
          <Avatar src={request.requested_by?.avatar} name={request.requested_by?.name ?? "?"} />
          <span>{request.requested_by?.name ?? "Unknown"}</span>
          <Tooltip content={formatDateTime(request.created_at)}>
            <span className="cursor-default">· {relativeTime(request.created_at)}</span>
          </Tooltip>
          {request.modified_by && request.status !== "pending" && <span>· {request.status === "declined" ? "declined" : "approved"} by {request.modified_by.name}</span>}
        </div>
        {request.download && request.download.state !== "waiting" && <DownloadLine download={request.download} />}
        {request.failure && (
          <p className="flex items-start gap-1.5 text-xs text-destructive">
            <CircleAlert className="mt-0.5 size-3.5 shrink-0" />
            {request.failure}
          </p>
        )}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1.5 sm:flex-row sm:items-start">
        {manager && request.status === "pending" && (
          <>
            <Button size="sm" onClick={() => act.mutate("approve")} disabled={act.isPending}>
              <Check /> Approve
            </Button>
            <Button size="sm" variant="outline" onClick={() => onConfirm("decline", request)}>
              <X /> Decline
            </Button>
          </>
        )}
        {manager && request.status === "failed" && (
          <Button size="sm" variant="outline" onClick={() => act.mutate("retry")} disabled={act.isPending}>
            <RotateCcw /> Retry
          </Button>
        )}
        {(manager || (own && request.status === "pending")) && (
          <Tooltip content={own && !manager ? "Cancel request" : "Delete request"}>
            <Button size="icon-sm" variant="ghost" className="text-muted-foreground hover:text-destructive" onClick={() => onConfirm("delete", request)} aria-label="Delete request">
              <Trash2 />
            </Button>
          </Tooltip>
        )}
      </div>
    </div>
  );
}

/** A page of requests with their actions (approve, decline, retry, delete): the Requests page's, and Viewers > Users'
 * history for one person's (`requestedBy`, a Mastarr user id). */
export function RequestList({
  filter = "all",
  media = "all",
  source = "all",
  requestedBy = "",
  page,
  onPage,
}: {
  filter?: string;
  media?: string;
  source?: string;
  requestedBy?: string;
  page: number;
  onPage: (page: number) => void;
}) {
  const qc = useQueryClient();
  const user = useCurrentUser();
  const manager = hasPermission(Permission.MANAGE_REQUESTS, user.permissions);
  const [confirm, setConfirm] = useState<{ action: "decline" | "delete"; request: RequestRecord } | null>(null);
  const query = new URLSearchParams({ filter, media_type: media, source, page: String(page), page_size: String(PAGE_SIZE) });
  if (requestedBy) query.set("requested_by", requestedBy);
  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ["requests", "list", query.toString()],
    queryFn: () => api<Paged<RequestRecord>>(`/request?${query}`),
    placeholderData: keepPreviousData,
    // progress moves while something is on its way
    refetchInterval: (q) => (q.state.data?.records.some((r) => r.download && r.download.state !== "waiting") ? 10_000 : false),
  });
  const remove = useMutation({
    mutationFn: ({ action, request }: { action: "decline" | "delete"; request: RequestRecord }) =>
      action === "decline" ? api(`/request/${request.id}/decline`, { method: "POST" }) : api(`/request/${request.id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(null);
      qc.invalidateQueries({ queryKey: ["requests"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  return (
    <>
      {isLoading ? (
        <Card>
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex gap-3 border-b px-4 py-3 last:border-0">
              <Skeleton className="aspect-[2/3] w-14 rounded" />
              <div className="flex flex-1 flex-col gap-2">
                <Skeleton className="h-4 w-1/3" />
                <Skeleton className="h-3 w-1/2" />
              </div>
            </div>
          ))}
        </Card>
      ) : !data || data.records.length === 0 ? (
        <EmptyState icon={Inbox} title={filter === "all" ? "No Requests Yet" : "No Requests Match"} />
      ) : (
        <>
          <Card className={cn("overflow-hidden transition-opacity", isPlaceholderData && "opacity-70")}>
            {data.records.map((r) => (
              <RequestRow key={r.id} request={r} manager={manager} onConfirm={(action, request) => setConfirm({ action, request })} />
            ))}
          </Card>
          <Pager page={page} pages={pages} onPage={onPage} />
        </>
      )}
      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(o) => !o && setConfirm(null)}
        title={confirm?.action === "decline" ? `Decline the Request for ${confirm.request.title}?` : `Delete the Request for ${confirm?.request.title}?`}
        description={confirm?.action === "decline" ? "The requester is told it was declined." : "The request is removed. Anything already in the library stays."}
        confirmLabel={confirm?.action === "decline" ? "Decline" : "Delete"}
        pending={remove.isPending}
        onConfirm={() => confirm && remove.mutate(confirm)}
      />
    </>
  );
}

export function RequestsPage() {
  const [params, setParams] = useSearchParams();
  const filter = params.get("filter") ?? "all";
  const media = params.get("media") ?? "all";
  const source = params.get("source") ?? "all";
  const requestedBy = params.get("user") ?? "";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const set = (key: string, value: string) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (!value || value === "all") next.delete(key);
        else next.set(key, value);
        if (key !== "page") next.delete("page");
        return next;
      },
      { replace: true },
    );
  const { data: users } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users"), staleTime: 60_000 });

  return (
    <>
      <PageHeader title="Requests" />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <Select aria-label="Status" value={filter} onValueChange={(v) => set("filter", v)} options={FILTERS} className="h-9" />
        <Select aria-label="Media type" value={media} onValueChange={(v) => set("media", v)} options={MEDIA} className="h-9" />
        <Select aria-label="Source" value={source} onValueChange={(v) => set("source", v)} options={SOURCES} className="h-9" />
        {users && (
          <Select
            aria-label="Requested by"
            value={requestedBy || "all"}
            onValueChange={(v) => set("user", v)}
            options={[{ value: "all", label: "Everyone" }, ...users.map((u) => ({ value: String(u.id), label: u.display_name || u.plex_username || u.username || `User ${u.id}` }))]}
            className="h-9"
          />
        )}
      </div>
      <RequestList filter={filter} media={media} source={source} requestedBy={requestedBy} page={page} onPage={(next) => set("page", String(next))} />
    </>
  );
}
