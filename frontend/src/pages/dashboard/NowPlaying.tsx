import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleStop, Loader2, MonitorPlay, Pause, Play as PlayIcon } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router";
import { toast } from "sonner";
import { ConfirmDialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger, Tooltip } from "@/components/ui/menus";
import { Label, Skeleton, UserAvatar } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useExtras } from "@/lib/extras";
import { type Activity, bandwidth, CATEGORIES, DECISION_LABEL, type NowPlaying, playTitle, plexImage, STILL_WATCHING } from "@/lib/serverstats";
import { capitalized, cn } from "@/lib/utils";
import { PlexPoster } from "@/pages/stats/ServerStatsPages";
import { MediaLink } from "@/components/titles/TitleCard";

/** The dashboard's Now Playing (mastarr/serverstats/activity.py): what's on Plex right now, on a black screen, one row
 * a stream with its poster blurred behind it. Asked every few seconds; the sidebar's count follows it. */

export function clock(ms: number): string {
  const s = Math.max(0, Math.round(ms / 1000));
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const sec = s % 60;
  return h ? `${h}:${String(m).padStart(2, "0")}:${String(sec).padStart(2, "0")}` : `${m}:${String(sec).padStart(2, "0")}`;
}

function quality(s: NowPlaying): string {
  if (s.media_type === "track") return [(s.source.audio_codec ?? s.stream.audio_codec)?.toUpperCase(), s.stream.bitrate ? `${s.stream.bitrate} kbps` : null].filter(Boolean).join(" · ") || "—";
  const source = s.source.resolution;
  const stream = s.stream.resolution;
  if (source && stream && source !== stream) return `${source} → ${stream}`;
  return stream ?? source ?? "—";
}

interface StreamClock {
  offset: number;
  at: number;
  moving: boolean;
}

/** Where a stream is now. Plex reports it every few seconds (and the page asks every few more), so between reports
 * a playing stream's clock runs on by itself, a second at a time; each report puts it right, unless it's only a few
 * seconds behind (Plex's report lags the picture, and the clock shouldn't jump back for that). Paused and buffering
 * streams hold at what Plex says. */
function useStreamOffset(s: NowPlaying): number {
  const moving = s.state === "playing" && !s.live && s.duration > 0;
  const [clock, setClock] = useState<StreamClock>(() => ({ offset: s.view_offset, at: Date.now(), moving }));
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    setClock((last) => {
      const at = Date.now();
      const running = last.moving ? last.offset + (at - last.at) : last.offset;
      const behind = running - s.view_offset;
      return { offset: moving && last.moving && behind > 0 && behind < 10_000 ? running : s.view_offset, at, moving };
    });
  }, [s.view_offset, moving]);
  useEffect(() => {
    if (!moving) return;
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [moving]);
  if (!moving || !clock.moving) return s.view_offset;
  return Math.min(s.duration, clock.offset + Math.max(0, now - clock.at));
}

