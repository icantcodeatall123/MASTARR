import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useSyncExternalStore } from "react";
import { toast } from "sonner";
import { type Achievement, celebrate, type ImportedEvent } from "@/lib/eggs";
import { EXTRAS_KEY, type Extras, isGigawatts } from "@/lib/extras";
import { LIVE_KEY, type LiveSnapshot } from "@/lib/live";
import { upsertCommand } from "@/lib/movies";
import { appendSample, THROUGHPUT_KEY, type ThroughputPoint, type ThroughputSeries } from "@/lib/throughput";
import type { AppNotification, CommandInfo, HealthItem, QueueSnapshot, UpdateStatus } from "@/lib/types";

/**
 * One EventSource per tab, connected to /api/v1/events. Events update the TanStack Query
 * cache directly; components never talk to the stream themselves.
 */

type ConnectionState = "connecting" | "open" | "closed";

let state: ConnectionState = "closed";
const listeners = new Set<() => void>();

function setState(next: ConnectionState) {
  state = next;
  listeners.forEach((l) => l());
}

export function useRealtimeState(): ConnectionState {
  return useSyncExternalStore(
    (cb) => {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
    () => state,
  );
}

interface RealtimeMessage<T = unknown> {
  type: string;
  data: T;
}

/** At most one call per interval, the last one included: a bulk job (an import of hundreds of series) sends an event
 * per title, and refetching every list on screen for each would keep the window and the server busy. */
/** Commands that don't change the library when they finish (imports and grabs publish their own events). */
// Processing finished downloads runs after every queue poll while one waits; most runs import nothing, and reloading
// the library views for each of them refetched nine lists every few seconds
const NOTHING_PROCESSED = "0 imported, 0 failed";
const QUIET_COMMANDS = new Set([
  "movies_search",
  "missing_movies_search",
  "cutoff_unmet_movies_search",
  "episode_search",
  "missing_episode_search",
  "cutoff_unmet_episode_search",
  "rss_sync",
  "subtitles_search",
  "process_monitored_downloads",
]);

function coalesce(fn: () => void, ms = 1000): () => void {
  let timer: number | undefined;
  return () => {
    if (timer === undefined) {
      timer = window.setTimeout(() => {
        timer = undefined;
        fn();
      }, ms);
    }
  };
}

export function useRealtime(enabled: boolean) {
  const qc = useQueryClient();

  useEffect(() => {
    if (!enabled) return;
    setState("connecting");
    const source = new EventSource("/api/v1/events", { withCredentials: true });

    const on = <T,>(type: string, handler: (data: T) => void) => {
      source.addEventListener(type, (ev) => {
        try {
          handler((JSON.parse((ev as MessageEvent).data) as RealtimeMessage<T>).data);
        } catch {
          /* malformed event */
        }
      });
    };

    let opened = false;
    source.onopen = () => {
      // A reconnect (a server restart, a dropped connection): events sent meanwhile are lost, so refetch what's shown.
      if (opened) qc.invalidateQueries();
      opened = true;
      setState("open");
    };
    source.onerror = () => setState(source.readyState === EventSource.CLOSED ? "closed" : "connecting");

    on<UpdateStatus>("updates.changed", (data) => qc.setQueryData(["system", "updates"], data));
    on("task.status", () => qc.invalidateQueries({ queryKey: ["system", "tasks"] }));
    // the sidebar's live line: what's running and what finished last
    on<LiveSnapshot>("live.updated", (data) => qc.setQueryData(LIVE_KEY, data));
    on<HealthItem[]>("health.changed", (data) => qc.setQueryData(["system", "health"], data));
    on<{ key: string }>("settings.updated", (data) => {
      qc.invalidateQueries({ queryKey: ["settings", data.key] });
      if (data.key === "plex") qc.invalidateQueries({ queryKey: ["plex", "settings"] });
    });
    on("plex.scan", (data) => qc.setQueryData(["plex", "scan"], data));
    on("user.updated", () => qc.invalidateQueries({ queryKey: ["auth"] }));
    on("moves.updated", () => qc.invalidateQueries({ queryKey: ["moves", "scheduled"] }));
    for (const type of ["indexer.status", "indexer.updated", "indexer.deleted"]) {
      on(type, () => qc.invalidateQueries({ queryKey: ["indexers"], exact: true }));
    }
    on<QueueSnapshot>("queue.updated", (data) => qc.setQueryData(["queue"], data));
    // the dashboard's Live graph, a sample every few seconds while it's open (and not while this tab is hidden: its
    // graph asks again when it's shown)
    on<ThroughputPoint>("throughput.sample", (sample) => {
      if (document.hidden) return;
      qc.setQueriesData<ThroughputSeries>({ queryKey: THROUGHPUT_KEY }, (old) => (old ? appendSample(old, sample) : old));
    });
    const historyChanged = coalesce(() => qc.invalidateQueries({ queryKey: ["history"] }));
    on<ImportedEvent & { data: { size?: number } }>("history.added", (data) => {
      historyChanged();
      if (data.event_type === "grabbed" && isGigawatts(data.data?.size) && qc.getQueryData<Extras>(EXTRAS_KEY)?.easter_eggs !== false) {
        toast("Great Scott! 1.21 gigawatts!", { description: data.source_title, duration: 10_000 });
      }
      if (data.event_type === "imported") celebrate({ type: "imported", event: data });
    });
    on<Achievement>("achievement.unlocked", (data) => {
      qc.invalidateQueries({ queryKey: ["achievements"] });
      celebrate({ type: "achievement", achievement: data });
    });
    for (const type of ["downloadclient.status", "downloadclient.updated", "downloadclient.deleted"]) {
      on(type, () => qc.invalidateQueries({ queryKey: ["downloadclients"], exact: true }));
    }
    // Movies (phase 8): library changes and background commands.
    // a refresh publishes an event per title: gather them (root folders have their own events)
    const libraryChanged = coalesce(() => {
      for (const key of ["movies", "series", "wanted", "rename", "manualimport", "calendar", "collections", "recyclebin", "dashboard"]) qc.invalidateQueries({ queryKey: [key] });
      // Discover leaves out what's in the library: fresh rows the next time it opens, not a reload of every row now
      qc.invalidateQueries({ queryKey: ["discover"], refetchType: "none" });
    }, 2500);
    // Cutoff Unmet's search counts, after each title of a batch search
    const wantedChanged = coalesce(() => qc.invalidateQueries({ queryKey: ["wanted"] }), 2500);
    on("wanted.updated", wantedChanged);
    on("movie.updated", libraryChanged);
    on("movie.deleted", libraryChanged);
    on("series.updated", libraryChanged);
    on("series.deleted", libraryChanged);
    // a root folder edited (its titles' paths may follow), or a new listing of one read in the background
    on("rootfolder.updated", () => {
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      libraryChanged();
    });
    on("rootfolder.scanned", () => qc.invalidateQueries({ queryKey: ["rootfolders"] }));
    on("blocklist.updated", () => qc.invalidateQueries({ queryKey: ["blocklist"] }));
    // Server Stats: the number of streams (the sidebar badge), and new plays from Plex's history
    on<{ streams: number }>("serverstats.activity", (data) => {
      qc.setQueryData(["serverstats", "streams"], data.streams);
      qc.invalidateQueries({ queryKey: ["serverstats", "activity"] });
    });
    on("serverstats.updated", coalesce(() => qc.invalidateQueries({ queryKey: ["serverstats"] })));
    // File Management > Duplicates: scan progress as it goes, the result when it's done
    on<{ running: boolean; checked: number; total: number }>("duplicates.updated", (data) => {
      if (data.running) qc.setQueryData(["duplicates"], (old: object | undefined) => (old ? { ...old, ...data } : old));
      else qc.invalidateQueries({ queryKey: ["duplicates"] });
    });
    on<{ running: boolean; checked: number; total: number }>("orphans.updated", (data) => {
      if (data.running) qc.setQueryData(["orphans"], (old: object | undefined) => (old ? { ...old, ...data } : old));
      else qc.invalidateQueries({ queryKey: ["orphans"] });
    });
    on("collections.updated", coalesce(() => qc.invalidateQueries({ queryKey: ["collections"], exact: true })));
    on("people.updated", coalesce(() => qc.invalidateQueries({ queryKey: ["people"] })));
    on("subtitles.updated", coalesce(() => qc.invalidateQueries({ queryKey: ["subtitles"] })));
    // Library > Posters: a run's progress as it goes, the new images when it's done
    const postersChanged = coalesce(() => qc.invalidateQueries({ queryKey: ["posters", "titles"] }), 15_000);
    on<{ running: boolean }>("posters.progress", (data) => {
      qc.setQueryData(["posters", "overview"], (old: object | undefined) => (old ? { ...old, progress: data } : old));
      postersChanged();
      if (!data.running) qc.invalidateQueries({ queryKey: ["posters"] });
    });
    // Requests (phase 12): request changes and availability (Plex scans, imports) update every view of a title.
    const requestsChanged = coalesce(() => {
      for (const key of ["requests", "title"]) qc.invalidateQueries({ queryKey: [key] });
      // every Discover row would reload each time a Plex scan marks a title: fresh rows the next time it opens
      qc.invalidateQueries({ queryKey: ["discover"], refetchType: "none" });
    });
    on("request.updated", requestsChanged);
    on("media.updated", requestsChanged);
    on("arrimport.progress", (data) => qc.setQueryData(["arrimport", "progress"], data));
    on<CommandInfo>("command.updated", (data) => {
      qc.setQueryData<CommandInfo[]>(["commands"], (list) => upsertCommand(list, data));
      if (data.status === "completed" || data.status === "failed") {
        // searches change only when titles were last searched (grabs come as queue and history events); the rest may
        // have changed the library
        if (QUIET_COMMANDS.has(data.name)) qc.invalidateQueries({ queryKey: ["wanted"] });
        else if (!(data.name === "process_monitored_downloads" && data.message === NOTHING_PROCESSED)) libraryChanged();
      }
      if (data.status === "failed" && data.trigger === "manual") toast.error("A task failed", { description: data.message ?? data.name });
      if (data.status === "completed" && data.trigger === "manual" && data.name === "subtitles_search") toast(data.message ?? "Subtitle search finished");
    });
    on<AppNotification>("notification.new", (data) => {
      qc.invalidateQueries({ queryKey: ["notifications"] });
      toast(data.title, { description: data.body ?? undefined });
    });

    return () => {
      source.close();
      setState("closed");
    };
  }, [enabled, qc]);
}
