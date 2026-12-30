import { useMutation } from "@tanstack/react-query";
import { Dices, Loader2 } from "lucide-react";
import { forwardRef, memo, useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router";
import { Poster } from "@/components/titles/TitleBits";
import { WatchOnPlex, watchLink } from "@/components/titles/WatchOnPlex";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { type WatchProfile, endsAt, runtime } from "./MovieMatch";

/** "What should I watch?": a roulette wheel of up to a dozen movies from the library (a genre, a runtime limit, only
 * ones you haven't watched on Plex). The wheel shows first; Spin sends the ball round the track against the wheel's
 * turn, and it drops, hops over the frets and settles in the pocket of the one the server picked (better rated ones
 * come up more). Drawn once as SVG: while it spins, one animation frame loop moves the turning part and the ball (both
 * composited, nothing redrawn), and nothing runs once it stops. */

interface Spin {
  genres: string[];
  pool: number;
  slots: WatchProfile[];
  winner: number | null;
}

// the drawing's units (it scales to the room it has)
const SIZE = 520;
const C = SIZE / 2;
const TRACK = 224; // where the ball runs before it drops
const APRON = 210; // the lower track, with its diamonds
const ROTOR = 196; // the turning part's edge
const NUMBERS = 86; // the colored ring's inner edge: the titles run between it and the edge
const POCKETS = 60; // the pockets' inner edge, against the cone
const POCKET = 73; // the ball's place in a pocket
const BALL = 13;
const SPIN_MS = 6000; // the wheel turning to a stop
const LAND_MS = 4600; // the ball settling in its pocket
const DROP = 0.55; // when the ball comes off the track (a share of LAND_MS)
// the titles: a serif, as on a casino's wheel, up to three lines along each slot
const TITLE_SIZE = 11.5;
const TITLE_FONT = `700 ${TITLE_SIZE}px "Playfair Display", Georgia, serif`;
const TITLE_WIDTH = ROTOR - 3 - NUMBERS - 10; // a line's room along the slot
const TITLE_LEADING = 13;
const RUNTIMES = [
  { value: "", label: "Any length" },
  { value: "90", label: "Up to 1h 30m" },
  { value: "120", label: "Up to 2 hours" },
  { value: "150", label: "Up to 2h 30m" },
];
// a casino wheel: one green pocket, then red and black in turn
const GREEN = "#0e7a3a";
const RED = "#a8121d";
const BLACK = "#141414";
const BRASS = "#c9a14a";
const BRASS_DARK = "#7f6122";

function pocketColor(i: number): string {
  return i === 0 ? GREEN : i % 2 ? RED : BLACK;
}

/** A point `r` from the middle, `deg` clockwise from the top. */
function at(r: number, deg: number): [number, number] {
  const a = (deg * Math.PI) / 180;
  return [C + r * Math.sin(a), C - r * Math.cos(a)];
}

/** Slot `i` of `n` between radii `r0` and `r1`. */
function sector(i: number, n: number, r0: number, r1: number): string {
  const a0 = (i / n) * 360;
  const a1 = ((i + 1) / n) * 360;
  const large = a1 - a0 > 180 ? 1 : 0;
  const [x0, y0] = at(r1, a0);
  const [x1, y1] = at(r1, a1);
  const [x2, y2] = at(r0, a1);
  const [x3, y3] = at(r0, a0);
  return `M${x0},${y0} A${r1},${r1} 0 ${large} 1 ${x1},${y1} L${x2},${y2} A${r0},${r0} 0 ${large} 0 ${x3},${y3} Z`;
}

let measurer: CanvasRenderingContext2D | null | undefined;

/** How wide `text` is in the titles' font, in the drawing's units. */
function measure(text: string): number {
  measurer ??= document.createElement("canvas").getContext("2d");
  if (!measurer) return text.length * TITLE_SIZE * 0.55;
  measurer.font = TITLE_FONT;
  return measurer.measureText(text).width;
}

function clip(text: string): string {
  if (measure(text) <= TITLE_WIDTH) return text;
  let cut = text;
  while (cut.length > 1 && measure(`${cut.trimEnd()}…`) > TITLE_WIDTH) cut = cut.slice(0, -1);
  return `${cut.trimEnd()}…`;
}

const widest = (lines: string[]) => Math.max(...lines.map(measure));
const narrowest = (a: string[] | null, b: string[]) => (a && widest(a) <= widest(b) ? a : b);

/** A title on its slot: one line when it fits, else two (or three when two won't do) split between words where the
 * longest line is shortest, each cut short with "…" only if it still doesn't fit. */
function titleLines(title: string): string[] {
  if (measure(title) <= TITLE_WIDTH) return [title];
  const words = title.split(" ");
  const join = (from: number, to?: number) => words.slice(from, to).join(" ");
  let best = words.slice(1).reduce<string[] | null>((b, _, i) => narrowest(b, [join(0, i + 1), join(i + 1)]), null);
  if (!best || widest(best) > TITLE_WIDTH) {
    for (let i = 1; i < words.length; i++) for (let j = i + 1; j < words.length; j++) best = narrowest(best, [join(0, i), join(i, j), join(j)]);
  }
  return (best ?? [title]).map(clip);
}

/** Whether the titles' font has loaded (it's fetched when the wheel first shows): the lines are measured again then. */
function useTitleFont(): boolean {
  const [ready, setReady] = useState(() => !document.fonts || document.fonts.check(TITLE_FONT));
  useEffect(() => {
    if (ready) return;
    let live = true;
    document.fonts.load(TITLE_FONT).then(
      () => live && setReady(true),
      () => undefined,
    );
    return () => {
      live = false;
    };
  }, [ready]);
  return ready;
}

/** How far from the middle the ball is, `u` of the way to landing: on the track, then falling off it faster and
 * faster, then hopping over the frets, lower each time, until it settles. */
function ballRadius(u: number): number {
  if (u < DROP) return TRACK;
  const v = (u - DROP) / (1 - DROP);
  if (v < 0.4) return TRACK - (TRACK - POCKET) * (v / 0.4) ** 2;
  const w = (v - 0.4) / 0.6;
  return POCKET + 15 * (1 - w) ** 2 * Math.abs(Math.sin(3 * Math.PI * w));
}

/** The bowl, which doesn't turn: the wooden rim, the polished track the ball runs on, and the lower track's diamonds. */
const Bowl = memo(function Bowl() {
  return (
    <svg viewBox={`0 0 ${SIZE} ${SIZE}`} className="absolute inset-0 size-full" aria-hidden>
      <defs>
        <radialGradient id="roulette-rim">
          <stop offset="0.9" stopColor="#5e3414" />
          <stop offset="0.96" stopColor="#8d5729" />
          <stop offset="1" stopColor="#331c09" />
        </radialGradient>
        <radialGradient id="roulette-track">
          <stop offset="0.86" stopColor="#120a04" />
          <stop offset="0.95" stopColor="#3c210c" />
          <stop offset="1" stopColor="#5b3416" />
        </radialGradient>
      </defs>
      <circle cx={C} cy={C} r={C - 1} fill="url(#roulette-rim)" />
      <circle cx={C} cy={C} r={238} fill="url(#roulette-track)" stroke={BRASS} strokeWidth={1.5} />
      {/* the light catching the track's curve */}
      <path d={`M${at(TRACK, 215).join(",")} A${TRACK},${TRACK} 0 0 1 ${at(TRACK, 305).join(",")}`} fill="none" stroke="#fff" strokeOpacity={0.09} strokeWidth={12} strokeLinecap="round" />
      <circle cx={C} cy={C} r={APRON} fill="#0d0804" stroke="#000" strokeOpacity={0.5} />
      {Array.from({ length: 8 }, (_, i) => {
        const deg = i * 45 + 22.5;
        const [x, y] = at(203, deg);
        const long = i % 2 === 0;
        return (
          <path
            key={i}
            d={long ? `M${x},${y - 7} L${x + 2.6},${y} L${x},${y + 7} L${x - 2.6},${y} Z` : `M${x - 5},${y} L${x},${y - 2.6} L${x + 5},${y} L${x},${y + 2.6} Z`}
            transform={`rotate(${deg} ${x} ${y})`}
            fill={BRASS}
            stroke={BRASS_DARK}
            strokeWidth={0.6}
          />
        );
      })}
    </svg>
  );
});

/** The turning part: the colored ring with the titles, the pockets between their brass frets, and the cone with its
 * turret. The winner's title turns brass once the ball is in. */
const Rotor = memo(
  forwardRef<SVGSVGElement, { slots: WatchProfile[]; winner: number | null; fontReady: boolean }>(function Rotor({ slots, winner, fontReady }, ref) {
    const n = Math.max(slots.length, 1);
    // eslint-disable-next-line react-hooks/exhaustive-deps
    const lines = useMemo(() => slots.map((m) => titleLines(m.title)), [slots, fontReady]);
    return (
      <svg ref={ref} viewBox={`0 0 ${SIZE} ${SIZE}`} className="roulette-rotor absolute inset-0 size-full" role="img" aria-label={`A roulette wheel of ${slots.length} movies`}>
        <defs>
          <radialGradient id="roulette-depth">
            <stop offset={POCKETS / ROTOR} stopColor="#000" stopOpacity={0.55} />
            <stop offset={NUMBERS / ROTOR} stopColor="#000" stopOpacity={0.15} />
            <stop offset="1" stopColor="#000" stopOpacity={0} />
          </radialGradient>
          <radialGradient id="roulette-cone" cx="45%" cy="40%">
            <stop offset="0" stopColor="#9c6732" />
            <stop offset="0.7" stopColor="#6b3f18" />
            <stop offset="1" stopColor="#3b210b" />
          </radialGradient>
          <linearGradient id="roulette-brass" x1="0" y1="0" x2="1" y2="1">
            <stop offset="0" stopColor="#f4dc94" />
            <stop offset="0.5" stopColor={BRASS} />
            <stop offset="1" stopColor={BRASS_DARK} />
          </linearGradient>
        </defs>
        <circle cx={C} cy={C} r={ROTOR} fill={BRASS_DARK} />
        {slots.map((m, i) => (
          <g key={m.id}>
            <path d={sector(i, n, NUMBERS, ROTOR - 3)} fill={pocketColor(i)} />
            <path d={sector(i, n, POCKETS, NUMBERS)} fill={pocketColor(i)} />
          </g>
        ))}
        <circle cx={C} cy={C} r={ROTOR - 3} fill="url(#roulette-depth)" />
        {slots.map((_, i) => {
          const deg = (i / n) * 360;
          const [x0, y0] = at(POCKETS, deg);
          const [x1, y1] = at(NUMBERS, deg);
          const [x2, y2] = at(ROTOR - 3, deg);
          return (
            <g key={i}>
              <line x1={x1} y1={y1} x2={x2} y2={y2} stroke={BRASS} strokeOpacity={0.55} strokeWidth={1} />
              <line x1={x0} y1={y0} x2={x1} y2={y1} stroke="url(#roulette-brass)" strokeWidth={2.4} strokeLinecap="round" />
            </g>
          );
        })}
        <circle cx={C} cy={C} r={NUMBERS} fill="none" stroke={BRASS} strokeWidth={1.6} />
        <circle cx={C} cy={C} r={ROTOR - 3} fill="none" stroke={BRASS} strokeWidth={1.4} />
        {slots.map((m, i) => (
          <text
            key={m.id}
            transform={`rotate(${((i + 0.5) / n) * 360 - 90} ${C} ${C})`}
            textAnchor="middle"
            dominantBaseline="middle"
            fill={i === winner ? BRASS : "#f6f0e1"}
            style={{ font: TITLE_FONT }}
          >
            {lines[i].map((line, j) => (
              <tspan key={j} x={C + (NUMBERS + ROTOR - 3) / 2} y={C + (j - (lines[i].length - 1) / 2) * TITLE_LEADING}>
                {line}
              </tspan>
            ))}
          </text>
        ))}
        <circle cx={C} cy={C} r={POCKETS} fill="url(#roulette-cone)" stroke="url(#roulette-brass)" strokeWidth={3} />
        <circle cx={C} cy={C} r={21} fill="none" stroke={BRASS} strokeOpacity={0.6} strokeWidth={1.2} />
        {/* the turret */}
        {[0, 90, 180, 270].map((deg) => {
          const [x, y] = at(26, deg);
          return (
            <g key={deg}>
              <rect x={C - 2.5} y={C - 26} width={5} height={26} rx={2.5} fill="url(#roulette-brass)" transform={`rotate(${deg} ${C} ${C})`} />
              <circle cx={x} cy={y} r={4} fill="url(#roulette-brass)" stroke={BRASS_DARK} strokeWidth={0.8} />
            </g>
          );
        })}
        <circle cx={C} cy={C} r={10} fill="url(#roulette-brass)" stroke={BRASS_DARK} strokeWidth={1} />
      </svg>
    );
  }),
);

function Wheel({ slots, winner, spins, landed, onStopped }: { slots: WatchProfile[]; winner: number | null; spins: number; landed: boolean; onStopped: () => void }) {
  const box = useRef<HTMLDivElement>(null);
  const rotor = useRef<SVGSVGElement>(null);
  const ball = useRef<HTMLSpanElement>(null);
  // where things are, kept out of React: a frame of the spin is two transforms, no render
  const now = useRef({ rotor: 0, ball: 28, r: TRACK });
  const stopped = useRef(onStopped);
  stopped.current = onStopped;
  const fontReady = useTitleFont();

  const place = useCallback(() => {
    const el = box.current;
    if (!el) return;
    const { rotor: turn, ball: deg, r } = now.current;
    const scale = el.clientWidth / SIZE;
    const [x, y] = at(r, deg);
    if (rotor.current) rotor.current.style.transform = `rotate(${turn}deg)`;
    if (ball.current) ball.current.style.transform = `translate(${(x - BALL / 2) * scale}px, ${(y - BALL / 2) * scale}px)`;
  }, []);

  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const observer = new ResizeObserver(place);
    observer.observe(el);
    return () => observer.disconnect();
  }, [place]);

  // a fresh wheel: the ball back on the track
  useLayoutEffect(() => {
    now.current.r = TRACK;
    place();
  }, [slots, place]);

  useEffect(() => {
    if (!spins || winner === null || !slots.length) return;
    const state = now.current;
    const wheel = rotor.current;
    const pocket = ((winner + 0.5) / slots.length) * 360;
    const from = state.rotor;
    const turn = 540 + Math.random() * 300;
    // the ball goes the other way round, five and a bit turns more than the wheel, ending in the pocket
    const ahead = 360 * 5 + ((((state.ball - from - pocket) % 360) + 360) % 360);
    const finish = () => {
      state.rotor %= 360;
      state.ball %= 360;
      place();
      wheel?.removeAttribute("data-spinning");
      stopped.current();
    };
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      state.rotor = from + turn;
      state.ball = state.rotor + pocket;
      state.r = POCKET;
      finish();
      return;
    }
    wheel?.setAttribute("data-spinning", "");
    const start = performance.now();
    let frame = 0;
    const step = (time: number) => {
      const t = Math.min(1, (time - start) / SPIN_MS);
      const u = Math.min(1, (time - start) / LAND_MS);
      state.rotor = from + turn * (1 - (1 - t) ** 3);
      state.ball = state.rotor + pocket + ahead * (1 - u) ** 3;
      state.r = ballRadius(u);
      place();
      if (t < 1) frame = requestAnimationFrame(step);
      else finish();
    };
    frame = requestAnimationFrame(step);
    return () => {
      cancelAnimationFrame(frame);
      wheel?.removeAttribute("data-spinning");
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [spins]);

  return (
    <div ref={box} className="relative aspect-square" style={{ width: "var(--wheel)" }}>
      <Bowl />
      <Rotor ref={rotor} slots={slots} winner={landed ? winner : null} fontReady={fontReady} />
      {/* the light on the wheel stays where it is as it turns */}
      <div aria-hidden className="roulette-gloss pointer-events-none absolute rounded-full" style={{ inset: `${((C - ROTOR) / SIZE) * 100}%` }} />
      <span ref={ball} aria-hidden className="roulette-ball absolute top-0 left-0 rounded-full" style={{ width: `${(BALL / SIZE) * 100}%`, height: `${(BALL / SIZE) * 100}%` }} />
    </div>
  );
}

