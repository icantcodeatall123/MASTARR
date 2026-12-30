import { useQuery } from "@tanstack/react-query";
import { CalendarDays, ChevronDown, Library, Plus, X } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Link } from "react-router";
import { InfoButton, type LibraryState, LibraryMark, MediaMark, OwnershipMarks, PosterFrame } from "@/components/library/PosterBits";
import { CardDetails } from "@/components/titles/TitleCard";
import { CertificationBadge, Poster, PosterGlow, RatingBadges, formatRuntime, titleStatusLabel } from "@/components/titles/TitleBits";
import { FindSimilarButton, TitleFacts, TrailerButton, useFindSimilar, useSimilar } from "@/components/titles/TitleSections";
import { Button } from "@/components/ui/button";
import { Sheet, SheetClose, SheetContent } from "@/components/ui/menus";
import { Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { tmdbImage } from "@/lib/images";
import { episodeCode, episodeStatus, useQueuedEpisodes, useSeries } from "@/lib/tv";
import type { Episode, MediaType, TitleDetails, TitleResource } from "@/lib/types";
import { cn } from "@/lib/utils";

function useTitleDetails(mediaType: MediaType, tmdbId: number | null) {
  return useQuery({
    queryKey: ["lookup", mediaType, "details", tmdbId],
    queryFn: () => api<TitleDetails>(`/${mediaType === "movie" ? "movie" : "series"}/lookup/tmdb?tmdb_id=${tmdbId}`),
    enabled: tmdbId !== null,
    staleTime: 10 * 60_000,
  });
}

function Row({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-2.5">
      <h3 className="text-sm font-medium">{title}</h3>
      {children}
    </section>
  );
}

// an episode's state as the poster trays mark it
const EPISODE_MARK: Record<ReturnType<typeof episodeStatus>["kind"], LibraryState> = {
  downloaded: "downloaded",
  upgrade: "downloaded",
  queued: "downloading",
  unaired: "notOut",
  missing: "missing",
  unmonitored: "notDownloaded",
};

type TmdbSeason = NonNullable<TitleDetails["seasons"]>[number];

/** The seasons, and for a series in the library what's on disk: each season's count and bar (as on its page), and
 * its episodes, each marked downloaded, downloading, missing or not out yet. */
function Seasons({ title, libraryId }: { title: TitleDetails; libraryId?: number }) {
  const { data: series } = useSeries(title.media_type === "tv" && libraryId ? libraryId : 0);
  const queued = useQueuedEpisodes();
  const [open, setOpen] = useState<number | null>(null);
  const seasons = title.seasons ?? [];
  const episodes = (number: number): Episode[] => (series?.episodes ?? []).filter((e) => e.season_number === number).sort((a, b) => a.episode_number - b.episode_number);
  const row = (s: TmdbSeason) => {
    const mine = series?.seasons.find((x) => x.season_number === s.season_number);
    const list = mine ? episodes(s.season_number) : [];
    const downloading = list.some((e) => queued.has(e.id));
    const have = mine?.statistics.episode_file_count ?? 0;
    const want = mine?.statistics.episode_count ?? 0;
    const state: LibraryState | null = !mine
      ? null
      : downloading
        ? "downloading"
        : want > 0 && have >= want
          ? "downloaded"
          : have > 0
            ? "partial"
            : want > 0
              ? mine.monitored ? "missing" : "notDownloaded"
              : "notOut";
    const expanded = open === s.season_number && list.length > 0;
    const head = (
      <>
        <span className="flex min-w-0 items-center gap-2 font-medium">
          {state && <LibraryMark state={state} />}
          {s.name ?? `Season ${s.season_number}`}
        </span>
        <span className="flex items-center gap-3 text-xs text-muted-foreground tabular-nums">
          {mine && want > 0 && (
            <span className="flex items-center gap-2">
              <span className="relative h-1.5 w-16 overflow-hidden rounded-full bg-muted" aria-hidden>
                <span className={cn("absolute inset-y-0 left-0", have >= want ? "bg-success" : mine.monitored ? "bg-primary" : "bg-muted-foreground/40")} style={{ width: `${Math.min(100, (have / want) * 100)}%` }} />
              </span>
              {have}/{want}
            </span>
          )}
          {s.episode_count} episode{s.episode_count === 1 ? "" : "s"}
          {s.air_date && (
            <span className="hidden items-center gap-1 sm:flex">
              <CalendarDays className="size-3" />
              {s.air_date.slice(0, 4)}
            </span>
          )}
          {list.length > 0 && <ChevronDown className={cn("size-4 transition-transform", expanded && "rotate-180")} />}
        </span>
      </>
    );
    return (
      <li key={s.season_number}>
        {list.length > 0 ? (
          <button
            type="button"
            onClick={() => setOpen(expanded ? null : s.season_number)}
            aria-expanded={expanded}
            className="flex w-full items-center justify-between gap-3 px-3 py-2 text-left transition-colors hover:bg-accent/60"
          >
            {head}
          </button>
        ) : (
          <div className="flex items-center justify-between gap-3 px-3 py-2">{head}</div>
        )}
        {expanded && (
          <ul className="border-t bg-muted/30">
            {list.map((e) => {
              const status = episodeStatus(e, queued.has(e.id));
              return (
                <li key={e.id} className="flex items-center gap-2.5 px-3 py-1.5 text-[13px]">
                  <LibraryMark state={EPISODE_MARK[status.kind]} label={status.label} />
                  <span className="w-14 shrink-0 text-xs text-muted-foreground tabular-nums">{episodeCode(e)}</span>
                  <span className="min-w-0 flex-1 truncate">{e.title || "TBA"}</span>
                  <span className="shrink-0 text-xs text-muted-foreground tabular-nums">{status.label}</span>
                </li>
              );
            })}
          </ul>
        )}
      </li>
    );
  };
  return (
    <Row title={`Seasons (${title.season_count ?? seasons.length})`}>
      <ul className="flex flex-col divide-y overflow-hidden rounded-lg border text-sm">{seasons.map(row)}</ul>
    </Row>
  );
}

function Body({ title, onOpen, libraryId }: { title: TitleDetails; onOpen: (tmdbId: number) => void; libraryId?: number }) {
  const runtime = formatRuntime(title.runtime);
  const [askedSimilar, findSimilar] = useFindSimilar(title.tmdb_id);
  const { data: related = [], isLoading: findingSimilar, error: similarError } = useSimilar(title.media_type, title.tmdb_id, askedSimilar);
  return (
    <>
      <div className="dark relative isolate shrink-0 overflow-hidden bg-tile text-foreground">
        <PosterGlow src={tmdbImage(title.poster_path, "w342")} />
        <div className="relative flex items-end gap-4 px-5 pt-24 pb-5 sm:px-6 sm:pt-32">
          <Poster path={title.poster_path} title={title.title} mediaType={title.media_type} size="w342" className="w-28 shadow-product sm:w-36" />
          <div className="min-w-0 pb-1">
            <h2 className="text-3xl font-medium tracking-[-0.03em] [overflow-wrap:anywhere]">
              {title.title} {title.year > 0 && <span className="font-light text-muted-foreground">({title.year})</span>}
            </h2>
            {title.quote && <p className="mt-0.5 text-sm text-muted-foreground">“{title.quote}”</p>}
          </div>
        </div>
      </div>
      <div className="flex flex-col gap-6 px-5 pt-5 pb-8 sm:px-6">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-2 text-sm text-muted-foreground">
          <CertificationBadge value={title.certification} />
          {runtime && <span>{runtime}</span>}
          {titleStatusLabel(title) && <span>{titleStatusLabel(title)}</span>}
          {title.genres.length > 0 && <span>{title.genres.join(", ")}</span>}
        </div>
        <RatingBadges ratings={title.ratings} links={title} />
        {title.overview && <p className="text-sm leading-relaxed">{title.overview}</p>}
        {title.media_type === "movie" && title.youtube_trailer_id && (
          <div>
            <TrailerButton youtubeId={title.youtube_trailer_id} />
          </div>
        )}
        <TitleFacts title={title} />
        {title.seasons && title.seasons.length > 0 && <Seasons title={title} libraryId={libraryId} />}
        {title.cast.length > 0 && (
          <Row title="Cast">
            <div className="-mx-1 flex gap-3 overflow-x-auto px-1 pb-1">
              {title.cast.map((c) => (
                <div key={`${c.name}-${c.character}`} className="flex w-20 shrink-0 flex-col items-center gap-1.5 text-center">
                  <div className="size-16 overflow-hidden rounded-full bg-muted ring-1 ring-border">
                    {c.profile_path && <img src={tmdbImage(c.profile_path, "w185")} alt="" loading="lazy" className="size-full object-cover" />}
                  </div>
                  <span className="line-clamp-2 text-[11px] leading-tight font-medium">{c.name}</span>
                  {c.character && <span className="line-clamp-1 text-[10px] text-muted-foreground">{c.character}</span>}
                </div>
              ))}
            </div>
          </Row>
        )}
        {!askedSimilar ? (
          <div>
            <FindSimilarButton onClick={findSimilar} />
          </div>
        ) : findingSimilar ? (
          <Row title="Similar">
            <div className="-mx-1 flex gap-3 overflow-hidden px-1 pb-1">
              {Array.from({ length: 4 }).map((_, i) => (
                <Skeleton key={i} className="aspect-[2/3] w-[126px] shrink-0" />
              ))}
            </div>
          </Row>
        ) : similarError ? (
          <Row title="Similar">
            <p className="text-sm text-destructive">{errorMessage(similarError)}</p>
          </Row>
        ) : related.length === 0 ? (
          <Row title="Similar">
            <p className="text-sm text-muted-foreground">Nothing similar found</p>
          </Row>
        ) : (
          <Row title="Similar">
            <div data-scroll-row className="-mx-1 flex gap-3 overflow-x-auto px-1 pb-1">
              {related.map((r) => (
                <div
                  key={r.tmdb_id}
                  role="button"
                  tabIndex={0}
                  onClick={() => onOpen(r.tmdb_id)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      onOpen(r.tmdb_id);
                    }
                  }}
                  className="group flex w-[126px] shrink-0 cursor-pointer flex-col gap-1 text-center"
                >
                  <PosterFrame
                    className="mb-0.5"
                    poster={<Poster path={r.poster_path} title={r.title} mediaType={r.media_type} size="w185" className="w-full" highlight />}
                    marks={
                      <>
                        <MediaMark mediaType={r.media_type} />
                        <OwnershipMarks inLibrary={r.library_id != null} libraryState={r.library_state} availability={r.availability} />
                      </>
                    }
                    info={
                      <InfoButton title={r.title}>
                        <CardDetails title={r} />
                      </InfoButton>
                    }
                  />
                  <span className="line-clamp-2 text-[11px] leading-tight font-medium">{r.title}</span>
                  {r.year > 0 && <span className="text-[10px] text-muted-foreground">{r.year}</span>}
                </div>
              ))}
            </div>
          </Row>
        )}
      </div>
    </>
  );
}

