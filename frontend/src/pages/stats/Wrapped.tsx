import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { ChevronLeft, ChevronRight, Download, Gift, Loader2, Share2 } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { EmptyState } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useBranding } from "@/lib/branding";
import { plexImage, watchTime } from "@/lib/serverstats";
import { cn } from "@/lib/utils";

/* Mastarr Wrapped (Viewers > Overview's Wrapped): the year on the server as a deck of slides, each one an image
 * (drawn on a canvas, 1080 by 1350) to download, share or keep: the server's year, or one person's, to send them.
 * The numbers come from Plex's watch history (`serverstats/extras.py`, GET /serverstats/wrapped). */

interface Person {
  id: number;
  name: string;
  thumb: string | null;
}

interface Titled {
  title: string;
  thumb: string | null;
}

interface Month {
  movies: number;
  episodes: number;
}

interface WrappedUser {
  user: Person;
  plays: number;
  movies: number;
  episodes: number;
  hours: number;
  movie_hours: number;
  episode_hours: number;
  titles: number;
  shows: number;
  active_days: number;
  top_genres: { name: string; plays: number }[];
  top_shows: (Titled & { episodes: number; hours: number })[];
  top_movies: (Titled & { times: number })[];
  most_rewatched: (Titled & { media_type: string; times: number }) | null;
  rewatches: number;
  longest_binge: { show: string; episodes: number; hours: number; date: string; thumb: string | null } | null;
  latest_night: { title: string; at: string; thumb: string | null } | null;
  first_play: (Titled & { date: string }) | null;
  last_play: (Titled & { date: string }) | null;
  monthly: Month[];
  /** Plays by the weekday (Monday first) and hour they started. */
  heatmap: number[][];
  busiest_month: number | null;
  favourite_weekday: string | null;
  peak_hour: number | null;
  night_plays: number;
  morning_plays: number;
  platform: string | null;
  streak: { days: number; start: string; end: string } | null;
  decade: { decade: number; movies: number } | null;
  taste_twin: { user: Person; percent: number; shared: number; example: string } | null;
  only_you: { count: number; examples: Titled[] } | null;
  firsts: number;
  requested: { asked: number; watched: number } | null;
  rank: number | null;
  share: number;
}

interface TopTitle extends Titled {
  viewers: number;
  plays: number;
  hours: number;
}

interface ServerYear {
  hours: number;
  movie_hours: number;
  episode_hours: number;
  plays: number;
  movies: number;
  episodes: number;
  people: number;
  titles: number;
  active_days: number;
  days: number;
  monthly: Month[];
  heatmap: number[][];
  busiest_day: { date: string; hours: number } | null;
  busiest_month: number | null;
  top_movies: TopTitle[];
  top_shows: TopTitle[];
  genres: { name: string; plays: number }[];
  previous: { year: number; hours: number; plays: number; people: number; titles: number } | null;
}

interface Wrapped {
  year: number;
  years: number[];
  users: WrappedUser[];
  server: ServerYear;
}

// -- drawing ------------------------------------------------------------------------------------------------------------

const W = 1080;
const H = 1350;
const PAD = 96;
const FONT = '"Inter Variable", Inter, sans-serif';
const COLOR = { bg: "#000000", text: "#f5f5f7", muted: "#a1a1a6", accent: "#2997ff", panel: "#1d1d1f", line: "#2a2a2c" };

const n = (value: number) => Math.round(value).toLocaleString();
const hours = (h: number) => watchTime(h * 3_600_000);
const plural = (count: number, word: string) => `${n(count)} ${word}${count === 1 ? "" : "s"}`;
const percent = (part: number, whole: number) => (whole ? Math.round((part / whole) * 100) : 0);
const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const hourName = (hour: number) => new Date(2000, 0, 1, hour).toLocaleTimeString(undefined, { hour: "numeric" });
const monthName = (month: number, style: "short" | "long" = "short") => new Date(2000, month - 1, 1).toLocaleDateString(undefined, { month: style });
const dayOf = (iso: string) => new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleDateString(undefined, { month: "short", day: "numeric" });

interface TextStyle {
  size: number;
  weight?: number;
  color?: string;
  align?: CanvasTextAlign;
  max?: number;
}

