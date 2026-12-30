import { type CSSProperties, type ReactNode, useId, useLayoutEffect, useMemo, useState } from "react";

/** What an occasion hangs on the marquee (Settings > Extras > Holidays and occasions): a cobweb in the corner at
 * Halloween, snow piling up on top in December, hearts on Valentine's Day, and so on (index.css: marquee decorations).
 * `Above` sits on the marquee's top edge and `Below` hangs from its bottom edge; `Over` covers the sign. */

/** The same "random" number for the same particle on every render. */
function rand(i: number, salt: number): number {
  const x = Math.sin(i * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

type Vars = CSSProperties & Record<`--${string}`, string | number>;

function useHeight(): [(el: HTMLDivElement | null) => void, number] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [height, setHeight] = useState(0);
  useLayoutEffect(() => {
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setHeight(Math.round(entry.contentRect.height)));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [setEl, height];
}

/** Things falling (or rising) across the sign, each at its own place, size, speed and sway. */
function Particles({ count, rise, shape, colors, minSize, maxSize, duration }: { count: number; rise?: boolean; shape: (color: string, i: number) => ReactNode; colors: string[]; minSize: number; maxSize: number; duration: [number, number] }) {
  const [ref, height] = useHeight();
  const items = useMemo(
    () =>
      Array.from({ length: count }, (_, i) => {
        const size = minSize + rand(i, 1) * (maxSize - minSize);
        const seconds = duration[0] + rand(i, 2) * (duration[1] - duration[0]);
        return {
          left: `${rand(i, 3) * 100}%`,
          size,
          seconds,
          delay: -rand(i, 4) * seconds,
          drift: (rand(i, 5) - 0.5) * 60,
          spin: (rand(i, 6) - 0.5) * 720,
          color: colors[i % colors.length],
          opacity: 0.55 + rand(i, 7) * 0.45,
        };
      }),
    [count, minSize, maxSize, duration, colors],
  );
  return (
    <div ref={ref} aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden" style={{ "--travel": `${height + 40}px` } as Vars}>
      {height > 0 &&
        items.map((p, i) => (
          <span
            key={i}
            className={rise ? "marquee-rise" : "marquee-fall"}
            style={{ left: p.left, width: p.size, height: p.size, opacity: p.opacity, animationDuration: `${p.seconds}s`, animationDelay: `${p.delay}s`, "--drift": `${p.drift}px`, "--spin": `${p.spin}deg` } as Vars}
          >
            {shape(p.color, i)}
          </span>
        ))}
    </div>
  );
}

const Flake = () => <span className="block size-full rounded-full bg-white shadow-[0_0_4px_rgb(255_255_255/60%)]" />;

function Heart({ color }: { color: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-full" fill={color}>
      <path d="M12 21s-7.5-4.6-10-9.3C.3 8.4 2 4.5 5.8 4.1 8.3 3.8 10.2 5.2 12 7.3c1.8-2.1 3.7-3.5 6.2-3.2 3.8.4 5.5 4.3 3.8 7.6C19.5 16.4 12 21 12 21z" />
    </svg>
  );
}

function Leaf({ color }: { color: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-full" fill={color}>
      <path d="M12 1l2 5 4-2-1 5 5 1-3 3 3 2-5 1 1 4-4-2-1 5-1-5-4 2 1-4-5-1 3-2-3-3 5-1-1-5 4 2z" />
    </svg>
  );
}

function Shamrock({ color }: { color: string }) {
  return (
    <svg viewBox="0 0 24 24" className="size-full" fill={color}>
      <path d="M12 11c-2-3-6-4-7-1-1 2 1 4 4 4-3 0-5 2-4 4 1 3 5 2 7-1-1 3 0 7 2 7 1 0 0-4-1-7 2 3 6 4 7 1 1-2-1-4-4-4 3 0 5-2 4-4-1-3-5-2-7 1 1-3 0-6-2-6s-3 3-1 6z" />
    </svg>
  );
}

function Confetto({ color, i }: { color: string; i: number }) {
  return <span className="block size-full" style={{ background: color, borderRadius: i % 3 === 0 ? 999 : 1, transform: `scaleY(${0.4 + rand(i, 9) * 0.6})` }} />;
}

/** A spider's web over the sign's top left corner, in front of everything: threads out from the corner and sagging
 * rings between them, each strand drawn twice (a dark edge and a pale core) so it shows on the black fascia and on the
 * cream boards alike. */
function Cobweb() {
  const size = 175;
  const threads = [0, 11, 23, 36, 49, 62, 75, 86, 90];
  const rings = [13, 26, 40, 56, 73, 92, 112, 134, 156];
  const point = (r: number, deg: number) => [r * Math.cos((deg * Math.PI) / 180), r * Math.sin((deg * Math.PI) / 180)];
  const strands = [
    ...threads.map((deg) => {
      const [x, y] = point(size, deg);
      return `M0,0 L${x},${y}`;
    }),
    ...rings.map((r, ring) =>
      threads
        .slice(1)
        .map((deg, i) => {
          const [x0, y0] = point(r, threads[i]);
          const [x1, y1] = point(r, deg);
          // each strand sags towards the corner between its two threads
          const [cx, cy] = point(r * 0.84 - ring, (threads[i] + deg) / 2);
          return `${i === 0 ? `M${x0},${y0}` : ""} Q${cx},${cy} ${x1},${y1}`;
        })
        .join(" "),
    ),
  ];
  return (
    <svg
      aria-hidden
      viewBox={`0 0 ${size} ${size}`}
      className="marquee-cobweb pointer-events-none absolute top-0 left-0 z-20"
      style={{ width: size, height: size }}
      fill="none"
      strokeLinecap="round"
    >
      <g stroke="rgb(20 18 24 / 55%)" strokeWidth={2.2}>
        {strands.map((d, i) => (
          <path key={i} d={d} />
        ))}
      </g>
      <g stroke="rgb(246 246 252 / 92%)" strokeWidth={0.9}>
        {strands.map((d, i) => (
          <path key={i} d={d} />
        ))}
      </g>
    </svg>
  );
}

function useWidth(): [(el: HTMLDivElement | null) => void, number] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setWidth(Math.round(entry.contentRect.width)));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [setEl, width];
}

