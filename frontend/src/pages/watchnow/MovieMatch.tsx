import { useMutation } from "@tanstack/react-query";
import { Heart, Loader2, Play, RotateCcw, Sparkles, Star, X } from "lucide-react";
import { type CSSProperties, type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router";
import { Poster } from "@/components/titles/TitleBits";
import { watchLink } from "@/components/titles/WatchOnPlex";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { api, errorMessage } from "@/lib/api";
import { tmdbImage } from "@/lib/images";
import { cn, relativeTime } from "@/lib/utils";

/** Movie Match (Library > Watch Now): a dating profile of what you're after tonight, then the movies in your library
 * that answer it, one at a time; say "Watch this" and the hearts fly. Its own romantic look (cursive, roses) lives in
 * index.css (`.love`). Backend: mastarr/watchnow.py `match`. */

/** Backend mastarr/watchnow.py: a library movie as a profile. */
export interface WatchProfile {
  id: number;
  tmdb_id: number;
  title: string;
  year: number;
  age: number | null;
  overview: string | null;
  poster_path: string | null;
  backdrop_path: string | null;
  runtime: number;
  genres: string[];
  certification: string | null;
  imdb_rating: number | null;
  plex_url: string | null;
  jellyfin_url: string | null;
  watched: number;
  last_watched: string | null;
  match?: number;
  reasons?: string[];
  /** Watch Now's shelves: the cards' marks, as on the Movies page. */
  monitored?: boolean;
  cutoff?: "wanted" | "stopped" | null;
}

interface Wishes {
  moods: string[];
  minutes: number | null;
  eras: string[];
  company: string | null;
  seen: "new" | "again" | "any";
  min_rating: number | null;
}

const NO_WISHES: Wishes = { moods: [], minutes: null, eras: [], company: null, seen: "new", min_rating: null };
const WISHES_KEY = "mastarr.watchnow.profile";

const MOODS = [
  ["laugh", "Laugh"],
  ["feel", "Feel something"],
  ["thrill", "Be on the edge"],
  ["scared", "Be scared"],
  ["swoon", "Swoon"],
  ["think", "Think"],
  ["escape", "Escape"],
  ["cozy", "Get cozy"],
  ["learn", "Learn something"],
] as const;
const TIMES: [number | null, string][] = [
  [90, "90 minutes"],
  [120, "2 hours"],
  [150, "2½ hours"],
  [null, "All night"],
];
const COMPANY = [
  ["solo", "Just me"],
  ["date", "A date"],
  ["friends", "Friends"],
  ["family", "Family"],
  ["kids", "Kids"],
] as const;
const ERAS = [
  ["classic", "Classics"],
  ["1970", "70s"],
  ["1980", "80s"],
  ["1990", "90s"],
  ["2000", "2000s"],
  ["2010", "2010s"],
  ["2020", "Now"],
] as const;
const SEEN = [
  ["new", "Something new"],
  ["again", "An old flame"],
  ["any", "Either"],
] as const;
const RATINGS: [number | null, string][] = [
  [null, "Any"],
  [6, "6+"],
  [7, "7+"],
  [8, "8+"],
];

export const runtime = (minutes: number) => (minutes >= 60 ? `${Math.floor(minutes / 60)}h ${String(minutes % 60).padStart(2, "0")}m` : `${minutes}m`);
export const endsAt = (minutes: number) => new Date(Date.now() + minutes * 60_000).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });

function readWishes(): Wishes {
  try {
    return { ...NO_WISHES, ...(JSON.parse(localStorage.getItem(WISHES_KEY) ?? "null") as Partial<Wishes> | null) };
  } catch {
    return NO_WISHES;
  }
}

type Vars = CSSProperties & Record<`--${string}`, string | number>;

function HeartShape({ className, style }: { className?: string; style?: CSSProperties }) {
  return (
    <svg viewBox="0 0 24 24" aria-hidden className={className} style={style} fill="currentColor">
      <path d="M12 21s-7.5-4.6-10-9.3C.3 8.4 2 4.5 5.8 4.1 8.3 3.8 10.2 5.2 12 7.3c1.8-2.1 3.7-3.5 6.2-3.2 3.8.4 5.5 4.3 3.8 7.6C19.5 16.4 12 21 12 21z" />
    </svg>
  );
}

