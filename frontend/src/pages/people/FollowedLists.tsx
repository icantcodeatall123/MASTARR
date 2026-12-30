import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ExternalLink, FileUp, FlaskConical, Link2, ListPlus, Loader2, Plus, RefreshCw, Save, Trash2, Unlink } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Card, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { SettingsSection, User } from "@/lib/types";
import { relativeTime } from "@/lib/utils";
import { useSettingsSection } from "@/pages/settings/SchemaForm";

/** Following > Lists: Trakt, Letterboxd, TMDB, MDBList and Simkl lists and watchlists whose titles become requests
 * (mastarr/requests/lists.py; stored with the requests settings), and IMDb exports requested once. */

interface ImportList {
  id: string;
  name: string;
  url: string;
  user_id: number | null;
  rules_user_id: number | null;
  enabled: boolean;
}

interface ListCheck {
  site: "trakt" | "letterboxd" | "tmdb" | "mdblist" | "simkl";
  description: string;
  count: number;
  items: { title: string; media_type: string }[];
}

interface OwnerStats {
  owner: string;
  synced_at: string | null;
  error: string | null;
  requested: number;
  skipped: { reason: string; label: string; count: number }[];
}

interface Draft {
  import_lists: ImportList[];
  trakt_client_id: string;
  simkl_client_id: string;
}

interface SimklPin {
  user_code: string;
  verification_url: string;
  expires_in: number;
  interval: number;
}

const MASK = "********";

