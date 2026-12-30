import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, RotateCcw, Save } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { Tooltip } from "@/components/ui/menus";
import { api, errorMessage } from "@/lib/api";
import type { MediaType, QualityDefinition } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Radarr's MiB per minute -> GB per hour (decimal, like every size in Mastarr), the unit people actually think in. */
function perHour(mbPerMinute: number | null): string {
  if (mbPerMinute == null) return "No limit";
  const gb = (mbPerMinute * 60 * 1_048_576) / 1e9;
  return `${gb < 10 ? gb.toFixed(1) : Math.round(gb)} GB/h`;
}

type Draft = Pick<QualityDefinition, "id" | "title" | "min_size" | "preferred_size" | "max_size">;

function rowError(d: Draft, max: number): string | null {
  const vals = [d.min_size, d.preferred_size, d.max_size];
  if (vals.some((v) => v != null && (v < 0 || v > max))) return `Sizes must be between 0 and ${max}`;
  const min = d.min_size ?? 0;
  const pref = d.preferred_size ?? (d.max_size ?? max);
  const top = d.max_size ?? max;
  if (min > pref || pref > top || min > top) return "Min ≤ preferred ≤ max";
  if (!d.title.trim()) return "Title is required";
  return null;
}

function SizeInput({ value, onChange, label, invalid }: { value: number | null; onChange: (v: number | null) => void; label: string; invalid: boolean }) {
  return (
    <div className="flex flex-col gap-1">
      <Input
        type="number"
        step="0.1"
        min={0}
        inputMode="decimal"
        aria-label={label}
        aria-invalid={invalid}
        placeholder="—"
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
        className="h-8 w-full text-right tabular-nums sm:w-24"
      />
      <span className="text-right text-[11px] text-muted-foreground tabular-nums">{perHour(value)}</span>
    </div>
  );
}

export function DefinitionsEditor({ mediaType }: { mediaType: MediaType }) {
  const qc = useQueryClient();
  const key = ["qualitydefinition", mediaType];
  const { data, isLoading } = useQuery({ queryKey: key, queryFn: () => api<QualityDefinition[]>(`/qualitydefinition?media_type=${mediaType}`) });
  const { data: limits } = useQuery({
    queryKey: ["qualitydefinition", "limits", mediaType],
    queryFn: () => api<{ min: number; max: number }>(`/qualitydefinition/limits?media_type=${mediaType}`),
    staleTime: Infinity,
  });
  const [drafts, setDrafts] = useState<Record<number, Draft>>({});
  const [confirmReset, setConfirmReset] = useState(false);

  useEffect(() => {
    if (data) setDrafts(Object.fromEntries(data.map((d) => [d.id, { id: d.id, title: d.title, min_size: d.min_size, preferred_size: d.preferred_size, max_size: d.max_size }])));
  }, [data]);

  const changed = useMemo(
    () =>
      (data ?? []).filter((d) => {
        const x = drafts[d.id];
        return x && (x.title !== d.title || x.min_size !== d.min_size || x.preferred_size !== d.preferred_size || x.max_size !== d.max_size);
      }),
    [data, drafts],
  );
  const max = limits?.max ?? 2000;
  const errors = Object.values(drafts).map((d) => rowError(d, max)).filter(Boolean);

  const save = useMutation({
    mutationFn: () => api<QualityDefinition[]>(`/qualitydefinition?media_type=${mediaType}`, { method: "PUT", body: changed.map((d) => drafts[d.id]) }),
    onSuccess: (rows) => {
      qc.setQueryData(key, rows);
      toast.success("Quality sizes saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reset = useMutation({
    mutationFn: () => api(`/qualitydefinition/reset?media_type=${mediaType}&reset_titles=true`, { method: "POST" }),
    onSuccess: () => {
      setConfirmReset(false);
      qc.invalidateQueries({ queryKey: key });
      toast.success("Quality definitions reset to defaults");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const set = (id: number, patch: Partial<Draft>) => setDrafts((prev) => ({ ...prev, [id]: { ...prev[id], ...patch } }));

  if (isLoading || !data) {
    return (
      <Card className="p-5">
        {Array.from({ length: 8 }).map((_, i) => (
          <Skeleton key={i} className="mb-3 h-9 w-full last:mb-0" />
        ))}
      </Card>
    );
  }

  return (
    <>
      <Card className="overflow-hidden">
        <div className="hidden grid-cols-[minmax(0,1fr)_minmax(0,1fr)_96px_96px_96px] gap-4 border-b px-5 py-3 text-xs font-medium text-muted-foreground sm:grid">
          <span>Quality</span>
          <span>Title</span>
          <span className="text-right">Min</span>
          <span className="text-right">Preferred</span>
          <span className="text-right">Max</span>
        </div>
        <ul className="divide-y">
          {data.map((d) => {
            const draft = drafts[d.id];
            if (!draft) return null;
            const err = rowError(draft, max);
            return (
              <li
                key={d.id}
                className={cn(
                  "grid grid-cols-3 items-start gap-x-3 gap-y-2 px-4 py-3 sm:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_96px_96px_96px] sm:gap-4 sm:px-5",
                  err && "bg-destructive/5",
                )}
              >
                <div className="col-span-3 flex min-w-0 items-center gap-2 pt-1.5 sm:col-span-1">
                  <span className="truncate text-sm font-medium">{d.quality.name}</span>
                  {d.group_name && (
                    <Tooltip content="Ranked equally">
                      <Badge variant="secondary">{d.group_name}</Badge>
                    </Tooltip>
                  )}
                </div>
                <Input
                  aria-label={`${d.quality.name} title`}
                  value={draft.title}
                  onChange={(e) => set(d.id, { title: e.target.value })}
                  className="col-span-3 h-8 sm:col-span-1"
                />
                <SizeInput label={`${d.quality.name} minimum`} value={draft.min_size} invalid={!!err} onChange={(v) => set(d.id, { min_size: v })} />
                <SizeInput label={`${d.quality.name} preferred`} value={draft.preferred_size} invalid={!!err} onChange={(v) => set(d.id, { preferred_size: v })} />
                <SizeInput label={`${d.quality.name} maximum`} value={draft.max_size} invalid={!!err} onChange={(v) => set(d.id, { max_size: v })} />
                {err && <p className="col-span-3 text-xs font-medium text-destructive sm:col-span-5">{err}</p>}
              </li>
            );
          })}
        </ul>
        <div className="sticky bottom-16 flex flex-wrap items-center justify-between gap-2 border-t bg-card px-5 py-3 md:bottom-0">
          <Button variant="ghost" onClick={() => setConfirmReset(true)}>
            <RotateCcw /> Reset to defaults
          </Button>
          <div className="flex items-center gap-2">
            {changed.length > 0 && <span className="text-xs text-muted-foreground">{changed.length} changed</span>}
            <Button disabled={changed.length === 0 || errors.length > 0 || save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Save
            </Button>
          </div>
        </div>
      </Card>
      <ConfirmDialog
        open={confirmReset}
        onOpenChange={setConfirmReset}
        title={`Reset ${mediaType === "movie" ? "Movie" : "TV"} Quality Definitions?`}
        description="Titles and size limits go back to the defaults copied from Radarr/Sonarr."
        confirmLabel="Reset"
        pending={reset.isPending}
        onConfirm={() => reset.mutate()}
      />
    </>
  );
}


