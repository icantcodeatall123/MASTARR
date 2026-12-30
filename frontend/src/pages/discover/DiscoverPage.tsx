import { useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Award, Cake, Compass, Loader2, RotateCcw, SearchX, Settings as SettingsIcon, Timer } from "lucide-react";
import { Fragment, type ReactNode, useEffect, useId, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { WinnerMark } from "@/components/library/PosterBits";
import { useAddSelected } from "@/components/titles/AddSelected";
import { CertificationFilter, MIN_RATING, UNRATED } from "@/components/titles/Filters";
import { CARD_WIDTH, CardSkeleton, POSTER_WIDTH, RowItem, ScrollRow, TitleCard } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger, Tooltip } from "@/components/ui/menus";
import { Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import { EXTRAS_KEY, useExtras } from "@/lib/extras";
import { genreIcon } from "@/lib/genres";
import { tmdbImage } from "@/lib/images";
import { useTheme } from "@/lib/theme";
import { hasPermission, Permission } from "@/lib/permissions";
import { useEndOfList } from "@/lib/scroll";
import type { DiscoverCard, DiscoverPage as DiscoverPageData, DiscoverRowDef, DiscoverTile, MediaType, OscarsRow, SettingsSection } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Marquee } from "./Marquee";

const FILTERS_KEY = "mastarr.discover.filters";
const OLD_DOMESTIC_KEY = "mastarr.discover.domestic"; // before every filter was remembered

interface Filters {
  released: boolean;
  domestic: boolean;
  imdb: number;
  movieCerts: string[];
  tvCerts: string[];
}

const NO_FILTERS: Filters = { released: false, domestic: false, imdb: 0, movieCerts: [], tvCerts: [] };

function readFilters(): Filters {
  try {
    const saved = JSON.parse(localStorage.getItem(FILTERS_KEY) ?? "null") as Partial<Filters> | null;
    if (saved) return { ...NO_FILTERS, ...saved };
    return { ...NO_FILTERS, domestic: localStorage.getItem(OLD_DOMESTIC_KEY) === "1" };
  } catch {
    return NO_FILTERS;
  }
}

/** The page-wide filters (spec: Discover page: rating and certification; Mastarr: available to download now and
 * domestic only). Remembered on this computer, so Discover and its "See all" pages open the way you left them (and the
 * dashboard's marquee follows them). */
export function useFilters() {
  const [filters, setFilters] = useState(readFilters);
  const save = (next: Filters) => {
    setFilters(next);
    try {
      localStorage.setItem(FILTERS_KEY, JSON.stringify(next));
      localStorage.removeItem(OLD_DOMESTIC_KEY);
    } catch {
      /* storage unavailable: kept for this visit only */
    }
  };
  const set = (change: Partial<Filters>) => save({ ...filters, ...change });
  const { released: releasedOnly, domestic: domesticOnly, imdb: minRating } = filters;
  const movieCerts = useMemo(() => new Set(filters.movieCerts), [filters.movieCerts]);
  const tvCerts = useMemo(() => new Set(filters.tvCerts), [filters.tvCerts]);
  const filtered = releasedOnly || domesticOnly || minRating > 0 || movieCerts.size > 0 || tvCerts.size > 0;
  const passes = (card: DiscoverCard, inCinemas: boolean) => {
    if (card.in_library) return false; // Discover is for what you don't have
    if (releasedOnly && !inCinemas && !card.released) return false;
    if (domesticOnly && !card.domestic) return false;
    if (minRating > 0 && (card.imdb_rating ?? 0) < minRating) return false;
    const certs = card.media_type === "movie" ? movieCerts : tvCerts;
    return certs.size === 0 || certs.has(card.certification ?? UNRATED);
  };
  const keep = (card: DiscoverCard) => passes(card, false);
  // available to download now: the rows of what's coming have nothing to show
  const showRow = (id: string) => !(releasedOnly && id.endsWith("-upcoming"));
  const controls = (
    <DiscoverSettings filtered={filtered} onReset={() => save(NO_FILTERS)}>
      <SettingSwitch label="Available to download now" checked={releasedOnly} onChange={(on) => set({ released: on })} />
      <SettingSwitch label="Domestic only" checked={domesticOnly} onChange={(on) => set({ domestic: on })} />
      <Select aria-label="Minimum IMDb rating" value={String(minRating)} onValueChange={(v) => set({ imdb: Number(v) })} options={MIN_RATING} className="mt-1" />
      <div className="flex flex-wrap gap-2">
        <CertificationFilter mediaType="movie" selected={movieCerts} onChange={(next) => set({ movieCerts: [...next] })} />
        <CertificationFilter mediaType="tv" selected={tvCerts} onChange={(next) => set({ tvCerts: [...next] })} />
      </div>
    </DiscoverSettings>
  );
  return { keep, controls, showRow };
}

