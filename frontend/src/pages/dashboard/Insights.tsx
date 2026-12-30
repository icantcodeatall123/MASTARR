import { useQuery } from "@tanstack/react-query";
import { Skeleton } from "@/components/ui/misc";
import { ColumnBars, Dial, HourDial, RankBars, ShareBar, VizLegend } from "@/components/viz";
import { api } from "@/lib/api";
import type { MediaType } from "@/lib/types";
import { cn, formatBytes, formatEta } from "@/lib/utils";
import { Panel } from "./Panels";

/** The dashboard's instrument panels (mastarr/dashboard.py `library` and `pipeline`): what the library is made of,
 * how downloads moved lately, where grabs come from, and the hour of the day imports land. */

// -- shared marks ------------------------------------------------------------------------------------------------------

const pct = (part: number, total: number) => (total > 0 ? (part / total) * 100 : 0);
const percent = (part: number, total: number) => `${Math.round(pct(part, total))}%`;

interface Row {
  label: string;
  value: number;
  title?: string;
}

/** Counts as bars against the largest, the count and its share beside each. */
function BarList({ rows, total, empty, unit }: { rows: Row[]; total: number; empty: string; unit: string }) {
  return <RankBars rows={rows.map((r) => ({ label: r.label, value: r.value, detail: percent(r.value, total) }))} empty={empty} unit={unit} labelWidth={120} />;
}

function Section({ title, aside, children, className }: { title: string; aside?: string; children: React.ReactNode; className?: string }) {
  return (
    <section className={cn("flex min-w-0 flex-col gap-3", className)}>
      <div className="flex items-baseline gap-2">
        <h3 className="text-sm font-medium text-muted-foreground">{title}</h3>
        {aside && <span className="ml-auto text-xs text-muted-foreground tabular-nums">{aside}</span>}
      </div>
      {children}
    </section>
  );
}

// -- Library Makeup ----------------------------------------------------------------------------------------------------

interface Bucket {
  label: string;
  files: number;
  bytes: number;
}

interface LibraryStats {
  movies: { total: number; on_disk: number; monitored_on_disk: number; resolutions: Bucket[] };
  series: { total: number; episodes: number; episodes_on_disk: number; monitored_on_disk: number; resolutions: Bucket[] };
  files: number;
  bytes: number;
  analyzed: number;
  run_time: number;
  codecs: { name: string; files: number }[];
  hdr: { dolby_vision: number; hdr10_plus: number; hdr: number; sdr: number };
  audio: { atmos: number; lossless: number; surround: number; stereo: number };
  groups: { name: string; files: number }[];
}

type WantedTotals = Record<MediaType, { missing: number; cutoff: number; stopped: number }>;

/** Resolutions from the most pixels down: one blue, lighter as they drop; Unknown in gray. */
const RAMP: Record<string, string> = {
  "2160p": "var(--chart-1)",
  "1080p": "var(--viz-quiet-strong)",
  "720p": "var(--viz-quiet-2)",
  SD: "var(--viz-quiet)",
  Unknown: "color-mix(in oklab, var(--muted-foreground) 45%, transparent)",
};

function ResolutionMeter({ label, buckets }: { label: string; buckets: Bucket[] }) {
  const total = buckets.reduce((sum, b) => sum + b.files, 0);
  return (
    <div className="flex flex-col gap-1.5">
      <div className="flex items-baseline gap-2 text-sm">
        <span className="font-medium">{label}</span>
        <span className="ml-auto text-xs text-muted-foreground tabular-nums">{`${total.toLocaleString()} files`}</span>
      </div>
      <ShareBar title={label} parts={buckets.map((b) => ({ key: b.label, label: b.label, value: b.files, color: RAMP[b.label] ?? RAMP.Unknown }))} format={(n) => `${n.toLocaleString()} files`} />
    </div>
  );
}

function days(seconds: number): string {
  const d = seconds / 86400;
  return d >= 1 ? `${Math.round(d).toLocaleString()} day${Math.round(d) === 1 ? "" : "s"} of video` : `${Math.round(seconds / 3600)} hours of video`;
}

function Capability({ label, value, total }: { label: string; value: number; total: number }) {
  return (
    <div className="flex min-w-0 flex-col gap-1 border-t pt-2.5">
      <dt className="truncate text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="flex items-baseline gap-1.5">
        <span className="text-[17px] leading-snug font-medium tabular-nums">{value.toLocaleString()}</span>
        <span className="text-xs text-muted-foreground tabular-nums">{percent(value, total)}</span>
      </dd>
    </div>
  );
}

const TOP_CODECS = 4;