type Point = [number, number];

/** A smooth line on from the first point through the rest (Catmull-Rom, as cubic Béziers). */
function curve(points: Point[]): string {
  let d = "";
  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];
    d += ` C${(p1[0] + (p2[0] - p0[0]) / 6).toFixed(1)} ${(p1[1] + (p2[1] - p0[1]) / 6).toFixed(1)} ${(p2[0] - (p3[0] - p1[0]) / 6).toFixed(1)} ${(p2[1] - (p3[1] - p1[1]) / 6).toFixed(1)} ${p2[0].toFixed(1)} ${p2[1].toFixed(1)}`;
  }
  return d;
}

const CORNER = 16; // the sign's corner radius (rounded-xl)
const SNOW_EDGE = 32; // the sign's top edge in the drift's drawing: the snow piles up above it
const SNOW_HEIGHT = SNOW_EDGE + 12; // and sags over it
const SNOW_END = 3; // where the drift starts: snow slides off the steep part of the corner

/** How far the sign's rounded corner has dropped below its top edge at x. */
function cornerDrop(x: number, width: number): number {
  const inset = Math.max(0, Math.min(x, width - x));
  if (inset >= CORNER) return 0;
  return CORNER - Math.sqrt(CORNER * CORNER - (CORNER - inset) ** 2);
}

/** The top of a drift, left to right: pillowy mounds of uneven width on a slow swell, each a rise to a rounded top (two
 * points, so it isn't a peak) and the shallow dip before the next, with a rounded shoulder at each corner. `dips` are
 * the points between mounds. */
