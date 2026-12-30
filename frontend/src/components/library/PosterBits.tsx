import { ArrowUp, Ban, Book, BookCheck, BookDashed, CalendarClock, ChartPie, Check, Clock, Download, Eye, EyeClosed, Flag, Hourglass, Info, type LucideIcon, Pause, Popcorn, RadioTower, Trophy, Tv, Video } from "lucide-react";
import { createContext, type ReactNode, type RefObject, useContext, useEffect, useRef, useState } from "react";
import { Popover, PopoverAnchor, PopoverPanel, PopoverTrigger } from "@/components/ui/menus";
import { AVAILABILITY } from "@/lib/requests";
import type { Availability, MediaType } from "@/lib/types";
import { cn } from "@/lib/utils";

/* Every mark a poster card carries, one meaning each, in the tray under the poster (the poster options list them).
 * Everything a card says about its title is here: nothing is drawn on the poster or fades it.
 *
 * - a library title's monitoring, first: an open eye while it's monitored (gray when it's monitored without a quality
 *   profile: managed by hand), a closed one when it's unmonitored;
 * - what it is, on pages that mix movies and series: a movie camera or a TV;
 * - a title in your library, how much of it is on disk (one mark): a book with a tick (all of it), a dashed book
 *   (some of a series' episodes), a down arrow (downloading now), a calendar (not out yet), a plain book (none of it:
 *   red while it's out and wanted, gray when Mastarr isn't looking for it);
 * - below the profile's cutoff: an up arrow (an upgrade is wanted), a pause (the upgrade search gave up);
 * - a title you don't have (Discover, Similar, people's pages): its availability on the media server (a tick, a pie,
 *   an hourglass once a request is approved, a clock once requested, a ban when blocklisted), and popcorn while it's
 *   only in cinemas. The down arrow only ever means a download in the queue now.
 *
 * Every tray has an info button at its right end: a click slides the title's details out beside the card, one size
 * for every title (as tall as the poster and its tray, PANEL_WIDTH wide; longer details wrap and scroll). */

/** px: the tray's height under a poster (a card is the poster and this; layout maths in the grids use it). */
export const TRAY_HEIGHT = 28;

/** px of the tray tucked in behind the poster's rounded bottom corners, so the two read as one piece. */
const TUCK = 6;

/** The tray along the bottom of a poster, as wide as it, with its marks from the left and `info` at the right end.
 * Nothing sits on the poster itself, so custom posters' titles stay clear. Its marks shrink on narrow cards
 * (`.poster-tray` in index.css). */
function PosterTray({ children, info }: { children?: ReactNode; info?: ReactNode }) {
  return (
    <div className="poster-tray flex min-w-0 shrink-0 items-center gap-1 overflow-hidden rounded-b-md bg-muted px-1.5" style={{ height: TRAY_HEIGHT + TUCK, marginTop: -TUCK, paddingTop: TUCK }}>
      {children}
      {info && <div className="ml-auto flex shrink-0">{info}</div>}
    </div>
  );
}

/** A poster card's artwork: the `Poster` (painted over the tray's tucked edge) with its tray under it. The card is as
 * wide as the poster and `TRAY_HEIGHT` taller; the title and the lines under it run the whole width. */
export function PosterFrame({ poster, marks, info, className }: { poster: ReactNode; marks?: ReactNode; info?: ReactNode; className?: string }) {
  const frame = useRef<HTMLDivElement>(null);
  return (
    <div ref={frame} className={cn("flex flex-col", className)}>
      <div className="relative z-[1] min-w-0">{poster}</div>
      <FrameContext value={frame}>
        <PosterTray info={info}>{marks}</PosterTray>
      </FrameContext>
    </div>
  );
}

// The poster and its tray, which the info panel lines up with
const FrameContext = createContext<RefObject<HTMLDivElement | null> | null>(null);

/** px: the info panel's width, the same for every title. */
export const PANEL_WIDTH = 320;
const PANEL_GAP = 6;
const EDGE = 16;

