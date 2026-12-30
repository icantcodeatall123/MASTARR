import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Film, FolderSync, Loader2, Tv, X } from "lucide-react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/menus";
import { Card } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import type { MediaType } from "@/lib/types";
import { formatDateTime } from "@/lib/utils";

/** A folder move waiting for the late-night slot (GET /moves/scheduled). */
interface ScheduledMove {
  id: number;
  media_type: MediaType;
  title_id: number;
  title: string;
  source: string;
  destination: string;
  run_at: string;
  /** Moves of it that failed already (a file in use). */
  attempts: number;
}

export const MOVES_KEY = ["moves", "scheduled"];

function folder(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}

/** The queue page's folder moves waiting for the late-night slot (Settings > Media Management): each can be called
 * off (the title stays in its folder), or all of them run now. */
export function ScheduledMoves() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: MOVES_KEY, queryFn: () => api<{ moves: ScheduledMove[] }>("/moves/scheduled"), refetchInterval: 60_000 });
  const done = () => void qc.invalidateQueries({ queryKey: MOVES_KEY });
  const cancel = useMutation({ mutationFn: (id: number) => api(`/moves/scheduled/${id}`, { method: "DELETE" }), onSuccess: done, onError: (e) => toast.error(errorMessage(e)) });
  const runAll = useMutation({
    mutationFn: () => api<{ moving: number }>("/moves/scheduled/run", { method: "POST" }),
    onSuccess: (r) => {
      done();
      toast.success(r.moving === 1 ? "Moving 1 folder now" : `Moving ${r.moving} folders now`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const moves = data?.moves ?? [];
  if (moves.length === 0) return null;
  return (
    <section className="flex flex-col gap-2.5">
      <div className="flex items-center gap-2">
        <h2 className="text-lg font-medium">Late-Night Folder Moves</h2>
        <Button variant="ghost" size="sm" className="ml-auto" disabled={runAll.isPending} onClick={() => runAll.mutate()}>
          {runAll.isPending ? <Loader2 className="animate-spin" /> : <FolderSync />} Move them now
        </Button>
      </div>
      <Card className="divide-y overflow-hidden">
        {moves.map((m) => {
          const Icon = m.media_type === "movie" ? Film : Tv;
          return (
            <div key={m.id} className="flex items-center gap-3 px-5 py-3 text-sm">
              <Icon className="size-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1">
                <div className="truncate font-medium">{m.title}</div>
                <div className="mt-0.5 flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground">
                  <span className="truncate" title={m.source}>
                    {folder(m.source)}
                  </span>
                  <ArrowRight className="size-3 shrink-0" />
                  <span className="truncate" title={m.destination}>
                    {folder(m.destination)}
                  </span>
                </div>
              </div>
              <div className="shrink-0 text-right text-xs text-muted-foreground tabular-nums">
                <div>{formatDateTime(m.run_at)}</div>
                {m.attempts > 0 && <div className="text-warning">In use · try {m.attempts + 1} of 3</div>}
              </div>
              <Tooltip content="Call off">
                <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" aria-label={`Call off moving ${m.title}`} onClick={() => cancel.mutate(m.id)}>
                  <X />
                </Button>
              </Tooltip>
            </div>
          );
        })}
      </Card>
    </section>
  );
}