function SettingSwitch({ label, hint, checked, onChange, disabled }: { label: string; hint?: string; checked: boolean; onChange: (on: boolean) => void; disabled?: boolean }) {
  return (
    <label className="flex cursor-pointer items-center justify-between gap-4 py-1 text-sm select-none">
      <span className="min-w-0">
        {label}
        {hint && <span className="block text-xs text-muted-foreground">{hint}</span>}
      </span>
      <Switch checked={checked} onCheckedChange={onChange} disabled={disabled} aria-label={label} />
    </label>
  );
}

const PAGE_SWITCHES = [
  { key: "on_this_day", label: "On This Day" },
  { key: "letterboxd_padding", label: "Pad My Letterboxd Stats" },
  { key: "best_picture", label: "Best Picture in Oscars week" },
  { key: "occasions", label: "Holidays" },
] as const;

/** What Discover shows (Settings › Extras). */
function PageSwitches() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["settings", "extras"], queryFn: () => api<SettingsSection>("/settings/extras") });
  const save = useMutation({
    mutationFn: (values: Record<string, unknown>) => api<SettingsSection>("/settings/extras", { method: "PUT", body: values }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", "extras"], res);
      void qc.invalidateQueries({ queryKey: EXTRAS_KEY });
      for (const key of [["discover", "rows"], ["discover", "onthisday"], ["discover", "oscars"], ["discover", "row", "blockbusters"]]) void qc.invalidateQueries({ queryKey: key });
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const values = data?.values as Record<string, unknown> | undefined;
  return (
    <>
      {PAGE_SWITCHES.map((s) => (
        <SettingSwitch key={s.key} label={s.label} checked={values?.[s.key] !== false} disabled={!values || save.isPending} onChange={(on) => values && save.mutate({ ...values, [s.key]: on })} />
      ))}
      <Link to="/settings/extras" className="pt-1 text-xs font-medium text-muted-foreground hover:text-primary">
        More in Settings › Extras
      </Link>
    </>
  );
}

/** Discover's settings behind a cog: the filters (remembered on this computer) and, for admins, what the page shows. */
function DiscoverSettings({ filtered, onReset, children }: { filtered: boolean; onReset: () => void; children: ReactNode }) {
  const { data: auth } = useAuthStatus();
  const admin = auth?.user ? hasPermission(Permission.ADMIN, auth.user.permissions) : false;
  return (
    <Popover>
      <Tooltip content="Discover settings">
        <PopoverTrigger asChild>
          <Button variant="outline" size="icon" className="relative" aria-label="Discover settings">
            <SettingsIcon />
            {filtered && <span className="absolute top-1.5 right-1.5 size-2 rounded-full bg-action" aria-label="Filters on" />}
          </Button>
        </PopoverTrigger>
      </Tooltip>
      <PopoverContent align="end" className="w-80 p-0">
        <div className="flex flex-col gap-1.5 p-4">
          <div className="flex items-center justify-between">
            <h3 className="text-xs font-medium text-muted-foreground">Filters</h3>
            <Button variant="ghost" size="sm" className="-my-1.5 -mr-2" disabled={!filtered} onClick={onReset}>
              <RotateCcw /> Reset
            </Button>
          </div>
          {children}
        </div>
        {admin && (
          <div className="flex flex-col gap-1.5 border-t p-4">
            <h3 className="text-xs font-medium text-muted-foreground">Show</h3>
            <PageSwitches />
          </div>
        )}
      </PopoverContent>
    </Popover>
  );
}

/** A row's TMDB pages, as cards that pass `keep`. Titles you have (and the filters) can leave a page nearly empty, so it
 * keeps loading pages until there are `want` cards or it has loaded `pageLimit` pages. */
function useRowCards(kind: string, id: string | undefined, keep: (c: DiscoverCard) => boolean, want: number, pageLimit: number) {
  const query = useInfiniteQuery({
    queryKey: ["discover", "row", kind, id ?? null],
    queryFn: ({ pageParam }) => api<DiscoverPageData>(`/discover/row/${kind}?page=${pageParam}${id ? `&id=${id}` : ""}`),
    initialPageParam: 1,
    getNextPageParam: (last) => (last.page < Math.min(last.total_pages, 500) ? last.page + 1 : undefined),
    staleTime: 10 * 60_000,
  });
  const pages = query.data?.pages ?? [];
  const seen = new Set<string>();
  const cards = pages
    .flatMap((p) => p.results)
    .filter((c) => {
      const key = `${c.media_type}-${c.tmdb_id}`; // a title can move between pages while they load
      if (seen.has(key)) return false;
      seen.add(key);
      return keep(c);
    });
  const { hasNextPage, isFetching, isError, fetchNextPage } = query;
  useEffect(() => {
    if (cards.length < want && hasNextPage && !isFetching && !isError && pages.length < pageLimit) void fetchNextPage();
  }, [cards.length, want, hasNextPage, isFetching, isError, pages.length, pageLimit, fetchNextPage]);
  return { ...query, cards, pageCount: pages.length };
}

const ROW_CARDS = 20; // a row on Discover fills up to this many
const CARD_GAP = 12; // px between the marquee's posters, as in a row
const ROW_PAGES = 4;
const GRID_CARDS = 40; // "See all" shows this many more each time you scroll to the end
const GRID_PAGES = 6; // and loads at most this many more pages for them

function SeeAll({ row }: { row: Pick<DiscoverRowDef, "id"> }) {
  return (
    <Link to={`/discover/${row.id}`} className="flex items-center gap-1 text-xs font-medium text-muted-foreground hover:text-primary">
      See all <ArrowRight className="size-3.5" />
    </Link>
  );
}

function rowItems(cards: DiscoverCard[]) {
  if (cards.length === 0) return <EmptyState icon={SearchX} title="Nothing New Here with These Filters" className="w-full py-10" />;
  return cards.map((c) => (
    <RowItem key={`${c.media_type}-${c.tmdb_id}`}>
      <TitleCard title={c} />
    </RowItem>
  ));
}

function CardRow({ row, keep }: { row: DiscoverRowDef; keep: (c: DiscoverCard) => boolean }) {
  const { cards, isLoading, error } = useRowCards(row.id, undefined, keep, ROW_CARDS, ROW_PAGES);
  if (error) return null;
  return (
    <ScrollRow
      title={
        row.subtitle ? (
          <>
            {row.title}
            <span className="ml-2.5 text-sm font-normal tracking-normal text-muted-foreground">{row.subtitle}</span>
          </>
        ) : (
          row.title
        )
      }
      loading={isLoading}
      action={<SeeAll row={row} />}
    >
      {rowItems(cards)}
    </ScrollRow>
  );
}

/** How many whole cards fit across an element, as it's sized now. */
function usePostersAcross(): [(el: HTMLDivElement | null) => void, number] {
  const [el, setEl] = useState<HTMLDivElement | null>(null);
  const [across, setAcross] = useState(0);
  useEffect(() => {
    if (!el) return;
    const observer = new ResizeObserver(([entry]) => setAcross(Math.max(1, Math.floor((entry.contentRect.width + CARD_GAP) / (POSTER_WIDTH + CARD_GAP)))));
    observer.observe(el);
    return () => observer.disconnect();
  }, [el]);
  return [setEl, across];
}

const MARQUEE_POOL = 60; // titles the marquee rotates through
const MARQUEE_MEMORY = 200; // titles remembered as shown (per row and occasion, this browser)

const cardKey = (c: DiscoverCard) => `${c.media_type}-${c.tmdb_id}`;

/** The marquee's billing for this showing: titles from the pool not shown lately first (in TMDB's order), then the ones
 * shown longest ago, so every load moves on and a title only comes back once the pool has gone round. `shown` is
 * oldest first; returns the new memory too. */
function nextBilling(pool: DiscoverCard[], count: number, shown: string[]): { billing: DiscoverCard[]; shown: string[] } {
  const seen = new Map(shown.map((k, i) => [k, i]));
  const fresh = pool.filter((c) => !seen.has(cardKey(c)));
  const again = pool.filter((c) => seen.has(cardKey(c))).sort((a, b) => seen.get(cardKey(a))! - seen.get(cardKey(b))!);
  const billing = [...fresh, ...again].slice(0, count);
  const billed = new Set(billing.map(cardKey));
  return { billing, shown: [...shown.filter((k) => !billed.has(k)), ...billing.map(cardKey)].slice(-MARQUEE_MEMORY) };
}

function readShown(key: string): string[] {
  try {
    const value = JSON.parse(localStorage.getItem(key) ?? "[]");
    return Array.isArray(value) ? value.filter((k): k is string => typeof k === "string") : [];
  } catch {
    return [];
  }
}

/** The marquee's titles: a new billing each time it populates (`nextBilling`), kept while the page stays open. */
function useBilling(pool: DiscoverCard[], ready: boolean, count: number, memoryKey: string): DiscoverCard[] {
  const [billing, setBilling] = useState<DiscoverCard[] | null>(null);
  useEffect(() => {
    if (!ready || count < 1 || (billing && billing.length >= Math.min(count, pool.length))) return;
    const shown = readShown(memoryKey);
    // a wider window later: add to this billing rather than bill again
    const kept = billing ?? [];
    const next = nextBilling(pool.filter((c) => !kept.some((k) => cardKey(k) === cardKey(c))), count - kept.length, shown);
    setBilling([...kept, ...next.billing]);
    try {
      localStorage.setItem(memoryKey, JSON.stringify(next.shown));
    } catch {
      // private window or blocked storage: it bills from the top each time
    }
  }, [ready, count, pool, billing, memoryKey]);
  return billing ?? [];
}

/** The Blockbusters row under a Hollywood marquee with its name and subtitle: as many whole posters as fit the window,
 * no scrolling, a different billing each time it populates; See all (bottom right) has the rest. */
function MarqueeRow({ row, keep, lit, occasion }: { row: DiscoverRowDef; keep: (c: DiscoverCard) => boolean; lit: boolean; occasion: string | null }) {
  const [measure, across] = usePostersAcross();
  const { cards: pool, isLoading, error, hasNextPage, isFetching, pageCount } = useRowCards(row.id, undefined, keep, MARQUEE_POOL, ROW_PAGES);
  const ready = !isLoading && !isFetching && (pool.length >= MARQUEE_POOL || !hasNextPage || pageCount >= ROW_PAGES);
  const billed = useBilling(pool, ready, across, `mastarr.marquee.shown:${row.id}:${occasion ?? ""}`);
  if (error) return null;
  const cards = billed.slice(0, across);
  const full = cards.length === across;
  return (
    <Marquee title={row.title} lit={lit} occasion={occasion} className="mb-8">
      <div
        ref={measure}
        className={cn("grid gap-y-4", full ? "justify-between" : "justify-start")}
        style={{ gridTemplateColumns: `repeat(${Math.max(across, 1)}, ${POSTER_WIDTH}px)`, columnGap: CARD_GAP }}
      >
        {isLoading || !across || (!ready && cards.length === 0)
          ? Array.from({ length: across }).map((_, i) => <Skeleton key={i} className="aspect-[2/3] w-full rounded-md" />)
          : cards.length === 0
            ? <EmptyState icon={SearchX} title="Nothing New Here with These Filters" className="col-span-full py-10" />
            : cards.map((c) => <TitleCard key={`${c.media_type}-${c.tmdb_id}`} title={c} bare />)}
      </div>
      <div className="mt-1 flex justify-end pb-2">
        <Link to={`/discover/${row.id}`} className="flex items-center gap-1 text-sm font-medium text-muted-foreground hover:text-primary">
          See all <ArrowRight className="size-4" />
        </Link>
      </div>
    </Marquee>
  );
}

/** The Blockbusters row: under the marquee, or plain when Settings > Extras turns the marquee off. It only bills what
 * can be had (out to download) and you don't have. Admins see it on the dashboard instead. */
export function BlockbustersRow({ row, keep }: { row: DiscoverRowDef; keep: (c: DiscoverCard) => boolean }) {
  const extras = useExtras();
  const marquee = extras?.marquee ?? true;
  const occasion = row.occasion ?? extras?.occasion?.id ?? null;
  return marquee ? <MarqueeRow row={row} keep={keep} lit occasion={occasion} /> : <CardRow row={row} keep={keep} />;
}

/** On this day (Settings > Extras): well-known movies first released on today's date that you don't have. */
function OnThisDayRow() {
  const { data } = useQuery({ queryKey: ["discover", "onthisday"], queryFn: () => api<DiscoverCard[]>("/discover/onthisday"), staleTime: 30 * 60_000 });
  if (!data?.length) return null;
  return (
    <ScrollRow
      title={
        <>
          <Cake className="mr-1.5 -mt-0.5 inline size-5 text-primary" />
          On This Day
        </>
      }
    >
      {data.map((c) => (
        <RowItem key={c.tmdb_id}>
          <TitleCard title={c} />
          <p className="mt-0.5 text-xs font-medium text-primary tabular-nums">
            {c.anniversary} {c.anniversary === 1 ? "year" : "years"} today
          </p>
        </RowItem>
      ))}
    </ScrollRow>
  );
}

/** Pad My Letterboxd Stats (Settings > Extras), at the bottom: well-known short films you don't have and haven't seen,
 * which Letterboxd counts as films like any feature (Watch Now has your own). */
function PaddingRow() {
  const { data } = useQuery({ queryKey: ["discover", "padding"], queryFn: () => api<DiscoverCard[]>("/discover/padding"), staleTime: 30 * 60_000 });
  if (!data?.length) return null;
  return (
    <ScrollRow
      title={
        <>
          <Timer className="mr-1.5 -mt-0.5 inline size-5 text-primary" />
          Pad My Letterboxd Stats
          <span className="ml-2.5 text-sm font-normal tracking-normal text-muted-foreground">Shorts under 30 minutes you haven't seen</span>
        </>
      }
      action={<SeeAll row={{ id: "padding" }} />}
    >
      {data.map((c) => (
        <RowItem key={c.tmdb_id}>
          <TitleCard title={c} />
          <Runtime card={c} />
        </RowItem>
      ))}
    </ScrollRow>
  );
}

function Runtime({ card }: { card: DiscoverCard }) {
  return card.runtime ? <p className="mt-0.5 text-xs font-medium text-primary tabular-nums">{card.runtime} min</p> : null;
}

/** Pad My Letterboxd Stats' See all: more well-known shorts you don't have, to pick and add together. */
export function PaddingGridPage() {
  const { data, isLoading } = useQuery({ queryKey: ["discover", "padding", "all"], queryFn: () => api<DiscoverCard[]>("/discover/padding?all=true"), staleTime: 30 * 60_000 });
  const cards = useMemo(() => data ?? [], [data]);
  // admins pick shorts and add them together, each with its own settings or all with the same
  const picking = useAddSelected(cards);
  return (
    <>
      <PageHeader title="Pad My Letterboxd Stats" actions={picking.button} />
      {isLoading ? (
        <div className="grid justify-between gap-4" style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
          {Array.from({ length: 12 }, (_, i) => (
            <CardSkeleton key={i} />
          ))}
        </div>
      ) : cards.length === 0 ? (
        <EmptyState icon={SearchX} title="Nothing Here" />
      ) : (
        <div className="grid justify-between gap-4" style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
          {cards.map((c) => (
            <TitleCard key={c.tmdb_id} title={c} extra={<Runtime card={c} />} select={picking.select(c)} />
          ))}
        </div>
      )}
      {picking.bar}
    </>
  );
}

const GOLD = "text-[#b8860b] dark:text-[#e6c15a]";

/** Oscars week (Settings > Extras): this year's Best Picture nominees you don't have in gold, the winner first once
 * it's known. */
function OscarsRowView() {
  const { data } = useQuery({ queryKey: ["discover", "oscars"], queryFn: () => api<OscarsRow | null>("/discover/oscars"), staleTime: 30 * 60_000 });
  const nominees = data?.results.filter((c) => !c.in_library) ?? [];
  if (!data || !nominees.length) return null;
  const night = new Date(`${data.date}T12:00:00`).toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" });
  return (
    <ScrollRow
      title={
        <span className={GOLD}>
          <Award className="mr-1.5 -mt-0.5 inline size-5" />
          Best Picture
          <span className="ml-2.5 text-sm font-normal tracking-normal text-muted-foreground">
            Nominees at the {data.ceremony}, {night}
          </span>
        </span>
      }
    >
      {nominees.map((c) => (
        <RowItem key={c.tmdb_id}>
          <div className="rounded-lg p-1 ring-2 ring-[#d4af37]/70">
            <TitleCard title={c} marks={c.won ? <WinnerMark /> : null} />
          </div>
        </RowItem>
      ))}
    </ScrollRow>
  );
}

function GenreTile({ name }: { name: string }) {
  const Icon = genreIcon(name);
  return (
    <>
      <Icon className="size-4 shrink-0 text-primary" aria-hidden />
      <span className="truncate text-sm font-medium group-hover:text-primary">{name}</span>
    </>
  );
}

function TileRow({ row }: { row: DiscoverRowDef }) {
  const { data, isLoading } = useQuery({
    queryKey: ["discover", "tiles", row.tiles, row.media_type],
    queryFn: () => api<DiscoverTile[]>(`/discover/tiles/${row.tiles}?media_type=${row.media_type}`),
    staleTime: 60 * 60_000,
  });
  const kind = row.tiles === "genre" ? `${row.media_type}-genre` : row.tiles;
  // logos in their own colors: on dark tiles TMDB's version for dark backgrounds, or the black-only ones with their
  // black turned white (the filter: white wherever the logo is near black, its colors left alone)
  const dark = useTheme().resolved === "dark";
  const lift = `logo-lift${useId().replace(/[^\w-]/g, "")}`;
  return (
    <>
      <svg aria-hidden className="absolute size-0">
        <filter id={lift} colorInterpolationFilters="sRGB">
          <feColorMatrix type="matrix" values="0 0 0 0 1  0 0 0 0 1  0 0 0 0 1  -3 -3 -3 1 0" result="white" />
          <feMerge>
            <feMergeNode in="SourceGraphic" />
            <feMergeNode in="white" />
          </feMerge>
        </filter>
      </svg>
      {/* logo tiles stay tall; genre tiles (text) are a short pill-height row, each with its icon */}
      <ScrollRow title={row.title} loading={isLoading} mediaHeight={row.tiles === "genre" ? 56 : 96}>
        {(data ?? []).map((t) => (
          <Link
            key={t.id}
            to={`/discover/${kind}/${t.id}?name=${encodeURIComponent(t.name)}`}
            className={cn(
              "group flex shrink-0 snap-start items-center justify-center overflow-hidden rounded-xl border bg-card px-4 text-center transition-colors hover:border-primary/50",
              t.logo_path ? "h-24 w-52" : "h-14 w-48 gap-2",
            )}
          >
            {t.logo_path ? (
              <img
                src={tmdbImage(dark ? (t.dark_logo_path ?? t.logo_path) : t.logo_path, "w300")}
                alt={t.name}
                loading="lazy"
                className="max-h-12 max-w-full object-contain"
                style={dark && t.dark_lift ? { filter: `url(#${lift})` } : undefined}
              />
            ) : (
              <GenreTile name={t.name} />
            )}
          </Link>
        ))}
      </ScrollRow>
    </>
  );
}

/** Whether the Blockbusters marquee and Downloading Soon live on the dashboard (admins) rather than here. */
function useMarqueeOnDashboard(): boolean {
  const user = useCurrentUser();
  return user.is_admin;
}

export function DiscoverPage() {
  const { keep, controls, showRow } = useFilters();
  const { data: rows, error } = useQuery({ queryKey: ["discover", "rows"], queryFn: () => api<DiscoverRowDef[]>("/discover/rows"), staleTime: Infinity });
  const marqueeElsewhere = useMarqueeOnDashboard();
  return (
    <>
      <PageHeader title="Discover" actions={controls} />
      {error ? (
        <EmptyState icon={Compass} title="Discover Isn't Available" description={errorMessage(error)} />
      ) : (
        <>
          <OscarsRowView />
          {(rows ?? []).filter((row) => showRow(row.id)).map((row) =>
            row.tiles ? (
              <TileRow key={row.id} row={row} />
            ) : row.id === "blockbusters" ? (
              <Fragment key={row.id}>
                {!marqueeElsewhere && <BlockbustersRow row={row} keep={keep} />}
                <OnThisDayRow />
              </Fragment>
            ) : (
              <CardRow key={row.id} row={row} keep={keep} />
            ),
          )}
          <PaddingRow />
        </>
      )}
    </>
  );
}

const ROW_TITLES: Record<string, string> = {
  blockbusters: "Blockbusters",
  trending: "Trending",
  movies: "Popular Movies",
  tv: "Popular Series",
  "tv-airing": "Airing Now",
  "movies-upcoming": "Upcoming Movies",
  "tv-upcoming": "Upcoming Series",
  "movie-genre": "Movies",
  "tv-genre": "Series",
  studio: "Studio",
  network: "Network",
};

/** "See all" and the genre, studio and network pages: the whole row, page by page. */
export function DiscoverGridPage() {
  const { kind = "trending", id } = useParams();
  const [params] = useSearchParams();
  const { keep, controls } = useFilters();
  const { data: rows } = useQuery({ queryKey: ["discover", "rows"], queryFn: () => api<DiscoverRowDef[]>("/discover/rows"), staleTime: Infinity });
  const def = rows?.find((r) => r.id === kind);
  const name = params.get("name");
  const [target, setTarget] = useState({ cards: GRID_CARDS, pages: GRID_PAGES });
  const { cards, pageCount, error, isLoading, fetchNextPage, hasNextPage, isFetchingNextPage } = useRowCards(kind, id, keep, target.cards, target.pages);
  const mediaType: MediaType | null = kind.startsWith("tv") || kind === "network" ? "tv" : kind === "trending" ? null : "movie";
  // more as you scroll to the end
  const end = useEndOfList(
    () => {
      setTarget({ cards: cards.length + GRID_CARDS, pages: pageCount + GRID_PAGES });
      void fetchNextPage();
    },
    !!hasNextPage && !isFetchingNextPage && !isLoading,
    cards.length,
  );
  // admins pick titles and add them together, each with its own settings or all with the same
  const picking = useAddSelected(cards);
  return (
    <>
      <PageHeader
        title={name ? `${name}${mediaType ? ` ${mediaType === "tv" ? "Series" : "Movies"}` : ""}` : (def?.title ?? ROW_TITLES[kind] ?? "Discover")}
        actions={
          <>
            {controls}
            {picking.button}
          </>
        }
      />
      {error ? (
        <EmptyState icon={SearchX} title="Couldn't Load This Row" description={errorMessage(error)} />
      ) : (
        <>
          <div className={cn("grid justify-between gap-4", isLoading && "opacity-60")} style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
            {cards.map((c) => (
              <TitleCard
                key={cardKey(c)}
                title={c}
                select={picking.select(c)}
              />
            ))}
          </div>
          {!isLoading && cards.length === 0 && <EmptyState icon={SearchX} title="Nothing Matches" />}
          {hasNextPage && (
            <div ref={end} className="flex h-20 items-center justify-center">
              {isFetchingNextPage && <Loader2 className="size-5 animate-spin text-muted-foreground" aria-label="Loading more" />}
            </div>
          )}
        </>
      )}
      {picking.bar}
    </>
  );
}

