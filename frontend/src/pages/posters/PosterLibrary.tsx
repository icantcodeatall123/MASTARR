import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleAlert, ImageOff, Images, Loader2, RotateCcw, Search, Sparkles, Upload, X } from "lucide-react";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { useDeferredValue, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { LetterJump, useLetterRoom } from "@/components/library/LetterJump";
import { type ListPosition, VirtualGrid } from "@/components/library/VirtualGrid";
import { EmptyState } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { POSTER_WIDTH } from "@/components/titles/TitleCard";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Label, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import {
  type PosterAsset,
  type PosterCandidate,
  type PosterKind,
  type PosterTitle,
  languageName,
  PROVIDER_LABELS,
  plexImage,
  posterImage,
  uploadFile,
  usePosterTitles,
} from "@/lib/posters";
import { cn, compareText } from "@/lib/utils";

type Filter = "all" | "movie" | "tv" | "missing" | "fallback" | "custom" | "problems";

const FILTERS: { value: Filter; label: string }[] = [
  { value: "all", label: "All" },
  { value: "movie", label: "Movies" },
  { value: "tv", label: "TV" },
  { value: "missing", label: "Not made" },
  { value: "fallback", label: "Fallbacks" },
  { value: "custom", label: "Yours" },
  { value: "problems", label: "Problems" },
];

function matches(t: PosterTitle, filter: Filter): boolean {
  switch (filter) {
    case "movie":
    case "tv":
      return t.media_type === filter;
    case "missing":
      return !t.poster?.version;
    case "fallback":
      return Boolean(t.poster?.fallback || t.background?.fallback);
    case "custom":
      return Boolean(t.poster?.custom || t.background?.custom);
    case "problems":
      return t.errors > 0 || !t.in_plex;
    default:
      return true;
  }
}

/** Mastarr's poster (a small copy), or what Plex shows when it's back on its own artwork. */
function PosterFace({ title }: { title: PosterTitle }) {
  const made = title.poster?.version ? title.poster : null;
  if (made) {
    return (
      <div className="relative aspect-[2/3] overflow-hidden rounded-md bg-muted ring-1 ring-border">
        <img src={made.plex_own ? plexImage(made) : posterImage(made, 400)} alt={`${title.title} poster`} loading="lazy" decoding="async" className="size-full object-cover" />
      </div>
    );
  }
  return (
    <Poster path={title.poster_path} title={title.title} mediaType={title.media_type} size="w342" className="w-full opacity-45 grayscale">
      <span className="absolute inset-x-2 bottom-2 rounded-md bg-black/70 px-2 py-0.5 text-center text-[11px] font-medium text-white">Not Made</span>
    </Poster>
  );
}

function Marks({ title }: { title: PosterTitle }) {
  const marks: { label: string; className: string }[] = [];
  if (!title.in_plex) marks.push({ label: "Not in Plex", className: "text-muted-foreground" });
  if (title.poster?.plex_own) marks.push({ label: "Plex's Own", className: "text-muted-foreground" });
  else if (title.poster?.custom) marks.push({ label: "Yours", className: "text-primary" });
  else if (title.poster?.fallback) marks.push({ label: "Fallback", className: "text-amber-600 dark:text-amber-400" });
  if (title.errors > 0) marks.push({ label: title.errors === 1 ? "1 problem" : `${title.errors} problems`, className: "text-destructive" });
  if (title.seasons) marks.push({ label: title.seasons === 1 ? "1 season" : `${title.seasons} seasons`, className: "text-muted-foreground" });
  return (
    <span className="flex h-4 justify-center gap-x-2 overflow-hidden text-xs whitespace-nowrap">
      {marks.map((m) => (
        <span key={m.label} className={cn("font-medium", m.className)}>
          {m.label}
        </span>
      ))}
    </span>
  );
}

function TitleTile({ title, onOpen }: { title: PosterTitle; onOpen: () => void }) {
  return (
    <button type="button" onClick={onOpen} className="group flex w-full flex-col gap-1.5 text-center">
      <div className="relative rounded-md ring-2 ring-transparent transition group-hover:ring-primary/70 group-focus-visible:ring-primary">
        <PosterFace title={title} />
      </div>
      <span className="truncate text-sm font-medium group-hover:text-primary" title={title.title}>
        {title.title}
      </span>
      <span className="-mt-1 flex items-center justify-center gap-2 text-xs text-muted-foreground tabular-nums">{title.year || ""}</span>
      <Marks title={title} />
    </button>
  );
}

// the poster (as wide as the tile), the title, the year and the marks (one line each), with their gaps
const TILE_HEIGHT = POSTER_WIDTH * 1.5 + 20 + 16 + 16 + 3 * 6 - 4;

const sortTitle = (t: PosterTitle) => t.sort_title;

export function PosterLibrary() {
  const { data, isLoading } = usePosterTitles();
  const [filter, setFilter] = useState<Filter>("all");
  const [text, setText] = useState("");
  const term = useDeferredValue(text.trim().toLowerCase());
  const [open, setOpen] = useState<PosterTitle | null>(null);
  // movies and series together, by title (the A-Z bar's order)
  const sorted = useMemo(() => [...(data ?? [])].sort((a, b) => compareText(a.sort_title, b.sort_title) || a.year - b.year), [data]);
  const shown = useMemo(() => sorted.filter((t) => matches(t, filter) && (!term || t.title.toLowerCase().includes(term))), [sorted, filter, term]);
  const list = useRef<ListPosition>(null);
  const { room, toolbar: toolbarRoom } = useLetterRoom(shown.length);

  return (
    <>
      <div data-list-toolbar className="sticky top-16 z-20 -mx-4 mb-5 flex flex-wrap items-center gap-2 border-b bg-background px-4 py-2.5 sm:-mx-6 sm:px-6 lg:-mx-8 lg:px-8" style={{ paddingRight: toolbarRoom }}>
        <div className="relative w-full sm:w-64">
          <Search className="pointer-events-none absolute top-1/2 left-2.5 size-4 -translate-y-1/2 text-muted-foreground" />
          <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Filter by title" aria-label="Filter by title" className="h-8 pr-8 pl-8" />
          {text && (
            <button type="button" onClick={() => setText("")} className="absolute top-1/2 right-2 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground" aria-label="Clear filter">
              <X className="size-3.5" />
            </button>
          )}
        </div>
        <Select aria-label="Show" value={filter} onValueChange={(v) => setFilter(v as Filter)} options={FILTERS} className="h-8" />
        {data && <span className="ml-auto text-sm text-muted-foreground tabular-nums">{shown.length.toLocaleString()} titles</span>}
      </div>
      <div style={{ paddingRight: room }}>
        {isLoading ? (
          <div className="grid grid-cols-[repeat(auto-fill,156px)] justify-between gap-3">
            {Array.from({ length: 12 }, (_, i) => (
              <Skeleton key={i} className="aspect-[2/3] w-[156px] rounded-md" />
            ))}
          </div>
        ) : shown.length === 0 ? (
          <EmptyState icon={Images} title={data?.length ? "Nothing Here" : "No Titles in Plex Yet"} />
        ) : (
          <VirtualGrid
            ref={list}
            items={shown}
            itemKey={(t) => `${t.media_type}-${t.id}`}
            itemHeight={TILE_HEIGHT}
            itemWidth={POSTER_WIDTH}
            renderItem={(t) => <TitleTile title={t} onOpen={() => setOpen(t)} />}
          />
        )}
      </div>
      <LetterJump items={shown} title={sortTitle} list={list} />
      <TitleDialog title={open} onClose={() => setOpen(null)} />
    </>
  );
}

// -- one title -----------------------------------------------------------------------------------------------------

interface Slot {
  kind: PosterKind;
  season: number | null;
  episode: number | null;
  label: string;
  asset: PosterAsset | null;
}

function slotsFor(title: PosterTitle, assets: PosterAsset[]): Slot[] {
  const find = (kind: PosterKind, season: number | null = null, episode: number | null = null) => assets.find((a) => a.kind === kind && a.season === season && a.episode === episode) ?? null;
  const slots: Slot[] = [
    { kind: "poster", season: null, episode: null, label: "Poster", asset: find("poster") },
    { kind: "background", season: null, episode: null, label: "Background", asset: find("background") },
  ];
  if (title.media_type === "tv") {
    for (const a of assets.filter((x) => x.kind === "season").sort((x, y) => (x.season ?? 0) - (y.season ?? 0))) {
      slots.push({ kind: "season", season: a.season, episode: null, label: a.season === 0 ? "Specials" : `Season ${a.season}`, asset: a });
    }
    for (const a of assets.filter((x) => x.kind === "titlecard").sort((x, y) => (x.season ?? 0) - (y.season ?? 0) || (x.episode ?? 0) - (y.episode ?? 0))) {
      slots.push({ kind: "titlecard", season: a.season, episode: a.episode, label: `S${String(a.season).padStart(2, "0")}E${String(a.episode).padStart(2, "0")}`, asset: a });
    }
  }
  return slots;
}

function sourceLine(asset: PosterAsset): string {
  if (asset.custom) return asset.source === "upload" ? "Your upload" : asset.source === "folder" ? "Imported" : "Chosen by you";
  const source = PROVIDER_LABELS[asset.source as keyof typeof PROVIDER_LABELS] ?? asset.source;
  return [source, asset.language ? languageName(asset.language) : null, asset.fallback ? "fallback" : null].filter(Boolean).join(" · ");
}

function TitleDialog({ title, onClose }: { title: PosterTitle | null; onClose: () => void }) {
  return (
    <Dialog open={title !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-5xl">{title && <TitleEditor title={title} />}</DialogContent>
    </Dialog>
  );
}

function TitleEditor({ title }: { title: PosterTitle }) {
  const qc = useQueryClient();
  const key = ["posters", "title", title.media_type, title.id];
  const { data: assets = [], isLoading } = useQuery({ queryKey: key, queryFn: () => api<PosterAsset[]>(`/posters/title/${title.media_type}/${title.id}`) });
  const slots = slotsFor(title, assets);
  const [index, setIndex] = useState(0);
  const slot = slots[Math.min(index, slots.length - 1)];
  const [styled, setStyled] = useState(true);
  const file = useRef<HTMLInputElement>(null);
  const params = (s: Slot) => new URLSearchParams({ kind: s.kind, ...(s.season !== null ? { season: String(s.season) } : {}), ...(s.episode !== null ? { episode: String(s.episode) } : {}) });
  const candidates = useQuery({
    queryKey: [...key, "candidates", slot.kind, slot.season, slot.episode],
    queryFn: () => api<PosterCandidate[]>(`/posters/title/${title.media_type}/${title.id}/candidates?${params(slot)}`),
    enabled: slot.kind !== "titlecard" || slot.season !== null,
    staleTime: 300_000,
  });
  const changed = () => {
    qc.invalidateQueries({ queryKey: key });
    qc.invalidateQueries({ queryKey: ["posters", "titles"] });
  };
  const use = useMutation({
    mutationFn: (url: string) => api<PosterAsset>(`/posters/title/${title.media_type}/${title.id}/art`, { body: { kind: slot.kind, season: slot.season, episode: slot.episode, url, styled } }),
    onSuccess: (a) => {
      changed();
      toast.success(a.in_plex ? "Sent to Plex" : "Saved");
    },
    onError: (e) => toast.error("Couldn't use that image", { description: errorMessage(e) }),
  });
  const upload = useMutation({
    mutationFn: (f: File) => uploadFile<PosterAsset>(`/posters/title/${title.media_type}/${title.id}/upload?${params(slot)}&styled=${styled}`, f),
    onSuccess: (a) => {
      changed();
      toast.success(a.in_plex ? "Sent to Plex" : "Saved");
    },
    onError: (e) => toast.error("Couldn't use that image", { description: errorMessage(e) }),
  });
  const remake = useMutation({
    mutationFn: () => api<{ message: string }>(`/posters/title/${title.media_type}/${title.id}/remake`, { body: {} }),
    onSuccess: (r) => {
      changed();
      toast.success(r.message);
    },
    onError: (e) => toast.error("Couldn't make them", { description: errorMessage(e) }),
  });
  const reset = useMutation({
    mutationFn: () => api<{ message: string; errors: string[] }>(`/posters/title/${title.media_type}/${title.id}/plex`, { body: {} }),
    onSuccess: (r) => {
      changed();
      if (r.errors.length) toast.warning(r.message, { description: r.errors.join(" · ") });
      else toast.success(r.message);
    },
    onError: (e) => {
      changed();
      toast.error("Plex's own artwork didn't go back", { description: errorMessage(e) });
    },
  });
  const busy = use.isPending || upload.isPending;
  const wide = slot.kind === "background" || slot.kind === "titlecard";

  return (
    <>
      <DialogHeader>
        <DialogTitle>
          {title.title} {title.year ? <span className="font-normal text-muted-foreground tabular-nums">({title.year})</span> : null}
        </DialogTitle>
      </DialogHeader>
      {isLoading ? (
        <Skeleton className="h-96 w-full rounded-xl" />
      ) : (
        <div className="flex flex-col gap-5">
          <Tabs value={String(slots.indexOf(slot))} onValueChange={(v) => setIndex(Number(v))}>
            <TabsList aria-label="Image">
              {slots.map((s, i) => (
                <TabsTrigger key={`${s.kind}-${s.season}-${s.episode}`} value={String(i)}>
                  {s.label}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
          <div className="grid grid-cols-1 gap-6 md:grid-cols-[minmax(0,340px)_minmax(0,1fr)]">
            <div className="flex flex-col gap-3">
              <div className={cn("relative overflow-hidden rounded-xl bg-muted ring-1 ring-border", wide ? "aspect-video" : "aspect-[2/3]")}>
                {slot.asset?.version ? (
                  <img src={slot.asset.plex_own ? plexImage(slot.asset, 640) : posterImage(slot.asset, 640)} alt={slot.label} className="size-full object-cover" />
                ) : (
                  <div className="flex size-full flex-col items-center justify-center gap-2 text-muted-foreground">
                    <ImageOff className="size-7" strokeWidth={1.5} />
                    <span className="text-sm font-medium">Not Made</span>
                  </div>
                )}
                {busy && (
                  <div className="absolute inset-0 grid place-items-center bg-black/40">
                    <Loader2 className="size-7 animate-spin text-white" />
                  </div>
                )}
              </div>
              {slot.asset && (
                <div className="flex flex-col gap-1 text-sm">
                  {slot.asset.version && <span className="font-medium">{sourceLine(slot.asset)}</span>}
                  {slot.asset.error ? (
                    <span className="flex items-start gap-1.5 text-destructive">
                      <CircleAlert className="mt-0.5 size-4 shrink-0" /> {slot.asset.error}
                    </span>
                  ) : slot.asset.version ? (
                    <span className="text-muted-foreground">
                      {slot.asset.plex_own ? "Plex shows its own" : slot.asset.in_plex ? "In Plex" : title.in_plex ? "Not sent to Plex" : "Waiting for Plex"}
                    </span>
                  ) : null}
                </div>
              )}
              <div className="flex flex-wrap gap-2">
                <input
                  ref={file}
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) upload.mutate(f);
                    e.target.value = "";
                  }}
                />
                <Button variant="outline" size="sm" onClick={() => file.current?.click()} disabled={busy}>
                  <Upload /> Upload Your Own
                </Button>
                <Button variant="outline" size="sm" onClick={() => remake.mutate()} disabled={remake.isPending}>
                  {remake.isPending ? <Loader2 className="animate-spin" /> : <Sparkles />} Start Over
                </Button>
                {title.in_plex && (
                  <Button variant="ghost" size="sm" onClick={() => reset.mutate()} disabled={reset.isPending}>
                    {reset.isPending ? <Loader2 className="animate-spin" /> : <RotateCcw />} Plex's Own
                  </Button>
                )}
              </div>
              <label className="flex items-center gap-2.5 text-sm">
                <Switch checked={styled} onCheckedChange={setStyled} aria-label="Add the style" />
                <span>Add the style</span>
              </label>
            </div>
            <div className="flex min-w-0 flex-col gap-3">
              <Label>Artwork</Label>
              {candidates.isLoading ? (
                <div className={cn("grid gap-3", wide ? "grid-cols-[repeat(auto-fill,minmax(200px,1fr))]" : "grid-cols-[repeat(auto-fill,minmax(110px,1fr))]")}>
                  {Array.from({ length: 8 }, (_, i) => (
                    <Skeleton key={i} className={cn("rounded-lg", wide ? "aspect-video" : "aspect-[2/3]")} />
                  ))}
                </div>
              ) : !candidates.data?.length ? (
                <EmptyState icon={ImageOff} title="No Artwork Found" className="py-10" />
              ) : (
                <div className={cn("grid max-h-[60vh] gap-3 overflow-y-auto pr-1", wide ? "grid-cols-[repeat(auto-fill,minmax(200px,1fr))]" : "grid-cols-[repeat(auto-fill,minmax(110px,1fr))]")}>
                  {candidates.data.map((c) => (
                    <button
                      key={c.url}
                      type="button"
                      disabled={busy}
                      onClick={() => use.mutate(c.url)}
                      className="group flex flex-col gap-1 text-left disabled:opacity-60"
                      title={`${PROVIDER_LABELS[c.provider]} · ${languageName(c.language)}${c.width ? ` · ${c.width}×${c.height}` : ""}`}
                    >
                      <span className={cn("overflow-hidden rounded-lg bg-muted ring-2 ring-transparent transition group-hover:ring-primary/70", wide ? "aspect-video" : "aspect-[2/3]")}>
                        <img src={c.preview} alt="" loading="lazy" className="size-full object-cover" />
                      </span>
                      <span className="flex items-center gap-1 truncate text-xs text-muted-foreground">
                        <Badge variant={c.language === "xx" ? "default" : "secondary"} className="px-1.5 py-0 text-[10px]">
                          {languageName(c.language)}
                        </Badge>
                        {PROVIDER_LABELS[c.provider]}
                      </span>
                    </button>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </>
  );
}

