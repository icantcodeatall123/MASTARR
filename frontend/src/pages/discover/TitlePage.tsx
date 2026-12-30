import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, Clock, Film, Loader2, Plus, SearchCheck, Tv } from "lucide-react";
import { useState } from "react";
import { Link, Navigate, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { CertificationBadge, Poster, PosterGlow, RatingBadges, formatRuntime, seriesYears, titleStatusLabel } from "@/components/titles/TitleBits";
import { CastRow, Requests, SimilarRow, TitleFacts, TrailerButton, useTitlePage } from "@/components/titles/TitleSections";
import { GetButton } from "@/components/titles/GetButton";
import { Button } from "@/components/ui/button";
import { Badge, Card, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { tmdbImage } from "@/lib/images";
import { hasPermission, Permission } from "@/lib/permissions";
import { AVAILABILITY, getsDirectly } from "@/lib/requests";
import type { MediaType, Movie, Series, TitlePageData } from "@/lib/types";
import { RequestDialog } from "@/pages/discover/RequestDialog";
import { useMovieDefaults } from "@/pages/movies/MovieDialogs";
import { seriesInput, useSeriesDefaults } from "@/pages/tv/SeriesDialogs";

const SEASON_BADGE: Record<string, { label: string; variant: "success" | "info" | "warning" | "secondary" }> = {
  available: { label: "Available", variant: "success" },
  partially_available: { label: "Partially available", variant: "success" },
  processing: { label: "Processing", variant: "info" },
  pending: { label: "Requested", variant: "warning" },
};

function RequestButton({ title, onRequest }: { title: TitlePageData; onRequest: () => void }) {
  const user = useCurrentUser();
  const info = title.media_info;
  const canRequest = hasPermission(title.media_type === "movie" ? Permission.REQUEST_MOVIE : Permission.REQUEST_TV, user.permissions);
  const direct = getsDirectly(user.permissions, title.media_type);
  if (info.availability === "available") {
    return (
      <Button variant="secondary" disabled>
        <CircleCheck /> Available
      </Button>
    );
  }
  if (!canRequest) return null;
  const seasonsLeft = title.media_type === "tv" && (title.seasons ?? []).some((s) => s.season_number > 0 && s.episode_count > 0 && !info.requested_seasons.includes(s.season_number) && !["available", "partially_available", "processing", "pending"].includes(info.season_status[String(s.season_number)] ?? ""));
  if (title.media_type === "movie" && (info.availability === "requested" || info.availability === "processing")) {
    return (
      <Button variant="secondary" disabled>
        <Clock /> {AVAILABILITY[info.availability].label}
      </Button>
    );
  }
  if (title.media_type === "tv" && !seasonsLeft) {
    return (
      <Button variant="secondary" disabled>
        <Clock /> {direct ? "Every season is on its way" : "Every season is requested"}
      </Button>
    );
  }
  return (
    <GetButton direct={direct} more={title.media_type === "tv" && (!!info.availability || info.requested_seasons.length > 0)} onClick={onRequest} />
  );
}

/** Interactive search from a title page, to pick the release yourself: the title is added with your Add New defaults,
 * without the automatic search, and then its search opens. (A library title's page is its library page.) */
function ChooseReleaseButton({ title }: { title: TitlePageData }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const [movieDefaults] = useMovieDefaults();
  const [seriesDefaults] = useSeriesDefaults();
  const movie = title.media_type === "movie";
  const defaults = movie ? movieDefaults : seriesDefaults;
  const add = useMutation({
    mutationFn: async () => {
      if (movie) {
        const o = movieDefaults;
        const added = await api<Movie>("/movie", {
          body: { tmdb_id: title.tmdb_id, quality_profile_id: o.quality_profile_id, root_folder_path: o.root_folder_path, monitored: o.monitored, minimum_availability: o.minimum_availability, tags: o.tags, search_for_movie: false },
        });
        return `/movies/${added.id}?tab=search`;
      }
      const added = await api<Series>("/series", { body: seriesInput(title.tmdb_id, seriesDefaults, { search_for_missing_episodes: false, search_for_cutoff_unmet_episodes: false }) });
      return `/tv/${added.id}`;
    },
    onSuccess: (path) => {
      for (const key of ["movies", "series", "title", "discover"]) qc.invalidateQueries({ queryKey: [key] });
      toast.success(`${title.title} added`, { description: movie ? "Pick the release you want." : "Use the search button on a season or episode to pick a release." });
      navigate(path);
    },
    onError: (e) => toast.error(`Couldn't add ${title.title}`, { description: errorMessage(e) }),
  });
  return (
    <Button variant="outline" onClick={() => add.mutate()} disabled={add.isPending || !defaults.quality_profile_id || !defaults.root_folder_path}>
      {add.isPending ? <Loader2 className="animate-spin" /> : <SearchCheck />} Choose release
    </Button>
  );
}

export function TitlePage() {
  const params = useParams();
  const mediaType = (params.mediaType === "tv" ? "tv" : "movie") as MediaType;
  const tmdbId = Number(params.tmdbId);
  const user = useCurrentUser();
  const [requesting, setRequesting] = useState(false);
  // an admin opening a library title goes to its library page instead
  const library = useQuery({
    queryKey: ["title", mediaType, tmdbId, "library"],
    queryFn: () => api<{ library_id: number | null }>(`/discover/title/${mediaType}/${tmdbId}/library`),
    enabled: user.is_admin && tmdbId > 0,
  });
  const libraryId = library.data?.library_id;
  const { data: title, isLoading, error } = useTitlePage(mediaType, tmdbId, !user.is_admin || libraryId === null || library.isError);

  if (libraryId) return <Navigate replace to={`/${mediaType === "movie" ? "movies" : "tv"}/${libraryId}`} />;
  if (isLoading || library.isLoading) {
    return (
      <div className="flex gap-5">
        <Skeleton className="aspect-[2/3] w-44 rounded-lg" />
        <div className="flex flex-1 flex-col gap-3">
          <Skeleton className="h-8 w-1/2" />
          <Skeleton className="h-4 w-1/3" />
          <Skeleton className="h-20 w-full" />
        </div>
      </div>
    );
  }
  if (error || !title) {
    return <EmptyState icon={mediaType === "tv" ? Tv : Film} title="Title Not Found" description={error ? errorMessage(error) : undefined} />;
  }

  const info = title.media_info;
  const runtime = formatRuntime(title.runtime);
  const availability = info.availability ? AVAILABILITY[info.availability] : null;

  return (
    <>
      <div className="dark relative isolate -mx-4 -mt-7 mb-8 overflow-hidden bg-tile text-foreground sm:-mx-6 lg:-mx-8">
        <PosterGlow src={tmdbImage(title.poster_path, "w342")} />
        <div className="relative flex flex-col gap-8 px-4 py-10 sm:flex-row sm:px-6 lg:px-8 xl:py-12">
          <Poster path={title.poster_path} title={title.title} mediaType={mediaType} size="w342" className="w-32 self-start shadow-product sm:w-48" />
          <div className="flex min-w-0 flex-1 flex-col gap-3">
            <div>
              <h1 className="text-4xl font-medium tracking-[-0.03em] xl:text-5xl">
                {title.title} {title.year > 0 && <span className="font-light text-muted-foreground">({title.media_type === "tv" ? seriesYears(title) : title.year})</span>}
              </h1>
              {title.quote && <p className="mt-1.5 text-lg text-muted-foreground">“{title.quote}”</p>}
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
                <CertificationBadge value={title.certification} />
                {[runtime, title.genres.slice(0, 4).join(", "), title.media_type === "tv" ? titleStatusLabel(title) : null].filter(Boolean).map((f, i) => (
                  <span key={i} className="after:ml-2 after:content-['·'] last:after:hidden">
                    {f}
                  </span>
                ))}
              </div>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {availability && <Badge variant={availability.badge}>{availability.label}</Badge>}
              <RatingBadges ratings={title.ratings} links={title} />
            </div>
            {title.overview && <p className="max-w-3xl text-sm leading-relaxed text-foreground/90">{title.overview}</p>}
            <div className="flex flex-wrap gap-2">
              <RequestButton title={title} onRequest={() => setRequesting(true)} />
              {user.is_admin && (
                <Button variant="outline" asChild>
                  <Link to={`/${mediaType === "movie" ? "movies" : "tv"}/add?term=tmdb:${tmdbId}`}>
                    <Plus /> Add to library
                  </Link>
                </Button>
              )}
              {mediaType === "movie" && <TrailerButton youtubeId={title.youtube_trailer_id} />}
              {user.is_admin && <ChooseReleaseButton title={title} />}
            </div>
          </div>
          <TitleFacts title={title} placement="side" className="hidden 2xl:flex" />
        </div>
      </div>

      <div className="mb-8 flex flex-col gap-8">
        <TitleFacts title={title} className="2xl:hidden" />

        {mediaType === "tv" && title.seasons && title.seasons.length > 0 && (
          <section className="flex flex-col gap-2.5">
            <h2 className="text-lg font-medium">Seasons</h2>
            <Card className="divide-y overflow-hidden">
              {title.seasons.map((s) => {
                const state = info.requested_seasons.includes(s.season_number) && !["available", "partially_available"].includes(info.season_status[String(s.season_number)] ?? "") ? "pending" : info.season_status[String(s.season_number)];
                const badge = state ? SEASON_BADGE[state] : null;
                return (
                  <div key={s.season_number} className="flex items-center gap-3 px-4 py-2.5 text-sm">
                    <span className="min-w-0 flex-1 font-medium">{s.name ?? `Season ${s.season_number}`}</span>
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {s.episode_count} episode{s.episode_count === 1 ? "" : "s"}
                      {s.air_date ? ` · ${s.air_date.slice(0, 4)}` : ""}
                    </span>
                    {badge && <Badge variant={badge.variant}>{badge.label}</Badge>}
                  </div>
                );
              })}
            </Card>
          </section>
        )}

        <Requests title={title} />

        <CastRow title={title} />
      </div>

      <SimilarRow mediaType={mediaType} tmdbId={tmdbId} />
      <RequestDialog title={title} open={requesting} onOpenChange={setRequesting} />
    </>
  );
}
