import { useMutation, useQuery } from "@tanstack/react-query";
import { useVirtualizer, useWindowVirtualizer, type Virtualizer } from "@tanstack/react-virtual";
import {
  ArrowDown,
  ArrowUp,
  Check,
  ChevronsUpDown,
  CircleAlert,
  Clock,
  Download,
  ExternalLink,
  FileDown,
  Loader2,
  Replace,
  SearchX,
  Zap,
} from "lucide-react";
import { type CSSProperties, createContext, type RefObject, useContext, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { FreesNote, useFrees } from "@/components/library/Frees";
import { Button } from "@/components/ui/button";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton, Switch } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import type { Grab, IndexerOutcome, MediaType, QualityProfile, SearchRelease, SearchResponse } from "@/lib/types";
import { cn, formatAge, formatBytes, formatDateTime, formatDuration, textWidth } from "@/lib/utils";

/** Interactive search's results (movie and series pages): every release with its rejections, score and a grab button.
 * What's left of the old Indexers page, whose search the top bar and the title pages do now. */

type SortKey = "rank" | "age" | "title" | "indexer" | "size" | "peers" | "quality" | "grabs";

const MEDIA_LABEL: Record<MediaType, string> = { movie: "Movies", tv: "TV" };

function useProfiles() {
  return useQuery({ queryKey: ["qualityprofiles"], queryFn: () => api<QualityProfile[]>("/qualityprofile"), staleTime: 60_000 });
}

// -- results ---------------------------------------------------------------------------------

function OutcomeChip({ outcome }: { outcome: IndexerOutcome }) {
  const failed = Boolean(outcome.error);
  const chip = (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-lg border px-2.5 py-1 text-xs",
        failed ? "border-destructive/40 bg-destructive/10 text-destructive" : "bg-card text-muted-foreground",
      )}
    >
      {failed && <CircleAlert className="size-3.5" />}
      <span className="font-medium text-foreground">{outcome.name}</span>
      {failed ? "failed" : `${outcome.count} ${outcome.count === 1 ? "result" : "results"}`}
      {!failed && <span className="opacity-70">{outcome.cached ? "cached" : formatDuration(outcome.elapsed_ms)}</span>}
    </span>
  );
  return failed ? <Tooltip content={outcome.error}>{chip}</Tooltip> : chip;
}

const FLAG_BADGES: Record<string, { label: string; variant: "success" | "info" | "secondary" | "warning" }> = {
  freeleech: { label: "Freeleech", variant: "success" },
  halfleech: { label: "50% DL", variant: "info" },
  neutralleech: { label: "Neutral", variant: "info" },
  doubleupload: { label: "2× UL", variant: "info" },
  internal: { label: "Internal", variant: "secondary" },
  scene: { label: "Scene", variant: "secondary" },
  exclusive: { label: "Exclusive", variant: "warning" },
};

function FlagBadges({ release }: { release: SearchRelease }) {
  return (
    <>
      {release.indexer_flags.map((f) => {
        const badge = FLAG_BADGES[f];
        if (!badge) return null;
        return (
          <Badge key={f} variant={badge.variant} className="px-1.5 py-0 text-[10px]">
            {f === "freeleech" && <Zap className="size-2.5" />}
            {badge.label}
          </Badge>
        );
      })}
    </>
  );
}

/** The reasons a release was rejected; with Settings > Extras' easter eggs on, a CAM gets an opinion first. */
function useRejections(release: SearchRelease): string[] {
  const eggs = useExtras()?.easter_eggs ?? false;
  if (!release.rejections.length) return release.rejections;
  return eggs && release.quality.quality.name === "CAM" ? ["Rejected: CAM. We have standards.", ...release.rejections] : release.rejections;
}

function qualityLabel(release: SearchRelease): string {
  const { quality, revision } = release.quality;
  if (revision.version > 1) return `${quality.name} ${revision.is_repack ? "Repack" : "Proper"}`;
  return quality.name;
}

function sortValue(r: SearchRelease, key: SortKey): number | string {
  switch (key) {
    case "rank":
      // Release comparer order (1 = best), so "descending" puts the best first like the other columns.
      return -r.release_weight;
    case "age":
      return r.age_hours;
    case "title":
      return r.title.toLowerCase();
    case "indexer":
      return r.indexer.toLowerCase();
    case "size":
      return r.size;
    case "peers":
      return r.seeders ?? -1;
    case "quality":
      return r.quality_weight;
    case "grabs":
      return r.grabs ?? -1;
  }
}