/** Text in Inter, tightened at display sizes as the UI is, cut short with an ellipsis past `max`. */
function text(ctx: CanvasRenderingContext2D, value: string, x: number, y: number, { size, weight = 600, color = COLOR.text, align = "left", max }: TextStyle) {
  ctx.font = `${weight} ${size}px ${FONT}`;
  ctx.fillStyle = color;
  ctx.textAlign = align;
  ctx.textBaseline = "alphabetic";
  if ("letterSpacing" in ctx) (ctx as CanvasRenderingContext2D & { letterSpacing: string }).letterSpacing = size >= 48 ? `${-size * 0.025}px` : "0px";
  let shown = value;
  if (max && ctx.measureText(shown).width > max) {
    while (shown.length > 1 && ctx.measureText(`${shown}…`).width > max) shown = shown.slice(0, -1);
    shown = `${shown.trimEnd()}…`;
  }
  ctx.fillText(shown, x, y);
}

function round(ctx: CanvasRenderingContext2D, x: number, y: number, w: number, h: number, r: number) {
  ctx.beginPath();
  ctx.roundRect(x, y, w, h, r);
}

const images = new Map<string, Promise<HTMLImageElement | null>>();

/** A Plex poster through Mastarr (same origin, so the canvas can still be saved). */
function poster(path: string | null, w: number, h: number): Promise<HTMLImageElement | null> {
  const url = plexImage(path, w, h);
  if (!url) return Promise.resolve(null);
  if (!images.has(url)) {
    images.set(
      url,
      new Promise((resolve) => {
        const img = new Image();
        img.onload = () => resolve(img);
        img.onerror = () => resolve(null);
        img.src = url;
      }),
    );
  }
  return images.get(url)!;
}

function drawPoster(ctx: CanvasRenderingContext2D, img: HTMLImageElement | null, x: number, y: number, w: number, h: number) {
  ctx.save();
  round(ctx, x, y, w, h, 14);
  ctx.clip();
  ctx.fillStyle = COLOR.panel;
  ctx.fillRect(x, y, w, h);
  if (img) {
    const scale = Math.max(w / img.width, h / img.height);
    const sw = w / scale;
    const sh = h / scale;
    ctx.drawImage(img, (img.width - sw) / 2, (img.height - sh) / 2, sw, sh, x, y, w, h);
  }
  ctx.restore();
}

interface Frame {
  label: string; // the top line: MASTARR WRAPPED · 2026
  footer: string; // the server's name
  page: number;
  pages: number;
}

function frame(ctx: CanvasRenderingContext2D, f: Frame) {
  ctx.fillStyle = COLOR.bg;
  ctx.fillRect(0, 0, W, H);
  const glow = ctx.createRadialGradient(W * 0.85, -100, 0, W * 0.85, -100, 900);
  glow.addColorStop(0, "rgba(41, 151, 255, 0.28)");
  glow.addColorStop(1, "rgba(41, 151, 255, 0)");
  ctx.fillStyle = glow;
  ctx.fillRect(0, 0, W, H);
  text(ctx, f.label, PAD, PAD + 20, { size: 26, weight: 700, color: COLOR.accent });
  text(ctx, f.footer, PAD, H - PAD + 10, { size: 26, weight: 600, color: COLOR.muted, max: W - 2 * PAD - 120 });
  text(ctx, `${f.page} / ${f.pages}`, W - PAD, H - PAD + 10, { size: 26, weight: 600, color: COLOR.muted, align: "right" });
}

function heading(ctx: CanvasRenderingContext2D, title: string, sub?: string) {
  text(ctx, title, PAD, 260, { size: 76, weight: 700, max: W - 2 * PAD });
  if (sub) text(ctx, sub, PAD, 320, { size: 34, weight: 400, color: COLOR.muted, max: W - 2 * PAD });
}

type Painter = (ctx: CanvasRenderingContext2D, f: Frame) => Promise<void> | void;

function cover(title: string, line: string, big: string, small: string): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    text(ctx, title, PAD, 560, { size: 150, weight: 700, max: W - 2 * PAD });
    text(ctx, line, PAD, 640, { size: 44, weight: 400, color: COLOR.muted, max: W - 2 * PAD });
    text(ctx, big, PAD, 900, { size: 120, weight: 700, color: COLOR.accent, max: W - 2 * PAD });
    text(ctx, small, PAD, 970, { size: 40, weight: 600, max: W - 2 * PAD });
  };
}

