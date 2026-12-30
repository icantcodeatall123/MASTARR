import { useQueryClient } from "@tanstack/react-query";
import { Plus } from "lucide-react";
import { type ReactNode, useMemo, useState } from "react";
import { SelectionBar, SelectModeButton, useSelection } from "@/components/library/Selection";
import type { CardSelect } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { useCurrentUser } from "@/lib/auth";
import type { DiscoverCard, TitleResource } from "@/lib/types";
import { AddMovieDialog } from "@/pages/movies/MovieDialogs";
import { AddSeriesDialog } from "@/pages/tv/SeriesDialogs";

const cardKey = (c: DiscoverCard) => `${c.media_type}-${c.tmdb_id}`;

/** A Discover card as the add dialogs take a title (they need its id, title and year). */
function asTitle(c: DiscoverCard): TitleResource {
  return {
    media_type: c.media_type,
    tmdb_id: c.tmdb_id,
    imdb_id: null,
    title: c.title,
    original_title: null,
    year: c.year,
    overview: c.overview,
    status: null,
    runtime: 0,
    genres: [],
    certification: c.certification,
    ratings: { imdb: null, tmdb: null },
    popularity: null,
    poster_path: c.poster_path,
    backdrop_path: c.backdrop_path,
  };
}

/** Picking titles on a page of cards (Discover's See all, a studio's or a person's titles) and adding them to the
 * library together, for admins: `button` goes in the page's header, `select(card)` on each card, `bar` at the end of
 * the page. The add dialogs take one set of settings for all of them or each title its own; movies first, then series. */
export function useAddSelected(cards: DiscoverCard[]): { button: ReactNode; select: (card: DiscoverCard) => CardSelect | undefined; bar: ReactNode } {
  const admin = useCurrentUser().is_admin;
  const addable = useMemo(() => cards.filter((c) => c.library_id == null).map(cardKey), [cards]);
  const selection = useSelection<string>(addable);
  const [adding, setAdding] = useState<{ step: "movie" | "tv"; movies: TitleResource[]; series: TitleResource[] } | null>(null);
  const qc = useQueryClient();
  const start = () => {
    const picked = cards.filter((c) => selection.has(cardKey(c))).map(asTitle);
    const movies = picked.filter((t) => t.media_type === "movie");
    const series = picked.filter((t) => t.media_type === "tv");
    setAdding({ step: movies.length ? "movie" : "tv", movies, series });
  };
  const next = () =>
    setAdding((a) => {
      if (a?.step === "movie" && a.series.length) return { ...a, step: "tv" };
      selection.stop();
      // the cards learn they're in the library now
      void qc.invalidateQueries({ queryKey: ["discover"] });
      void qc.invalidateQueries({ queryKey: ["people"] });
      return null;
    });
  return {
    button: admin && addable.length > 0 ? <SelectModeButton selection={selection} /> : null,
    select: (c) => (selection.active ? { selected: selection.has(cardKey(c)), disabled: c.library_id != null, onToggle: (range) => selection.toggle(cardKey(c), range) } : undefined),
    bar: (
      <>
        <SelectionBar selection={selection} total={addable.length}>
          <Button size="sm" disabled={selection.ids.length === 0} onClick={start}>
            <Plus /> Add to library
          </Button>
        </SelectionBar>
        {adding?.step === "movie" && <AddMovieDialog titles={adding.movies} onOpenChange={(open) => !open && next()} />}
        {adding?.step === "tv" && <AddSeriesDialog titles={adding.series} onOpenChange={(open) => !open && next()} />}
      </>
    ),
  };
}
