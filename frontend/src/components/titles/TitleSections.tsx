import { useQuery } from "@tanstack/react-query";
import { Banknote, Building2, Camera, Clapperboard, Disc3, Film, Globe, Languages, Layers, Lightbulb, ListVideo, type LucideIcon, MonitorPlay, Music, PenLine, Popcorn, Scissors, Search, Ticket, Tv, Type } from "lucide-react";
import { Fragment, isValidElement, type ReactNode, useState } from "react";
import { Link } from "react-router";
import { TRAY_HEIGHT } from "@/components/library/PosterBits";
import { TitleCard } from "@/components/titles/TitleCard";
import { GetButton } from "@/components/titles/GetButton";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { tmdbImage } from "@/lib/images";
import { hasPermission, Permission } from "@/lib/permissions";
import { getsDirectly, REQUEST_STATUS, SOURCE_LABEL } from "@/lib/requests";
import { type PersonKind, personPath } from "@/lib/people";
import type { DiscoverCard, MediaType, PersonRef, TitleDetails, TitlePageData } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { RequestDialog } from "@/pages/discover/RequestDialog";

/** The parts of a title page that library pages show too: its TMDB details, credits, requests and Find similar. */

/** A title's TMDB details, availability and requests (`GET /discover/title`). */
export function useTitlePage(mediaType: MediaType, tmdbId: number, enabled = true) {
  return useQuery({
    queryKey: ["title", mediaType, tmdbId],
    queryFn: () => api<TitlePageData>(`/discover/title/${mediaType}/${tmdbId}`),
    enabled: enabled && tmdbId > 0,
  });
}

/** A calendar date (no time zone shift: TMDB dates are plain days). */
export function day(value: string | null | undefined): string | null {
  return value ? new Date(`${value}T12:00:00`).toLocaleDateString(undefined, { dateStyle: "medium" }) : null;
}

/** A movie's trailer on YouTube, among a header's actions (IMDb, TMDB and TheTVDB are its rating pills). Series show
 * none. */
export function TrailerButton({ youtubeId }: { youtubeId: string | null | undefined }) {
  if (!youtubeId) return null;
  return (
    <Button variant="outline" asChild>
      <a href={`https://www.youtube.com/watch?v=${youtubeId}`} target="_blank" rel="noreferrer">
        <Clapperboard /> Trailer
      </a>
    </Button>
  );
}

/** People or studios, each a link to their page when TMDB gave its id. */
function Linked({ people, names, kind }: { people?: PersonRef[]; names?: string[]; kind: PersonKind }) {
  if (people?.length) {
    return (
      <>
        {people.map((p, i) => (
          <Fragment key={p.id}>
            {i > 0 && ", "}
            <Link to={personPath(kind, p.id)} className="hover:text-primary hover:underline">
              {p.name}
            </Link>
          </Fragment>
        ))}
      </>
    );
  }
  return names?.length ? <>{names.join(", ")}</> : null;
}

/** One fact: a small label (with its icon) over the value, and a note under it. */
function Fact({ icon: Icon, label, children, note }: { icon: LucideIcon; label: string; children: ReactNode; note?: ReactNode }) {
  if (!children) return null;
  return (
    <div className="min-w-0">
      <dt className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Icon className="size-3 shrink-0" />
        {label}
      </dt>
      <dd className="mt-0.5 text-[13px] leading-snug font-medium">{children}</dd>
      {note && <dd className="text-xs text-muted-foreground">{note}</dd>}
    </div>
  );
}

/** A language or country code as this browser names it ("French", "Japan"). */
function displayName(code: string, type: "language" | "region"): string {
  try {
    return new Intl.DisplayNames(undefined, { type }).of(type === "region" ? code.toUpperCase() : code) ?? code;
  } catch {
    return code;
  }
}

const MONEY = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", notation: "compact", maximumFractionDigits: 1 });

function today(): string {
  const now = new Date();
  return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
}

