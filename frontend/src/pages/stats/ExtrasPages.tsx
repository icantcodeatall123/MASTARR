import { useQuery } from "@tanstack/react-query";
import { Gift, Hourglass, Sparkles, Tv } from "lucide-react";
import type { ReactNode } from "react";
import { Link, Navigate } from "react-router";
import { EmptyState } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { MediaLink, type MediaLinkTarget, titlePath } from "@/components/titles/TitleCard";
import { Tooltip } from "@/components/ui/menus";
import { Card, Skeleton, UserAvatar } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { cn, relativeTime } from "@/lib/utils";
import { PlexPoster } from "@/pages/stats/ServerStatsPages";

interface StatsPerson {
  id: number;
  name: string;
  thumb: string | null;
}

// -- Insights ---------------------------------------------------------------------------------------------------------

interface LibraryClock {
  movies: number;
  movie_minutes: number;
  episodes: number;
  episode_minutes: number;
  total_minutes: number;
  finish: string;
}

interface GaveUp {
  user: StatsPerson;
  show: string;
  episodes: number;
  last_episode: number | null;
  last_played: string;
  thumb: string | null;
  link?: MediaLinkTarget | null;
}

interface AskedForIt {
  user: { id: number; name: string; avatar: string | null };
  linked: boolean;
  requested: number;
  watched: number;
  karma: number | null;
  never: { media_type: "movie" | "tv"; tmdb_id: number; title: string; year: number; poster_path: string | null; requested_at: string; link?: MediaLinkTarget | null }[];
}

interface QualitySnob {
  media_type: string;
  title: string;
  show: string | null;
  streams: number;
  shrunk_to: string;
  players: string[];
  last_played: string;
  link?: MediaLinkTarget | null;
}

const plural = (n: number, word: string) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;

/** "4 years and 3 months", "5 months and 12 days", "3 days and 4 hours". */
function spell(minutes: number): string {
  const days = minutes / 1440;
  const years = Math.floor(days / 365);
  const months = Math.floor((days - years * 365) / 30.44);
  const rest = Math.floor(days - years * 365 - months * 30.44);
  if (years) return months ? `${plural(years, "year")} and ${plural(months, "month")}` : plural(years, "year");
  if (months) return rest ? `${plural(months, "month")} and ${plural(rest, "day")}` : plural(months, "month");
  const hours = Math.round((minutes - Math.floor(days) * 1440) / 60);
  return Math.floor(days) ? `${plural(Math.floor(days), "day")} and ${plural(hours, "hour")}` : plural(Math.max(1, Math.round(minutes / 60)), "hour");
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mb-8">
      <h2 className="mb-3 text-lg font-medium">{title}</h2>
      {children}
    </section>
  );
}

function ClockCard() {
  const { data } = useQuery({ queryKey: ["serverstats", "library-clock"], queryFn: () => api<LibraryClock>("/serverstats/library-clock") });
  if (!data) return <Skeleton className="mb-8 h-32 rounded-xl" />;
  const finish = new Date(`${data.finish}T12:00:00`).toLocaleDateString(undefined, { month: "long", year: "numeric" });
  return (
    <Card className="dark mb-8 flex items-center gap-5 bg-tile p-6 text-foreground">
      <Hourglass className="size-10 shrink-0 text-primary" />
      <div>
        <p className="text-xl font-medium">
          {data.total_minutes ? `Watching everything back to back would take ${spell(data.total_minutes)}. You'd finish in ${finish}.` : "Nothing to watch yet: the library has no files."}
        </p>
        <p className="mt-1 text-sm text-muted-foreground tabular-nums">
          {plural(data.movies, "movie")} ({plural(Math.round(data.movie_minutes / 60), "hour")}) and {plural(data.episodes, "episode")} ({plural(Math.round(data.episode_minutes / 60), "hour")}), no sleep, no snacks.
        </p>
      </div>
    </Card>
  );
}

function GaveUpList() {
  const { data, isLoading } = useQuery({ queryKey: ["serverstats", "gave-up"], queryFn: () => api<GaveUp[]>("/serverstats/gave-up") });
  return (
    <Section title="Gave Up After Episode 2">
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : !data?.length ? (
        <EmptyState icon={Tv} title="Nobody Has Given Up on Anything" description="Yet." />
      ) : (
        <Card className="divide-y">
          {data.map((g) => (
            <div key={`${g.user.id}-${g.show}`} className="flex items-center gap-3 px-5 py-2.5">
              <MediaLink link={g.link} className="shrink-0">
                <PlexPoster path={g.thumb} title={g.show} className="w-9" />
              </MediaLink>
              <div className="min-w-0 flex-1">
                <MediaLink link={g.link} className="block truncate font-medium">
                  {g.show}
                </MediaLink>
                <div className="text-xs text-muted-foreground">
                  Stopped after episode {g.last_episode ?? g.episodes} · {relativeTime(g.last_played)}
                </div>
              </div>
              <UserAvatar name={g.user.name} src={g.user.thumb} className="size-6" />
              <span className="min-w-32 shrink-0 text-sm whitespace-nowrap">{g.user.name}</span>
            </div>
          ))}
        </Card>
      )}
    </Section>
  );
}

