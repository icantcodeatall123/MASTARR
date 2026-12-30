import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { HardDrive, Loader2, Network, Plus, Settings2, Usb } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { useExtras } from "@/lib/extras";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { ShareBar } from "@/components/viz";

const SWATCH_COLOR: Record<string, string> = { movies: "var(--viz-movies)", tv: "var(--viz-tv)", other: "var(--viz-other)" };
import { api, errorMessage } from "@/lib/api";
import { cn, formatBytes } from "@/lib/utils";

interface Drive {
  path: string;
  label: string;
  kind: "local" | "network" | "removable";
  remote: string | null;
  online: boolean;
  total: number | null;
  used: number | null;
  free: number | null;
}

interface TrackedDrive extends Drive {
  movies: number;
  tv: number;
  other: number | null;
}

interface DriveChoice extends Drive {
  suggested: boolean;
}

const KIND: Record<Drive["kind"], { label: string; icon: typeof HardDrive }> = {
  local: { label: "Local drive", icon: HardDrive },
  network: { label: "Network drive", icon: Network },
  removable: { label: "Removable drive", icon: Usb },
};

/** "M:\" reads as "M:"; a folder or mount path stays as it is. */
const driveName = (path: string) => path.replace(/^([A-Za-z]:)[\\/]$/, "$1");

const percent = (part: number, total: number) => (total > 0 ? (part / total) * 100 : 0);
const BIGGER_DRIVE = 90; // % full: Settings > Extras' easter egg

