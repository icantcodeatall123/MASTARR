import { type UseQueryResult, useQuery } from "@tanstack/react-query";
import { HardDrive } from "lucide-react";
import { Skeleton } from "@/components/ui/misc";
import { api } from "@/lib/api";
import type { MediaType } from "@/lib/types";
import { formatBytes } from "@/lib/utils";

/** What a delete gives back (`POST /library/frees`), for its confirm dialog: the titles' folders, their files only
 * (Downgrade) or some files. A file hardlinked to a download that still seeds frees nothing; the Recycle Bin frees what
 * it holds when it lets it go. */
export interface FreesBody {
  media_type: MediaType;
  ids?: number[];
  what?: "folders" | "files";
  file_ids?: number[];
}

export interface Frees {
  size: number;
  frees: number;
  /** Hardlinked elsewhere: stays on the drive. */
  linked: number;
  files: number;
  /** Paths on a drive that's offline, not measured. */
  offline: number;
  recycle_days: number;
}

export function useFrees(body: FreesBody, enabled: boolean) {
  return useQuery({ queryKey: ["frees", body], queryFn: () => api<Frees>("/library/frees", { body }), enabled, staleTime: 30_000 });
}

/** "Frees 42.1 GB", "in 7 days" when it waits in the Recycle Bin first (whole sentences, so they translate as one). */
export function freesText(f: Frees): string {
  const size = formatBytes(f.frees);
  if (f.frees === 0) return "Frees nothing";
  if (f.recycle_days <= 0) return `Frees ${size}`;
  return f.recycle_days === 1 ? `Frees ${size} in 1 day` : `Frees ${size} in ${f.recycle_days} days`;
}

/** The space a delete frees, in its confirm dialog. */
export function FreesNote({ frees }: { frees: UseQueryResult<Frees> }) {
  const { data, isLoading, isError } = frees;
  if (isError || (!isLoading && !data)) return null;
  if (data && data.size === 0 && !data.offline) return null;
  return (
    <div className="flex items-start gap-2.5 rounded-lg bg-muted/60 px-3 py-2.5 text-sm">
      <HardDrive className="mt-0.5 size-4 shrink-0 text-primary" />
      {!data ? (
        <Skeleton className="my-0.5 h-4 w-32" />
      ) : data.size === 0 ? (
        <p className="text-muted-foreground">The drive is offline.</p>
      ) : (
        <div className="min-w-0">
          <p className="font-medium tabular-nums">{freesText(data)}</p>
          {data.linked > 0 && <p className="text-xs text-muted-foreground tabular-nums">{formatBytes(data.linked)} stays: it's hardlinked to a download.</p>}
          {data.offline > 0 && <p className="text-xs text-warning">Some of it is on a drive that's offline.</p>}
        </div>
      )}
    </div>
  );
}
