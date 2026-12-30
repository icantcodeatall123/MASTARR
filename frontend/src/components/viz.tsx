import { curveMonotoneX } from "d3-shape";
import type { ReactNode } from "react";
import { Area } from "@/components/charts/area";
import { AreaChart } from "@/components/charts/area-chart";
import { Bar } from "@/components/charts/bar";
import { BarChart } from "@/components/charts/bar-chart";
import { BarXAxis } from "@/components/charts/bar-x-axis";
import { BarYAxis } from "@/components/charts/bar-y-axis";
import { Gauge } from "@/components/charts/gauge";
import { Grid } from "@/components/charts/grid";
import { RadialAxis } from "@/components/charts/radial-axis";
import { RadialBar } from "@/components/charts/radial-bar";
import { RadialCenter } from "@/components/charts/radial-center";
import { RadialChart } from "@/components/charts/radial-chart";
import { Ring } from "@/components/charts/ring";
import { RingCenter } from "@/components/charts/ring-center";
import { RingChart } from "@/components/charts/ring-chart";
import { ChartTooltip } from "@/components/charts/tooltip";
import { XAxis } from "@/components/charts/x-axis";
import { YAxis } from "@/components/charts/y-axis";
import { cn } from "@/lib/utils";

/**
 * Mastarr's charts, all drawn with bklit-ui (src/components/charts, copied from its registry; colours come from the
 * `--chart-*` tokens in index.css, tied to the theme). Pages use these, not the bklit pieces, so every chart shares one
 * look: thin marks, a dashed recessive grid, tooltips with the values written out, the accent for single series.
 */

export interface VizSeries {
  key: string;
  label: string;
  /** A CSS colour, usually a token: `var(--chart-1)`, `var(--viz-tv)`... */
  color: string;
}

/** The tooltip body every chart uses: a title, then a swatch, label and value a row. */
export function VizTip({ title, rows, footer }: { title: ReactNode; rows: { color?: string; label: string; value: string }[]; footer?: ReactNode }) {
  return (
    <div className="flex min-w-40 flex-col gap-1 px-3 py-2.5 text-xs">
      <p className="mb-0.5 font-medium text-foreground tabular-nums">{title}</p>
      {rows.map((r) => (
        <p key={r.label} className="flex items-center gap-2 leading-5">
          {r.color && <span className="size-2 shrink-0 rounded-full" style={{ background: r.color }} aria-hidden />}
          <span className="text-muted-foreground">{r.label}</span>
          <span className="ml-auto pl-3 font-medium text-foreground tabular-nums">{r.value}</span>
        </p>
      ))}
      {footer && <div className="mt-0.5 text-muted-foreground tabular-nums">{footer}</div>}
    </div>
  );
}

export function VizLegend({ items, className }: { items: { label: string; color: string; value?: string }[]; className?: string }) {
  return (
    <ul className={cn("flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground", className)}>
      {items.map((i) => (
        <li key={i.label} className="inline-flex items-center gap-1.5">
          <span className="size-2 rounded-full" style={{ background: i.color }} aria-hidden />
          {i.label}
          {i.value && <span className="font-medium text-foreground tabular-nums">{i.value}</span>}
        </li>
      ))}
    </ul>
  );
}

const num = (v: unknown) => (typeof v === "number" && Number.isFinite(v) ? v : 0);

// -- over time ---------------------------------------------------------------------------------------------------------

/**
 * Measures over time as areas: a 2px line over a fading fill, a crosshair and the values under the pointer. Rows need a
 * `date` (Date). Areas overlap (not stacked): list the largest first.
 */
