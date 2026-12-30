import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Ban, Trash2 } from "lucide-react";
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader, Pager } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { BarAction, SelectAllBox, SelectionBar, SelectModeButton, SelectRow, useSelection } from "@/components/library/Selection";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import type { BlocklistItem, Paged } from "@/lib/types";
import { cn, formatBytes, formatDateTime, relativeTime } from "@/lib/utils";

const PAGE_SIZE = 50;
// The list sets the columns and every row shares them (subgrid): Quality and the date grow to their longest entry
// instead of wrapping
const LIST = "lg:grid lg:grid-cols-[minmax(0,1.6fr)_minmax(0,1fr)_minmax(110px,max-content)_minmax(0,1fr)_minmax(110px,max-content)_40px] lg:gap-x-4";
// the check's column holds the row's 20px padding (subgrid) and the 16px check
const SELECT_LIST = "lg:grid lg:grid-cols-[36px_minmax(0,1.6fr)_minmax(0,1fr)_minmax(110px,max-content)_minmax(0,1fr)_minmax(110px,max-content)_40px] lg:gap-x-4";
const ROW = "lg:col-span-full lg:grid lg:grid-cols-subgrid lg:items-center lg:gap-x-4"; // the list's gap, not the row's own

/** Radarr's Activity > Blocklist: releases that failed, so they aren't grabbed again. */
export function BlocklistPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const page = Math.max(1, Number(params.get("page") ?? 1) || 1);
  const [confirm, setConfirm] = useState<"selected" | "all" | null>(null);
  const { data, isLoading, isPlaceholderData } = useQuery({
    queryKey: ["blocklist", page],
    queryFn: () => api<Paged<BlocklistItem>>(`/blocklist?page=${page}&page_size=${PAGE_SIZE}`),
    placeholderData: keepPreviousData,
  });
  const records = useMemo(() => data?.records ?? [], [data]);
  const selection = useSelection(useMemo(() => records.map((r) => r.id), [records]));
  const chosen = selection.ids;
  const done = (message: string) => {
    if (confirm === "selected") selection.setAll(false);
    setConfirm(null);
    qc.invalidateQueries({ queryKey: ["blocklist"] });
    toast.success(message);
  };
  const removeOne = useMutation({
    mutationFn: (id: number) => api(`/blocklist/${id}`, { method: "DELETE" }),
    onSuccess: () => done("Removed from the blocklist"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const removeSelected = useMutation({
    mutationFn: () => api("/blocklist/bulk/delete", { method: "DELETE", body: { ids: chosen } }),
    onSuccess: () => done(`${chosen.length} removed from the blocklist`),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const clear = useMutation({
    mutationFn: () => api("/blocklist/clear", { method: "POST" }),
    onSuccess: () => done("Blocklist cleared"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const pages = data ? Math.max(1, Math.ceil(data.total / PAGE_SIZE)) : 1;
  const go = (next: number) => {
    const p = new URLSearchParams(params);
    if (next <= 1) p.delete("page");
    else p.set("page", String(next));
    setParams(p);
  };

  return (
    <>
      <PageHeader
        title="Blocklist"
        description={data ? `${data.total.toLocaleString()} release${data.total === 1 ? "" : "s"}` : undefined}
        actions={
          <>
            {records.length > 0 && <SelectModeButton selection={selection} />}
            <Button variant="outline" className="text-destructive" disabled={!data?.total} onClick={() => setConfirm("all")}>
              <Trash2 /> Clear
            </Button>
          </>
        }
      />
      {isLoading ? (
        <Card>
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex items-center gap-4 border-b px-5 py-4 last:border-0">
              <Skeleton className="h-4 flex-1" />
              <Skeleton className="h-4 w-24" />
            </div>
          ))}
        </Card>
      ) : records.length === 0 ? (
        <EmptyState icon={Ban} title="Blocklist Is Empty" />
      ) : (
        <>
          <Card className={cn("overflow-hidden transition-opacity", selection.active ? SELECT_LIST : LIST, isPlaceholderData && "opacity-70")}>
            <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", ROW)}>
              {selection.active && <SelectAllBox selection={selection} total={records.length} />}
              <span>Release</span>
              <span>Movie</span>
              <span>Quality</span>
              <span>Reason</span>
              <span>Date</span>
              <span />
            </div>
            {records.map((r) => {
              const row = "flex items-start gap-3 border-b px-4 py-3 text-sm transition-colors hover:bg-accent/60 last:border-b-0 sm:px-5";
              const cells = (
                <div className="flex min-w-0 flex-1 flex-col gap-1 lg:contents">
                  <div className="min-w-0">
                    <div className="font-medium [overflow-wrap:anywhere]">{r.source_title}</div>
                    <div className="text-xs text-muted-foreground">{[r.indexer, r.size ? formatBytes(r.size) : null].filter(Boolean).join(" · ")}</div>
                  </div>
                  <div className="min-w-0 text-xs lg:text-sm">
                    {r.movie_id && r.movie_title ? (
                      selection.active ? r.movie_title : (
                        <Link to={`/movies/${r.movie_id}`} className="text-primary hover:underline">
                          {r.movie_title}
                        </Link>
                      )
                    ) : r.series_id && r.series_title ? (
                      selection.active ? r.series_title : (
                        <Link to={`/tv/${r.series_id}`} className="text-primary hover:underline">
                          {r.series_title}
                        </Link>
                      )
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </div>
                  <div>
                    {r.quality && (
                      <Badge variant="outline" className="font-medium">
                        {r.quality.quality.name}
                      </Badge>
                    )}
                  </div>
                  <div className="min-w-0 text-xs text-muted-foreground lg:text-sm">{r.message ?? "—"}</div>
                  <Tooltip content={formatDateTime(r.date)}>
                    <span className="w-fit cursor-default text-xs text-muted-foreground lg:text-sm">{relativeTime(r.date)}</span>
                  </Tooltip>
                </div>
              );
              return selection.active ? (
                <SelectRow key={r.id} selection={selection} id={r.id} label={r.source_title} className={cn(row, ROW)}>
                  {cells}
                  <span />
                </SelectRow>
              ) : (
                <div key={r.id} className={cn(row, ROW)}>
                  {cells}
                  <Tooltip content="Remove from blocklist">
                    <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => removeOne.mutate(r.id)} aria-label={`Remove ${r.source_title} from the blocklist`}>
                      <Trash2 />
                    </Button>
                  </Tooltip>
                </div>
              );
            })}
          </Card>
          <Pager page={page} pages={pages} onPage={go} />
        </>
      )}
      <SelectionBar selection={selection} total={records.length}>
        <BarAction icon={Trash2} label="Remove" destructive disabled={chosen.length === 0} onClick={() => setConfirm("selected")} />
      </SelectionBar>
      <ConfirmDialog
        open={confirm !== null}
        onOpenChange={(o) => !o && setConfirm(null)}
        title={confirm === "all" ? "Clear the Whole Blocklist?" : `Remove ${chosen.length} Release${chosen.length === 1 ? "" : "s"} from the Blocklist?`}
        description="Removed releases can be grabbed again by automatic searches and RSS sync."
        confirmLabel={confirm === "all" ? "Clear blocklist" : "Remove"}
        pending={clear.isPending || removeSelected.isPending}
        onConfirm={() => (confirm === "all" ? clear.mutate() : removeSelected.mutate())}
      />
    </>
  );
}
