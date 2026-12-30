import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowDownToLine,
  Ban,
  Captions,
  ChevronDown,
  Download,
  Eye,
  EyeClosed,
  FilePen,
  History,
  Loader2,
  Pencil,
  RefreshCw,
  Repeat,
  Search,
  SearchCheck,
  Trash2,
  Tv,
  UserSearch,
} from "lucide-react";
import { type ReactNode, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate, useParams } from "react-router";
import { toast } from "sonner";
import { EmptyState } from "@/components/layout/shared";
import { CertificationBadge, Poster, PosterGlow, RatingBadges, formatRuntime, seriesYears, statusLabel } from "@/components/titles/TitleBits";
import { CastRow, Requests, SimilarRow, TitleFacts, useTitlePage } from "@/components/titles/TitleSections";
import { useJellyfinWebUrl, usePlexWebUrl, WatchOnPlex } from "@/components/titles/WatchOnPlex";
import { GenreLinks } from "@/components/library/Genres";
import { DowngradeDialog } from "@/components/library/BulkDialogs";
import { FreesNote, useFrees } from "@/components/library/Frees";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger, Tooltip } from "@/components/ui/menus";
import { Badge, Card, Skeleton, Switch } from "@/components/ui/misc";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import { tmdbImage } from "@/lib/images";
import { posterImage } from "@/lib/posters";
import { CUTOFF_TIER, STATUS_CLASS, useCommandRunning, useEpisodeSearchRunning, useRunCommand } from "@/lib/movies";
import { SERIES_TYPES, episodeCode, episodeStatus, formatAirDate, useQueuedEpisodes, useSeries } from "@/lib/tv";
import type { BlocklistItem, Episode, EpisodeReleaseResponse, EpisodeRenamePreview, HistoryPage, Paged, SeasonInfo, Series, TitleDetails } from "@/lib/types";
import { cn, formatBytes, formatEta, relativeTime } from "@/lib/utils";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import { HISTORY_LIST, HISTORY_ROW, HistoryRow } from "@/pages/activity/HistoryPage";
import { GrabTargetContext, Results, ResultsSkeleton } from "@/components/library/Releases";
import { useSettingsSection } from "@/pages/settings/SchemaForm";
import { DeleteSeriesDialog, EditSeriesDialog } from "@/pages/tv/SeriesDialogs";
import { EpisodeSubtitlesDialog } from "@/components/library/Subtitles";

const STATUS_BADGE = { ...STATUS_CLASS, unaired: { bar: "bg-info/50", badge: "secondary" as const } };

function seasonName(n: number): string {
  return n === 0 ? "Specials" : `Season ${n}`;
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className="truncate text-sm font-medium">{children}</dd>
    </div>
  );
}

/** Updates the cached series in place, then lets the library and wanted lists refetch. */
function useSeriesUpdate(series: Series) {
  const qc = useQueryClient();
  return (updated?: Series) => {
    if (updated) qc.setQueryData(["series", series.id], updated);
    else qc.invalidateQueries({ queryKey: ["series", series.id] });
    qc.invalidateQueries({ queryKey: ["series"], exact: true });
    qc.invalidateQueries({ queryKey: ["wanted"] });
  };
}

/** The monitored eye: `large` beside the series' title in its header, the usual size on seasons and episodes. */
function MonitorButton({
  monitored,
  onToggle,
  pending,
  label,
  size = "icon",
  large = false,
}: {
  monitored: boolean;
  onToggle: () => void;
  pending: boolean;
  label: string;
  size?: "icon" | "icon-sm";
  large?: boolean;
}) {
  const icon = large ? "size-7" : undefined;
  return (
    <Tooltip content={monitored ? "Monitored" : "Unmonitored"}>
      <Button
        variant="ghost"
        size={size}
        className={large ? "ml-1 size-12 -translate-y-1 align-middle" : undefined}
        onClick={onToggle}
        disabled={pending}
        aria-label={monitored ? `Unmonitor ${label}` : `Monitor ${label}`}
        aria-pressed={monitored}
      >
        {monitored ? <Eye className={cn(icon, "text-primary")} /> : <EyeClosed className={cn(icon, "text-muted-foreground")} />}
      </Button>
    </Tooltip>
  );
}

