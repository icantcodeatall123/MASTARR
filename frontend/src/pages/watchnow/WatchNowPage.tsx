import { useQuery } from "@tanstack/react-query";
import { Clapperboard, Disc3, Heart, Info, Waypoints } from "lucide-react";
import { useState } from "react";
import { Link } from "react-router";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { CutoffMark, InfoButton, LibraryMark, MonitoredMark, PosterFrame } from "@/components/library/PosterBits";
import { CertificationBadge, Poster, TitleMeta, useImdbShown } from "@/components/titles/TitleBits";
import { RowItem, ScrollRow } from "@/components/titles/TitleCard";
import { WatchOnPlexOverlay, watchLink } from "@/components/titles/WatchOnPlex";
import { Button } from "@/components/ui/button";
import { api, errorMessage } from "@/lib/api";
import { MovieMatchDialog, type WatchProfile, runtime } from "./MovieMatch";
import { RouletteDialog } from "./Roulette";
import { SixDegreesDialog } from "./SixDegrees";

interface WatchShelves {
  movies: number;
  on_plex: number;
  unseen: number;
  history: boolean;
  shelves: { id: string; title: string; total: number; movies: WatchProfile[] }[];
}

function WatchCard({ movie }: { movie: WatchProfile }) {
  const imdb = useImdbShown();
  return (
    <RowItem>
      <PosterFrame
        poster={
          <div className="group relative">
            <Link to={`/movies/${movie.id}`} className="block">
              <Poster path={movie.poster_path} title={movie.title} mediaType="movie" size="w342" className="w-full" highlight />
            </Link>
            {watchLink(movie) && <WatchOnPlexOverlay url={watchLink(movie)!.url} title={movie.title} server={watchLink(movie)!.server} />}
          </div>
        }
        marks={
          <>
            {movie.monitored !== undefined && <MonitoredMark monitored={movie.monitored} />}
            <LibraryMark state="downloaded" />
            {movie.cutoff && (
              <CutoffMark
                stopped={movie.cutoff === "stopped"}
                label={movie.cutoff === "stopped" ? "Upgrade search stopped" : "Below cutoff"}
              />
            )}
          </>
        }
        info={
          <InfoButton title={movie.title}>
            <div className="flex flex-col gap-2.5 text-sm">
              <div>
                <div className="flex flex-wrap items-baseline gap-x-2">
                  <span className="font-medium">{movie.title}</span>
                  {movie.year > 0 && <span className="text-muted-foreground">{movie.year}</span>}
                  <CertificationBadge value={movie.certification} />
                </div>
                <div className="mt-0.5 text-xs text-muted-foreground">{[movie.runtime ? runtime(movie.runtime) : null, movie.genres.slice(0, 3).join(", ")].filter(Boolean).join(" · ")}</div>
              </div>
              {(movie.imdb_rating || movie.watched > 0) && (
                <div className="text-xs tabular-nums">{[movie.imdb_rating ? `IMDb ${movie.imdb_rating.toFixed(1)}` : null, movie.watched > 0 ? `Seen ${movie.watched}×` : null].filter(Boolean).join(" · ")}</div>
              )}
              {movie.overview && <p className="text-xs text-foreground/85">{movie.overview}</p>}
            </div>
          </InfoButton>
        }
      />
      <Link to={`/movies/${movie.id}`} className="mt-1.5 block truncate text-sm font-medium hover:text-primary" title={movie.title}>
        {movie.title}
      </Link>
      <TitleMeta year={movie.year} certification={movie.certification} imdb={imdb ? movie.imdb_rating : undefined} />
      <div className="text-xs text-muted-foreground tabular-nums">
        {[movie.runtime ? runtime(movie.runtime) : null, movie.watched > 1 ? `Seen ${movie.watched}×` : null].filter(Boolean).join(" · ")}
      </div>
    </RowItem>
  );
}

/** Library > Watch Now: what to watch tonight from the movies you have. */
export function WatchNowPage() {
  const { data, isLoading, error } = useQuery({ queryKey: ["watchnow"], queryFn: () => api<WatchShelves>("/watchnow") });
  const [match, setMatch] = useState(false);
  const [wheel, setWheel] = useState(false);
  const [degrees, setDegrees] = useState(false);
  return (
    <>
      <PageHeader
        title="Watch Now"
        actions={
          <>
            <Button variant="outline" onClick={() => setMatch(true)} disabled={!data?.movies}>
              <Heart className="fill-[#ff2d7d] text-[#ff2d7d]" /> Movie Match
            </Button>
            <Button variant="outline" onClick={() => setWheel(true)} disabled={!data?.movies}>
              <Disc3 /> Roulette
            </Button>
            <Button variant="outline" onClick={() => setDegrees(true)} disabled={!data?.movies}>
              <Waypoints /> Six Degrees
            </Button>
          </>
        }
      />
      {error ? (
        <EmptyState icon={Clapperboard} title="Couldn't Load Your Movies" description={errorMessage(error)} />
      ) : !isLoading && !data?.movies ? (
        <EmptyState icon={Clapperboard} title="No Movies to Watch Yet" />
      ) : (
        <>
          {data && data.on_plex === 0 && (
            <p className="mb-4 flex items-center gap-2 rounded-lg bg-muted px-4 py-2.5 text-sm text-muted-foreground">
              <Info className="size-4 shrink-0" /> To open movies on Plex, choose your server in{" "}
              <Link to="/settings/plex" className="font-medium text-primary hover:underline">
                Settings › Plex
              </Link>
              .
            </p>
          )}
          {isLoading
            ? null
            : data?.shelves.map((shelf) => (
                <ScrollRow key={shelf.id} title={shelf.title}>
                  {shelf.movies.map((m) => (
                    <WatchCard key={m.id} movie={m} />
                  ))}
                </ScrollRow>
              ))}
        </>
      )}
      <MovieMatchDialog open={match} onOpenChange={setMatch} />
      <RouletteDialog open={wheel} onOpenChange={setWheel} />
      <SixDegreesDialog open={degrees} onOpenChange={setDegrees} />
    </>
  );
}
