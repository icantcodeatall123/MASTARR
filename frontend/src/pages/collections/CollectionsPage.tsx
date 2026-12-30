import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Eye, EyeClosed, Layers, Library, Loader2, Plus, Search, SearchX, X } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { InfoButton, LibraryMark, PosterFrame } from "@/components/library/PosterBits";
import { CARD_WIDTH, CardSkeleton, RowItem, ScrollRow } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Checkbox, Skeleton, Switch } from "@/components/ui/misc";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { CollectionCard, CollectionDetail, CollectionPart, CollectionsOverview, Movie } from "@/lib/types";
import { cn } from "@/lib/utils";
import { fieldErrors, MovieOptionsFields, useMovieDefaults } from "@/pages/movies/MovieDialogs";

type Show = "all" | "missing" | "complete" | "monitored";

/** "Jaws Collection" is "Jaws" on a page called Collections. */
const shortName = (title: string) => title.replace(/\s+collection$/i, "") || title;

function progress(c: CollectionCard): string {
  if (c.total == null) return c.loading ? `${c.in_library} in your library · checking…` : `${c.in_library} in your library`;
  if (c.in_library === 0) return `${c.total} movie${c.total === 1 ? "" : "s"}`;
  return `${c.in_library} of ${c.total} in your library`;
}

/** A monitored collection: a round eye in the tray, after the collection mark. */
function MonitoredMark() {
  const label = "Monitored";
  return (
    <span role="img" aria-label={label} title={label} className="flex size-5 shrink-0 items-center justify-center rounded-full bg-action text-white">
      <Eye className="size-[12.5px]" strokeWidth={2.5} />
    </span>
  );
}

function CollectionMark() {
  return (
    <span role="img" aria-label="Collection" title="Collection" className="flex size-5 shrink-0 items-center justify-center rounded-full bg-foreground/10 text-foreground/75">
      <Layers className="size-[12.5px]" strokeWidth={2.5} />
    </span>
  );
}

/** How many of its movies aren't in the library yet. */
function ToAddMark({ count }: { count: number }) {
  const label = `${count} to add`;
  return (
    <span role="img" aria-label={label} title={label} className="flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-foreground/10 px-1 text-[10px] font-medium text-foreground/80 tabular-nums">
      {count > 99 ? "99+" : count}
    </span>
  );
}

function CollectionTile({ collection, onOpen }: { collection: CollectionCard; onOpen: () => void }) {
  const { total, in_library: have, missing } = collection;
  const complete = total != null && missing === 0 && have > 0;
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          onOpen();
        }
      }}
      className="group block w-full cursor-pointer rounded-md text-center focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none"
    >
      <PosterFrame
        poster={<Poster path={collection.poster_path} title={collection.title} mediaType="movie" size="w342" className="w-full" highlight />}
        marks={
          <>
            <CollectionMark />
            {collection.monitored && <MonitoredMark />}
            {complete ? <LibraryMark state="downloaded" label="Complete" /> : missing ? <ToAddMark count={missing} /> : null}
          </>
        }
        info={
          <InfoButton title={collection.title}>
            <div className="flex flex-col gap-2.5 text-sm">
              <div className="font-medium">{collection.title}</div>
              <dl className="grid grid-cols-[88px_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
                <dt className="text-muted-foreground">Movies</dt>
                <dd className="tabular-nums">{total ?? "—"}</dd>
                <dt className="text-muted-foreground">In library</dt>
                <dd className="tabular-nums">{have}</dd>
                <dt className="text-muted-foreground">Missing</dt>
                <dd className="tabular-nums">{missing ?? "—"}</dd>
                <dt className="text-muted-foreground">Monitored</dt>
                <dd>{collection.monitored ? "Yes" : "No"}</dd>
              </dl>
            </div>
          </InfoButton>
        }
      />
      <div className="mt-1.5 truncate text-sm font-medium group-hover:text-primary" title={collection.title}>
        {shortName(collection.title)}
      </div>
      <div className="truncate text-xs text-muted-foreground tabular-nums">{progress(collection)}</div>
      {total != null && have > 0 && (
        <div className="mt-1.5 h-1 overflow-hidden rounded-full bg-muted" aria-hidden>
          <div className={cn("h-full rounded-full", complete ? "bg-success" : "bg-primary")} style={{ width: `${Math.min(100, (have / Math.max(total, 1)) * 100)}%` }} />
        </div>
      )}
    </div>
  );
}

function GridSkeleton() {
  return (
    <div className="grid justify-between gap-x-3 gap-y-6" style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
      {Array.from({ length: 14 }).map((_, i) => (
        <CardSkeleton key={i} />
      ))}
    </div>
  );
}

