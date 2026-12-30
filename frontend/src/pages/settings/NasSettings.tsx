import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, CircleAlert, FlaskConical, HardDrive, Loader2, MonitorDown, Pencil, Plus, RefreshCw, Save, Server, Trash2, X } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { toast } from "sonner";
import { EmptyState, Section } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { ApiError, api, errorMessage } from "@/lib/api";
import type { NasShare, NasShareInput, NasTestResult } from "@/lib/types";
import { cn, formatBytes, relativeTime } from "@/lib/utils";
import { FieldRow } from "@/pages/settings/ProviderForm";
import { WindowsDrivesDialog } from "@/pages/settings/WindowsDrives";

/** Settings > NAS (mastarr.nas): network shares Mastarr mounts itself, each shown as a drive letter everywhere. */

const LETTERS = "ABCDEFGHIJKLMNOPQRSTUVWXYZ".split("");

function useShares() {
  return useQuery({ queryKey: ["nas"], queryFn: () => api<{ available: boolean; windows: boolean; shares: NasShare[] }>("/nas") });
}

function sourceOf(s: { protocol: string; host: string; share: string }): string {
  return s.protocol === "nfs" ? `${s.host}:/${s.share.replace(/^\/+/, "")}` : `\\\\${s.host}\\${s.share.replace(/^[\\/]+/, "")}`;
}

function Checks({ result }: { result: NasTestResult }) {
  const row = (ok: boolean, label: string) => (
    <span className={cn("inline-flex items-center gap-1.5", ok ? "text-success" : "text-muted-foreground")}>
      {ok ? <Check className="size-3.5" strokeWidth={3} /> : <X className="size-3.5" strokeWidth={3} />}
      {label}
    </span>
  );
  return (
    <div className={cn("rounded-lg border px-3 py-2.5 text-sm", result.ok ? (result.hardlinks ? "border-success/40 bg-success/10" : "border-warning/40 bg-warning/10") : "border-destructive/40 bg-destructive/10")}>
      <p className={cn("font-medium", result.ok ? (result.hardlinks ? "text-success" : "text-warning") : "text-destructive")}>{result.message}</p>
      {result.ok && (
        <>
          <div className="mt-1.5 flex flex-wrap gap-x-4 gap-y-1 text-xs font-medium">
            {row(true, "Reads")}
            {row(result.can_write, "Writes")}
            {row(result.hardlinks, "Hardlinks")}
            {result.free != null && result.total != null && (
              <span className="text-muted-foreground tabular-nums">
                {formatBytes(result.free)} free of {formatBytes(result.total)}
              </span>
            )}
          </div>
          {result.folders.length > 0 && <p className="mt-1.5 truncate text-xs text-muted-foreground">Folders: {result.folders.join(", ")}</p>}
        </>
      )}
    </div>
  );
}

const blank = (letter: string): NasShareInput => ({ letter, protocol: "smb", host: "", share: "", username: "", password: "", options: "", enabled: true });