/** One drive: a capacity bar split into movies, series and everything else, with the free space as the empty track. */
function DriveCard({ drive }: { drive: TrackedDrive }) {
  const { icon: Icon, label: kindLabel } = KIND[drive.kind];
  const total = drive.total ?? 0;
  const parts = [
    { key: "movies", label: "Movies", bytes: drive.movies, swatch: "bg-viz-movies" },
    { key: "tv", label: "TV", bytes: drive.tv, swatch: "bg-viz-tv" },
    { key: "other", label: "Other", bytes: drive.other ?? 0, swatch: "bg-viz-other" },
  ];
  const usedPercent = percent(drive.used ?? 0, total);
  const eggs = useExtras()?.easter_eggs ?? false;
  return (
    <Card className="flex flex-col gap-4 p-5">
      <div className="flex items-start gap-3">
        <div className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-muted text-muted-foreground">
          <Icon className="size-5" />
        </div>
        <div className="min-w-0 flex-1">
          <div className="flex items-baseline gap-2">
            <h2 className="text-lg font-medium">{driveName(drive.path)}</h2>
            {drive.label && <span className="truncate text-sm text-muted-foreground">{drive.label}</span>}
          </div>
          <p className="truncate text-xs text-muted-foreground" title={drive.remote ?? undefined}>
            {kindLabel}
            {drive.remote ? ` · ${drive.remote}` : ""}
          </p>
        </div>
        {drive.online && total > 0 && <span className="text-sm font-medium tabular-nums">{Math.round(usedPercent)}% full</span>}
      </div>
      {eggs && drive.online && usedPercent >= BIGGER_DRIVE && <p className="-mt-2 text-sm font-medium text-warning">We're gonna need a bigger drive.</p>}

      {!drive.online ? (
        <p className="rounded-lg bg-muted px-3 py-2.5 text-sm text-muted-foreground">Not reachable right now.</p>
      ) : (
        <>
          <div>
            <div className="text-2xl font-medium tabular-nums">
              {formatBytes(drive.free)} <span className="text-base font-normal text-muted-foreground">free of {formatBytes(drive.total)}</span>
            </div>
          </div>
          <ShareBar
            title={driveName(drive.path)}
            format={formatBytes}
            total={total}
            height={14}
            parts={[...parts.map((p) => ({ key: p.key, label: p.label, value: p.bytes, color: SWATCH_COLOR[p.key] })), { key: "free", label: "Free", value: drive.free ?? 0, color: "var(--chart-scale-01)" }]}
          />
          <dl className="grid grid-cols-2 gap-x-4 gap-y-2 text-sm sm:grid-cols-4">
            {[...parts, { key: "free", label: "Free", bytes: drive.free ?? 0, swatch: "bg-muted ring-1 ring-border ring-inset" }].map((p) => (
              <div key={p.key} className="min-w-0">
                <dt className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <span className={cn("size-2.5 shrink-0 rounded-[3px]", p.swatch)} aria-hidden />
                  {p.label}
                </dt>
                <dd className="font-medium tabular-nums">{formatBytes(p.bytes)}</dd>
              </div>
            ))}
          </dl>
        </>
      )}
    </Card>
  );
}

/** Choose which drives the page shows: the machine's drives (the ones holding a root folder suggested), plus any folder
 * or mount path typed in. */
function ChooseDrivesDialog({ open, tracked, onOpenChange }: { open: boolean; tracked: string[]; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const { data: choices, isLoading } = useQuery({ queryKey: ["drivespace", "drives"], queryFn: () => api<DriveChoice[]>("/drivespace/drives"), enabled: open, staleTime: 0 });
  const [selected, setSelected] = useState<string[]>([]);
  const [extra, setExtra] = useState("");
  useEffect(() => {
    if (!open || !choices) return;
    setSelected(tracked.length ? tracked : choices.filter((c) => c.suggested).map((c) => c.path));
    setExtra("");
  }, [open, choices]); // eslint-disable-line react-hooks/exhaustive-deps
  const custom = selected.filter((p) => !choices?.some((c) => c.path === p));
  const save = useMutation({
    mutationFn: () => api<{ drives: TrackedDrive[] }>("/drivespace", { method: "PUT", body: { drives: selected } }),
    onSuccess: (data) => {
      qc.setQueryData(["drivespace"], data);
      toast.success(selected.length === 1 ? "Tracking 1 drive" : `Tracking ${selected.length} drives`);
      onOpenChange(false);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const toggle = (path: string, on: boolean) => setSelected((s) => (on ? [...s, path] : s.filter((p) => p !== path)));
  const addExtra = () => {
    const path = extra.trim();
    if (path && !selected.includes(path)) setSelected((s) => [...s, path]);
    setExtra("");
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Choose Drives</DialogTitle>
        </DialogHeader>
        <div className="-mx-2 flex flex-col">
          {isLoading
            ? Array.from({ length: 3 }).map((_, i) => <Skeleton key={i} className="mx-2 my-1.5 h-10" />)
            : choices?.map((drive) => {
                const { icon: Icon } = KIND[drive.kind];
                return (
                  <label
                    key={drive.path}
                    className={cn("flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-accent/60", drive.online ? "cursor-pointer" : "cursor-not-allowed opacity-50")}
                  >
                    <Checkbox checked={selected.includes(drive.path)} disabled={!drive.online} onCheckedChange={(on) => toggle(drive.path, on === true)} />
                    <Icon className="size-4 shrink-0 text-muted-foreground" />
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2 text-sm font-medium">
                        {driveName(drive.path)}
                        {drive.label && <span className="truncate font-normal text-muted-foreground">{drive.label}</span>}
                        {drive.suggested && <Badge>Media</Badge>}
                      </div>
                      <div className="truncate text-xs text-muted-foreground">
                        {drive.online ? `${formatBytes(drive.free)} free of ${formatBytes(drive.total)}` : "Not available"}
                        {drive.remote ? ` · ${drive.remote}` : ""}
                      </div>
                    </div>
                  </label>
                );
              })}
          {custom.map((path) => (
            <label key={path} className="flex cursor-pointer items-center gap-3 rounded-lg px-2 py-2 hover:bg-accent/60">
              <Checkbox checked onCheckedChange={() => toggle(path, false)} />
              <HardDrive className="size-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate text-sm font-medium">{path}</span>
            </label>
          ))}
        </div>
        <form
          className="flex gap-2"
          onSubmit={(e) => {
            e.preventDefault();
            addExtra();
          }}
        >
          <Input value={extra} onChange={(e) => setExtra(e.target.value)} placeholder="Or a folder or mount path, like /data or \\nas\media" aria-label="Folder or mount path" />
          <Button type="submit" variant="secondary" disabled={!extra.trim()}>
            <Plus /> Add
          </Button>
        </form>
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={() => save.mutate()} disabled={save.isPending}>
            {save.isPending && <Loader2 className="animate-spin" />}
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function DriveSpacePage() {
  const [choosing, setChoosing] = useState(false);
  const { data, isLoading, error } = useQuery({ queryKey: ["drivespace"], queryFn: () => api<{ drives: TrackedDrive[] }>("/drivespace"), refetchInterval: 5 * 60_000 });
  const drives = data?.drives ?? [];
  return (
    <>
      <PageHeader
        title="Drive Space"
       
        actions={
          drives.length > 0 && (
            <Button variant="secondary" onClick={() => setChoosing(true)}>
              <Settings2 /> Choose drives
            </Button>
          )
        }
      />
      {isLoading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,380px),1fr))] gap-5">
          {Array.from({ length: 2 }).map((_, i) => (
            <Skeleton key={i} className="h-56 rounded-xl" />
          ))}
        </div>
      ) : error ? (
        <EmptyState icon={HardDrive} title="Couldn't Read the Drives" description={errorMessage(error)} />
      ) : drives.length === 0 ? (
        <EmptyState
          icon={HardDrive}
          title="No Drives Tracked Yet"
          action={<Button onClick={() => setChoosing(true)}>Choose drives</Button>}
        />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,380px),1fr))] gap-5">
          {drives.map((drive) => (
            <DriveCard key={drive.path} drive={drive} />
          ))}
        </div>
      )}
      <ChooseDrivesDialog open={choosing} tracked={drives.map((d) => d.path)} onOpenChange={setChoosing} />
    </>
  );
}