function numbers(title: string, stats: { value: string; label: string; detail?: string }[]): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    const colW = (W - 2 * PAD - 48) / 2;
    stats.slice(0, 4).forEach((s, i) => {
      const x = PAD + (i % 2) * (colW + 48);
      const y = 420 + Math.floor(i / 2) * 360;
      ctx.fillStyle = COLOR.panel;
      round(ctx, x, y, colW, 300, 28);
      ctx.fill();
      text(ctx, s.value, x + 40, y + 150, { size: 92, weight: 700, max: colW - 80 });
      text(ctx, s.label, x + 40, y + 212, { size: 34, weight: 600, color: COLOR.muted, max: colW - 80 });
      if (s.detail) text(ctx, s.detail, x + 40, y + 260, { size: 28, weight: 400, color: COLOR.accent, max: colW - 80 });
    });
  };
}

function titles(title: string, items: { title: string; thumb: string | null; detail: string }[], empty: string): Painter {
  return async (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    const shown = items.slice(0, 5);
    if (!shown.length) {
      text(ctx, empty, PAD, 460, { size: 40, weight: 400, color: COLOR.muted });
      return;
    }
    const art = await Promise.all(shown.map((t) => poster(t.thumb, 240, 360)));
    shown.forEach((t, i) => {
      const y = 380 + i * 176;
      text(ctx, String(i + 1), PAD + 24, y + 104, { size: 64, weight: 700, color: COLOR.accent, align: "center" });
      drawPoster(ctx, art[i], PAD + 80, y, 100, 150);
      text(ctx, t.title, PAD + 212, y + 66, { size: 46, weight: 700, max: W - PAD - (PAD + 212) });
      text(ctx, t.detail, PAD + 212, y + 116, { size: 32, weight: 400, color: COLOR.muted, max: W - PAD - (PAD + 212) });
    });
  };
}

function months(title: string, monthly: Month[], footer: string): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    const top = 420;
    const bottom = 1020;
    const slot = (W - 2 * PAD) / 12;
    const peak = Math.max(1, ...monthly.map((m) => m.movies + m.episodes));
    monthly.slice(0, 12).forEach((m, i) => {
      const x = PAD + i * slot + 8;
      const w = slot - 16;
      const tv = ((bottom - top) * m.episodes) / peak;
      const film = ((bottom - top) * m.movies) / peak;
      ctx.fillStyle = COLOR.text;
      if (tv > 0) {
        round(ctx, x, bottom - tv, w, tv, Math.min(8, tv / 2));
        ctx.fill();
      }
      ctx.fillStyle = COLOR.accent;
      if (film > 0) {
        round(ctx, x, bottom - tv - film - (tv > 0 ? 4 : 0), w, film, Math.min(8, film / 2));
        ctx.fill();
      }
      text(ctx, monthName(i + 1).slice(0, 1), x + w / 2, bottom + 52, { size: 28, weight: 600, color: COLOR.muted, align: "center" });
    });
    ctx.fillStyle = COLOR.accent;
    round(ctx, PAD, 1120, 28, 28, 8);
    ctx.fill();
    text(ctx, "Movies", PAD + 44, 1144, { size: 30, weight: 600, color: COLOR.muted });
    ctx.fillStyle = COLOR.text;
    round(ctx, PAD + 220, 1120, 28, 28, 8);
    ctx.fill();
    text(ctx, "TV", PAD + 264, 1144, { size: 30, weight: 600, color: COLOR.muted });
    text(ctx, footer, PAD, 1200, { size: 32, weight: 400, color: COLOR.text, max: W - 2 * PAD });
  };
}

function when(title: string, heatmap: number[][], line: string, sub: string): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    const left = PAD + 90;
    const cell = (W - left - PAD) / 24;
    const peak = Math.max(1, ...heatmap.flat());
    heatmap.slice(0, 7).forEach((row, d) => {
      const y = 420 + d * (cell + 10);
      text(ctx, WEEKDAYS[d], PAD, y + cell * 0.7, { size: 26, weight: 600, color: COLOR.muted });
      row.slice(0, 24).forEach((v, h) => {
        ctx.fillStyle = v ? `rgba(41, 151, 255, ${0.15 + 0.85 * (v / peak)})` : COLOR.panel;
        round(ctx, left + h * cell + 2, y, cell - 4, cell, 6);
        ctx.fill();
      });
    });
    const below = 420 + 7 * (cell + 10) + 44;
    [0, 6, 12, 18].forEach((h) => text(ctx, hourName(h), left + h * cell + 2, below, { size: 24, weight: 600, color: COLOR.muted }));
    text(ctx, line, PAD, below + 190, { size: 56, weight: 700, max: W - 2 * PAD });
    text(ctx, sub, PAD, below + 254, { size: 34, weight: 400, color: COLOR.muted, max: W - 2 * PAD });
  };
}

