import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, FolderOpen, KeyRound, Library, Loader2, Plus, RefreshCw, ScanSearch, Trash2, Unlink } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle, Label, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { authKey } from "@/lib/auth";
import type { JellyfinSettingsData, PlexScanStatus } from "@/lib/types";
import { FolderBrowserDialog } from "@/pages/movies/MovieDialogs";
import { ScanStatusLine } from "@/pages/settings/PlexSettings";

/** Settings > Jellyfin (mastarr/jellyfin): connect the server with an administrator's login (Mastarr makes its own API
 * key) or an API key, then its libraries, scans and library updates. */

const SETTINGS_KEY = ["jellyfin", "settings"] as const;

export function JellyfinMark({ className = "size-4" }: { className?: string }) {
  return (
    <svg viewBox="0 0 24 24" className={className} aria-hidden>
      <path fill="currentColor" d="M12 2c-1.8 0-7.6 10.6-6.7 12.4.9 1.8 12.5 1.8 13.4 0C19.6 12.6 13.8 2 12 2Zm4.4 11.1c-.6 1.2-8.2 1.2-8.8 0C7 11.9 10.8 5 12 5s5 6.9 4.4 8.1ZM12 8.4c-.6 0-2.5 3.5-2.2 4.1.3.6 4.1.6 4.4 0 .3-.6-1.6-4.1-2.2-4.1ZM4 17c-.4 0-.6.5-.4.8C5.4 20.6 8.5 22 12 22s6.6-1.4 8.4-4.2c.2-.3 0-.8-.4-.8H4Z" />
    </svg>
  );
}

/** Connect a server: the address and an administrator's login, or an API key. Setup uses it too. */
export function ConnectJellyfinForm({ onConnected, initialUrl = "" }: { onConnected: (data: JellyfinSettingsData) => void; initialUrl?: string }) {
  const qc = useQueryClient();
  const [url, setUrl] = useState(initialUrl);
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [withKey, setWithKey] = useState(false);
  const connect = useMutation({
    mutationFn: () => api<JellyfinSettingsData>("/jellyfin/connect", { body: withKey ? { url, api_key: apiKey } : { url, username, password } }),
    onSuccess: (data) => {
      qc.setQueryData(SETTINGS_KEY, data);
      qc.invalidateQueries({ queryKey: authKey });
      onConnected(data);
    },
  });
  const submit = (e: FormEvent) => {
    e.preventDefault();
    connect.mutate();
  };
  return (
    <form onSubmit={submit} className="flex flex-col gap-4">
      <div className="flex flex-col gap-2">
        <Label htmlFor="jellyfin-url">Server address</Label>
        <Input id="jellyfin-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder="http://host.docker.internal:8096" className="tabular-nums text-[13px]" required autoComplete="off" />
      </div>
      {withKey ? (
        <div className="flex flex-col gap-2">
          <Label htmlFor="jellyfin-key">API key</Label>
          <Input id="jellyfin-key" value={apiKey} onChange={(e) => setApiKey(e.target.value)} required autoComplete="off" />
        </div>
      ) : (
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="flex flex-col gap-2">
            <Label htmlFor="jellyfin-user">Administrator</Label>
            <Input id="jellyfin-user" value={username} onChange={(e) => setUsername(e.target.value)} placeholder="Username" autoComplete="username" required />
          </div>
          <div className="flex flex-col gap-2">
            <Label htmlFor="jellyfin-password">Password</Label>
            <Input id="jellyfin-password" type="password" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="current-password" />
          </div>
        </div>
      )}
      {connect.error && <p className="text-sm font-medium text-destructive">{errorMessage(connect.error)}</p>}
      <div className="flex flex-wrap items-center gap-2">
        <Button type="submit" disabled={connect.isPending || !url.trim()} className="bg-[#7b4fbf] text-white hover:bg-[#8a5fce]">
          {connect.isPending ? <Loader2 className="animate-spin" /> : <JellyfinMark />} Connect Jellyfin
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => setWithKey(!withKey)}>
          <KeyRound /> {withKey ? "Use an administrator's login" : "Use an API key"}
        </Button>
      </div>
    </form>
  );
}

