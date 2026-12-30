import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Bookmark, CircleAlert, FolderOpen, Library, Link2, Loader2, Plus, RefreshCw, ScanSearch, Server, Trash2, Unlink } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardHeader, CardTitle, Label, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { plexPopup } from "@/lib/plexAuth";
import type { PlexScanStatus, PlexServerDevice, PlexSettingsData, WatchlistStat } from "@/lib/types";
import { cn, formatDateTime, relativeTime } from "@/lib/utils";
import { FolderBrowserDialog } from "@/pages/movies/MovieDialogs";

const SETTINGS_KEY = ["plex", "settings"] as const;

function usePlexSettings() {
  return useQuery({ queryKey: SETTINGS_KEY, queryFn: () => api<PlexSettingsData>("/plex/settings") });
}

/** Links the admin's Plex account (POST /plex/link, then polling until Plex has the token). */
export function useLinkPlex(onLinked: () => void) {
  const [pending, setPending] = useState(false);
  const start = async () => {
    setPending(true);
    try {
      const result = await plexPopup(
        () => api<{ id: number; auth_url: string }>("/plex/link", { body: {} }),
        async (id) => {
          const r = await api<{ linked: boolean; username?: string }>(`/plex/link/${id}`);
          return r.linked ? r : null;
        },
      );
      if (result) {
        toast.success(`Linked Plex account ${result.username}`);
        onLinked();
      }
    } catch (e) {
      toast.error("Plex sign-in failed", { description: errorMessage(e) });
    } finally {
      setPending(false);
    }
  };
  return { start, pending };
}

