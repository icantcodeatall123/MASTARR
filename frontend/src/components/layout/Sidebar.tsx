import { useQuery } from "@tanstack/react-query";
import { Check, X } from "lucide-react";
import { NavLink, useLocation } from "react-router";
import { Logo } from "@/components/layout/shared";
import { api } from "@/lib/api";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import { type LiveActivity, type LiveFinished, liveDetail, liveProgress, useLive } from "@/lib/live";
import { type NavItem, visibleNav } from "@/lib/nav";
import { hasPermission, Permission } from "@/lib/permissions";
import { useRequestCounts } from "@/lib/requests";
import { useRealtimeState } from "@/lib/realtime";
import type { HealthItem, QueueSnapshot } from "@/lib/types";
import { cn } from "@/lib/utils";

export function useHealth(enabled: boolean) {
  return useQuery({
    queryKey: ["system", "health"],
    queryFn: () => api<HealthItem[]>("/system/health"),
    enabled,
    staleTime: 60_000,
  });
}

type BadgeTone = "warning" | "primary" | "success";

const BADGE_TONE: Record<BadgeTone, string> = {
  warning: "bg-warning/20 text-warning",
  primary: "bg-primary/20 text-primary",
  success: "bg-success/25 text-success",
};

function itemBadge(item: NavItem, healthIssues: number, activeDownloads: number, pendingRequests: number, streams: number): { count: number; tone: BadgeTone } {
  if (item.to === "/system" && healthIssues > 0) return { count: healthIssues, tone: "warning" };
  if (item.to === "/dashboard" && streams > 0) return { count: streams, tone: "primary" }; // playing on Plex now
  if (item.to === "/activity" && activeDownloads > 0 && pendingRequests === 0) return { count: activeDownloads, tone: "primary" };
  // Spec: admins see pending requests as a badge in the sidebar; the whole row turns green while any wait for them
  // (Activity's, where admins find Requests; it outranks the downloads count)
  if ((item.to === "/requests" || item.to === "/activity") && pendingRequests > 0) return { count: pendingRequests, tone: "success" };
  return { count: 0, tone: "warning" };
}