/** A date: what it is and the day (and where, for a premiere). */
function DateFact({ label, value, note }: { label: string; value: string; note?: string | null }) {
  return (
    <div className="min-w-0">
      <dt className="truncate text-xs text-muted-foreground">{label}</dt>
      <dd className="mt-0.5 truncate text-[13px] font-medium tabular-nums">{day(value)}</dd>
      {note && <dd className="truncate text-xs text-muted-foreground">{note}</dd>}
    </div>
  );
}

/** The dates worth showing: a movie's premiere (its festival, else its first day in theaters), and its digital and disc
 * days while it isn't out to download yet; a series' premiere. */
function releaseDates(title: TitleDetails): [string, string, string | null][] {
  if (title.media_type !== "movie") return title.first_aired ? [["Premiered", title.first_aired, null]] : [];
  const out: [string, string, string | null][] = [];
  const premiere = title.premiere;
  if (premiere) out.push(["Premiere", premiere.date, premiere.note ?? (premiere.country ? displayName(premiere.country, "region") : null)]);
  else if (title.in_cinemas) out.push(["Premiere", title.in_cinemas, null]);
  const home = [title.digital_release, title.physical_release].some((d) => d && d <= today());
  if (!home && title.digital_release) out.push(["Digital", title.digital_release, null]);
  if (!home && title.physical_release) out.push(["Physical", title.physical_release, null]);
  return out;
}

/** Where a movie can be seen: in theaters, streaming, on disc, each lit once it's out that way. */
function ReleaseStatus({ title }: { title: TitleDetails }) {
  if (title.media_type !== "movie") return null;
  const now = today();
  const ways: [LucideIcon, string, string | null | undefined][] = [
    [Popcorn, "Theaters", title.in_cinemas],
    [MonitorPlay, "Streaming", title.digital_release],
    [Disc3, "Disc", title.physical_release],
  ];
  return (
    <div className="flex items-start gap-3">
      {ways.map(([Icon, label, date]) => {
        const out = Boolean(date && date <= now);
        return (
          <Tooltip key={label} content={date ? day(date) : "No date"}>
            <div className="flex w-14 cursor-default flex-col items-center gap-1">
              <span className={cn("flex size-8 items-center justify-center rounded-full", out ? "bg-primary/15 text-primary" : "bg-foreground/5 text-muted-foreground/45")}>
                <Icon className="size-4" />
              </span>
              <span className={cn("text-[11px]", out ? "font-medium text-foreground" : "text-muted-foreground/60")}>{label}</span>
            </div>
          </Tooltip>
        );
      })}
    </div>
  );
}

/** Who made it: director or creators, writers, cinematographer, composer, editor. */
function credits(title: TitleDetails): ReactNode[] {
  const people = (key: string, icon: LucideIcon, one: string, many: string, list: PersonRef[] | undefined) =>
    list?.length ? (
      <Fact key={key} icon={icon} label={list.length > 1 ? many : one}>
        <Linked people={list} kind="person" />
      </Fact>
    ) : null;
  return [
    <Fact key="director" icon={Clapperboard} label={title.directors.length > 1 ? "Directors" : "Director"}>
      {title.directors.length > 0 && <Linked people={title.director_people} names={title.directors} kind="person" />}
    </Fact>,
    <Fact key="creators" icon={Lightbulb} label="Created by">
      {title.creators.length > 0 && <Linked people={title.creator_people} names={title.creators} kind="person" />}
    </Fact>,
    title.media_type === "movie" ? people("writers", PenLine, "Writer", "Writers", title.writer_people) : null,
    people("cinematography", Camera, "Cinematography", "Cinematography", title.cinematographer_people),
    people("music", Music, "Music", "Music", title.composer_people),
    people("editing", Scissors, "Editing", "Editing", title.editor_people),
  ];
}

/** Where it's from and what it is: country, language, original title, studio or network, collection, and a movie's
 * money or a series' episodes. */