function driftTop(width: number, salt: number, low: number, high: number): { points: Point[]; dips: Point[] } {
  const end = width - SNOW_END;
  const at = (x: number, height: number): Point => [x, SNOW_EDGE + cornerDrop(x, width) - height];
  const points: Point[] = [at(SNOW_END, -1), at(SNOW_END + 5, low * 0.55)];
  const dips: Point[] = [];
  const swells = 2 + rand(0, salt + 1) * 3;
  const phase = rand(0, salt + 2) * Math.PI * 2;
  let x = SNOW_END + 5;
  for (let i = 0; ; i++) {
    const rise = 13 + rand(i, salt) * 12;
    const top = 9 + rand(i, salt + 5) * 24;
    const fall = 11 + rand(i, salt + 6) * 12;
    if (x + rise + top + fall > end - 10) break;
    const mid = x + rise + top / 2;
    const swell = 0.5 + 0.5 * Math.sin((mid / width) * Math.PI * swells + phase);
    const ends = 0.65 + 0.35 * Math.min(1, Math.min(mid, width - mid) / 40);
    const crest = (low + (high - low) * (0.5 * swell + 0.5 * rand(i, salt + 3))) * ends;
    const dip = at(x + rise + top + fall, crest * (0.58 + rand(i, salt + 4) * 0.22));
    points.push(at(x + rise, crest * (0.9 + rand(i, salt + 7) * 0.1)), at(x + rise + top, crest * (0.9 + rand(i, salt + 8) * 0.1)), dip);
    dips.push(dip);
    x += rise + top + fall;
  }
  points.push(at(end - 5, low * 0.55), at(end, -1));
  return { points, dips: dips.slice(0, -1) };
}

/** The drift's underside, right to left: it hangs over the sign's edge in rounded scallops, here and there sagging
 * lower (never as far as the bulbs). */
function driftLip(width: number): Point[] {
  const points: Point[] = [[width - SNOW_END, SNOW_EDGE + cornerDrop(width - SNOW_END, width) + 1]];
  let x = width - SNOW_END;
  for (let i = 0; ; i++) {
    x -= 12 + rand(i, 61) * 18;
    if (x < SNOW_END + 8) break;
    const sag = rand(i, 62) > 0.82 ? 6 + rand(i, 63) * 1.6 : 2.6 + rand(i, 63) * 2.6;
    points.push([x, SNOW_EDGE + cornerDrop(x, width) + sag]);
  }
  points.push([SNOW_END, SNOW_EDGE + cornerDrop(SNOW_END, width) + 1]);
  return points;
}

/** The drift's height at x (between its points). */
function topAt(points: Point[], x: number): number {
  const i = Math.max(
    1,
    points.findIndex((p) => p[0] >= x),
  );
  const [x0, y0] = points[i - 1];
  const [x1, y1] = points[i];
  return y0 + ((y1 - y0) * (x - x0)) / Math.max(1, x1 - x0);
}

const GLINT = "M0 -3 Q0 0 3 0 Q0 0 0 3 Q0 0 -3 0 Q0 0 0 -3Z";

/** Snow piled on top of the sign, growing over the first minute and a half: a far drift behind a nearer one, shaded
 * towards the underside that hangs over the sign's edge, with a few glints of frost. */
