/** The dashboard's Live graph (mastarr/throughput.py): bytes a second in (the download client's download speed) and
 * out (Plex's streams, the client's upload); `throughput.sample` events append to it as they come. */

export interface ThroughputPoint {
  at: number; // epoch ms
  down: number | null;
  up: number | null;
  stream: number | null;
  streams: number | null;
}

export interface ThroughputSeries {
  now: number;
  window: number;
  step: number;
  gap: number;
  points: ThroughputPoint[];
  peak: { down: number | null; up: number | null; stream: number | null; out: number | null };
  latest: ThroughputPoint | null;
}

export const THROUGHPUT_KEY = ["dashboard", "throughput"] as const;

const larger = (a: number | null, b: number | null) => (a == null ? b : b == null ? a : Math.max(a, b));

export function appendSample(series: ThroughputSeries, sample: ThroughputPoint): ThroughputSeries {
  const last = series.points[series.points.length - 1];
  if (last && sample.at <= last.at) return series;
  const start = sample.at - series.window * 1000;
  const out = sample.stream == null && sample.up == null ? null : (sample.stream ?? 0) + (sample.up ?? 0);
  return {
    ...series,
    now: sample.at,
    points: [...series.points.filter((p) => p.at >= start), sample],
    latest: sample,
    peak: {
      down: larger(series.peak.down, sample.down),
      up: larger(series.peak.up, sample.up),
      stream: larger(series.peak.stream, sample.stream),
      out: larger(series.peak.out, out),
    },
  };
}

/** Network speeds read in bits, the way Plex, routers and internet plans give them. */
export function formatBits(bytesPerSecond: number | null | undefined): string {
  if (bytesPerSecond == null) return "—";
  const bits = bytesPerSecond * 8;
  if (bits <= 0) return "0 Mbps";
  if (bits < 1e6) return `${Math.max(1, Math.round(bits / 1e3))} kbps`;
  if (bits < 1e9) return `${(bits / 1e6).toFixed(bits < 1e7 ? 1 : 0)} Mbps`;
  return `${(bits / 1e9).toFixed(2)} Gbps`;
}
