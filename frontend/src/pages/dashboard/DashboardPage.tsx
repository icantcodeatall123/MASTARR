import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "@/lib/api";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import type { DiscoverRowDef, QueueSnapshot } from "@/lib/types";
import { cn } from "@/lib/utils";
import { BlockbustersRow, useFilters } from "@/pages/discover/DiscoverPage";
import { AchievementsCard, useAchievements } from "./Achievements";
import { ImportClockPanel, LibraryMakeupPanel, PipelinePanel, SourcesPanel } from "./Insights";
import { DrivesPanel, GrowthPanel } from "./Library";
import { AttentionStrip, DownloadingSoonPanel, PlexWeekPanel, RecentlyAddedPanel, WantedPanel } from "./Panels";
import { LiveTile } from "./Telemetry";
import { FlowNumber } from "@/components/ui/flow";

/** The dashboard (admins' home page): a greeting with the library's live numbers on top, then the Blockbusters marquee,
 * the Live tile (in and out, what's playing on Plex, what's downloading), whatever needs attention, what's downloading
 * soon, Wanted and the import clock, the pipeline, the library's makeup next to the achievements, what arrived lately
 * next to this week on Plex, the drives and the library's growth. */

function greeting(hour: number): string {
  if (hour === 3) return "The witching hour";
  if (hour < 5 || hour >= 22) return "Up late";
  if (hour < 12) return "Good morning";
  if (hour < 17) return "Good afternoon";
  return "Good evening";
}

function Stat({ label, value, to, live = false }: { label: string; value: React.ReactNode; to?: string; live?: boolean }) {
  const body = (
    <>
      <dt className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
        {live && <span className="size-1.5 animate-pulse rounded-full bg-success" aria-hidden />}
        {label}
      </dt>
      <dd className="text-[28px] leading-tight font-medium tabular-nums">{value}</dd>
    </>
  );
  return to ? (
    <Link to={to} className="group rounded-lg [&_dd]:transition-colors [&_dd]:group-hover:text-primary">
      {body}
    </Link>
  ) : (
    <div>{body}</div>
  );
}

/** Playing now, downloading, titles and terabytes: the achievements already count the library (titles on disk and its
 * size, as the progress of the biggest milestones), so the greeting reads them from there. */
function Numbers({ plex }: { plex: boolean }) {
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const { data: streams } = useQuery({
    queryKey: ["serverstats", "streams"],
    queryFn: async () => (await api<{ summary: { streams: number } }>("/serverstats/activity")).summary.streams,
    enabled: plex,
    staleTime: Infinity,
  });
  const { data: achievements } = useAchievements();
  const progress = (key: string) => achievements?.find((a) => a.key === key)?.progress ?? null;
  const titles = progress("library_25000");
  const tb = progress("size_1pb");
  const downloading = queue ? queue.items.filter((i) => i.status !== "completed").length : null;
  return (
    <dl className="flex flex-wrap gap-x-10 gap-y-4">
      {plex && <Stat label="Playing now" value={<FlowNumber value={streams} />} live={(streams ?? 0) > 0} />}
      <Stat label="Downloading" value={<FlowNumber value={downloading} />} to="/activity/queue" />
      <Stat label="Titles" value={<FlowNumber value={titles != null ? Math.round(titles) : null} />} to="/movies" />
      <Stat label="On disk" value={<FlowNumber value={tb} decimals={tb != null && tb < 10 ? 1 : 0} suffix=" TB" />} to="/files/drive-space" />
    </dl>
  );
}

/** Discover's Blockbusters row, under its marquee (Settings > Extras), with Discover's filters. */
function Blockbusters() {
  const { keep } = useFilters();
  const { data: rows } = useQuery({ queryKey: ["discover", "rows"], queryFn: () => api<DiscoverRowDef[]>("/discover/rows"), staleTime: Infinity });
  const row = rows?.find((r) => r.id === "blockbusters");
  if (!row) return null;
  return <BlockbustersRow row={row} keep={keep} />;
}

export function DashboardPage() {
  const user = useCurrentUser();
  const plex = useAuthStatus().data?.servers?.plex ?? true;
  const now = new Date();
  const hour = now.getHours();
  const name = (user.display_name || user.name || "").split(" ")[0];
  return (
    <div className="flex flex-col gap-6">
      <header className="flex flex-wrap items-end justify-between gap-x-10 gap-y-5 pb-2">
        <div className="min-w-0">
          <p className="text-sm font-medium text-muted-foreground">{now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}</p>
          <h1 className="mt-1 text-[40px] leading-[1.1] font-medium tracking-[-0.03em]">
            {greeting(hour)}
            {name && <span className="text-muted-foreground">, {name}</span>}
          </h1>
        </div>
        <Numbers plex={plex} />
      </header>
      <Blockbusters />
      <LiveTile plex={plex} />
      <AttentionStrip />
      <div className="grid grid-cols-1 gap-5 xl:grid-cols-3">
        <DownloadingSoonPanel />
        <WantedPanel />
        <ImportClockPanel />
        <PipelinePanel className="xl:col-span-2" />
        <SourcesPanel />
        <LibraryMakeupPanel className="xl:col-span-2" />
        <AchievementsCard />
        <RecentlyAddedPanel className={cn(plex ? "xl:col-span-2" : "xl:col-span-3")} />
        {plex && <PlexWeekPanel />}
        <DrivesPanel className="xl:col-span-3" />
      </div>
      <GrowthPanel />
    </div>
  );
}
