import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** What Mastarr is doing right now (the sidebar's live line, admins): `GET /live` once, then `live.updated` over
 * realtime replaces it. */

export interface LiveActivity {
  id: number;
  title: string;
  /** the titles it's working through under it ("Heat (1995)", "Severance · S02E05") */
  item: string | null;
  detail: string | null;
  /** a batch: on the `at`-th of `total` */
  at: number | null;
  total: number | null;
  started: string;
}

export interface LiveFinished {
  id: number;
  title: string;
  detail: string | null;
  failed: boolean;
  started: string;
  ended: string;
}

export interface LiveSnapshot {
  running: LiveActivity[];
  recent: LiveFinished[];
}

export const LIVE_KEY = ["live"];

export function useLive(enabled: boolean) {
  return useQuery({ queryKey: LIVE_KEY, queryFn: () => api<LiveSnapshot>("/live"), enabled, staleTime: Infinity });
}

/** "12 of 300" for a batch. */
export function liveProgress(activity: LiveActivity): string | null {
  return activity.total ? `${(activity.at ?? 0).toLocaleString()} of ${activity.total.toLocaleString()}` : null;
}

/** What it's on, in one line: the title it's working through and its step. */
export function liveDetail(activity: LiveActivity): string | null {
  return [activity.item, activity.detail].filter(Boolean).join(" · ") || null;
}
