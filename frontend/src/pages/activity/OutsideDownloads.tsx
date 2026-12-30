import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link2, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Card } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { cn, formatBytes, formatEta } from "@/lib/utils";
import { TitlePicker, type Title } from "@/pages/activity/ManualImportPage";

/** A torrent added to qBittorrent by hand (in none of Mastarr's categories), still downloading (GET /queue/outside). */
interface OutsideDownload {
  download_id: string;
  title: string;
  category: string | null;
  size: number;
  progress: number;
  state: string;
  eta: number;
  parsed: { title: string | null; year: number | null } | null;
  suggestion: { id: number; title: string; year: number } | null;
}

const OUTSIDE_KEY = ["queue", "outside"];

/** The queue page's downloads added by hand: each can be paired with a library movie before it's done, then Mastarr
 * tracks it and imports it into that movie (movies only; the server refuses a pairing whose title doesn't read as
 * the movie). */
export function OutsideDownloads() {
  const { data } = useQuery({ queryKey: OUTSIDE_KEY, queryFn: () => api<OutsideDownload[]>("/queue/outside"), refetchInterval: 30_000, retry: false });
  const [pairing, setPairing] = useState<OutsideDownload | null>(null);
  if (!data?.length) return null;
  return (
    <section className="flex flex-col gap-2.5">
      <h2 className="text-lg font-medium">Added by Hand</h2>
      <Card className="divide-y overflow-hidden">
        {data.map((d) => (
          <div key={d.download_id} className="flex items-center gap-4 px-5 py-3 text-sm">
            <div className="min-w-0 flex-1">
              <div className="truncate font-medium [overflow-wrap:anywhere]" title={d.title}>
                {d.title}
              </div>
              <div className="mt-1 flex items-center gap-3 text-xs text-muted-foreground tabular-nums">
                <span className="relative h-1.5 w-28 overflow-hidden rounded-full bg-muted" aria-hidden>
                  <span className="absolute inset-y-0 left-0 rounded-full bg-info" style={{ width: `${Math.round(d.progress * 100)}%` }} />
                </span>
                <span>{Math.round(d.progress * 100)}%</span>
                <span>{formatBytes(d.size)}</span>
                {d.eta > 0 && d.eta < 8_640_000 && <span>{formatEta(d.eta)} left</span>}
                {d.category && <span>{d.category}</span>}
              </div>
            </div>
            <Button variant="outline" size="sm" onClick={() => setPairing(d)}>
              <Link2 /> Pair with a movie
            </Button>
          </div>
        ))}
      </Card>
      <PairDialog download={pairing} onClose={() => setPairing(null)} />
    </section>
  );
}

function PairDialog({ download, onClose }: { download: OutsideDownload | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [movie, setMovie] = useState<Title | null>(null);
  useEffect(() => {
    setMovie(download?.suggestion ?? null);
  }, [download]);
  const pair = useMutation({
    mutationFn: () => api<{ movie_title: string }>("/queue/pair", { body: { download_id: download?.download_id, movie_id: movie?.id } }),
    onSuccess: (result) => {
      onClose();
      toast.success(`Paired with ${result.movie_title}`, { description: download?.title });
      void qc.invalidateQueries({ queryKey: OUTSIDE_KEY });
      void qc.invalidateQueries({ queryKey: ["queue"] });
    },
    onError: (e) => toast.error("Couldn't pair it", { description: errorMessage(e) }),
  });
  return (
    <Dialog open={download !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Pair with a Movie</DialogTitle>
          <DialogDescription className="break-all">{download?.title}</DialogDescription>
        </DialogHeader>
        <TitlePicker mediaType="movie" value={movie} onChange={setMovie} />
        {download?.parsed?.title && (
          <p className={cn("text-xs text-muted-foreground")}>
            Reads as {download.parsed.title}
            {download.parsed.year ? ` (${download.parsed.year})` : ""}
          </p>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!movie || pair.isPending} onClick={() => pair.mutate()}>
            {pair.isPending ? <Loader2 className="animate-spin" /> : <Link2 />} Pair
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