function ServerCard({ data }: { data: JellyfinSettingsData }) {
  const qc = useQueryClient();
  const [external, setExternal] = useState(data.external_url);
  const [disconnecting, setDisconnecting] = useState(false);
  useEffect(() => setExternal(data.external_url), [data.external_url]);
  const save = useMutation({
    mutationFn: (body: Partial<JellyfinSettingsData>) => api<JellyfinSettingsData>("/jellyfin/settings", { method: "PUT", body }),
    onSuccess: (updated) => {
      qc.setQueryData(SETTINGS_KEY, updated);
      toast.success("Saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const disconnect = useMutation({
    mutationFn: () => api("/jellyfin/connect", { method: "DELETE" }),
    onSuccess: () => {
      setDisconnecting(false);
      qc.invalidateQueries({ queryKey: SETTINGS_KEY });
      qc.invalidateQueries({ queryKey: authKey });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Server</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-5">
        {data.connected ? (
          <>
            <div className="flex flex-wrap items-center gap-3">
              <span className="flex size-10 items-center justify-center rounded-full bg-[#7b4fbf]/15 text-[#7b4fbf]">
                <JellyfinMark className="size-5" />
              </span>
              <div className="min-w-0 flex-1">
                <p className="font-medium">{data.name || "Jellyfin"}</p>
                <p className="truncate text-xs text-muted-foreground tabular-nums">
                  {data.url}
                  {data.account ? ` · signed in as ${data.account.username}` : ""}
                </p>
              </div>
              <Button variant="outline" size="sm" onClick={() => setDisconnecting(true)}>
                <Unlink /> Disconnect
              </Button>
            </div>
            <form
              className="flex flex-col gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                save.mutate({ external_url: external });
              }}
            >
              <Label htmlFor="jellyfin-external">External address</Label>
              <div className="flex gap-2">
                <Input id="jellyfin-external" value={external} onChange={(e) => setExternal(e.target.value)} placeholder={data.url} className="tabular-nums text-[13px]" />
                <Button type="submit" variant="outline" disabled={save.isPending || external === data.external_url}>
                  {save.isPending && <Loader2 className="animate-spin" />} Save
                </Button>
              </div>
            </form>
          </>
        ) : (
          <ConnectJellyfinForm initialUrl={data.url} onConnected={(d) => toast.success(`Connected to ${d.name || "Jellyfin"}`)} />
        )}
        {data.last_error && <p className="text-sm font-medium text-destructive">{data.last_error}</p>}
      </CardContent>
      <ConfirmDialog
        open={disconnecting}
        onOpenChange={setDisconnecting}
        title="Disconnect Jellyfin?"
        description="Scans and library updates stop until it's connected again."
        confirmLabel="Disconnect"
        pending={disconnect.isPending}
        onConfirm={() => disconnect.mutate()}
      />
    </Card>
  );
}

function LibrariesCard({ data }: { data: JellyfinSettingsData }) {
  const qc = useQueryClient();
  const sync = useMutation({
    mutationFn: () => api("/jellyfin/libraries/sync", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: SETTINGS_KEY }),
    onError: (e) => toast.error("Couldn't read the libraries", { description: errorMessage(e) }),
  });
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api(`/jellyfin/libraries/${id}`, { method: "PUT", body: { enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: SETTINGS_KEY }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const scan = useMutation({
    mutationFn: (recent: boolean) => api<PlexScanStatus>("/jellyfin/scan", { body: { recent } }),
    onSuccess: () => toast("Jellyfin scan started"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const { data: status } = useQuery({ queryKey: ["jellyfin", "scan"], queryFn: () => api<PlexScanStatus>("/jellyfin/scan"), initialData: data.scan, refetchInterval: (q) => (q.state.data?.running ? 2000 : false) });
  const anyEnabled = data.libraries.some((l) => l.enabled);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Libraries</CardTitle>
      </CardHeader>
      <div className="border-y">
        {data.libraries.length === 0 ? (
          <p className="px-5 py-6 text-center text-sm text-muted-foreground">No movie or TV libraries found.</p>
        ) : (
          data.libraries.map((lib) => (
            <label key={lib.id} className="flex items-center gap-3 border-b px-5 py-3 text-sm last:border-b-0">
              <Library className="size-4 text-muted-foreground" />
              <span className="min-w-0 flex-1">
                <span className="font-medium">{lib.name}</span>
                <span className="ml-2 text-xs text-muted-foreground">{lib.type === "movie" ? "Movies" : "TV"}</span>
              </span>
              <Switch checked={lib.enabled} onCheckedChange={(enabled) => toggle.mutate({ id: lib.id, enabled })} aria-label={`Scan ${lib.name}`} />
            </label>
          ))
        )}
      </div>
      <CardContent className="flex flex-wrap items-center gap-2 pt-4">
        <Button variant="outline" size="sm" disabled={sync.isPending} onClick={() => sync.mutate()}>
          {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Sync libraries
        </Button>
        <Button variant="outline" size="sm" disabled={!anyEnabled || status?.running || scan.isPending} onClick={() => scan.mutate(true)}>
          <ScanSearch /> Scan recently added
        </Button>
        <Button variant="outline" size="sm" disabled={!anyEnabled || status?.running || scan.isPending} onClick={() => scan.mutate(false)}>
          <ScanSearch /> Full scan
        </Button>
        {status && <ScanStatusLine scan={status} />}
      </CardContent>
    </Card>
  );
}

function OptionsCard({ data }: { data: JellyfinSettingsData }) {
  const qc = useQueryClient();
  const [mappings, setMappings] = useState(data.path_mappings);
  const [browsing, setBrowsing] = useState<number | null>(null);
  useEffect(() => setMappings(data.path_mappings), [data.path_mappings]);
  const save = useMutation({
    mutationFn: (body: Partial<JellyfinSettingsData>) => api<JellyfinSettingsData>("/jellyfin/settings", { method: "PUT", body }),
    onSuccess: (updated) => {
      qc.setQueryData(SETTINGS_KEY, updated);
      toast.success("Saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const set = (i: number, patch: Partial<{ source: string; target: string }>) => setMappings(mappings.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  const dirty = JSON.stringify(mappings) !== JSON.stringify(data.path_mappings);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Library Updates</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        <label className="flex items-center gap-3 text-sm">
          <Switch checked={data.update_library} onCheckedChange={(update_library) => save.mutate({ update_library })} />
          Update the Jellyfin library after imports
        </label>
        <div className="flex flex-col gap-2">
          <Label>Path mappings</Label>
          {mappings.map((m, i) => (
            <div key={i} className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_auto] items-center gap-2">
              <Input value={m.source} onChange={(e) => set(i, { source: e.target.value })} placeholder="M:\Movies" className="tabular-nums text-[13px]" aria-label="Path in Mastarr" />
              <ArrowRight className="size-4 text-muted-foreground" />
              <Input value={m.target} onChange={(e) => set(i, { target: e.target.value })} placeholder="/media/movies" className="tabular-nums text-[13px]" aria-label="Same folder in Jellyfin" />
              <Button type="button" variant="outline" size="icon" onClick={() => setBrowsing(i)} aria-label="Browse">
                <FolderOpen />
              </Button>
              <Button type="button" variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => setMappings(mappings.filter((_, j) => j !== i))} aria-label="Remove mapping">
                <Trash2 />
              </Button>
            </div>
          ))}
          <div className="flex gap-2">
            <Button type="button" variant="ghost" size="sm" onClick={() => setMappings([...mappings, { source: "", target: "" }])}>
              <Plus /> Add mapping
            </Button>
            {dirty && (
              <Button size="sm" disabled={save.isPending || mappings.some((m) => !m.source.trim() || !m.target.trim())} onClick={() => save.mutate({ path_mappings: mappings })}>
                {save.isPending && <Loader2 className="animate-spin" />} Save mappings
              </Button>
            )}
          </div>
        </div>
      </CardContent>
      <FolderBrowserDialog
        open={browsing !== null}
        onOpenChange={(o) => !o && setBrowsing(null)}
        initialPath={browsing !== null ? mappings[browsing]?.source : ""}
        title="Folder as Mastarr sees it"
        onSelect={(p) => browsing !== null && set(browsing, { source: p })}
      />
    </Card>
  );
}

export function JellyfinSettingsPage() {
  const { data, isLoading } = useQuery({ queryKey: SETTINGS_KEY, queryFn: () => api<JellyfinSettingsData>("/jellyfin/settings") });
  return (
    <>
      <PageHeader title="Jellyfin" description={data?.connected ? data.name || undefined : undefined} />
      {isLoading || !data ? (
        <div className="flex max-w-3xl flex-col gap-6">
          <Skeleton className="h-40 w-full rounded-xl" />
          <Skeleton className="h-56 w-full rounded-xl" />
        </div>
      ) : (
        <div className="flex max-w-3xl flex-col gap-6">
          <ServerCard data={data} />
          {data.connected && (
            <>
              <LibrariesCard data={data} />
              <OptionsCard data={data} />
            </>
          )}
        </div>
      )}
    </>
  );
}
