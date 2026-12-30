import { experimental_createQueryPersister, type AsyncStorage } from "@tanstack/query-persist-client-core";
import type { Query } from "@tanstack/react-query";

/** What the browser keeps between visits (IndexedDB), so reopening Mastarr, a reload or a new tab shows the last
 * data at once and refreshes it quietly: the library lists, the Dashboard, Discover, the Calendar, Wanted, stats.
 * Live data (the queue, streams, the Live graph), settings and sign-in are always asked for. Pages of one title or
 * person aren't kept (one entry each, for every title ever opened), nor History's pages. A new build of the UI starts
 * afresh (its data may have a new shape), and signing out empties it. */

const KEPT = new Set([
  "achievements",
  "calendar",
  "collections",
  "dashboard",
  "discover",
  "drivespace",
  "extras",
  "movies",
  "posters",
  "qualityprofiles",
  "recyclebin",
  "requests",
  "rootfolders",
  "series",
  "serverstats",
  "tags",
  "wanted",
  "watchnow",
]);
// kept as a whole list only: ["movies"] is the library, ["movies", id] one movie's page
const LIST_ONLY = new Set(["movies", "series"]);
const LIVE = [
  ["dashboard", "throughput"],
  ["dashboard", "system"],
  ["dashboard", "titles"], // the posters for what's downloading: a new entry each time that changes
  ["serverstats", "activity"],
  ["serverstats", "streams"],
];
const MAX_AGE = 2 * 24 * 60 * 60_000;
const DB_NAME = "mastarr-cache";
const STORE = "queries";

function kept(query: Query): boolean {
  const key = query.queryKey;
  if (typeof key[0] !== "string" || !KEPT.has(key[0])) return false;
  if (LIST_ONLY.has(key[0]) && key.length > 1) return false;
  return !LIVE.some((live) => live.every((part, i) => key[i] === part));
}

// What each key last saved, by reference (weakly: the cache may let it go): a refetch that changed nothing returns
// the same data object (the lists keep theirs; TanStack shares unchanged results), and isn't written again. Each
// write copies the whole value on the page's thread, which for the library list was megabytes every few seconds.
const written = new Map<string, WeakRef<object>>();

function unchanged(key: string, value: unknown): boolean {
  const data = (value as { state?: { data?: unknown } } | null)?.state?.data;
  if (typeof data !== "object" || data === null) return false;
  if (written.get(key)?.deref() === data) return true;
  written.set(key, new WeakRef(data));
  return false;
}

let opened: Promise<IDBDatabase | null> | null = null;

function database(): Promise<IDBDatabase | null> {
  opened ??= new Promise((resolve) => {
    try {
      const request = indexedDB.open(DB_NAME, 1);
      request.onupgradeneeded = () => request.result.createObjectStore(STORE);
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => resolve(null);
      request.onblocked = () => resolve(null);
    } catch {
      resolve(null); // no IndexedDB (a private window, blocked storage): nothing is kept
    }
  });
  return opened;
}

/** One IndexedDB request; never throws (without storage the app just asks the server, as before). */
async function run<T>(mode: IDBTransactionMode, act: (store: IDBObjectStore) => IDBRequest<T>): Promise<T | undefined> {
  const db = await database();
  if (!db) return undefined;
  return new Promise((resolve) => {
    try {
      const request = act(db.transaction(STORE, mode).objectStore(STORE));
      request.onsuccess = () => resolve(request.result);
      request.onerror = () => resolve(undefined);
    } catch {
      resolve(undefined);
    }
  });
}

const storage: AsyncStorage<unknown> = {
  getItem: (key) => run("readonly", (store) => store.get(key)),
  setItem: (key, value) => (unchanged(key, value) ? Promise.resolve(undefined) : run("readwrite", (store) => store.put(value, key))),
  removeItem: (key) => {
    written.delete(key);
    return run("readwrite", (store) => store.delete(key)).then(() => undefined);
  },
  entries: async () => {
    const db = await database();
    if (!db) return [];
    return new Promise((resolve) => {
      try {
        const store = db.transaction(STORE, "readonly").objectStore(STORE);
        const keys = store.getAllKeys();
        const values = store.getAll(); // the same transaction: the same entries, in the same order
        values.onsuccess = () => resolve((keys.result as string[]).map((key, i) => [key, values.result[i]] as [string, unknown]));
        values.onerror = keys.onerror = () => resolve([]);
      } catch {
        resolve([]);
      }
    });
  },
};

export const persister = experimental_createQueryPersister<unknown>({
  storage,
  maxAge: MAX_AGE,
  buster: __BUILD_ID__,
  // IndexedDB keeps objects as they are: no JSON in between
  serialize: (value) => value,
  deserialize: (value) => value as never,
  filters: { predicate: kept },
});

/** Drop what's expired or from an earlier build, once the page has settled. */
export function tidyKept(): void {
  const later = window.requestIdleCallback ?? ((fn: () => void) => window.setTimeout(fn, 5000));
  later(() => void persister.persisterGc().catch(() => undefined));
}

/** Signing out: nothing of this account stays in the browser. */
export async function forgetKept(): Promise<void> {
  const db = await database();
  db?.close();
  opened = null;
  await new Promise<void>((resolve) => {
    try {
      const request = indexedDB.deleteDatabase(DB_NAME);
      request.onsuccess = request.onerror = request.onblocked = () => resolve();
    } catch {
      resolve();
    }
  });
}
