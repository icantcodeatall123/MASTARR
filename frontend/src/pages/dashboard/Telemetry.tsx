import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, LoaderCircle, MonitorPlay } from "lucide-react";
import { Link } from "react-router";
import { FlowBits } from "@/components/ui/flow";
import { TimeArea } from "@/components/viz";
import { api } from "@/lib/api";
import { useNow } from "@/lib/clock";
import { usePreference } from "@/lib/preferences";
import { useRealtimeState } from "@/lib/realtime";
import { formatBits, THROUGHPUT_KEY, type ThroughputPoint, type ThroughputSeries } from "@/lib/throughput";
import type { QueueSnapshot } from "@/lib/types";
import { cn, formatBytes, formatEta } from "@/lib/utils";
import { DownloadingNow } from "./Downloading";
import { NowPlayingStreams } from "./NowPlaying";

/** The dashboard's Live tile: what goes in and out (mastarr/throughput.py: the download client's download speed in;
 * Plex's streams and the client's upload out, mirrored under it, each half on its own scale) over 15 minutes, an hour or a day,
 * next to Mastarr's own readouts (mastarr/dashboard.py `system`, fetched again whenever a task starts or ends), with
 * what's playing on Plex and what's downloading under it. */

interface SystemInfo {
  version: string;
  started_at: string;
  database: number;
  indexers: { total: number; enabled: number; failing: number };
  download_clients: number;
  next_task: { title: string; at: string } | null;
  running: string[];
}

const WINDOWS = [
  { value: 900, label: "15 min", since: "15 min ago" },
  { value: 3600, label: "1 hr", since: "1 hr ago" },
  { value: 86400, label: "24 hr", since: "24 hr ago" },
] as const;
type Span = (typeof WINDOWS)[number]["value"];
const isSpan = (v: unknown): v is Span => WINDOWS.some((w) => w.value === v);

const out = (p: ThroughputPoint): number | null => (p.stream == null && p.up == null ? null : (p.stream ?? 0) + (p.up ?? 0));

/** Text that changes every second (the uptime, a countdown), in a leaf of its own so only it renders again. */
function Ticking({ text }: { text: (now: number) => string }) {
  return <>{text(useNow())}</>;
}

function uptime(ms: number): string {
  const s = Math.max(0, Math.floor(ms / 1000));
  const d = Math.floor(s / 86400);
  const clock = [Math.floor((s % 86400) / 3600), Math.floor((s % 3600) / 60), s % 60].map((n) => String(n).padStart(2, "0")).join(":");
  return d ? `${d}d ${clock}` : clock;
}

const SERIES = {
  down: { label: "Download", line: "var(--chart-1)", swatch: "bg-primary" },
  stream: { label: "Streams", line: "var(--viz-tv)", swatch: "bg-viz-tv" },
  up: { label: "Upload", line: "var(--viz-music)", swatch: "bg-viz-music" },
} as const;

/** In above, out below, each on its own scale (a film streaming next to a big download still shows), over the
 * window; a client that didn't answer reads as nothing moving. */
function LiveChart({ series, now, plex }: { series: ThroughputSeries; now: number; plex: boolean }) {
  const start = now - series.window * 1000;
  const points = series.points.filter((p) => p.at >= start - series.step * 1000 && p.at <= now + 5000);
  const time = (d: Date) => d.toLocaleTimeString([], series.window > 3600 ? { hour: "numeric", minute: "2-digit" } : { hour: "numeric", minute: "2-digit", second: "2-digit" });
  const rows = points.map((p) => ({ date: new Date(p.at), down: p.down ?? 0, out: out(p) ?? 0, stream: p.stream ?? 0 }));
  const since = WINDOWS.find((w) => w.value === series.window)?.since ?? "";
  if (rows.length < 2) return <div className="grid h-[262px] place-items-center text-sm text-muted-foreground">Collecting samples…</div>;
  return (
    <div className="flex flex-col gap-1">
      <ChartLabel icon={ArrowDown} text="In" />
      <TimeArea data={rows} series={[{ key: "down", label: SERIES.down.label, color: SERIES.down.line }]} format={formatBits} dateLabel={time} height={130} xTicks={0} animate={false} ariaLabel={`In ${formatBits(series.latest?.down)}`} />
      <ChartLabel icon={ArrowUp} text="Out" />
      <TimeArea
        data={rows}
        series={[
          { key: "out", label: plex ? "Out" : SERIES.up.label, color: SERIES.up.line },
          ...(plex ? [{ key: "stream", label: SERIES.stream.label, color: SERIES.stream.line }] : []),
        ]}
        format={formatBits}
        dateLabel={time}
        height={118}
        xTicks={0}
        animate={false}
        ariaLabel={`Out ${formatBits(series.latest ? out(series.latest) : null)}`}
      />
      <div className="flex justify-between pl-[68px] text-[11px] text-muted-foreground tabular-nums">
        <span>{since}</span>
        <span>Now</span>
      </div>
    </div>
  );
}

