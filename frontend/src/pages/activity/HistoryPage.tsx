import { keepPreviousData, useQuery } from "@tanstack/react-query";
import {
  ArrowRight,
  Cable,
  CircleCheck,
  CircleX,
  Download,
  EyeOff,
  FolderInput,
  FilePen,
  History,
  Inbox,
  Trash2,
  type LucideIcon,
} from "lucide-react";
import { Link, useSearchParams } from "react-router";
import { EmptyState, PageHeader, Pager } from "@/components/layout/shared";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api } from "@/lib/api";
import type { HistoryEventType, HistoryPage as HistoryPageData, HistoryRecord } from "@/lib/types";
import { cn, formatBytes, formatDateTime, relativeTime } from "@/lib/utils";

const PAGE_SIZE = 50;

const EVENTS: Record<HistoryEventType, { label: string; icon: LucideIcon; className: string }> = {
  grabbed: { label: "Grabbed", icon: Download, className: "text-info" },
  imported: { label: "Imported", icon: CircleCheck, className: "text-success" },
  failed: { label: "Failed", icon: CircleX, className: "text-destructive" },
  deleted: { label: "Deleted", icon: Trash2, className: "text-muted-foreground" },
  folder_imported: { label: "Folder imported", icon: FolderInput, className: "text-success" },
  renamed: { label: "Renamed", icon: FilePen, className: "text-muted-foreground" },
  ignored: { label: "Ignored", icon: EyeOff, className: "text-muted-foreground" },
  port_changed: { label: "Port changed", icon: Cable, className: "text-primary" },
  request_created: { label: "Requested", icon: Inbox, className: "text-primary" },
};

const FILTERS = [
  { value: "all", label: "All events" },
  ...(["grabbed", "imported", "failed", "renamed", "deleted", "ignored", "port_changed"] as const).map((v) => ({ value: v, label: EVENTS[v].label })),
];

function text(value: unknown): string | null {
  return value == null || value === "" ? null : String(value);
}

function Details({ record }: { record: HistoryRecord }) {
  const d = record.data;
  if (record.event_type === "port_changed") {
    return (
      <span>
        Method {d.method === "config_file" ? "B (config file + restart)" : "A (API)"}
        {text(d.vpn_ip) && <span className="tabular-nums"> · VPN {text(d.vpn_ip)}</span>}
      </span>
    );
  }
  if (record.event_type === "grabbed") {
    const client = text(d.download_client);
    return (
      <span className="inline-flex flex-wrap items-center gap-x-1.5">
        {text(d.indexer)}
        {client && (
          <>
            <ArrowRight className="size-3.5 text-muted-foreground" aria-label="sent to" />
            {client}
          </>
        )}
        {typeof d.size === "number" && d.size > 0 && <span>{formatBytes(d.size)}</span>}
      </span>
    );
  }
  if (record.event_type === "imported" || record.event_type === "renamed") {
    return (
      <span className="inline-flex items-start gap-1.5 [overflow-wrap:anywhere]">
        <ArrowRight className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" aria-hidden />
        {text(d.imported_path) ?? text(d.relative_path) ?? text(d.path) ?? ""}
      </span>
    );
  }
  if (record.event_type === "deleted" && text(d.reason)) {
    const reasons: Record<string, string> = { missingFromDisk: "Missing from disk", manual: "Deleted by you", upgrade: "Replaced by an upgrade", replaced: "Replaced by your pick" };
    return <span>{reasons[String(d.reason)] ?? text(d.reason)}</span>;
  }
  return <span>{text(d.message) ?? ""}</span>;
}

function Title({ record }: { record: HistoryRecord }) {
  if (record.event_type === "port_changed" && typeof record.data.new_port === "number") {
    return (
      <span className="tabular-nums">
        {text(record.data.old_port) ?? "?"} <ArrowRight className="inline size-3.5 align-[-2px]" /> {record.data.new_port}
      </span>
    );
  }
  return <span className="[overflow-wrap:anywhere]">{record.source_title}</span>;
}

// A history list sets the columns (HISTORY_LIST on its card) and every row shares them (HISTORY_ROW, subgrid): the event
// and the time grow to their longest entry instead of wrapping
export const HISTORY_LIST = "lg:grid lg:grid-cols-[minmax(150px,max-content)_minmax(0,1fr)_minmax(0,0.8fr)_minmax(120px,max-content)] lg:gap-x-4";
export const HISTORY_ROW = "lg:col-span-full lg:grid lg:grid-cols-subgrid lg:items-center lg:gap-x-4"; // the list's gap, not the row's own

