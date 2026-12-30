import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { Skeleton } from "@/components/ui/misc";
import { ColumnBars, ShareBar, TimeArea } from "@/components/viz";
import { api } from "@/lib/api";
import { cn, formatBytes } from "@/lib/utils";
import { Panel } from "./Panels";

/** The dashboard's library panels (mastarr/dashboard.py): the tracked drives and how soon each fills up at the last 30
 * days' pace, and how the library grew month by month. */

interface DashboardDrive {
  path: string;
  label: string;
  online: boolean;
  total: number | null;
  free: number | null;
  movies: number;
  tv: number;
  other: number | null;
  added_recently: number;
  pace_days: number;
  days_until_full: number | null;
}

/** "M:\" reads as "M:"; a folder or mount path stays as it is. */
const driveName = (path: string) => path.replace(/^([A-Za-z]:)[\\/]$/, "$1");

function fullIn(days: number): string {
  if (days < 1) return "Full today at this pace";
  if (days < 60) return `Full in about ${days} day${days === 1 ? "" : "s"}`;
  if (days < 730) return `Full in about ${Math.round(days / 30)} months`;
  return `Full in about ${Math.round(days / 365)} years`;
}

function DriveRow({ drive }: { drive: DashboardDrive }) {
  const total = drive.total ?? 0;
  const parts = [
    { key: "movies", label: "Movies", value: drive.movies, color: "var(--viz-movies)" },
    { key: "tv", label: "TV", value: drive.tv, color: "var(--viz-tv)" },
    { key: "other", label: "Other", value: drive.other ?? 0, color: "var(--viz-other)" },
  ];
  const soon = drive.days_until_full !== null && drive.days_until_full < 60;
  return (
    <li className="flex flex-col gap-1.5">
      <div className="flex items-baseline gap-2">
        <span className="font-medium">{driveName(drive.path)}</span>
        {drive.label && <span className="truncate text-xs text-muted-foreground">{drive.label}</span>}
        {drive.online && <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">{formatBytes(drive.free)} free of {formatBytes(drive.total)}</span>}
      </div>
      {!drive.online ? (
        <p className="text-sm text-destructive">Not reachable right now.</p>
      ) : (
        <>
          <ShareBar
            title={driveName(drive.path)}
            format={formatBytes}
            total={total}
            height={12}
            parts={[...parts, { key: "free", label: "Free", value: drive.free ?? 0, color: "var(--chart-scale-01)" }]}
          />
          <p className={cn("text-xs tabular-nums", soon ? "font-medium text-warning" : "text-muted-foreground")}>
            {drive.days_until_full !== null ? fullIn(drive.days_until_full) : "Not filling up"}
            <span className="font-normal text-muted-foreground"> · {formatBytes(drive.added_recently)} added in {drive.pace_days} days</span>
          </p>
        </>
      )}
    </li>
  );
}

export function DrivesPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", "drives"], queryFn: () => api<DashboardDrive[]>("/dashboard/drives"), staleTime: 5 * 60_000 });
  return (
    <Panel title="Drives" to="/files/drive-space" action="Drive Space" className={className}>
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : !data?.length ? (
        <Link to="/files/drive-space" className="py-6 text-center text-sm font-medium text-primary hover:underline">
          Choose drives to track
        </Link>
      ) : (
        <ul className="flex flex-col gap-4">
          {data.map((d) => (
            <DriveRow key={d.path} drive={d} />
          ))}
        </ul>
      )}
    </Panel>
  );
}

// -- library growth ----------------------------------------------------------------------------------------------------

interface GrowthPoint {
  date: string;
  titles: number;
  bytes: number;
}

const monthYear = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { month: "short", year: "numeric" });
const monthOf = (d: Date) => d.toLocaleDateString(undefined, { month: "short", year: "numeric" });