function bars(title: string, items: { label: string; value: number; detail: string }[], empty: string): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    const shown = items.slice(0, 6);
    if (!shown.length) {
      text(ctx, empty, PAD, 460, { size: 40, weight: 400, color: COLOR.muted });
      return;
    }
    const peak = Math.max(1, ...shown.map((s) => s.value));
    shown.forEach((s, i) => {
      const y = 430 + i * 132;
      text(ctx, s.label, PAD, y, { size: 42, weight: 600, max: W - 2 * PAD - 260 });
      text(ctx, s.detail, W - PAD, y, { size: 32, weight: 400, color: COLOR.muted, align: "right" });
      ctx.fillStyle = COLOR.panel;
      round(ctx, PAD, y + 26, W - 2 * PAD, 18, 9);
      ctx.fill();
      ctx.fillStyle = COLOR.accent;
      round(ctx, PAD, y + 26, Math.max(18, ((W - 2 * PAD) * s.value) / peak), 18, 9);
      ctx.fill();
    });
  };
}

function facts(title: string, items: { label: string; value: string }[]): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    heading(ctx, title);
    items.slice(0, 6).forEach((item, i) => {
      const y = 420 + i * 136;
      text(ctx, item.label, PAD, y, { size: 30, weight: 600, color: COLOR.muted, max: W - 2 * PAD });
      text(ctx, item.value, PAD, y + 58, { size: 46, weight: 700, max: W - 2 * PAD });
    });
  };
}

function closing(year: number, name: string): Painter {
  return (ctx, f) => {
    frame(ctx, f);
    text(ctx, "That's a Wrap", PAD, 620, { size: 130, weight: 700, max: W - 2 * PAD });
    text(ctx, `${year} on ${name}`, PAD, 700, { size: 48, weight: 400, color: COLOR.muted, max: W - 2 * PAD });
    text(ctx, "See you next year.", PAD, 860, { size: 56, weight: 700, color: COLOR.accent });
  };
}

function change(now: number, before: number | undefined, year: number | undefined): string | undefined {
  if (before === undefined || year === undefined || !before) return undefined;
  const diff = Math.round(((now - before) / before) * 100);
  return diff === 0 ? `Same as ${year}` : `${diff > 0 ? "+" : ""}${diff}% on ${year}`;
}

function peakOf(heatmap: number[][]): [number, number] | null {
  let best: [number, number] | null = null;
  let most = 0;
  heatmap.forEach((row, d) =>
    row.forEach((v, h) => {
      if (v > most) {
        most = v;
        best = [d, h];
      }
    }),
  );
  return best;
}

const WEEKDAY_NAMES = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];