/** Stops a stream (Plex Pass servers), with a message the viewer sees. */
function StopStream({ s, title }: { s: NowPlaying & { session_id: string }; title: string }) {
  const [open, setOpen] = useState(false);
  const [message, setMessage] = useState("");
  const queryClient = useQueryClient();
  const stop = useMutation({
    mutationFn: () => api(`/serverstats/activity/${encodeURIComponent(s.session_id)}/stop`, { method: "POST", body: { message } }),
    onSuccess: () => {
      toast.success(`Stopped ${s.user.name}'s stream`);
      setOpen(false);
      setMessage("");
      void queryClient.invalidateQueries({ queryKey: ["serverstats", "activity"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <>
      <Tooltip content="Stop stream">
        <button
          type="button"
          aria-label={`Stop ${s.user.name}'s stream`}
          onClick={() => setOpen(true)}
          className="-m-1 shrink-0 rounded-md p-1 text-muted-foreground transition-colors hover:bg-accent hover:text-destructive"
        >
          <CircleStop className="size-[18px]" />
        </button>
      </Tooltip>
      <ConfirmDialog
        open={open}
        onOpenChange={setOpen}
        title="Stop This Stream?"
        description={`${title} stops playing for ${s.user.name}.`}
        confirmLabel="Stop stream"
        pending={stop.isPending}
        onConfirm={() => stop.mutate()}
      >
        <div className="flex flex-col gap-1.5">
          <Label htmlFor={`stop-${s.session_id}`}>Message</Label>
          <Input id={`stop-${s.session_id}`} value={message} maxLength={200} placeholder="The server owner has ended the stream." onChange={(e) => setMessage(e.target.value)} />
        </div>
      </ConfirmDialog>
    </>
  );
}

/** One stream gets a big row; more share the width in normal ones. */
type RowSize = "large" | "normal" | "compact";

const ROW: Record<RowSize, { row: string; poster: string; title: string; sub: string; gap: string; avatar: string }> = {
  large: { row: "py-5", poster: "w-24", title: "text-[21px] leading-7", sub: "text-sm", gap: "gap-2.5", avatar: "size-5" },
  normal: { row: "py-4", poster: "w-16", title: "text-[17px]", sub: "text-sm", gap: "gap-2", avatar: "size-5" },
  compact: { row: "py-2.5", poster: "w-12", title: "text-sm leading-5", sub: "text-xs leading-4", gap: "gap-1", avatar: "size-4" },
};

const up = (v: string | null | undefined) => (v ? v.toUpperCase() : "?");

/** The decision pill opens what's sent and why: each stream's decision, the file against what the player gets, the
 * transcoder, and the reasons. */
function StreamDecision({ s }: { s: NowPlaying }) {
  const transcoding = s.decision === "transcode";
  const line = (label: string, decision: string | null, from: string, to: string) =>
    decision && (
      <div className="grid grid-cols-[72px_minmax(0,1fr)] gap-2">
        <span className="text-muted-foreground">{label}</span>
        <span>
          <span className={cn("font-medium", decision === "transcode" && "text-warning")}>{capitalized(decision)}</span>
          {from && <span className="text-muted-foreground"> · {decision === "transcode" && to && to !== from ? `${from} → ${to}` : from}</span>}
        </span>
      </div>
    );
  const res = (r: string | null) => (r ? ` ${r}` : "");
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn("shrink-0 rounded-sm px-1.5 py-0.5 text-xs font-medium transition-colors", transcoding ? "bg-warning/20 text-warning hover:bg-warning/30" : "bg-secondary text-foreground hover:bg-accent")}
        >
          {DECISION_LABEL[s.decision]}
          {s.transcode && <span className="font-normal opacity-80"> · {s.transcode.hardware ? "hw" : "sw"} {s.transcode.speed}×</span>}
        </button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-4 text-xs">
        <div className="mb-3 text-sm font-medium">{DECISION_LABEL[s.decision]}</div>
        <div className="flex flex-col gap-1.5">
          {line("Video", s.video_decision, `${up(s.source.video_codec)}${res(s.source.resolution)}`, `${up(s.stream.video_codec)}${res(s.stream.resolution)}`)}
          {line("Audio", s.audio_decision, up(s.source.audio_codec), up(s.stream.audio_codec))}
          {line("Subtitles", s.subtitle_decision, up(s.subtitle_codec), "")}
          {line("Container", s.source.container && s.stream.container && s.source.container !== s.stream.container ? "copy" : null, up(s.source.container), up(s.stream.container))}
          {s.transcode && (
            <div className="grid grid-cols-[72px_minmax(0,1fr)] gap-2">
              <span className="text-muted-foreground">Transcoder</span>
              <span>
                Decode {s.transcode.hw_decoding ? "hardware" : "software"} · encode {s.transcode.hw_encoding || s.transcode.hardware ? "hardware" : "software"} · {s.transcode.speed}×
                {s.transcode.throttled ? " · throttled" : ""}
              </span>
            </div>
          )}
        </div>
        {(s.why?.length ?? 0) > 0 && (
          <>
            <div className="mt-3 mb-1.5 font-medium">Why</div>
            <ul className="flex list-disc flex-col gap-1 pl-4">
              {s.why!.map((w) => (
                <li key={w}>{w}</li>
              ))}
            </ul>
          </>
        )}
      </PopoverContent>
    </Popover>
  );
}

function StreamRow({ s, size, className }: { s: NowPlaying; size: RowSize; className?: string }) {
  const look = ROW[size];
  const { primary, secondary } = playTitle(s);
  const offset = useStreamOffset(s);
  const progress = s.duration > 0 && !s.live ? Math.min(100, (offset / s.duration) * 100) : s.progress;
  const eggs = useExtras()?.easter_eggs ?? false;
  const category = CATEGORIES.find((c) => c.key === s.category);
  const music = s.media_type === "track";
  const backdrop = plexImage(s.thumb, 300, 450);
  const facts = [
    [s.player.title, s.player.platform].filter(Boolean).join(" · "),
    quality(s),
    `${s.player.location.toUpperCase()}${s.player.relayed ? " relayed" : ""}`,
    bandwidth(s.bandwidth),
  ].filter(Boolean);
  return (
    <li className={cn("relative isolate flex flex-1 items-center overflow-hidden px-5", look.row, className)}>
      {backdrop && <img src={backdrop} alt="" aria-hidden className="absolute inset-0 -z-10 size-full scale-125 object-cover opacity-[0.22] blur-2xl" />}
      <div className="flex w-full items-center gap-4">
        <MediaLink link={s.link} className="shrink-0">
          <PlexPoster path={s.thumb} title={primary} className={cn(look.poster, music && "aspect-square")} />
        </MediaLink>
        <div className={cn("flex min-w-0 flex-1 flex-col", look.gap)}>
          <div className="flex items-start gap-3">
            <div className="min-w-0 flex-1">
              <MediaLink link={s.link} className={cn("block truncate font-medium", look.title)} title={primary}>
                {primary}
              </MediaLink>
              <div className={cn("truncate text-muted-foreground", look.sub)}>{[secondary, s.year && !secondary ? s.year : null].filter(Boolean).join(" · ") || s.library}</div>
            </div>
            <StreamDecision s={s} />
            {s.session_id && <StopStream s={{ ...s, session_id: s.session_id }} title={primary} />}
          </div>
          <div className="flex min-w-0 items-center gap-2 text-xs text-muted-foreground">
            <UserAvatar name={s.user.name} src={s.user.thumb} className={look.avatar} />
            <span className="shrink-0 font-medium text-foreground">{s.user.name}</span>
            <span className={cn("size-1.5 shrink-0 rounded-[2px]", category?.swatch)} aria-label={category?.label} />
            <span className="truncate">{facts.join(" · ")}</span>
            {eggs && (s.binge ?? 0) >= STILL_WATCHING && (
              <Tooltip content={`Episode ${s.binge} of ${s.grandparent_title} in a row`}>
                <span className="shrink-0 rounded-sm bg-primary/15 px-1.5 py-0.5 text-[11px] font-medium text-primary">Are you still watching?</span>
              </Tooltip>
            )}
          </div>
          <div className="flex items-center gap-3">
            {s.state === "paused" ? (
              <Pause className="size-3.5 shrink-0 text-muted-foreground" aria-label="Paused" />
            ) : s.state === "buffering" ? (
              <Loader2 className="size-3.5 shrink-0 animate-spin text-muted-foreground" aria-label="Buffering" />
            ) : (
              <PlayIcon className="size-3.5 shrink-0 fill-current text-primary" aria-label="Playing" />
            )}
            <div className="h-1 flex-1 overflow-hidden rounded-full bg-secondary" aria-hidden>
              <div className="h-full origin-left rounded-full bg-primary transition-transform duration-1000 ease-linear" style={{ transform: `scaleX(${progress / 100})` }} />
            </div>
            <span className="shrink-0 text-xs text-muted-foreground tabular-nums">
              {clock(offset)} / {s.live ? "Live" : clock(s.duration)}
            </span>
          </div>
        </div>
      </div>
    </li>
  );
}

export function useActivity(enabled = true) {
  return useQuery({ queryKey: ["serverstats", "activity"], queryFn: () => api<Activity>("/serverstats/activity"), refetchInterval: 60_000, enabled }); // events bring changes; this only catches a missed one
}

/** Rows two side by side on wide windows, with lines between them; an odd last one takes the whole width. */
export function pairedRow(pair: boolean): string {
  return cn("[&:not(:first-child)]:border-t", pair && "xl:[&:nth-child(2)]:border-t-0 xl:odd:border-r xl:odd:last:col-span-2 xl:odd:last:border-r-0");
}

/** The Live tile's Now Playing: what's on Plex, a row a stream (two side by side on wide windows). */
export function NowPlayingStreams() {
  const { data, isLoading, error } = useActivity();
  const summary = data?.summary;
  const notice = error
    ? errorMessage(error)
    : data && !data.configured
      ? "notLinked"
      : data?.error && data.sessions.length === 0
        ? data.error
        : null;
  const sessions = data?.sessions ?? [];
  const pair = sessions.length > 1;
  return (
    <div className="relative border-t" aria-label="Now Playing">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-5 py-3">
        <h3 className="flex items-center gap-2 text-[15px] font-medium">
          <MonitorPlay className="size-4 text-muted-foreground" aria-hidden />
          Now Playing
        </h3>
        {summary && summary.streams > 0 && (
          <span className="text-sm text-muted-foreground tabular-nums">
            {summary.streams} stream{summary.streams === 1 ? "" : "s"}
            {summary.transcodes > 0 && <span className="text-warning"> · {summary.transcodes} transcoding</span>} · {bandwidth(summary.bandwidth)}
            {summary.wan_bandwidth > 0 && summary.lan_bandwidth > 0 && <> · {`${bandwidth(summary.wan_bandwidth)} remote`}</>}
          </span>
        )}
        {!isLoading && !notice && sessions.length === 0 && <span className="text-sm text-muted-foreground">Nothing is playing</span>}
        {notice === "notLinked" ? (
          <span className="text-sm text-muted-foreground">
            Plex isn't connected.{" "}
            <Link to="/settings/plex" className="font-medium text-primary hover:underline">
              Settings › Plex
            </Link>
          </span>
        ) : (
          notice && <span className="text-sm text-muted-foreground">{notice}</span>
        )}
      </div>
      {isLoading ? (
        <div className="grid gap-3 px-5 pb-5 xl:grid-cols-2">
          <Skeleton className="h-24 rounded-lg" />
          <Skeleton className="h-24 rounded-lg" />
        </div>
      ) : (
        sessions.length > 0 && (
          <ul className={cn("grid border-t", pair && "xl:grid-cols-2")}>
            {sessions.map((s) => (
              <StreamRow
                key={`${s.session_key}-${s.rating_key}`}
                s={s}
                size={pair ? "normal" : "large"}
                className={pairedRow(pair)}
              />
            ))}
          </ul>
        )
      )}
    </div>
  );
}