function ChartLabel({ icon: Icon, text }: { icon: typeof ArrowDown; text: string }) {
  return (
    <span className="flex items-center gap-1 text-[11px] font-medium text-muted-foreground">
      <Icon className="size-3" aria-hidden />
      {text}
    </span>
  );
}

function Readout({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("flex min-w-0 flex-col gap-0.5 border-t pt-2.5", className)}>
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="truncate text-[17px] leading-snug font-medium tabular-nums">{children}</dd>
    </div>
  );
}

function Rate({ icon: Icon, label, swatch, value, detail, tone }: { icon: typeof ArrowDown; label: string; swatch: string; value: React.ReactNode; detail?: string; tone: string }) {
  return (
    <div className="flex items-center gap-2.5">
      <span className={cn("grid size-8 shrink-0 place-items-center rounded-full", tone)}>
        <Icon className="size-4" aria-hidden />
      </span>
      <div>
        <p className="flex items-center gap-1.5 text-xs font-medium text-muted-foreground">
          <span className={cn("h-0.5 w-2.5 rounded-full", swatch)} aria-hidden />
          {label}
          {detail && <span className="font-normal">{detail}</span>}
        </p>
        <p className="text-[28px] leading-none font-medium tracking-[-0.02em] tabular-nums">{value}</p>
      </div>
    </div>
  );
}

function SpanToggle({ value, onChange }: { value: Span; onChange: (v: Span) => void }) {
  return (
    <div className="inline-flex rounded-lg border p-0.5" role="group" aria-label="Graph window">
      {WINDOWS.map((w) => (
        <button
          key={w.value}
          type="button"
          aria-pressed={value === w.value}
          onClick={() => onChange(w.value)}
          className={cn("rounded-md px-2.5 py-1 text-xs font-medium transition-colors", value === w.value ? "bg-secondary text-foreground" : "text-muted-foreground hover:text-foreground")}
        >
          {w.label}
        </button>
      ))}
    </div>
  );
}