export function TimeArea({
  data,
  series,
  format,
  dateLabel,
  height = 160,
  yAxis = true,
  xTicks = 5,
  ariaLabel,
  className,
  animate = true,
}: {
  data: (Record<string, unknown> & { date: Date })[];
  series: VizSeries[];
  format: (n: number) => string;
  dateLabel: (d: Date) => string;
  height?: number;
  yAxis?: boolean;
  xTicks?: number;
  ariaLabel: string;
  className?: string;
  animate?: boolean;
}) {
  return (
    <div role="img" aria-label={ariaLabel} className={cn("w-full", className)}>
      <AreaChart
        data={data}
        aspectRatio="auto"
        style={{ height }}
        margin={{ top: 12, right: 8, bottom: xTicks ? 26 : 4, left: yAxis ? 68 : 8 }}
        animationDuration={animate ? 900 : 0}
      >
        <Grid horizontal numTicksRows={4} />
        {series.map((s) => (
          <Area key={s.key} dataKey={s.key} fill={s.color} stroke={s.color} strokeWidth={2} fillOpacity={0.28} curve={curveMonotoneX} animate={animate} />
        ))}
        {xTicks > 0 && <XAxis numTicks={xTicks} />}
        {yAxis && <YAxis numTicks={4} formatValue={format} />}
        <ChartTooltip
          showDatePill={false}
          content={({ point }) => (
            <VizTip title={dateLabel(point.date as Date)} rows={series.map((s) => ({ color: s.color, label: s.label, value: format(num(point[s.key])) }))} />
          )}
        />
      </AreaChart>
    </div>
  );
}

// -- categories --------------------------------------------------------------------------------------------------------

/**
 * Bars a category (a day, an hour, a weekday), stacked or side by side, with the values under the pointer. `label`
 * names a row for the axis and the tooltip.
 */
export function ColumnBars({
  data,
  xKey,
  series,
  stacked = false,
  format = (n) => n.toLocaleString(),
  title,
  footer,
  height = 160,
  maxLabels = 8,
  yAxis = false,
  ariaLabel,
  className,
}: {
  data: Record<string, unknown>[];
  xKey: string;
  series: VizSeries[];
  stacked?: boolean;
  format?: (n: number) => string;
  /** The tooltip's title for a row; the category by default. */
  title?: (row: Record<string, unknown>) => ReactNode;
  footer?: (row: Record<string, unknown>) => ReactNode;
  /** Pixels, or "fill" to take the rest of a flex column (at least 150px). */
  height?: number | "fill";
  maxLabels?: number;
  yAxis?: boolean;
  ariaLabel: string;
  className?: string;
}) {
  return (
    <div role="img" aria-label={ariaLabel} className={cn("w-full", height === "fill" && "min-h-[150px] flex-1", className)} style={height === "fill" ? undefined : { height }}>
      <BarChart
        data={data}
        xDataKey={xKey}
        aspectRatio="auto"
        className="h-full"
        stacked={stacked}
        stackGap={stacked ? 2 : 0}
        barGap={data.length > 20 ? 0.18 : 0.28}
        margin={{ top: 8, right: 4, bottom: 34, left: yAxis ? 40 : 4 }}
        animationDuration={800}
      >
        <Grid horizontal numTicksRows={4} />
        {series.map((s) => (
          <Bar key={s.key} dataKey={s.key} fill={s.color} lineCap="round" stackGap={stacked ? 2 : 0} fadedOpacity={0.35} minBarHeight={stacked ? 0 : 2} />
        ))}
        <BarXAxis maxLabels={maxLabels} />
        <ChartTooltip
          showDatePill={false}
          content={({ point }) => (
            <VizTip
              title={title ? title(point) : String(point[xKey])}
              rows={series.map((s) => ({ color: s.color, label: s.label, value: format(num(point[s.key])) }))}
              footer={footer?.(point)}
            />
          )}
        />
      </BarChart>
    </div>
  );
}

// -- ranked lists ------------------------------------------------------------------------------------------------------

export interface RankRow {
  key?: string;
  label: string;
  value: number;
  /** Written beside the value (a share, a watch time). */
  detail?: string;
}

const RANK_ROW = 30;

/**
 * A ranked list as horizontal bars against the largest: the label at the left, the value (and its detail) at the right,
 * the row's figures again under the pointer.
 */