function origins(title: TitleDetails): ReactNode[] {
  const others = (title.spoken_languages ?? []).filter((l) => l !== title.original_language).map((l) => displayName(l, "language"));
  const differs = title.original_title && title.original_title.toLocaleLowerCase() !== title.title.toLocaleLowerCase();
  const multiple = title.budget && title.revenue ? title.revenue / title.budget : null;
  return [
    <Fact key="country" icon={Globe} label={(title.countries?.length ?? 0) > 1 ? "Countries" : "Country"}>
      {title.countries?.length ? title.countries.slice(0, 3).map((c) => displayName(c, "region")).join(", ") : null}
    </Fact>,
    <Fact key="language" icon={Languages} label="Language" note={others.length ? `Also ${others.slice(0, 3).join(", ")}` : null}>
      {title.original_language ? displayName(title.original_language, "language") : null}
    </Fact>,
    <Fact key="original" icon={Type} label="Original title">
      {differs ? title.original_title : null}
    </Fact>,
    <Fact key="studio" icon={Building2} label="Studio">
      {title.companies?.length ? <Linked people={title.companies.slice(0, 2)} kind="company" /> : title.studio}
    </Fact>,
    <Fact key="network" icon={Tv} label="Network">
      {title.networks?.length ? (
        <Link to={`/discover/network/${title.networks[0].id}?name=${encodeURIComponent(title.networks[0].name)}`} className="hover:text-primary hover:underline">
          {title.networks[0].name}
        </Link>
      ) : (
        title.network
      )}
    </Fact>,
    <Fact key="collection" icon={Layers} label="Collection">
      {title.collection?.title}
    </Fact>,
    <Fact key="budget" icon={Banknote} label="Budget">
      {title.budget ? MONEY.format(title.budget) : null}
    </Fact>,
    <Fact key="revenue" icon={Ticket} label="Box office" note={multiple ? `${multiple >= 10 ? Math.round(multiple) : multiple.toFixed(1)}× its budget` : null}>
      {title.revenue ? MONEY.format(title.revenue) : null}
    </Fact>,
    <Fact key="episodes" icon={ListVideo} label="Episodes" note={title.episode_runtime ? `${title.episode_runtime} min each` : null}>
      {title.episode_count ? title.episode_count.toLocaleString() : null}
    </Fact>,
    <Fact key="kind" icon={Film} label="Format">
      {title.series_kind}
    </Fact>,
  ];
}

/** A few telling keywords, as quiet pills. */
function Highlights({ title }: { title: TitleDetails }) {
  if (!title.highlights?.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {title.highlights.map((h) => (
        <span key={h} className="rounded-sm bg-primary/10 px-2 py-0.5 text-xs font-medium text-primary">
          {h}
        </span>
      ))}
    </div>
  );
}

/** At this window width and up the facts sit in the title's header, beside its overview; below it, under the header. */
export const FACTS_BESIDE = "2xl";

/** Who made it, where it's from and how it came out. Two placements, one look: `side`, a glass panel in the header's
 * right-hand column (wide windows: render it with `hidden 2xl:flex`), two facts to a line; `below`, a card across the
 * page under the header (`2xl:hidden`), as many to a line as fit. */
export function TitleFacts({ title, placement = "below", className }: { title: TitleDetails; placement?: "side" | "below"; className?: string }) {
  const side = placement === "side";
  // the groups with anything in them (a fact with no value draws nothing), a line between each
  const shown = (nodes: ReactNode[]) => nodes.filter((n) => isValidElement<{ children?: ReactNode }>(n) && Boolean(n.props.children));
  const dates = releaseDates(title).map(([label, value, note]) => <DateFact key={label} label={label} value={value} note={note} />);
  const grid = side ? "grid grid-cols-2 gap-x-4 gap-y-3" : "grid grid-cols-[repeat(auto-fill,minmax(min(100%,200px),1fr))] gap-x-6 gap-y-3";
  const line = side ? "border-t border-white/10 pt-4" : "border-t pt-4";
  const groups = [shown(credits(title)), shown(origins(title))].filter((g) => g.length > 0);
  const release = title.media_type === "movie" || dates.length > 0;
  const body = (
    <>
      {groups.map((group, i) => (
        <dl key={i} className={cn(grid, i > 0 && line)}>
          {group}
        </dl>
      ))}
      {release && (
        <div className={cn("flex flex-wrap items-center gap-x-6 gap-y-3", groups.length > 0 && line)}>
          <ReleaseStatus title={title} />
          {dates.length > 0 && <dl className="flex flex-wrap gap-x-6 gap-y-3">{dates}</dl>}
        </div>
      )}
      <Highlights title={title} />
    </>
  );
  if (side) {
    return <aside className={cn("w-[420px] shrink-0 flex-col gap-4 self-start rounded-2xl border border-white/10 bg-white/[0.06] p-5 backdrop-blur-md", className)}>{body}</aside>;
  }
  return <Card className={cn("flex flex-col gap-4 p-5", className)}>{body}</Card>;
}