export function TitleDetailSheet({
  mediaType,
  tmdbId,
  onOpen,
  onClose,
  onAdd,
  libraryId,
}: {
  mediaType: MediaType;
  tmdbId: number | null;
  onOpen: (tmdbId: number) => void;
  onClose: () => void;
  onAdd: (title: TitleResource) => void;
  libraryId?: number;
}) {
  const { data, isLoading, error } = useTitleDetails(mediaType, tmdbId);
  return (
    <Sheet open={tmdbId !== null} onOpenChange={(o) => !o && onClose()}>
      <SheetContent side="right" title={data?.title ?? "Title details"} className="w-[min(44rem,100vw)] overflow-y-auto">
        <div className="sticky top-0 z-10 flex justify-between gap-2 border-b bg-sidebar px-4 py-2.5">
          {libraryId ? (
            <Button size="sm" variant="secondary" asChild>
              <Link to={`/${mediaType === "movie" ? "movies" : "tv"}/${libraryId}`}>
                <Library /> In library
              </Link>
            </Button>
          ) : (
            <Button size="sm" disabled={!data} onClick={() => data && onAdd(data)}>
              <Plus /> Add {mediaType === "movie" ? "movie" : "series"}
            </Button>
          )}
          <SheetClose asChild>
            <Button variant="ghost" size="icon-sm" aria-label="Close">
              <X />
            </Button>
          </SheetClose>
        </div>
        {isLoading ? (
          <div className="flex flex-col gap-4 p-6">
            <Skeleton className="h-44 w-full rounded-xl" />
            <Skeleton className="h-6 w-2/3" />
            <Skeleton className="h-24 w-full" />
          </div>
        ) : error ? (
          <p className="p-6 text-sm text-destructive">{errorMessage(error)}</p>
        ) : data ? (
          <Body title={data} onOpen={onOpen} libraryId={libraryId} />
        ) : null}
      </SheetContent>
    </Sheet>
  );
}