export function RankBars({
  rows,
  format = (n) => n.toLocaleString(),
  labelWidth = 132,
  color = "var(--chart-1)",
  quiet = "var(--viz-quiet)",
  highlight = 0,
  empty = "Nothing yet.",
  unit,
}: {
  rows: RankRow[];
  format?: (n: number) => string;
  labelWidth?: number;
  /** The accent, on the `highlight` row only (the leader); the rest are `quiet`. */
  color?: string;
  quiet?: string;
  highlight?: number | null;
  empty?: string;
  /** The value's name in the tooltip ("plays", "grabs"...). */
  unit?: string;
}) {
  if (rows.length === 0) return empty ? <p className="py-2 text-sm text-muted-foreground">{empty}</p> : null;
  // a label can repeat (two indexers by one name): the axis keys rows by label, so make them unique
  const seen = new Map<string, number>();
  const data = rows.map((r, i) => {
    const n = (seen.get(r.label) ?? 0) + 1;
    seen.set(r.label, n);
    const lead = i === highlight;
    return { name: n > 1 ? `${r.label} (${n})` : r.label, value: r.value, detail: r.detail, lead: lead ? r.value : 0, rest: lead ? 0 : r.value };
  });
  return (
    <div className="flex w-full min-w-0 items-stretch gap-3" role="img" aria-label={rows.map((r) => `${r.label} ${format(r.value)}`).join(", ")}>
      <div className="min-w-0 flex-1" style={{ height: rows.length * RANK_ROW }}>
        <BarChart
          data={data}
          xDataKey="name"
          orientation="horizontal"
          stacked
          aspectRatio="auto"
          className="h-full"
          barGap={0.42}
          margin={{ top: 0, right: 4, bottom: 0, left: labelWidth }}
          animationDuration={700}
        >
          <Bar dataKey="rest" fill={quiet} lineCap="round" stackGap={2} fadedOpacity={0.35} />
          <Bar dataKey="lead" fill={color} lineCap="round" fadedOpacity={0.35} />
          <BarYAxis />
          <ChartTooltip
            content={({ point }) => (
              <VizTip title={String(point.name)} rows={[{ color: num(point.lead) > 0 ? color : quiet, label: unit ?? "Count", value: format(num(point.value)) }]} footer={point.detail ? String(point.detail) : undefined} />
            )}
          />
        </BarChart>
      </div>
      <ul className="flex shrink-0 flex-col text-right text-sm tabular-nums">
        {data.map((r) => (
          <li key={r.name} className="flex items-center justify-end gap-2" style={{ height: RANK_ROW }}>
            <span className="font-medium">{format(r.value)}</span>
            {r.detail && <span className="w-12 text-xs text-muted-foreground">{r.detail}</span>}
          </li>
        ))}
      </ul>
    </div>
  );
}

// -- shares of a whole -------------------------------------------------------------------------------------------------

export interface SharePart {
  key: string;
  label: string;
  value: number;
  color: string;
}

/**
 * A whole split into parts on one rounded bar (a drive's movies, TV, other and free space; resolutions): a 2px gap
 * between parts, every part and its share under the pointer.
 */
export function ShareBar({
  parts,
  format = (n) => n.toLocaleString(),
  total: totalProp,
  height = 12,
  title,
  ariaLabel,
}: {
  parts: SharePart[];
  format?: (n: number) => string;
  /** The whole, when the parts don't add up to it. */
  total?: number;
  height?: number;
  title: string;
  ariaLabel?: string;
}) {
  const shown = parts.filter((p) => p.value > 0);
  const total = totalProp ?? shown.reduce((n, p) => n + p.value, 0);
  const row: Record<string, unknown> = { name: title };
  for (const p of shown) row[p.key] = p.value;
  const share = (n: number) => (total > 0 ? `${((n / total) * 100).toFixed(n / total < 0.1 ? 1 : 0)}%` : "");
  return (
    <div
      className="w-full"
      style={{ height }}
      role="img"
      aria-label={ariaLabel ?? `${title}: ${shown.map((p) => `${p.label} ${format(p.value)}`).join(", ")}`}
    >
      {shown.length === 0 ? (
        <div className="size-full rounded-full bg-muted" />
      ) : (
        <BarChart
          data={[row]}
          xDataKey="name"
          orientation="horizontal"
          stacked
          stackGap={2}
          barGap={0}
          aspectRatio="auto"
          className="h-full"
          margin={{ top: 0, right: 0, bottom: 0, left: 0 }}
          animationDuration={700}
        >
          {shown.map((p) => (
            <Bar key={p.key} dataKey={p.key} fill={p.color} lineCap={height / 2} stackGap={2} fadedOpacity={1} />
          ))}
          <ChartTooltip
            showCrosshair={false}
            showDots={false}
            content={() => <VizTip title={title} rows={shown.map((p) => ({ color: p.color, label: p.label, value: `${format(p.value)} · ${share(p.value)}` }))} />}
          />
        </BarChart>
      )}
    </div>
  );
}

