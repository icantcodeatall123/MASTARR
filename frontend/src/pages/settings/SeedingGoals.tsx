import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Save } from "lucide-react";
import { type FormEvent, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { Section } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, Label, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";

/** qBittorrent's share limits (GET/PUT /seeding-goals). Empty means no goal of that kind. */
export interface SeedingGoals {
  client: string;
  ratio: number | null;
  seeding_minutes: number | null;
  inactive_minutes: number | null;
  action: "stop" | "remove" | "super_seeding" | "remove_files";
  supports_inactive: boolean;
}

export function useSeedingGoals(enabled = true) {
  return useQuery({ queryKey: ["seeding-goals"], queryFn: () => api<SeedingGoals>("/seeding-goals"), enabled, retry: false, staleTime: 60_000 });
}

function minutes(m: number): string {
  if (m % 1440 === 0) return `${m / 1440} day${m === 1440 ? "" : "s"}`;
  if (m % 60 === 0) return `${m / 60} hour${m === 60 ? "" : "s"}`;
  return `${m} min`;
}

/** "Ratio 1.0 or 2 hours seeding or 2 hours without activity", or null when there's no goal. */
export function describeGoals(goals: SeedingGoals): string | null {
  const parts = [
    goals.ratio != null && `ratio ${goals.ratio}`,
    goals.seeding_minutes != null && `${minutes(goals.seeding_minutes)} seeding`,
    goals.inactive_minutes != null && `${minutes(goals.inactive_minutes)} without activity`,
  ].filter(Boolean) as string[];
  return parts.length ? parts.join(", or ") : null;
}

const toNumber = (v: string) => (v.trim() === "" ? null : Number(v));

/** Settings > Download Client > Seeding goals. */
export function SeedingGoalsCard() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useSeedingGoals();
  const [ratio, setRatio] = useState("");
  const [seeding, setSeeding] = useState("");
  const [inactive, setInactive] = useState("");
  const ref = useRef<HTMLElement>(null);
  // Linked from Media Management as #seeding-goals: the router doesn't scroll to hashes on its own.
  useEffect(() => {
    if (!isLoading && window.location.hash === "#seeding-goals") ref.current?.scrollIntoView({ block: "start" });
  }, [isLoading]);
  useEffect(() => {
    if (!data) return;
    setRatio(data.ratio != null ? String(data.ratio) : "");
    setSeeding(data.seeding_minutes != null ? String(data.seeding_minutes) : "");
    setInactive(data.inactive_minutes != null ? String(data.inactive_minutes) : "");
  }, [data]);
  const save = useMutation({
    mutationFn: () => api<SeedingGoals>("/seeding-goals", { method: "PUT", body: { ratio: toNumber(ratio), seeding_minutes: toNumber(seeding), inactive_minutes: toNumber(inactive) } }),
    onSuccess: (goals) => {
      qc.setQueryData(["seeding-goals"], goals);
      toast.success("Seeding goals saved in qBittorrent");
    },
    onError: (e) => toast.error("Couldn't save the seeding goals", { description: errorMessage(e) }),
  });
  const dirty =
    !!data &&
    (toNumber(ratio) !== data.ratio || toNumber(seeding) !== data.seeding_minutes || (data.supports_inactive && toNumber(inactive) !== data.inactive_minutes));
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (dirty) save.mutate();
  };

  return (
    <Section ref={ref} id="seeding-goals" title="Seeding Goals">
      <Card>
        {isLoading ? (
          <CardContent className="flex flex-col gap-3">
            <Skeleton className="h-9 w-full" />
            <Skeleton className="h-9 w-full" />
          </CardContent>
        ) : error || !data ? (
          <CardContent>
            <p className="text-sm text-muted-foreground">{error ? errorMessage(error) : "Connect qBittorrent to set seeding goals."}</p>
          </CardContent>
        ) : (
          <form onSubmit={submit}>
            <CardContent className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,200px),1fr))] gap-4">
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="goal-ratio">Ratio</Label>
                <Input id="goal-ratio" type="number" min={0} step={0.1} placeholder="No goal" value={ratio} onChange={(e) => setRatio(e.target.value)} />
                <p className="text-xs text-muted-foreground">Uploaded ÷ downloaded, e.g. 1.0</p>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="goal-seeding">Seeding time (minutes)</Label>
                <Input id="goal-seeding" type="number" min={1} step={1} placeholder="No goal" value={seeding} onChange={(e) => setSeeding(e.target.value)} />
                <p className="text-xs text-muted-foreground">{toNumber(seeding) ? `= ${minutes(Number(seeding))}` : "1440 = 1 day"}</p>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label htmlFor="goal-inactive">Inactive for (minutes)</Label>
                <Input
                  id="goal-inactive"
                  type="number"
                  min={1}
                  step={1}
                  placeholder={data.supports_inactive ? "No goal" : "Needs qBittorrent 4.6"}
                  disabled={!data.supports_inactive}
                  value={inactive}
                  onChange={(e) => setInactive(e.target.value)}
                />
                <p className="text-xs text-muted-foreground">{toNumber(inactive) ? `= ${minutes(Number(inactive))} with no one downloading` : "No upload for this long"}</p>
              </div>
            </CardContent>
            <div className="flex flex-wrap items-center justify-between gap-3 border-t px-5 py-3">
              <p className="text-xs text-muted-foreground">
                {data.action === "stop" ? `${data.client} stops a torrent at its goal.` : `${data.client} is set to remove torrents itself at their goal; saving sets it to stop them instead, so imports can finish first.`}
              </p>
              <Button type="submit" disabled={!dirty || save.isPending}>
                {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
                Save
              </Button>
            </div>
          </form>
        )}
      </Card>
    </Section>
  );
}
