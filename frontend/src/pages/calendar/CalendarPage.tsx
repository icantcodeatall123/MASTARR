import type { DatesSetArg, EventContentArg } from "@fullcalendar/core";
import dayGridPlugin from "@fullcalendar/daygrid";
import listPlugin from "@fullcalendar/list";
import FullCalendar from "@fullcalendar/react";
import timeGridPlugin from "@fullcalendar/timegrid";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { CalendarDays, CalendarSync, ChevronLeft, ChevronRight, Copy, Film, Loader2, Tv } from "lucide-react";
import { useMemo, useRef, useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { CertificationBadge, Poster, formatVotes } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { HoverCard, HoverCardContent, HoverCardTrigger } from "@/components/ui/menus";
import { Checkbox, Label, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser } from "@/lib/auth";
import { type CalendarStatus, STATUS_STYLE, calendarStatus, eventStart, eventSubtitle } from "@/lib/calendar";
import { useQueuedMovies } from "@/lib/movies";
import { useQueuedEpisodes } from "@/lib/tv";
import type { CalendarEvent } from "@/lib/types";
import { cn } from "@/lib/utils";
import { Countdowns } from "./Countdowns";

type View = "dayGridMonth" | "timeGridWeek" | "agenda";
const VIEWS: { value: View; label: string }[] = [
  { value: "dayGridMonth", label: "Month" },
  { value: "timeGridWeek", label: "Week" },
  { value: "agenda", label: "Agenda" },
];
const PREFS_KEY = "mastarr.calendar";

interface Prefs {
  view: View;
  movies: boolean;
  tv: boolean;
  monitoredOnly: boolean;
}

function loadPrefs(): Prefs {
  const fallback: Prefs = { view: window.matchMedia("(max-width: 639px)").matches ? "agenda" : "dayGridMonth", movies: true, tv: true, monitoredOnly: true };
  try {
    return { ...fallback, ...JSON.parse(localStorage.getItem(PREFS_KEY) ?? "{}") };
  } catch {
    return fallback;
  }
}

interface Shown {
  event: CalendarEvent;
  status: CalendarStatus;
  progress: number | null;
}

/** `showTime`: the month grid has no time axis; the week and agenda views show the time themselves. */
function EventChip({ shown, showTime, onOpen }: { shown: Shown; showTime: boolean; onOpen?: () => void }) {
  const { event: e, status, progress } = shown;
  const style = STATUS_STYLE[status];
  const time = e.all_day || !showTime ? null : eventStart(e).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
  return (
    <HoverCard openDelay={300} closeDelay={60}>
      <HoverCardTrigger asChild>
        <button
          type="button"
          onClick={onOpen}
          className={cn(
            "flex w-full min-w-0 flex-col overflow-hidden rounded-md border-l-[3px] px-1.5 py-0.5 text-left text-[11.5px] leading-tight text-foreground transition-colors hover:brightness-110",
            style.chip,
            !onOpen && "cursor-default",
          )}
        >
          <span className="flex min-w-0 items-center gap-1">
            {e.kind === "movie" ? <Film className="size-3 shrink-0 opacity-70" /> : <Tv className="size-3 shrink-0 opacity-70" />}
            <span className="truncate font-medium">{e.title}</span>
          </span>
          <span className="truncate opacity-80">{[time, eventSubtitle(e), e.kind === "episode" && e.premiere ? "Premiere" : null].filter(Boolean).join(" · ")}</span>
          {progress !== null && (
            <span className="mt-0.5 h-1 w-full overflow-hidden rounded-full bg-info/20" aria-label={`${Math.round(progress * 100)}% downloaded`}>
              <span className="block h-full bg-info" style={{ width: `${Math.max(4, progress * 100)}%` }} />
            </span>
          )}
        </button>
      </HoverCardTrigger>
      <HoverCardContent side="right" align="start" className="hidden w-80 sm:block">
        <div className="flex gap-3 text-sm">
          <Poster path={e.poster_path} title={e.title} mediaType={e.kind === "movie" ? "movie" : "tv"} size="w185" className="w-16 shrink-0" />
          <div className="flex min-w-0 flex-col gap-1.5">
            <div className="font-medium">
              {e.title} {e.year > 0 && <span className="font-normal text-muted-foreground">({e.year})</span>}
            </div>
            <div className="text-xs text-muted-foreground">
              {e.kind === "episode" ? `${eventSubtitle(e)}${e.episode_title && e.series_type !== "daily" ? ` · ${e.episode_title}` : ""}` : eventSubtitle(e)}
              {" · "}
              {e.all_day ? eventStart(e).toLocaleDateString(undefined, { dateStyle: "medium" }) : eventStart(e).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <CertificationBadge value={e.certification} />
              {e.imdb_rating != null && (
                <span className="inline-flex h-5 items-center gap-1 rounded-md bg-[#f5c518]/15 px-1.5 text-[11px] font-medium">
                  <span className="rounded-[3px] bg-[#f5c518] px-1 text-[9px] leading-3.5 font-semibold text-black">IMDb</span>
                  {e.imdb_rating.toFixed(1)}
                  <span className="font-normal text-muted-foreground">{formatVotes(e.imdb_votes)}</span>
                </span>
              )}
            </div>
            <div className="flex items-center gap-1.5 text-xs">
              <span className={cn("size-2 rounded-full", style.dot)} />
              {style.label}
              {progress !== null && <span className="text-muted-foreground">· {Math.round(progress * 100)}%</span>}
              {e.quality && <span className="text-muted-foreground">· {e.quality}</span>}
            </div>
          </div>
        </div>
      </HoverCardContent>
    </HoverCard>
  );
}

function Legend() {
  return (
    <div className="mt-4 flex flex-wrap gap-x-4 gap-y-1.5 text-xs text-muted-foreground">
      {(Object.keys(STATUS_STYLE) as CalendarStatus[]).map((s) => (
        <span key={s} className="inline-flex items-center gap-1.5">
          <span className={cn("size-2.5 rounded-full", STATUS_STYLE[s].dot)} />
          {STATUS_STYLE[s].label}
        </span>
      ))}
    </div>
  );
}

/** Radarr's and Sonarr's iCal link modal: the feed URL with the API key and the chosen options. */
function FeedDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const { data: key, error } = useQuery({ queryKey: ["settings", "general", "api-key"], queryFn: () => api<{ api_key: string }>("/settings/general/api-key"), enabled: open, staleTime: Infinity });
  const [opts, setOpts] = useState({ pastDays: "7", futureDays: "28", media: "all", unmonitored: false, premieresOnly: false, asAllDay: false, tags: "" });
  const params = new URLSearchParams({ apikey: key?.api_key ?? "", pastDays: opts.pastDays || "7", futureDays: opts.futureDays || "28" });
  if (opts.media !== "all") params.set("media", opts.media);
  if (opts.unmonitored) params.set("unmonitored", "true");
  if (opts.premieresOnly) params.set("premieresOnly", "true");
  if (opts.asAllDay) params.set("asAllDay", "true");
  if (opts.tags.trim()) params.set("tags", opts.tags.trim());
  const url = `${window.location.origin}/api/v1/calendar/mastarr.ics?${params}`;
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(url);
      toast.success("Feed URL copied");
    } catch {
      toast.error("Couldn't copy; select the URL and copy it instead");
    }
  };
  const flags = [
    ["unmonitored", "Include unmonitored"],
    ["premieresOnly", "Season premieres only"],
    ["asAllDay", "Show episodes as all-day events"],
  ] as const;
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Subscribe to the Calendar</DialogTitle>
          <DialogDescription>It contains your API key: keep it private.</DialogDescription>
        </DialogHeader>
        <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="feed-past">Past days</Label>
            <Input id="feed-past" type="number" min={0} max={365} value={opts.pastDays} onChange={(e) => setOpts({ ...opts, pastDays: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="feed-future">Future days</Label>
            <Input id="feed-future" type="number" min={0} max={365} value={opts.futureDays} onChange={(e) => setOpts({ ...opts, futureDays: e.target.value })} />
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="feed-media">Include</Label>
            <Select
              id="feed-media"
              value={opts.media}
              onValueChange={(media) => setOpts({ ...opts, media })}
              options={[
                { value: "all", label: "Movies and TV" },
                { value: "movie", label: "Movies" },
                { value: "tv", label: "TV" },
              ]}
            />
          </div>
          <div className="flex flex-col gap-1.5 sm:col-span-3">
            <Label htmlFor="feed-tags">Tags</Label>
            <Input id="feed-tags" value={opts.tags} onChange={(e) => setOpts({ ...opts, tags: e.target.value })} placeholder="Optional, comma separated" />
          </div>
          <div className="flex flex-col gap-2 sm:col-span-3">
            {flags.map(([k, label]) => (
              <label key={k} className="flex items-center gap-2 text-sm">
                <Checkbox checked={opts[k]} onCheckedChange={(on) => setOpts({ ...opts, [k]: on === true })} />
                {label}
              </label>
            ))}
          </div>
        </div>
        {error ? (
          <p className="text-sm text-destructive">{errorMessage(error)}</p>
        ) : (
          <div className="flex gap-2">
            <Input readOnly value={key ? url : "Loading…"} onFocus={(e) => e.target.select()} className="tabular-nums text-xs" aria-label="Feed URL" />
            <Button variant="outline" size="icon" onClick={copy} disabled={!key} aria-label="Copy feed URL">
              <Copy />
            </Button>
          </div>
        )}
        {key && (
          <a href={url.replace(/^https?:/, "webcal:")} className="w-fit text-sm font-medium text-primary hover:underline">
            Open in your calendar app
          </a>
        )}
      </DialogContent>
    </Dialog>
  );
}

export function CalendarPage() {
  const user = useCurrentUser();
  const navigate = useNavigate();
  const ref = useRef<FullCalendar>(null);
  const [prefs, setPrefsState] = useState<Prefs>(loadPrefs);
  const [range, setRange] = useState<{ start: string; end: string; title: string; view: string } | null>(null);
  const [feedOpen, setFeedOpen] = useState(false);
  const setPrefs = (patch: Partial<Prefs>) =>
    setPrefsState((prev) => {
      const next = { ...prev, ...patch };
      try {
        localStorage.setItem(PREFS_KEY, JSON.stringify(next));
      } catch {
        /* private mode */
      }
      return next;
    });

  const { data, isFetching } = useQuery({
    queryKey: ["calendar", range?.start, range?.end, !prefs.monitoredOnly],
    queryFn: () => api<CalendarEvent[]>(`/calendar?${new URLSearchParams({ start: range!.start, end: range!.end, unmonitored: String(!prefs.monitoredOnly) })}`),
    enabled: range !== null,
    placeholderData: keepPreviousData,
  });
  const queuedMovies = useQueuedMovies();
  const queuedEpisodes = useQueuedEpisodes();

  const events = useMemo(() => {
    const now = new Date();
    return (data ?? [])
      .filter((e) => (e.kind === "movie" ? prefs.movies : prefs.tv))
      .map((e) => {
        const queued = e.kind === "movie" ? queuedMovies.get(e.movie_id ?? -1) : queuedEpisodes.get(e.episode_id ?? -1);
        const shown: Shown = { event: e, status: calendarStatus(e, Boolean(queued), now), progress: queued ? queued.progress : null };
        return { id: e.id, title: e.title, start: e.all_day ? e.start.slice(0, 10) : e.start, end: e.end ?? undefined, allDay: e.all_day, extendedProps: { shown } };
      });
  }, [data, prefs.movies, prefs.tv, queuedMovies, queuedEpisodes]);

  const open = (e: CalendarEvent) => {
    // a pending request isn't in the library yet: its title page is where it can be seen (and approved)
    if (e.requested) return () => navigate(`/title/${e.kind === "movie" ? "movie" : "tv"}/${e.tmdb_id}`);
    if (!user.is_admin) return undefined;
    return () => navigate(e.kind === "movie" ? `/movies/${e.movie_id}` : `/tv/${e.series_id}`);
  };
  const calendar = () => ref.current?.getApi();
  const changeView = (view: View) => {
    setPrefs({ view });
    calendar()?.changeView(view);
  };

  return (
    <>
      <PageHeader
        title="Calendar"
       
        actions={
          user.is_admin && (
            <Button variant="outline" onClick={() => setFeedOpen(true)}>
              <CalendarSync /> iCal feed
            </Button>
          )
        }
      />
      <Countdowns />
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="flex items-center gap-1">
          <Button variant="outline" size="icon-sm" onClick={() => calendar()?.prev()} aria-label="Previous">
            <ChevronLeft />
          </Button>
          <Button variant="outline" size="sm" onClick={() => calendar()?.today()}>
            Today
          </Button>
          <Button variant="outline" size="icon-sm" onClick={() => calendar()?.next()} aria-label="Next">
            <ChevronRight />
          </Button>
        </div>
        <h2 className="min-w-0 flex-1 truncate text-lg font-medium">
          {range?.title}
          {isFetching && <Loader2 className="ml-2 inline size-4 animate-spin text-muted-foreground" />}
        </h2>
        <div className="flex items-center gap-1 rounded-lg border p-0.5">
          {VIEWS.map((v) => (
            <Button key={v.value} variant={prefs.view === v.value ? "secondary" : "ghost"} size="sm" className="h-7" onClick={() => changeView(v.value)} aria-pressed={prefs.view === v.value}>
              {v.label}
            </Button>
          ))}
        </div>
      </div>
      <div className="mb-4 flex flex-wrap items-center gap-x-5 gap-y-2 text-sm">
        <label className="flex items-center gap-2">
          <Checkbox checked={prefs.movies} onCheckedChange={(on) => setPrefs({ movies: on === true })} />
          <Film className="size-4 text-muted-foreground" /> Movies
        </label>
        <label className="flex items-center gap-2">
          <Checkbox checked={prefs.tv} onCheckedChange={(on) => setPrefs({ tv: on === true })} />
          <Tv className="size-4 text-muted-foreground" /> TV
        </label>
        <label className="flex items-center gap-2">
          <Switch checked={prefs.monitoredOnly} onCheckedChange={(monitoredOnly) => setPrefs({ monitoredOnly })} />
          Monitored only
        </label>
      </div>
      <div className="mastarr-calendar rounded-xl border bg-card p-2 sm:p-3">
        <FullCalendar
          ref={ref}
          plugins={[dayGridPlugin, timeGridPlugin, listPlugin]}
          initialView={prefs.view}
          views={{ agenda: { type: "list", duration: { weeks: 4 } } }}
          headerToolbar={false}
          // the week view scrolls inside a fixed height, opening at the evening
          height={range?.view === "timeGridWeek" ? 680 : "auto"}
          scrollTime="17:00:00"
          firstDay={1}
          nowIndicator
          dayMaxEvents={4}
          eventDisplay="block"
          events={events}
          datesSet={(arg: DatesSetArg) => setRange({ start: arg.start.toISOString(), end: arg.end.toISOString(), title: arg.view.title, view: arg.view.type })}
          eventContent={(arg: EventContentArg) => {
            const shown = arg.event.extendedProps.shown as Shown;
            return <EventChip shown={shown} showTime={arg.view.type === "dayGridMonth"} onOpen={open(shown.event)} />;
          }}
          noEventsContent={() => (
            <EmptyState icon={CalendarDays} title="Nothing in This Period" className="m-4 py-10" />
          )}
        />
      </div>
      <Legend />
      {user.is_admin && <FeedDialog open={feedOpen} onOpenChange={setFeedOpen} />}
    </>
  );
}