// -- a share as a dial -------------------------------------------------------------------------------------------------

/** A share as an arc of notches lit up to it, the percentage in the middle. */
export function Dial({ label, part, total, caption }: { label: string; part: number; total: number; caption: string }) {
  const value = total > 0 ? Math.min(100, (part / total) * 100) : 0;
  return (
    <figure className="flex min-w-0 flex-col items-center gap-1" aria-label={`${label}: ${Math.round(value)}%, ${caption}`}>
      <div className="grid w-full place-items-center">
        <Gauge
          width={132}
          height={132}
          value={value}
          centerValue={total > 0 ? Math.round(value) : undefined}
          defaultLabel=""
          suffix="%"
          totalNotches={36}
          spacing={38}
          activeFill="var(--viz-quiet-strong)"
          inactiveFill="var(--chart-scale-01)"
          inactiveFillOpacity={1}
        />
      </div>
      <figcaption className="text-center">
        <p className="text-sm font-medium">{label}</p>
        <p className="text-xs text-muted-foreground tabular-nums">{caption}</p>
      </figcaption>
    </figure>
  );
}

/** A share as a short row of notches: the capability strips under Library Makeup. */
export function NotchMeter({ value, notches = 24 }: { value: number; notches?: number }) {
  return (
    <div className="w-full" aria-hidden>
      <Gauge
        orientation="linear"
        value={Math.min(100, Math.max(0, value))}
        totalNotches={notches}
        linearHeight={8}
        notchWidthPercent={70}
        activeFill="var(--viz-quiet-strong)"
        inactiveFill="var(--chart-scale-01)"
        inactiveFillOpacity={1}
        minWidth={0}
      />
    </div>
  );
}

/** Done out of all, as a ring: the achievements' count. */
export function ProgressRing({ label, done, total, size = 112 }: { label: string; done: number; total: number; size?: number }) {
  return (
    <div className="shrink-0" style={{ width: size, height: size }} role="img" aria-label={`${done} of ${total} ${label}`}>
      <RingChart data={[{ label, value: done, maxValue: Math.max(1, total), color: "var(--viz-quiet-strong)" }]} size={size} strokeWidth={10} baseInnerRadius={size / 2 - 18} padding={2}>
        <Ring index={0} lineCap="round" />
        <RingCenter defaultLabel={`of ${total}`} />
      </RingChart>
    </div>
  );
}

// -- round the clock ---------------------------------------------------------------------------------------------------

/** Counts an hour round a 24-hour dial (midnight at the top), the hour under the pointer (else the busiest) in the
 * middle. */
export function HourDial({ hours, label, unit, hourLabel }: { hours: number[]; label: string; unit: string; hourLabel: (h: number) => string }) {
  const busiest = hours.indexOf(Math.max(...hours));
  const data = hours.map((n, h) => ({ hour: hourLabel(h), rest: h === busiest ? 0 : n, peak: h === busiest ? n : 0 }));
  return (
    <div className="w-full max-w-80" role="img" aria-label={label}>
      <RadialChart data={data} xDataKey="hour" series={[
          { dataKey: "rest", label: unit, color: "var(--viz-quiet)" },
          { dataKey: "peak", label: unit, color: "var(--chart-1)" },
        ]} angleType="band" maxWidth={320}>
        <RadialAxis showCircle={false} labelEvery={6} labelOrientation="horizontal" />
        <RadialBar cornerRadius={4} padAngle={0.02} fadedOpacity={0.3} />
        <RadialCenter>
          {({ index }) => {
            const h = index ?? busiest;
            return (
              <div className="text-center">
                <p className="text-[22px] leading-tight font-medium tabular-nums">{hourLabel(h)}</p>
                <p className="text-xs text-muted-foreground tabular-nums">{`${(hours[h] ?? 0).toLocaleString()} ${unit}`}</p>
              </div>
            );
          }}
        </RadialCenter>
      </RadialChart>
    </div>
  );
}