const rand = (i: number, salt: number) => {
  const x = Math.sin(i * 12.9898 + salt * 78.233) * 43758.5453;
  return x - Math.floor(x);
};

/** Hearts drifting up behind everything, now and then. */
function FloatingHearts() {
  const hearts = useMemo(() => Array.from({ length: 16 }, (_, i) => ({ left: `${rand(i, 1) * 100}%`, size: 10 + rand(i, 2) * 22, seconds: 9 + rand(i, 3) * 9, delay: -rand(i, 4) * 18, drift: (rand(i, 5) - 0.5) * 80 })), []);
  return (
    <div aria-hidden className="pointer-events-none absolute inset-0 overflow-hidden">
      {hearts.map((h, i) => (
        <HeartShape
          key={i}
          className="love-float absolute bottom-[-40px] text-[#ff7aa8]"
          style={{ left: h.left, width: h.size, height: h.size, animationDuration: `${h.seconds}s`, animationDelay: `${h.delay}s`, "--drift": `${h.drift}px` } as Vars}
        />
      ))}
    </div>
  );
}

interface Burst {
  id: number;
  x: number;
  y: number;
}

const BURST_COLORS = ["#ff2d7d", "#ff6fa5", "#ff9cc6", "#e3122a", "#ffd1df"];

/** A burst of hearts flying up and out from a point (Watch this, It's a match). */
function HeartBurst({ x, y }: { x: number; y: number }) {
  const hearts = useMemo(
    () =>
      Array.from({ length: 28 }, (_, i) => {
        const angle = -Math.PI / 2 + (rand(i, 11) - 0.5) * Math.PI * 1.4;
        const distance = 120 + rand(i, 12) * 260;
        return {
          dx: Math.cos(angle) * distance,
          dy: Math.sin(angle) * distance - 60,
          rot: (rand(i, 13) - 0.5) * 120,
          size: 14 + rand(i, 14) * 22,
          delay: rand(i, 15) * 0.25,
          color: BURST_COLORS[i % BURST_COLORS.length],
        };
      }),
    [],
  );
  return (
    <div aria-hidden className="pointer-events-none fixed z-[60]" style={{ left: x, top: y }}>
      {hearts.map((h, i) => (
        <HeartShape
          key={i}
          className="love-burst absolute -translate-x-1/2 -translate-y-1/2"
          style={{ width: h.size, height: h.size, color: h.color, animationDelay: `${h.delay}s`, "--dx": `${h.dx}px`, "--dy": `${h.dy}px`, "--rot": `${h.rot}deg` } as Vars}
        />
      ))}
    </div>
  );
}

function useBursts(): [Burst[], (from: HTMLElement | null) => void] {
  const [bursts, setBursts] = useState<Burst[]>([]);
  const next = useRef(0);
  const fire = useCallback((from: HTMLElement | null) => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const rect = from?.getBoundingClientRect();
    const id = next.current++;
    const burst = { id, x: rect ? rect.left + rect.width / 2 : window.innerWidth / 2, y: rect ? rect.top + rect.height / 2 : window.innerHeight / 2 };
    setBursts((b) => [...b, burst]);
    window.setTimeout(() => setBursts((b) => b.filter((x) => x.id !== id)), 2600);
  }, []);
  return [bursts, fire];
}

function Chip({ on, onClick, children }: { on: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <button type="button" aria-pressed={on} onClick={onClick} className={cn("love-chip h-8 rounded-full border px-3.5 text-sm transition-colors active:scale-95", on && "love-chip-on")}>
      {children}
    </button>
  );
}

function Question({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-2">
      <div className="love-script text-[26px] leading-none text-[#ffd1df]">{label}</div>
      <div className="flex flex-wrap gap-1.5">{children}</div>
    </div>
  );
}

