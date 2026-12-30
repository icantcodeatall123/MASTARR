import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { GetButton } from "@/components/titles/GetButton";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Badge, Checkbox, Label } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { AVAILABILITY_OPTIONS, useMovieProfiles, useRootFolders } from "@/lib/movies";
import { SERIES_TYPES, useTvProfiles, useTvRootFolders } from "@/lib/tv";
import { getsDirectly } from "@/lib/requests";
import type { RequestRecord, TitlePageData } from "@/lib/types";

const SEASON_LABEL: Record<string, string> = { available: "Available", partially_available: "Partially available", processing: "Processing", pending: "Requested" };

/** Request options only request managers see (Seerr's advanced request modal): where the title goes. */
function AdvancedOptions({ mediaType, value, onChange }: { mediaType: "movie" | "tv"; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const movieRoots = useRootFolders();
  const tvRoots = useTvRootFolders();
  const movieProfiles = useMovieProfiles();
  const tvProfiles = useTvProfiles();
  const roots = (mediaType === "movie" ? movieRoots.data : tvRoots.data) ?? [];
  const profiles = (mediaType === "movie" ? movieProfiles.data : tvProfiles.data) ?? [];
  const field = (key: string, options: { value: string; label: string }[]) => ({
    value: value[key] ?? "",
    onValueChange: (v: string) => onChange({ ...value, [key]: v }),
    options: [{ value: "", label: "Default" }, ...options],
  });
  return (
    <div className="grid grid-cols-1 gap-3 rounded-lg border p-3 sm:grid-cols-2">
      <div className="flex flex-col gap-1.5">
        <Label>Quality profile</Label>
        <Select {...field("profile_id", profiles.map((p) => ({ value: String(p.id), label: p.name })))} />
      </div>
      <div className="flex flex-col gap-1.5">
        <Label>Root folder</Label>
        <Select {...field("root_folder", roots.map((r) => ({ value: r.path, label: r.path })))} />
      </div>
      {mediaType === "movie" ? (
        <div className="flex flex-col gap-1.5">
          <Label>Search from</Label>
          <Select {...field("minimum_availability", AVAILABILITY_OPTIONS)} />
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          <Label>Series type</Label>
          <Select {...field("series_type", SERIES_TYPES)} />
        </div>
      )}
    </div>
  );
}

export function RequestDialog({ title, open, onOpenChange }: { title: TitlePageData; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  // Profiles and root folders are admin settings, so only admins pick them here.
  const user = useCurrentUser();
  const admin = user.is_admin;
  const direct = getsDirectly(user.permissions, title.media_type);
  const info = title.media_info;
  const seasons = useMemo(() => (title.seasons ?? []).filter((s) => s.season_number > 0 && s.episode_count > 0), [title.seasons]);
  const taken = (n: number) => info.requested_seasons.includes(n) || ["available", "partially_available", "processing", "pending"].includes(info.season_status[String(n)] ?? "");
  const open_seasons = seasons.filter((s) => !taken(s.season_number)).map((s) => s.season_number);
  const [chosen, setChosen] = useState<number[]>([]);
  const [advanced, setAdvanced] = useState<Record<string, string>>({});
  useEffect(() => {
    if (open) {
      setChosen(open_seasons);
      setAdvanced({});
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const quota = info.quota?.[title.media_type];
  const request = useMutation({
    mutationFn: () => {
      const extra = Object.fromEntries(Object.entries(advanced).filter(([, v]) => v).map(([k, v]) => [k, k === "profile_id" ? Number(v) : v]));
      return api<RequestRecord>("/request", {
        body: { media_type: title.media_type, tmdb_id: title.tmdb_id, seasons: title.media_type === "tv" ? (chosen.length === open_seasons.length && open_seasons.length === seasons.length ? "all" : chosen) : undefined, ...extra },
      });
    },
    onSuccess: (record) => {
      qc.invalidateQueries({ queryKey: ["title", title.media_type, title.tmdb_id] });
      qc.invalidateQueries({ queryKey: ["requests"] });
      qc.invalidateQueries({ queryKey: ["discover"] });
      qc.invalidateQueries({ queryKey: ["similar"] });
      onOpenChange(false);
      toast.success(record.status === "pending" ? `Requested ${title.title}` : `${title.title} is on its way`, {
        description: record.status === "pending" ? "An admin will review it." : "It has been added to your library and is being searched for.",
      });
    },
    onError: (e) => toast.error(direct ? "Couldn't get it" : "Couldn't request it", { description: errorMessage(e) }),
  });
  const toggle = (n: number) => setChosen((prev) => (prev.includes(n) ? prev.filter((x) => x !== n) : [...prev, n].sort((a, b) => a - b)));
  const overQuota = quota?.limit ? (title.media_type === "tv" ? chosen.length > (quota.remaining ?? 0) : quota.restricted) : false;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg" {...(quota?.limit ? {} : { "aria-describedby": undefined })}>
        <DialogHeader>
          <DialogTitle>
            {direct ? "Get" : "Request"} {title.title}
          </DialogTitle>
          {quota?.limit ? (
            <DialogDescription>
              {`${quota.remaining ?? 0} of ${quota.limit} ${title.media_type === "tv" ? "seasons" : "movies"} left${quota.days ? ` in the next ${quota.days} days` : ""}`}
            </DialogDescription>
          ) : null}
        </DialogHeader>
        {title.media_type === "tv" && (
          <div className="flex max-h-[45vh] flex-col overflow-y-auto rounded-lg border">
            <label className="flex items-center gap-3 border-b px-3 py-2 text-sm font-medium">
              <Checkbox checked={open_seasons.length > 0 && chosen.length === open_seasons.length} onCheckedChange={(on) => setChosen(on ? open_seasons : [])} disabled={open_seasons.length === 0} />
              All seasons
            </label>
            {seasons.map((s) => {
              const state = info.requested_seasons.includes(s.season_number) ? "pending" : info.season_status[String(s.season_number)];
              const blocked = taken(s.season_number);
              return (
                <label key={s.season_number} className="flex items-center gap-3 border-b px-3 py-2 text-sm last:border-b-0">
                  <Checkbox checked={chosen.includes(s.season_number)} onCheckedChange={() => toggle(s.season_number)} disabled={blocked} />
                  <span className="min-w-0 flex-1">
                    {s.name ?? `Season ${s.season_number}`}
                    <span className="ml-2 text-xs text-muted-foreground">{s.episode_count} episodes</span>
                  </span>
                  {blocked && state && <Badge variant={state === "pending" || state === "processing" ? "warning" : "success"}>{SEASON_LABEL[state] ?? state}</Badge>}
                </label>
              );
            })}
          </div>
        )}
        {admin && <AdvancedOptions mediaType={title.media_type} value={advanced} onChange={setAdvanced} />}
        {overQuota && <p className="text-sm text-destructive">This is more than your request limit allows.</p>}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <GetButton direct={direct} pending={request.isPending} disabled={overQuota || (title.media_type === "tv" && chosen.length === 0)} onClick={() => request.mutate()} />
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