/** Simkl's PIN sign-in: the code to enter at simkl.com/pin, asked about every few seconds until it's entered. */
function SimklConnect({ clientId, connected }: { clientId: string; connected: boolean }) {
  const qc = useQueryClient();
  const [pin, setPin] = useState<SimklPin | null>(null);
  const [disconnecting, setDisconnecting] = useState(false);
  const start = useMutation({
    mutationFn: () => api<SimklPin>("/importlist/simkl/pin", { method: "POST", body: { client_id: clientId } }),
    onSuccess: setPin,
    onError: (e) => toast.error("Couldn't connect Simkl", { description: errorMessage(e) }),
  });
  const disconnect = useMutation({
    mutationFn: () => api("/importlist/simkl", { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["settings", "requests"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  useEffect(() => {
    if (!pin) return;
    const until = Date.now() + pin.expires_in * 1000;
    const timer = window.setInterval(async () => {
      if (Date.now() > until) {
        setPin(null);
        return;
      }
      try {
        const { connected: done } = await api<{ connected: boolean }>(`/importlist/simkl/pin/${pin.user_code}`, { method: "POST" });
        if (done) {
          setPin(null);
          toast.success("Simkl connected");
          void qc.invalidateQueries({ queryKey: ["settings", "requests"] });
        }
      } catch {
        // try again at the next tick
      }
    }, Math.max(3, pin.interval) * 1000);
    return () => window.clearInterval(timer);
  }, [pin, qc]);
  if (pin)
    return (
      <div className="flex flex-wrap items-center gap-3 text-sm">
        <Loader2 className="size-4 animate-spin text-muted-foreground" />
        <span>
          Enter <span className="font-medium tracking-widest tabular-nums">{pin.user_code}</span> at
        </span>
        <a href={pin.verification_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium text-primary hover:underline">
          {pin.verification_url.replace(/^https?:\/\//, "")} <ExternalLink className="size-3.5" />
        </a>
        <Button variant="ghost" size="sm" onClick={() => setPin(null)}>
          Cancel
        </Button>
      </div>
    );
  return connected ? (
    <>
      <Button variant="outline" onClick={() => setDisconnecting(true)} disabled={disconnect.isPending}>
        <Unlink /> Disconnect Simkl
      </Button>
      <ConfirmDialog
        open={disconnecting}
        onOpenChange={setDisconnecting}
        title="Disconnect Simkl?"
        description="Simkl lists aren't read again until it's connected."
        confirmLabel="Disconnect"
        pending={disconnect.isPending}
        onConfirm={() => disconnect.mutate(undefined, { onSuccess: () => setDisconnecting(false) })}
      />
    </>
  ) : (
    <Button variant="outline" onClick={() => start.mutate()} disabled={!clientId.trim() || start.isPending}>
      {start.isPending ? <Loader2 className="animate-spin" /> : <Link2 />} Connect Simkl
    </Button>
  );
}

/** An IMDb list or watchlist export (IMDb's lists can't be read on a schedule), requested once as the chosen user. */
function ImdbExport({ userOptions }: { userOptions: { value: string; label: string }[] }) {
  const file = useRef<HTMLInputElement>(null);
  const [userId, setUserId] = useState("");
  const send = useMutation({
    mutationFn: async (f: File) => api<{ titles: number; requested?: number }>("/importlist/imdb", { method: "POST", body: { name: f.name.replace(/\.csv$/i, ""), csv: await f.text(), user_id: Number(userId) } }),
    onSuccess: (r) => toast.success(`${r.requested ?? 0} of ${r.titles} titles requested`),
    onError: (e) => toast.error("Couldn't read that file", { description: errorMessage(e) }),
  });
  return (
    <Card className="flex flex-wrap items-center gap-3 p-4">
      <span className="text-sm font-medium">IMDb Export</span>
      <Select aria-label="Request as" value={userId} onValueChange={setUserId} options={[{ value: "", label: "Request as…" }, ...userOptions]} />
      <input
        ref={file}
        type="file"
        accept=".csv,text/csv"
        className="hidden"
        onChange={(e) => {
          const f = e.target.files?.[0];
          if (f) send.mutate(f);
          e.target.value = "";
        }}
      />
      <Button variant="outline" className="ml-auto" disabled={!userId || send.isPending} onClick={() => file.current?.click()}>
        {send.isPending ? <Loader2 className="animate-spin" /> : <FileUp />} Upload export
      </Button>
    </Card>
  );
}

function userName(u: User): string {
  return u.display_name || u.plex_username || u.username || `User ${u.id}`;
}

function ListRow({
  list,
  clientId,
  stats,
  userOptions,
  onChange,
  onRemove,
}: {
  list: ImportList;
  clientId: string;
  stats: OwnerStats | undefined;
  userOptions: { value: string; label: string }[];
  onChange: (patch: Partial<ImportList>) => void;
  onRemove: () => void;
}) {
  const [checked, setChecked] = useState<ListCheck | null>(null);
  const check = useMutation({
    mutationFn: () => api<ListCheck>("/importlist/test", { method: "POST", body: { url: list.url, trakt_client_id: clientId } }),
    onSuccess: setChecked,
    onError: (e) => {
      setChecked(null);
      toast.error("Couldn't read that list", { description: errorMessage(e) });
    },
  });
  const skipped = stats?.skipped.reduce((n, s) => n + s.count, 0) ?? 0;
  return (
    <Card className="grid grid-cols-1 gap-2 p-4 sm:grid-cols-2">
      <Input value={list.name} onChange={(e) => onChange({ name: e.target.value })} placeholder="Name" aria-label="List name" />
      <Input
        value={list.url}
        onChange={(e) => {
          setChecked(null);
          onChange({ url: e.target.value });
        }}
        placeholder="Trakt, Letterboxd, TMDB, MDBList or Simkl address"
        aria-label="List address"
      />
      <Select aria-label="Request as" value={list.user_id ? String(list.user_id) : ""} onValueChange={(v) => onChange({ user_id: v ? Number(v) : null })} options={[{ value: "", label: "Request as…" }, ...userOptions]} />
      <Select
        aria-label="Rule set"
        value={list.rules_user_id ? String(list.rules_user_id) : ""}
        onValueChange={(v) => onChange({ rules_user_id: v ? Number(v) : null })}
        options={[{ value: "", label: "Rules of the requesting user" }, ...userOptions.map((o) => ({ ...o, label: `Rules of ${o.label}` }))]}
      />
      {(checked || stats) && (
        <p className="text-xs text-muted-foreground tabular-nums sm:col-span-2">
          {checked ? (
            <>
              <span className="font-medium text-foreground">{checked.description}</span>: {checked.count === 1 ? "1 title" : `${checked.count} titles`}
            </>
          ) : stats?.error ? (
            <span className="text-destructive">{stats.error}</span>
          ) : stats ? (
            `${stats.requested} requested${skipped ? ` · ${skipped} skipped` : ""}${stats.synced_at ? ` · ${relativeTime(stats.synced_at)}` : ""}`
          ) : null}
        </p>
      )}
      <div className="flex items-center justify-between gap-2 sm:col-span-2">
        <label className="flex items-center gap-2 text-sm">
          <Switch checked={list.enabled} onCheckedChange={(enabled) => onChange({ enabled })} /> Enabled
        </label>
        <div className="flex items-center gap-1">
          <Button variant="ghost" size="sm" onClick={() => check.mutate()} disabled={!list.url.trim() || check.isPending}>
            {check.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />} Test
          </Button>
          <Button variant="ghost" size="sm" className="text-destructive hover:text-destructive" onClick={onRemove}>
            <Trash2 /> Remove
          </Button>
        </div>
      </div>
    </Card>
  );
}

export function FollowedLists() {
  const qc = useQueryClient();
  const { data, isLoading } = useSettingsSection("requests");
  const fromData = (values: Record<string, unknown>): Draft => ({
    import_lists: (values.import_lists as ImportList[]) ?? [],
    trakt_client_id: (values.trakt_client_id as string) ?? "",
    simkl_client_id: (values.simkl_client_id as string) ?? "",
  });
  const saved = data ? fromData(data.values) : null;
  const simklConnected = data?.values.simkl_token === MASK;
  const [draft, setDraft] = useState<Draft | null>(null);
  useEffect(() => {
    if (data) setDraft(fromData(data.values));
  }, [data]);
  const { data: users = [] } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users"), staleTime: 60_000 });
  const { data: stats = [] } = useQuery({ queryKey: ["plex", "watchlist"], queryFn: () => api<OwnerStats[]>("/plex/watchlist") });
  const save = useMutation({
    mutationFn: (value: Draft) => api<SettingsSection>("/settings/requests", { method: "PUT", body: value }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", "requests"], res);
      toast.success("Lists saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const sync = useMutation({
    mutationFn: () => api("/importlist/sync", { method: "POST" }),
    onSuccess: () => {
      toast.success("Reading the lists");
      window.setTimeout(() => qc.invalidateQueries({ queryKey: ["plex", "watchlist"] }), 5000);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (isLoading || !draft || !saved) return <Skeleton className="h-48 w-full rounded-xl" />;
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved);
  const userOptions = users.map((u) => ({ value: String(u.id), label: userName(u) }));
  const setList = (i: number, patch: Partial<ImportList>) => setDraft({ ...draft, import_lists: draft.import_lists.map((l, j) => (j === i ? { ...l, ...patch } : l)) });
  const add = () => setDraft({ ...draft, import_lists: [...draft.import_lists, { id: crypto.randomUUID().slice(0, 8), name: "", url: "", user_id: null, rules_user_id: null, enabled: true }] });
  const byOwner = new Map(stats.map((s) => [s.owner, s]));

  return (
    <div className="flex max-w-4xl flex-col gap-4">
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex min-w-[260px] flex-1 flex-col gap-1.5">
          <Label htmlFor="trakt-client-id">Trakt Client ID</Label>
          <Input id="trakt-client-id" value={draft.trakt_client_id} onChange={(e) => setDraft({ ...draft, trakt_client_id: e.target.value })} autoComplete="off" spellCheck={false} />
        </div>
        <Button variant="outline" onClick={() => sync.mutate()} disabled={dirty || sync.isPending || draft.import_lists.length === 0}>
          {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Sync now
        </Button>
      </div>
      <div className="flex flex-wrap items-end gap-3">
        <div className="flex min-w-[260px] flex-1 flex-col gap-1.5">
          <Label htmlFor="simkl-client-id">Simkl Client ID</Label>
          <Input id="simkl-client-id" value={draft.simkl_client_id} onChange={(e) => setDraft({ ...draft, simkl_client_id: e.target.value })} autoComplete="off" spellCheck={false} />
        </div>
        <SimklConnect clientId={draft.simkl_client_id} connected={simklConnected} />
      </div>
      {draft.import_lists.length === 0 ? (
        <Card>
          <EmptyState icon={ListPlus} title="No Lists Yet" action={<Button onClick={add}><Plus /> Add a list</Button>} />
        </Card>
      ) : (
        <>
          {draft.import_lists.map((list, i) => (
            <ListRow
              key={list.id}
              list={list}
              clientId={draft.trakt_client_id}
              stats={byOwner.get(`list:${list.id}`)}
              userOptions={userOptions}
              onChange={(patch) => setList(i, patch)}
              onRemove={() => setDraft({ ...draft, import_lists: draft.import_lists.filter((_, j) => j !== i) })}
            />
          ))}
          <Button variant="outline" size="sm" className="w-fit" onClick={add}>
            <Plus /> Add a list
          </Button>
        </>
      )}
      <ImdbExport userOptions={userOptions} />
      <div className="flex justify-end gap-2">
        <Button variant="ghost" disabled={!dirty || save.isPending} onClick={() => setDraft(saved)}>
          Discard
        </Button>
        <Button disabled={!dirty || save.isPending} onClick={() => save.mutate(draft)}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
        </Button>
      </div>
    </div>
  );
}