/** One measure over time, the month and value under the pointer, the latest value in the corner. */
function GrowthChart({ title, points, value, format, height = 150 }: { title: string; points: GrowthPoint[]; value: (p: GrowthPoint) => number; format: (n: number) => string; height?: number }) {
  const data = points.map((p) => ({ date: new Date(`${p.date}T12:00:00`), value: value(p) }));
  const last = data[data.length - 1];
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <div className="flex items-baseline gap-2">
        <h3 className="text-sm font-medium text-muted-foreground">{title}</h3>
        <span className="ml-auto text-xl font-medium tabular-nums">{format(last?.value ?? 0)}</span>
      </div>
      <TimeArea
        data={data}
        series={[{ key: "value", label: title, color: "var(--chart-1)" }]}
        format={format}
        dateLabel={monthOf}
        height={height}
        yAxis={false}
        xTicks={4}
        ariaLabel={`${title}: ${format(data[0]?.value ?? 0)} in ${monthYear(points[0].date)} to ${format(last?.value ?? 0)} now`}
      />
    </section>
  );
}

/** Titles in the library now, and the change since the end of the month before (the points are month ends, then today). */
function TitlesFigure({ points }: { points: GrowthPoint[] }) {
  const last = points[points.length - 1];
  const month = last.date.slice(0, 7);
  const before = [...points].reverse().find((p) => p.date.slice(0, 7) < month) ?? null;
  const change = before ? last.titles - before.titles : null;
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <h3 className="text-sm font-medium text-muted-foreground">Titles</h3>
      <p className="text-[28px] leading-none font-medium tabular-nums">{last.titles.toLocaleString()}</p>
      {change != null && (
        <p className="text-xs text-muted-foreground tabular-nums">{`${change >= 0 ? "+" : "−"}${Math.abs(change).toLocaleString()} vs ${monthYear(before!.date)}`}</p>
      )}
    </section>
  );
}

interface DayPoint {
  date: string;
  bytes: number;
  files: number;
}

const dayMonth = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

/** What downloads brought in each day, the last 30, the day's amount under the pointer. */
function DailyChart({ days }: { days: DayPoint[] }) {
  const total = days.reduce((sum, d) => sum + d.bytes, 0);
  return (
    <section className="flex min-w-0 flex-col gap-1">
      <div className="flex items-baseline gap-2">
        <h3 className="text-sm font-medium text-muted-foreground">Downloaded a Day</h3>
        <span className="ml-auto text-xl font-medium tabular-nums">{formatBytes(total)}</span>
        <span className="text-xs text-muted-foreground tabular-nums">{`${days.length} days`}</span>
      </div>
      <ColumnBars
        data={days.map((d) => ({ day: dayMonth(d.date), bytes: d.bytes, files: d.files }))}
        xKey="day"
        series={[{ key: "bytes", label: "Downloaded", color: "var(--viz-quiet-2)" }]}
        format={formatBytes}
        footer={(row) => `${Number(row.files).toLocaleString()} file${row.files === 1 ? "" : "s"}`}
        height={120}
        maxLabels={3}
        ariaLabel={`Downloaded a day: ${formatBytes(total)} in the last ${days.length} days`}
      />
    </section>
  );
}

export function GrowthPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", "growth"], queryFn: () => api<GrowthPoint[]>("/dashboard/growth"), staleTime: 10 * 60_000 });
  const daily = useQuery({ queryKey: ["dashboard", "downloaded"], queryFn: () => api<DayPoint[]>("/dashboard/downloaded"), staleTime: 5 * 60_000 });
  return (
    <Panel title="Library Growth" className={className}>
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : !data?.length ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing on disk yet.</p>
      ) : (
        <div className="grid grid-cols-1 gap-x-8 gap-y-6 lg:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
          <GrowthChart title="On Disk" points={data} value={(p) => p.bytes} format={(n) => formatBytes(n)} height={260} />
          <div className="flex min-w-0 flex-col gap-6">
            <TitlesFigure points={data} />
            {daily.data?.length ? <DailyChart days={daily.data} /> : null}
          </div>
        </div>
      )}
    </Panel>
  );
}
