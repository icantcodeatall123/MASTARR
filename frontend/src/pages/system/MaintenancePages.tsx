import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArchiveRestore, CheckCircle2, Copy, DatabaseBackup, Download, ExternalLink, Loader2, PartyPopper, RefreshCw, Trash2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Restarting } from "@/components/system/Restarting";
import { useInstallUpdate } from "@/components/system/UpdateReady";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardHeader, CardTitle, Checkbox, Skeleton } from "@/components/ui/misc";
import { api, apiUpload, errorMessage } from "@/lib/api";
import type { BackupItem, BackupListing, UpdateStatus } from "@/lib/types";
import { formatBytes, formatDateTime, relativeTime } from "@/lib/utils";

const KIND_LABEL: Record<BackupItem["kind"], string> = {
  scheduled: "Daily",
  manual: "Made by hand",
  "before an update": "Before an update",
  "before a restore": "Before a restore",
  other: "Other",
};

export function BackupsPage() {
  const qc = useQueryClient();
  const file = useRef<HTMLInputElement>(null);
  const [restoring, setRestoring] = useState(false);
  const [confirm, setConfirm] = useState<{ kind: "restore" | "delete"; item: BackupItem } | { kind: "upload"; file: File } | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["system", "backups"], queryFn: () => api<BackupListing>("/system/backups") });
  const set = (listing: BackupListing) => qc.setQueryData(["system", "backups"], listing);

  const backUp = useMutation({
    mutationFn: () => api<BackupListing>("/system/backups", { method: "POST" }),
    onSuccess: (listing) => {
      set(listing);
      toast.success("Backed up");
    },
    onError: (e) => toast.error("Couldn't back up", { description: errorMessage(e) }),
  });
  const remove = useMutation({
    mutationFn: (name: string) => api<BackupListing>(`/system/backups/${encodeURIComponent(name)}`, { method: "DELETE" }),
    onSuccess: (listing) => {
      set(listing);
      setConfirm(null);
    },
    onError: (e) => toast.error("Couldn't delete it", { description: errorMessage(e) }),
  });
  const restore = useMutation({
    mutationFn: (what: { name: string } | { file: File }) =>
      "file" in what ? apiUpload("/system/backups/restore", what.file) : api(`/system/backups/${encodeURIComponent(what.name)}/restore`, { method: "POST" }),
    onSuccess: () => {
      setConfirm(null);
      setRestoring(true);
    },
    onError: (e) => {
      setConfirm(null);
      toast.error("That backup can't be restored", { description: errorMessage(e) });
    },
  });
  const cancel = useMutation({
    mutationFn: () => api("/system/backups/restore", { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["system", "backups"] }),
  });

  const items = data?.backups ?? [];
  const when = (item: BackupItem) => `${formatDateTime(item.created)} (${relativeTime(item.created)})`;
  return (
    <>
      {restoring && <Restarting title="Restoring the Backup" to="/system/backups" />}
      <PageHeader
        title="Backups"
        description={data ? `${items.length} on the server` : undefined}
        actions={
          <>
            <Button variant="outline" onClick={() => file.current?.click()}>
              <Upload /> Restore from a file
            </Button>
            <Button variant="outline" onClick={() => backUp.mutate()} disabled={backUp.isPending}>
              {backUp.isPending ? <Loader2 className="animate-spin" /> : <DatabaseBackup />} Back up now
            </Button>
            <Button asChild>
              <a href="/api/v1/system/backups/download" download onClick={() => setTimeout(() => qc.invalidateQueries({ queryKey: ["system", "backups"] }), 1500)}>
                <Download /> Download a backup
              </a>
            </Button>
          </>
        }
      />
      <input
        ref={file}
        type="file"
        accept=".db,.sqlite,.sqlite3,application/vnd.sqlite3,application/octet-stream"
        className="hidden"
        onChange={(e) => {
          const chosen = e.target.files?.[0];
          e.target.value = "";
          if (chosen) setConfirm({ kind: "upload", file: chosen });
        }}
      />
      <div className="flex flex-col gap-4">
        {data?.restore_pending && (
          <div className="flex items-center gap-3 rounded-xl bg-warning/12 px-4 py-3 text-sm">
            <ArchiveRestore className="size-4 shrink-0 text-warning" />
            <span className="flex-1">A backup is waiting to be restored the next time Mastarr starts.</span>
            <Button variant="outline" size="sm" onClick={() => cancel.mutate()} disabled={cancel.isPending}>
              Don't restore it
            </Button>
          </div>
        )}
        <Card>
          <CardHeader>
            <CardTitle>On the Server</CardTitle>
          </CardHeader>
          <CardContent>
            {isLoading ? (
              <div className="flex flex-col gap-2">
                {[0, 1, 2].map((i) => (
                  <Skeleton key={i} className="h-12 w-full" />
                ))}
              </div>
            ) : items.length === 0 ? (
              <EmptyState icon={DatabaseBackup} title="No Backups Yet" />
            ) : (
              <ul className="flex flex-col divide-y">
                {items.map((item) => (
                  <li key={item.name} className="flex flex-wrap items-center gap-x-4 gap-y-2 py-3 first:pt-0 last:pb-0">
                    <div className="min-w-0 flex-1">
                      <div className="flex items-center gap-2">
                        <span className="font-medium">{formatDateTime(item.created)}</span>
                        <Badge variant={item.kind === "manual" ? "default" : "secondary"}>{KIND_LABEL[item.kind]}</Badge>
                      </div>
                      <div className="mt-0.5 truncate text-xs text-muted-foreground tabular-nums">
                        {relativeTime(item.created)} · {formatBytes(item.size)} · {item.name}
                      </div>
                    </div>
                    <div className="flex items-center gap-1">
                      <Button variant="ghost" size="sm" asChild>
                        <a href={`/api/v1/system/backups/${encodeURIComponent(item.name)}/download`} download>
                          <Download /> Download
                        </a>
                      </Button>
                      <Button variant="ghost" size="sm" onClick={() => setConfirm({ kind: "restore", item })}>
                        <ArchiveRestore /> Restore
                      </Button>
                      <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" aria-label={`Delete ${item.name}`} onClick={() => setConfirm({ kind: "delete", item })}>
                        <Trash2 />
                      </Button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
        <p className="text-xs text-muted-foreground">
          Daily backups keep the last 7, ones made by hand the last 10.
        </p>
      </div>
      <ConfirmDialog
        open={confirm?.kind === "restore" || confirm?.kind === "upload"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="Restore This Backup?"
        confirmLabel="Restore and restart"
        pending={restore.isPending}
        onConfirm={() => {
          if (confirm?.kind === "restore") restore.mutate({ name: confirm.item.name });
          else if (confirm?.kind === "upload") restore.mutate({ file: confirm.file });
        }}
        description={
          confirm?.kind === "restore"
            ? `Mastarr restarts with everything as it was ${when(confirm.item)}. What changed since is replaced; the current database is kept as a backup first.`
            : confirm?.kind === "upload"
              ? `Mastarr restarts with ${confirm.file.name} (${formatBytes(confirm.file.size)}). What's there now is replaced; the current database is kept as a backup first.`
              : undefined
        }
      />
      <ConfirmDialog
        open={confirm?.kind === "delete"}
        onOpenChange={(open) => !open && setConfirm(null)}
        title="Delete This Backup?"
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => confirm?.kind === "delete" && remove.mutate(confirm.item.name)}
        description={confirm?.kind === "delete" ? `The backup from ${when(confirm.item)} is deleted for good.` : undefined}
      />
    </>
  );
}

const UPDATE_STEPS = ["git pull", "docker compose up -d --build"];

function Commands() {
  return (
    <ol className="flex flex-col gap-2">
      {UPDATE_STEPS.map((step, i) => (
        <li key={step} className="flex items-center gap-3">
          <span className="grid size-6 shrink-0 place-items-center rounded-full bg-secondary text-xs font-medium tabular-nums">{i + 1}</span>
          <code className="flex-1 rounded-lg bg-secondary px-3 py-2 text-sm font-medium">{step}</code>
          <Button
            variant="ghost"
            size="icon-sm"
            aria-label={`Copy ${step}`}
            onClick={() =>
              navigator.clipboard.writeText(step).then(
                () => toast.success("Copied"),
                () => toast.error("Couldn't copy"),
              )
            }
          >
            <Copy />
          </Button>
        </li>
      ))}
    </ol>
  );
}

export function UpdatesPage() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["system", "updates"], queryFn: () => api<UpdateStatus>("/system/updates") });
  const [repository, setRepository] = useState("");
  const [prereleases, setPrereleases] = useState(false);
  useEffect(() => {
    if (data) {
      setRepository(data.repository);
      setPrereleases(data.prereleases);
    }
  }, [data]);
  const set = (status: UpdateStatus) => qc.setQueryData(["system", "updates"], status);
  const save = useMutation({
    mutationFn: () => api<UpdateStatus>("/system/updates", { method: "PUT", body: { repository, prereleases } }),
    onSuccess: (status) => {
      set(status);
      toast.success(status.repository ? "Saved and checked" : "Saved: update checks are off");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const check = useMutation({
    mutationFn: () => api<UpdateStatus>("/system/updates/check", { method: "POST" }),
    onSuccess: set,
    onError: (e) => toast.error("Couldn't check", { description: errorMessage(e) }),
  });
  const { install, overlay } = useInstallUpdate();
  const dirty = data !== undefined && (repository.trim() !== data.repository || prereleases !== data.prereleases);

  return (
    <>
      {overlay}
      <PageHeader
        title="Updates"
        description={data ? `You have Mastarr ${data.current}` : undefined}
        actions={
          data?.repository ? (
            <Button variant="outline" onClick={() => check.mutate()} disabled={check.isPending}>
              {check.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Check now
            </Button>
          ) : undefined
        }
      />
      <div className="grid grid-cols-1 gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
        <Card>
          <CardContent className="pt-6">
            {isLoading || !data ? (
              <Skeleton className="h-32 w-full" />
            ) : data.update_available && data.latest ? (
              <div className="flex flex-col gap-4">
                <div className="flex items-start gap-3">
                  <PartyPopper className="mt-1 size-6 shrink-0 text-primary" />
                  <div className="min-w-0">
                    <p className="text-xl font-medium">Mastarr {data.latest} is {data.ready === data.latest ? "ready" : "out"}</p>
                    <p className="text-sm text-muted-foreground">
                      {data.latest_name && data.latest_name !== data.latest ? `${data.latest_name} · ` : ""}
                      {data.published_at ? `released ${relativeTime(data.published_at)}` : "released"}
                      {data.latest_url && (
                        <>
                          {" · "}
                          <a className="inline-flex items-center gap-1 text-primary hover:underline" href={data.latest_url} target="_blank" rel="noreferrer">
                            Release notes <ExternalLink className="size-3" />
                          </a>
                        </>
                      )}
                    </p>
                  </div>
                </div>
                {data.latest_notes && <p className="max-h-72 overflow-auto rounded-lg bg-secondary/60 px-4 py-3 text-sm whitespace-pre-wrap">{data.latest_notes}</p>}
                {!data.desktop ? (
                  <div className="flex flex-col gap-2">
                    <p className="text-sm font-medium">To update, in Mastarr's folder on the computer it runs on:</p>
                    <Commands />
                  </div>
                ) : data.ready ? (
                  <div className="flex flex-wrap items-center gap-3">
                    <Button onClick={() => install.mutate()} disabled={install.isPending}>
                      {install.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Restart to update
                    </Button>
                    <p className="text-sm text-muted-foreground">It takes under a minute. Your library and settings stay as they are.</p>
                  </div>
                ) : (
                  <p className="text-sm text-muted-foreground">{data.error ?? "It downloads at the next check."}</p>
                )}
              </div>
            ) : data.repository && data.checked_at && !data.error ? (
              <div className="flex items-center gap-3">
                <CheckCircle2 className="size-6 shrink-0 text-success" />
                <div>
                  <p className="font-medium">{data.latest ? "You're on the Latest Mastarr" : `No Releases in ${data.repository} Yet`}</p>
                  <p className="text-sm text-muted-foreground">Checked {relativeTime(data.checked_at)}</p>
                </div>
              </div>
            ) : data.error ? (
              <div className="flex flex-col gap-1">
                <p className="font-medium text-destructive">The Last Check Didn't Work</p>
                <p className="text-sm text-muted-foreground">{data.error}</p>
              </div>
            ) : (
              <div className="flex flex-col gap-1">
                <p className="font-medium">Update Checks Are Off</p>
              </div>
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Where Updates Come From</CardTitle>
          </CardHeader>
          <CardContent>
            <form
              className="flex flex-col gap-4"
              onSubmit={(e) => {
                e.preventDefault();
                save.mutate();
              }}
            >
              {data?.desktop ? (
                <p className="text-sm text-muted-foreground">
                  Mastarr looks for a new version as it opens and every hour (Settings › Schedules), downloads it, and tells you when it's ready.
                  {data.repository && (
                    <>
                      {" "}
                      <a className="inline-flex items-center gap-1 text-primary hover:underline" href={`https://github.com/${data.repository}/releases`} target="_blank" rel="noreferrer">
                        All versions <ExternalLink className="size-3" />
                      </a>
                    </>
                  )}
                </p>
              ) : (
              <label className="flex flex-col gap-1.5 text-sm">
                <span className="font-medium">GitHub repository</span>
                <Input value={repository} onChange={(e) => setRepository(e.target.value)} placeholder="owner/mastarr" aria-label="GitHub repository" spellCheck={false} autoComplete="off" />
                <span className="text-xs text-muted-foreground">Its releases are compared with this version. Empty turns the checks off.</span>
              </label>
              )}
              <label className="flex items-center gap-2 text-sm">
                <Checkbox checked={prereleases} onCheckedChange={(v) => setPrereleases(v === true)} />
                {data?.desktop ? "Get pre-releases too" : "Tell me about pre-releases too"}
              </label>
              <div>
                <Button type="submit" disabled={!dirty || save.isPending}>
                  {save.isPending && <Loader2 className="animate-spin" />} Save and check
                </Button>
              </div>
            </form>
          </CardContent>
        </Card>
      </div>
    </>
  );
}
