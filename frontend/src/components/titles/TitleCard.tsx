import { ChevronLeft, ChevronRight } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { CinemaMark, InfoButton, MediaMark, OwnershipMarks, PosterFrame, TRAY_HEIGHT } from "@/components/library/PosterBits";
import { SelectMark } from "@/components/library/Selection";
import { CertificationBadge, Poster, TitleMeta, useImdbShown } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/misc";
import { useCurrentUser } from "@/lib/auth";
import { firstHomeRelease, homeReleaseLine } from "@/lib/movies";
import { AVAILABILITY } from "@/lib/requests";
import type { DiscoverCard, MediaType } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Where a title's card goes: an admin goes straight to a library title's library page, anyone else to its title page. */
export function titlePath(title: { media_type: MediaType; tmdb_id: number; library_id?: number | null }, admin: boolean): string {
  return admin && title.library_id ? `/${title.media_type === "movie" ? "movies" : "tv"}/${title.library_id}` : `/title/${title.media_type}/${title.tmdb_id}`;
}

/** A title's page to link to: its library page (admins) or its title page. */
export interface MediaLinkTarget {
  media_type: MediaType;
  tmdb_id: number;
  library_id?: number | null;
}

/** A poster or name that stands for a movie or show, as a link to its page; as it is when there's no page to go to
 * (music, or a title Mastarr can't place). */
export function MediaLink({ link, className, title, children }: { link: MediaLinkTarget | null | undefined; className?: string; title?: string; children: ReactNode }) {
  const admin = useCurrentUser().is_admin;
  if (!link) {
    return (
      <span className={className} title={title}>
        {children}
      </span>
    );
  }
  return (
    <Link to={titlePath(link, admin)} className={cn("hover:text-primary", className)} title={title}>
      {children}
    </Link>
  );
}

/** What a card's info button shows for a title you may not have: the name, year and rating, where it stands (in your
 * library, its availability, in theaters, not out yet), its scores and the overview. */
export function CardDetails({ title }: { title: DiscoverCard }) {
  const status = title.library_id
    ? "In your library"
    : title.availability
      ? AVAILABILITY[title.availability].label
      : title.in_cinemas
        ? "In theaters"
        : !title.released
          ? "Not out yet"
          : null;
  const scores = [
    title.tmdb_rating ? `TMDB ${title.tmdb_rating.toFixed(1)}` : null,
    title.imdb_rating ? `IMDb ${title.imdb_rating.toFixed(1)}${title.imdb_votes ? ` (${title.imdb_votes.toLocaleString()} votes)` : ""}` : null,
  ].filter(Boolean);
  return (
    <div className="flex flex-col gap-2.5 text-sm">
      <div>
        <div className="flex flex-wrap items-baseline gap-x-2">
          <span className="font-medium">{title.title}</span>
          {title.year > 0 && <span className="text-muted-foreground">{title.year}</span>}
          <CertificationBadge value={title.certification} />
        </div>
        <div className="mt-0.5 text-xs text-muted-foreground">{[title.media_type === "movie" ? "Movie" : "Series", status].filter(Boolean).join(" · ")}</div>
      </div>
      {scores.length > 0 && <div className="text-xs tabular-nums">{scores.join(" · ")}</div>}
      {title.overview && <p className="text-xs text-foreground/85">{title.overview}</p>}
    </div>
  );
}

/** A poster card (Discover, Similar, people's credits): the poster, the tray under it with the media type, a mark on
 * the ones in your library, their availability and popcorn for movies in cinemas (`marks` adds more), then the title
 * and year and content rating (IMDb's rating too when the poster options turn it on). `extra` goes under that line (a
 * date on Downloading Soon, a role on a person's page). */
/** A card in select mode (a Discover grid's): a click picks it (shift: everything from the last one picked), and one
 * already in the library can't be picked. */
export interface CardSelect {
  selected: boolean;
  disabled?: boolean;
  onToggle: (range: boolean) => void;
}

export function TitleCard({ title, className, extra, marks, bare, select }: { title: DiscoverCard; className?: string; extra?: ReactNode; marks?: ReactNode; bare?: boolean; select?: CardSelect }) {
  const admin = useCurrentUser().is_admin;
  const imdb = useImdbShown();
  const poster = (
    <Poster path={title.poster_path} title={title.title} mediaType={title.media_type} size="w342" className="w-full" highlight={!select}>
      {select && !select.disabled && <SelectMark selected={select.selected} />}
    </Poster>
  );
  const body = (
    <>
      {/* bare: the Blockbusters marquee, the one place a poster goes without its tray */}
      {bare ? poster : <PosterFrame
        poster={poster}
        marks={
          <>
            <MediaMark mediaType={title.media_type} />
            <OwnershipMarks inLibrary={title.library_id != null} libraryState={title.library_state} availability={title.availability} />
            {title.in_cinemas && <CinemaMark />}
            {marks}
          </>
        }
        info={
          <InfoButton title={title.title}>
            <CardDetails title={title} />
          </InfoButton>
        }
      />}
      <div
        className={cn(
          "mt-1.5 truncate",
          !select && "group-hover:text-primary",
          // on the marquee the title is billed in its lettering, small
          bare ? "font-marquee text-[20px] leading-tight tracking-[0.04em] uppercase" : "text-sm font-medium",
        )}
        title={title.title}
      >
        {title.title}
      </div>
      <TitleMeta year={title.year} endYear={title.end_year} certification={title.certification} imdb={imdb ? title.imdb_rating : undefined} />
      {/* a movie not out to download yet (in or coming to theaters): when it will be */}
      {title.media_type === "movie" && !title.released && !bare && (
        <p className="mt-0.5 truncate text-xs text-muted-foreground tabular-nums">{homeReleaseLine(firstHomeRelease(title.digital_release, title.physical_release))}</p>
      )}
      {extra}
    </>
  );
  if (!select) {
    return (
      <Link to={titlePath(title, admin)} className={cn("group block rounded-md text-center", className)}>
        {body}
      </Link>
    );
  }
  return (
    // a div, so the tray's info button isn't a button inside a button
    <div
      role="button"
      tabIndex={select.disabled ? -1 : 0}
      aria-pressed={select.selected}
      aria-disabled={select.disabled || undefined}
      aria-label={`Select ${title.title}`}
      onClick={(e) => !select.disabled && !(e.target as HTMLElement).closest("button,a") && select.onToggle(e.shiftKey)}
      onKeyDown={(e) => {
        if (!select.disabled && (e.key === "Enter" || e.key === " ")) {
          e.preventDefault();
          select.onToggle(e.shiftKey);
        }
      }}
      className={cn("group block rounded-md text-center select-none", select.disabled ? "opacity-40" : "cursor-pointer", className)}
    >
      {body}
    </div>
  );
}

