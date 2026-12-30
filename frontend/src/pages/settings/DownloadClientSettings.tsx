import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CircleCheck, Download, FlaskConical, FolderSync, Loader2, Pencil, Plus, Save, Trash2, TriangleAlert } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader, SECTIONS_GAP, Section } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, CardContent, CardHeader, CardTitle, Skeleton, Switch } from "@/components/ui/misc";
import { ApiError, api, errorMessage } from "@/lib/api";
import type {
  DownloadClient,
  DownloadClientInfo,
  DownloadClientInput,
  DownloadClientSchema,
  IndexerTestFailure,
  RemotePathMapping,
} from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { FailureList, FieldRow, failuresFrom, SchemaField } from "@/pages/settings/ProviderForm";
import { SchemaForm, type SchemaFormGroup } from "@/pages/settings/SchemaForm";
import { SeedingGoalsCard } from "@/pages/settings/SeedingGoals";

const TOOL_GROUPS: SchemaFormGroup[] = [
  {
    title: "Downloads That Aren't Going Anywhere",
    fields: ["stalled_minutes", "no_seeders_minutes", "stuck_minutes", "slow_minutes", "slow_min_speed", "skip_above_percent", "auto_remove_stalled", "remove_delete_files"],
  },
  { title: "RAR Releases", fields: ["rar_guard", "rar_search_again"] },
  { title: "Queue Order", fields: ["queue_smallest_first"] },
  { title: "Never Touch", fields: ["protected_tags"] },
];

export function useDownloadClients() {
  return useQuery({ queryKey: ["downloadclients"], queryFn: () => api<DownloadClient[]>("/downloadclient") });
}

const GROUPS: { title: string; fields: string[] }[] = [
  { title: "Connection", fields: ["host", "port", "use_ssl", "url_base", "username", "password", "api_key"] },
  { title: "Categories", fields: ["movie_category", "tv_category", "movie_imported_category", "tv_imported_category", "movie_directory", "tv_directory"] },
  { title: "New Torrents", fields: ["initial_state", "add_paused", "content_layout", "sequential_order", "first_and_last", "download_directory", "completed_directory"] },
];

const ENUM_LABELS: Record<string, Record<string, string>> = {
  initial_state: { start: "Started", force_start: "Force started", stop: "Stopped" },
  content_layout: { default: "qBittorrent's default", original: "Original", subfolder: "Create subfolder" },
};

function draftFrom(client: DownloadClient | null, schema: DownloadClientSchema): DownloadClientInput {
  if (client) {
    const { name, implementation, enable, priority, remove_completed_downloads, remove_failed_downloads, settings, tags } = client;
    return { name, implementation, enable, priority, remove_completed_downloads, remove_failed_downloads, settings: { ...settings }, tags };
  }
  return {
    name: schema.name,
    implementation: schema.implementation,
    enable: true,
    priority: 1,
    remove_completed_downloads: true,
    remove_failed_downloads: true,
    settings: { ...schema.defaults },
    tags: [],
  };
}