function SnowCap() {
  const [holder, width] = useWidth();
  const id = useId();
  const snow = useMemo(() => {
    if (!width) return null;
    const lip = curve(driftLip(width));
    // the near drift is the white mass; the far one only shows where it dips
    const far = driftTop(width, 51, 11, 24).points;
    const { points: near, dips } = driftTop(width, 11, 10, 22);
    const glints = Array.from({ length: Math.max(4, Math.round(width / 130)) }, (_, i) => {
      const x = 24 + rand(i, 71) * (width - 48);
      return { x, y: Math.min(SNOW_EDGE - 1, topAt(near, x) + 3.5 + rand(i, 72) * 4), size: 0.55 + rand(i, 73) * 0.6, delay: -rand(i, 74) * 3 };
    });
    // a soft crease running down from each dip of the near drift, where one mound laps over the next
    const creases = dips
      .filter(([, y]) => y < SNOW_EDGE - 9)
      .map(([x, y], i) => {
        const side = rand(i, 75) > 0.5 ? 1 : -1;
        return `M${x.toFixed(1)} ${(y + 1.4).toFixed(1)} q${side * 2} 3 ${(side * (5 + rand(i, 76) * 5)).toFixed(1)} ${(3.5 + rand(i, 77) * 2.5).toFixed(1)}`;
      });
    return { far: `M${far[0][0]} ${far[0][1]}${curve(far)}${lip}Z`, near: `M${near[0][0]} ${near[0][1]}${curve(near)}${lip}Z`, glints, creases };
  }, [width]);
  return (
    <div ref={holder} aria-hidden className="marquee-snowcap pointer-events-none absolute inset-x-0" style={{ top: -SNOW_EDGE, height: SNOW_HEIGHT, "--edge": `${SNOW_EDGE}px` } as Vars}>
      {snow && (
        <svg width={width} height={SNOW_HEIGHT} viewBox={`0 0 ${width} ${SNOW_HEIGHT}`} className="block overflow-visible" strokeLinejoin="round">
          <defs>
            <linearGradient id={`${id}far`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2={SNOW_HEIGHT}>
              <stop offset="0" stopColor="#e4ecf8" />
              <stop offset="1" stopColor="#cfdcef" />
            </linearGradient>
            <linearGradient id={`${id}near`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2={SNOW_HEIGHT}>
              <stop offset="0" stopColor="#ffffff" />
              <stop offset={(SNOW_EDGE - 7) / SNOW_HEIGHT} stopColor="#fbfdff" />
              <stop offset={SNOW_EDGE / SNOW_HEIGHT} stopColor="#e9f0fa" />
              <stop offset="1" stopColor="#b2c6e3" />
            </linearGradient>
          </defs>
          <path d={snow.far} fill={`url(#${id}far)`} stroke="rgb(134 158 196 / 55%)" strokeWidth={0.8} />
          <path d={snow.near} fill={`url(#${id}near)`} stroke="rgb(134 158 196 / 60%)" strokeWidth={0.8} />
          <g fill="none" stroke="rgb(140 164 202 / 50%)" strokeWidth={0.9} strokeLinecap="round">
            {snow.creases.map((d, i) => (
              <path key={i} d={d} />
            ))}
          </g>
          {snow.glints.map((g, i) => (
            <g key={i} transform={`translate(${g.x.toFixed(1)} ${g.y.toFixed(1)}) scale(${g.size.toFixed(2)})`}>
              <path d={GLINT} fill="#7fb0ee" className="marquee-twinkle [transform-box:fill-box] [transform-origin:center]" style={{ animationDelay: `${g.delay}s` }} />
            </g>
          ))}
        </svg>
      )}
    </div>
  );
}

const ICE_OVER = 4; // px the frost along the bottom edge laps onto the sign
const ICE_HEIGHT = ICE_OVER + 38;

/** Icicles along the sign's bottom edge, hanging from a rim of frost: in clusters with bare stretches between, a
 * few long ones among the short, each tapering to its tip in clear ice with a streak of light down it. The longest
 * drip now and then. */
function Icicles() {
  const [holder, width] = useWidth();
  const id = useId();
  const ice = useMemo(() => {
    if (!width) return null;
    const from = CORNER - 3;
    const to = width - CORNER + 3;
    const y0 = ICE_OVER + 0.6;
    const icicles = [];
    let x = from + 6 + rand(0, 21) * 10;
    for (let i = 0; x < to - 6; i++) {
      const long = rand(i, 22) > 0.8;
      const w = long ? 6.5 + rand(i, 23) * 3 : 3.4 + rand(i, 23) * 3.4;
      const length = long ? 18 + rand(i, 24) * 14 : 5 + rand(i, 24) * 9;
      const lean = (rand(i, 25) - 0.5) * 2.4;
      const tipX = x + lean;
      const tipY = y0 + length;
      const waist = (y0 + length * 0.62).toFixed(1);
      icicles.push({
        body: `M${(x - w / 2 - 1.6).toFixed(1)} ${y0} C${(x - w / 2 + 0.4).toFixed(1)} ${y0 + 2.2} ${(x - w * 0.16 + lean * 0.5).toFixed(1)} ${waist} ${(tipX - 0.35).toFixed(1)} ${(tipY - 0.4).toFixed(1)} Q${tipX.toFixed(1)} ${(tipY + 0.5).toFixed(1)} ${(tipX + 0.35).toFixed(1)} ${(tipY - 0.4).toFixed(1)} C${(x + w * 0.16 + lean * 0.5).toFixed(1)} ${waist} ${(x + w / 2 - 0.4).toFixed(1)} ${y0 + 2.2} ${(x + w / 2 + 1.6).toFixed(1)} ${y0}Z`,
        streak: `M${(x - w * 0.17).toFixed(1)} ${y0 + 1.6} Q${(x - w * 0.1 + lean * 0.4).toFixed(1)} ${(y0 + length * 0.45).toFixed(1)} ${(x + lean * 0.78 - 0.2).toFixed(1)} ${(y0 + length * 0.76).toFixed(1)}`,
        streakWidth: Math.max(0.6, w * 0.13),
        tipX,
        tipY,
        drip: long && rand(i, 26) > 0.55 ? { seconds: 10 + rand(i, 29) * 8, delay: -rand(i, 30) * 18 } : null,
      });
      // a close neighbour, or a stretch of bare edge
      x += rand(i, 27) > 0.5 ? w * 0.9 + 1.2 + rand(i, 28) * 4 : 10 + rand(i, 28) * 26;
    }
    // the rim of frost they hang from: thin and uneven, tapering out before the corners
    const top: Point[] = [[from - 5, ICE_OVER - 0.4]];
    for (let rx = from + 4, i = 0; rx < to - 4; rx += 10 + rand(i, 81) * 14, i++) top.push([rx, 0.6 + rand(i, 82) * 2.2]);
    top.push([to + 5, ICE_OVER - 0.4]);
    const under: Point[] = [[to + 5, ICE_OVER - 0.4]];
    for (let rx = to - 4, i = 0; rx > from + 4; rx -= 8 + rand(i, 83) * 12, i++) under.push([rx, ICE_OVER + 0.9 + rand(i, 84) * 2.3]);
    under.push([from - 5, ICE_OVER - 0.4]);
    return { icicles, rim: `M${top[0][0]} ${top[0][1]}${curve(top)}${curve(under)}Z` };
  }, [width]);
  return (
    <div ref={holder} aria-hidden className="marquee-icicles pointer-events-none absolute inset-x-0" style={{ bottom: ICE_OVER - ICE_HEIGHT, height: ICE_HEIGHT }}>
      {ice && (
        <svg width={width} height={ICE_HEIGHT} viewBox={`0 0 ${width} ${ICE_HEIGHT}`} className="block overflow-visible" strokeLinejoin="round" strokeLinecap="round">
          <defs>
            <linearGradient id={`${id}ice`} x1="0" y1="0" x2="0" y2="1">
              {/* bluer on a light page, where white ice would vanish */}
              <stop offset="0" stopOpacity={0.98} className="[stop-color:#eaf3fe] dark:[stop-color:#ffffff]" />
              <stop offset="0.35" stopOpacity={0.95} className="[stop-color:#bfd9f7] dark:[stop-color:#e2eefc]" />
              <stop offset="1" stopOpacity={0.88} className="[stop-color:#6ea5e3] dark:[stop-color:#8fb9ea]" />
            </linearGradient>
            <linearGradient id={`${id}rim`} gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2={ICE_OVER + 3.5}>
              <stop offset="0" stopColor="#ffffff" />
              <stop offset="1" stopColor="#cddcf1" />
            </linearGradient>
          </defs>
          {ice.icicles.map((c, i) => (
            <g key={i}>
              <path d={c.body} fill={`url(#${id}ice)`} stroke="rgb(104 142 198 / 50%)" strokeWidth={0.6} />
              <path d={c.streak} fill="none" stroke="#ffffff" strokeOpacity={0.9} strokeWidth={c.streakWidth} />
              {c.drip && (
                <ellipse className="marquee-drip" cx={c.tipX} cy={c.tipY + 1.4} rx={1.3} ry={1.7} fill="#a9cdf5" style={{ animationDuration: `${c.drip.seconds}s`, animationDelay: `${c.drip.delay}s` }} />
              )}
            </g>
          ))}
          <path d={ice.rim} fill={`url(#${id}rim)`} stroke="rgb(134 158 196 / 55%)" strokeWidth={0.6} />
        </svg>
      )}
    </div>
  );
}

/** Fireworks bursting over the sign, one after another. */
function Fireworks({ colors }: { colors: string[] }) {
  const bursts = useMemo(
    () => Array.from({ length: 5 }, (_, b) => ({ left: `${12 + rand(b, 31) * 76}%`, top: `${10 + rand(b, 32) * 30}%`, delay: b * 0.9 + rand(b, 33) * 0.6, color: colors[b % colors.length] })),
    [colors],
  );
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
      {bursts.map((b, i) => (
        <span key={i} className="absolute" style={{ left: b.left, top: b.top }}>
          {Array.from({ length: 14 }, (_, s) => (
            <span
              key={s}
              className="marquee-spark absolute size-[5px] rounded-full"
              style={{ background: b.color, boxShadow: `0 0 6px ${b.color}`, animationDelay: `${b.delay}s`, "--angle": `${(s * 360) / 14}deg` } as Vars}
            />
          ))}
        </span>
      ))}
    </div>
  );
}

/** Twinkling stars all over the sign (May the 4th). */
function Stars() {
  const stars = useMemo(() => Array.from({ length: 40 }, (_, i) => ({ left: `${rand(i, 41) * 100}%`, top: `${rand(i, 42) * 100}%`, delay: -rand(i, 43) * 3, size: 2 + rand(i, 44) * 3 })), []);
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
      {stars.map((s, i) => (
        <span key={i} className="marquee-twinkle absolute rounded-full bg-white" style={{ left: s.left, top: s.top, width: s.size, height: s.size, animationDelay: `${s.delay}s` }} />
      ))}
    </div>
  );
}

