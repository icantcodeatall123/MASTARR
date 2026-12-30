import { useQuery } from "@tanstack/react-query";
import { Film, KeyRound, Library, Loader2, Plus, Search, SearchX, SlidersHorizontal, Tv, X } from "lucide-react";
import { type FormEvent, useEffect, useMemo, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { CertificationBadge, Poster, RatingBadges, formatRuntime, titleStatusLabel } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, Checkbox, Skeleton } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { ApiError, api, errorMessage } from "@/lib/api";
import { useMovies } from "@/lib/movies";
import { useSeriesList } from "@/lib/tv";
import type { MediaType, TitleResource } from "@/lib/types";
import { cn } from "@/lib/utils";
import { CertificationFilter, MIN_RATING, MIN_VOTES, UNRATED } from "@/components/titles/Filters";
import { TitleDetailSheet } from "@/pages/library/TitleDetailSheet";
import { AddMovieDialog } from "@/pages/movies/MovieDialogs";
import { AddSeriesDialog } from "@/pages/tv/SeriesDialogs";

const SORTS = [
  { value: "relevance", label: "Best match" },
  { value: "imdb", label: "IMDb rating" },
  { value: "votes", label: "IMDb votes" },
  { value: "tmdb", label: "TMDB rating" },
  { value: "year", label: "Newest" },
  { value: "title", label: "Title" },
];

function sortTitles(items: TitleResource[], sort: string): TitleResource[] {
  const by: Record<string, (a: TitleResource, b: TitleResource) => number> = {
    imdb: (a, b) => (b.ratings.imdb?.value ?? -1) - (a.ratings.imdb?.value ?? -1),
    votes: (a, b) => (b.ratings.imdb?.votes ?? -1) - (a.ratings.imdb?.votes ?? -1),
    tmdb: (a, b) => (b.ratings.tmdb?.value ?? -1) - (a.ratings.tmdb?.value ?? -1),
    year: (a, b) => b.year - a.year,
    title: (a, b) => a.title.localeCompare(b.title),
  };
  return by[sort] ? [...items].sort(by[sort]) : items;
}

function useDebounced<T>(value: T, ms: number): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(value), ms);
    return () => window.clearTimeout(id);
  }, [value, ms]);
  return debounced;
}


function ResultCard({
  title,
  onDetails,
  onAdd,
  libraryId,
  selected,
  onSelect,
}: {
  title: TitleResource;
  onDetails: () => void;
  onAdd: () => void;
  libraryId?: number;
  selected: boolean;
  onSelect: () => void;
}) {
  const runtime = formatRuntime(title.runtime);
  const facts = [
    title.year > 0 ? String(title.year) : null,
    runtime,
    title.media_type === "tv" && title.season_count ? `${title.season_count} season${title.season_count === 1 ? "" : "s"}` : null,
    title.network ?? title.studio ?? null,
    titleStatusLabel(title),
  ].filter(Boolean);
  return (
    <Card className={cn("group relative flex gap-4 overflow-hidden p-3 transition hover:border-ring/40 sm:p-4", selected && "border-action ring-1 ring-action")}>
      {!libraryId && (
        <Checkbox checked={selected} onCheckedChange={onSelect} aria-label={`Select ${title.title}`} className="absolute top-3 right-3 size-5 sm:top-4 sm:right-4" />
      )}
      <button type="button" onClick={onDetails} className="shrink-0" aria-label={`Details for ${title.title}`}>
        <Poster path={title.poster_path} title={title.title} mediaType={title.media_type} size="w185" className="w-20 sm:w-24" highlight />
      </button>
      <div className="flex min-w-0 flex-1 flex-col gap-2">
        <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1 pr-8">
          <button type="button" onClick={onDetails} className="text-left text-base font-medium hover:text-primary sm:text-lg">
            {title.title}
          </button>
          <CertificationBadge value={title.certification} className="relative -top-0.5" />
        </div>
        <div className="flex flex-wrap gap-x-2 text-xs text-muted-foreground">
          {facts.map((f, i) => (
            <span key={i} className="after:ml-2 after:content-['·'] last:after:hidden">
              {f}
            </span>
          ))}
        </div>
        <RatingBadges ratings={title.ratings} />
        {title.genres.length > 0 && <div className="text-xs text-muted-foreground">{title.genres.slice(0, 4).join(", ")}</div>}
        {title.overview && <p className="line-clamp-2 text-sm text-foreground/85 sm:line-clamp-3">{title.overview}</p>}
        <div className="mt-auto flex flex-wrap gap-2 pt-1">
          <Button size="sm" variant="outline" onClick={onDetails}>
            Details
          </Button>
          {libraryId ? (
            <Button size="sm" variant="secondary" asChild>
              <Link to={`/${title.media_type === "movie" ? "movies" : "tv"}/${libraryId}`}>
                <Library /> In library
              </Link>
            </Button>
          ) : (
            <Button size="sm" onClick={onAdd}>
              <Plus /> Add
            </Button>
          )}
        </div>
      </div>
    </Card>
  );
}

