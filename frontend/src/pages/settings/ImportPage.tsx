import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, CircleAlert, FolderOpen, Import, Loader2, Plus, ScanSearch, Trash2 } from "lucide-react";
import { type FormEvent, useMemo, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Checkbox, Label } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCommands } from "@/lib/movies";
import { cn } from "@/lib/utils";
import { FolderBrowserDialog } from "@/pages/movies/MovieDialogs";

type App = "radarr" | "sonarr";
interface Mapping {
  source: string;
  target: string;
}
interface Action {
  name?: string;
  label?: string;
  source?: string;
  target?: string;
  action: string;
  message?: string;
}
interface PreviewItem {
  /** Sonarr series without a TMDB id are looked up by their TVDB id during the import. */
  tmdb_id: number | null;
  tvdb_id?: number | null;
  title: string;
  year: number;
  path: string;
  target: string | null;
  has_file: boolean;
  quality: string | null;
  status: "ready" | "file_missing" | "unreachable" | "exists";
}
interface Preview {
  app: App;
  tags: Action[];
  formats: Action[];
  profiles: Action[];
  root_folders: Action[];
  suggested_mappings: Mapping[];
  items: PreviewItem[];
  counts: Partial<Record<PreviewItem["status"], number>>;
}
export interface ImportProgress {
  token: string;
  stage: string;
  done: number;
  total: number;
}

const STATUS: Record<PreviewItem["status"], { label: string; variant: "success" | "warning" | "destructive" | "secondary"; hint: string }> = {
  ready: { label: "Ready", variant: "success", hint: "Imported with files" },
  file_missing: { label: "File not found", variant: "warning", hint: "Imported, then scanned" },
  unreachable: { label: "Unreachable", variant: "destructive", hint: "Needs a path mapping" },
  exists: { label: "Already here", variant: "secondary", hint: "Skipped" },
};

const ACTION_VARIANT: Record<string, "success" | "info" | "secondary" | "destructive"> = { create: "success", replace: "info", existing: "secondary", unreachable: "destructive", error: "destructive" };

function ActionList({ title, items, describe }: { title: string; items: Action[]; describe: (a: Action) => string }) {
  if (items.length === 0) return null;
  return (
    <div>
      <h3 className="mb-2 text-sm font-medium">{title}</h3>
      <ul className="flex flex-col gap-1.5 text-sm">
        {items.map((a, i) => (
          <li key={i} className="flex items-start gap-2">
            <Badge variant={ACTION_VARIANT[a.action] ?? "secondary"} className="mt-0.5 shrink-0 px-1.5 py-0 text-[10px] capitalize">
              {a.action}
            </Badge>
            <span className="min-w-0 [overflow-wrap:anywhere]">
              {describe(a)}
              {a.message && <span className="block text-xs text-destructive">{a.message}</span>}
            </span>
          </li>
        ))}
      </ul>
    </div>
  );
}