/** In a row that scrolls sideways (`data-scroll-row`: ScrollRow), the posters slide left until the panel fits to the
 * right of the card (the row's end is padded when it can't scroll that far). Resolves once the row has stopped, with
 * the way back. */
function makeRoom(card: HTMLElement): Promise<() => void> {
  const row = card.closest<HTMLElement>("[data-scroll-row]");
  // the page's width less its scrollbar, as the panel's placement measures it (and a little to spare)
  const need = card.getBoundingClientRect().right + PANEL_GAP + PANEL_WIDTH + EDGE + 4 - document.documentElement.clientWidth;
  if (!row || need <= 0) return Promise.resolve(() => {});
  const pad = Math.max(0, Math.ceil(need - (row.scrollWidth - row.clientWidth - row.scrollLeft)));
  const before = row.style.paddingRight;
  if (pad) row.style.paddingRight = `${pad}px`;
  // the row's scroll snap would pull a short slide back to the card before; off while the panel is out
  const snap = row.style.scrollSnapType;
  row.style.scrollSnapType = "none";
  return new Promise((resolve) => {
    let moved = false;
    const done = () => {
      if (moved) return;
      moved = true;
      row.removeEventListener("scrollend", done);
      resolve(() => {
        if (pad) row.scrollBy({ left: -pad, behavior: "smooth" });
        window.setTimeout(() => {
          row.style.paddingRight = before;
          row.style.scrollSnapType = snap;
        }, pad ? 450 : 0);
      });
    };
    row.addEventListener("scrollend", done);
    window.setTimeout(done, 1200);
    row.scrollBy({ left: need, behavior: "smooth" });
  });
}

/** The tray's info button: a click slides `children` (the title's details) out beside the card, as tall as the poster
 * and its tray (`.poster-info` in index.css); scrolling or a click anywhere else slides it back. In a row
 * near the window's right edge the row slides left first, so the panel always opens on the right. It sits inside the
 * card's link, so its clicks (and the panel's, which React bubbles through the portal) never reach the link. */