function serverDeck(data: Wrapped, name: string): { title: string; paint: Painter }[] {
  const s = data.server;
  const prev = s.previous ?? undefined;
  const peak = peakOf(s.heatmap);
  const byHours = [...data.users].sort((a, b) => b.hours - a.hours);
  return [
    { title: "Cover", paint: cover(String(data.year), `The year on ${name}`, hours(s.hours), `${s.people === 1 ? "1 person" : `${n(s.people)} people`} · ${plural(s.plays, "play")}`) },
    {
      title: "Numbers",
      paint: numbers("The Year in Numbers", [
        { value: hours(s.hours), label: "Watched", detail: change(s.hours, prev?.hours, prev?.year) },
        { value: n(s.plays), label: "Plays", detail: change(s.plays, prev?.plays, prev?.year) },
        { value: n(s.titles), label: "Titles", detail: change(s.titles, prev?.titles, prev?.year) },
        { value: n(s.active_days), label: "Days with something on", detail: `${percent(s.active_days, s.days)}% of the year` },
      ]),
    },
    { title: "Movies", paint: titles("Most Watched Movies", s.top_movies.map((t) => ({ title: t.title, thumb: t.thumb, detail: `${plural(t.viewers, "viewer")} · ${plural(t.plays, "play")}` })), "No movies watched.") },
    { title: "Shows", paint: titles("Most Watched Shows", s.top_shows.map((t) => ({ title: t.title, thumb: t.thumb, detail: `${plural(t.viewers, "viewer")} · ${hours(t.hours)}` })), "No episodes watched.") },
    {
      title: "Months",
      paint: months(
        "Month by Month",
        s.monthly,
        [s.busiest_month ? `Busiest month: ${monthName(s.busiest_month, "long")}` : null, s.busiest_day ? `Busiest day: ${dayOf(s.busiest_day.date)}, ${hours(s.busiest_day.hours)}` : null].filter(Boolean).join(" · "),
      ),
    },
    {
      title: "When",
      paint: when("When It's On", s.heatmap, peak ? `${WEEKDAY_NAMES[peak[0]]}s around ${hourName(peak[1])}` : "Any time at all", "The busiest hour of the week"),
    },
    { title: "People", paint: bars("Who Watched the Most", byHours.map((u) => ({ label: u.user.name, value: u.hours, detail: hours(u.hours) })), "Nobody watched anything.") },
    { title: "Genres", paint: bars("Genres", s.genres.map((g) => ({ label: g.name, value: g.plays, detail: plural(g.plays, "play") })), "No genres known.") },
    { title: "Closing", paint: closing(data.year, name) },
  ];
}

function personDeck(data: Wrapped, u: WrappedUser, name: string): { title: string; paint: Painter }[] {
  const moments = [
    u.longest_binge && { label: "Longest binge", value: `${plural(u.longest_binge.episodes, "episode")} of ${u.longest_binge.show}` },
    u.streak && { label: "Longest streak", value: `${plural(u.streak.days, "day")} in a row` },
    u.latest_night && { label: "Latest night", value: u.latest_night.title },
    u.taste_twin && { label: "Taste twin", value: `${u.taste_twin.user.name}, ${u.taste_twin.percent}% alike` },
    u.decade && { label: "Favorite decade", value: `The ${u.decade.decade}s` },
    u.only_you && u.only_you.count > 0 && { label: "Only they watched", value: plural(u.only_you.count, "title") },
    u.first_play && { label: `First play of ${data.year}`, value: u.first_play.title },
  ].filter((m): m is { label: string; value: string } => Boolean(m));
  return [
    { title: "Cover", paint: cover(u.user.name, `${data.year} on ${name}`, hours(u.hours), `${plural(u.plays, "play")} · ${plural(u.active_days, "day")} watching`) },
    {
      title: "Numbers",
      paint: numbers("The Year in Numbers", [
        { value: hours(u.hours), label: "Watched", detail: u.rank ? `#${u.rank} on the server` : undefined },
        { value: n(u.plays), label: "Plays", detail: `${plural(u.movies, "movie")} · ${plural(u.episodes, "episode")}` },
        { value: n(u.titles), label: "Titles", detail: plural(u.shows, "show") },
        { value: n(u.active_days), label: "Days watching", detail: u.platform ? `Mostly on ${u.platform}` : undefined },
      ]),
    },
    { title: "Shows", paint: titles("Top Shows", u.top_shows.map((t) => ({ title: t.title, thumb: t.thumb, detail: `${plural(t.episodes, "episode")} · ${hours(t.hours)}` })), "No episodes watched.") },
    { title: "Movies", paint: titles("Top Movies", u.top_movies.map((t) => ({ title: t.title, thumb: t.thumb, detail: t.times === 1 ? "Once" : `${n(t.times)} times` })), "No movies watched.") },
    {
      title: "When",
      paint: when(
        "When They Watch",
        u.heatmap,
        u.favourite_weekday && u.peak_hour !== null ? `${u.favourite_weekday}s around ${hourName(u.peak_hour)}` : "Any time at all",
        `${percent(u.night_plays, u.plays)}% late at night · ${percent(u.morning_plays, u.plays)}% in the morning`,
      ),
    },
    { title: "Genres", paint: bars("Genres", u.top_genres.map((g) => ({ label: g.name, value: g.plays, detail: plural(g.plays, "play") })), "No genres known.") },
    ...(moments.length ? [{ title: "Moments", paint: facts("Moments", moments) }] : []),
    { title: "Closing", paint: closing(data.year, name) },
  ];
}

