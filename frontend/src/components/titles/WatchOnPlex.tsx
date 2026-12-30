import { useQuery } from "@tanstack/react-query";
import { Play } from "lucide-react";
import { Button } from "@/components/ui/button";
import { api } from "@/lib/api";
import { cn } from "@/lib/utils";

/** A library title's page on Plex Web, once Plex has it (backend plex.service.title_web_url). */
export function usePlexWebUrl(mediaType: "movie" | "tv", id: number): string | null {
  const { data } = useQuery({ queryKey: ["plex", "web", mediaType, id], queryFn: () => api<{ url: string | null }>(`/plex/web/${mediaType}/${id}`), staleTime: 5 * 60_000 });
  return data?.url ?? null;
}

/** A library title's page in Jellyfin's web app, once Jellyfin has it (backend jellyfin.service.title_web_url). */
export function useJellyfinWebUrl(mediaType: "movie" | "tv", id: number, enabled = true): string | null {
  const { data } = useQuery({
    queryKey: ["jellyfin", "web", mediaType, id],
    queryFn: () => api<{ url: string | null }>(`/jellyfin/web/${mediaType}/${id}`),
    staleTime: 5 * 60_000,
    enabled,
  });
  return data?.url ?? null;
}

/** Where a Watch Now movie opens: Plex when Plex has it, else Jellyfin. */
export function watchLink(item: { plex_url: string | null; jellyfin_url?: string | null }): { url: string; label: string; server: string } | null {
  if (item.plex_url) return { url: item.plex_url, label: "Watch on Plex", server: "Plex" };
  if (item.jellyfin_url) return { url: item.jellyfin_url, label: "Watch on Jellyfin", server: "Jellyfin" };
  return null;
}

/** Watch on Plex: opens the title on Plex Web in the browser (the desktop app sends new windows there). */
export function WatchOnPlex({ url, className, label = "Watch on Plex", variant = "default", size }: { url: string; className?: string; label?: string; variant?: "default" | "outline"; size?: "sm" }) {
  return (
    <Button asChild variant={variant} size={size} className={className}>
      <a href={url} target="_blank" rel="noreferrer">
        <Play className="fill-current" /> {label}
      </a>
    </Button>
  );
}

/** The round Watch on Plex button over a poster, shown on hover. */
export function WatchOnPlexOverlay({ url, title, server = "Plex" }: { url: string; title: string; server?: string }) {
  return (
    <a
      href={url}
      target="_blank"
      rel="noreferrer"
      aria-label={`Watch ${title} on ${server}`}
      className={cn(
        "absolute inset-x-0 top-1/3 mx-auto flex size-12 items-center justify-center rounded-full bg-black/65 text-white opacity-0 backdrop-blur-md transition-opacity",
        "group-hover:opacity-100 focus-visible:opacity-100",
      )}
    >
      <Play className="size-5 fill-current" />
    </a>
  );
}
