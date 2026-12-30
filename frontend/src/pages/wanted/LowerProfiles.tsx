import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Loader2 } from "lucide-react";
import { type CSSProperties, useMemo, useState } from "react";
import { toast } from "sonner";
import { titles } from "@/components/library/BulkDialogs";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { MediaType } from "@/lib/types";
import { textWidth } from "@/lib/utils";

/** A movie, or a series (its picked episodes together), with the profiles it can step down to: `fits` are the ones
 * whose cutoff its file already meets, `suggested_id` the best of those. */
interface LowerTitle {
  id: number;
  title: string;
  year: number | null;
  episodes: number;
  profile_id: number | null;
  quality: string;
  choices: number[];
  fits: number[];
  suggested_id: number | null;
}

interface LowerProfiles {
  profiles: { id: number; name: string }[];
  titles: LowerTitle[];
}

const KEEP = "keep";
const SUGGESTED = "suggested";

const EDITOR: Record<MediaType, { path: string; ids: string }> = {
  movie: { path: "/movie/editor", ids: "movie_ids" },
  tv: { path: "/series/editor", ids: "series_ids" },
};

const suggestion = (t: LowerTitle) => (t.suggested_id === null ? KEEP : String(t.suggested_id));

/** Wanted > Cutoff Unmet: titles that aren't upgrading move to a lower quality profile, the one their file already
 * meets the cutoff of by default. A profile change only: nothing is downloaded or deleted. `ids`: movies or episodes;
 * null: every one not upgrading (as the page's Unmonitored switch filters them). */
export function LowerProfilesDialog({ media, ids, monitored, onClose }: { media: MediaType; ids: number[] | null; monitored: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["lower-profiles", media, ids, monitored],
    queryFn: () => api<LowerProfiles>("/wanted/cutoff/lower-profiles", { body: { media_type: media, ids, monitored } }),
    staleTime: Infinity,
    gcTime: 0,
  });
  const [picked, setPicked] = useState<Record<number, string>>({});
  const [all, setAll] = useState(SUGGESTED);
  const names = useMemo(() => new Map((data?.profiles ?? []).map((p) => [p.id, p.name])), [data]);
  const name = (id: number | null) => (id === null ? "No profile" : (names.get(id) ?? "Unknown"));
  const rows = useMemo(() => data?.titles ?? [], [data]);
  // The menus are as wide as their longest choice (plus the trigger's padding and chevron, and the cutoff check beside
  // each row's), so "Keep ..." and long profile names show whole
  const pickCol = useMemo(() => {
    const keeps = rows.map((t) => `Keep ${t.profile_id === null ? "No profile" : (names.get(t.profile_id) ?? "Unknown")}`);
    const labels = ["Suggested for each", "Keep each as it is", ...(data?.profiles ?? []).map((p) => p.name), ...keeps];
    return { "--pick-col": `${textWidth(labels, { pad: 70, min: 220, max: 320 })}px` } as CSSProperties;
  }, [data, rows, names]);
  const value = (t: LowerTitle) => picked[t.id] ?? suggestion(t);
  const changes = rows.filter((t) => value(t) !== KEEP);

  const setEvery = (choice: string) => {
    setAll(choice);
    setPicked(Object.fromEntries(rows.map((t) => [t.id, choice === SUGGESTED ? suggestion(t) : t.choices.includes(Number(choice)) ? choice : KEEP])));
  };

  const apply = useMutation({
    mutationFn: async () => {
      const groups = new Map<number, number[]>();
      for (const t of changes) groups.set(Number(value(t)), [...(groups.get(Number(value(t))) ?? []), t.id]);
      for (const [profile, list] of groups) await api(EDITOR[media].path, { method: "PUT", body: { [EDITOR[media].ids]: list, quality_profile_id: profile } });
    },
    onSuccess: () => {
      for (const key of ["wanted", "movies", "series"]) qc.invalidateQueries({ queryKey: [key] });
      toast.success(`Quality profile changed for ${titles(media, changes.length)}`);
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Lower Quality Profiles</DialogTitle>
        </DialogHeader>
        {isLoading ? (
          <div className="flex flex-col gap-3">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-10 w-full" />
            ))}
          </div>
        ) : error ? (
          <p className="text-sm text-destructive">{errorMessage(error)}</p>
        ) : rows.length === 0 ? (
          <p className="text-sm text-muted-foreground">Nothing to change</p>
        ) : (
          <>
            <div className="grid grid-cols-1 items-center gap-2 sm:grid-cols-[minmax(0,1fr)_var(--pick-col)]" style={pickCol}>
              <span className="text-sm font-medium">All {titles(media, rows.length)}</span>
              <Select
                aria-label="Set every title to"
                value={all}
                onValueChange={setEvery}
                options={[
                  { value: SUGGESTED, label: "Suggested for each" },
                  { value: KEEP, label: "Keep each as it is" },
                  ...(data?.profiles ?? []).map((p) => ({ value: String(p.id), label: p.name, group: "Profiles" })),
                ]}
              />
            </div>
            <div className="relative -mx-6 max-h-[55vh] overflow-y-auto border-y px-6" style={pickCol}>
              {rows.map((t) => {
                const fits = t.fits.map(String).includes(value(t));
                return (
                  <div key={t.id} className="grid grid-cols-1 items-center gap-2 border-b py-2.5 last:border-b-0 sm:grid-cols-[minmax(0,1fr)_var(--pick-col)]">
                    <div className="min-w-0">
                      <div className="truncate text-sm font-medium">
                        {t.title}
                        {t.year ? ` (${t.year})` : ""}
                      </div>
                      <div className="truncate text-xs text-muted-foreground">
                        {t.quality} · {name(t.profile_id)}
                        {media === "tv" && ` · ${t.episodes.toLocaleString()} episode${t.episodes === 1 ? "" : "s"}`}
                      </div>
                    </div>
                    {t.choices.length === 0 ? (
                      <span className="text-sm text-muted-foreground">No lower profile</span>
                    ) : (
                      <div className="flex items-center gap-2">
                        <Select
                          aria-label={`Profile for ${t.title}`}
                          value={value(t)}
                          onValueChange={(v) => setPicked((p) => ({ ...p, [t.id]: v }))}
                          options={[
                            { value: KEEP, label: `Keep ${name(t.profile_id)}` },
                            ...t.choices.filter((p) => t.fits.includes(p)).map((p) => ({ value: String(p), label: name(p), group: "File Meets the Cutoff" })),
                            ...t.choices.filter((p) => !t.fits.includes(p)).map((p) => ({ value: String(p), label: name(p), group: "Still Below the Cutoff" })),
                          ]}
                        />
                        <Tooltip content={fits ? "Meets cutoff" : "Below cutoff"}>
                          <CircleCheck className={fits ? "size-4 shrink-0 text-success" : "invisible size-4 shrink-0"} aria-label={fits ? "Meets the cutoff" : undefined} />
                        </Tooltip>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          </>
        )}
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={changes.length === 0 || apply.isPending} onClick={() => apply.mutate()}>
            {apply.isPending && <Loader2 className="animate-spin" />} Change {titles(media, changes.length)}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
