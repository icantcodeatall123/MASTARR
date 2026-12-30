import { ArrowUpRight, Film, Star, Tv } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Tooltip } from "@/components/ui/menus";
import { tmdbImage, type TmdbImageSize } from "@/lib/images";
import { homeReleaseLine, releaseState } from "@/lib/movies";
import { usePreference, usePreferenceValue } from "@/lib/preferences";
import type { MediaType, TitleResource } from "@/lib/types";
import { cn } from "@/lib/utils";

const compact = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });

export function formatVotes(votes: number | null | undefined): string {
  return votes ? compact.format(votes) : "0";
}

export function formatRuntime(minutes: number | null | undefined): string | null {
  if (!minutes) return null;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return h ? `${h}h ${String(m).padStart(2, "0")}m` : `${m}m`;
}

/** A poster through the image cache, with a typed placeholder while missing. `children` are overlays (badges, the
 * library bar, the select mark), clipped to the poster's corners. `image` (a poster made in Library > Posters) is shown
 * instead of TMDB's, which comes back if it can't be loaded. */
export function Poster({
  path,
  title,
  mediaType,
  size = "w342",
  className,
  highlight = false,
  image,
  children,
}: {
  path: string | null | undefined;
  title: string;
  mediaType: MediaType;
  size?: TmdbImageSize;
  className?: string;
  /** A blue edge while the surrounding `group` link or button is hovered or focused. It's drawn inside the poster, so
   * scrolling rows and grids never cut it off. */
  highlight?: boolean;
  image?: string | null;
  children?: ReactNode;
}) {
  const [failed, setFailed] = useState(false);
  const [imageFailed, setImageFailed] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const own = image && !imageFailed ? image : null;
  const src = own ?? tmdbImage(path, size);
  const Icon = mediaType === "tv" ? Tv : Film;
  return (
    <div className={cn("relative aspect-[2/3] shrink-0 overflow-hidden rounded-md bg-muted ring-1 ring-border", className)}>
      {src && !failed ? (
        <img
          src={src}
          alt={`${title} poster`}
          loading="lazy"
          decoding="async"
          onLoad={() => setLoaded(true)}
          onError={() => (own ? setImageFailed(true) : setFailed(true))}
          className={cn("size-full object-cover transition-opacity duration-200", loaded ? "opacity-100" : "opacity-0")}
          ref={(el) => {
            // already decoded (the browser's cache): no fade
            if (el?.complete && el.naturalWidth > 0 && !loaded) setLoaded(true);
          }}
        />
      ) : (
        <div className="flex size-full flex-col items-center justify-center gap-1.5 p-2 text-center text-muted-foreground">
          <Icon className="size-6 opacity-60" />
          <span className="line-clamp-3 text-[10px] leading-tight font-medium">{title}</span>
        </div>
      )}
      {highlight && (
        <span
          aria-hidden
          className="pointer-events-none absolute inset-0 rounded-[inherit] opacity-0 ring-2 ring-primary/70 ring-inset transition-opacity group-hover:opacity-100 group-focus-visible:opacity-100"
        />
      )}
      {children}
    </div>
  );
}

// IMDb's rating on the year line under every poster card: off until it's turned on in the Movies or TV poster options
const SHOW_IMDB = "posters.imdb";
const isBoolean = (v: unknown): v is boolean => typeof v === "boolean";

/** The poster options' IMDb switch. */
export function useShowImdb(): [boolean, (on: boolean) => void] {
  return usePreference<boolean>(SHOW_IMDB, false, isBoolean);
}

/** Whether poster cards show IMDb's rating (read only, for the cards themselves). */
export function useImdbShown(): boolean {
  return usePreferenceValue<boolean>(SHOW_IMDB, false, isBoolean);
}

