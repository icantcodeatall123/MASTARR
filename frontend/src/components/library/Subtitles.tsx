import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Captions, Download, ExternalLink, Loader2, SearchCheck, X } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { type CommandRequest, useRunCommand } from "@/lib/movies";
import type { FileSubtitles, SubtitleSearch } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";

/** A file's subtitles (mastarr.subtitles): the ones next to it and inside it, what it still wants, Get subtitles and a
 * manual search to pick one. */

const names = new Intl.DisplayNames(undefined, { type: "language" });

export function languageName(code: string | null | undefined): string {
  if (!code) return "Unknown";
  try {
    return names.of(code) ?? code;
  } catch {
    return code;
  }
}

/** Kept fresh by the "subtitles.updated" event (lib/realtime). */
function useFileSubtitles(kind: "movie" | "episode", fileId: number) {
  return useQuery({ queryKey: ["subtitles", kind, fileId], queryFn: () => api<FileSubtitles>(`/subtitles/${kind}/${fileId}`) });
}

export function SubtitlesPanel({ kind, fileId, command, className }: { kind: "movie" | "episode"; fileId: number; command: CommandRequest; className?: string }) {
  const qc = useQueryClient();
  const { data, isLoading } = useFileSubtitles(kind, fileId);
  const run = useRunCommand();
  const [searching, setSearching] = useState(false);
  const [deleting, setDeleting] = useState<FileSubtitles["external"][number] | null>(null);
  const remove = useMutation({
    mutationFn: (id: number) => api(`/subtitles/file/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["subtitles", kind, fileId] });
      void qc.invalidateQueries({ queryKey: [kind === "movie" ? "movies" : "series"] });
      toast.success("Subtitle deleted");
    },
    onError: (e) => toast.error("Couldn't delete the subtitle", { description: errorMessage(e) }),
  });
  return (
    <Card className={cn("overflow-hidden", className)}>
      <div className="flex flex-wrap items-center gap-3 border-b px-5 py-3">
        <Captions className="size-5 shrink-0 text-primary" />
        <h3 className="flex-1 font-medium">Subtitles</h3>
        <Button size="sm" variant="outline" onClick={() => setSearching(true)}>
          <SearchCheck /> Interactive search
        </Button>
        <Button size="sm" variant="outline" onClick={() => run.mutate(command)} disabled={run.isPending}>
          {run.isPending ? <Loader2 className="animate-spin" /> : <Captions />} Get subtitles
        </Button>
      </div>
      <div className="flex flex-col gap-3 px-5 py-4 text-sm">
        {isLoading || !data ? (
          <Skeleton className="h-5 w-64" />
        ) : (
          <>
            {data.external.length > 0 && (
              <div className="flex flex-wrap items-center gap-2">
                {data.external.map((s) => (
                  <span key={s.id} className={cn("inline-flex items-center gap-1.5 rounded-md bg-muted py-1 pr-1 pl-3 text-xs font-medium", !s.exists && "opacity-60")} title={s.path}>
                    {languageName(s.language)}
                    {s.tags.map((t) => (
                      <Badge key={t} variant="secondary" className="px-1 py-0 text-[9px] uppercase">
                        {t === "hi" ? "SDH" : t}
                      </Badge>
                    ))}
                    <button type="button" onClick={() => setDeleting(s)} className="rounded-sm p-0.5 text-muted-foreground hover:bg-accent hover:text-destructive" aria-label={`Delete the ${languageName(s.language)} subtitle`}>
                      <X className="size-3" />
                    </button>
                  </span>
                ))}
              </div>
            )}
            {data.embedded.length > 0 && <p className="text-muted-foreground">In the file: {data.embedded.map(languageName).join(", ")}</p>}
            {data.wanted.length > 0 ? (
              <p className="text-muted-foreground">
                Wanted:{" "}
                {data.wanted.map((code, i) => {
                  const last = data.searches[code];
                  return (
                    <span key={code}>
                      {i > 0 && ", "}
                      <span className="font-medium text-foreground">{languageName(code)}</span>
                      {last?.last_search && (
                        <span className="text-xs">
                          {" "}
                          (looked {relativeTime(last.last_search)}: {last.result})
                        </span>
                      )}
                    </span>
                  );
                })}
              </p>
            ) : (
              data.external.length === 0 && data.embedded.length === 0 && (
                <p className="text-muted-foreground">
                  No subtitle languages chosen yet:{" "}
                  <Link to="/settings/subtitles" className="font-medium text-primary hover:underline">
                    Settings › Subtitles
                  </Link>
                </p>
              )
            )}
          </>
        )}
      </div>
      <SubtitleSearchDialog kind={kind} fileId={fileId} open={searching} onOpenChange={setSearching} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title="Delete This Subtitle?"
        description={deleting?.path}
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </Card>
  );
}

/** Every subtitle the sites have for the file in your languages, scored; pick one to download it. */
export function SubtitleSearchDialog({ kind, fileId, open, onOpenChange }: { kind: "movie" | "episode"; fileId: number; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const search = useQuery({
    queryKey: ["subtitles", kind, fileId, "search"],
    queryFn: () => api<SubtitleSearch>(`/subtitles/${kind}/${fileId}/search`, { method: "POST" }),
    enabled: open,
    staleTime: 0,
    gcTime: 0,
  });
  const download = useMutation({
    mutationFn: (id: string) => api<{ path: string }>("/subtitles/download", { body: { id } }),
    onSuccess: () => {
      void qc.invalidateQueries({ queryKey: ["subtitles", kind, fileId] });
      void qc.invalidateQueries({ queryKey: [kind === "movie" ? "movies" : "series"] });
      toast.success("Subtitle saved");
    },
    onError: (e) => toast.error("Couldn't download it", { description: errorMessage(e) }),
  });
  const data = search.data;
  const paused = data?.providers.filter((p) => p.paused) ?? [];
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-4xl">
        <DialogHeader>
          <DialogTitle>Choose Subtitles</DialogTitle>
          <DialogDescription className="break-all">{data?.release ?? "Asking the subtitle sites…"}</DialogDescription>
        </DialogHeader>
        {paused.length > 0 && (
          <p className="rounded-lg bg-warning/10 px-3 py-2 text-xs text-warning">
            {paused.map((p) => `${p.label} is paused for ${p.minutes} min: ${p.reason}`).join(" · ")}
          </p>
        )}
        <div className="-mx-6 max-h-[60vh] overflow-y-auto px-6">
          {search.isLoading ? (
            <div className="flex flex-col gap-2">
              {Array.from({ length: 5 }).map((_, i) => (
                <Skeleton key={i} className="h-10 w-full" />
              ))}
            </div>
          ) : search.error ? (
            <p className="py-6 text-sm text-destructive">{errorMessage(search.error)}</p>
          ) : !data?.results.length ? (
            <p className="py-10 text-center text-sm text-muted-foreground">
              {data?.providers.length ? "None of the sites have subtitles for this file in your languages." : "No subtitle sites are switched on yet: Settings › Subtitles."}
            </p>
          ) : (
            <table className="fit-table text-sm">
              <thead className="text-xs text-muted-foreground">
                <tr className="text-left">
                  <th className="py-2 pr-3 font-medium">Language</th>
                  <th className="fill py-2 pr-3 font-medium">Release</th>
                  <th className="py-2 pr-3 font-medium">Site</th>
                  <th className="py-2 pr-3 text-right font-medium">Score</th>
                  <th className="py-2" />
                </tr>
              </thead>
              <tbody>
                {data.results.map((r) => (
                  <tr key={r.id} className="border-t align-top">
                    <td className="py-2 pr-3 whitespace-nowrap">
                      {languageName(r.language)}
                      {r.hearing_impaired && (
                        <Badge variant="secondary" className="ml-1.5 px-1 py-0 text-[9px]">
                          SDH
                        </Badge>
                      )}
                    </td>
                    <td className="fill py-2 pr-3">
                      <span className="block truncate" title={r.releases.join("\n")}>
                        {r.releases[0] || "—"}
                      </span>
                      {r.releases.length > 1 && <span className="text-xs text-muted-foreground">and {r.releases.length - 1} more</span>}
                    </td>
                    <td className="py-2 pr-3 whitespace-nowrap text-muted-foreground">
                      {r.page_link ? (
                        <a href={r.page_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 hover:text-primary">
                          {r.provider} <ExternalLink className="size-3" />
                        </a>
                      ) : (
                        r.provider
                      )}
                    </td>
                    <td className={cn("py-2 pr-3 text-right font-medium tabular-nums", r.percent >= data.minimum ? "text-success" : "text-muted-foreground")}>
                      <Tooltip content={`${r.score} points${r.downloads ? ` · ${r.downloads.toLocaleString()} downloads` : ""}`}>
                        <span className="cursor-default">{Math.round(r.percent)}%</span>
                      </Tooltip>
                    </td>
                    <td className="py-1.5 text-right">
                      <Button size="sm" variant="outline" disabled={download.isPending} onClick={() => download.mutate(r.id)}>
                        {download.isPending && download.variables === r.id ? <Loader2 className="animate-spin" /> : <Download />} Get
                      </Button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
        <p className="text-xs text-muted-foreground tabular-nums">Minimum score {data?.minimum ?? "—"}%</p>
      </DialogContent>
    </Dialog>
  );
}

/** An episode's subtitles, in a dialog from its row. */
export function EpisodeSubtitlesDialog({ fileId, seriesId, episodeId, title, open, onOpenChange }: { fileId: number; seriesId: number; episodeId: number; title: string; open: boolean; onOpenChange: (open: boolean) => void }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        {open && <SubtitlesPanel kind="episode" fileId={fileId} command={{ name: "subtitles_search", seriesId, episodeIds: [episodeId] }} />}
      </DialogContent>
    </Dialog>
  );
}