function ShareDialog({ share, used, open, onOpenChange }: { share: NasShare | null; used: string[]; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const free = LETTERS.filter((l) => !used.includes(l) || l === share?.letter);
  const [draft, setDraft] = useState<NasShareInput>(() => blank(free.includes("M") ? "M" : (free[free.length - 1] ?? "Z")));
  const [result, setResult] = useState<NasTestResult | null>(null);
  const [canForce, setCanForce] = useState(false);
  const [advanced, setAdvanced] = useState(false);
  useEffect(() => {
    if (!open) return;
    setDraft(share ? { letter: share.letter, protocol: share.protocol, host: share.host, share: share.share, username: share.username, password: share.password, options: share.options, enabled: share.enabled } : blank(free.includes("M") ? "M" : (free[free.length - 1] ?? "Z")));
    setResult(null);
    setCanForce(false);
    setAdvanced(Boolean(share?.options));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, share]);
  const set = (changes: Partial<NasShareInput>) => setDraft((d) => ({ ...d, ...changes }));
  const smb = draft.protocol === "smb";

  const test = useMutation({
    mutationFn: () => api<NasTestResult>("/nas/test", { body: { ...draft, id: share?.id ?? null } }),
    onSuccess: setResult,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const save = useMutation({
    mutationFn: (force: boolean) =>
      share ? api<NasShare>(`/nas/${share.id}${force ? "?force_save=true" : ""}`, { method: "PUT", body: draft }) : api<NasShare>(`/nas${force ? "?force_save=true" : ""}`, { body: draft }),
    onSuccess: (saved) => {
      void qc.invalidateQueries({ queryKey: ["nas"] });
      void qc.invalidateQueries({ queryKey: ["system", "health"] });
      toast.success(`${saved.shown_as} ${saved.status.mounted ? "is connected" : "saved"}`);
      onOpenChange(false);
    },
    onError: (e) => {
      setResult({ ok: false, message: errorMessage(e), can_write: false, hardlinks: false, folders: [], free: null, total: null });
      setCanForce(e instanceof ApiError && e.status === 400);
    },
  });
  const busy = test.isPending || save.isPending;
  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(false);
  };
  const ready = draft.host.trim() && draft.share.trim();

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="max-h-[92dvh] overflow-y-auto sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{share ? `Edit ${share.shown_as}` : "Add a NAS share"}</DialogTitle>
        </DialogHeader>
        <form onSubmit={submit} className="flex flex-col gap-4">
          <FieldRow label="Drive letter" htmlFor="nas-letter">
            <Select id="nas-letter" value={draft.letter} onValueChange={(letter) => set({ letter })} options={free.map((l) => ({ value: l, label: `${l}:\\` }))} />
          </FieldRow>
          <FieldRow label="Connect with">
            <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Connect with">
              {(
                [
                  ["smb", "SMB (a login)"],
                  ["nfs", "NFS (no login)"],
                ] as const
              ).map(([value, label]) => (
                <Button key={value} type="button" size="sm" role="radio" aria-checked={draft.protocol === value} variant={draft.protocol === value ? "default" : "outline"} onClick={() => set({ protocol: value })}>
                  {label}
                </Button>
              ))}
            </div>
          </FieldRow>
          <FieldRow label="NAS address" htmlFor="nas-host">
            <Input id="nas-host" value={draft.host} onChange={(e) => set({ host: e.target.value })} placeholder="192.168.1.10" className="max-w-sm" autoComplete="off" />
          </FieldRow>
          <FieldRow
            label={smb ? "Share" : "Export path"}
            htmlFor="nas-share"
          >
            <Input id="nas-share" value={draft.share} onChange={(e) => set({ share: e.target.value })} placeholder={smb ? "media" : "/volume1/media"} className="max-w-sm" autoComplete="off" />
          </FieldRow>
          {smb && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <FieldRow label="Username" htmlFor="nas-user">
                <Input id="nas-user" value={draft.username} onChange={(e) => set({ username: e.target.value })} autoComplete="off" />
              </FieldRow>
              <FieldRow label="Password" htmlFor="nas-password">
                <Input id="nas-password" type="password" value={draft.password} onChange={(e) => set({ password: e.target.value })} autoComplete="new-password" />
              </FieldRow>
            </div>
          )}
          {advanced ? (
            <FieldRow label="Options" htmlFor="nas-options">
              <Input id="nas-options" value={draft.options} onChange={(e) => set({ options: e.target.value })} className="max-w-sm tabular-nums" autoComplete="off" />
            </FieldRow>
          ) : (
            <button type="button" onClick={() => setAdvanced(true)} className="self-start text-xs font-medium text-primary hover:underline">
              Mount options
            </button>
          )}
          <FieldRow label="Connected" inline>
            <Switch checked={draft.enabled} onCheckedChange={(enabled) => set({ enabled })} />
          </FieldRow>
          {result && <Checks result={result} />}
          <DialogFooter className="flex-wrap">
            <Button type="button" variant="outline" className="sm:mr-auto" disabled={busy || !ready} onClick={() => test.mutate()}>
              {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
              Test
            </Button>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            {canForce && (
              <Button type="button" variant="secondary" disabled={busy} onClick={() => save.mutate(true)}>
                Save anyway
              </Button>
            )}
            <Button type="submit" disabled={busy || !ready}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ShareCard({ share, onEdit, onDelete }: { share: NasShare; onEdit: () => void; onDelete: () => void }) {
  const qc = useQueryClient();
  const connect = useMutation({
    mutationFn: () => api<NasShare>(`/nas/${share.id}/connect`, { method: "POST" }),
    onSuccess: (s) => {
      void qc.invalidateQueries({ queryKey: ["nas"] });
      if (s.status.mounted) toast.success(`${s.shown_as} is connected`);
      else toast.error(`${s.shown_as} isn't connected`, { description: s.status.error ?? undefined });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const st = share.status;
  const used = st.total && st.free != null ? (st.total - st.free) / st.total : null;
  return (
    <Card className={cn("flex flex-col gap-4 p-5", !share.enabled && "opacity-70")}>
      <div className="flex items-start gap-4">
        <div className="flex size-14 shrink-0 items-center justify-center rounded-xl bg-muted text-xl font-medium">{share.letter}:</div>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3 className="truncate text-base font-medium">{sourceOf(share)}</h3>
            {!share.enabled ? (
              <Badge variant="secondary">Off</Badge>
            ) : st.mounted ? (
              <Badge variant="success">
                <Check className="size-3" strokeWidth={3} /> Connected
              </Badge>
            ) : (
              <Badge variant="destructive">
                <CircleAlert className="size-3" /> Not connected
              </Badge>
            )}
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {share.protocol === "nfs" ? "NFS" : `SMB${share.username ? ` as ${share.username}` : ", guest"}`}
            {st.checked_at && ` · checked ${relativeTime(st.checked_at)}`}
          </p>
          {st.error && <p className="mt-1.5 text-sm text-destructive">{st.error}</p>}
        </div>
      </div>
      {used != null && st.free != null && st.total != null && (
        <div>
          <div className="h-1.5 overflow-hidden rounded-full bg-muted">
            <div className={cn("h-full rounded-full", used > 0.9 ? "bg-destructive" : "bg-primary")} style={{ width: `${Math.round(used * 100)}%` }} />
          </div>
          <p className="mt-1.5 text-xs text-muted-foreground tabular-nums">
            {formatBytes(st.free)} free of {formatBytes(st.total)}
          </p>
        </div>
      )}
      <div className="flex items-center gap-1 border-t pt-3">
        {share.enabled && !st.mounted && (
          <Button variant="ghost" size="sm" onClick={() => connect.mutate()} disabled={connect.isPending}>
            {connect.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
            Reconnect
          </Button>
        )}
        <Button variant="ghost" size="sm" onClick={onEdit}>
          <Pencil />
          Edit
        </Button>
        <Button variant="ghost" size="icon-sm" className="ml-auto text-muted-foreground hover:text-destructive" onClick={onDelete} aria-label={`Remove ${share.shown_as}`}>
          <Trash2 />
        </Button>
      </div>
    </Card>
  );
}

/** Settings > Media Management's NAS section: the shares Mastarr mounts at /nas/<letter>. */
export function NasSection() {
  const qc = useQueryClient();
  const { data, isLoading } = useShares();
  const [editing, setEditing] = useState<NasShare | null>(null);
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState<NasShare | null>(null);
  const [windows, setWindows] = useState(false);
  const remove = useMutation({
    mutationFn: (id: number) => api(`/nas/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`${deleting?.shown_as} removed`);
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["nas"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const shares = data?.shares ?? [];
  const add = () => {
    setEditing(null);
    setOpen(true);
  };
  return (
    <Section
      id="nas"
      title="NAS"
      actions={
        shares.length > 0 && (
          <>
            <Button variant="outline" size="sm" onClick={() => setWindows(true)} disabled={data ? !data.available : true}>
              <MonitorDown /> Add Windows drives
            </Button>
            <Button size="sm" onClick={add}>
              <Plus /> Add a share
            </Button>
          </>
        )
      }
    >
      {data && !data.available && (
        <Card className="flex items-start gap-3 p-4 text-sm">
          <Server className="mt-0.5 size-5 shrink-0 text-muted-foreground" />
          <p className="text-muted-foreground">
            {data.windows
              ? "On Windows, Mastarr uses the drives and network folders Windows is connected to. Add M:\\Movies or \\\\nas\\media\\Movies as a root folder."
              : "NAS shares need Mastarr's Docker image, started with docker-compose.yml."}
          </p>
        </Card>
      )}
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : data?.windows && shares.length === 0 ? null : shares.length === 0 ? (
        <EmptyState
          icon={HardDrive}
          title="No NAS Shares Yet"
          action={
            <div className="flex flex-wrap justify-center gap-2">
              <Button variant="outline" onClick={() => setWindows(true)} disabled={data ? !data.available : true}>
                <MonitorDown /> Add Windows drives
              </Button>
              <Button onClick={add} disabled={data ? !data.available : true}>
                <Plus /> Add a share
              </Button>
            </div>
          }
        />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,420px),1fr))] gap-4">
          {shares.map((s) => (
            <ShareCard
              key={s.id}
              share={s}
              onEdit={() => {
                setEditing(s);
                setOpen(true);
              }}
              onDelete={() => setDeleting(s)}
            />
          ))}
        </div>
      )}
      <ShareDialog share={editing} used={shares.map((s) => s.letter)} open={open} onOpenChange={setOpen} />
      <WindowsDrivesDialog open={windows} onOpenChange={setWindows} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Remove ${deleting?.shown_as}?`}
        description="Mastarr disconnects from the share. Nothing on the NAS is touched, but titles whose folders are on it can't be read until it's back."
        confirmLabel="Remove"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </Section>
  );
}
