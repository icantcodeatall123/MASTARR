import { useQuery } from "@tanstack/react-query";
import { FileSearch, SearchX } from "lucide-react";
import { MediaTabs } from "@/components/library/MediaTabs";
import { type ReactNode, useDeferredValue, useState } from "react";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, Skeleton } from "@/components/ui/misc";
import { api } from "@/lib/api";
import type { MediaType, ParseResult } from "@/lib/types";

const EXAMPLES: Record<MediaType, string[]> = {
  movie: ["The.Movie.from.U.N.C.L.E.2015.1080p.BluRay.x264-SPARKS", "Movie.Title.2018.REPACK.2160p.UHD.BluRay.REMUX.HDR.HEVC.Atmos-GROUP"],
  tv: ["Series.Title.S01E05.720p.HDTV.x264-DIMENSION", "[SubGroup] Series Title - 12 [1080p][ABCD1234].mkv"],
};

function Field({ label, value }: { label: string; value: ReactNode }) {
  return (
    <div className="flex flex-col gap-0.5">
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="text-sm font-medium break-words">{value === null || value === undefined || value === "" ? <span className="text-muted-foreground">—</span> : value}</dd>
    </div>
  );
}

function list(values: unknown[] | undefined | null): string {
  return values && values.length ? values.join(", ") : "";
}

export function ParserPage() {
  const [mediaType, setMediaType] = useState<MediaType>("movie");
  const [title, setTitle] = useState("");
  const deferred = useDeferredValue(title.trim());
  const { data, isFetching } = useQuery({
    queryKey: ["parse", mediaType, deferred],
    queryFn: () => api<ParseResult>(`/parse?media_type=${mediaType}&title=${encodeURIComponent(deferred)}`),
    enabled: deferred.length > 0,
    staleTime: Infinity,
  });
  const p = data?.parsed;
  const quality = p?.quality;

  return (
    <>
      <PageHeader title="Parser" />
      <div className="mb-4 flex flex-col gap-3 sm:flex-row">
        <MediaTabs value={mediaType} onChange={setMediaType} />
        <Input
          autoFocus
          placeholder="Paste a release title…"
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          className="tabular-nums text-[13px]"
          aria-label="Release title"
        />
      </div>
      <div className="mb-6 flex flex-wrap gap-2 text-xs">
        <span className="text-muted-foreground">Try:</span>
        {EXAMPLES[mediaType].map((ex) => (
          <button key={ex} type="button" onClick={() => setTitle(ex)} className="max-w-full truncate rounded-md bg-muted px-2 py-0.5 tabular-nums hover:bg-accent">
            {ex}
          </button>
        ))}
      </div>

      {!deferred ? (
        <EmptyState icon={FileSearch} title="Paste a Title to Parse" />
      ) : isFetching && !data ? (
        <Skeleton className="h-48 w-full rounded-xl" />
      ) : !p ? (
        <EmptyState icon={SearchX} title="Couldn't Parse That Title" />
      ) : (
        <Card>
          <CardContent className="flex flex-col gap-6">
            <div className="flex flex-wrap items-center gap-2">
              <h2 className="text-xl font-medium">
                {String(mediaType === "movie" ? p.primary_movie_title : p.series_title)}
              </h2>
              {quality && <Badge>{quality.quality.name}</Badge>}
              {quality && quality.revision.version > 1 && <Badge variant="info">v{quality.revision.version}{quality.revision.is_repack ? " repack" : ""}</Badge>}
              {quality && quality.revision.real > 0 && <Badge variant="warning">REAL</Badge>}
            </div>
            <dl className="grid grid-cols-1 gap-x-6 gap-y-4 sm:grid-cols-2 lg:grid-cols-3">
              {mediaType === "movie" ? (
                <>
                  <Field label="Year" value={p.year || ""} />
                  <Field label="Edition" value={p.edition as string} />
                  <Field label="Alternative titles" value={list((p.movie_titles as string[] | undefined)?.slice(1))} />
                  <Field label="IMDb ID" value={p.imdb_id as string} />
                  <Field label="TMDB ID" value={(p.tmdb_id as number) || ""} />
                  <Field label="Hardcoded subs" value={p.hardcoded_subs as string} />
                </>
              ) : (
                <>
                  <Field label="Seasons" value={list(p.season_numbers as number[])} />
                  <Field label="Episodes" value={list(p.episode_numbers as number[])} />
                  <Field label="Absolute episodes" value={list(p.absolute_episode_numbers as number[])} />
                  <Field label="Air date" value={p.air_date as string} />
                  <Field label="Release type" value={p.release_type as string} />
                  <Field
                    label="Flags"
                    value={[p.full_season && "Full season", p.is_partial_season && "Partial season", p.special && "Special", p.is_mini_series && "Mini-series", p.is_season_extra && "Extras"]
                      .filter(Boolean)
                      .join(", ")}
                  />
                </>
              )}
              <Field label="Release group" value={p.release_group as string} />
              <Field label="Languages" value={list((p.languages as { name: string }[] | undefined)?.map((l) => l.name))} />
              <Field label="Release hash" value={p.release_hash as string} />
              <Field label="Quality source" value={quality ? `${quality.quality.source} · ${quality.quality.resolution || "?"}p${quality.quality.modifier !== "none" ? ` · ${quality.quality.modifier}` : ""}` : ""} />
            </dl>
          </CardContent>
        </Card>
      )}
    </>
  );
}