export function HistoryRow({ record, showMovie = true }: { record: HistoryRecord; showMovie?: boolean }) {
  const event = EVENTS[record.event_type] ?? { label: record.event_type, icon: History, className: "text-muted-foreground" };
  const quality = record.quality?.quality?.name;
  return (
    <div className={cn("flex flex-col gap-1.5 border-b px-4 py-3.5 text-sm transition-colors hover:bg-accent/60 last:border-b-0 sm:px-5", HISTORY_ROW)}>
      <div className={cn("flex items-center gap-2 font-medium", event.className)}>
        <event.icon className="size-4 shrink-0" />
        {event.label}
      </div>
      <div className="min-w-0 font-medium">
        <Title record={record} />
        {quality && (
          <Badge variant="outline" className="ml-2 px-1.5 py-0 text-[10px] font-medium">
            {quality}
          </Badge>
        )}
        {showMovie && record.movie_id && record.movie_title && (
          <Link to={`/movies/${record.movie_id}`} className="mt-0.5 block w-fit text-xs font-normal text-primary hover:underline">
            {record.movie_title}
          </Link>
        )}
        {showMovie && record.series_id && record.series_title ? (
          <Link to={`/tv/${record.series_id}`} className="mt-0.5 block w-fit text-xs font-normal text-primary hover:underline">
            {record.series_title}
            {record.episode_label ? ` · ${record.episode_label}` : ""}
          </Link>
        ) : (
          record.episode_label && <span className="mt-0.5 block text-xs font-normal text-muted-foreground">{record.episode_label}</span>
        )}
      </div>
      <div className="min-w-0 text-xs text-muted-foreground lg:text-sm">
        <Details record={record} />
      </div>
      <Tooltip content={formatDateTime(record.date)}>
        <span className="w-fit cursor-default text-xs text-muted-foreground lg:text-right lg:text-sm">{relativeTime(record.date)}</span>
      </Tooltip>
    </div>
  );
}

export function HistoryPage() {
  const [params, setParams] = useSearchParams();
  const eventType = params.get("event_type") ?? "all";
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ["history", eventType, page],
    queryFn: () =>
      api<HistoryPageData>(`/history?page=${page}&page_size=${PAGE_SIZE}${eventType !== "all" ? `&event_type=${eventType}` : ""}`),
    placeholderData: keepPreviousData,
  });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const go = (next: { event_type?: string; page?: number }) => {
    const p = new URLSearchParams(params);
    if (next.event_type !== undefined) {
      if (next.event_type === "all") p.delete("event_type");
      else p.set("event_type", next.event_type);
      p.delete("page");
    }
    if (next.page !== undefined) {
      if (next.page <= 1) p.delete("page");
      else p.set("page", String(next.page));
    }
    setParams(p);
  };

  return (
    <>
      <PageHeader
        title="History"
        description={data ? `${data.total.toLocaleString()} event${data.total === 1 ? "" : "s"}` : undefined}
        actions={<Select aria-label="Filter events" value={eventType} onValueChange={(v) => go({ event_type: v })} options={FILTERS} />}
      />
      {isLoading ? (
        <Card>
          {[0, 1, 2, 3, 4].map((i) => (
            <div key={i} className="flex items-center gap-4 border-b px-5 py-4 last:border-0">
              <Skeleton className="h-4 w-24" />
              <Skeleton className="h-4 flex-1" />
              <Skeleton className="h-4 w-16" />
            </div>
          ))}
        </Card>
      ) : !data || data.records.length === 0 ? (
        <EmptyState
          icon={History}
          title={eventType === "all" ? "No History Yet" : `No “${FILTERS.find((f) => f.value === eventType)?.label ?? eventType}” Events`}
        />
      ) : (
        <>
          <Card className={cn("overflow-hidden transition-opacity", HISTORY_LIST, isPlaceholderData && "opacity-70")}>
            <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", HISTORY_ROW)}>
              <span>Event</span>
              <span>Title</span>
              <span>Details</span>
              <span className="text-right">When</span>
            </div>
            {data.records.map((r) => (
              <HistoryRow key={r.id} record={r} />
            ))}
          </Card>
          <Pager page={page} pages={pages} onPage={(next) => go({ page: next })} />
        </>
      )}
    </>
  );
}