function SortHeader({ label, sortKey, sort, onSort, className }: { label: string; sortKey: SortKey; sort: [SortKey, boolean]; onSort: (k: SortKey) => void; className?: string }) {
  const active = sort[0] === sortKey;
  const Icon = !active ? ChevronsUpDown : sort[1] ? ArrowDown : ArrowUp;
  return (
    <button type="button" onClick={() => onSort(sortKey)} className={cn("inline-flex items-center gap-1 hover:text-foreground", active && "text-foreground", className)}>
      {label}
      <Icon className="size-3" />
    </button>
  );
}

// The tabular layout needs room for the title column; narrower screens get stacked rows. The rows are virtualised, so
// the indexer and quality columns are measured to their longest value (--release-cols on the card) instead of wrapping.
const GRID = "xl:grid xl:[grid-template-columns:var(--release-cols)] xl:items-center xl:gap-3";

function downloadHref(release: SearchRelease): string {
  return `/api/v1/release/download?guid=${encodeURIComponent(release.guid)}`;
}

/** A library movie's or series' interactive search: grabs are recorded against it (and the release's episodes).
 * `replace` (Replace file): the grab takes the place of these files, which go once it's in the download client. */
export const GrabTargetContext = createContext<{
  movieId?: number;
  seriesId?: number;
  replace?: { mediaType: MediaType; fileIds: number[]; onReplaced: () => void };
}>({});

function GrabButton({ release }: { release: SearchRelease }) {
  const navigate = useNavigate();
  const target = useContext(GrabTargetContext);
  const replace = target.replace;
  const recycleDays = useRecycleDays();
  const [confirming, setConfirming] = useState(false);
  const [grabbed, setGrabbed] = useState(false);
  const frees = useFrees({ media_type: replace?.mediaType ?? "movie", file_ids: replace?.fileIds ?? [] }, confirming && replace !== undefined);
  const grab = useMutation({
    mutationFn: () =>
      api<{ grab: Grab; download_id: string | null }>("/release", {
        method: "POST",
        body: {
          guid: release.guid,
          media_type: release.media_type,
          override_rejections: release.rejections,
          movie_id: target.movieId,
          series_id: target.seriesId,
          episode_ids: release.episode_ids ?? [],
          replace: replace !== undefined,
        },
      }),
    onSuccess: (result) => {
      setGrabbed(true);
      setConfirming(false);
      toast.success(replace ? "Replacing the file" : `Sent to ${result.grab.download_client ?? "qBittorrent"}`, {
        description: release.title,
        action: { label: "View queue", onClick: () => navigate("/activity/queue") },
      });
      replace?.onReplaced();
    },
    onError: (e) => {
      setConfirming(false);
      toast.error(replace ? "Couldn't replace the file" : "Grab failed", { description: errorMessage(e) });
    },
  });
  const rejected = release.rejections.length > 0;
  const rejections = useRejections(release);
  const label = grabbed ? "Sent to the download client" : replace ? (rejected ? "Replace anyway" : "Replace the file with this") : rejected ? "Grab anyway" : "Grab";
  return (
    <>
      <Tooltip content={release.download_allowed ? label : "No download link"}>
        <Button
          variant="ghost"
          size="icon-sm"
          className={cn(grabbed && "text-success")}
          disabled={!release.download_allowed || grab.isPending}
          onClick={() => (rejected || replace ? setConfirming(true) : grab.mutate())}
          aria-label={`${label}: ${release.title}`}
        >
          {grab.isPending ? <Loader2 className="animate-spin" /> : grabbed ? <Check /> : replace ? <Replace /> : <Download />}
        </Button>
      </Tooltip>
      {replace ? (
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title="Replace the File?"
          description={
            <>
              {rejected && <span className="mb-1.5 block text-warning">{rejections.join(" · ")}</span>}
              The file goes as soon as this release is downloading. {recycleNote(recycleDays, "It")}
              <span className="mt-1.5 block text-xs break-all">{release.title}</span>
            </>
          }
          confirmLabel={rejected ? "Replace anyway" : "Replace file"}
          pending={grab.isPending}
          onConfirm={() => grab.mutate()}
        >
          <FreesNote frees={frees} />
        </ConfirmDialog>
      ) : (
        <ConfirmDialog
          open={confirming}
          onOpenChange={setConfirming}
          title="Grab a Rejected Release?"
          description={rejections.join(" · ")}
          confirmLabel="Grab anyway"
          destructive={false}
          pending={grab.isPending}
          onConfirm={() => grab.mutate()}
        />
      )}
    </>
  );
}