/** The DeLorean's fire trails along the bottom edge (Back to the Future Day). */
function FireTrails() {
  return (
    <div aria-hidden className="pointer-events-none absolute inset-x-6 -bottom-[13px] h-[13px]">
      <span className="marquee-flame absolute inset-x-0 top-0 h-[4px] rounded-full" />
      <span className="marquee-flame absolute inset-x-0 top-[7px] h-[4px] rounded-full [animation-delay:-0.4s]" />
    </div>
  );
}

const SNOW_COLORS = ["#ffffff"];
const HEART_COLORS = ["#ff2d7d", "#ff6fa5", "#e3122a", "#ffb3cf"];
const CONFETTI_COLORS = ["#f0b400", "#ffe08a", "#ffffff", "#c9d6ff", "#ff9cc6"];
const LEAF_COLORS = ["#d9480f", "#e8590c", "#b5651d", "#f59f00", "#a61e4d"];
const SHAMROCK_COLORS = ["#2b8a3e", "#37b24d", "#69db7c"];
const JULY_4TH = ["#ff3b30", "#ffffff", "#2f7bff"];
const CANADA = ["#ff3b30", "#ffffff"];

/** On top of the sign. */
export function DecorationsOver({ occasion }: { occasion: string | null }) {
  switch (occasion) {
    case "halloween":
    case "friday13":
      return <Cobweb />;
    case "december":
      return <Particles count={46} shape={() => <Flake />} colors={SNOW_COLORS} minSize={2} maxSize={6} duration={[6, 13]} />;
    case "valentines":
      return <Particles count={22} rise shape={(c) => <Heart color={c} />} colors={HEART_COLORS} minSize={9} maxSize={18} duration={[7, 13]} />;
    case "newyear":
      return <Particles count={50} shape={(c, i) => <Confetto color={c} i={i} />} colors={CONFETTI_COLORS} minSize={4} maxSize={8} duration={[4, 8]} />;
    case "thanksgiving":
      return <Particles count={20} shape={(c) => <Leaf color={c} />} colors={LEAF_COLORS} minSize={10} maxSize={18} duration={[7, 12]} />;
    case "stpatricks":
      return <Particles count={18} shape={(c) => <Shamrock color={c} />} colors={SHAMROCK_COLORS} minSize={9} maxSize={16} duration={[8, 14]} />;
    case "maythe4th":
      return <Stars />;
    case "july4th":
      return <Fireworks colors={JULY_4TH} />;
    case "canadaday":
      return <Fireworks colors={CANADA} />;
    default:
      return null;
  }
}

/** Sitting on the sign's top edge and hanging from its bottom edge. */
export function DecorationsAround({ occasion }: { occasion: string | null }) {
  if (occasion === "december")
    return (
      <>
        <SnowCap />
        <Icicles />
      </>
    );
  if (occasion === "bttfday") return <FireTrails />;
  return null;
}
