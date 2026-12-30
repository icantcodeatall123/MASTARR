import { type ReactNode, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useExtras } from "@/lib/extras";
import { cn } from "@/lib/utils";
import { DecorationsAround, DecorationsOver } from "./MarqueeDecorations";

const PITCH = 21; // px between bulbs
const INSET = 12; // px from the marquee's edge to the bulbs' centers
const BAND = 24; // px of fascia round the letterboard and the posters, where the bulbs sit
const GLOW = 10.5; // a lit bulb's radius, glow included
const SOCKET = 3.3; // an unlit bulb's radius

/** A bulb's colors: [filament, glass, glow]. An occasion strings up its colors in turn round the ring. */
type Bulb = [string, string, string];
const WARM: Bulb = ["#fffbef", "#ffe6a8", "#ffa53a"];
const RED: Bulb = ["#ffecec", "#ff8a8a", "#e3122a"];
const GREEN: Bulb = ["#eaffef", "#86e8a8", "#0f9d48"];
const WHITE: Bulb = ["#ffffff", "#f4f6ff", "#c9d6ff"];
const BLUE: Bulb = ["#eef6ff", "#8cc4ff", "#1f6bff"];
const ORANGE: Bulb = ["#fff1dc", "#ffb054", "#ff6a00"];
const TIRED: Bulb = ["#ffe2bd", "#d98a3d", "#7a3300"]; // a bulb on its last legs
const PALETTES: Record<string, Bulb[]> = {
  halloween: [ORANGE, ["#fff4d6", "#ffd27a", "#e88a1a"]],
  friday13: [ORANGE, ["#f4ecff", "#c9a3ff", "#8b3dff"]],
  december: [RED, GREEN],
  newyear: [["#fffbe9", "#ffe08a", "#f0b400"], WHITE],
  valentines: [["#fff0f6", "#ff9cc6", "#ff2d7d"], RED],
  stpatricks: [GREEN, WARM],
  maythe4th: [BLUE, RED],
  canadaday: [RED, WHITE],
  july4th: [RED, WHITE, BLUE],
  bttfday: [ORANGE, ["#eef8ff", "#a6d8ff", "#38a6ff"]],
  thanksgiving: [ORANGE, WARM],
};
const SPOOKY = new Set(["friday13"]); // a few bulbs flicker and a few are dead

type Point = [number, number];

/** Bulb centers clockwise from the top-left corner, evenly spaced along each side. The ring's count is a multiple of
 * three, so the three-phase chase runs all the way round without two neighbors lighting together. */
function bulbs(w: number, h: number): Point[] {
  const iw = w - 2 * INSET;
  const ih = h - 2 * INSET;
  if (iw <= 0 || ih <= 0) return [];
  const ny = Math.max(1, Math.round(ih / PITCH));
  const near = Math.max(1, Math.round(iw / PITCH));
  const nx = [near, near + 1, near - 1].find((n) => n > 0 && (n + ny) % 3 === 0) ?? near;
  const points: Point[] = [];
  for (let i = 0; i < nx; i++) points.push([INSET + (i * iw) / nx, INSET]);
  for (let i = 0; i < ny; i++) points.push([w - INSET, INSET + (i * ih) / ny]);
  for (let i = 0; i < nx; i++) points.push([w - INSET - (i * iw) / nx, h - INSET]);
  for (let i = 0; i < ny; i++) points.push([INSET, h - INSET - (i * ih) / ny]);
  return points;
}

/** Friday the 13th's bulbs that have seen better days: about one in nine flickers, about one in fourteen is out. */
const flickering = (i: number) => (i * 7 + ((i * i) % 11)) % 9 === 4;
const dead = (i: number) => (i * 5 + ((i * i) % 13)) % 14 === 6;

