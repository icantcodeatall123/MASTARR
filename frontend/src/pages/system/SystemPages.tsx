import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, Info, Loader2, RefreshCw, ScrollText, XCircle } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { useHealth } from "@/components/layout/Sidebar";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardHeader, CardTitle, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import type { HealthItem, LogEntry, SystemStatus } from "@/lib/types";
import { cn, formatDateTime, relativeTime } from "@/lib/utils";

const HEALTH_STYLE: Record<HealthItem["type"], { icon: typeof Info; className: string }> = {
  ok: { icon: CheckCircle2, className: "text-success" },
  notice: { icon: Info, className: "text-info" },
  warning: { icon: AlertTriangle, className: "text-warning" },
  error: { icon: XCircle, className: "text-destructive" },
};

function HealthCard() {
  const qc = useQueryClient();
  const { data, isLoading } = useHealth(true);
  const eggs = useExtras()?.easter_eggs ?? false;
  const recheck = useMutation({
    mutationFn: () => api<HealthItem[]>("/system/health/check", { method: "POST" }),
    onSuccess: (r) => qc.setQueryData(["system", "health"], r),
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader className="flex-row items-center justify-between">
        <CardTitle>Health</CardTitle>
        <Button variant="ghost" size="sm" onClick={() => recheck.mutate()} disabled={recheck.isPending}>
          {recheck.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          Check now
        </Button>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <Skeleton className="h-12 w-full" />
        ) : !data || data.length === 0 ? (
          <div className="flex items-center gap-3 rounded-lg bg-success/10 px-4 py-3 text-sm font-medium text-success">
            <CheckCircle2 className="size-5" /> {eggs ? "All systems nominal." : "Everything looks healthy."}
          </div>
        ) : (
          <ul className="flex flex-col gap-2">
            {data.map((h, i) => {
              const style = HEALTH_STYLE[h.type];
              return (
                <li key={`${h.source}-${i}`} className="flex items-start gap-3 rounded-lg border px-4 py-3">
                  <style.icon className={cn("mt-0.5 size-4 shrink-0", style.className)} />
                  <div className="min-w-0 flex-1 text-sm">
                    {h.message}
                    <div className="mt-0.5 text-xs text-muted-foreground">{h.source}</div>
                  </div>
                  {h.link && (
                    <Button variant="outline" size="sm" asChild>
                      <Link to={h.link}>Fix</Link>
                    </Button>
                  )}
                </li>
              );
            })}
          </ul>
        )}
      </CardContent>
    </Card>
  );
}

export function SystemStatusPage() {
  const { data } = useQuery({ queryKey: ["system", "status"], queryFn: () => api<SystemStatus>("/system/status") });
  const rows: [string, string | undefined][] = data
    ? [
        ["Version", data.version],
        ["Python", data.python_version],
        ["OS", `${data.os}${data.is_docker ? " (Docker)" : data.is_desktop ? " (Windows app)" : ""}`],
        ["Started", `${formatDateTime(data.started_at)} (${relativeTime(data.started_at)})`],
        ["Config folder", data.config_dir],
        ["Database", data.database],
        ["Realtime clients", String(data.realtime_clients)],
      ]
    : [];
  return (
    <>
      <PageHeader title="Status" />
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
        <HealthCard />
        <Card>
          <CardHeader>
            <CardTitle>About</CardTitle>
          </CardHeader>
          <CardContent>
            {data ? (
              <dl className="grid grid-cols-[120px_minmax(0,1fr)] gap-x-4 gap-y-2.5 text-sm">
                {rows.map(([k, v]) => (
                  <div key={k} className="contents">
                    <dt className="text-muted-foreground">{k}</dt>
                    <dd className="min-w-0 font-medium break-all">{v}</dd>
                  </div>
                ))}
              </dl>
            ) : (
              <Skeleton className="h-40 w-full" />
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}

const LEVEL_VARIANT: Record<string, "secondary" | "info" | "warning" | "destructive"> = {
  trace: "secondary",
  debug: "secondary",
  info: "info",
  warning: "warning",
  error: "destructive",
  critical: "destructive",
};

export function LogsPage() {
  const [level, setLevel] = useState("info");
  const [search, setSearch] = useState("");
  const deferredSearch = useDeferredValue(search);
  const { data, isLoading, refetch, isFetching } = useQuery({
    queryKey: ["system", "logs", level, deferredSearch],
    queryFn: () => api<LogEntry[]>(`/system/logs?level=${level}&limit=1000${deferredSearch ? `&search=${encodeURIComponent(deferredSearch)}` : ""}`),
  });

  return (
    <>
      <PageHeader
        title="Logs"
       
        actions={
          <Button variant="outline" onClick={() => refetch()} disabled={isFetching}>
            {isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Refresh
          </Button>
        }
      />
      <div className="mb-4 flex flex-wrap gap-2">
        <Select
          aria-label="Minimum level"
          value={level}
          onValueChange={setLevel}
          options={["trace", "debug", "info", "warning", "error"].map((l) => ({ value: l, label: l[0].toUpperCase() + l.slice(1) }))}
        />
        <Input className="max-w-xs" placeholder="Filter messages…" value={search} onChange={(e) => setSearch(e.target.value)} aria-label="Filter messages" />
      </div>
      <Card className="overflow-hidden">
        {isLoading ? (
          <div className="flex flex-col gap-2 p-5">
            {[0, 1, 2, 3].map((i) => (
              <Skeleton key={i} className="h-5 w-full" />
            ))}
          </div>
        ) : !data || data.length === 0 ? (
          <EmptyState icon={ScrollText} title="No Log Entries at This Level" className="m-5" />
        ) : (
          <ul className="max-h-[70vh] divide-y overflow-y-auto tabular-nums text-[12.5px]">
            {data.map((e, i) => (
              <li key={i} className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 px-4 py-2 sm:grid-cols-[150px_74px_minmax(0,1fr)]">
                <span className="text-muted-foreground" title={e.time}>
                  {new Date(e.time).toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" })}
                </span>
                <span>
                  <Badge variant={LEVEL_VARIANT[e.level] ?? "secondary"} className="font-sans uppercase">
                    {e.level}
                  </Badge>
                </span>
                <span className="col-span-2 min-w-0 break-words whitespace-pre-wrap sm:col-span-1">
                  <span className="text-muted-foreground">{e.logger}: </span>
                  {e.message}
                </span>
              </li>
            ))}
          </ul>
        )}
      </Card>
    </>
  );
}