function AccountCard({ data }: { data: PlexSettingsData }) {
  const qc = useQueryClient();
  const [confirm, setConfirm] = useState(false);
  const refresh = () => qc.invalidateQueries({ queryKey: SETTINGS_KEY });
  const link = useLinkPlex(refresh);
  const unlink = useMutation({
    mutationFn: () => api("/plex/link", { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(false);
      refresh();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Plex Account</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-wrap items-center gap-3">
        {data.account ? (
          <>
            {data.account.avatar ? <img src={data.account.avatar} alt="" className="size-9 rounded-full" /> : <span className="size-9 rounded-full bg-muted" />}
            <div className="min-w-0 flex-1">
              <div className="font-medium">{data.account.username}</div>
              {data.account.email && <div className="text-xs text-muted-foreground">{data.account.email}</div>}
            </div>
            <Button variant="outline" onClick={() => setConfirm(true)}>
              <Unlink /> Unlink
            </Button>
          </>
        ) : (
          <Button onClick={link.start} disabled={link.pending} className="bg-[#e5a00d] text-black hover:bg-[#f0b429]">
            {link.pending ? <Loader2 className="animate-spin" /> : <Link2 />} Sign in with Plex
          </Button>
        )}
      </CardContent>
      <ConfirmDialog
        open={confirm}
        onOpenChange={setConfirm}
        title="Unlink the Plex Account?"
        description="Availability scans and library updates stop until an account is linked again."
        confirmLabel="Unlink"
        pending={unlink.isPending}
        onConfirm={() => unlink.mutate()}
      />
    </Card>
  );
}

function ServerCard({ data }: { data: PlexSettingsData }) {
  const qc = useQueryClient();
  const [override, setOverride] = useState(data.url_override);
  useEffect(() => setOverride(data.url_override), [data.url_override]);
  const servers = useQuery({ queryKey: ["plex", "servers"], queryFn: () => api<PlexServerDevice[]>("/plex/servers"), enabled: false, retry: false });
  const choose = useMutation({
    mutationFn: (body: { server_url?: string; url_override?: string }) => api<PlexSettingsData>("/plex/server", { body }),
    onSuccess: (updated) => {
      qc.setQueryData(SETTINGS_KEY, updated);
      toast.success(`Connected to ${updated.name}`);
    },
    onError: (e) => toast.error("Couldn't connect to Plex", { description: errorMessage(e) }),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Server</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {data.name && (
          <div className="flex flex-wrap items-center gap-2 text-sm">
            <Server className="size-4 text-muted-foreground" />
            <span className="font-medium">{data.name}</span>
            <span className="tabular-nums text-xs text-muted-foreground">{data.url}</span>
            {data.last_error ? (
              <Badge variant="destructive" className="gap-1">
                <CircleAlert className="size-3" /> {data.last_error}
              </Badge>
            ) : (
              <Badge variant="success">Connected</Badge>
            )}
          </div>
        )}
        <div>
          <Button variant="outline" disabled={!data.account || servers.isFetching} onClick={() => servers.refetch()}>
            {servers.isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Find servers
          </Button>
          {!data.account && <p className="mt-1 text-xs text-muted-foreground">Sign in with Plex first.</p>}
          {servers.error && <p className="mt-2 text-sm text-destructive">{errorMessage(servers.error)}</p>}
        </div>
        {servers.data?.map((device) => (
          <div key={device.client_identifier} className="rounded-lg border">
            <div className="border-b px-4 py-2.5 text-sm font-medium">{device.name}</div>
            {/* local addresses first: faster, and they keep working when your internet address changes */}
            <ul className="divide-y">
              {[...device.connections].sort((a, b) => Number(b.local) - Number(a.local)).map((c) => (
                <li key={c.url} className="flex flex-wrap items-center gap-2 px-4 py-2 text-sm">
                  <span className={cn("size-2 rounded-full", c.status === 200 ? "bg-success" : "bg-destructive")} />
                  <span className="min-w-0 flex-1 truncate tabular-nums text-xs">{c.url}</span>
                  <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">
                    {c.local ? "Local" : "Remote"}
                  </Badge>
                  {c.status !== 200 && <span className="text-xs text-muted-foreground">{c.message}</span>}
                  <Button size="sm" variant={data.server_url === c.url ? "secondary" : "outline"} disabled={c.status !== 200 || choose.isPending} onClick={() => choose.mutate({ server_url: c.url })}>
                    {data.server_url === c.url ? "Selected" : "Use"}
                  </Button>
                </li>
              ))}
            </ul>
          </div>
        ))}
        <form
          className="flex flex-col gap-1.5"
          onSubmit={(e) => {
            e.preventDefault();
            choose.mutate({ url_override: override });
          }}
        >
          <Label htmlFor="plex-override">URL override</Label>
          <div className="flex gap-2">
            <Input id="plex-override" value={override} onChange={(e) => setOverride(e.target.value)} placeholder="http://plex:32400" className="tabular-nums text-[13px]" />
            <Button type="submit" variant="outline" disabled={!data.account || choose.isPending}>
              {choose.isPending && <Loader2 className="animate-spin" />} Save
            </Button>
          </div>
        </form>
      </CardContent>
    </Card>
  );
}

export function ScanStatusLine({ scan }: { scan: PlexScanStatus }) {
  if (scan.running) {
    return (
      <span className="flex items-center gap-2 text-xs text-muted-foreground">
        <Loader2 className="size-3.5 animate-spin" />
        {scan.recent_only ? "Recently added scan" : "Full scan"}: {scan.current_library ?? "…"} {scan.total ? `${scan.progress}/${scan.total}` : ""}
      </span>
    );
  }
  if (!scan.finished) return null;
  return (
    <span className="text-xs text-muted-foreground">
      Last scan {relativeTime(scan.finished)}: {scan.processed} titles, {scan.failed} without ids{scan.last_error ? ` · ${scan.last_error}` : ""}
    </span>
  );
}

function LibrariesCard({ data }: { data: PlexSettingsData }) {
  const qc = useQueryClient();
  const sync = useMutation({
    mutationFn: () => api("/plex/libraries/sync", { method: "POST" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: SETTINGS_KEY }),
    onError: (e) => toast.error("Couldn't read the libraries", { description: errorMessage(e) }),
  });
  const toggle = useMutation({
    mutationFn: ({ id, enabled }: { id: string; enabled: boolean }) => api(`/plex/libraries/${id}`, { method: "PUT", body: { enabled } }),
    onSuccess: () => qc.invalidateQueries({ queryKey: SETTINGS_KEY }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const scan = useMutation({
    mutationFn: (recent: boolean) => api<PlexScanStatus>("/plex/scan", { body: { recent } }),
    onSuccess: () => toast("Plex scan started"),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const { data: status } = useQuery({ queryKey: ["plex", "scan"], queryFn: () => api<PlexScanStatus>("/plex/scan"), initialData: data.scan, refetchInterval: (q) => (q.state.data?.running ? 2000 : false) });
  const anyEnabled = data.libraries.some((l) => l.enabled);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Libraries</CardTitle>
      </CardHeader>
      <div className="border-y">
        {!data.url ? (
          <p className="px-5 py-6 text-center text-sm text-muted-foreground">Choose a server first.</p>
        ) : data.libraries.length === 0 ? (
          <p className="px-5 py-6 text-center text-sm text-muted-foreground">No movie or TV libraries found.</p>
        ) : (
          data.libraries.map((lib) => (
            <label key={lib.id} className="flex items-center gap-3 border-b px-5 py-3 text-sm last:border-b-0">
              <Library className="size-4 text-muted-foreground" />
              <span className="min-w-0 flex-1">
                <span className="font-medium">{lib.name}</span>
                <span className="ml-2 text-xs text-muted-foreground">{lib.type === "movie" ? "Movies" : "TV"}</span>
                {lib.last_scan && <span className="block text-xs text-muted-foreground" title={formatDateTime(lib.last_scan)}>Recently added checked {relativeTime(lib.last_scan)}</span>}
              </span>
              <Switch checked={lib.enabled} onCheckedChange={(enabled) => toggle.mutate({ id: lib.id, enabled })} aria-label={`Scan ${lib.name}`} />
            </label>
          ))
        )}
      </div>
      <CardContent className="flex flex-wrap items-center gap-2 pt-4">
        <Button variant="outline" size="sm" disabled={!data.url || sync.isPending} onClick={() => sync.mutate()}>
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

function UpdatesCard({ data }: { data: PlexSettingsData }) {
  const qc = useQueryClient();
  const [mappings, setMappings] = useState(data.path_mappings);
  const [browsing, setBrowsing] = useState<number | null>(null);
  useEffect(() => setMappings(data.path_mappings), [data.path_mappings]);
  const save = useMutation({
    mutationFn: (body: Partial<Pick<PlexSettingsData, "update_library" | "path_mappings">>) => api<PlexSettingsData>("/plex/settings", { method: "PUT", body }),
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
          Update the Plex library after imports
        </label>
        <div className="flex flex-col gap-2">
          <Label>Path mappings</Label>
          {mappings.map((m, i) => (
            <div key={i} className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_auto] items-center gap-2">
              <Input value={m.source} onChange={(e) => set(i, { source: e.target.value })} placeholder="/data/media/movies" className="tabular-nums text-[13px]" aria-label="Path in Mastarr" />
              <ArrowRight className="size-4 text-muted-foreground" />
              <Input value={m.target} onChange={(e) => set(i, { target: e.target.value })} placeholder="/movies" className="tabular-nums text-[13px]" aria-label="Same folder in Plex" />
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

/** Spec: the last sync and the counts (added, skipped with reasons) per user and feed, with a reset. */
function WatchlistCard() {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["plex", "watchlist"], queryFn: () => api<WatchlistStat[]>("/plex/watchlist"), refetchInterval: 5 * 60_000 });
  const [resetting, setResetting] = useState<WatchlistStat | null>(null);
  const sync = useMutation({
    mutationFn: () => api("/plex/watchlist/sync", { method: "POST" }),
    onSuccess: () => {
      toast("Watchlist sync started");
      window.setTimeout(() => qc.invalidateQueries({ queryKey: ["plex", "watchlist"] }), 4000);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const reset = useMutation({
    mutationFn: (owner: string) => api(`/plex/watchlist/${encodeURIComponent(owner)}`, { method: "DELETE" }),
    onSuccess: () => {
      setResetting(null);
      qc.invalidateQueries({ queryKey: ["plex", "watchlist"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Card>
      <CardHeader>
        <CardTitle>Watchlist Auto-Requests</CardTitle>
      </CardHeader>
      <div className="border-y">
        {isLoading ? (
          <div className="px-5 py-4">
            <Skeleton className="h-10 w-full" />
          </div>
        ) : !data?.length ? (
          <EmptyState icon={Bookmark} title="No Watchlists Synced Yet" className="m-5 py-8" />
        ) : (
          data.map((s) => (
            <div key={s.owner} className="flex flex-wrap items-center gap-x-4 gap-y-1 border-b px-5 py-3 text-sm last:border-b-0">
              <span className="min-w-0 flex-1 font-medium">
                {s.label}
                <span className="block text-xs font-normal text-muted-foreground">
                  {s.synced_at ? `Synced ${relativeTime(s.synced_at)}` : "Not synced yet"}
                  {s.error && <span className="text-destructive"> · {s.error}</span>}
                </span>
              </span>
              <span className="text-xs text-muted-foreground">
                <span className="font-medium text-foreground">{s.requested}</span> requested
                {s.cancelled > 0 && `, ${s.cancelled} canceled`}
                {s.skipped.map((k) => (
                  <span key={k.reason}>
                    , {k.count} {k.label.toLowerCase()}
                  </span>
                ))}
              </span>
              <Button size="sm" variant="ghost" onClick={() => setResetting(s)}>
                Reset
              </Button>
            </div>
          ))
        )}
      </div>
      <CardContent className="pt-4">
        <Button variant="outline" size="sm" onClick={() => sync.mutate()} disabled={sync.isPending}>
          {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Sync now
        </Button>
      </CardContent>
      <ConfirmDialog
        open={resetting !== null}
        onOpenChange={(o) => !o && setResetting(null)}
        title={`Reset ${resetting?.label}?`}
        description="Every item on this watchlist is looked at again on the next sync. Existing requests stay."
        confirmLabel="Reset"
        destructive={false}
        pending={reset.isPending}
        onConfirm={() => resetting && reset.mutate(resetting.owner)}
      />
    </Card>
  );
}

export function PlexSettingsPage() {
  const { data, isLoading, error } = usePlexSettings();
  return (
    <>
      <PageHeader title="Plex" />
      {isLoading ? (
        <div className="flex max-w-4xl flex-col gap-6">
          <Skeleton className="h-28 w-full" />
          <Skeleton className="h-40 w-full" />
        </div>
      ) : error || !data ? (
        <p className="text-sm text-destructive">{errorMessage(error)}</p>
      ) : (
        <div className="flex max-w-4xl flex-col gap-6">
          <AccountCard data={data} />
          <ServerCard data={data} />
          <LibrariesCard data={data} />
          <UpdatesCard data={data} />
          <WatchlistCard />
        </div>
      )}
    </>
  );
}
