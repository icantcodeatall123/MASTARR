import { useMutation, useQueryClient } from "@tanstack/react-query";
import { ArchiveRestore, DatabaseBackup, Ellipsis, FolderInput, FolderOpen, Loader2, RotateCcw, Sparkles, WandSparkles } from "lucide-react";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { useState } from "react";
import { useSearchParams } from "react-router";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/menus";
import { Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { type PosterProgress, usePostersOverview } from "@/lib/posters";
import { FolderBrowserDialog } from "@/pages/movies/MovieDialogs";
import { PosterLibrary } from "@/pages/posters/PosterLibrary";
import { PosterSources } from "@/pages/posters/PosterSources";
import { PosterStyleEditor } from "@/pages/posters/PosterStyleEditor";

/** Library > Posters (mastarr/posters, after Posterizarr): textless artwork from TMDB, Fanart.tv, TheTVDB or Plex,
 * drawn with an overlay, a border and the title, kept in an asset folder and uploaded to Plex. */

const TABS = [
  { value: "library", label: "Library" },
  { value: "style", label: "Style" },
  { value: "sources", label: "Settings" },
] as const;
type Tab = (typeof TABS)[number]["value"];

type Confirm = "run" | "force" | "reset" | "restore" | null;

const CONFIRMS: Record<Exclude<Confirm, null>, { title: string; description: string; label: string; path: string; body?: object; done: string }> = {
  run: {
    title: "Make Posters for the Whole Library?",
    description: "Every title without its images gets them, in place of the artwork Plex shows now. Images you chose and titles on Plex's own artwork stay as they are.",
    label: "Make Posters",
    path: "/posters/run",
    done: "Making posters",
  },
  force: { title: "Make Every Image Again?", description: "Images you chose or uploaded are replaced too.", label: "Make Again", path: "/posters/run", body: { force: true }, done: "Making every image again" },
  reset: { title: "Put Plex's Own Artwork Back?", description: "Every title goes back to the artwork Plex chose. Mastarr's images stay in the asset folder.", label: "Put Back", path: "/posters/reset", body: {}, done: "Putting Plex's artwork back" },
  restore: { title: "Restore the Backup?", description: "The backed-up posters and backgrounds are uploaded to Plex again.", label: "Restore", path: "/posters/restore", done: "Restoring the backup" },
};

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

function ProgressLine({ progress }: { progress: PosterProgress }) {
  const share = progress.total ? Math.min(100, (progress.done / progress.total) * 100) : 0;
  return (
    <div className="mb-6 flex flex-col gap-2" role="status">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1 text-sm">
        <span className="flex min-w-0 items-center gap-2 font-medium">
          <Loader2 className="size-4 shrink-0 animate-spin text-primary" />
          <span className="truncate">
            {progress.action}
            {progress.current ? <span className="font-normal text-muted-foreground"> · {progress.current}</span> : null}
          </span>
        </span>
        <span className="text-muted-foreground tabular-nums">
          {progress.done.toLocaleString()} of {progress.total.toLocaleString()}
          {progress.made ? ` · ${progress.made.toLocaleString()} made` : ""}
          {progress.failed ? ` · ${progress.failed.toLocaleString()} failed` : ""}
        </span>
      </div>
      <div className="h-1.5 overflow-hidden rounded-full bg-muted">
        <div className="h-full rounded-full bg-action transition-[width] duration-500" style={{ width: `${share}%` }} />
      </div>
    </div>
  );
}

export function PostersPage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const tab: Tab = TABS.some((t) => t.value === params.get("tab")) ? (params.get("tab") as Tab) : "library";
  const { data } = usePostersOverview();
  const [confirm, setConfirm] = useState<Confirm>(null);
  const [importing, setImporting] = useState(false);
  const progress = data?.progress;
  const running = Boolean(progress?.running);
  const start = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: object; done: string }) => api(path, { method: "POST", body: body ?? {} }),
    onSuccess: (_, v) => {
      toast.success(v.done);
      setConfirm(null);
      setImporting(false);
      window.setTimeout(() => qc.invalidateQueries({ queryKey: ["posters", "overview"] }), 800);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const enabled = data?.enabled ?? true;
  const [turningOff, setTurningOff] = useState(false);
  const [putBack, setPutBack] = useState(false);
  const mode = useMutation({
    mutationFn: async ({ on, putBack }: { on: boolean; putBack?: boolean }) => {
      await api("/settings/posters", { method: "PUT", body: { enabled: on } });
      if (putBack) await api("/posters/reset", { method: "POST", body: {} });
    },
    onSuccess: (_, v) => {
      toast.success(v.on ? "Poster mode on" : v.putBack ? "Poster mode off, putting Plex's artwork back" : "Poster mode off");
      setTurningOff(false);
      for (const key of [["posters"], ["settings", "posters"], ["movies"], ["series"], ["wanted"], ["dashboard"]]) qc.invalidateQueries({ queryKey: key });
    },
    onError: (e) => toast.error("Couldn't change poster mode", { description: errorMessage(e) }),
  });
  const counts = data?.counts.poster;
  const seasons = data?.counts.season?.made ?? 0;
  const description = counts
    ? [plural(counts.made, "poster"), `${counts.in_plex.toLocaleString()} in Plex`, ...(seasons ? [plural(seasons, "season poster")] : [])].join(" · ")
    : undefined;

  return (
    <>
      <PageHeader
        title="Posters"
        description={description}
        actions={
          <>
            <label className="mr-2 flex items-center gap-2.5 text-sm font-medium">
              Poster mode
              <Switch
                checked={enabled}
                disabled={!data || mode.isPending}
                onCheckedChange={(on) => {
                  if (on) return mode.mutate({ on });
                  setPutBack(false);
                  setTurningOff(true);
                }}
              />
            </label>
            <Button onClick={() => setConfirm("run")} disabled={!enabled || running || start.isPending}>
              {running ? <Loader2 className="animate-spin" /> : <WandSparkles />} Make Posters
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon" aria-label="More">
                  <Ellipsis />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem disabled={!enabled || running} onSelect={() => setConfirm("force")}>
                  <Sparkles /> Make Every Image Again
                </DropdownMenuItem>
                <DropdownMenuItem disabled={running} onSelect={() => setImporting(true)}>
                  <FolderInput /> Import a Folder
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem disabled={running} onSelect={() => start.mutate({ path: "/posters/backup", done: "Backing up Plex's artwork" })}>
                  <DatabaseBackup /> Back Up Plex's Artwork
                </DropdownMenuItem>
                <DropdownMenuItem disabled={running} onSelect={() => setConfirm("restore")}>
                  <ArchiveRestore /> Restore the Backup
                </DropdownMenuItem>
                <DropdownMenuSeparator />
                <DropdownMenuItem disabled={running} onSelect={() => setConfirm("reset")}>
                  <RotateCcw /> Put Plex's Own Back
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />
      {progress?.running && <ProgressLine progress={progress} />}
      <Tabs value={tab} onValueChange={(v) => setParams(v === "library" ? {} : { tab: v }, { replace: true })}>
        <TabsList className="mb-6" aria-label="Posters">
          {TABS.map((t) => (
            <TabsTrigger key={t.value} value={t.value}>
              {t.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      {tab === "library" ? <PosterLibrary /> : tab === "style" ? <PosterStyleEditor /> : <PosterSources />}
      {confirm && (
        <ConfirmDialog
          open
          onOpenChange={(o) => !o && setConfirm(null)}
          title={CONFIRMS[confirm].title}
          description={CONFIRMS[confirm].description}
          confirmLabel={CONFIRMS[confirm].label}
          destructive={confirm === "force" || confirm === "reset"}
          pending={start.isPending}
          onConfirm={() => start.mutate({ path: CONFIRMS[confirm].path, body: CONFIRMS[confirm].body, done: CONFIRMS[confirm].done })}
        />
      )}
      <ConfirmDialog
        open={turningOff}
        onOpenChange={setTurningOff}
        title="Turn Poster Mode Off?"
        description="Nothing is made or uploaded by itself, and the Movies and TV pages show the usual posters."
        confirmLabel="Turn off"
        destructive={false}
        pending={mode.isPending}
        onConfirm={() => mode.mutate({ on: false, putBack })}
      >
        <label className="flex items-center gap-2.5 text-sm">
          <Switch checked={putBack} onCheckedChange={setPutBack} />
          <span>Put Plex's own artwork back too</span>
        </label>
      </ConfirmDialog>
      <ImportDialog open={importing} onOpenChange={setImporting} pending={start.isPending} onImport={(body) => start.mutate({ path: "/posters/import", body, done: "Importing posters" })} />
    </>
  );
}

/** Posterizarr's manual asset folder: ready-made images (Kometa's or Posterizarr's folders, ThePosterDB sets) matched
 * to library titles by name and kept like images picked by hand. */
function ImportDialog({ open, onOpenChange, pending, onImport }: { open: boolean; onOpenChange: (open: boolean) => void; pending: boolean; onImport: (body: { path: string; styled: boolean }) => void }) {
  const [folder, setFolder] = useState("");
  const [styled, setStyled] = useState(false);
  const [browsing, setBrowsing] = useState(false);
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Import a Folder"
      confirmLabel="Import"
      destructive={false}
      pending={pending}
      onConfirm={() => folder.trim() && onImport({ path: folder.trim(), styled })}
    >
      <div className="flex flex-col gap-3">
        <div className="flex gap-2">
          <Input value={folder} onChange={(e) => setFolder(e.target.value)} placeholder="M:\Posters" aria-label="Folder" className="tabular-nums text-[13px]" />
          <Button type="button" variant="outline" onClick={() => setBrowsing(true)}>
            <FolderOpen /> Browse
          </Button>
        </div>
        <label className="flex items-center gap-2.5 text-sm">
          <Switch checked={styled} onCheckedChange={setStyled} aria-label="Add the style" />
          <span>Add the style</span>
        </label>
      </div>
      <FolderBrowserDialog open={browsing} onOpenChange={setBrowsing} initialPath={folder} title="Folder of posters" onSelect={setFolder} />
    </ConfirmDialog>
  );
}