function ClientEditor({ schema, client, onClose }: { schema: DownloadClientSchema; client: DownloadClient | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<DownloadClientInput>(() => draftFrom(client, schema));
  const [failures, setFailures] = useState<IndexerTestFailure[]>([]);
  const [canForce, setCanForce] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const stored = client?.settings ?? {};

  useEffect(() => {
    setDraft(draftFrom(client, schema));
    setFailures([]);
    setCanForce(false);
  }, [client, schema]);

  const properties = schema.json_schema.properties;
  const fieldErrors = useMemo(() => Object.fromEntries(failures.filter((f) => f.field).map((f) => [f.field, f.message])), [failures]);
  const generalFailures = failures.filter((f) => !f.field || !(f.field in properties || f.field === "name"));

  const save = useMutation({
    mutationFn: (force: boolean) =>
      client
        ? api<DownloadClient>(`/downloadclient/${client.id}${force ? "?force_save=true" : ""}`, { method: "PUT", body: draft })
        : api<DownloadClient>(`/downloadclient${force ? "?force_save=true" : ""}`, { method: "POST", body: draft }),
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["downloadclients"] });
      qc.invalidateQueries({ queryKey: ["system", "health"] });
      toast.success(`${saved.name} saved`);
      onClose();
    },
    onError: (e) => {
      setFailures(failuresFrom(e));
      setCanForce(e instanceof ApiError && e.status === 400);
    },
  });

  const test = useMutation({
    mutationFn: () => api<IndexerTestFailure[]>("/downloadclient/test", { method: "POST", body: { ...draft, id: client?.id ?? null } }),
    onSuccess: (warnings) => {
      setFailures(warnings);
      setCanForce(false);
      if (warnings.length === 0) toast.success("Test passed", { description: "Connected and the categories are ready." });
      else toast.warning("Test passed with warnings");
    },
    onError: (e) => {
      setFailures(failuresFrom(e));
      setCanForce(false);
    },
  });

  const busy = save.isPending || test.isPending;
  const setSetting = (name: string, value: unknown) => setDraft((d) => ({ ...d, settings: { ...d.settings, [name]: value } }));
  const hasAdvanced = Object.values(properties).some((p) => p.advanced);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(false);
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col gap-6">
      <section className="flex flex-col gap-4">
        <FieldRow label="Name" htmlFor="client-name" error={fieldErrors.name}>
          <Input id="client-name" value={draft.name} onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))} className="max-w-lg" />
        </FieldRow>
        <FieldRow label="Enabled" inline>
          <Switch checked={draft.enable} onCheckedChange={(c) => setDraft((d) => ({ ...d, enable: c }))} />
        </FieldRow>
        <FieldRow label="Remove completed" inline>
          <Switch checked={draft.remove_completed_downloads} onCheckedChange={(c) => setDraft((d) => ({ ...d, remove_completed_downloads: c }))} />
        </FieldRow>
        <FieldRow label="Remove failed" inline>
          <Switch checked={draft.remove_failed_downloads} onCheckedChange={(c) => setDraft((d) => ({ ...d, remove_failed_downloads: c }))} />
        </FieldRow>
      </section>

      {GROUPS.map((group) => {
        const fields = group.fields.filter((f) => f in properties && (showAdvanced || !properties[f].advanced));
        if (fields.length === 0) return null;
        return (
          <section key={group.title} className="flex flex-col gap-4 border-t pt-5">
            <h3 className="text-xs font-medium text-muted-foreground">{group.title}</h3>
            {fields.map((name) => (
              <SchemaField
                key={name}
                id={`client-${name}`}
                prop={properties[name]}
                value={draft.settings[name]}
                stored={stored[name]}
                error={fieldErrors[name]}
                onChange={(v) => setSetting(name, v)}
                labels={ENUM_LABELS[name]}
              />
            ))}
          </section>
        );
      })}

      {hasAdvanced && (
        <label className="flex items-center gap-3 border-t pt-5 text-sm text-muted-foreground">
          <Switch checked={showAdvanced} onCheckedChange={setShowAdvanced} />
          Show advanced settings
        </label>
      )}

      <FailureList failures={generalFailures} />

      {/* -bottom-6 sticks the footer over the dialog's bottom padding instead of above it */}
      <DialogFooter className="sticky -bottom-6 -mx-6 -mb-6 flex-wrap rounded-b-xl border-t bg-popover px-6 py-4">
        <Button type="button" variant="outline" className="sm:mr-auto" disabled={busy} onClick={() => test.mutate()}>
          {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
          Test
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        {canForce && (
          <Button type="button" variant="secondary" disabled={busy} onClick={() => save.mutate(true)}>
            Save anyway
          </Button>
        )}
        <Button type="submit" disabled={busy || !draft.name.trim()}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
          Save
        </Button>
      </DialogFooter>
    </form>
  );
}