function ResultsSkeleton() {
  return (
    <div className="flex flex-col gap-3">
      {[0, 1, 2, 3].map((i) => (
        <Card key={i} className="flex gap-4 p-4">
          <Skeleton className="aspect-[2/3] w-24 rounded-lg" />
          <div className="flex flex-1 flex-col gap-2.5">
            <Skeleton className="h-5 w-1/2" />
            <Skeleton className="h-3 w-1/3" />
            <Skeleton className="h-6 w-40" />
            <Skeleton className="h-12 w-full" />
          </div>
        </Card>
      ))}
    </div>
  );
}

export function AddNewPage({ mediaType }: { mediaType: MediaType }) {
  const [params, setParams] = useSearchParams();
  const [input, setInput] = useState(params.get("term") ?? "");
  const [details, setDetails] = useState<number | null>(null);
  const [adding, setAdding] = useState<TitleResource[] | null>(null);
  // picked across searches: find one, tick it, search the next
  const [picked, setPicked] = useState<Map<number, TitleResource>>(() => new Map());
  const toggle = (t: TitleResource) =>
    setPicked((prev) => {
      const next = new Map(prev);
      if (next.has(t.tmdb_id)) next.delete(t.tmdb_id);
      else next.set(t.tmdb_id, t);
      return next;
    });
  const inputRef = useRef<HTMLInputElement>(null);
  const { data: movies } = useMovies();
  const { data: series } = useSeriesList();
  const inLibrary = useMemo(() => new Map(((mediaType === "movie" ? movies : series) ?? []).map((m) => [m.tmdb_id, m.id])), [movies, series, mediaType]);
  const term = useDebounced(input.trim(), 450);
  const noun = mediaType === "movie" ? "movie" : "series";

  const minRating = params.get("imdb") ?? "0";
  const minVotes = params.get("votes") ?? "0";
  const sort = params.get("sort") ?? "relevance";
  const certs = useMemo(() => new Set((params.get("cert") ?? "").split(",").filter(Boolean)), [params]);
  const setParam = (key: string, value: string | null) =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        if (value === null || value === "" || value === "0" || (key === "sort" && value === "relevance")) next.delete(key);
        else next.set(key, value);
        return next;
      },
      { replace: true },
    );

  useEffect(() => {
    setParam("term", term || null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [term]);

  const { data, isFetching, error } = useQuery({
    queryKey: ["lookup", mediaType, term],
    queryFn: ({ signal }) => api<TitleResource[]>(`/${mediaType === "movie" ? "movie" : "series"}/lookup?term=${encodeURIComponent(term)}`, { signal }),
    enabled: term.length > 0,
    staleTime: 5 * 60_000,
  });

  const results = data ?? [];
  const filtersOn = minRating !== "0" || minVotes !== "0" || certs.size > 0;
  const shown = useMemo(() => {
    const rating = Number(minRating);
    const votes = Number(minVotes);
    const filtered = results.filter(
      (t) =>
        (rating === 0 || (t.ratings.imdb?.value ?? 0) >= rating) &&
        (votes === 0 || (t.ratings.imdb?.votes ?? 0) >= votes) &&
        (certs.size === 0 || certs.has(t.certification ?? UNRATED)),
    );
    return sortTitles(filtered, sort);
  }, [results, minRating, minVotes, certs, sort]);

  const clearFilters = () =>
    setParams(
      (prev) => {
        const next = new URLSearchParams(prev);
        for (const k of ["imdb", "votes", "cert"]) next.delete(k);
        return next;
      },
      { replace: true },
    );

  const submit = (e: FormEvent) => {
    e.preventDefault();
    inputRef.current?.blur();
  };

  const unpick = (ids: number[]) =>
    setPicked((prev) => {
      const next = new Map(prev);
      for (const id of ids) next.delete(id);
      return next;
    });

  const noKey = error instanceof ApiError && error.status === 409;
  const Icon = mediaType === "movie" ? Film : Tv;

  return (
    <>
      <PageHeader
        title={`Add New ${mediaType === "movie" ? "Movie" : "Series"}`}
      />
      <form onSubmit={submit} className="relative mb-4">
        <Search className="pointer-events-none absolute top-1/2 left-3.5 size-5 -translate-y-1/2 text-muted-foreground" />
        <Input
          ref={inputRef}
          autoFocus
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={`Search for a ${noun}…`}
          aria-label={`Search for a ${noun}`}
          className="h-12 pr-11 pl-11 text-base"
        />
        {isFetching ? (
          <Loader2 className="absolute top-1/2 right-3.5 size-5 -translate-y-1/2 animate-spin text-muted-foreground" />
        ) : input ? (
          <button type="button" onClick={() => setInput("")} className="absolute top-1/2 right-3 -translate-y-1/2 rounded p-1 text-muted-foreground hover:text-foreground" aria-label="Clear search">
            <X className="size-4" />
          </button>
        ) : null}
      </form>

      <div className="sticky top-16 z-20 -mx-4 mb-4 flex flex-wrap items-center gap-2 border-b bg-background px-4 py-2.5 sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8">
        <SlidersHorizontal className="hidden size-4 text-muted-foreground sm:block" />
        <Select aria-label="Minimum IMDb rating" value={minRating} onValueChange={(v) => setParam("imdb", v)} options={MIN_RATING} />
        <Select aria-label="Minimum IMDb votes" value={minVotes} onValueChange={(v) => setParam("votes", v)} options={MIN_VOTES} />
        <CertificationFilter mediaType={mediaType} selected={certs} onChange={(next) => setParam("cert", [...next].join(",") || null)} />
        <Select aria-label="Sort results" value={sort} onValueChange={(v) => setParam("sort", v)} options={SORTS} />
        {filtersOn && (
          <Button variant="ghost" size="sm" onClick={clearFilters}>
            <X /> Clear filters
          </Button>
        )}
        {data && <span className="ml-auto text-xs text-muted-foreground">{filtersOn ? `${shown.length} of ${results.length}` : `${results.length} result${results.length === 1 ? "" : "s"}`}</span>}
      </div>

      {!term ? (
        <EmptyState icon={Icon} title={`Find a ${mediaType === "movie" ? "Movie" : "Series"} to Add`} />
      ) : noKey ? (
        <EmptyState
          icon={KeyRound}
          title="Add a TMDB API Key"
          description={errorMessage(error)}
          action={
            <Button asChild>
              <Link to="/settings/metadata">Open Settings › Metadata</Link>
            </Button>
          }
        />
      ) : error ? (
        <EmptyState icon={SearchX} title="Search Failed" description={errorMessage(error)} />
      ) : !data ? (
        <ResultsSkeleton />
      ) : results.length === 0 ? (
        <EmptyState icon={SearchX} title="No Matches" />
      ) : shown.length === 0 ? (
        <EmptyState
          icon={SearchX}
          title="Everything Is Filtered Out"
          action={
            <Button variant="outline" onClick={clearFilters}>
              Clear filters
            </Button>
          }
        />
      ) : (
        <div className={cn("flex flex-col gap-3 transition-opacity", isFetching && "opacity-70")}>
          {shown.map((t) => (
            <ResultCard
              key={t.tmdb_id}
              title={t}
              onDetails={() => setDetails(t.tmdb_id)}
              onAdd={() => setAdding([t])}
              libraryId={inLibrary.get(t.tmdb_id)}
              selected={picked.has(t.tmdb_id)}
              onSelect={() => toggle(t)}
            />
          ))}
        </div>
      )}
      <TitleDetailSheet
        mediaType={mediaType}
        tmdbId={details}
        onOpen={setDetails}
        onClose={() => setDetails(null)}
        libraryId={details !== null ? inLibrary.get(details) : undefined}
        onAdd={(t) => {
          setDetails(null);
          setAdding([t]);
        }}
      />
      {picked.size > 0 && (
        <div className="pointer-events-none sticky bottom-5 z-30 mt-6 flex justify-center">
          <div
            role="toolbar"
            aria-label="Selected titles"
            className="dark pointer-events-auto flex max-w-full items-center gap-1 rounded-xl border border-white/10 bg-sidebar py-1.5 pr-1.5 pl-5 text-sm whitespace-nowrap text-sidebar-foreground"
          >
            <span className="pr-2 font-medium tabular-nums">{picked.size.toLocaleString()} selected</span>
            <Button variant="ghost" size="sm" onClick={() => setPicked(new Map())}>
              Clear
            </Button>
            <Button size="sm" onClick={() => setAdding([...picked.values()])}>
              <Plus /> Add {picked.size} {mediaType === "movie" ? (picked.size === 1 ? "movie" : "movies") : "series"}
            </Button>
          </div>
        </div>
      )}
      {mediaType === "movie" ? (
        <AddMovieDialog titles={adding ?? []} onOpenChange={(open) => !open && setAdding(null)} onAdded={unpick} />
      ) : (
        <AddSeriesDialog titles={adding ?? []} onOpenChange={(open) => !open && setAdding(null)} onAdded={unpick} />
      )}
    </>
  );
}
