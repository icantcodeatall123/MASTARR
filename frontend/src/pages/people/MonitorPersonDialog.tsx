import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeClosed, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Checkbox, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { NO_PROFILE, profileFrom, profileValue } from "@/lib/movies";
import { DEPARTMENT_LABELS } from "@/lib/people";
import { useTvProfiles, useTvRootFolders } from "@/lib/tv";
import type { PeoplePreview, PersonMonitor, PersonPageData } from "@/lib/types";
import { formatBytes } from "@/lib/utils";
import { FieldRow, MovieOptionsFields, fieldErrors, useMovieDefaults } from "@/pages/movies/MovieDialogs";

const RATINGS = [
  { value: "", label: "Any rating" },
  { value: "6", label: "6 or more" },
  { value: "7", label: "7 or more" },
  { value: "8", label: "8 or more" },
];

/** Monitor a person or studio (mastarr.people): which credits count, movies and/or series, what they're added with,
 * and filters; a preview says what that adds now. */
export function MonitorPersonDialog({ page, open, onOpenChange }: { page: PersonPageData; open: boolean; onOpenChange: (open: boolean) => void }) {
  const qc = useQueryClient();
  const saved = page.monitor;
  const person = page.kind === "person";
  const [movieOptions, setMovieOptions] = useMovieDefaults();
  const { data: tvRoots } = useTvRootFolders();
  const { data: tvProfiles = [] } = useTvProfiles();
  const [departments, setDepartments] = useState<string[]>([]);
  const [movies, setMovies] = useState(true);
  const [series, setSeries] = useState(false);
  const [tvRoot, setTvRoot] = useState<string | undefined>(undefined);
  const [tvProfile, setTvProfile] = useState<number | null | undefined>(undefined);
  const [minYear, setMinYear] = useState("");
  const [minRating, setMinRating] = useState("");
  const [appearances, setAppearances] = useState(false);

  // opening: the saved options, else their own department and the add defaults
  useEffect(() => {
    if (!open) return;
    setDepartments(saved?.departments.length ? saved.departments : person ? [page.known_for && page.departments.includes(page.known_for) ? page.known_for : (page.departments[0] ?? "Acting")] : ["Production"]);
    setMovies(saved?.movies ?? true);
    setSeries(saved?.series ?? false);
    setTvRoot(saved?.tv_root_folder_path || undefined);
    setTvProfile(saved ? saved.tv_quality_profile_id : undefined);
    setMinYear(saved?.min_year ? String(saved.min_year) : "");
    setMinRating(saved?.min_rating ? String(saved.min_rating) : "");
    setAppearances(saved?.appearances ?? false);
    if (saved)
      setMovieOptions((o) => ({
        ...o,
        quality_profile_id: saved.movie_quality_profile_id,
        root_folder_path: saved.movie_root_folder_path || o.root_folder_path,
        minimum_availability: saved.minimum_availability,
        search_for_movie: saved.search_on_add,
        tags: saved.tags,
      }));
  }, [open, page.tmdb_id]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (tvRoot === undefined && tvRoots?.length) setTvRoot(tvRoots[0].path);
    if (tvProfile === undefined && tvProfiles.length) setTvProfile((tvProfiles.find((p) => p.name === "Any") ?? tvProfiles[0]).id);
  }, [tvRoots, tvProfiles, tvRoot, tvProfile]);

  const filters = { departments, movies, series, min_year: minYear ? Number(minYear) : null, min_rating: minRating ? Number(minRating) : null, appearances };
  const [debounced, setDebounced] = useState(filters);
  useEffect(() => {
    const id = window.setTimeout(() => setDebounced(filters), 350);
    return () => window.clearTimeout(id);
  }, [JSON.stringify(filters)]); // eslint-disable-line react-hooks/exhaustive-deps
  const preview = useQuery({
    queryKey: ["people", page.kind, page.tmdb_id, "preview", debounced],
    queryFn: () => api<PeoplePreview>(`/people/${page.kind}/${page.tmdb_id}/preview`, { body: debounced }),
    enabled: open && (debounced.movies || debounced.series) && debounced.departments.length > 0,
  });

  const save = useMutation({
    mutationFn: (monitored: boolean) =>
      api<PersonMonitor>(`/people/${page.kind}/${page.tmdb_id}`, {
        method: "PUT",
        body: {
          name: page.name,
          image_path: page.image_path,
          monitored,
          departments,
          movies,
          series,
          movie_quality_profile_id: movieOptions.quality_profile_id ?? null,
          movie_root_folder_path: movieOptions.root_folder_path ?? "",
          minimum_availability: movieOptions.minimum_availability,
          tv_quality_profile_id: tvProfile ?? null,
          tv_root_folder_path: tvRoot ?? "",
          search_on_add: movieOptions.search_for_movie,
          tags: movieOptions.tags,
          min_year: filters.min_year,
          min_rating: filters.min_rating,
          appearances,
          add_now: monitored,
        },
      }),
    onSuccess: (_, monitored) => {
      qc.invalidateQueries({ queryKey: ["people"] });
      if (monitored) {
        const adding = preview.data?.to_add ?? 0;
        toast.success(saved?.monitored ? `${page.name} saved` : `Monitoring ${page.name}`, {
          description: adding ? `Adding ${adding === 1 ? "1 title" : `${adding} titles`} now, and new ones as they come out.` : "New titles are added as they come out.",
        });
      } else toast.success(`Stopped monitoring ${page.name}`, { description: "Still following" });
      onOpenChange(false);
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const errors = fieldErrors(save.error);
  const toggleDepartment = (d: string, on: boolean) => setDepartments((list) => (on ? [...list, d] : list.filter((x) => x !== d)));
  const blocked = save.isPending || (!movies && !series) || departments.length === 0 || (movies && !movieOptions.root_folder_path) || (series && !tvRoot);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{saved?.monitored ? `Monitoring ${page.name}` : `Monitor ${page.name}`}</DialogTitle>
        </DialogHeader>

        {person && (
          <section className="flex flex-col gap-2">
            <h3 className="text-sm font-medium">Credits</h3>
            <div className="flex flex-wrap gap-x-5 gap-y-2">
              {page.departments.map((d) => (
                <label key={d} className="flex items-center gap-2 text-sm">
                  <Checkbox checked={departments.includes(d)} onCheckedChange={(on) => toggleDepartment(d, on === true)} />
                  {DEPARTMENT_LABELS[d] ?? d}
                </label>
              ))}
            </div>
            {departments.includes("Acting") && (
              <label className="flex items-center gap-2 text-sm text-muted-foreground">
                <Switch checked={appearances} onCheckedChange={setAppearances} />
                Include cameos, guest parts and appearances as themselves
              </label>
            )}
          </section>
        )}

        <section className="flex flex-col gap-3 border-t pt-4">
          <div className="flex flex-wrap items-center gap-5">
            <label className="flex items-center gap-2 text-sm font-medium">
              <Switch checked={movies} onCheckedChange={setMovies} /> Movies
            </label>
            <label className="flex items-center gap-2 text-sm font-medium">
              <Switch checked={series} onCheckedChange={setSeries} /> Series
            </label>
          </div>
          {movies && <MovieOptionsFields value={movieOptions} onChange={setMovieOptions} errors={{ root_folder_path: errors.movie_root_folder_path, quality_profile_id: errors.movie_quality_profile_id }} showMonitored={false} />}
          {series && (
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
              <FieldRow id="person-tv-root" label="Series root folder" error={errors.tv_root_folder_path}>
                <Select
                  id="person-tv-root"
                  value={tvRoot ?? ""}
                  onValueChange={setTvRoot}
                  options={(tvRoots ?? []).map((r) => ({ value: r.path, label: `${r.path}${r.free_space != null ? ` · ${formatBytes(r.free_space)} free` : ""}` }))}
                  placeholder="Choose a root folder"
                />
              </FieldRow>
              <FieldRow id="person-tv-profile" label="Series quality profile" error={errors.tv_quality_profile_id}>
                <Select
                  id="person-tv-profile"
                  value={profileValue(tvProfile)}
                  onValueChange={(v) => setTvProfile(profileFrom(v))}
                  options={[NO_PROFILE, ...tvProfiles.map((p) => ({ value: String(p.id), label: p.name }))]}
                  placeholder="Choose a profile"
                />
              </FieldRow>
            </div>
          )}
        </section>

        <section className="grid grid-cols-1 gap-4 border-t pt-4 sm:grid-cols-2">
          <FieldRow id="person-year" label="Released from" error={errors.min_year}>
            <Input id="person-year" type="number" inputMode="numeric" min={1870} max={2200} placeholder="Any year" value={minYear} onChange={(e) => setMinYear(e.target.value)} />
          </FieldRow>
          <FieldRow id="person-rating" label="TMDB rating" error={errors.min_rating}>
            <Select id="person-rating" value={minRating} onValueChange={setMinRating} options={RATINGS} />
          </FieldRow>
        </section>

        <section className="rounded-xl bg-muted/60 px-4 py-3">
          {preview.isFetching && !preview.data ? (
            <Skeleton className="h-4 w-56" />
          ) : preview.error ? (
            <p className="text-sm text-destructive">{errorMessage(preview.error)}</p>
          ) : preview.data ? (
            <>
              <p className="text-sm">
                <span className="font-medium">{preview.data.to_add ? `Adds ${preview.data.to_add === 1 ? "1 title" : `${preview.data.to_add} titles`} now` : "Nothing to add right now"}</span>
                <span className="text-muted-foreground">
                  {" "}
                  · {preview.data.in_library} already in your library{preview.isFetching && <Loader2 className="ml-1.5 inline size-3.5 animate-spin" />}
                </span>
              </p>
              {preview.data.titles.length > 0 && (
                <div className="mt-2.5 flex gap-1.5 overflow-x-auto pb-1 scrollbar-none">
                  {preview.data.titles.slice(0, 16).map((t) => (
                    <Poster key={`${t.media_type}-${t.tmdb_id}`} path={t.poster_path} title={`${t.title} (${t.year})`} mediaType={t.media_type} size="w92" className="w-10" />
                  ))}
                </div>
              )}
            </>
          ) : (
            <p className="text-sm text-muted-foreground">Nothing chosen yet.</p>
          )}
        </section>

        <DialogFooter className="items-center">
          <label className="mr-auto flex items-center gap-2 text-sm">
            <Checkbox checked={movieOptions.search_for_movie} onCheckedChange={(on) => setMovieOptions({ ...movieOptions, search_for_movie: on === true })} />
            Search for them when they're added
          </label>
          {saved?.monitored && (
            <Button type="button" variant="ghost" disabled={save.isPending} onClick={() => save.mutate(false)}>
              <EyeClosed /> Stop monitoring
            </Button>
          )}
          <Button type="button" disabled={blocked} onClick={() => save.mutate(true)}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Eye />} {saved?.monitored ? "Save" : "Monitor"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
