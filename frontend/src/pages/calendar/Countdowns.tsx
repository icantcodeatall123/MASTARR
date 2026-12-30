import { useQuery } from "@tanstack/react-query";
import { Timer } from "lucide-react";
import { Link } from "react-router";
import { titlePath } from "@/components/titles/TitleCard";
import { Poster } from "@/components/titles/TitleBits";
import { api } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { useNow } from "@/lib/clock";
import type { DiscoverCard } from "@/lib/types";

/** The Calendar's countdowns: the next few episodes and movies you're waiting on (Discover's Coming Soon, still to
 * come), ticking down to the second. An episode counts down to its air time, a movie to the start of its release day. */

const SHOWN = 4;
const RELEASE: Record<string, string> = { digital: "Digital release", physical: "Out on disc", cinemas: "In theaters", released: "Released" };

export function target(card: DiscoverCard): number | null {
  const c = card.coming;
  if (!c) return null;
  if (c.kind === "episode" && c.air_time) return new Date(c.air_time).getTime();
  return new Date(`${c.date}T00:00:00`).getTime();
}

export { useNow };

export function parts(ms: number): [string, string][] {
  const s = Math.max(0, Math.floor(ms / 1000));
  const days = Math.floor(s / 86400);
  const two = (n: number) => String(n).padStart(2, "0");
  return [
    [String(days), days === 1 ? "day" : "days"],
    [two(Math.floor((s % 86400) / 3600)), "hrs"],
    [two(Math.floor((s % 3600) / 60)), "min"],
    [two(s % 60), "sec"],
  ];
}

export function what(card: DiscoverCard): string {
  const c = card.coming!;
  if (c.kind === "movie") return RELEASE[c.release ?? "released"] ?? "Released";
  return `S${String(c.season_number).padStart(2, "0")}E${String(c.episode_number).padStart(2, "0")}${c.episode_title ? ` · ${c.episode_title}` : ""}`;
}

export function Countdowns() {
  const user = useCurrentUser();
  const { data } = useQuery({ queryKey: ["discover", "coming-soon"], queryFn: () => api<DiscoverCard[]>("/discover/coming-soon"), staleTime: 10 * 60_000 });
  const now = useNow();
  const next = (data ?? [])
    .map((card) => ({ card, at: target(card) }))
    .filter((x): x is { card: DiscoverCard; at: number } => x.at !== null && x.at > now)
    .sort((x, y) => x.at - y.at)
    .slice(0, SHOWN);
  if (next.length === 0) return null;
  return (
    <section className="mb-8" aria-label="Countdowns">
      <h2 className="mb-3 flex items-center gap-1.5 text-lg font-medium">
        <Timer className="size-5 text-primary" /> Up Next
      </h2>
      <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,250px),1fr))] gap-3">
        {next.map(({ card, at }) => (
          <Link
            key={`${card.media_type}-${card.tmdb_id}`}
            to={titlePath(card, user.is_admin)}
            className="group flex items-center gap-3 rounded-xl bg-card p-3 ring-1 ring-border transition-colors hover:bg-accent"
          >
            <Poster path={card.poster_path} title={card.title} mediaType={card.media_type} size="w185" className="w-14" />
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium group-hover:text-primary">{card.title}</p>
              <p className="truncate text-xs text-muted-foreground">{what(card)}</p>
              <div className="mt-1.5 flex gap-2" role="timer" aria-label={`${card.title} in ${parts(at - now).map(([v, u]) => `${v} ${u}`).join(" ")}`}>
                {parts(at - now).map(([value, unit]) => (
                  <span key={unit} className="flex flex-col items-center">
                    <span className="text-lg leading-none font-medium tabular-nums">{value}</span>
                    <span className="text-[10px] text-muted-foreground uppercase">{unit}</span>
                  </span>
                ))}
              </div>
            </div>
          </Link>
        ))}
      </div>
    </section>
  );
}