function ReleaseRow({ release }: { release: SearchRelease }) {
  const rejected = release.rejections.length > 0;
  const rejections = useRejections(release);
  const RejectedIcon = release.temporarily_rejected ? Clock : CircleAlert;
  const row = (
    <div className={cn("flex flex-col gap-2 border-b px-4 py-3 text-sm transition-colors hover:bg-accent/30 sm:px-5 xl:py-2.5", GRID, rejected && "opacity-55")}>
      <div className="hidden text-muted-foreground tabular-nums xl:block" title={formatDateTime(release.publish_date)}>
        {formatAge(release.age_hours)}
      </div>
      <div className="min-w-0">
        <div className="flex min-w-0 items-start gap-2">
          {rejected && (
            <RejectedIcon
              className={cn("mt-0.5 size-4 shrink-0", release.temporarily_rejected ? "text-info" : "text-warning")}
              aria-label={release.temporarily_rejected ? "Temporarily rejected" : "Rejected"}
            />
          )}
          <span className="font-medium [overflow-wrap:anywhere] xl:line-clamp-2" title={release.title}>
            {release.title}
          </span>
        </div>
        <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
          <FlagBadges release={release} />
          {release.category_names.slice(0, 2).map((c) => (
            <span key={c}>{c}</span>
          ))}
          {release.release_group && <span className="tabular-nums">-{release.release_group}</span>}
          {release.languages.filter((l) => l !== "English" && l !== "Unknown").map((l) => (
            <span key={l}>{l}</span>
          ))}
        </div>
      </div>
      {/* below xl: one compact line of facts */}
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground xl:contents">
        <span className="xl:truncate xl:text-sm">{release.indexer}</span>
        <span className="tabular-nums xl:text-sm xl:text-foreground">{formatBytes(release.size)}</span>
        <span className="tabular-nums xl:text-sm">
          <span className={cn((release.seeders ?? 0) > 0 ? "text-success" : "text-destructive")}>{release.seeders ?? "?"}</span>
          <span className="opacity-60"> / {release.leechers ?? "?"}</span>
        </span>
        <span className="xl:hidden">{formatAge(release.age_hours)}</span>
        <span>
          <Badge variant="outline" className="font-medium">
            {qualityLabel(release)}
          </Badge>
        </span>
      </div>
      <div className="flex items-center gap-1 xl:justify-end">
        {release.info_url && (
          <Button variant="ghost" size="icon-sm" asChild className="xl:hidden">
            <a href={release.info_url} target="_blank" rel="noreferrer" aria-label="Open on indexer">
              <ExternalLink />
            </a>
          </Button>
        )}
        {release.download_allowed && (
          <Tooltip content="Save .torrent file">
            <Button variant="ghost" size="icon-sm" asChild className="text-muted-foreground">
              <a href={downloadHref(release)} aria-label={`Save the .torrent for ${release.title}`}>
                <FileDown />
              </a>
            </Button>
          </Tooltip>
        )}
        <GrabButton release={release} />
      </div>
    </div>
  );
  return rejected ? (
    <Tooltip content={rejections.join(" · ")} side="bottom">
      {row}
    </Tooltip>
  ) : (
    row
  );
}

/** What a list scrolls in: the nearest ancestor that scrolls (Interactive Search's dialog), else the window (null). */
function scrollParent(el: HTMLElement): HTMLElement | null {
  for (let node = el.parentElement; node; node = node.parentElement) {
    const overflow = getComputedStyle(node).overflowY;
    if (overflow === "auto" || overflow === "scroll") return node;
  }
  return null;
}

/** Where the list starts in what it scrolls in, measured every render (what's above it changes with a search). */
function useListTop(ref: RefObject<HTMLDivElement | null>, scroller: HTMLElement | null): number {
  const [top, setTop] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    const box = el.getBoundingClientRect().top;
    setTop(Math.round(scroller ? box - scroller.getBoundingClientRect().top + scroller.scrollTop : box + window.scrollY));
  });
  return top;
}