export function LiveTile({ plex, className }: { plex: boolean; className?: string }) {
  const [span, setSpan] = usePreference<Span>("dashboard.liveWindow", 3600, isSpan);
  const { data: series, dataUpdatedAt } = useQuery({
    queryKey: [...THROUGHPUT_KEY, span],
    queryFn: () => api<ThroughputSeries>(`/dashboard/throughput?window=${span}`),
    refetchInterval: 40_000, // keeps the server sampling (it stops 45 s after the last ask); samples arrive as events
    placeholderData: keepPreviousData,
  });
  const { data: queue } = useQuery({ queryKey: ["queue"], queryFn: () => api<QueueSnapshot>("/queue"), staleTime: 30_000 });
  const { data: system } = useQuery({ queryKey: ["system", "tasks", "dashboard"], queryFn: () => api<SystemInfo>("/dashboard/system"), staleTime: 60_000 });
  const realtime = useRealtimeState();
  const latest = series?.latest;
  // the chart moves on once a step (5 s to 6 min, by window) and with each sample, not every second: in a day's window
  // a second is a hundredth of a pixel, and drawing it again kept the whole tile busy
  const ticked = useNow(Math.max(1000, (series?.step ?? 1) * 1000)) + (series ? series.now - dataUpdatedAt : 0);
  const now = Math.max(ticked, latest?.at ?? 0);
  const connected = realtime === "open";
  const indexers = system?.indexers;
  const next = system?.next_task;
  const label = WINDOWS.find((w) => w.value === span)?.label ?? "";
  return (
    <section className={cn("relative overflow-hidden rounded-xl border bg-card text-card-foreground", className)} aria-label="Live">
      <div className="relative grid gap-x-8 gap-y-5 p-5 lg:grid-cols-[minmax(0,1fr)_minmax(0,21rem)]">
        <div className="flex min-w-0 flex-col gap-5">
          <div className="flex flex-wrap items-center gap-x-7 gap-y-3">
            <h2 className="flex items-center gap-2 text-[19px] font-medium">
              <span className={cn("size-2 rounded-full", connected ? "bg-success" : "bg-warning")} aria-label={connected ? "Connected" : "Reconnecting"} />
              Live
            </h2>
            <Rate icon={ArrowDown} label="Download" swatch={SERIES.down.swatch} value={<FlowBits bytesPerSecond={latest?.down} />} tone="bg-primary/15 text-primary" />
            {plex && (
              <Rate
                icon={MonitorPlay}
                label="Streams"
                swatch={SERIES.stream.swatch}
                detail={latest?.streams ? String(latest.streams) : undefined}
                value={<FlowBits bytesPerSecond={latest?.stream} />}
                tone="bg-viz-tv/15 text-viz-tv"
              />
            )}
            <Rate icon={ArrowUp} label="Upload" swatch={SERIES.up.swatch} value={<FlowBits bytesPerSecond={latest?.up} />} tone="bg-viz-music/15 text-viz-music" />
            <div className="ml-auto">
              <SpanToggle value={span} onChange={setSpan} />
            </div>
          </div>
          {series ? <LiveChart key={series.window} series={series} now={now} plex={plex} /> : <div className="h-[226px]" />}
        </div>
        <dl className="grid grid-cols-2 content-start gap-x-5 gap-y-3">
          <Readout label="Download client">
            {!queue ? (
              "—"
            ) : !queue.configured ? (
              <Link to="/settings/download-client" className="text-primary hover:underline">
                Not set up
              </Link>
            ) : (
              <span className="flex items-center gap-1.5">
                <span className={cn("size-1.5 shrink-0 rounded-full", queue.error ? "bg-destructive" : "bg-success")} aria-hidden />
                <span className="truncate">{queue.error ? "Not answering" : (queue.client_name ?? "Online")}</span>
              </span>
            )}
          </Readout>
          <Readout label="Indexers">
            {indexers ? (
              <Link to="/settings/indexers" className={cn("hover:underline", indexers.failing > 0 && "text-warning")}>
                {indexers.enabled - indexers.failing} of {indexers.enabled} up
              </Link>
            ) : (
              "—"
            )}
          </Readout>
          <Readout label={`Peak in, ${label}`}>{formatBits(series?.peak.down)}</Readout>
          <Readout label={`Peak out, ${label}`}>{formatBits(series?.peak.out)}</Readout>
          <Readout label={system?.running.length ? "Running now" : "Next task"} className="col-span-2">
            {system?.running.length ? (
              <span className="flex items-center gap-1.5">
                <LoaderCircle className="size-4 shrink-0 text-primary motion-safe:animate-spin" aria-hidden />
                <span className="truncate">{system.running.join(", ")}</span>
              </span>
            ) : next ? (
              <Link to="/system/schedules" className="flex items-baseline gap-2 hover:underline">
                <span className="min-w-0 truncate">{next.title}</span>
                <span className="ml-auto shrink-0 text-sm font-normal text-muted-foreground">
                  <Ticking text={(at) => `in ${formatEta(Math.max(1, (new Date(next.at).getTime() - at) / 1000))}`} />
                </span>
              </Link>
            ) : (
              "—"
            )}
          </Readout>
          <Readout label="Database">{system ? formatBytes(system.database) : "—"}</Readout>
          <Readout label="Up for">{system ? <Ticking text={(at) => uptime(at - new Date(system.started_at).getTime())} /> : "—"}</Readout>
          <Readout label="Version" className="col-span-2">
            {system ? system.version : "—"}
          </Readout>
        </dl>
      </div>
      {plex && <NowPlayingStreams />}
      <DownloadingNow />
    </section>
  );
}
