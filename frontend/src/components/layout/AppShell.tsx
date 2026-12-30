import { Loader2 } from "lucide-react";
import { useIsFetching, type Query } from "@tanstack/react-query";
import { Suspense, useCallback, useEffect, useState, type ReactNode } from "react";
import { Outlet, useLocation } from "react-router";
import { Celebrations } from "@/components/layout/Celebrations";
import { PageBoundary } from "@/components/layout/ErrorPage";
import { CommandPaletteProvider } from "@/components/layout/CommandPalette";
import { Screensaver } from "@/components/layout/Extras";
import { MobileNav } from "@/components/layout/MobileNav";
import { Sidebar } from "@/components/layout/Sidebar";
import { TopBar } from "@/components/layout/TopBar";
import { UpdateReady } from "@/components/system/UpdateReady";
import { usePrefetching } from "@/lib/prefetch";
import { useRealtime } from "@/lib/realtime";

/** While a page loads: a spinner in the middle of the screen beside the sidebar (Sidebar.tsx's 244px, shown from md). */
function PageLoading() {
  return (
    <div className="pointer-events-none fixed inset-0 flex items-center justify-center md:left-[244px]" role="status" aria-label="Loading">
      <Loader2 className="size-6 animate-spin text-muted-foreground" />
    </div>
  );
}

const SETTLE_MS = 120; // nothing without data fetching for this long: the page has what it shows
const SPINNER_AFTER_MS = 250; // a page that's ready sooner shows without a spinner flashing first
const LONGEST_MS = 6000; // a slow source (TMDB, Plex) doesn't hold the page back longer than this

interface GateState {
  path: string;
  mounted: boolean;
  ready: boolean;
  slow: boolean;
}

/** Mounts once the page's code is in (a sibling of the page inside the same Suspense boundary). */
function Mounted({ onMount }: { onMount: () => void }) {
  useEffect(onMount, [onMount]);
  return null;
}

// the queries a page waits for: those without data yet
const loading = { predicate: (query: Query) => query.state.data === undefined };

/** A newly opened page is laid out out of sight while its data loads, then shown all at once (no skeletons popping in
 * one by one): once nothing it has no data for yet has been fetching for a moment, or after LONGEST_MS. Data it holds
 * already (in memory, or kept in the browser: lib/persist.ts) shows at once and refreshes in place. The spinner shows
 * only when that takes a while. Tabs and filters (the same path) don't wait again. */
function PageGate({ path, children }: { path: string; children: ReactNode }) {
  const fetching = useIsFetching(loading);
  const [gate, setGate] = useState<GateState>({ path, mounted: false, ready: false, slow: false });
  let current = gate;
  if (gate.path !== path) {
    current = { path, mounted: false, ready: false, slow: false };
    setGate(current);
  }
  const { mounted, ready, slow } = current;
  const update = useCallback((change: Partial<GateState>) => setGate((g) => (g.path === path ? { ...g, ...change } : g)), [path]);
  const onMount = useCallback(() => update({ mounted: true }), [update]);

  useEffect(() => {
    if (!mounted || ready || fetching > 0) return;
    const timer = window.setTimeout(() => update({ ready: true }), SETTLE_MS);
    return () => window.clearTimeout(timer);
  }, [mounted, ready, fetching, update]);
  useEffect(() => {
    if (ready) return;
    const spinner = window.setTimeout(() => update({ slow: true }), SPINNER_AFTER_MS);
    const latest = window.setTimeout(() => update({ ready: true }), LONGEST_MS);
    return () => {
      window.clearTimeout(spinner);
      window.clearTimeout(latest);
    };
  }, [ready, update]);

  return (
    <div className="relative" aria-busy={!ready}>
      <div className={ready ? "transition-[opacity,translate] duration-300 ease-out motion-reduce:transition-none" : "pointer-events-none translate-y-1.5 opacity-0 motion-reduce:translate-y-0"} inert={!ready}>
        <Suspense fallback={null}>
          {children}
          <Mounted key={path} onMount={onMount} />
        </Suspense>
      </div>
      {!ready && slow && <PageLoading />}
    </div>
  );
}

export function AppShell() {
  useRealtime(true);
  usePrefetching();
  const location = useLocation();

  return (
    <CommandPaletteProvider>
      <div className="flex min-h-dvh">
        <Sidebar />
        <div className="flex min-w-0 flex-1 flex-col">
          <TopBar />
          <UpdateReady />
          <main className="w-full min-w-0 flex-1 px-4 pt-7 pb-24 sm:px-6 md:pb-12 lg:px-8">
            <PageBoundary resetKey={location.key}>
              <PageGate path={location.pathname}>
                <Outlet />
              </PageGate>
            </PageBoundary>
          </main>
        </div>
      </div>
      <MobileNav />
      <Screensaver />
      <Celebrations />
    </CommandPaletteProvider>
  );
}