export function LibraryMakeupPanel({ className }: { className?: string }) {
  const { data, isLoading } = useQuery({ queryKey: ["dashboard", "library"], queryFn: () => api<LibraryStats>("/dashboard/library"), staleTime: 10 * 60_000 });
  const { data: wanted } = useQuery({ queryKey: ["wanted", "totals"], queryFn: () => api<WantedTotals>("/dashboard/wanted"), staleTime: 60_000 });
  const codecs = data?.codecs ?? [];
  const other = codecs.slice(TOP_CODECS).reduce((sum, c) => sum + c.files, 0);
  const codecRows: Row[] = [...codecs.slice(0, TOP_CODECS).map((c) => ({ label: c.name, value: c.files })), ...(other ? [{ label: "Other", value: other, title: codecs.slice(TOP_CODECS).map((c) => c.name).join(", ") }] : [])];
  return (
    <Panel title="Library Makeup" className={className}>
      {isLoading || !data ? (
        <Skeleton className="h-96 rounded-xl" />
      ) : data.files === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing on disk yet.</p>
      ) : (
        <>
          <p className="-mt-2 text-sm text-muted-foreground tabular-nums">
            {data.analyzed > 0 && <span className="font-medium text-foreground">{days(data.run_time)}</span>}
            {data.analyzed > 0 && " · "}
            {data.files.toLocaleString()} files · {formatBytes(data.bytes)}
          </p>
          <div className="grid grid-cols-2 gap-4 sm:grid-cols-4">
            <Dial label="Movies" part={data.movies.on_disk} total={data.movies.on_disk + (wanted?.movie.missing ?? 0)} caption={`${data.movies.on_disk.toLocaleString()} of ${(data.movies.on_disk + (wanted?.movie.missing ?? 0)).toLocaleString()}`} />
            <Dial label="Episodes" part={data.series.episodes_on_disk} total={data.series.episodes_on_disk + (wanted?.tv.missing ?? 0)} caption={`${data.series.episodes_on_disk.toLocaleString()} of ${(data.series.episodes_on_disk + (wanted?.tv.missing ?? 0)).toLocaleString()}`} />
            <Dial label="Movies at cutoff" part={Math.max(0, data.movies.monitored_on_disk - (wanted?.movie.cutoff ?? 0))} total={data.movies.monitored_on_disk} caption={`${(wanted?.movie.cutoff ?? 0).toLocaleString()} to upgrade`} />
            <Dial label="Episodes at cutoff" part={Math.max(0, data.series.monitored_on_disk - (wanted?.tv.cutoff ?? 0))} total={data.series.monitored_on_disk} caption={`${(wanted?.tv.cutoff ?? 0).toLocaleString()} to upgrade`} />
          </div>
          <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,260px),1fr))] gap-x-8 gap-y-5">
            <Section title="Resolution">
              <ResolutionMeter label="Movies" buckets={data.movies.resolutions} />
              <ResolutionMeter label="Episodes" buckets={data.series.resolutions} />
              <ul className="flex flex-wrap gap-x-3.5 gap-y-1 text-xs text-muted-foreground">
                {Object.entries(RAMP).map(([label, swatch]) => (
                  <li key={label} className="flex items-center gap-1.5">
                    <span className="size-2 rounded-full" style={{ background: swatch }} aria-hidden />
                    {label}
                  </li>
                ))}
              </ul>
            </Section>
            <Section title="Video Codecs" aside={data.analyzed < data.files ? `${data.analyzed.toLocaleString()} analyzed` : undefined}>
              <BarList rows={codecRows} total={data.analyzed} empty="No files analyzed yet." unit="Files" />
            </Section>
          </div>
          {data.analyzed > 0 && (
            <dl className="grid grid-cols-3 gap-x-5 gap-y-3 sm:grid-cols-6">
              <Capability label="Dolby Vision" value={data.hdr.dolby_vision} total={data.analyzed} />
              <Capability label="HDR10+" value={data.hdr.hdr10_plus} total={data.analyzed} />
              <Capability label="HDR" value={data.hdr.hdr} total={data.analyzed} />
              <Capability label="Atmos" value={data.audio.atmos} total={data.analyzed} />
              <Capability label="Lossless audio" value={data.audio.lossless} total={data.analyzed} />
              <Capability label="Surround" value={data.audio.surround} total={data.analyzed} />
            </dl>
          )}
        </>
      )}
    </Panel>
  );
}

// -- Pipeline ----------------------------------------------------------------------------------------------------------

interface PipelineDay {
  date: string;
  grabbed: number;
  imported: number;
  failed: number;
}

interface PipelineStats {
  days: PipelineDay[];
  window_days: number;
  totals: { grabbed: number; imported: number; failed: number; upgrades: number };
  success_rate: number | null;
  median_wait: number | null;
  sources: { source: string; grabs: number }[];
  indexers: { name: string; grabs: number }[];
  hours: number[];
}

const usePipeline = () => useQuery({ queryKey: ["dashboard", "pipeline"], queryFn: () => api<PipelineStats>("/dashboard/pipeline"), staleTime: 5 * 60_000 });

const dayMonth = (iso: string) => new Date(`${iso}T12:00:00`).toLocaleDateString(undefined, { day: "numeric", month: "short" });

function Stat({ label, value, tone }: { label: string; value: string; tone?: string }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5 border-t pt-2.5">
      <dt className="truncate text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className={cn("text-[22px] leading-tight font-medium tabular-nums", tone)}>{value}</dd>
    </div>
  );
}

/** Two weeks a column a day: imported in grey under failed in red, the day's grabs too under the pointer; it fills the
 * card's height (the Sources card beside it sets the row's). */