/** Under a poster card's title: the year, the content rating, then IMDb (and TMDB when asked for), on one line. */
export function TitleMeta({
  year,
  endYear,
  certification,
  imdb,
  tmdb,
  className,
}: {
  year: number;
  /** An ended series' last year: "2004–2009" (a series that ended the year it began keeps its one year). */
  endYear?: number | null;
  certification: string | null | undefined;
  imdb: number | null | undefined;
  tmdb?: number | null;
  className?: string;
}) {
  // one line: what doesn't fit wraps onto a second line the card never shows, so nothing is cut in half
  return (
    <div className={cn("flex h-4 flex-wrap items-center justify-center gap-x-1.5 overflow-hidden text-xs whitespace-nowrap text-muted-foreground tabular-nums", className)}>
      <span>{year ? (endYear && endYear > year ? `${year}–${endYear}` : year) : "TBA"}</span>
      <CertificationBadge value={certification} className="h-4 shrink-0 px-1 text-[10px]" />
      {imdb != null && (
        <span className="inline-flex items-center gap-1">
          <span className="rounded-[3px] bg-[#f5c518] px-1 text-[9px] leading-3.5 font-semibold text-black">IMDb</span>
          {imdb.toFixed(1)}
        </span>
      )}
      {tmdb != null && (
        <span className="inline-flex items-center gap-0.5">
          <Star className="size-3 fill-info text-info" />
          {tmdb.toFixed(1)}
        </span>
      )}
    </div>
  );
}

export function CertificationBadge({ value, className }: { value: string | null | undefined; className?: string }) {
  if (!value) return null;
  return (
    <span className={cn("inline-flex h-5 items-center rounded-sm border border-foreground/30 px-1.5 text-[11px] font-medium text-foreground/90", className)}>
      {value}
    </span>
  );
}

/** Where a title's ratings link to: its IMDb and TMDB pages (and TheTVDB's for a series). */
export interface RatingLinks {
  media_type: MediaType;
  tmdb_id: number;
  imdb_id?: string | null;
  tvdb_id?: number | null;
}

const PILL = "inline-flex h-6 items-center gap-1 rounded-md px-2.5 text-xs font-medium text-foreground";

/** A rating pill; with `href` it opens that site's page in a new tab, the arrow saying so. */
function RatingPill({ href, tooltip, className, children }: { href: string | null; tooltip?: string; className: string; children: ReactNode }) {
  const pill = href ? (
    <a href={href} target="_blank" rel="noreferrer" className={cn(PILL, "group transition-colors", className)}>
      {children}
      <ArrowUpRight className="size-3 text-muted-foreground transition-transform group-hover:translate-x-px group-hover:-translate-y-px group-hover:text-foreground" />
    </a>
  ) : (
    <span className={cn(PILL, "cursor-default", className)}>{children}</span>
  );
  return tooltip ? <Tooltip content={tooltip}>{pill}</Tooltip> : pill;
}

const IMDB_MARK = <span className="mr-0.5 rounded-[3px] bg-[#f5c518] px-1 text-[10px] leading-4 font-semibold text-black">IMDb</span>;

/** IMDb rating with votes, then TMDB (spec: rating badges, IMDb with votes, TMDB). With `links` each opens its site's
 * page, and a site without a rating (or TheTVDB) still gets a pill to open it. */
