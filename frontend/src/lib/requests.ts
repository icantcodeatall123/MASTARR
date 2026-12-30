import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import { hasPermission, Permission } from "@/lib/permissions";
import type { Availability, MediaType, RequestDisplayStatus } from "@/lib/types";

/** Whether this user's requests skip approval (the server's auto-approve rule). For them the action is "Get": they
 * aren't asking anyone, it downloads. Everyone else "Requests"; the Requests page keeps that word for all. */
export function getsDirectly(permissions: number, mediaType: MediaType): boolean {
  return hasPermission([Permission.AUTO_APPROVE, mediaType === "movie" ? Permission.AUTO_APPROVE_MOVIE : Permission.AUTO_APPROVE_TV, Permission.MANAGE_REQUESTS], permissions, "or");
}

/** Request and availability state shared by Discover, title pages and the Requests page. */

export const AVAILABILITY: Record<Availability, { label: string; badge: "success" | "info" | "warning" | "secondary" | "destructive" }> = {
  available: { label: "Available", badge: "success" },
  partially_available: { label: "Partially available", badge: "success" },
  processing: { label: "Processing", badge: "info" },
  requested: { label: "Requested", badge: "warning" },
  blocklisted: { label: "Blocklisted", badge: "destructive" },
};

export const REQUEST_STATUS: Record<RequestDisplayStatus, { label: string; badge: "success" | "info" | "warning" | "secondary" | "destructive" }> = {
  pending: { label: "Pending approval", badge: "warning" },
  approved: { label: "Approved", badge: "info" },
  processing: { label: "Waiting", badge: "info" },
  queued: { label: "Queued", badge: "info" },
  download_failed: { label: "Download failed", badge: "destructive" },
  not_found: { label: "Not found", badge: "destructive" },
  partially_available: { label: "Partially downloaded", badge: "success" },
  available: { label: "Downloaded", badge: "success" },
  declined: { label: "Declined", badge: "secondary" },
  failed: { label: "Failed", badge: "destructive" },
};

export const SOURCE_LABEL = { manual: "Manual", watchlist: "Plex Watchlist", rss: "Watchlist feed", list: "Trakt or Letterboxd list" } as const;

export function useRequestCounts(enabled = true) {
  return useQuery({
    queryKey: ["requests", "count"],
    queryFn: () => api<Record<RequestDisplayStatus | "total", number>>("/request/count"),
    enabled,
    staleTime: 30_000,
  });
}