function StatusBadge({ client }: { client: DownloadClient }) {
  if (!client.enable) return <Badge variant="secondary">Disabled</Badge>;
  const status = client.status;
  const till = status?.disabled_till;
  if (till && new Date(till).getTime() > Date.now()) {
    return (
      <Tooltip content={status?.last_failure_message ?? "Recent failures"}>
        <Badge variant="warning" className="cursor-default">
          <TriangleAlert className="size-3" />
          Paused {relativeTime(till).replace(/^in /, "for ")}
        </Badge>
      </Tooltip>
    );
  }
  return (
    <Badge variant="success">
      <CircleCheck className="size-3" />
      Connected
    </Badge>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 truncate text-sm font-medium">{children}</dd>
    </div>
  );
}

function ClientCard({ client, kind, onEdit, onDelete }: { client: DownloadClient; kind: string; onEdit: () => void; onDelete: () => void }) {
  const qc = useQueryClient();
  const s = client.settings;
  const info = useQuery({
    queryKey: ["downloadclients", client.id, "info"],
    queryFn: () => api<DownloadClientInfo>(`/downloadclient/${client.id}/info`),
    enabled: client.enable,
    retry: false,
    staleTime: 60_000,
  });
  const test = useMutation({
    mutationFn: () => api<IndexerTestFailure[]>("/downloadclient/test", { method: "POST", body: { ...client, id: client.id } }),
    onSuccess: (warnings) => {
      toast.success(`${client.name}: test passed`, { description: warnings.map((w) => w.message).join(" ") || undefined });
      qc.invalidateQueries({ queryKey: ["downloadclients"] });
    },
    onError: (e) => {
      toast.error(`${client.name}: test failed`, { description: failuresFrom(e)[0]?.message });
      qc.invalidateQueries({ queryKey: ["downloadclients"] });
    },
  });

  return (
    <Card className={cn("flex flex-col gap-5 p-5", !client.enable && "opacity-70")}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-base font-medium">{client.name}</h3>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {info.data ? `${kind} ${info.data.version}` : kind} · {String(s.use_ssl ? "https" : "http")}://{String(s.host)}:{String(s.port)}
            {s.url_base ? String(s.url_base) : ""}
          </p>
        </div>
        <StatusBadge client={client} />
      </div>
      <dl className="grid grid-cols-1 gap-4 sm:grid-cols-3">
        <Fact label="Movie category">{String(s.movie_category || "None")}</Fact>
        <Fact label="TV category">{String(s.tv_category || "None")}</Fact>
        <Fact label="New torrents">{s.initial_state !== undefined ? (ENUM_LABELS.initial_state[String(s.initial_state)] ?? String(s.initial_state)) : s.add_paused ? "Paused" : "Started"}</Fact>
      </dl>
      {info.data && info.data.output_root_folders.length > 0 && (
        <div className="rounded-lg bg-muted/60 px-3 py-2.5 text-xs text-muted-foreground">
          Downloads land in{" "}
          {info.data.output_root_folders.map((p, i) => (
            <span key={p}>
              {i > 0 && " and "}
              <code className="tabular-nums text-foreground">{p}</code>
            </span>
          ))}{" "}
          as Mastarr sees it.
          {info.data.removes_completed_downloads && <span className="mt-1 block text-warning">{kind} removes torrents at its share ratio limit, which breaks importing.</span>}
        </div>
      )}
      {info.isError && client.enable && <p className="text-xs text-destructive">{errorMessage(info.error)}</p>}
      {client.status?.last_failure_message && client.status.escalation_level > 0 && (
        <p className="text-xs text-muted-foreground">
          Last failure {relativeTime(client.status.most_recent_failure)}: {client.status.last_failure_message}
        </p>
      )}
      <div className="flex items-center gap-1 border-t pt-3">
        <Button variant="ghost" size="sm" onClick={() => test.mutate()} disabled={test.isPending}>
          {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
          Test
        </Button>
        <Button variant="ghost" size="sm" onClick={onEdit}>
          <Pencil />
          Edit
        </Button>
        <Button variant="ghost" size="icon-sm" className="ml-auto text-muted-foreground hover:text-destructive" onClick={onDelete} aria-label={`Delete ${client.name}`}>
          <Trash2 />
        </Button>
      </div>
    </Card>
  );
}

// -- remote path mappings --------------------------------------------------------------------------

function MappingDialog({ mapping, defaultHost, open, onOpenChange }: { mapping: RemotePathMapping | null; defaultHost: string; open: boolean; onOpenChange: (o: boolean) => void }) {
  const qc = useQueryClient();
  const [host, setHost] = useState("");
  const [remote, setRemote] = useState("");
  const [local, setLocal] = useState("");
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    if (open) {
      setHost(mapping?.host ?? defaultHost);
      setRemote(mapping?.remote_path ?? "");
      setLocal(mapping?.local_path ?? "");
      setError(null);
    }
  }, [open, mapping, defaultHost]);

  const save = useMutation({
    mutationFn: () =>
      mapping
        ? api<RemotePathMapping>(`/remotepathmapping/${mapping.id}`, { method: "PUT", body: { host, remote_path: remote, local_path: local } })
        : api<RemotePathMapping>("/remotepathmapping", { method: "POST", body: { host, remote_path: remote, local_path: local } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["remotepathmappings"] });
      toast.success("Remote path mapping saved");
      onOpenChange(false);
    },
    onError: (e) => setError(failuresFrom(e)[0]?.message ?? errorMessage(e)),
  });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-xl">
        <DialogHeader>
          <DialogTitle>{mapping ? "Edit Remote Path Mapping" : "Add Remote Path Mapping"}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-4"
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
        >
          <FieldRow label="Host" htmlFor="rpm-host">
            <Input id="rpm-host" value={host} onChange={(e) => setHost(e.target.value)} />
          </FieldRow>
          <FieldRow label="Remote path" htmlFor="rpm-remote">
            <Input id="rpm-remote" value={remote} onChange={(e) => setRemote(e.target.value)} className="tabular-nums text-[13px]" />
          </FieldRow>
          <FieldRow label="Local path" htmlFor="rpm-local">
            <Input id="rpm-local" value={local} onChange={(e) => setLocal(e.target.value)} className="tabular-nums text-[13px]" />
          </FieldRow>
          {error && <FailureList failures={[{ field: "", message: error, is_warning: false }]} />}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={save.isPending || !host.trim() || !remote.trim() || !local.trim()}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RemotePathMappings({ defaultHost }: { defaultHost: string }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["remotepathmappings"], queryFn: () => api<RemotePathMapping[]>("/remotepathmapping") });
  const [editing, setEditing] = useState<RemotePathMapping | null>(null);
  const [open, setOpen] = useState(false);
  const [deleting, setDeleting] = useState<RemotePathMapping | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api(`/remotepathmapping/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      qc.invalidateQueries({ queryKey: ["remotepathmappings"] });
      toast.success("Remote path mapping deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>Remote Path Mappings</CardTitle>
        </div>
        <Button
          variant="outline"
          size="sm"
          onClick={() => {
            setEditing(null);
            setOpen(true);
          }}
        >
          <Plus />
          Add mapping
        </Button>
      </CardHeader>
      <CardContent className="px-0 pb-0">
        {isLoading ? (
          <div className="px-5 pb-5">
            <Skeleton className="h-10 w-full" />
          </div>
        ) : !data?.length ? (
          <EmptyState icon={FolderSync} title="No Remote Path Mappings" className="m-5 py-8" />
        ) : (
          <ul className="divide-y border-t">
            {data.map((m) => (
              <li key={m.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3 text-sm">
                <Badge variant="secondary">{m.host}</Badge>
                <code className="tabular-nums text-[13px]">{m.remote_path}</code>
                <ArrowRight className="size-3.5 text-muted-foreground" aria-label="maps to" />
                <code className="tabular-nums text-[13px]">{m.local_path}</code>
                <span className="ml-auto flex gap-1">
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label="Edit mapping"
                    onClick={() => {
                      setEditing(m);
                      setOpen(true);
                    }}
                  >
                    <Pencil />
                  </Button>
                  <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" aria-label="Delete mapping" onClick={() => setDeleting(m)}>
                    <Trash2 />
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        )}
      </CardContent>
      <MappingDialog mapping={editing} defaultHost={defaultHost} open={open} onOpenChange={setOpen} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete This Mapping?"
        description={deleting ? `${deleting.remote_path} on ${deleting.host} will no longer map to ${deleting.local_path}.` : undefined}
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </Card>
  );
}

// -- page ------------------------------------------------------------------------------------------

export function DownloadClientSettingsPage() {
  const qc = useQueryClient();
  const { data: clients, isLoading } = useDownloadClients();
  const { data: schemas = [] } = useQuery({ queryKey: ["downloadclients", "schema"], queryFn: () => api<DownloadClientSchema[]>("/downloadclient/schema"), staleTime: Infinity });
  const [implementation, setImplementation] = useState("QBittorrent");
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<DownloadClient | null>(null);
  const [deleting, setDeleting] = useState<DownloadClient | null>(null);
  const client = clients?.[0] ?? null;
  const schemaFor = (impl: string) => schemas.find((s) => s.implementation === impl);
  const schema = schemaFor(editing?.implementation ?? implementation);
  const kind = client ? (schemaFor(client.implementation)?.name ?? client.implementation) : "";

  const remove = useMutation({
    mutationFn: (id: number) => api(`/downloadclient/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`${deleting?.name} removed`);
      setDeleting(null);
      qc.invalidateQueries({ queryKey: ["downloadclients"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const openEditor = (c: DownloadClient | null) => {
    setEditing(c);
    setEditorOpen(true);
  };

  return (
    <>
      <PageHeader title="Download Client" />

      <div className={cn("flex flex-col", SECTIONS_GAP)}>
        {isLoading ? (
          <Skeleton className="h-48 rounded-xl" />
        ) : client ? (
          <ClientCard client={client} kind={kind} onEdit={() => openEditor(client)} onDelete={() => setDeleting(client)} />
        ) : (
          <EmptyState
            icon={Download}
            title="Connect Your Torrent Client"
            action={
              <Button onClick={() => openEditor(null)} disabled={!schemas.length}>
                <Plus />
                Set up a download client
              </Button>
            }
          />
        )}

        <Section title="Download Handling">
          <SchemaForm
            sectionKey="downloads"
            groups={[
              { title: "Queue", fields: ["queue_poll_interval"] },
              { title: "Speed Schedule", fields: ["speed_schedule", "speed_schedule_start", "speed_schedule_end", "speed_schedule_days", "slow_download_kbps", "slow_upload_kbps"] },
              {
                title: "Completed Download Handling",
                fields: ["enable_completed_download_handling"],
              },
              {
                title: "Failed Download Handling",
                fields: ["auto_redownload_failed", "auto_redownload_failed_from_interactive_search"],
              },
            ]}
          />
        </Section>

        {client?.implementation === "QBittorrent" && <SeedingGoalsCard />}

        <Section title="Torrent Tools">
          <SchemaForm sectionKey="torrent_tools" groups={TOOL_GROUPS} />
        </Section>

        <Section title="Paths" icon={FolderSync}>
          <RemotePathMappings defaultHost={String(client?.settings.host ?? "")} />
        </Section>
      </div>

      {schema && (
        <Dialog open={editorOpen} onOpenChange={setEditorOpen}>
          <DialogContent aria-describedby={undefined} className="max-h-[92dvh] overflow-y-auto sm:max-w-3xl">
            <DialogHeader>
              <DialogTitle>{editing ? `Edit ${editing.name}` : `Set up ${schema.name}`}</DialogTitle>
            </DialogHeader>
            {!editing && (
              <div className="flex flex-wrap gap-1.5" role="radiogroup" aria-label="Torrent client">
                {schemas.map((s) => (
                  <Button key={s.implementation} type="button" size="sm" role="radio" aria-checked={s.implementation === implementation} variant={s.implementation === implementation ? "default" : "outline"} onClick={() => setImplementation(s.implementation)}>
                    {s.name}
                  </Button>
                ))}
              </div>
            )}
            <ClientEditor key={schema.implementation} schema={schema} client={editing} onClose={() => setEditorOpen(false)} />
          </DialogContent>
        </Dialog>
      )}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Remove ${deleting?.name}?`}
        description="Mastarr stops sending grabs to it. Torrents already in qBittorrent are not touched."
        confirmLabel="Remove"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </>
  );
}