export function RatingBadges({ ratings, links, className }: { ratings: TitleResource["ratings"]; links?: RatingLinks; className?: string }) {
  const imdb = ratings.imdb?.value != null ? { value: ratings.imdb.value, votes: ratings.imdb.votes } : null;
  const tmdb = ratings.tmdb?.value != null ? { value: ratings.tmdb.value, votes: ratings.tmdb.votes } : null;
  const imdbHref = links?.imdb_id ? `https://www.imdb.com/title/${links.imdb_id}/` : null;
  const tmdbHref = links ? `https://www.themoviedb.org/${links.media_type === "movie" ? "movie" : "tv"}/${links.tmdb_id}` : null;
  const tvdbHref = links?.tvdb_id ? `https://thetvdb.com/dereferrer/series/${links.tvdb_id}` : null;
  if (!imdb && !tmdb && !links) return <span className={cn("text-xs text-muted-foreground", className)}>No ratings yet</span>;
  return (
    <div className={cn("flex flex-wrap items-center gap-2", className)}>
      {imdb ? (
        <RatingPill href={imdbHref} tooltip={`IMDb ${imdb.value.toFixed(1)} from ${(imdb.votes ?? 0).toLocaleString()} votes`} className={cn("bg-[#f5c518]/15", imdbHref && "hover:bg-[#f5c518]/30")}>
          {IMDB_MARK}
          {imdb.value.toFixed(1)}
          <span className="font-normal text-muted-foreground">{formatVotes(imdb.votes)}</span>
        </RatingPill>
      ) : (
        imdbHref && (
          <RatingPill href={imdbHref} className="bg-[#f5c518]/15 hover:bg-[#f5c518]/30">
            {IMDB_MARK}
          </RatingPill>
        )
      )}
      {tmdb ? (
        <RatingPill href={tmdbHref} tooltip={`TMDB ${tmdb.value.toFixed(1)} from ${(tmdb.votes ?? 0).toLocaleString()} votes`} className={cn("bg-info/12", tmdbHref && "hover:bg-info/25")}>
          <Star className="size-3 fill-info text-info" />
          {tmdb.value.toFixed(1)}
          <span className="font-normal text-muted-foreground">TMDB</span>
        </RatingPill>
      ) : (
        tmdbHref && (
          <RatingPill href={tmdbHref} className="bg-info/12 hover:bg-info/25">
            TMDB
          </RatingPill>
        )
      )}
      {tvdbHref && (
        <RatingPill href={tvdbHref} className="bg-foreground/8 hover:bg-foreground/15">
          TVDB
        </RatingPill>
      )}
    </div>
  );
}

/** A title header's backdrop: its poster blurred and faded, as Now Playing shows a stream (the header is `relative
 * isolate overflow-hidden`). */
export function PosterGlow({ src }: { src: string | null | undefined }) {
  return src ? <img src={src} alt="" aria-hidden className="absolute inset-0 -z-10 size-full scale-125 object-cover opacity-[0.22] blur-2xl" /> : null;
}

const STATUS_LABEL: Record<string, string> = {
  announced: "Announced",
  inCinemas: "In theaters",
  released: "Streaming or disc",
  tba: "TBA",
  deleted: "Removed from TMDB",
  continuing: "Continuing",
  ended: "Ended",
  upcoming: "Upcoming",
};

export function statusLabel(status: string | null | undefined): string | null {
  return status ? (STATUS_LABEL[status] ?? status) : null;
}

/** A series' years on its own page: "2018–2020" once it has ended in a later year than it began, else its first year
 * (poster cards keep the first year only). */
export function seriesYears(series: { year: number; status: string | null; last_aired?: string | null }): string {
  const end = series.status === "ended" && series.last_aired ? Number(series.last_aired.slice(0, 4)) : 0;
  return end > series.year ? `${series.year}–${end}` : String(series.year);
}

/** A title's status line: for a movie, where it can be watched today (`releaseState`: streaming, disc, in theaters...)
 * and, while it isn't out to download, when it will be; for a series, its status. */
export function titleStatusLabel(
  title: { media_type?: MediaType; status: string | null; in_cinemas?: string | null; digital_release?: string | null; physical_release?: string | null },
  mediaType: MediaType | undefined = title.media_type,
): string | null {
  if (mediaType !== "movie") return statusLabel(title.status);
  const state = releaseState({ status: title.status, in_cinemas: title.in_cinemas ?? null, digital_release: title.digital_release ?? null, physical_release: title.physical_release ?? null });
  return state.waiting ? `${state.label} · ${homeReleaseLine(state.next)}` : state.label;
}
