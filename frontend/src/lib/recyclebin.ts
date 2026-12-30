import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** File Management > Recycle Bin: what Mastarr deleted, waiting on its own drive. */

export interface RecycledItem {
  id: number;
  deleted_at: string;
  /** When it's deleted for good (null: kept until emptied, the bin being off for new deletions). */
  expires_at: string | null;
  source: string;
  media_type: "movie" | "tv" | null;
  title_id: number | null;
  title: string;
  original_path: string;
  files: number;
  is_folder: boolean;
  size: number;
}

export interface RecycleBin {
  days: number;
  total_size: number;
  bins: { path: string; size: number }[];
  items: RecycledItem[];
}

export function useRecycleBin() {
  return useQuery({ queryKey: ["recyclebin"], queryFn: () => api<RecycleBin>("/recyclebin"), staleTime: 30_000 });
}

/** How long deletions are kept (0: the bin is off); undefined while loading. */
export function useRecycleDays(): number | undefined {
  return useRecycleBin().data?.days;
}

/** What a delete dialog says happens to the files (whole sentences, so they translate as one). */
export function recycleNote(days: number | undefined, what: "It" | "They" = "They"): string {
  if (days === undefined) return "";
  const s = days === 1 ? "" : "s";
  if (what === "It") {
    if (days <= 0) return "It is deleted for good (the Recycle Bin is off).";
    return `It goes to the Recycle Bin for ${days} day${s} first, so you can put it back.`;
  }
  if (days <= 0) return "They are deleted for good (the Recycle Bin is off).";
  return `They go to the Recycle Bin for ${days} day${s} first, so you can put them back.`;
}

export const KEEP_OPTIONS = [
  { value: "0", label: "Off: delete for good" },
  { value: "1", label: "1 day" },
  { value: "3", label: "3 days" },
  { value: "7", label: "7 days" },
  { value: "14", label: "14 days" },
  { value: "30", label: "30 days" },
  { value: "60", label: "60 days" },
  { value: "90", label: "90 days" },
];
