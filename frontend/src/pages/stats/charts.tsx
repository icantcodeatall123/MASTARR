import { ColumnBars, RankBars, type RankRow, VizLegend } from "@/components/viz";
import { CATEGORIES, type StatsCategory, type TimelineBucket } from "@/lib/serverstats";

/** Server Stats' charts, on the shared bklit charts (components/viz.tsx). */

/** Each category's colour token: the same hues as the swatches in lib/serverstats.ts. */
export const CATEGORY_COLOR: Record<StatsCategory, string> = {
  movies: "var(--viz-movies)",
  tv: "var(--viz-tv)",
  music: "var(--viz-music)",
  live: "var(--viz-live)",
  other: "var(--viz-other)",
};

/** Plays per day (or month), stacked by category in a fixed order, the day's plays under the pointer. Only categories
 * with plays in the period are drawn. */
export function StackedBars({ buckets, unit, height = 200 }: { buckets: TimelineBucket[]; unit: "day" | "month"; height?: number }) {
  const shown = CATEGORIES.filter((c) => buckets.some((b) => b[c.key] > 0));
  const label = (key: string) =>
    unit === "month"
      ? new Date(`${key}-01T00:00:00`).toLocaleDateString(undefined, { month: "short", year: "2-digit" })
      : new Date(`${key}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric" });
  const data = buckets.map((b) => ({ ...b, label: label(b.key) }));
  return (
    <ColumnBars
      data={data}
      xKey="label"
      stacked
      height={height}
      series={(shown.length ? shown : CATEGORIES.slice(0, 1)).map((c) => ({ key: c.key, label: c.label, color: CATEGORY_COLOR[c.key] }))}
      footer={(row) => `Total ${shown.reduce((n, c) => n + Number(row[c.key] ?? 0), 0).toLocaleString()}`}
      ariaLabel={`Plays per ${unit}`}
    />
  );
}

/** The categories with their plays: the legend, with the values written out. */
export function CategoryLegend({ values, only }: { values: Record<StatsCategory, number>; only?: StatsCategory[] }) {
  return (
    <VizLegend
      items={CATEGORIES.filter((c) => (only ? only.includes(c.key) : values[c.key] > 0)).map((c) => ({ label: c.label, color: CATEGORY_COLOR[c.key], value: values[c.key].toLocaleString() }))}
    />
  );
}

/** One series of bars (weekdays, hours) in the accent colour, the count under the pointer. */
export function SimpleBars({ values, labels, height = 150, label }: { values: number[]; labels: string[]; height?: number; label: string }) {
  return (
    <ColumnBars
      data={values.map((v, i) => ({ label: labels[i], plays: v }))}
      xKey="label"
      height={height}
      maxLabels={labels.length > 12 ? 8 : labels.length}
      series={[{ key: "plays", label: "Plays", color: "var(--chart-1)" }]}
      ariaLabel={label}
    />
  );
}

/** A ranked list as bars (users, platforms, libraries), the value written out beside each. */
export function BarList({ items, empty = "Nothing yet.", unit = "Plays" }: { items: RankRow[]; empty?: string; unit?: string }) {
  return <RankBars rows={items} empty={empty} unit={unit} />;
}