/** The deck as images: each slide drawn once, kept as a PNG for showing, saving and sharing. */
function useSlides(deck: { title: string; paint: Painter }[] | null, label: string, footer: string) {
  const [slides, setSlides] = useState<{ title: string; blob: Blob; url: string }[] | null>(null);
  useEffect(() => {
    if (!deck) return;
    let gone = false;
    const made: { title: string; blob: Blob; url: string }[] = [];
    setSlides(null);
    (async () => {
      await Promise.all([document.fonts.load(`700 64px ${FONT}`), document.fonts.load(`400 32px ${FONT}`), document.fonts.load(`600 32px ${FONT}`)]).catch(() => undefined);
      for (let i = 0; i < deck.length; i++) {
        const canvas = document.createElement("canvas");
        canvas.width = W;
        canvas.height = H;
        const ctx = canvas.getContext("2d");
        if (!ctx) return;
        await deck[i].paint(ctx, { label, footer, page: i + 1, pages: deck.length });
        const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/png"));
        if (gone || !blob) return;
        made.push({ title: deck[i].title, blob, url: URL.createObjectURL(blob) });
      }
      if (!gone) setSlides([...made]);
    })();
    return () => {
      gone = true;
      for (const s of made) URL.revokeObjectURL(s.url);
    };
  }, [deck, label, footer]);
  return slides;
}

// -- saving: one PNG, or every slide in a zip (stored, no compression: PNGs are compressed already) ---------------------

const CRC = Array.from({ length: 256 }, (_, n) => {
  let c = n;
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1;
  return c >>> 0;
});

function crc32(data: Uint8Array): number {
  let c = 0xffffffff;
  for (const byte of data) c = CRC[(c ^ byte) & 0xff] ^ (c >>> 8);
  return (c ^ 0xffffffff) >>> 0;
}

async function zip(files: { name: string; blob: Blob }[]): Promise<Blob> {
  const parts: BlobPart[] = [];
  const central: BlobPart[] = [];
  let offset = 0;
  for (const file of files) {
    const data = new Uint8Array(await file.blob.arrayBuffer());
    const name = new TextEncoder().encode(file.name);
    const crc = crc32(data);
    const local = new DataView(new ArrayBuffer(30));
    local.setUint32(0, 0x04034b50, true);
    local.setUint16(4, 20, true);
    local.setUint32(14, crc, true);
    local.setUint32(18, data.length, true);
    local.setUint32(22, data.length, true);
    local.setUint16(26, name.length, true);
    parts.push(local.buffer, name, data);
    const entry = new DataView(new ArrayBuffer(46));
    entry.setUint32(0, 0x02014b50, true);
    entry.setUint16(4, 20, true);
    entry.setUint16(6, 20, true);
    entry.setUint32(16, crc, true);
    entry.setUint32(20, data.length, true);
    entry.setUint32(24, data.length, true);
    entry.setUint16(28, name.length, true);
    entry.setUint32(42, offset, true);
    central.push(entry.buffer, name);
    offset += 30 + name.length + data.length;
  }
  const size = central.reduce((sum, p) => sum + (p instanceof ArrayBuffer ? p.byteLength : (p as Uint8Array).length), 0);
  const end = new DataView(new ArrayBuffer(22));
  end.setUint32(0, 0x06054b50, true);
  end.setUint16(8, files.length, true);
  end.setUint16(10, files.length, true);
  end.setUint32(12, size, true);
  end.setUint32(16, offset, true);
  return new Blob([...parts, ...central, end.buffer], { type: "application/zip" });
}

function save(blob: Blob, name: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

const slug = (value: string) => value.toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "") || "wrapped";

// -- the deck ------------------------------------------------------------------------------------------------------------

