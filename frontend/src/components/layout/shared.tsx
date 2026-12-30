import { ChevronLeft, ChevronRight, type LucideIcon } from "lucide-react";
import type * as React from "react";
import { createContext, useContext, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { useBranding } from "@/lib/branding";
import { playProjector } from "@/lib/eggs";
import { useExtras } from "@/lib/extras";
import { cn } from "@/lib/utils";

const REEL_CLICKS = 7;

/** Easter egg: clicks on the logo in quick succession. The seventh spins it like a film reel to a projector's clatter;
 * the tenth finds the projection booth (the Projectionist badge). */
function useReel(): [boolean, () => void] {
  const eggs = useExtras()?.easter_eggs ?? false;
  const [spinning, setSpinning] = useState(false);
  const clicks = useRef({ count: 0, last: 0 });
  const click = () => {
    if (!eggs) return;
    const now = Date.now();
    const c = clicks.current;
    c.count = now - c.last < 1500 ? c.count + 1 : 1;
    c.last = now;
    if (c.count === REEL_CLICKS) {
      setSpinning(true);
      playProjector();
      window.setTimeout(() => setSpinning(false), 1700);
    }
  };
  return [spinning, click];
}

/** A film reel: the hub and five holes round it. */
function Reel() {
  return (
    <svg viewBox="0 0 32 32" className="logo-reel size-7 shrink-0" aria-hidden>
      <circle cx="16" cy="16" r="15" className="fill-action" />
      {[0, 72, 144, 216, 288].map((deg) => (
        <circle key={deg} cx={16 + 8.6 * Math.cos((deg * Math.PI) / 180)} cy={16 + 8.6 * Math.sin((deg * Math.PI) / 180)} r="3.6" fill="white" />
      ))}
      <circle cx="16" cy="16" r="2.2" fill="white" />
    </svg>
  );
}

/** Mastarr's mark: an M on the accent. */
function MastarrMark() {
  return (
    <svg viewBox="0 0 32 32" className="size-7 shrink-0" aria-hidden>
      <rect width="32" height="32" rx="8" className="fill-action" />
      <path d="M8 23V9.5l8 7.5 8-7.5V23" fill="none" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** The logo and name (yours, from Settings > General, with "A Mastarr System" under them; else Mastarr's). */
export function Logo({ collapsed = false, className }: { collapsed?: boolean; className?: string }) {
  const brand = useBranding();
  const [spinning, click] = useReel();
  return (
    <div className={cn("flex items-center gap-2.5", className)} onClick={click}>
      {spinning ? <Reel /> : brand?.logo ? <img src={brand.logo} alt="" className="size-7 shrink-0 rounded-[7px] object-contain" /> : <MastarrMark />}
      {!collapsed &&
        (brand?.custom ? (
          <span className="flex min-w-0 flex-col leading-tight">
            <span className="truncate text-base font-medium">{brand.name}</span>
            <span className="truncate text-[11px] text-muted-foreground" data-no-translate>
              A Mastarr System
            </span>
          </span>
        ) : (
          <span className="text-base font-medium">Mastarr</span>
        ))}
    </div>
  );
}

/** A page shown as one tab of another (File Management's): its header carries that page's title with the tabs under
 * it, and keeps its own buttons. */
export const HostPage = createContext<{ title: string; tabs: React.ReactNode } | null>(null);

export function PageHeader({
  title,
  description,
  actions,
  className,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  className?: string;
}) {
  const host = useContext(HostPage);
  const header = (
    <div className={cn("mb-6 flex flex-wrap items-end justify-between gap-3", className, host && "mb-0")}>
      <div className="min-w-0">
        <h1 className="text-2xl font-medium">{host?.title ?? title}</h1>
        {description ? <p className="mt-1 text-sm text-muted-foreground">{description}</p> : null}
      </div>
      {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
    </div>
  );
  if (!host) return header;
  return (
    <div className="mb-6 flex flex-col gap-4">
      {header}
      {host.tabs}
    </div>
  );
}

/** A titled part of a page (Settings' sections): the title, the part's own buttons at its right, and what's under it
 * always 12px below. Pages stack their sections with `SECTIONS_GAP` between them. */
export function Section({
  title,
  icon: Icon,
  actions,
  children,
  className,
  id,
  ref,
}: {
  title: string;
  icon?: React.ComponentType<{ className?: string }>;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
  id?: string;
  ref?: React.Ref<HTMLElement>;
}) {
  return (
    <section ref={ref} id={id} className={cn("flex scroll-mt-20 flex-col gap-3", className)}>
      <div className="flex flex-wrap items-end justify-between gap-x-3 gap-y-2">
        <h2 className="flex items-center gap-2 text-[17px] font-medium">
          {Icon && <Icon className="size-4 text-muted-foreground" />}
          {title}
        </h2>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children}
    </section>
  );
}

/** The room between a page's sections. */
export const SECTIONS_GAP = "gap-10";

export function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  className,
}: {
  icon: LucideIcon;
  title: string;
  description?: React.ReactNode;
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-14 text-center", className)}>
      <Icon className="mb-3 size-8 text-muted-foreground" strokeWidth={1.5} />
      <h3 className="text-base font-medium">{title}</h3>
      {description ? <p className="mt-1 max-w-sm text-sm text-muted-foreground">{description}</p> : null}
      {action ? <div className="mt-5">{action}</div> : null}
    </div>
  );
}

/** Under a paged list: which page this is and the arrows to the others (nothing when it all fits on one). */
export function Pager({ page, pages, onPage }: { page: number; pages: number; onPage: (page: number) => void }) {
  if (pages <= 1) return null;
  return (
    <div className="mt-4 flex items-center justify-end gap-2 text-sm">
      <span className="mr-2 text-muted-foreground tabular-nums">
        Page {page.toLocaleString()} of {pages.toLocaleString()}
      </span>
      <Button variant="outline" size="icon-sm" disabled={page <= 1} onClick={() => onPage(page - 1)} aria-label="Previous page">
        <ChevronLeft />
      </Button>
      <Button variant="outline" size="icon-sm" disabled={page >= pages} onClick={() => onPage(page + 1)} aria-label="Next page">
        <ChevronRight />
      </Button>
    </div>
  );
}
