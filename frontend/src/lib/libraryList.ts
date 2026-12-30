import type { QueryClient, QueryKey } from "@tanstack/react-query";
import { api, apiWithEtag } from "@/lib/api";

/** A library list as the cache holds it: the rows and the server's version of them (its ETag). */
export interface LibraryList<T> {
  etag: string | null;
  rows: T[];
}

interface Changes<T> {
  etag: string;
  full: boolean;
  rows?: T[];
  removed?: number[];
}

/** The Movies or TV list: the whole of it the first time, then only what changed since the version held (the rows
 * that differ and the ids gone, `?since=`), merged into it. Unchanged rows keep their objects, so only the cards
 * that changed render again. The server answers `full` when it can't compare (an old version, a restart). */
export async function fetchLibraryList<T extends { id: number }>(qc: QueryClient, key: QueryKey, path: string): Promise<LibraryList<T>> {
  const held = qc.getQueryData<LibraryList<T>>(key);
  if (held?.etag && Array.isArray(held.rows)) {
    const changes = await api<Changes<T>>(`${path}?since=${encodeURIComponent(held.etag)}`);
    if (!changes.full) {
      const changed = changes.rows ?? [];
      const removed = new Set(changes.removed ?? []);
      if (changed.length === 0 && removed.size === 0) return changes.etag === held.etag ? held : { etag: changes.etag, rows: held.rows };
      const byId = new Map(changed.map((row) => [row.id, row]));
      const rows = held.rows.filter((row) => !removed.has(row.id)).map((row) => byId.get(row.id) ?? row);
      const known = new Set(held.rows.map((row) => row.id));
      for (const row of changed) if (!known.has(row.id)) rows.push(row);
      return { etag: changes.etag, rows };
    }
  }
  const { data, etag } = await apiWithEtag<T[]>(path);
  return { etag, rows: data };
}

export const rowsOf = <T>(list: LibraryList<T>): T[] => list.rows;