/** Posters everywhere are this wide; a wider window shows more of them, never bigger ones (the library grids offer
 * smaller and larger ones). */
export const POSTER_WIDTH = 156;
const POSTER_HEIGHT = POSTER_WIDTH * 1.5;

/** A poster card: the poster, with its tray along the bottom. */
export const CARD_WIDTH = POSTER_WIDTH;

/** px under a card's poster: the title (with the gap above it) and the year line. */
export const CARD_TEXT_HEIGHT = 6 + 20 + 16;

/** A card placeholder the size of a `TitleCard` (`posterWidth`: its poster's). */
export function CardSkeleton({ posterWidth = POSTER_WIDTH }: { posterWidth?: number }) {
  return (
    <div className="shrink-0" style={{ width: posterWidth }}>
      <div className="flex flex-col">
        <Skeleton className="aspect-[2/3] w-full rounded-b-none" />
        <Skeleton className="w-full rounded-t-none" style={{ height: TRAY_HEIGHT }} />
      </div>
      <Skeleton className="mx-auto mt-2 h-3.5 w-3/4" />
      <Skeleton className="mx-auto mt-1.5 h-3 w-1/2" />
    </div>
  );
}
const FADE = 48; // px of fade where the row cuts a card off

/** A horizontally scrolling row within the page's margins: the cards it cuts off fade into the background, and its
 * arrows sit in the margins on the far left and right, centerd on the artwork (`mediaHeight`). */
export function ScrollRow({
  title,
  action,
  children,
  loading,
  mediaHeight = POSTER_HEIGHT + TRAY_HEIGHT,
  className,
}: {
  title?: ReactNode;
  action?: ReactNode;
  children: ReactNode;
  loading?: boolean;
  mediaHeight?: number;
  className?: string;
}) {
  const ref = useRef<HTMLDivElement>(null);
  // whether there is more of the row past its left and right edges
  const [more, setMore] = useState({ left: false, right: false });
  const measure = useCallback(() => {
    const el = ref.current;
    if (!el) return;
    const left = el.scrollLeft > 1;
    const right = el.scrollLeft + el.clientWidth < el.scrollWidth - 1;
    setMore((prev) => (prev.left === left && prev.right === right ? prev : { left, right }));
  }, []);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.addEventListener("scroll", measure, { passive: true });
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => {
      el.removeEventListener("scroll", measure);
      observer.disconnect();
    };
  }, [measure]);
  useEffect(measure, [children, loading, measure]);
  const scroll = (dir: number) => ref.current?.scrollBy({ left: dir * (ref.current.clientWidth - 2 * FADE), behavior: "smooth" });
  const mask = `linear-gradient(to right, ${more.left ? `transparent, #000 ${FADE}px` : "#000, #000"}, ${more.right ? `#000 calc(100% - ${FADE}px), transparent` : "#000"})`;
  // in the page's side margins (24px, 32px from lg: AppShell's main padding); the row stops short on the right so its
  // arrow stays clear of the page's scroll bar, overlay scroll bars included
  const arrow = "absolute z-10 size-7 -translate-y-1/2 disabled:opacity-0";
  return (
    <section className={cn("mb-8", className)}>
      {(title || action) && (
        <div className="mb-3 flex items-center gap-2">
          {title && <h2 className="text-lg font-medium">{title}</h2>}
          {action}
        </div>
      )}
      <div className="relative mr-3 lg:mr-4">
        <div
          ref={ref}
          data-scroll-row
          className="flex snap-x gap-3 overflow-x-auto pb-2 scrollbar-none"
          style={{ maskImage: mask, WebkitMaskImage: mask }}
        >
          {loading ? Array.from({ length: 12 }).map((_, i) => <CardSkeleton key={i} />) : children}
        </div>
        <Button variant="ghost" size="icon-sm" className={cn(arrow, "-left-5 lg:-left-[27px]")} style={{ top: mediaHeight / 2 }} disabled={!more.left} onClick={() => scroll(-1)} aria-label="Scroll left">
          <ChevronLeft />
        </Button>
        <Button variant="ghost" size="icon-sm" className={cn(arrow, "-right-5 lg:-right-[27px]")} style={{ top: mediaHeight / 2 }} disabled={!more.right} onClick={() => scroll(1)} aria-label="Scroll right">
          <ChevronRight />
        </Button>
      </div>
    </section>
  );
}

export function RowItem({ children }: { children: ReactNode }) {
  return (
    <div className="shrink-0 snap-start text-center" style={{ width: CARD_WIDTH }}>
      {children}
    </div>
  );
}