export function InfoButton({ title, children }: { title: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const frame = useContext(FrameContext);
  const panel = useRef<HTMLDivElement>(null);
  const undo = useRef<(() => void) | null>(null);
  const opening = useRef(false);
  useEffect(() => {
    if (open || !undo.current) return;
    undo.current();
    undo.current = null;
  }, [open]);
  const toggle = async () => {
    if (open) return setOpen(false);
    if (opening.current) return;
    opening.current = true;
    undo.current = frame?.current ? await makeRoom(frame.current) : null;
    opening.current = false;
    setOpen(true);
  };
  useEffect(() => {
    if (!open) return;
    const close = (e: Event) => {
      if (!(e.target instanceof Node && panel.current?.contains(e.target))) setOpen(false);
    };
    window.addEventListener("scroll", close, { capture: true, passive: true });
    window.addEventListener("resize", close);
    return () => {
      window.removeEventListener("scroll", close, { capture: true });
      window.removeEventListener("resize", close);
    };
  }, [open]);
  return (
    <Popover open={open} onOpenChange={(o) => !o && setOpen(false)}>
      {frame && <PopoverAnchor virtualRef={frame as RefObject<HTMLDivElement>} />}
      <PopoverTrigger asChild>
        <button
          type="button"
          aria-label={`About ${title}`}
          title="Details"
          className={cn(MARK, "text-muted-foreground transition-colors hover:bg-foreground/10 hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none", open && "bg-foreground/10 text-foreground")}
          onClick={(e) => {
            e.preventDefault();
            e.stopPropagation();
            void toggle();
          }}
        >
          <Info className="size-[15px]" strokeWidth={2.25} />
        </button>
      </PopoverTrigger>
      <PopoverPanel
        ref={panel}
        side="right"
        align="start"
        sideOffset={6}
        collisionPadding={16}
        onOpenAutoFocus={(e) => e.preventDefault()} // focusing it would scroll the page, which closes it
        className="poster-info z-50 overflow-y-auto overscroll-contain rounded-md bg-muted p-4 text-left break-words text-foreground outline-none"
        style={{ width: PANEL_WIDTH }}
        onClick={(e) => e.stopPropagation()}
      >
        {children}
      </PopoverPanel>
    </Popover>
  );
}

const MARK = "flex size-5 shrink-0 items-center justify-center rounded-full";
const NEUTRAL = "bg-foreground/10 text-foreground/75";

function Mark({ icon: Icon, tone, label, stroke = 2.5 }: { icon: LucideIcon; tone: string; label: string; stroke?: number }) {
  return (
    <span role="img" aria-label={label} title={label} className={cn(MARK, tone)}>
      <Icon className="size-[12.5px]" strokeWidth={stroke} />
    </span>
  );
}

/** Whether a series has ended (a finish flag) or is still airing (a radio tower); none for one that hasn't begun. */
export function SeriesStatusMark({ status }: { status: string | null }) {
  if (status === "ended") return <Mark icon={Flag} tone={NEUTRAL} label="Ended" />;
  if (status === "continuing") return <Mark icon={RadioTower} tone={NEUTRAL} label="Still airing" />;
  return null;
}

/** A movie camera for a movie, a TV for a series (only where a page mixes them). */
export function MediaMark({ mediaType }: { mediaType: MediaType }) {
  return mediaType === "movie" ? <Mark icon={Video} tone={NEUTRAL} label="Movie" /> : <Mark icon={Tv} tone={NEUTRAL} label="Series" />;
}

/** How much of a library title is on disk. */
export type LibraryState = "downloaded" | "partial" | "downloading" | "notOut" | "missing" | "notDownloaded";

export const LIBRARY_STATES: Record<LibraryState, { icon: LucideIcon; tone: string; label: string }> = {
  downloaded: { icon: BookCheck, tone: "bg-action text-white", label: "Downloaded" },
  partial: { icon: BookDashed, tone: "bg-warning text-black", label: "Partly downloaded" },
  downloading: { icon: Download, tone: "bg-info text-black", label: "Downloading" },
  notOut: { icon: CalendarClock, tone: NEUTRAL, label: "Not out yet" },
  missing: { icon: Book, tone: "bg-destructive text-white", label: "Missing" },
  notDownloaded: { icon: Book, tone: NEUTRAL, label: "Not downloaded" },
};

/** The one mark for a library title's files; `label` says more than the state's own words (a download's progress, a
 * series' episode counts). */
export function LibraryMark({ state, label }: { state: LibraryState; label?: string }) {
  const { icon, tone, label: fallback } = LIBRARY_STATES[state];
  return <Mark icon={icon} tone={tone} label={label ?? fallback} />;
}

/** A library title's monitoring, first in its tray: an open eye while it's monitored (gray when it's monitored without
 * a quality profile), a closed one when it's unmonitored (both managed by hand: nothing is searched or grabbed
 * automatically). */
export function MonitoredMark({ monitored, profile = true }: { monitored: boolean; profile?: boolean }) {
  const [Icon, tone, label] = !monitored
    ? [EyeClosed, "text-muted-foreground", "Unmonitored"]
    : profile
      ? [Eye, "text-primary", "Monitored"]
      : [Eye, "text-muted-foreground", "No quality profile"];
  return (
    <span role="img" aria-label={label} title={label} className={MARK}>
      <Icon className={cn("size-4", tone)} strokeWidth={2.25} />
    </span>
  );
}

/** Monitored or not, beside a name in lists and tables: the open eye or the closed one. */
export function MonitoredIcon({ monitored }: { monitored: boolean }) {
  return monitored ? (
    <Eye className="size-3.5 shrink-0 text-primary" aria-label="Monitored" />
  ) : (
    <EyeClosed className="size-3.5 shrink-0 text-muted-foreground" aria-label="Unmonitored" />
  );
}

/** Below the profile's cutoff: an up arrow while an upgrade is wanted, a pause once the scheduled upgrade search gave
 * up (Settings > Indexers > Options). */
export function CutoffMark({ stopped, label }: { stopped: boolean; label: string }) {
  return <Mark icon={stopped ? Pause : ArrowUp} tone={cn("text-white", stopped ? "bg-destructive" : "bg-warning")} label={label} stroke={3} />;
}

/** Oscars week's Best Picture winner: a gold trophy. */
export function WinnerMark() {
  return <Mark icon={Trophy} tone="bg-[#d4af37] text-black" label="Best Picture winner" />;
}

/** A movie showing in cinemas that isn't out to download yet: popcorn. */
export function CinemaMark() {
  return <Mark icon={Popcorn} tone={NEUTRAL} label="In theaters" />;
}

const TONE = {
  success: "bg-success text-black",
  info: "bg-info text-black",
  warning: "bg-warning text-black",
  secondary: "bg-secondary text-secondary-foreground",
  destructive: "bg-destructive text-destructive-foreground",
} as const;

const AVAILABILITY_ICON: Record<Availability, LucideIcon> = { available: Check, partially_available: ChartPie, processing: Hourglass, requested: Clock, blocklisted: Ban };

/** A title you don't have: its availability on the media server (a tick when it's available, a pie when part of it is,
 * an hourglass once a request is approved and on its way, a clock once requested, a ban when blocklisted). */
export function AvailabilityMark({ availability }: { availability: Availability }) {
  const { label, badge } = AVAILABILITY[availability];
  return <Mark icon={AVAILABILITY_ICON[availability]} tone={TONE[badge]} label={label} stroke={availability === "available" ? 3 : 2.5} />;
}

/** What a Discover-style card says about having a title: in your library, the one library mark its library page shows
 * (`libraryState`, from the server: downloading only while it's in the queue); otherwise its availability, if any. */
export function OwnershipMarks({ inLibrary, libraryState, availability }: { inLibrary: boolean; libraryState?: LibraryState | null; availability?: Availability | null }) {
  if (!inLibrary) return availability ? <AvailabilityMark availability={availability} /> : null;
  // without the server's word, what the media server has of it; never "downloading" from a request's status
  const state: LibraryState = libraryState ?? (availability === "available" ? "downloaded" : availability === "partially_available" ? "partial" : "notDownloaded");
  return <LibraryMark state={state} />;
}

/** The marks a library page uses, for the poster options popover. */
export function MarkLegend({ states, seriesStatus = false }: { states: LibraryState[]; seriesStatus?: boolean }) {
  const row = "flex items-center gap-2.5";
  return (
    <div className="flex flex-col gap-1.5 px-2 pt-1 pb-1.5 text-xs text-muted-foreground">
      <span className={row}>
        <MonitoredMark monitored />
        Monitored
      </span>
      <span className={row}>
        <MonitoredMark monitored profile={false} />
        No quality profile
      </span>
      <span className={row}>
        <MonitoredMark monitored={false} />
        Unmonitored
      </span>
      {states.map((state) => (
        <span key={state} className={row}>
          <LibraryMark state={state} />
          {LIBRARY_STATES[state].label}
        </span>
      ))}
      <span className={row}>
        <CutoffMark stopped={false} label="Below cutoff" />
        Below the cutoff: an upgrade is wanted
      </span>
      <span className={row}>
        <CutoffMark stopped label="Upgrade search stopped" />
        Below the cutoff: the upgrade search gave up
      </span>
      {seriesStatus && (
        <>
          <span className={row}>
            <SeriesStatusMark status="continuing" />
            Still airing
          </span>
          <span className={row}>
            <SeriesStatusMark status="ended" />
            Ended
          </span>
        </>
      )}
    </div>
  );
}