/** One movie's dating profile: name and age, height (runtime), interests (genres), about me, and why it's a match. */
function MatchCard({ movie, leaving }: { movie: WatchProfile; leaving: "pass" | "like" | null }) {
  const backdrop = tmdbImage(movie.backdrop_path, "w1280");
  return (
    <div
      className={cn(
        "relative flex min-h-[400px] overflow-hidden rounded-2xl border border-[#ff9cc6]/25 bg-[#2a0a18]/80 text-[#fff5f8] transition-[transform,opacity] duration-300 ease-out",
        leaving === "pass" && "-translate-x-[110%] -rotate-6 opacity-0",
        leaving === "like" && "translate-x-[110%] rotate-6 opacity-0",
      )}
    >
      {backdrop && <img src={backdrop} alt="" aria-hidden className="absolute inset-0 size-full object-cover opacity-[0.18] mix-blend-luminosity" />}
      <div className="relative flex min-w-0 flex-1 gap-6 p-6">
        <Poster path={movie.poster_path} title={movie.title} mediaType="movie" size="w342" className="love-glow w-40 self-start" />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <div className="flex items-start gap-3">
            <h3 className="min-w-0 flex-1 text-3xl font-medium">
              {movie.title}
              {movie.age !== null && <span className="font-light text-[#ffd1df]/70">, {movie.age}</span>}
            </h3>
            {movie.match !== undefined && <span className="shrink-0 rounded-full bg-[#ff2d7d] px-3 py-1 text-sm font-medium text-white tabular-nums">{movie.match}% match</span>}
          </div>
          <div className="flex flex-wrap gap-x-4 gap-y-1 text-sm text-[#ffd1df]/75 tabular-nums">
            {movie.runtime > 0 && (
              <span>
                Height {runtime(movie.runtime)} · done by {endsAt(movie.runtime)}
              </span>
            )}
            {movie.certification && <span>{movie.certification}</span>}
            {movie.imdb_rating && <span>IMDb {movie.imdb_rating.toFixed(1)}</span>}
            <span>{movie.watched ? `Last date: ${relativeTime(movie.last_watched)}` : "Never met"}</span>
          </div>
          {movie.genres.length > 0 && (
            <div className="flex flex-wrap gap-1.5">
              {movie.genres.slice(0, 5).map((g) => (
                <span key={g} className="rounded-full bg-[#ff9cc6]/15 px-2.5 py-0.5 text-xs font-medium text-[#ffd1df]">
                  {g}
                </span>
              ))}
            </div>
          )}
          {movie.overview && <p className="line-clamp-4 max-w-2xl text-sm text-[#fff5f8]/90">{movie.overview}</p>}
          {movie.reasons && movie.reasons.length > 0 && (
            <ul className="mt-auto flex flex-wrap gap-x-4 gap-y-1.5 text-sm">
              {movie.reasons.map((r) => (
                <li key={r} className="flex items-center gap-1.5">
                  <Heart className="size-3.5 fill-[#ff4d8d] text-[#ff4d8d]" /> {r}
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}

/** "It's a match!": the movie you picked, framed in hearts, and where to watch it. */
function Matched({ movie, onWatch, onClose, onKeepLooking }: { movie: WatchProfile; onWatch: (el: HTMLElement) => void; onClose: () => void; onKeepLooking: () => void }) {
  const watch = watchLink(movie);
  return (
    <div className="love-pop flex min-h-[400px] flex-col items-center justify-center gap-5 py-4 text-center">
      <div className="love-script text-[72px] leading-none text-[#ffd1df] [text-shadow:0_0_24px_rgb(255_77_141/55%)]">It's a match!</div>
      <div className="relative">
        <HeartShape className="love-beat absolute top-1/2 -left-14 size-10 -translate-y-1/2 text-[#ff2d7d]" />
        <Link to={`/movies/${movie.id}`} onClick={onClose} className="block">
          <Poster path={movie.poster_path} title={movie.title} mediaType="movie" size="w342" className="love-glow w-40" />
        </Link>
        <HeartShape className="love-beat absolute top-1/2 -right-14 size-10 -translate-y-1/2 text-[#ff2d7d] [animation-delay:-0.4s]" />
      </div>
      <div className="text-lg font-medium">
        {movie.title} {movie.year ? <span className="font-light text-[#ffd1df]/70">({movie.year})</span> : null}
      </div>
      <div className="flex flex-wrap justify-center gap-2">
        {watch && (
          <a href={watch.url} target="_blank" rel="noreferrer" onClick={(e) => onWatch(e.currentTarget)} className="love-button inline-flex h-10 items-center gap-2 rounded-full px-5 text-sm font-medium">
            <Play className="size-4 fill-current" /> {watch.label}
          </a>
        )}
        <Link to={`/movies/${movie.id}`} onClick={onClose} className="love-ghost inline-flex h-10 items-center rounded-full px-5 text-sm font-medium">
          See the movie
        </Link>
        <button type="button" onClick={onKeepLooking} className="love-ghost inline-flex h-10 items-center rounded-full px-5 text-sm font-medium">
          Keep looking
        </button>
      </div>
    </div>
  );
}

export function MovieMatchDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [wishes, setWishes] = useState<Wishes>(readWishes);
  const [matches, setMatches] = useState<WatchProfile[] | null>(null);
  const [index, setIndex] = useState(0);
  const [leaving, setLeaving] = useState<"pass" | "like" | null>(null);
  const [matched, setMatched] = useState<WatchProfile | null>(null);
  const [later, setLater] = useState<WatchProfile[]>([]);
  const [bursts, burst] = useBursts();
  const likeButton = useRef<HTMLButtonElement>(null);
  const find = useMutation({
    mutationFn: (w: Wishes) => api<WatchProfile[]>("/watchnow/match", { method: "POST", body: w }),
    onSuccess: (found) => {
      setMatches(found);
      setIndex(0);
      setMatched(null);
    },
  });
  const set = (change: Partial<Wishes>) => {
    const next = { ...wishes, ...change };
    setWishes(next);
    try {
      localStorage.setItem(WISHES_KEY, JSON.stringify(next));
    } catch {
      /* kept for this visit */
    }
  };
  const toggle = (list: string[], value: string) => (list.includes(value) ? list.filter((v) => v !== value) : [...list, value]);
  const current = matches?.[index] ?? null;
  const next = useCallback(
    (how: "pass" | "like" | "later") => {
      if (!current || leaving) return;
      if (how === "later") setLater((l) => (l.some((m) => m.id === current.id) ? l : [...l, current]));
      if (how === "like") burst(likeButton.current);
      setLeaving(how === "like" ? "like" : "pass");
      window.setTimeout(() => {
        setLeaving(null);
        if (how === "like") setMatched(current);
        setIndex((i) => i + 1);
      }, 280);
    },
    [current, leaving, burst],
  );
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (!current || matched || (e.target as HTMLElement)?.closest("input, textarea, [contenteditable]")) return;
      if (e.key === "ArrowLeft") next("pass");
      else if (e.key === "ArrowRight") next("like");
      else if (e.key === "ArrowUp") next("later");
      else return;
      e.preventDefault();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, current, matched, next]);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="love max-w-[min(72rem,calc(100%-2rem))] gap-0 overflow-hidden border-[#ff9cc6]/25 p-0 sm:max-w-[min(72rem,calc(100%-2rem))]">
        <FloatingHearts />
        <div className="relative max-h-[calc(100dvh-2rem)] overflow-y-auto p-7">
          <div className="mb-6 flex items-end gap-4 pr-8">
            <DialogTitle className="love-script text-[64px] leading-[0.9] font-normal text-[#ffd1df] [text-shadow:0_0_24px_rgb(255_77_141/45%)]">Movie Match</DialogTitle>
          </div>
          <div className="grid grid-cols-1 gap-8 lg:grid-cols-[minmax(0,360px)_minmax(0,1fr)]">
            <div className="flex flex-col gap-5">
              <Question label="Tonight I want to…">
                {MOODS.map(([value, label]) => (
                  <Chip key={value} on={wishes.moods.includes(value)} onClick={() => set({ moods: toggle(wishes.moods, value) })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <Question label="I've got…">
                {TIMES.map(([value, label]) => (
                  <Chip key={label} on={wishes.minutes === value} onClick={() => set({ minutes: value })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <Question label="I'm watching with…">
                {COMPANY.map(([value, label]) => (
                  <Chip key={value} on={wishes.company === value} onClick={() => set({ company: wishes.company === value ? null : value })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <Question label="I like them from…">
                {ERAS.map(([value, label]) => (
                  <Chip key={value} on={wishes.eras.includes(value)} onClick={() => set({ eras: toggle(wishes.eras, value) })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <Question label="Seen it before?">
                {SEEN.map(([value, label]) => (
                  <Chip key={value} on={wishes.seen === value} onClick={() => set({ seen: value })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <Question label="Rated at least…">
                {RATINGS.map(([value, label]) => (
                  <Chip key={label} on={wishes.min_rating === value} onClick={() => set({ min_rating: value })}>
                    {label}
                  </Chip>
                ))}
              </Question>
              <div className="flex gap-2 pt-1">
                <button type="button" onClick={() => find.mutate(wishes)} disabled={find.isPending} className="love-button inline-flex h-10 items-center gap-2 rounded-full px-5 text-sm font-medium disabled:opacity-60">
                  {find.isPending ? <Loader2 className="size-4 animate-spin" /> : <Sparkles className="size-4" />} Find my match
                </button>
                <button type="button" onClick={() => set(NO_WISHES)} className="love-ghost inline-flex h-10 items-center gap-2 rounded-full px-5 text-sm font-medium">
                  <RotateCcw className="size-4" /> Start over
                </button>
              </div>
              {find.error && <p className="text-sm text-[#ff8a8a]">{errorMessage(find.error)}</p>}
            </div>

            <div className="flex min-w-0 flex-col gap-4">
              {matched ? (
                <Matched movie={matched} onWatch={burst} onClose={() => onOpenChange(false)} onKeepLooking={() => setMatched(null)} />
              ) : current ? (
                <>
                  <MatchCard key={current.id} movie={current} leaving={leaving} />
                  <div className="flex items-center justify-center gap-4">
                    <button type="button" onClick={() => next("pass")} aria-label="Pass (left arrow)" className="love-ghost flex size-14 items-center justify-center rounded-full">
                      <X className="size-6" />
                    </button>
                    <button type="button" onClick={() => next("later")} aria-label="Maybe later (up arrow)" className="love-ghost flex size-11 items-center justify-center rounded-full">
                      <Star className="size-5" />
                    </button>
                    <button ref={likeButton} type="button" onClick={() => next("like")} aria-label="Watch this (right arrow)" className="love-button flex h-14 items-center gap-2 rounded-full px-6 text-base font-medium">
                      <Heart className="size-5 fill-current" /> Watch this
                    </button>
                  </div>
                  <p className="text-center text-xs text-[#ffd1df]/60 tabular-nums">
                    {index + 1} of {matches?.length} · ← pass · ↑ maybe later · → watch this
                  </p>
                </>
              ) : (
                <div className="flex min-h-[400px] flex-col items-center justify-center gap-3 rounded-2xl border border-dashed border-[#ff9cc6]/30 p-8 text-center">
                  <HeartShape className="love-beat size-12 text-[#ff4d8d]" />
                  {matches === null ? (
                    <>
                      <div className="love-script text-[40px] leading-none text-[#ffd1df]">Your perfect night awaits</div>
                      <p className="max-w-sm text-sm text-[#ffd1df]/70">Fill in your profile and we'll introduce you.</p>
                    </>
                  ) : (
                    <>
                      <div className="love-script text-[40px] leading-none text-[#ffd1df]">{matches.length ? "That's everyone" : "No one's quite right"}</div>
                      <p className="max-w-sm text-sm text-[#ffd1df]/70">Loosen your profile, or give the maybes another look.</p>
                    </>
                  )}
                </div>
              )}
              {later.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <span className="text-[#ffd1df]/60">Maybe later:</span>
                  {later.map((m) => (
                    <button key={m.id} type="button" className="love-chip rounded-full border px-3 py-1 font-medium" onClick={() => setMatched(m)}>
                      {m.title}
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
        {/* outside the dialog: its transform would make the hearts' fixed position relative to it */}
        {createPortal(
          bursts.map((b) => <HeartBurst key={b.id} x={b.x} y={b.y} />),
          document.body,
        )}
      </DialogContent>
    </Dialog>
  );
}