/** The same "random" number for the same bulb on every render. */
function rand(i: number, salt: number): number {
  const x = Math.sin(i * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
}

/** How a bulb on a sign nobody has looked after is doing (Halloween): gone from its socket, burnt out, sputtering,
 * dim, or still fine. */
type Condition = "missing" | "dead" | "sputtering" | "dim" | "fine";
function condition(i: number): Condition {
  const r = rand(i, 1);
  if (r < 0.05) return "missing";
  if (r < 0.16) return "dead";
  if (r < 0.31) return "sputtering";
  if (r < 0.47) return "dim";
  return "fine";
}

function Gradients({ id, palette }: { id: string; palette: Bulb[] }) {
  return (
    <defs>
      {palette.map(([filament, glass, glow], c) => (
        <radialGradient key={c} id={`${id}-${c}`}>
          <stop offset="0" stopColor={filament} />
          <stop offset="0.24" stopColor={glass} />
          <stop offset="0.34" stopColor={glow} stopOpacity="0.8" />
          <stop offset="0.6" stopColor={glow} stopOpacity="0.2" />
          <stop offset="1" stopColor={glow} stopOpacity="0" />
        </radialGradient>
      ))}
    </defs>
  );
}

/** The bulbs round the whole marquee: unlit bulbs always, and over them three phases of lit ones that take turns going
 * dark, the old-school chase, in the occasion's colors. Friday the 13th leaves a few dead and sets a few flickering;
 * Halloween's sign is past its best (`Neglected`). */
function Lights({ occasion }: { occasion: string | null }) {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0 });
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => {
      const w = Math.round(entry.contentRect.width);
      const h = Math.round(entry.contentRect.height);
      setSize((s) => (s.w === w && s.h === h ? s : { w, h }));
    });
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const points = useMemo(() => bulbs(size.w, size.h), [size]);
  const palette = (occasion && PALETTES[occasion]) || [WARM];
  const spooky = occasion !== null && SPOOKY.has(occasion);
  const id = `marquee-glow${useId().replace(/[^\w-]/g, "")}`;
  // each phase is an <svg> of its own: the browser fades whole layers without drawing the bulbs again (a fading <g>
  // inside one <svg> repainted every bulb on every frame while the sign was on screen)
  return (
    <div ref={ref} aria-hidden className="pointer-events-none absolute inset-0">
      {occasion === "halloween" ? (
        <svg className="absolute inset-0 size-full">
          <Neglected points={points} palette={palette} id={id} />
        </svg>
      ) : (
        <>
          <svg className="absolute inset-0 size-full">
            <Gradients id={id} palette={palette} />
            <g fill="#ffe2b4" fillOpacity={0.16}>
              {points.map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r={SOCKET} />
              ))}
            </g>
          </svg>
          <div className="marquee-lit absolute inset-0">
            {[0, 1, 2].map((phase) => (
              <svg key={phase} className="marquee-phase absolute inset-0 size-full">
                {points.map(([x, y], i) => {
                  if (i % 3 !== phase || (spooky && dead(i))) return null;
                  const bulb = <circle key={i} cx={x} cy={y} r={GLOW} fill={`url(#${id}-${i % palette.length})`} />;
                  return spooky && flickering(i) ? (
                    <g key={i} className="marquee-faulty" style={{ animationDelay: `${-((i * 0.37) % 2.3)}s` }}>
                      {bulb}
                    </g>
                  ) : (
                    bulb
                  );
                })}
              </svg>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

/** A sign nobody has looked after: no chase, every bulb meant to stay on, but some are gone from their sockets, some
 * burnt out, some dim and some sputtering, each in its own rhythm, and now and then the whole sign browns out
 * (index.css: marquee-sputter, marquee-brownout). */
function Neglected({ points, palette, id }: { points: Point[]; palette: Bulb[]; id: string }) {
  return (
    <>
      <Gradients id={id} palette={[...palette, TIRED]} />
      {points.map(([x, y], i) => {
        const state = condition(i);
        if (state === "missing") return <circle key={i} cx={x} cy={y} r={1.6} fill="#000" fillOpacity={0.7} />;
        return <circle key={i} cx={x} cy={y} r={SOCKET} fill={state === "dead" ? "#5b4a3a" : "#ffe2b4"} fillOpacity={state === "dead" ? 0.55 : 0.14} />;
      })}
      <g className="marquee-lit">
        <g className="marquee-brownout">
          {points.map(([x, y], i) => {
            const state = condition(i);
            if (state === "missing" || state === "dead") return null;
            const fill = `url(#${id}-${state === "dim" ? palette.length : i % palette.length})`;
            if (state !== "sputtering") return <circle key={i} cx={x} cy={y} r={GLOW} fill={fill} opacity={state === "dim" ? 0.5 : 0.92} />;
            return (
              <circle
                key={i}
                cx={x}
                cy={y}
                r={GLOW}
                fill={fill}
                className={`marquee-sputter marquee-sputter-${Math.floor(rand(i, 2) * 3)}`}
                style={{ animationDuration: `${1.6 + rand(i, 3) * 5}s`, animationDelay: `${-rand(i, 4) * 6}s` }}
              />
            );
          })}
        </g>
      </g>
    </>
  );
}

// how far each letter sits off its track: [px down, degrees], so they look hung by hand
const JITTER: [number, number][] = [
  [0, -0.6],
  [0.5, 0.4],
  [-0.5, 0],
  [0.25, 0.8],
  [-0.25, -0.3],
  [0.5, -0.9],
  [0, 0.5],
];

/** The letters of a line, each hung on the track by hand. April Fools: every fourth one upside down. A neglected sign
 * (Halloween) hangs its letters more crooked, one by a single hook, and has one bleached by the sun. */
function Letters({ text, seed, fools, neglected }: { text: string; seed: number; fools?: boolean; neglected?: boolean }) {
  const letters = [...text];
  const shown = letters.flatMap((ch, i) => (ch === " " ? [] : [i]));
  const hanging = neglected && shown.length > 3 ? shown[Math.floor(shown.length * 0.62)] : -1;
  const bleached = neglected && shown.length > 3 ? shown[Math.floor(shown.length * 0.21)] : -1;
  return letters.map((ch, i) => {
    if (ch === " ") return <span key={i} className="inline-block w-[0.3em]" />;
    if (i === hanging) {
      return (
        <span key={i} className="inline-block origin-top-left" style={{ transform: `translateY(${seed === 1 ? 5 : 3}px) rotate(${seed === 1 ? 24 : 16}deg)` }}>
          {ch}
        </span>
      );
    }
    const [y, deg] = JITTER[(i * 5 + seed * 3) % JITTER.length];
    const tilt = neglected ? deg * 2.2 : deg;
    const flipped = fools && i % 4 === 2;
    return (
      <span key={i} className={cn("inline-block", i === bleached && "opacity-35")} style={{ transform: `translateY(${neglected ? y * 2 : y}px) rotate(${flipped ? 180 + tilt : tilt}deg)` }}>
        {ch}
      </span>
    );
  });
}

/** April Fools: two letters of the name swapped, as if hung in a hurry. */
const misspell = (title: string) => (title.length > 5 ? title.slice(0, -3) + title[title.length - 2] + title[title.length - 3] + title.slice(-1) : title);

/** A Hollywood marquee round a row of posters: a backlit letterboard with the row's name, and the posters under it on
 * the same board, one piece, with chasing bulbs all the way round. An occasion (Halloween,
 * December, ...) strings up its own colors; Halloween's sign has gone to seed (grime, crooked letters, bad bulbs).
 * While not `lit` the bulbs and the boards are dark; they come on with a flicker. */
export function Marquee({
  title,
  lit,
  occasion,
  children,
  className,
}: {
  title: string;
  lit: boolean;
  occasion: string | null;
  children: ReactNode;
  className?: string;
}) {
  const fools = occasion === "aprilfools";
  const neglected = occasion === "halloween";
  const steady = useExtras()?.marquee_chase === false; // Settings > Extras: the bulbs stay lit
  // scrolled out of sight, every light and decoration holds still (the chase otherwise drew frames all day)
  const sign = useRef<HTMLDivElement>(null);
  const [inView, setInView] = useState(true);
  useLayoutEffect(() => {
    const el = sign.current;
    if (!el || typeof IntersectionObserver === "undefined") return;
    const watch = new IntersectionObserver(([entry]) => setInView(entry.isIntersecting));
    watch.observe(el);
    return () => watch.disconnect();
  }, []);
  return (
    <div
      ref={sign}
      data-lit={lit}
      data-steady={steady || undefined}
      data-paused={inView ? undefined : true}
      className={cn("marquee relative", occasion === "december" && "mt-6 mb-3", neglected && "marquee-neglected", className)}
    >
      <section className="marquee-fascia dark relative overflow-hidden rounded-xl bg-tile text-foreground" style={{ padding: BAND }}>
        <Lights occasion={occasion} />
        <div className="marquee-board relative rounded-md">
          <div className="px-4 pt-3 text-[#15120e]">
            {/* the letters hang between the board's two faint rails */}
            <h2 className="flex h-[62px] items-center justify-center border-y border-[#5a4320]/15 font-marquee text-[56px] leading-none tracking-[0.05em] uppercase">
              <span className="sr-only">{title}</span>
              <span aria-hidden>
                <Letters text={fools ? misspell(title) : title} seed={1} fools={fools} neglected={neglected} />
              </span>
            </h2>
          </div>
          <div className="light relative px-6 pt-3 text-foreground">{children}</div>
          <div className="marquee-tube pointer-events-none absolute inset-0 rounded-md bg-black" />
        </div>
        <DecorationsOver occasion={occasion} />
      </section>
      <DecorationsAround occasion={occasion} />
    </div>
  );
}