function PipelineChart({ days }: { days: PipelineDay[] }) {
  return (
    <div className="flex min-h-0 min-w-0 flex-1 flex-col gap-2">
      <VizLegend
        items={[
          { label: "Imported", color: "var(--viz-quiet-2)" },
          { label: "Failed", color: "var(--destructive)" },
        ]}
      />
      <ColumnBars
        data={days.map((d) => ({ ...d, day: dayMonth(d.date) }))}
        xKey="day"
        stacked
        series={[
          { key: "imported", label: "Imported", color: "var(--viz-quiet-2)" },
          { key: "failed", label: "Failed", color: "var(--destructive)" },
        ]}
        footer={(row) => `${Number(row.grabbed).toLocaleString()} grabbed`}
        height="fill"
        maxLabels={7}
        ariaLabel={`Imports a day: ${days.map((d) => d.imported).join(", ")}`}
      />
    </div>
  );
}

export function PipelinePanel({ className }: { className?: string }) {
  const { data, isLoading } = usePipeline();
  const rate = data?.success_rate;
  return (
    <Panel title="Pipeline" to="/activity/history" action="History" className={className}>
      {isLoading || !data ? (
        <Skeleton className="h-72 rounded-xl" />
      ) : (
        <>
          <dl className="grid grid-cols-3 gap-x-5 gap-y-3 md:grid-cols-6">
            <Stat label="Grabbed" value={data.totals.grabbed.toLocaleString()} />
            <Stat label="Imported" value={data.totals.imported.toLocaleString()} />
            <Stat label="Failed" value={data.totals.failed.toLocaleString()} tone={data.totals.failed > 0 ? "text-destructive" : undefined} />
            <Stat label="Success rate" value={rate != null ? `${Math.round(rate * 100)}%` : "—"} />
            <Stat label="Grab to import" value={data.median_wait != null ? formatEta(Math.max(1, data.median_wait)) : "—"} />
            <Stat label="Upgrades" value={data.totals.upgrades.toLocaleString()} />
          </dl>
          <p className="-mt-1 text-xs text-muted-foreground">{`Last ${data.window_days} days`}</p>
          <PipelineChart days={data.days} />
        </>
      )}
    </Panel>
  );
}

// -- Sources -----------------------------------------------------------------------------------------------------------

const SOURCE_LABEL: Record<string, string> = { rss: "RSS", search: "Automatic search", userInvokedSearch: "Search", interactiveSearch: "Interactive search" };

export function SourcesPanel({ className }: { className?: string }) {
  const { data, isLoading } = usePipeline();
  const { data: library } = useQuery({ queryKey: ["dashboard", "library"], queryFn: () => api<LibraryStats>("/dashboard/library"), staleTime: 10 * 60_000 });
  const grabs = data?.totals.grabbed ?? 0;
  return (
    <Panel title="Sources" to="/settings/indexers" action="Indexers" className={className}>
      {isLoading || !data ? (
        <Skeleton className="h-72 rounded-xl" />
      ) : (
        <>
          <Section title="Grab Sources" aside={`${data.window_days} days`}>
            <BarList rows={data.sources.map((s) => ({ label: SOURCE_LABEL[s.source] ?? "Other", value: s.grabs }))} total={grabs} empty="Nothing grabbed lately." unit="Grabs" />
          </Section>
          <Section title="Indexers" aside={`${data.window_days} days`}>
            <BarList rows={data.indexers.map((s) => ({ label: s.name, value: s.grabs }))} total={grabs} empty="Nothing grabbed lately." unit="Grabs" />
          </Section>
          {library && library.groups.length > 0 && (
            <Section title="Release Groups" aside="In the library">
              <BarList rows={library.groups.map((g) => ({ label: g.name, value: g.files }))} total={library.files} empty="" unit="Files" />
            </Section>
          )}
        </>
      )}
    </Panel>
  );
}

// -- Import Clock ------------------------------------------------------------------------------------------------------

const hourLabel = (h: number) => new Date(2000, 0, 1, h).toLocaleTimeString(undefined, { hour: "numeric" });
export function ImportClockPanel({ className }: { className?: string }) {
  const { data, isLoading } = usePipeline();
  const hours = data?.hours ?? [];
  const total = hours.reduce((sum, n) => sum + n, 0);
  const busiest = hours.indexOf(Math.max(0, ...hours));
  return (
    <Panel title="Import Clock" className={className}>
      {isLoading || !data ? (
        <Skeleton className="h-72 rounded-xl" />
      ) : total === 0 ? (
        <p className="py-6 text-center text-sm text-muted-foreground">Nothing imported lately.</p>
      ) : (
        <div className="flex flex-1 flex-col items-center justify-center gap-2">
          <HourDial hours={hours} unit="imports" hourLabel={hourLabel} label={`Imports by hour, the last ${data.window_days} days: most at ${hourLabel(busiest)}`} />
          <p className="text-xs text-muted-foreground tabular-nums">
            {total.toLocaleString()} imports · {data.window_days} days
          </p>
        </div>
      )}
    </Panel>
  );
}
