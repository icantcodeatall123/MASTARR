import { useQueryClient, type QueryClient } from "@tanstack/react-query";
import { useEffect } from "react";
import { api } from "@/lib/api";
import { movieQuery, moviesQuery } from "@/lib/movies";
import { seriesListQuery, seriesQuery } from "@/lib/tv";
import type { DiscoverRowDef } from "@/lib/types";

/** Fetching ahead (Mastarr's): pointing at a link for a moment fetches what its page shows first, so the click opens
 * it at once. Each uses the page's own query, so the page finds it in the cache; what's fresh there isn't asked for
 * again. The Movies and TV lists are no longer fetched while idle: held from any page, a 3,000-title library stayed in
 * every open tab's memory, and the lists open quickly anyway (kept in the browser, unchanged ones answered with 304). */

const DWELL_MS = 200; // pointed at this long: about to be clicked (passing over cards while scrolling isn't)

type Prefetch = (qc: QueryClient, match: RegExpMatchArray) => Promise<unknown>[];

const discoverRows = { queryKey: ["discover", "rows"], queryFn: () => api<DiscoverRowDef[]>("/discover/rows"), staleTime: Infinity };

const PAGES: [RegExp, Prefetch][] = [
  [/^\/movies\/?$/, (qc) => [qc.prefetchQuery(moviesQuery(qc))]],
  [/^\/movies\/(\d+)\/?$/, (qc, m) => [qc.prefetchQuery(movieQuery(Number(m[1])))]],
  [/^\/tv\/?$/, (qc) => [qc.prefetchQuery(seriesListQuery(qc))]],
  [/^\/tv\/(\d+)\/?$/, (qc, m) => [qc.prefetchQuery(seriesQuery(Number(m[1])))]],
  [/^\/collections\/?$/, (qc) => [qc.prefetchQuery({ queryKey: ["collections"], queryFn: () => api("/collections") })]],
  [/^\/watch\/?$/, (qc) => [qc.prefetchQuery({ queryKey: ["watchnow"], queryFn: () => api("/watchnow") })]],
  [/^\/following\/?$/, (qc) => [qc.prefetchQuery({ queryKey: ["people", "monitored"], queryFn: () => api("/people") })]],
  [
    /^\/discover\/?$/,
    (qc) => [
      qc.fetchQuery(discoverRows).then((rows) =>
        Promise.all(
          rows
            .filter((row) => !row.tiles)
            .map((row) =>
              qc.prefetchInfiniteQuery({
                queryKey: ["discover", "row", row.id, null],
                queryFn: ({ pageParam }) => api(`/discover/row/${row.id}?page=${pageParam}`),
                initialPageParam: 1,
                staleTime: 10 * 60_000,
              }),
            ),
        ),
      ),
    ],
  ],
];

export function prefetchPage(qc: QueryClient, path: string): void {
  for (const [pattern, prefetch] of PAGES) {
    const match = path.match(pattern);
    if (match) {
      for (const done of prefetch(qc, match)) done.catch(() => undefined); // the page asks again when it opens
      return;
    }
  }
}

/** In the app shell: links pointed at (or reached with the keyboard) fetch ahead. */
export function usePrefetching(): void {
  const qc = useQueryClient();
  useEffect(() => {
    let timer = 0;
    const toward = (event: Event) => {
      const link = (event.target as Element | null)?.closest?.("a[href]") as HTMLAnchorElement | null;
      window.clearTimeout(timer);
      if (!link || link.origin !== window.location.origin || link.pathname === window.location.pathname) return;
      const path = link.pathname;
      timer = window.setTimeout(() => prefetchPage(qc, path), DWELL_MS);
    };
    const away = () => window.clearTimeout(timer);
    document.addEventListener("pointerover", toward);
    document.addEventListener("pointerout", away);
    document.addEventListener("focusin", toward);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener("pointerover", toward);
      document.removeEventListener("pointerout", away);
      document.removeEventListener("focusin", toward);
    };
  }, [qc]);
}