export function CollectionsPage() {
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState("");
  const [show, setShow] = useState<Show>("all");
  const { data, isLoading } = useQuery({
    queryKey: ["collections"],
    queryFn: () => api<CollectionsOverview>("/collections"),
    // collections.updated refreshes it as TMDB answers; this is the fallback
    refetchInterval: (q) => (q.state.data?.loading ? 5000 : false),
  });
  const openId = Number(params.get("c")) || null;
  const open = (id: number | null) =>
    setParams(
      (p) => {
        if (id) p.set("c", String(id));
        else p.delete("c");
        return p;
      },
      { replace: id === null },
    );

  const library = data?.library ?? [];
  const counts = useMemo(
    () => ({
      missing: library.filter((c) => (c.missing ?? 0) > 0).length,
      complete: library.filter((c) => c.total != null && c.missing === 0).length,
      monitored: library.filter((c) => c.monitored).length,
    }),
    [library],
  );
  const shown = useMemo(() => {
    const needle = text.trim().toLowerCase();
    return library.filter((c) => {
      if (needle && !c.title.toLowerCase().includes(needle)) return false;
      if (show === "missing") return (c.missing ?? 0) > 0;
      if (show === "complete") return c.total != null && c.missing === 0;
      if (show === "monitored") return c.monitored;
      return true;
    });
  }, [library, text, show]);

  return (
    <>
      <PageHeader
        title="Collections"
       
        actions={data?.loading ? <span className="inline-flex items-center gap-2 text-sm text-muted-foreground"><Loader2 className="size-4 animate-spin" /> Checking TMDB…</span> : null}
      />
      {data?.error && (
        <p className="mb-6 rounded-xl border border-destructive/40 px-4 py-3 text-sm text-destructive">
          TMDB couldn't be reached: {data.error}{" "}
          <Link to="/settings/metadata" className="font-medium underline">
            Settings › Metadata
          </Link>
        </p>
      )}

      {(data?.popular === null || (data?.popular?.length ?? 0) > 0 || isLoading) && (
        <ScrollRow title="Acclaimed Collections to Start" loading={isLoading || data?.popular === null}>
          {data?.popular?.map((c) => (
            <RowItem key={c.tmdb_id}>
              <CollectionTile collection={c} onOpen={() => open(c.tmdb_id)} />
            </RowItem>
          ))}
        </ScrollRow>
      )}

      <section>
        <div className="mb-3 flex flex-wrap items-center gap-3">
          <h2 className="text-lg font-medium">From Your Library</h2>
          {!isLoading && <span className="text-sm text-muted-foreground tabular-nums">{library.length.toLocaleString()}</span>}
          <div className="ml-auto flex flex-wrap items-center gap-3">
            <Tabs value={show} onValueChange={(v) => setShow(v as Show)}>
              <TabsList>
                <TabsTrigger value="all">All</TabsTrigger>
                <TabsTrigger value="missing">Movies to add{counts.missing ? ` · ${counts.missing}` : ""}</TabsTrigger>
                <TabsTrigger value="complete">Complete{counts.complete ? ` · ${counts.complete}` : ""}</TabsTrigger>
                <TabsTrigger value="monitored">Monitored{counts.monitored ? ` · ${counts.monitored}` : ""}</TabsTrigger>
              </TabsList>
            </Tabs>
            <div className="relative w-56">
              <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
              <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Filter by name" aria-label="Filter by name" className="h-8 pr-8 pl-8" />
              {text && (
                <button type="button" onClick={() => setText("")} className="absolute top-1/2 right-2 -translate-y-1/2 rounded-sm p-0.5 text-muted-foreground hover:text-foreground" aria-label="Clear filter">
                  <X className="size-3.5" />
                </button>
              )}
            </div>
          </div>
        </div>
        {isLoading ? (
          <GridSkeleton />
        ) : library.length === 0 ? (
          <EmptyState icon={Library} title="None of Your Movies Are in a Collection" />
        ) : shown.length === 0 ? (
          <EmptyState icon={SearchX} title="No Collections Match" action={<Button variant="outline" onClick={() => { setText(""); setShow("all"); }}>Clear filters</Button>} />
        ) : (
          <div className="grid justify-between gap-x-3 gap-y-6" style={{ gridTemplateColumns: `repeat(auto-fill, ${CARD_WIDTH}px)` }}>
            {shown.map((c) => (
              <CollectionTile key={c.tmdb_id} collection={c} onOpen={() => open(c.tmdb_id)} />
            ))}
          </div>
        )}
      </section>

      <CollectionDialog collectionId={openId} onClose={() => open(null)} />
    </>
  );
}