function MappingRows({ value, onChange }: { value: Mapping[]; onChange: (v: Mapping[]) => void }) {
  const [browsing, setBrowsing] = useState<number | null>(null);
  const set = (i: number, patch: Partial<Mapping>) => onChange(value.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  return (
    <div className="flex flex-col gap-2">
      {value.map((m, i) => (
        <div key={i} className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_auto] items-center gap-2">
          <Input value={m.source} onChange={(e) => set(i, { source: e.target.value })} placeholder="/movies" className="tabular-nums text-[13px]" aria-label="Path in the app" />
          <ArrowRight className="size-4 text-muted-foreground" />
          <Input value={m.target} onChange={(e) => set(i, { target: e.target.value })} placeholder="/data/media/movies" className="tabular-nums text-[13px]" aria-label="Same folder in Mastarr" />
          <Button type="button" variant="outline" size="icon" onClick={() => setBrowsing(i)} aria-label="Browse">
            <FolderOpen />
          </Button>
          <Button type="button" variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => onChange(value.filter((_, j) => j !== i))} aria-label="Remove mapping">
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button type="button" variant="ghost" size="sm" className="w-fit" onClick={() => onChange([...value, { source: "", target: "" }])}>
        <Plus /> Add mapping
      </Button>
      <FolderBrowserDialog
        open={browsing !== null}
        onOpenChange={(o) => !o && setBrowsing(null)}
        initialPath={browsing !== null ? value[browsing]?.target : ""}
        title="Folder as Mastarr sees it"
        onSelect={(p) => browsing !== null && set(browsing, { target: p })}
      />
    </div>
  );
}

export function ImportSettingsPage() {
  const qc = useQueryClient();
  const [app, setApp] = useState<App>("radarr");
  const [url, setUrl] = useState("");
  const [apiKey, setApiKey] = useState("");
  const [mappings, setMappings] = useState<Mapping[]>([]);
  const [options, setOptions] = useState({ history: true, blocklist: true, settings: true });
  const [statusFilter, setStatusFilter] = useState("all");
  const [running, setRunning] = useState<{ token: string; commandId: number } | null>(null);
  const connection = { app, url, api_key: apiKey, path_mappings: mappings };

  const preview = useMutation({
    mutationFn: () => api<Preview>("/arrimport/preview", { body: connection }),
    onSuccess: (data) => {
      if (mappings.length === 0 && data.suggested_mappings.length > 0) setMappings(data.suggested_mappings);
    },
  });
  const run = useMutation({
    mutationFn: () => api<{ token: string; command: { id: number } }>("/arrimport/run", { body: { ...connection, ...options } }),
    onSuccess: (r) => setRunning({ token: r.token, commandId: r.command.id }),
    onError: (e) => toast.error("Import failed to start", { description: errorMessage(e) }),
  });
  const { data: commands = [] } = useCommands();
  const { data: progress } = useQuery<ImportProgress | null>({ queryKey: ["arrimport", "progress"], queryFn: () => null, staleTime: Infinity });
  const command = running ? commands.find((c) => c.id === running.commandId) : undefined;
  const finished = command?.status === "completed" || command?.status === "failed";
  const live = progress && running && progress.token === running.token ? progress : null;

  const shown = useMemo(() => (preview.data?.items ?? []).filter((m) => statusFilter === "all" || m.status === statusFilter), [preview.data, statusFilter]);
  const importable = (preview.data?.counts.ready ?? 0) + (preview.data?.counts.file_missing ?? 0);
  const [noun, plural, base] = app === "radarr" ? ["movie", "movies", "/movies"] : ["series", "series", "/tv"];

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setRunning(null);
    preview.mutate();
  };

  return (
    <>
      <PageHeader title="Import from Arr" />
      <div className="flex max-w-5xl flex-col gap-6">
        <Card>
          <CardHeader>
            <Tabs
              value={app}
              onValueChange={(v) => {
                setApp(v as App);
                setMappings([]);
                setRunning(null);
                preview.reset();
              }}
            >
              <TabsList>
                <TabsTrigger value="radarr">Radarr</TabsTrigger>
                <TabsTrigger value="sonarr">Sonarr</TabsTrigger>
              </TabsList>
            </Tabs>
          </CardHeader>
          <CardContent>
            <form onSubmit={submit} className="flex flex-col gap-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="arr-url">URL</Label>
                  <Input id="arr-url" value={url} onChange={(e) => setUrl(e.target.value)} placeholder={app === "radarr" ? "http://radarr:7878" : "http://sonarr:8989"} />
                </div>
                <div className="flex flex-col gap-1.5">
                  <Label htmlFor="arr-key">API key</Label>
                  <Input id="arr-key" type="password" autoComplete="off" value={apiKey} onChange={(e) => setApiKey(e.target.value)} />
                </div>
              </div>
              <div className="flex flex-col gap-1.5">
                <Label>Path mappings</Label>
                <MappingRows value={mappings} onChange={setMappings} />
              </div>
              {preview.error && <p className="text-sm text-destructive">{errorMessage(preview.error)}</p>}
              <Button type="submit" className="w-fit" disabled={!url.trim() || !apiKey.trim() || preview.isPending}>
                {preview.isPending ? <Loader2 className="animate-spin" /> : <ScanSearch />}
                {preview.data ? "Preview again" : "Connect and preview"}
              </Button>
            </form>
          </CardContent>
        </Card>

        {preview.data && (
          <>
            <Card>
              <CardHeader>
                <CardTitle>What Comes Over</CardTitle>
                <CardDescription>Nothing has been changed yet. Profiles with the same name as Mastarr's are replaced with {app === "radarr" ? "Radarr" : "Sonarr"}'s.</CardDescription>
              </CardHeader>
              <CardContent className="grid grid-cols-1 gap-6 md:grid-cols-2">
                <ActionList title="Quality profiles" items={preview.data.profiles} describe={(a) => a.name ?? ""} />
                <ActionList title="Tags" items={preview.data.tags} describe={(a) => a.label ?? ""} />
                <ActionList title="Root folders" items={preview.data.root_folders} describe={(a) => (a.source === a.target ? (a.target ?? "") : `${a.source} → ${a.target}`)} />
              </CardContent>
            </Card>

            <Card className="overflow-hidden">
              <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3 sm:px-5">
                <span className="text-sm font-medium">
                  {preview.data.items.length} {preview.data.items.length === 1 ? noun : plural}
                </span>
                {(Object.keys(STATUS) as PreviewItem["status"][]).map((s) =>
                  preview.data.counts[s] ? (
                    <Badge key={s} variant={STATUS[s].variant} className="px-1.5 py-0 text-[10px]">
                      {preview.data.counts[s]} {STATUS[s].label.toLowerCase()}
                    </Badge>
                  ) : null,
                )}
                <Select
                  aria-label="Show"
                  value={statusFilter}
                  onValueChange={setStatusFilter}
                  options={[{ value: "all", label: "All" }, ...(Object.keys(STATUS) as PreviewItem["status"][]).map((s) => ({ value: s, label: STATUS[s].label }))]}
                  className="ml-auto h-8"
                />
              </div>
              <div className="max-h-[28rem] overflow-y-auto">
                {shown.map((m) => (
                  <div key={m.path} className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-4 py-2.5 text-sm last:border-b-0 sm:px-5">
                    <span className="min-w-0 flex-1 font-medium">
                      {m.title} <span className="text-muted-foreground">({m.year})</span>
                      <span className="block truncate tabular-nums text-[11px] font-normal text-muted-foreground" title={m.target ?? m.path}>
                        {m.target ?? m.path}
                      </span>
                    </span>
                    {m.quality && <span className="text-xs text-muted-foreground">{m.quality}</span>}
                    <Badge variant={STATUS[m.status].variant} className="px-1.5 py-0 text-[10px]" title={STATUS[m.status].hint}>
                      {STATUS[m.status].label}
                    </Badge>
                  </div>
                ))}
              </div>
            </Card>

            <Card className="p-4 sm:p-5">
              <div className="flex flex-wrap items-center gap-x-5 gap-y-2">
                {(
                  [
                    ["history", "History"],
                    ["blocklist", "Blocklist"],
                    ["settings", "Naming and media management settings"],
                  ] as const
                ).map(([key, label]) => (
                  <label key={key} className="flex items-center gap-2 text-sm">
                    <Checkbox checked={options[key]} onCheckedChange={(on) => setOptions({ ...options, [key]: on === true })} />
                    {label}
                  </label>
                ))}
                <Button className="ml-auto" disabled={importable === 0 || run.isPending || (running !== null && !finished)} onClick={() => run.mutate()}>
                  {run.isPending || (running && !finished) ? <Loader2 className="animate-spin" /> : <Import />}
                  Import {importable} {importable === 1 ? noun : plural}
                </Button>
              </div>
              {running && (
                <div className="mt-4 flex flex-col gap-2 border-t pt-4 text-sm">
                  {!finished && (
                    <>
                      <div className="flex justify-between text-xs text-muted-foreground">
                        <span className="capitalize">{live?.stage ?? "starting"}</span>
                        {live && live.total > 1 && <span className="tabular-nums">{live.done} / {live.total}</span>}
                      </div>
                      <div className="h-1.5 w-full overflow-hidden rounded-full bg-muted">
                        <div className="h-full bg-primary transition-[width]" style={{ width: `${live && live.total ? Math.round((live.done / live.total) * 100) : 5}%` }} />
                      </div>
                    </>
                  )}
                  {finished && (
                    <p className={cn("flex items-start gap-2", command?.status === "failed" && "text-destructive")}>
                      {command?.status === "failed" && <CircleAlert className="mt-0.5 size-4 shrink-0" />}
                      <span>
                        {command?.message}{" "}
                        {command?.status === "completed" && (
                          <Link
                            to={base}
                            className="font-medium text-primary hover:underline"
                            onClick={() => qc.invalidateQueries({ queryKey: [app === "radarr" ? "movies" : "series"] })}
                          >
                            View {plural}
                          </Link>
                        )}
                      </span>
                    </p>
                  )}
                </div>
              )}
            </Card>
          </>
        )}
      </div>
    </>
  );
}