/** Viewers > Overview's Wrapped: the year picked (the latest with plays by default), for the server or one person. */
export function WrappedDeck() {
  const [year, setYear] = useState<string | null>(null);
  const [who, setWho] = useState("server");
  const [at, setAt] = useState(0);
  const [zipping, setZipping] = useState(false);
  const brand = useBranding();
  const name = brand?.name || "Mastarr";
  const { data, isLoading, error } = useQuery({
    queryKey: ["serverstats", "wrapped", year],
    queryFn: () => api<Wrapped>(`/serverstats/wrapped${year ? `?year=${year}` : ""}`),
    placeholderData: keepPreviousData,
  });
  const years = [...new Set([...(data?.years ?? []), ...(data ? [data.year] : [])])].sort((a, b) => b - a);
  const watchers = useMemo(() => [...(data?.users ?? [])].filter((u) => u.plays > 0).sort((a, b) => b.hours - a.hours), [data]);
  const person = watchers.find((u) => String(u.user.id) === who) ?? null;
  const deck = useMemo(() => (!data || data.server.plays === 0 ? null : person ? personDeck(data, person, name) : serverDeck(data, name)), [data, person, name]);
  const slides = useSlides(deck, `MASTARR WRAPPED · ${data?.year ?? ""}`, name);
  useEffect(() => setAt(0), [deck]);
  const base = `mastarr-wrapped-${data?.year ?? ""}-${person ? slug(person.user.name) : "server"}`;
  const files = (slides ?? []).map((s, i) => new File([s.blob], `${base}-${String(i + 1).padStart(2, "0")}.png`, { type: "image/png" }));
  const canShare = files.length > 0 && typeof navigator.canShare === "function" && navigator.canShare({ files });
  const current = slides?.[at];

  if (isLoading) return <Skeleton className="mx-auto aspect-[4/5] w-full max-w-md rounded-xl" />;
  if (error || !data) return <EmptyState icon={Gift} title="Couldn't Load the Year" description={errorMessage(error)} />;
  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-center gap-2">
        {years.length > 1 && <Select aria-label="Year" value={String(data.year)} onValueChange={setYear} options={years.map((y) => ({ value: String(y), label: String(y) }))} className="h-9" />}
        <Select
          aria-label="Whose year"
          value={person ? who : "server"}
          onValueChange={setWho}
          options={[{ value: "server", label: "The whole server" }, ...watchers.map((u) => ({ value: String(u.user.id), label: u.user.name }))]}
          className="h-9"
        />
        <div className="ml-auto flex gap-2">
          {canShare && (
            <Button variant="secondary" onClick={() => void navigator.share({ files, title: `Mastarr Wrapped ${data.year}` }).catch(() => undefined)}>
              <Share2 /> Share
            </Button>
          )}
          <Button
            variant="secondary"
            disabled={!slides || zipping}
            onClick={async () => {
              setZipping(true);
              try {
                save(await zip(files.map((f) => ({ name: f.name, blob: f }))), `${base}.zip`);
              } finally {
                setZipping(false);
              }
            }}
          >
            {zipping ? <Loader2 className="animate-spin" /> : <Download />} Download all
          </Button>
        </div>
      </div>
      {data.server.plays === 0 ? (
        <EmptyState icon={Gift} title={`Nothing Watched in ${data.year}`} />
      ) : !slides || !current ? (
        <div className="mx-auto flex aspect-[4/5] w-full max-w-md items-center justify-center rounded-xl bg-muted">
          <Loader2 className="size-6 animate-spin text-muted-foreground" />
        </div>
      ) : (
        <>
          <div className="flex items-center justify-center gap-4">
            <Button variant="ghost" size="icon" aria-label="Previous slide" disabled={at === 0} onClick={() => setAt(at - 1)}>
              <ChevronLeft />
            </Button>
            <figure className="flex w-full max-w-md flex-col items-center gap-3">
              <img src={current.url} alt={`${current.title}, slide ${at + 1} of ${slides.length}`} className="aspect-[4/5] w-full rounded-xl" />
              <Button variant="ghost" size="sm" onClick={() => save(current.blob, files[at].name)}>
                <Download /> Download this slide
              </Button>
            </figure>
            <Button variant="ghost" size="icon" aria-label="Next slide" disabled={at === slides.length - 1} onClick={() => setAt(at + 1)}>
              <ChevronRight />
            </Button>
          </div>
          <div className="flex justify-center gap-2 overflow-x-auto pb-2">
            {slides.map((s, i) => (
              <button
                key={s.url}
                type="button"
                aria-label={`Slide ${i + 1}: ${s.title}`}
                aria-current={i === at}
                onClick={() => setAt(i)}
                className={cn("w-16 shrink-0 overflow-hidden rounded-md ring-2 transition-[box-shadow,opacity]", i === at ? "ring-primary" : "opacity-60 ring-transparent hover:opacity-100")}
              >
                <img src={s.url} alt="" className="aspect-[4/5] w-full" />
              </button>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