export function NavList({ onNavigate }: { onNavigate?: () => void }) {
  const user = useCurrentUser();
  const { pathname } = useLocation();
  const { data: health } = useHealth(user.is_admin);
  const issues = (health ?? []).filter((h) => h.type === "warning" || h.type === "error").length;
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), enabled: user.is_admin, staleTime: 30_000 });
  const activeDownloads = (queue?.items ?? []).filter((i) => i.status !== "completed").length;
  const manager = hasPermission(Permission.MANAGE_REQUESTS, user.permissions);
  const { data: counts } = useRequestCounts(manager);
  const servers = useAuthStatus().data?.servers;
  // streams playing on Plex: asked once, then kept current by serverstats.activity
  const { data: streams } = useQuery({
    queryKey: ["serverstats", "streams"],
    queryFn: async () => (await api<{ summary: { streams: number } }>("/serverstats/activity")).summary.streams,
    enabled: user.is_admin,
    staleTime: Infinity,
  });

  return (
    <nav className="flex flex-col gap-5" aria-label="Main">
      {visibleNav(user.permissions, servers).map((section) => (
        <div key={section.label} className="flex flex-col gap-0.5">
          <div className="px-3 pb-1 text-xs font-medium text-muted-foreground">{section.label}</div>
          {section.items.map((item) => {
            const at = (to: string) => pathname === to || pathname.startsWith(`${to}/`);
            // a child can live outside the item's path (Activity's Requests)
            const active = at(item.to) || !!item.children?.some((c) => at(c.to));
            const badge = itemBadge(item, issues, activeDownloads, manager ? (counts?.pending ?? 0) : 0, streams ?? 0);
            const target = item.children ? item.children[0].to : item.to;
            // requests waiting for an admin's approval
            const waiting = badge.tone === "success" && badge.count > 0;
            const link = (
              <NavLink
                to={target}
                onClick={onNavigate}
                aria-label={waiting ? `${item.label}, ${badge.count} waiting for approval` : undefined}
                className={cn(
                  "group relative flex h-9 items-center gap-3 rounded-lg px-3 text-sm text-sidebar-foreground/80 transition-colors hover:bg-white/8 hover:text-sidebar-foreground",
                  active && "bg-white/12 font-medium text-sidebar-foreground hover:bg-white/12",
                  waiting && "bg-success/18 font-medium text-success hover:bg-success/25 hover:text-success",
                )}
              >
                <item.icon className={cn("size-[18px] shrink-0", waiting ? "text-success" : active ? "text-primary" : "text-sidebar-foreground/60")} strokeWidth={active || waiting ? 2.25 : 1.75} />
                <span className="truncate">{item.label}</span>
                {badge.count > 0 && <span className={cn("ml-auto min-w-5 rounded-sm px-1.5 text-center text-[11px] font-medium tabular-nums", BADGE_TONE[badge.tone])}>{badge.count}</span>}
              </NavLink>
            );
            return (
              <div key={item.to}>
                {link}
                {active && item.children && (
                  <div className="mt-0.5 mb-1 ml-[21px] flex flex-col border-l border-white/12 pl-3">
                    {item.children.map((child) => (
                      <NavLink
                        key={child.to}
                        to={child.to}
                        end
                        onClick={onNavigate}
                        className={({ isActive }) =>
                          cn(
                            "rounded-md px-2.5 py-1.5 text-[13px] text-sidebar-foreground/60 transition-colors hover:text-sidebar-foreground",
                            isActive && "font-medium text-sidebar-foreground",
                          )
                        }
                      >
                        {child.label}
                        {child.to === "/requests" && manager && (counts?.pending ?? 0) > 0 && (
                          <span className={cn("ml-2 rounded-sm px-1.5 text-[11px] font-medium tabular-nums", BADGE_TONE.success)}>{counts?.pending}</span>
                        )}
                      </NavLink>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      ))}
    </nav>
  );
}

function LiveDot() {
  const state = useRealtimeState();
  const label = state === "open" ? "Live" : state === "connecting" ? "Reconnecting" : "Offline";
  return (
    <span className="flex items-center gap-2" title={`Realtime: ${label}`}>
      <span
        className={cn(
          "size-2 shrink-0 rounded-full",
          state === "open" ? "bg-success" : state === "connecting" ? "animate-pulse bg-warning" : "bg-muted-foreground/50",
        )}
      />
      {label}
    </span>
  );
}

function FinishedMark({ failed }: { failed: boolean }) {
  return failed ? <X className="size-3 shrink-0 text-destructive" aria-label="Failed" /> : <Check className="size-3 shrink-0 text-success" aria-label="Done" />;
}

// lines in the live box: about as many as fit in the square
const LIVE_LINES = 10;

interface LiveLine {
  key: string;
  running: boolean;
  failed: boolean;
  title: string;
  progress: string | null;
  detail: string | null;
}

/** Oldest first, so new lines come in at the bottom and push the oldest out at the top: what finished (by when it
 * ended), then what's running (by when it started). */
function liveLines(running: LiveActivity[], recent: LiveFinished[]): LiveLine[] {
  const done = [...recent]
    .sort((a, b) => a.ended.localeCompare(b.ended))
    .map((f) => ({ key: `done-${f.id}`, running: false, failed: f.failed, title: f.title, progress: null, detail: f.detail }));
  const now = [...running]
    .sort((a, b) => a.started.localeCompare(b.started))
    .map((a) => ({ key: `now-${a.id}`, running: true, failed: false, title: a.title, progress: liveProgress(a), detail: liveDetail(a) }));
  return [...done, ...now].slice(-LIVE_LINES);
}

/** The bottom of the sidebar: (admins, once something has run) a square box listing what Mastarr is doing and has just
 * done, one line each, newest at the bottom, then the realtime dot and Idle / N running. The lines come from the server in English and name titles and releases,
 * so the translator leaves them alone (it would swap single words inside them). */
function LiveStatus() {
  const user = useCurrentUser();
  const { data } = useLive(user.is_admin);
  const running = data?.running ?? [];
  const lines = user.is_admin ? liveLines(running, data?.recent ?? []) : [];
  return (
    <div className="flex flex-col gap-2">
      {lines.length > 0 && (
        <div className="aspect-square w-full overflow-hidden rounded-lg border border-white/10 bg-white/[0.04] p-2 text-[11px]" aria-label="Live activity">
          <ol className="flex h-full flex-col justify-end">
            {lines.map((line) => (
              <li key={line.key} className="flex h-5 min-w-0 shrink-0 items-center gap-1.5" title={[line.title, line.progress, line.detail].filter(Boolean).join(" · ")}>
                {line.running ? (
                  <span className="flex size-3 shrink-0 items-center justify-center">
                    <span className="size-1.5 rounded-full bg-primary" />
                  </span>
                ) : (
                  <FinishedMark failed={line.failed} />
                )}
                <span className="min-w-0 truncate" data-no-translate>
                  <span className={line.running ? "font-medium text-sidebar-foreground" : "text-sidebar-foreground/75"}>{line.title}</span>
                  {line.progress && <span className="text-muted-foreground tabular-nums"> {line.progress}</span>}
                  {line.detail && <span className="text-muted-foreground"> · {line.detail}</span>}
                </span>
              </li>
            ))}
          </ol>
        </div>
      )}
      <div className="flex items-center gap-2 px-1 text-xs text-muted-foreground">
        <LiveDot />
        {user.is_admin && <span className="ml-auto tabular-nums">{running.length === 0 ? "Idle" : `${running.length} running`}</span>}
      </div>
    </div>
  );
}

/** The desktop sidebar: always open (phones use the bottom bar and its menu). */
export function Sidebar() {
  return (
    <aside className="dark sticky top-0 hidden h-dvh w-[244px] shrink-0 flex-col bg-sidebar text-sidebar-foreground md:flex">
      <div className="flex h-14 items-center px-5">
        <NavLink to="/" aria-label="Mastarr home">
          <Logo />
        </NavLink>
      </div>
      <div className="flex-1 overflow-y-auto px-3 pt-2 pb-4 scrollbar-none">
        <NavList />
      </div>
      <div className="border-t border-white/10 p-2 pb-3">
        <LiveStatus />
      </div>
    </aside>
  );
}