/** How many of the cast a page shows at first: one line of them, sized to the window like Similar. */
export const CAST = 10;

export function CastRow({ title }: { title: TitleDetails }) {
  const [all, setAll] = useState(false);
  if (title.cast.length === 0) return null;
  const shown = all ? title.cast : title.cast.slice(0, CAST);
  return (
    <section>
      <div className="mb-3 flex items-center gap-2">
        <h2 className="text-lg font-medium">Cast</h2>
        {title.cast.length > CAST && (
          <Button variant="ghost" size="sm" className="ml-auto" onClick={() => setAll(!all)}>
            {all ? "Show fewer" : `Show all ${title.cast.length}`}
          </Button>
        )}
      </div>
      <div className="grid gap-x-2 gap-y-5 xl:gap-x-3" style={{ gridTemplateColumns: `repeat(${CAST}, minmax(0, 1fr))` }}>
        {shown.map((c) => {
          const body = (
            <>
              <div className="aspect-square w-full max-w-32 overflow-hidden rounded-full bg-muted ring-1 ring-border transition-shadow group-hover:ring-2 group-hover:ring-primary/70">
                {c.profile_path && <img src={tmdbImage(c.profile_path, "w185")} alt="" loading="lazy" className="size-full object-cover" />}
              </div>
              <span className="line-clamp-2 text-xs leading-tight font-medium group-hover:text-primary">{c.name}</span>
              {c.character && <span className="line-clamp-2 text-[11px] leading-tight text-muted-foreground">{c.character}</span>}
            </>
          );
          const className = "group flex min-w-0 flex-col items-center gap-1.5 text-center";
          return c.id ? (
            <Link key={`${c.id}-${c.character}`} to={personPath("person", c.id)} className={className} title={c.name}>
              {body}
            </Link>
          ) : (
            <div key={`${c.name}-${c.character}`} className={className}>
              {body}
            </div>
          );
        })}
      </div>
    </section>
  );
}