function partStatus(part: CollectionPart) {
  if (part.library?.has_file) return <Badge variant="success">Downloaded</Badge>;
  if (part.library) return <Badge variant={part.library.monitored ? "destructive" : "secondary"}>{part.library.monitored ? "Missing" : "Unmonitored"}</Badge>;
  if (part.excluded)
    return (
      <Badge variant="secondary" title="Excluded">
        Left out
      </Badge>
    );
  if (!part.released) return <Badge variant="secondary">{part.release_date ? `Out ${new Date(`${part.release_date}T00:00:00`).toLocaleDateString(undefined, { month: "short", day: "numeric", year: "numeric" })}` : "Not released"}</Badge>;
  return null;
}

/** One collection: its movies, which you have, adding the rest with the usual Add New options, and monitoring it
 * (Radarr's collection monitoring): a monitored collection adds its movies itself once they're in cinemas, with these
 * options; the released ones you untick are left out. */
function CollectionDialog({ collectionId, onClose }: { collectionId: number | null; onClose: () => void }) {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({
    queryKey: ["collections", collectionId],
    queryFn: () => api<CollectionDetail>(`/collections/${collectionId}`),
    enabled: collectionId !== null,
  });
  const [options, setOptions, remember] = useMovieDefaults();
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [monitor, setMonitor] = useState(false);
  // released movies you don't have start ticked (unless monitoring leaves them out); ones still to come can be ticked
  // to add them now. A collection set up before opens with its own options.
  useEffect(() => {
    if (!data) return;
    const saved = data.settings;
    setSelected(new Set(data.parts.filter((p) => !p.library && p.released && !p.excluded).map((p) => p.tmdb_id)));
    setMonitor(saved?.monitored ?? false);
    if (saved)
      setOptions((o) => ({
        ...o,
        quality_profile_id: saved.quality_profile_id,
        root_folder_path: saved.root_folder_path || o.root_folder_path,
        minimum_availability: saved.minimum_availability,
        search_for_movie: saved.search_on_add,
        tags: saved.tags,
      }));
  }, [data?.tmdb_id]); // eslint-disable-line react-hooks/exhaustive-deps
  const wasMonitored = data?.settings?.monitored ?? false;
  const addable = data?.parts.filter((p) => !p.library) ?? [];
  const ticked = addable.filter((p) => selected.has(p.tmdb_id));
  // a monitored collection adds its released movies itself; the ones not out yet that you tick are added here
  const toAdd = monitor ? ticked.filter((p) => !p.released) : ticked;
  const leftOut = addable.filter((p) => !selected.has(p.tmdb_id) && (p.released || p.excluded)).map((p) => p.tmdb_id);
  const name = data ? shortName(data.title) : "";

  const save = useMutation({
    mutationFn: async () => {
      if (!data) return { added: [] as Movie[], failed: [] as string[] };
      if (monitor || wasMonitored) {
        await api(`/collections/${data.tmdb_id}`, {
          method: "PUT",
          body: {
            title: data.title,
            monitored: monitor,
            quality_profile_id: options.quality_profile_id ?? null,
            root_folder_path: options.root_folder_path ?? "",
            minimum_availability: options.minimum_availability,
            search_on_add: options.search_for_movie,
            tags: options.tags,
            excluded: monitor ? leftOut : undefined,
          },
        });
      }
      const added: Movie[] = [];
      const failed: string[] = [];
      for (const part of toAdd) {
        try {
          added.push(
            await api<Movie>("/movie", {
              body: {
                tmdb_id: part.tmdb_id,
                quality_profile_id: options.quality_profile_id,
                root_folder_path: options.root_folder_path,
                monitored: monitor || options.monitored,
                minimum_availability: options.minimum_availability,
                tags: options.tags,
                search_for_movie: options.search_for_movie,
              },
            }),
          );
        } catch (e) {
          failed.push(`${part.title}: ${errorMessage(e)}`);
        }
      }
      return { added, failed };
    },
    onSuccess: ({ added, failed }) => {
      const { tags: _tags, ...rest } = options;
      if (!monitor) remember(rest); // the add defaults; a collection keeps its own options
      qc.invalidateQueries({ queryKey: ["collections"] });
      qc.invalidateQueries({ queryKey: ["movies"] });
      if (monitor) {
        const now = ticked.length;
        toast.success(wasMonitored ? `${name} saved` : `Monitoring ${name}`, {
          description: now ? `Adding ${now === 1 ? "1 movie" : `${now} movies`} now; the rest as they reach theaters.` : "Its movies are added as they reach theaters.",
        });
      } else if (wasMonitored) {
        toast.success(`Stopped monitoring ${name}`);
      }
      if (added.length && !monitor) {
        toast.success(added.length === 1 ? `${added[0].title} added` : `${added.length} movies added`, {
          description: options.search_for_movie && options.monitored ? "Searching for them now." : undefined,
        });
      }
      if (failed.length) toast.error(`${failed.length} couldn't be added`, { description: failed.join("\n") });
      if (!failed.length) onClose();
    },
    onError: (e) => toast.error("Couldn't save the collection", { description: errorMessage(e) }),
  });

  const toggle = (id: number, on: boolean) =>
    setSelected((s) => {
      const next = new Set(s);
      if (on) next.add(id);
      else next.delete(id);
      return next;
    });

  const showOptions = addable.length > 0 || monitor || wasMonitored;
  const action = monitor
    ? wasMonitored
      ? "Save"
      : "Monitor collection"
    : wasMonitored
      ? toAdd.length
        ? `Stop monitoring, add ${toAdd.length}`
        : "Stop monitoring"
      : toAdd.length === 1
        ? "Add 1 movie"
        : `Add ${toAdd.length} movies`;
  const blocked =
    save.isPending ||
    (!monitor && !wasMonitored && toAdd.length === 0) ||
    ((monitor || toAdd.length > 0) && (!options.quality_profile_id || !options.root_folder_path));

  return (
    <Dialog open={collectionId !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{data?.title ?? (isLoading ? "Loading…" : "Collection")}</DialogTitle>
          <DialogDescription>
            {data
              ? data.in_library === 0
                ? `${data.total} movies. You don't have any of them yet.`
                : `${data.in_library} of ${data.total} in your library${data.missing ? `, ${data.missing} released movie${data.missing === 1 ? "" : "s"} to add` : ""}.`
              : error
                ? errorMessage(error)
                : "Asking TMDB which movies it holds."}
          </DialogDescription>
        </DialogHeader>
        {data?.overview && <p className="line-clamp-2 text-sm text-muted-foreground">{data.overview}</p>}
        <div className="-mx-2 max-h-[min(36vh,22rem)] overflow-y-auto">
          {isLoading
            ? Array.from({ length: 3 }).map((_, i) => (
                <div key={i} className="flex items-center gap-3 px-2 py-2">
                  <Skeleton className="h-15 w-10 rounded-md" />
                  <Skeleton className="h-4 w-48" />
                </div>
              ))
            : data?.parts.map((part) => (
                <div key={part.tmdb_id} className="flex items-center gap-3 rounded-lg px-2 py-2 hover:bg-accent/60">
                  <div className="flex w-5 justify-center">
                    {!part.library && <Checkbox checked={selected.has(part.tmdb_id)} onCheckedChange={(on) => toggle(part.tmdb_id, on === true)} aria-label={`Add ${part.title}`} />}
                  </div>
                  <Link to={part.library ? `/movies/${part.library.movie_id}` : `/title/movie/${part.tmdb_id}`} className="shrink-0" tabIndex={-1} aria-hidden>
                    <Poster path={part.poster_path} title={part.title} mediaType="movie" size="w92" className="w-10" />
                  </Link>
                  <div className="min-w-0 flex-1">
                    <Link
                      to={part.library ? `/movies/${part.library.movie_id}` : `/title/movie/${part.tmdb_id}`}
                      className="block truncate text-sm font-medium hover:text-primary"
                      title={part.title}
                    >
                      {part.title}
                    </Link>
                    <div className="text-xs text-muted-foreground tabular-nums">{part.year || "TBA"}</div>
                  </div>
                  {partStatus(part)}
                </div>
              ))}
        </div>
        {data && (
          <label className="flex cursor-pointer items-start gap-3 rounded-xl border px-4 py-3">
            <Switch checked={monitor} onCheckedChange={setMonitor} className="mt-0.5" aria-label="Monitor this collection" />
            <span className="min-w-0 flex-1">
              <span className="block text-sm font-medium">Monitor this collection</span>
              <span className="block text-xs text-muted-foreground">
                {monitor
                  ? "Checked movies are added now and the rest once they reach theaters, monitored, with these options. A released movie you uncheck, or later delete, is left out."
                  : "Adds its movies by itself once they reach theaters, including ones TMDB adds later."}
              </span>
            </span>
          </label>
        )}
        {showOptions && (
          <div className="border-t pt-5">
            <MovieOptionsFields value={options} onChange={setOptions} errors={fieldErrors(save.error)} showMonitored={!monitor} />
          </div>
        )}
        <DialogFooter className="items-center">
          {showOptions && (
            <label className="mr-auto flex items-center gap-2 text-sm">
              <Checkbox checked={options.search_for_movie} onCheckedChange={(on) => setOptions({ ...options, search_for_movie: on === true })} />
              {monitor ? "Search for movies when they're added" : "Start searching for them"}
            </label>
          )}
          <Button type="button" variant="ghost" onClick={onClose}>
            {showOptions ? "Cancel" : "Close"}
          </Button>
          {showOptions && (
            <Button type="button" disabled={blocked} onClick={() => save.mutate()}>
              {save.isPending ? <Loader2 className="animate-spin" /> : monitor ? <Eye /> : wasMonitored ? <EyeClosed /> : <Plus />}
              {action}
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