function Header({ series, details, actions }: { series: Series; details?: TitleDetails; actions: ReactNode }) {
  const quote = details?.quote;
  const updated = useSeriesUpdate(series);
  const toggle = useMutation({
    mutationFn: () => api<Series>(`/series/${series.id}`, { method: "PUT", body: { monitored: !series.monitored } }),
    onSuccess: updated,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const poster = series.poster_art ? posterImage(series.poster_art, 400) : null;
  const stats = series.statistics;
  const seriesType = SERIES_TYPES.find((t) => t.value === series.series_type)?.label ?? series.series_type;
  return (
    <div className="dark relative isolate -mx-4 -mt-7 mb-8 overflow-hidden bg-tile text-foreground sm:-mx-6 lg:-mx-8">
      <PosterGlow src={poster ?? tmdbImage(series.poster_path, "w342")} />
      <div className="relative flex flex-col gap-8 px-4 py-10 sm:flex-row sm:px-6 lg:px-8 xl:py-12">
        <Poster path={series.poster_path} image={poster} title={series.title} mediaType="tv" size="w342" className="w-32 self-start shadow-product sm:w-44" />
        <div className="flex min-w-0 flex-1 flex-col gap-3">
          <div>
            <div className="min-w-0">
              <h1 className="text-4xl font-medium tracking-[-0.03em] xl:text-5xl">
                {series.title} {series.year > 0 && <span className="font-light text-muted-foreground">({seriesYears(series)})</span>}
                <MonitorButton monitored={series.monitored} onToggle={() => toggle.mutate()} pending={toggle.isPending} label="This series" large />
              </h1>
              {quote && <p className="mt-1.5 text-lg text-muted-foreground">“{quote}”</p>}
              <div className="mt-1.5 flex flex-wrap items-center gap-x-2 gap-y-1 text-sm text-muted-foreground">
                <CertificationBadge value={series.certification} />
                {[series.network, formatRuntime(series.runtime), series.genres.length ? <GenreLinks genres={series.genres.slice(0, 3)} library="/tv" /> : null].filter(Boolean).map((f, i) => (
                  <span key={i} className="after:ml-2 after:content-['·'] last:after:hidden">
                    {f}
                  </span>
                ))}
              </div>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-2">
            <Badge variant={series.status === "ended" ? "secondary" : "info"}>{statusLabel(series.status) ?? "Unknown"}</Badge>
            <Badge variant={stats.episode_count > 0 && stats.episode_file_count >= stats.episode_count ? "success" : "outline"} className="tabular-nums">
              {stats.episode_file_count}/{stats.episode_count} episodes
            </Badge>
            <RatingBadges ratings={series.ratings} links={{ media_type: "tv", tmdb_id: series.tmdb_id, imdb_id: series.imdb_id, tvdb_id: series.tvdb_id }} />
            <Rewatches seriesId={series.id} />
          </div>
          {series.overview && <p className="max-w-3xl text-sm text-foreground/90">{series.overview}</p>}
          <dl className="grid max-w-3xl grid-cols-2 gap-x-6 gap-y-2 sm:grid-cols-4">
            <Fact label="Quality profile">{series.quality_profile_name ?? "None (managed by hand)"}</Fact>
            <Fact label="Series type">{seriesType}</Fact>
            <Fact label="Size on disk">{stats.size_on_disk ? formatBytes(stats.size_on_disk) : "—"}</Fact>
            <Fact label="Next airing">{stats.next_airing ? formatAirDate(stats.next_airing) : "—"}</Fact>
            <div className="col-span-2 min-w-0 sm:col-span-4">
              <dt className="text-xs text-muted-foreground">Path</dt>
              <dd className="tabular-nums text-[13px] break-all">{series.path}</dd>
            </div>
          </dl>
          <div className="flex flex-wrap gap-2 pt-1">{actions}</div>
          {series.added && <p className="text-xs text-muted-foreground">Added {relativeTime(series.added)}</p>}
        </div>
        {details && <TitleFacts title={details} placement="side" className="hidden 2xl:flex" />}
      </div>
    </div>
  );
}

// -- seasons and episodes ---------------------------------------------------------------------------------

/** What a downgrade is for: the whole series, a season or one episode. */
type DowngradeTarget = { series: true } | { season: SeasonInfo; episodes: Episode[] } | { episode: Episode };

/** What an interactive search is for: an episode or a season. */
type SearchTarget = { episode: Episode } | { season: number };

const EPISODE_GRID = "grid grid-cols-[36px_44px_minmax(0,1fr)_auto] items-center gap-x-2 md:grid-cols-[36px_44px_minmax(0,1fr)_112px_156px_auto]";
// 156px: the widest status badge, a TV quality like "Bluray-2160p Remux" (12px semibold, padding and border), shown whole

function EpisodeRow({
  series,
  episode,
  queued,
  onInteractive,
  onDowngrade,
}: {
  series: Series;
  episode: Episode;
  queued?: { progress: number; remaining_time: number | null };
  onInteractive: () => void;
  onDowngrade: () => void;
}) {
  const qc = useQueryClient();
  const updated = useSeriesUpdate(series);
  const run = useRunCommand();
  const searching = useEpisodeSearchRunning(series.id, { episodeId: episode.id });
  const [confirm, setConfirm] = useState(false);
  const status = episodeStatus(episode, Boolean(queued));
  const monitor = useMutation({
    mutationFn: () => api("/episode/monitor", { method: "PUT", body: { episode_ids: [episode.id], monitored: !episode.monitored } }),
    onSuccess: () => updated(),
    onError: (e) => toast.error(errorMessage(e)),
  });
  const recycleDays = useRecycleDays();
  const frees = useFrees({ media_type: "tv", file_ids: episode.episode_file ? [episode.episode_file.id] : [] }, confirm && Boolean(episode.episode_file));
  const removeFile = useMutation({
    mutationFn: (id: number) => api(`/episodefile/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setConfirm(false);
      qc.invalidateQueries({ queryKey: ["series"] });
      toast.success("File deleted");
    },
    onError: (e) => toast.error("Couldn't delete the file", { description: errorMessage(e) }),
  });
  const file = episode.episode_file;
  // a file's quality is colored by its cutoff tier (met, lesser source, fewer pixels)
  const tier = file && (status.kind === "downloaded" || status.kind === "upgrade") ? file.cutoff_tier : null;
  const badge = tier ? CUTOFF_TIER[tier].badge : STATUS_BADGE[status.kind].badge;
  const [subtitles, setSubtitles] = useState(false);
  return (
    <div className={cn(EPISODE_GRID, "border-t px-3 py-2 text-sm transition-colors hover:bg-accent/60 sm:px-4")}>
      <MonitorButton monitored={episode.monitored} onToggle={() => monitor.mutate()} pending={monitor.isPending} label={episodeCode(episode)} size="icon-sm" />
      <span className="text-xs text-muted-foreground tabular-nums">{episode.episode_number}</span>
      <div className="min-w-0">
        <Tooltip content={episode.overview || "No overview"}>
          <span className="block cursor-default truncate font-medium">{episode.title || "TBA"}</span>
        </Tooltip>
        <span className="block truncate text-xs text-muted-foreground md:hidden">
          {formatAirDate(episode.air_date)}
          {file ? ` · ${formatBytes(file.size)}` : ""}
        </span>
        {file && (
          <span className="hidden truncate tabular-nums text-[11px] text-muted-foreground md:block" title={file.relative_path}>
            <span className="font-medium">{formatBytes(file.size)}</span> · {file.relative_path}
          </span>
        )}
      </div>
      <span className="hidden text-xs text-muted-foreground tabular-nums md:block">{formatAirDate(episode.air_date)}</span>
      <span className="hidden md:block">
        {queued ? (
          <Link to="/activity/queue" className="text-xs text-info hover:underline">
            {Math.round(queued.progress * 100)}% · {formatEta(queued.remaining_time)}
          </Link>
        ) : (
          <Badge variant={badge} className="max-w-full truncate">
            {status.label}
          </Badge>
        )}
      </span>
      <div className="flex items-center justify-end">
        <Tooltip content="Automatic search">
          <Button variant="ghost" size="icon-sm" disabled={searching} aria-label={`Search for ${episodeCode(episode)}`} onClick={() => run.mutate({ name: "episode_search", seriesId: series.id, episodeIds: [episode.id] })}>
            {searching ? <Loader2 className="animate-spin" /> : <Search />}
          </Button>
        </Tooltip>
        <Tooltip content="Interactive search">
          <Button variant="ghost" size="icon-sm" aria-label={`Interactive search for ${episodeCode(episode)}`} onClick={onInteractive}>
            <SearchCheck />
          </Button>
        </Tooltip>
        {file && (
          <Tooltip content="Subtitles">
            <Button variant="ghost" size="icon-sm" aria-label={`Subtitles for ${episodeCode(episode)}`} onClick={() => setSubtitles(true)}>
              <Captions />
            </Button>
          </Tooltip>
        )}
        {file && (
          <Tooltip content="Downgrade">
            <Button variant="ghost" size="icon-sm" aria-label={`Downgrade ${episodeCode(episode)}`} onClick={onDowngrade}>
              <ArrowDownToLine />
            </Button>
          </Tooltip>
        )}
        {file && (
          <Tooltip content="Delete file">
            <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" aria-label={`Delete the file for ${episodeCode(episode)}`} onClick={() => setConfirm(true)}>
              <Trash2 />
            </Button>
          </Tooltip>
        )}
      </div>
      {file && (
        <EpisodeSubtitlesDialog
          fileId={file.id}
          seriesId={series.id}
          episodeId={episode.id}
          title={`${episodeCode(episode)}${episode.title ? ` · ${episode.title}` : ""}`}
          open={subtitles}
          onOpenChange={setSubtitles}
        />
      )}
      {file && (
        <ConfirmDialog
          open={confirm}
          onOpenChange={setConfirm}
          title={`Delete the File for ${episodeCode(episode)}?`}
          description={
            <>
              {recycleNote(recycleDays, "It")}
              <span className="mt-1 block tabular-nums text-xs break-all">{file.path}</span>
            </>
          }
          confirmLabel="Delete file"
          pending={removeFile.isPending}
          onConfirm={() => removeFile.mutate(file.id)}
        >
          <FreesNote frees={frees} />
        </ConfirmDialog>
      )}
    </div>
  );
}

function SeasonCard({
  series,
  season,
  episodes,
  open,
  onOpenChange,
  onInteractive,
  onDowngrade,
}: {
  series: Series;
  season: SeasonInfo;
  episodes: Episode[];
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onInteractive: (target: SearchTarget) => void;
  onDowngrade: (target: DowngradeTarget) => void;
}) {
  const updated = useSeriesUpdate(series);
  const run = useRunCommand();
  const queued = useQueuedEpisodes();
  const toggle = useMutation({
    mutationFn: () =>
      api<Series>(`/series/${series.id}`, {
        method: "PUT",
        body: { seasons: series.seasons.map((s) => ({ season_number: s.season_number, monitored: s.season_number === season.season_number ? !s.monitored : s.monitored })) },
      }),
    onSuccess: updated,
    onError: (e) => toast.error(errorMessage(e)),
  });
  const { episode_file_count: have, episode_count: want, total_episode_count: total, size_on_disk: size } = season.statistics;
  const pct = want ? Math.min(100, (have / want) * 100) : 0;
  const name = seasonName(season.season_number);
  const searching = useEpisodeSearchRunning(series.id, { seasonNumber: season.season_number });
  // its episodes in the download queue, each download once (a season pack covers them all)
  const downloading = episodes.filter((e) => queued.has(e.id));
  const downloads = [...new Set(downloading.map((e) => queued.get(e.id)!))];
  const progress = downloads.length ? downloads.reduce((n, d) => n + d.progress, 0) / downloads.length : 0;
  return (
    <Card className="overflow-hidden">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2 px-3 py-2.5 transition-colors hover:bg-accent/60 sm:px-4">
        <MonitorButton monitored={season.monitored} onToggle={() => toggle.mutate()} pending={toggle.isPending} label={name} size="icon-sm" />
        <button type="button" onClick={() => onOpenChange(!open)} className="flex min-w-0 flex-1 items-center gap-3 text-left" aria-expanded={open}>
          <span className="font-medium">{name}</span>
          <span className="flex items-center gap-2 text-xs text-muted-foreground tabular-nums">
            <span className="relative hidden h-1.5 w-20 overflow-hidden rounded-full bg-muted sm:block" aria-hidden>
              <span className={cn("absolute inset-y-0 left-0", have >= want && want > 0 ? "bg-success" : season.monitored ? "bg-primary" : "bg-muted-foreground/40")} style={{ width: `${pct}%` }} />
            </span>
            {have}/{want}
            <span className="hidden sm:inline">
              · {total} episode{total === 1 ? "" : "s"}
              {size ? ` · ${formatBytes(size)}` : ""}
            </span>
          </span>
          {downloading.length > 0 && (
            <span className="flex shrink-0 items-center gap-1 rounded-sm bg-info/15 px-1.5 py-0.5 text-xs font-medium text-info tabular-nums">
              <Download className="size-3" strokeWidth={2.5} />
              {downloading.length === 1 ? "1 downloading" : `${downloading.length} downloading`} · {Math.round(progress * 100)}%
            </span>
          )}
          <ChevronDown className={cn("ml-auto size-4 shrink-0 text-muted-foreground transition-transform", open && "rotate-180")} />
        </button>
        <div className="flex items-center">
          <Tooltip content={`Search ${name.toLowerCase()}`}>
            <Button variant="ghost" size="icon-sm" disabled={searching} aria-label={`Search ${name}`} onClick={() => run.mutate({ name: "episode_search", seriesId: series.id, seasonNumber: season.season_number })}>
              {searching ? <Loader2 className="animate-spin" /> : <Search />}
            </Button>
          </Tooltip>
          <Tooltip content="Interactive search">
            <Button variant="ghost" size="icon-sm" aria-label={`Interactive search for ${name}`} onClick={() => onInteractive({ season: season.season_number })}>
              <SearchCheck />
            </Button>
          </Tooltip>
          <Tooltip content={`Get subtitles for ${name.toLowerCase()}`}>
            <Button variant="ghost" size="icon-sm" aria-label={`Get subtitles for ${name}`} disabled={have === 0} onClick={() => run.mutate({ name: "subtitles_search", seriesId: series.id, seasonNumber: season.season_number })}>
              <Captions />
            </Button>
          </Tooltip>
          {have > 0 && (
            <Tooltip content="Downgrade">
              <Button variant="ghost" size="icon-sm" aria-label={`Downgrade ${name}`} onClick={() => onDowngrade({ season, episodes })}>
                <ArrowDownToLine />
              </Button>
            </Tooltip>
          )}
        </div>
      </div>
      {open &&
        (episodes.length === 0 ? (
          <p className="border-t px-4 py-4 text-sm text-muted-foreground">No episodes listed on TMDB yet.</p>
        ) : (
          [...episodes]
            .sort((a, b) => b.episode_number - a.episode_number)
            .map((e) => (
              <EpisodeRow
                key={e.id}
                series={series}
                episode={e}
                queued={queued.get(e.id)}
                onInteractive={() => onInteractive({ episode: e })}
                onDowngrade={() => onDowngrade({ episode: e })}
              />
            ))
        ))}
    </Card>
  );
}

/** The header's Interactive search: a season to search (straight in when there's one). */
function InteractiveSeasons({ series, onPick }: { series: Series; onPick: (season: number) => void }) {
  const seasons = [...series.seasons].sort((a, b) => (a.season_number === 0 ? 1 : b.season_number === 0 ? -1 : b.season_number - a.season_number));
  const button = (props: { onClick?: () => void }) => (
    <Button variant="outline" size="icon" aria-label="Interactive search" disabled={seasons.length === 0} {...props}>
      <SearchCheck />
    </Button>
  );
  if (seasons.length <= 1) {
    return <Tooltip content="Interactive search">{button({ onClick: () => seasons[0] && onPick(seasons[0].season_number) })}</Tooltip>;
  }
  return (
    <DropdownMenu>
      <Tooltip content="Interactive search">
        <DropdownMenuTrigger asChild>{button({})}</DropdownMenuTrigger>
      </Tooltip>
      <DropdownMenuContent align="start" className="max-h-80 overflow-y-auto">
        {seasons.map((s) => (
          <DropdownMenuItem key={s.season_number} onSelect={() => onPick(s.season_number)}>
            {seasonName(s.season_number)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function Seasons({ series, onInteractive, onDowngrade }: { series: Series; onInteractive: (target: SearchTarget) => void; onDowngrade: (target: DowngradeTarget) => void }) {
  const bySeason = useMemo(() => {
    const map = new Map<number, Episode[]>();
    for (const e of series.episodes ?? []) map.set(e.season_number, [...(map.get(e.season_number) ?? []), e]);
    return map;
  }, [series.episodes]);
  // Sonarr lists the latest season first with specials last, and opens the latest season.
  const seasons = [...series.seasons].sort((a, b) => (a.season_number === 0 ? 1 : b.season_number === 0 ? -1 : b.season_number - a.season_number));
  const [open, setOpen] = useState<Set<number>>(() => new Set(seasons.length ? [seasons[0].season_number] : []));
  if (seasons.length === 0) {
    return <EmptyState icon={Tv} title="No Seasons Yet" />;
  }
  return (
    <div className="flex flex-col gap-3">
      {seasons.map((s) => (
        <SeasonCard
          key={s.season_number}
          series={series}
          season={s}
          episodes={bySeason.get(s.season_number) ?? []}
          open={open.has(s.season_number)}
          onOpenChange={(on) =>
            setOpen((prev) => {
              const next = new Set(prev);
              if (on) next.add(s.season_number);
              else next.delete(s.season_number);
              return next;
            })
          }
          onInteractive={onInteractive}
          onDowngrade={onDowngrade}
        />
      ))}
    </div>
  );
}

// -- dialogs -------------------------------------------------------------------------------------------------

function InteractiveSearchDialog({ series, target, onClose }: { series: Series; target: SearchTarget | null; onClose: () => void }) {
  const qc = useQueryClient();
  // Replace the file (a switch for an episode with one): the pick takes its place whatever its quality
  const [replaceOn, setReplaceOn] = useState(false);
  const file = target !== null && "episode" in target ? target.episode.episode_file : null;
  const replacing = replaceOn ? file : null;
  const query = target === null ? "" : "episode" in target ? `episode_id=${target.episode.id}${replacing ? "&replace=true" : ""}` : `season_number=${target.season}`;
  const { data, isFetching, error, refetch } = useQuery({
    queryKey: ["episode-releases", series.id, query],
    queryFn: () => api<EpisodeReleaseResponse>(`/release/episode?series_id=${series.id}&${query}`),
    enabled: target !== null,
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });
  const label = target === null ? "" : "episode" in target ? `${episodeCode(target.episode)}${target.episode.title ? ` · ${target.episode.title}` : ""}` : seasonName(target.season);
  const [view, setView] = useState("releases");
  useEffect(() => {
    if (target !== null) {
      setView("releases");
      setReplaceOn(false);
    }
  }, [target]);
  const replace = replacing
    ? {
        mediaType: "tv" as const,
        fileIds: [replacing.id],
        onReplaced: () => {
          onClose();
          qc.invalidateQueries({ queryKey: ["series"] });
        },
      }
    : undefined;
  return (
    <Dialog open={target !== null} onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-h-[90vh] overflow-y-auto sm:max-w-6xl">
        <DialogHeader>
          <DialogTitle>Interactive Search</DialogTitle>
          <DialogDescription>
            {series.title} · {label}
            {replacing && (
              <span className="mt-0.5 block tabular-nums break-all">
                {replacing.relative_path} · {replacing.quality?.quality.name ?? "Unknown"} · {formatBytes(replacing.size)}
              </span>
            )}
          </DialogDescription>
        </DialogHeader>
        <Tabs value={view} onValueChange={setView}>
          <TabsList>
            <TabsTrigger value="releases">Releases</TabsTrigger>
            <TabsTrigger value="blocklist">Blocklist</TabsTrigger>
          </TabsList>
          <TabsContent value="blocklist">{view === "blocklist" && <SeriesBlocklist seriesId={series.id} />}</TabsContent>
          <TabsContent value="releases" className="flex flex-col gap-4">
            <GrabTargetContext.Provider value={{ seriesId: series.id, replace }}>
              <div className="flex items-center justify-end gap-4">
                {file && (
                  <label className="flex items-center gap-2 text-sm">
                    <Switch checked={replaceOn} onCheckedChange={setReplaceOn} />
                    Replace the file
                  </label>
                )}
                <Button variant="outline" size="sm" disabled={isFetching} onClick={() => refetch()}>
                  {isFetching ? <Loader2 className="animate-spin" /> : <RefreshCw />} Search again
                </Button>
              </div>
              {error ? (
                <EmptyState icon={UserSearch} title="Search Failed" description={errorMessage(error)} />
              ) : !data || (isFetching && !data.releases.length) ? (
                <ResultsSkeleton />
              ) : (
                <div className={cn("transition-opacity", isFetching && "opacity-60")}>
                  <Results data={data} />
                </div>
              )}
            </GrabTargetContext.Provider>
          </TabsContent>
        </Tabs>
      </DialogContent>
    </Dialog>
  );
}

function RenameDialog({ series, open, onOpenChange }: { series: Series; open: boolean; onOpenChange: (open: boolean) => void }) {
  const run = useRunCommand();
  const { data: naming } = useSettingsSection("tv_naming");
  const { data, isLoading } = useQuery({
    queryKey: ["rename", "series", series.id],
    queryFn: () => api<EpisodeRenamePreview[]>(`/series/${series.id}/rename`),
    enabled: open,
  });
  const renameOff = naming && naming.values.rename_episodes === false;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Rename Files</DialogTitle>
          <DialogDescription>
            Folder: <span className="tabular-nums text-xs break-all">{series.path}</span>
          </DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <Skeleton className="h-16 w-full" />
        ) : !data?.length ? (
          <p className="rounded-lg border border-dashed px-4 py-6 text-center text-sm text-muted-foreground">
            {renameOff ? (
              <>
                Renaming is turned off.{" "}
                <Link to="/settings/media-management" className="font-medium text-foreground underline">
                  Turn on "Rename episodes"
                </Link>{" "}
                to use the naming format.
              </>
            ) : (
              "Every file already matches the naming format."
            )}
          </p>
        ) : (
          <ul className="flex max-h-[55vh] flex-col gap-2 overflow-y-auto">
            {data.map((p) => (
              <li key={p.episode_file_id} className="rounded-lg border px-3 py-2.5 tabular-nums text-[13px]">
                <div className="break-all text-muted-foreground line-through decoration-destructive/60">{p.existing_path}</div>
                <div className="break-all text-success">{p.new_path}</div>
              </li>
            ))}
          </ul>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          <Button disabled={!data?.length || run.isPending} onClick={() => run.mutate({ name: "rename_series", seriesIds: [series.id] }, { onSuccess: () => onOpenChange(false) })}>
            <FilePen /> Rename {data?.length ? data.length : ""} file{data?.length === 1 ? "" : "s"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// -- history / blocklist ------------------------------------------------------------------------------------

function SeriesHistory({ seriesId }: { seriesId: number }) {
  const { data, isLoading } = useQuery({ queryKey: ["history", "series", seriesId], queryFn: () => api<HistoryPage>(`/history?series_id=${seriesId}&page_size=100`) });
  if (isLoading) return <Skeleton className="h-32 w-full" />;
  if (!data?.records.length) return <EmptyState icon={History} title="No History Yet" />;
  return (
    <Card className={cn("overflow-hidden", HISTORY_LIST)}>
      <div className={cn("hidden border-b px-5 py-2.5 text-xs font-medium text-muted-foreground", HISTORY_ROW)}>
        <span>Event</span>
        <span>Title</span>
        <span>Details</span>
        <span className="text-right">When</span>
      </div>
      {data.records.map((r) => (
        <HistoryRow key={r.id} record={r} showMovie={false} />
      ))}
    </Card>
  );
}

function SeriesBlocklist({ seriesId }: { seriesId: number }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({ queryKey: ["blocklist", "series", seriesId], queryFn: () => api<Paged<BlocklistItem>>(`/blocklist?series_id=${seriesId}&page_size=100`) });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/blocklist/${id}`, { method: "DELETE" }),
    onSuccess: () => qc.invalidateQueries({ queryKey: ["blocklist"] }),
    onError: (e) => toast.error(errorMessage(e)),
  });
  if (isLoading) return <Skeleton className="h-24 w-full" />;
  if (!data?.records.length) return <EmptyState icon={Ban} title="Nothing Blocklisted" />;
  return (
    <Card className="divide-y overflow-hidden">
      {data.records.map((b) => (
        <div key={b.id} className="flex items-start gap-3 px-5 py-3 text-sm">
          <div className="min-w-0 flex-1">
            <div className="font-medium [overflow-wrap:anywhere]">{b.source_title}</div>
            <div className="mt-0.5 text-xs text-muted-foreground">{[b.quality?.quality.name, b.indexer, b.message, relativeTime(b.date)].filter(Boolean).join(" · ")}</div>
          </div>
          <Tooltip content="Remove from blocklist">
            <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" onClick={() => remove.mutate(b.id)} aria-label={`Remove ${b.source_title} from the blocklist`}>
              <Trash2 />
            </Button>
          </Tooltip>
        </div>
      ))}
    </Card>
  );
}

// -- page -------------------------------------------------------------------------------------------------

const TIMES = ["", "once", "twice"];

/** The rewatch counter (Settings > Extras > Easter eggs): who has been through the show again, from Plex's history. */
function Rewatches({ seriesId }: { seriesId: number }) {
  const eggs = useExtras()?.easter_eggs ?? false;
  const { data } = useQuery({
    queryKey: ["serverstats", "rewatches", seriesId],
    queryFn: () => api<{ user: { name: string }; rewatched: number; plays: number }[]>(`/serverstats/rewatches/${seriesId}`),
    enabled: eggs,
    staleTime: 5 * 60_000,
  });
  const top = data?.[0];
  if (!eggs || !top) return null;
  return (
    <Tooltip content={`${top.plays.toLocaleString()} plays${data.length > 1 ? ` · ${data.slice(1).map((r) => `${r.user.name} ${TIMES[r.rewatched] ?? `${r.rewatched} times`}`).join(", ")}` : ""}`}>
      <span className="inline-flex cursor-default items-center gap-1 text-sm text-muted-foreground">
        <Repeat className="size-3.5" /> Rewatched {TIMES[top.rewatched] ?? `${top.rewatched} times`} by {top.user.name}
      </span>
    </Tooltip>
  );
}

export function SeriesDetailPage() {
  const plexUrl = usePlexWebUrl("tv", Number(useParams().id));
  const jellyfinUrl = useJellyfinWebUrl("tv", Number(useParams().id));
  const params = useParams();
  const navigate = useNavigate();
  const location = useLocation(); // a delete goes back where you came from (filters, scroll), as Back would
  const id = Number(params.id);
  const { data: series, isLoading, error } = useSeries(id);
  const { data: details } = useTitlePage("tv", series?.tmdb_id ?? 0);
  const run = useRunCommand();
  const searching = useCommandRunning("episode_search", undefined, id);
  const refreshing = useCommandRunning("refresh_series", undefined, id);
  const [tab, setTab] = useState("seasons");
  const [editing, setEditing] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [downgrading, setDowngrading] = useState<DowngradeTarget | null>(null);
  const [renaming, setRenaming] = useState(false);
  const [interactive, setInteractive] = useState<SearchTarget | null>(null);

  if (isLoading) {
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
  if (error || !series) {
    return (
      <EmptyState
        icon={Tv}
        title="Series Not Found"
        description={error ? errorMessage(error) : undefined}
        action={
          <Button variant="outline" asChild>
            <Link to="/tv">Back to TV</Link>
          </Button>
        }
      />
    );
  }

  const actions = (
    <>
      {plexUrl && <WatchOnPlex url={plexUrl} />}
      {jellyfinUrl && <WatchOnPlex url={jellyfinUrl} label="Watch on Jellyfin" variant={plexUrl ? "outline" : "default"} />}
      <Tooltip content="Search monitored">
        <Button variant="outline" size="icon" aria-label="Search monitored" onClick={() => run.mutate({ name: "episode_search", seriesId: series.id })} disabled={searching}>
          {searching ? <Loader2 className="animate-spin" /> : <Search />}
        </Button>
      </Tooltip>
      <InteractiveSeasons series={series} onPick={(season) => setInteractive({ season })} />
      <Tooltip content="Get subtitles">
        <Button variant="outline" size="icon" aria-label="Get subtitles" onClick={() => run.mutate({ name: "subtitles_search", seriesId: series.id })} disabled={series.statistics.episode_file_count === 0}>
          <Captions />
        </Button>
      </Tooltip>
      <Tooltip content="Refresh & scan">
        <Button variant="outline" size="icon" aria-label="Refresh & scan" onClick={() => run.mutate({ name: "refresh_series", seriesIds: [series.id] })} disabled={refreshing}>
          {refreshing ? <Loader2 className="animate-spin" /> : <RefreshCw />}
        </Button>
      </Tooltip>
      {series.statistics.episode_file_count > 0 && (
        <Tooltip content="Downgrade">
          <Button variant="outline" size="icon" aria-label="Downgrade" onClick={() => setDowngrading({ series: true })}>
            <ArrowDownToLine />
          </Button>
        </Tooltip>
      )}
      <Tooltip content="Edit">
        <Button variant="outline" size="icon" aria-label="Edit" onClick={() => setEditing(true)}>
          <Pencil />
        </Button>
      </Tooltip>
      <Tooltip content="Delete">
        <Button variant="outline" size="icon" aria-label="Delete" className="text-destructive" onClick={() => setDeleting(true)}>
          <Trash2 />
        </Button>
      </Tooltip>
    </>
  );

  return (
    <>
      <Header series={series} details={details} actions={actions} />
      {details && (
        <div className="mb-8 flex flex-col gap-8">
          <TitleFacts title={details} className="2xl:hidden" />
          <CastRow title={details} />
        </div>
      )}
      <Tabs value={tab} onValueChange={setTab}>
        <TabsList className="mb-4">
          <TabsTrigger value="seasons">Seasons</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>
        <TabsContent value="seasons">
          <Seasons series={series} onInteractive={setInteractive} onDowngrade={setDowngrading} />
        </TabsContent>
        <TabsContent value="history">{tab === "history" && <SeriesHistory seriesId={series.id} />}</TabsContent>
      </Tabs>
      {details && <Requests title={details} className="mt-10" />}
      <SimilarRow mediaType="tv" tmdbId={series.tmdb_id} className="mt-10" />
      <InteractiveSearchDialog series={series} target={interactive} onClose={() => setInteractive(null)} />
      <EditSeriesDialog
        series={series}
        open={editing}
        onOpenChange={setEditing}
        onRename={series.statistics.episode_file_count > 0 ? () => setRenaming(true) : undefined}
      />
      {downgrading && (
        <DowngradeDialog
          kind="tv"
          ids={[series.id]}
          open
          onOpenChange={(open) => !open && setDowngrading(null)}
          onDone={() => setDowngrading(null)}
          {...("episode" in downgrading
            ? {
                label: episodeCode(downgrading.episode),
                bytes: downgrading.episode.episode_file?.size ?? 0,
                episodeIds: [downgrading.episode.id],
                fileIds: downgrading.episode.episode_file ? [downgrading.episode.episode_file.id] : [],
              }
            : "season" in downgrading
              ? {
                  label: seasonName(downgrading.season.season_number),
                  bytes: downgrading.season.statistics.size_on_disk,
                  seasonNumber: downgrading.season.season_number,
                  fileIds: [...new Set(downgrading.episodes.flatMap((e) => (e.episode_file ? [e.episode_file.id] : [])))],
                }
              : { label: series.title, bytes: series.statistics.size_on_disk })}
        />
      )}
      <DeleteSeriesDialog series={series} open={deleting} onOpenChange={setDeleting} onDeleted={() => (location.key !== "default" ? navigate(-1) : navigate("/tv"))} />
      <RenameDialog series={series} open={renaming} onOpenChange={setRenaming} />
    </>
  );
}