export function Requests({ title, className }: { title: TitlePageData; className?: string }) {
  const records = title.media_info.requests;
  if (records.length === 0) return null;
  return (
    <section className={cn("flex flex-col gap-2.5", className)}>
      <h2 className="text-lg font-medium">Requests</h2>
      <Card className="divide-y overflow-hidden">
        {records.map((r) => (
          <div key={r.id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3 text-sm">
            {r.requested_by?.avatar ? <img src={r.requested_by.avatar} alt="" className="size-7 rounded-full" /> : <span className="size-7 rounded-full bg-muted" />}
            <span className="font-medium">{r.requested_by?.name}</span>
            {r.seasons.length > 0 && <span className="text-muted-foreground">Season{r.seasons.length > 1 ? "s" : ""} {r.seasons.map((s) => s.season_number).join(", ")}</span>}
            <Badge variant="secondary" className="px-1.5 py-0 text-[10px]">
              {SOURCE_LABEL[r.source]}
            </Badge>
            <span className="text-xs text-muted-foreground">{relativeTime(r.created_at)}</span>
            <Badge variant={REQUEST_STATUS[r.display_status].badge} className="ml-auto">
              {REQUEST_STATUS[r.display_status].label}
            </Badge>
          </div>
        ))}
      </Card>
    </section>
  );
}

/** Similar titles (backend metadata.similar), in the row's order: asked for only once the button is pressed, and not
 * kept after the page closes. */
export function useSimilar(mediaType: MediaType, tmdbId: number, enabled: boolean) {
  return useQuery({
    queryKey: ["similar", mediaType, tmdbId],
    queryFn: () => api<DiscoverCard[]>(`/discover/similar/${mediaType}/${tmdbId}`),
    enabled: enabled && tmdbId > 0,
    staleTime: Infinity,
    gcTime: 0,
  });
}

/** The Find similar button: the title it was pressed for (the page may move on to another title). */
export function useFindSimilar(tmdbId: number): [boolean, () => void] {
  const [askedFor, setAskedFor] = useState<number | null>(null);
  return [askedFor === tmdbId, () => setAskedFor(tmdbId)];
}

export function FindSimilarButton({ onClick, className }: { onClick: () => void; className?: string }) {
  return (
    <Button variant="outline" className={className} onClick={onClick}>
      <Search />
      Find similar
    </Button>
  );
}

/** How many Similar titles a page shows: one line of them, the posters sized to fit it. */
export const SIMILAR = 10;

/** Similar: a Find similar button, then titles you don't have, very similar ones first, each one nobody asked for with
 * a button to get (or request) it. Ten, on one line whose posters grow and shrink with the window. */
export function SimilarRow({ mediaType, tmdbId, className }: { mediaType: MediaType; tmdbId: number; className?: string }) {
  const user = useCurrentUser();
  const [asked, ask] = useFindSimilar(tmdbId);
  const { data, isLoading, error } = useSimilar(mediaType, tmdbId, asked);
  const [getting, setGetting] = useState<DiscoverCard | null>(null);
  const title = useTitlePage(getting?.media_type ?? mediaType, getting?.tmdb_id ?? 0, getting !== null);
  if (!asked) {
    return (
      <section className={cn("mb-8", className)}>
        <FindSimilarButton onClick={ask} />
      </section>
    );
  }
  const canGet = (c: DiscoverCard) =>
    !c.library_id && !c.availability && hasPermission(c.media_type === "movie" ? Permission.REQUEST_MOVIE : Permission.REQUEST_TV, user.permissions);
  return (
    <>
      <section className={cn("mb-8", className)}>
        <h2 className="mb-3 text-lg font-medium">Similar</h2>
        {error ? (
          <p className="text-sm text-destructive">{errorMessage(error)}</p>
        ) : !isLoading && !data?.length ? (
          <p className="text-sm text-muted-foreground">Nothing similar found</p>
        ) : (
          <div className="grid gap-2 xl:gap-3" style={{ gridTemplateColumns: `repeat(${SIMILAR}, minmax(0, 1fr))` }}>
            {isLoading
              ? Array.from({ length: SIMILAR }).map((_, i) => (
                  <div key={i} className="min-w-0">
                    <Skeleton className="aspect-[2/3] w-full rounded-b-none" />
                    <Skeleton className="w-full rounded-t-none" style={{ height: TRAY_HEIGHT }} />
                    <Skeleton className="mx-auto mt-2 h-3.5 w-3/4" />
                  </div>
                ))
              : data?.slice(0, SIMILAR).map((c) => {
                  const direct = getsDirectly(user.permissions, c.media_type);
                  const pending = getting?.tmdb_id === c.tmdb_id && title.isFetching;
                  return (
                    <div key={`${c.media_type}-${c.tmdb_id}`} className="min-w-0">
                      <TitleCard title={c} />
                      {canGet(c) && (
                        <div className="mt-2 flex justify-center">
                          <GetButton direct={direct} pending={pending} onClick={() => setGetting(c)} />
                        </div>
                      )}
                    </div>
                  );
                })}
          </div>
        )}
      </section>
      {getting && title.data && <RequestDialog title={title.data} open onOpenChange={(open) => !open && setGetting(null)} />}
    </>
  );
}
