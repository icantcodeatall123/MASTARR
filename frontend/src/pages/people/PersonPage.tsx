import { useMutation, useQueryClient } from "@tanstack/react-query";
import { BellPlus, BellRing, Building2, ExternalLink, Eye, EyeClosed, Loader2, SearchX, UserRound } from "lucide-react";
import { useMemo, useState } from "react";
import { useParams } from "react-router";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { useAddSelected } from "@/components/titles/AddSelected";
import { CARD_WIDTH, TitleCard } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { Skeleton, Switch } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { tmdbImage } from "@/lib/images";
import { DEPARTMENT_LABELS, type PersonKind, usePersonPage } from "@/lib/people";
import { studioTint } from "@/lib/studios";
import type { DiscoverCard, PersonPageData } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";
import { MonitorPersonDialog } from "./MonitorPersonDialog";

/** A person's filmography or a studio's films (mastarr.people): who they are, then their titles as cards, newest first,
 * with their part in each. Follow them to hear when they have something new out; monitor them to have it added. */

/** Follow (be told what's new) or unfollow (gone from Following, monitoring and all). */
function FollowButton({ page }: { page: PersonPageData }) {
  const qc = useQueryClient();
  const following = page.monitor !== null;
  const toggle = useMutation({
    mutationFn: () =>
      following
        ? api(`/people/${page.kind}/${page.tmdb_id}`, { method: "DELETE" })
        : api(`/people/${page.kind}/${page.tmdb_id}`, {
            method: "PUT",
            body: {
              name: page.name,
              image_path: page.image_path,
              monitored: false,
              // what counts as theirs: what they're known for (a studio's productions)
              departments: page.kind === "company" ? ["Production"] : [page.known_for && page.departments.includes(page.known_for) ? page.known_for : (page.departments[0] ?? "Acting")],
              movies: true,
              series: true,
              add_now: false,
            },
          }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["people"] });
      toast.success(following ? `Stopped following ${page.name}` : `Following ${page.name}`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Button variant={following ? "secondary" : "outline"} onClick={() => toggle.mutate()} disabled={toggle.isPending}>
      {toggle.isPending ? <Loader2 className="animate-spin" /> : following ? <BellRing /> : <BellPlus />} {following ? "Following" : "Follow"}
    </Button>
  );
}

function day(value: string | null | undefined): string | null {
  return value ? new Date(`${value}T12:00:00`).toLocaleDateString(undefined, { dateStyle: "long" }) : null;
}

function age(birthday: string, until?: string | null): number {
  const born = new Date(`${birthday}T12:00:00`);
  const end = until ? new Date(`${until}T12:00:00`) : new Date();
  let years = end.getFullYear() - born.getFullYear();
  if (end.getMonth() < born.getMonth() || (end.getMonth() === born.getMonth() && end.getDate() < born.getDate())) years--;
  return years;
}

function lifeLine(page: PersonPageData): string | null {
  if (!page.birthday) return null;
  const born = `Born ${day(page.birthday)}${page.place_of_birth ? ` in ${page.place_of_birth}` : ""}`;
  return page.deathday ? `${born} · died ${day(page.deathday)} (aged ${age(page.birthday, page.deathday)})` : `${born} (age ${age(page.birthday)})`;
}

/** Their part in a title, under its card: "as Ellen Ripley", "Director", "Producer · as Ripley". */
function Part({ card }: { card: DiscoverCard }) {
  const episodes = card.episodes && card.media_type === "tv" ? ` (${card.episodes} ep${card.episodes === 1 ? "" : "s"})` : "";
  const text = [...(card.jobs ?? []), ...(card.characters ?? []).map((c) => `as ${c}`)].join(" · ") + episodes;
  if (!text) return null;
  return (
    <p className="mt-0.5 truncate text-xs text-muted-foreground" title={text}>
      {text}
    </p>
  );
}

type Show = "all" | "missing" | "library";

export function PersonPage({ kind }: { kind: PersonKind }) {
  const params = useParams();
  const id = Number(params.id);
  const user = useCurrentUser();
  const { data: page, isLoading, error } = usePersonPage(kind, id);
  const [department, setDepartment] = useState<string>("all");
  const [media, setMedia] = useState<"all" | "movie" | "tv">("all");
  const [show, setShow] = useState<Show>("all");
  const [appearances, setAppearances] = useState(false);
  const [bioOpen, setBioOpen] = useState(false);
  const [monitoring, setMonitoring] = useState(false);

  const counts = useMemo(() => {
    const out: Record<string, number> = {};
    for (const c of page?.credits ?? []) for (const d of c.departments ?? []) out[d] = (out[d] ?? 0) + 1;
    return out;
  }, [page]);
  const shown = useMemo(
    () =>
      (page?.credits ?? []).filter(
        (c) =>
          (department === "all" || (c.departments ?? []).includes(department)) &&
          (media === "all" || c.media_type === media) &&
          (show === "all" || (show === "library" ? c.library_id != null : c.library_id == null)) &&
          (appearances || !c.appearance || (c.departments ?? []).some((d) => d !== "Acting")),
      )
        // a studio's titles best rated first (IMDb's, else TMDB's); a person's in their own order
        .sort((a, b) => (kind === "company" ? (b.imdb_rating ?? b.tmdb_rating ?? 0) - (a.imdb_rating ?? a.tmdb_rating ?? 0) : 0)),
    [page, department, media, show, appearances, kind],
  );
  // admins pick titles and add them together, each with its own settings or all with the same
  const picking = useAddSelected(shown);

  if (isLoading) {
    return (
      <div className="flex gap-6">
        <Skeleton className="aspect-[2/3] w-44 rounded-xl" />
        <div className="flex flex-1 flex-col gap-3">
          <Skeleton className="h-9 w-1/3" />
          <Skeleton className="h-4 w-1/2" />
          <Skeleton className="h-24 w-full max-w-3xl" />
        </div>
      </div>
    );
  }
  if (error || !page) return <EmptyState icon={kind === "person" ? UserRound : Building2} title={kind === "person" ? "Person Not Found" : "Studio Not Found"} description={error ? errorMessage(error) : undefined} />;

  const backdrop = page.credits.find((c) => c.backdrop_path && !c.appearance)?.backdrop_path;
  const inLibrary = page.credits.filter((c) => c.library_id != null).length;
  const hasMovies = page.credits.some((c) => c.media_type === "movie");
  const hasSeries = page.credits.some((c) => c.media_type === "tv");
  const monitor = page.monitor;
  const portrait = tmdbImage(page.image_path, kind === "person" ? "w342" : "w300");
  const tint = studioTint(page.studio);
  const links: [string, string][] = [];
  if (page.imdb_id) links.push(["IMDb", `https://www.imdb.com/name/${page.imdb_id}/`]);
  links.push(["TMDB", `https://www.themoviedb.org/${kind}/${page.tmdb_id}`]);
  if (page.homepage) links.push(["Website", page.homepage]);

  return (
    <>
      <div
        className={cn(tint?.ink === "light" ? "light" : "dark", "relative -mx-4 -mt-7 mb-8 overflow-hidden bg-tile text-foreground sm:-mx-6 lg:-mx-8")}
        style={tint ? { background: tint.background } : undefined}
      >
        {backdrop && (!tint || tint.backdrop > 0) && (
          <img src={tmdbImage(backdrop, "w1280")} alt="" aria-hidden className="absolute inset-0 size-full object-cover mix-blend-luminosity" style={{ opacity: tint ? tint.backdrop : 0.18 }} />
        )}
        <div className="relative flex flex-col gap-8 px-4 py-10 sm:flex-row sm:px-6 lg:px-8 xl:py-12">
          {kind === "person" ? (
            <div className="aspect-[2/3] w-32 shrink-0 self-start overflow-hidden rounded-xl bg-muted shadow-product sm:w-44">
              {portrait ? <img src={portrait} alt={page.name} className="size-full object-cover" /> : <UserRound className="m-auto mt-[40%] size-12 text-muted-foreground" />}
            </div>
          ) : (
            <div className="light flex h-32 w-56 shrink-0 items-center justify-center self-start rounded-xl bg-white p-5 shadow-product">
              {portrait ? <img src={portrait} alt={page.name} className="max-h-full max-w-full object-contain" /> : <Building2 className="size-12 text-muted-foreground" />}
            </div>
          )}
          <div className="flex min-w-0 flex-1 flex-col gap-3">
            <div>
              <h1 className="text-4xl font-medium tracking-[-0.03em] xl:text-5xl">{page.name}</h1>
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
                {[
                  page.known_for ? (DEPARTMENT_LABELS[page.known_for] ?? page.known_for) : null,
                  lifeLine(page),
                  page.headquarters,
                  page.parent ? `Part of ${page.parent.name}` : null,
                  kind === "person" && page.studio ? `Mostly ${page.studio}` : null,
                  `${page.credits.length} title${page.credits.length === 1 ? "" : "s"}${inLibrary ? `, ${inLibrary} in your library` : ""}`,
                ]
                  .filter(Boolean)
                  .map((f, i) => (
                    <span key={i} className="after:ml-2 after:content-['·'] last:after:hidden">
                      {f}
                    </span>
                  ))}
              </div>
            </div>
            {page.biography && (
              <div className="max-w-3xl">
                <p className={cn("text-sm leading-relaxed whitespace-pre-line text-foreground/90", !bioOpen && "line-clamp-4")}>{page.biography}</p>
                {page.biography.length > 420 && (
                  <button type="button" onClick={() => setBioOpen((o) => !o)} className="mt-1 text-sm font-medium text-primary hover:underline">
                    {bioOpen ? "Less" : "More"}
                  </button>
                )}
              </div>
            )}
            <div className="flex flex-wrap items-center gap-2">
              {user.is_admin && <FollowButton page={page} />}
              {user.is_admin && (
                <Button variant={monitor?.monitored ? "secondary" : "default"} onClick={() => setMonitoring(true)}>
                  {monitor?.monitored ? <Eye /> : <EyeClosed />} {monitor?.monitored ? "Monitored" : "Monitor"}
                </Button>
              )}
              {links.map(([label, href]) => (
                <Button key={label} variant="outline" asChild>
                  <a href={href} target="_blank" rel="noreferrer">
                    {label} <ExternalLink className="opacity-60" />
                  </a>
                </Button>
              ))}
            </div>
            {monitor?.monitored && (
              <p className="text-xs text-muted-foreground">
                Adding their {monitor.departments.map((d) => (DEPARTMENT_LABELS[d] ?? d).toLowerCase()).join(", ")} {monitor.movies && monitor.series ? "movies and series" : monitor.series ? "series" : "movies"} as they come out
                {monitor.added_count ? ` · ${monitor.added_count} added so far` : ""}
                {monitor.last_sync ? ` · checked ${relativeTime(monitor.last_sync)}` : ""}
              </p>
            )}
          </div>
        </div>
      </div>

      <div className="mb-5 flex flex-wrap items-center gap-2">
        {kind === "person" && (
          <Tabs value={department} onValueChange={setDepartment}>
            <TabsList aria-label="Credits">
              {["all", ...page.departments].map((d) => (
                <TabsTrigger key={d} value={d}>
                  {d === "all" ? "Everything" : (DEPARTMENT_LABELS[d] ?? d)}
                  <span className="text-muted-foreground tabular-nums">{d === "all" ? page.credits.length : counts[d]}</span>
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        )}
        <div className="ml-auto flex flex-wrap items-center gap-2">
          {picking.button}
          {hasMovies && hasSeries && (
            <Select
              aria-label="Movies or series"
              value={media}
              onValueChange={(v) => setMedia(v as typeof media)}
              options={[
                { value: "all", label: "Movies and series" },
                { value: "movie", label: "Movies" },
                { value: "tv", label: "Series" },
              ]}
              className="h-8"
            />
          )}
          <Select
            aria-label="Show"
            value={show}
            onValueChange={(v) => setShow(v as Show)}
            options={[
              { value: "all", label: "All titles" },
              { value: "missing", label: "Not in your library" },
              { value: "library", label: "In your library" },
            ]}
            className="h-8"
          />
          {kind === "person" && (
            <label className="flex items-center gap-2 text-sm text-muted-foreground">
              <Switch checked={appearances} onCheckedChange={setAppearances} /> Cameos and guest parts
            </label>
          )}
        </div>
      </div>

      {shown.length === 0 ? (
        <EmptyState icon={SearchX} title="Nothing Here" />
      ) : (
        <div className="grid justify-between gap-x-4 gap-y-6" style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
          {shown.map((c) => (
            <TitleCard key={`${c.media_type}-${c.tmdb_id}`} title={c} extra={<Part card={c} />} select={picking.select(c)} />
          ))}
        </div>
      )}
      {picking.bar}
      {user.is_admin && <MonitorPersonDialog page={page} open={monitoring} onOpenChange={setMonitoring} />}
    </>
  );
}

export function CompanyPage() {
  return <PersonPage kind="company" />;
}

export function PersonOnlyPage() {
  return <PersonPage kind="person" />;
}