/** The releases, only the rows in view drawn. In a dialog the rows follow the dialog's scrolling, not the window's: the
 * page behind keeps its own scroll position, which would leave the top rows out (a gap) when it isn't at the top. */
function ResultsList({ releases }: { releases: SearchRelease[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const [scroller, setScroller] = useState<HTMLElement | null | undefined>(undefined);
  useLayoutEffect(() => setScroller(ref.current ? scrollParent(ref.current) : null), []);
  return <div ref={ref}>{scroller === undefined ? null : scroller ? <ScrollerRows releases={releases} scroller={scroller} /> : <WindowRows releases={releases} />}</div>;
}

function WindowRows({ releases }: { releases: SearchRelease[] }) {
  const listRef = useRef<HTMLDivElement>(null);
  const top = useListTop(listRef, null);
  const virtualizer = useWindowVirtualizer({ count: releases.length, estimateSize: () => 68, overscan: 8, scrollMargin: top, getItemKey: (i) => releases[i].guid });
  return <VirtualRows releases={releases} virtualizer={virtualizer} listRef={listRef} />;
}

function ScrollerRows({ releases, scroller }: { releases: SearchRelease[]; scroller: HTMLElement }) {
  const listRef = useRef<HTMLDivElement>(null);
  const top = useListTop(listRef, scroller);
  const virtualizer = useVirtualizer({ count: releases.length, getScrollElement: () => scroller, estimateSize: () => 68, overscan: 8, scrollMargin: top, getItemKey: (i) => releases[i].guid });
  return <VirtualRows releases={releases} virtualizer={virtualizer} listRef={listRef} />;
}

function VirtualRows({
  releases,
  virtualizer,
  listRef,
}: {
  releases: SearchRelease[];
  virtualizer: Virtualizer<Window, Element> | Virtualizer<HTMLElement, Element>;
  listRef: RefObject<HTMLDivElement | null>;
}) {
  // rows are sized by release (getItemKey), not by place: a sort or filter moves a two-line title to where a one-line
  // one was, and the place's old height drew the next row over it
  const items = virtualizer.getVirtualItems();
  return (
    <div ref={listRef} className="relative" style={{ height: virtualizer.getTotalSize() }}>
      {items.map((item) => (
        <div
          key={releases[item.index].guid}
          data-index={item.index}
          ref={virtualizer.measureElement}
          className="absolute inset-x-0 top-0"
          style={{ transform: `translateY(${item.start - virtualizer.options.scrollMargin}px)` }}
        >
          <ReleaseRow release={releases[item.index]} />
        </div>
      ))}
    </div>
  );
}

function EvaluatedWith({ profiles }: { profiles: SearchResponse["profiles"] }) {
  const { data: all = [] } = useProfiles();
  const used = Object.entries(profiles ?? {})
    .map(([mediaType, id]) => ({ mediaType: mediaType as MediaType, profile: all.find((p) => p.id === id) }))
    .filter((u) => u.profile);
  if (used.length === 0) return null;
  return (
    <p className="text-xs text-muted-foreground">
      Judged against{" "}
      {used.map((u, i) => (
        <span key={u.mediaType}>
          {i > 0 && " and "}
          <Link to="/settings/profiles" className="font-medium text-foreground hover:underline">
            {used.length > 1 ? `${MEDIA_LABEL[u.mediaType]} · ` : ""}
            {u.profile?.name}
          </Link>
        </span>
      ))}
      . Rejected releases are dimmed; hover one for the reasons.
    </p>
  );
}

export function Results({ data }: { data: SearchResponse }) {
  const [filter, setFilter] = useState("");
  const [freeleechOnly, setFreeleechOnly] = useState(false);
  const [hideRejected, setHideRejected] = useState(false);
  // Radarr's interactive search leads with the release comparer's order (quality, custom format score, ...).
  const [sort, setSort] = useState<[SortKey, boolean]>(["rank", true]);

  const onSort = (key: SortKey) => setSort(([k, desc]) => (k === key ? [k, !desc] : [key, key !== "title" && key !== "indexer" && key !== "age"]));

  const shown = useMemo(() => {
    const needle = filter.trim().toLowerCase();
    const rows = data.releases.filter(
      (r) => (!needle || r.title.toLowerCase().includes(needle) || r.indexer.toLowerCase().includes(needle)) && (!freeleechOnly || r.freeleech) && (!hideRejected || r.rejections.length === 0),
    );
    const [key, desc] = sort;
    return [...rows].sort((a, b) => {
      const av = sortValue(a, key);
      const bv = sortValue(b, key);
      const primary = av < bv ? -1 : av > bv ? 1 : 0;
      if (primary !== 0) return desc ? -primary : primary;
      return (b.seeders ?? -1) - (a.seeders ?? -1);
    });
  }, [data.releases, filter, freeleechOnly, hideRejected, sort]);
  const columns = useMemo(() => {
    const indexer = textWidth(data.releases.map((r) => r.indexer), { min: 90, max: 220 });
    // the quality badge: 12px semibold, its padding and border
    const quality = textWidth(data.releases.map(qualityLabel), { size: 12, weight: 600, pad: 22, min: 110, max: 240 });
    return `64px minmax(0,1fr) ${indexer}px 84px 80px ${quality}px 76px`;
  }, [data.releases]);

  return (
    <div className="flex flex-col gap-4">
      {data.indexers.length > 0 && (
        <div className="flex flex-wrap gap-2">
          {data.indexers.map((o) => (
            <OutcomeChip key={o.indexer_id} outcome={o} />
          ))}
        </div>
      )}
      {data.releases.length > 0 && <EvaluatedWith profiles={data.profiles} />}
      {data.releases.length === 0 ? (
        <EmptyState icon={SearchX} title="No Releases Found" description={data.message ?? undefined} />
      ) : (
        <Card className="overflow-hidden" style={{ "--release-cols": columns } as CSSProperties}>
          <div className="flex flex-wrap items-center gap-3 border-b px-4 py-3 sm:px-5">
            <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter results" aria-label="Filter results" className="h-8 max-w-xs" />
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={freeleechOnly} onCheckedChange={setFreeleechOnly} />
              Freeleech
            </label>
            <label className="flex items-center gap-2 text-sm">
              <Switch checked={hideRejected} onCheckedChange={setHideRejected} />
              Hide rejected
            </label>
            <span className="ml-auto text-xs text-muted-foreground tabular-nums">
              {shown.length === data.releases.length ? `${shown.length} releases` : `${shown.length} of ${data.releases.length}`}
            </span>
          </div>
          <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground xl:grid", GRID)}>
            <SortHeader label="Age" sortKey="age" sort={sort} onSort={onSort} />
            <SortHeader label="Title" sortKey="title" sort={sort} onSort={onSort} />
            <SortHeader label="Indexer" sortKey="indexer" sort={sort} onSort={onSort} />
            <SortHeader label="Size" sortKey="size" sort={sort} onSort={onSort} />
            <SortHeader label="Peers" sortKey="peers" sort={sort} onSort={onSort} />
            <SortHeader label="Quality" sortKey="quality" sort={sort} onSort={onSort} />
            <SortHeader label="Best" sortKey="rank" sort={sort} onSort={onSort} className="justify-self-end" />
          </div>
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1 border-b px-4 py-2 text-xs text-muted-foreground sm:px-5 xl:hidden">
            Sort
            {(["rank", "quality", "peers", "age", "size"] as SortKey[]).map((k) => (
              <SortHeader key={k} label={k === "rank" ? "best" : k} sortKey={k} sort={sort} onSort={onSort} className="capitalize" />
            ))}
          </div>
          {shown.length === 0 ? (
            <EmptyState
              icon={SearchX}
              title="Nothing Matches the Filters"
              className="m-5"
              action={
                <Button
                  variant="outline"
                  onClick={() => {
                    setFilter("");
                    setFreeleechOnly(false);
                    setHideRejected(false);
                  }}
                >
                  Clear filters
                </Button>
              }
            />
          ) : (
            <ResultsList releases={shown} />
          )}
        </Card>
      )}
    </div>
  );
}

export function ResultsSkeleton() {
  return (
    <Card className="overflow-hidden">
      {[0, 1, 2, 3, 4].map((i) => (
        <div key={i} className="flex items-center gap-4 border-b px-5 py-3.5 last:border-0">
          <Skeleton className="h-4 w-12" />
          <Skeleton className="h-4 flex-1" />
          <Skeleton className="hidden h-4 w-20 md:block" />
          <Skeleton className="hidden h-4 w-16 md:block" />
        </div>
      ))}
    </Card>
  );
}

// -- page ------------------------------------------------------------------------------------