export function RouletteDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [genre, setGenre] = useState("");
  const [minutes, setMinutes] = useState("");
  const [unwatched, setUnwatched] = useState(true);
  const [result, setResult] = useState<Spin | null>(null);
  const [spins, setSpins] = useState(0);
  const [phase, setPhase] = useState<"ready" | "spinning" | "landed">("ready");
  const spinAfterLoad = useRef(false);

  const turnTo = (r: Spin) => {
    if (r.winner === null || r.slots.length === 0) return;
    setPhase("spinning");
    setSpins((n) => n + 1);
  };

  const load = useMutation({
    mutationFn: () => {
      const params = new URLSearchParams({ unwatched: String(unwatched) });
      if (genre) params.set("genre", genre);
      if (minutes) params.set("minutes", minutes);
      return api<Spin>(`/watchnow/roulette?${params}`);
    },
    onSuccess: (r) => {
      setResult(r);
      setPhase("ready");
      if (spinAfterLoad.current) {
        spinAfterLoad.current = false;
        turnTo(r);
      }
    },
  });

  // a fresh wheel when it opens and whenever the filters change; it waits for Spin
  useEffect(() => {
    if (open) load.mutate();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, genre, minutes, unwatched]);

  const spin = () => {
    if (!result) return;
    if (phase === "ready") turnTo(result);
    else {
      spinAfterLoad.current = true;
      load.mutate();
    }
  };

  const pick = phase === "landed" && result?.winner != null ? result.slots[result.winner] : null;
  const genres = [{ value: "", label: "Any genre" }, ...(result?.genres ?? []).map((g) => ({ value: g, label: g }))];

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      {/* --wheel: as big as the window allows. Wide windows put the wheel on the left and the rest in a panel beside
          it (the dialog as wide as the two, the gap and its padding); narrower ones stack them, the wheel leaving room
          for the rows around it. */}
      <DialogContent
        className="dark bg-tile text-foreground [--wheel:min(34rem,calc(100dvh_-_23rem),calc(100vw_-_5rem))] sm:max-w-[min(40rem,calc(100%-2rem))] lg:w-[calc(var(--wheel)_+_24rem_+_2px)] lg:max-w-none lg:grid-cols-[var(--wheel)_19rem] lg:gap-x-8 lg:[--wheel:min(46rem,calc(100dvh_-_7rem),calc(100vw_-_27rem))]"
        aria-describedby={undefined}
      >
        <div className="flex flex-col items-center gap-4 lg:col-start-2 lg:row-start-1 lg:items-start lg:self-end lg:pr-6">
          <DialogTitle className="text-center lg:text-left lg:text-2xl">What Should I Watch?</DialogTitle>
          <div className="flex flex-wrap items-center justify-center gap-2 lg:flex-col lg:items-start">
            <Select value={genre} onValueChange={setGenre} options={genres} aria-label="Genre" />
            <Select value={minutes} onValueChange={setMinutes} options={RUNTIMES} aria-label="Length" />
            <label className="flex items-center gap-2 px-1 text-sm">
              <Switch checked={unwatched} onCheckedChange={setUnwatched} /> Not seen yet
            </label>
          </div>
        </div>
        <div className="flex justify-center lg:col-start-1 lg:row-span-2 lg:row-start-1">
          {load.error ? (
            <p className="py-10 text-sm text-muted-foreground">{errorMessage(load.error)}</p>
          ) : result && result.slots.length === 0 ? (
            <p className="py-10 text-center text-sm text-muted-foreground">Nothing fits.</p>
          ) : result ? (
            <Wheel slots={result.slots} winner={result.winner} spins={spins} landed={phase === "landed"} onStopped={() => setPhase("landed")} />
          ) : (
            <div className="grid aspect-square place-items-center" style={{ width: "var(--wheel)" }}>
              <Loader2 className="size-6 animate-spin text-muted-foreground" />
            </div>
          )}
        </div>
        {/* Spin, or what it landed on with Spin again */}
        <div className="flex flex-col items-center lg:col-start-2 lg:row-start-2 lg:items-stretch lg:self-start">
          {pick ? (
            <div className="flex w-full flex-col gap-3 rounded-xl bg-white/5 p-3">
              <div className="flex items-center gap-3">
                <Poster path={pick.poster_path} title={pick.title} mediaType="movie" size="w185" className="w-16 shrink-0" />
                <div className="min-w-0 flex-1">
                  <p className="line-clamp-2 font-medium">{pick.title}</p>
                  <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                    {[pick.year || null, pick.runtime ? `${runtime(pick.runtime)} · done by ${endsAt(pick.runtime)}` : null, pick.imdb_rating ? `IMDb ${pick.imdb_rating.toFixed(1)}` : null]
                      .filter(Boolean)
                      .join(" · ")}
                  </p>
                </div>
              </div>
              <div className="flex gap-2">
                {watchLink(pick) ? (
                  <WatchOnPlex url={watchLink(pick)!.url} label={watchLink(pick)!.label} size="sm" />
                ) : (
                  <Button variant="secondary" size="sm" asChild>
                    <Link to={`/movies/${pick.id}`} onClick={() => onOpenChange(false)}>
                      See it
                    </Link>
                  </Button>
                )}
                <Button variant="outline" size="sm" onClick={spin} disabled={load.isPending}>
                  {load.isPending ? <Loader2 className="animate-spin" /> : <Dices />} Spin again
                </Button>
              </div>
            </div>
          ) : (
            <Button size="lg" onClick={spin} disabled={!result?.slots.length || load.isPending || phase === "spinning"}>
              {load.isPending ? <Loader2 className="animate-spin" /> : <Dices />} Spin
            </Button>
          )}
        </div>
      </DialogContent>
    </Dialog>
  );
}