function AskedForItList() {
  const admin = useCurrentUser().is_admin;
  const { data, isLoading } = useQuery({ queryKey: ["serverstats", "asked-for-it"], queryFn: () => api<AskedForIt[]>("/serverstats/asked-for-it") });
  return (
    <Section title="You Asked for It">
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : !data?.length ? (
        <EmptyState icon={Gift} title="No Requests on Plex Yet" />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,420px),1fr))] gap-4">
          {data.map((a) => (
            <Card key={a.user.id} className="flex flex-col gap-3 p-5">
              <div className="flex items-center gap-3">
                <UserAvatar name={a.user.name} src={a.user.avatar} className="size-9" />
                <div className="min-w-0 flex-1">
                  <div className="truncate font-medium">{a.user.name}</div>
                  <div className="text-xs text-muted-foreground tabular-nums">
                    Watched {a.watched.toLocaleString()} of {plural(a.requested, "request")}
                    {!a.linked && " · no Plex account linked, so nothing counts as watched"}
                  </div>
                </div>
                {a.karma !== null && (
                  <span className={cn("rounded-sm px-1.5 py-0.5 text-xs font-medium tabular-nums", a.karma > 0 ? "bg-success/15 text-success" : "bg-muted text-muted-foreground")}>+{a.karma} karma</span>
                )}
              </div>
              {a.never.length > 0 ? (
                <div className="flex gap-2 overflow-x-auto pb-1 scrollbar-none">
                  {a.never.map((t) => (
                    <Tooltip key={`${t.media_type}-${t.tmdb_id}`} content={`${t.title}${t.year ? ` (${t.year})` : ""} · requested ${relativeTime(t.requested_at)}`}>
                      <Link to={titlePath(t.link ?? t, admin)} className="w-14 shrink-0">
                        <Poster path={t.poster_path} title={t.title} mediaType={t.media_type} size="w154" className="w-full" />
                      </Link>
                    </Tooltip>
                  ))}
                </div>
              ) : (
                <p className="text-sm text-success">Watched everything they asked for.</p>
              )}
            </Card>
          ))}
        </div>
      )}
    </Section>
  );
}

function QualitySnobList() {
  const { data, isLoading } = useQuery({ queryKey: ["serverstats", "quality-snob"], queryFn: () => api<QualitySnob[]>("/serverstats/quality-snob") });
  return (
    <Section title="Quality Snob">
      {isLoading ? (
        <Skeleton className="h-40 rounded-xl" />
      ) : !data?.length ? (
        <EmptyState icon={Sparkles} title="Every 4K File Earns Its Keep" />
      ) : (
        <Card className="overflow-hidden">
          <table className="fit-table text-sm">
            <thead>
              <tr className="border-b text-left text-xs font-medium text-muted-foreground">
                <th className="fill px-5 py-3">Title</th>
                <th className="px-2.5 py-3 text-right">Streams</th>
                <th className="px-2.5 py-3">Shrunk to</th>
                <th className="hidden px-2.5 py-3 lg:table-cell">Players</th>
                <th className="py-3 pr-5 pl-2.5">Last played</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {data.map((q) => (
                <tr key={`${q.show}-${q.title}`}>
                  <td className="fill truncate px-5 py-2.5 font-medium">
                    <MediaLink link={q.link}>{q.show ? `${q.show} · ${q.title}` : q.title}</MediaLink>
                  </td>
                  <td className="px-2.5 py-2.5 text-right tabular-nums">{q.streams}</td>
                  <td className="px-2.5 py-2.5">{q.shrunk_to}</td>
                  <td className="hidden px-2.5 py-2.5 text-muted-foreground lg:table-cell" title={q.players.join(", ")}>
                    {/* A long list of players stops at a sensible width rather than squeezing the title away. */}
                    <span className="block max-w-80 truncate">{q.players.join(", ") || "—"}</span>
                  </td>
                  <td className="py-2.5 pr-5 pl-2.5 text-muted-foreground">{relativeTime(q.last_played)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Card>
      )}
    </Section>
  );
}

/** /stats/insights: the insights live under Wrapped now. */
export function InsightsPage() {
  return <Navigate to="/stats/overview" replace />;
}

/** The insights, all time, under Viewers > Overview: the library clock, the shows people gave up on, You asked for it and Quality
 * snob. */
export function Insights() {
  return (
    <div className="mt-12 border-t pt-8">
      <ClockCard />
      <GaveUpList />
      <AskedForItList />
      <QualitySnobList />
    </div>
  );
}

