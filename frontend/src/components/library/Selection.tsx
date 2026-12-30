import { Check, type LucideIcon, SquareCheck, X } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Tooltip } from "@/components/ui/menus";
import { Checkbox } from "@/components/ui/misc";
import { cn } from "@/lib/utils";

/** Select mode for the library lists (Radarr's and Sonarr's select mode): pick titles in the poster grid or the table,
 * then edit, tag, search or delete them together. Only titles the filter shows can be selected. */
export interface Selection<T extends Key = number> {
  active: boolean;
  start: () => void;
  stop: () => void;
  has: (id: T) => boolean;
  /** The selected titles, in the order they're shown. */
  ids: T[];
  /** Shift: everything from the last title clicked to this one. */
  toggle: (id: T, range: boolean) => void;
  setAll: (on: boolean) => void;
}

type Key = number | string;

export function useSelection<T extends Key = number>(shown: T[]): Selection<T> {
  const [active, setActive] = useState(false);
  const [selected, setSelected] = useState<Set<T>>(() => new Set());
  const anchor = useRef<T | null>(null);
  useEffect(() => {
    setSelected((prev) => {
      const visible = new Set(shown);
      const next = new Set([...prev].filter((id) => visible.has(id)));
      return next.size === prev.size ? prev : next;
    });
  }, [shown]);
  const stop = useCallback(() => {
    setActive(false);
    setSelected(new Set());
    anchor.current = null;
  }, []);
  useEffect(() => {
    if (!active) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape" && !document.querySelector("[role=dialog],[role=alertdialog]")) stop();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [active, stop]);
  const toggle = (id: T, range: boolean) => {
    const from = anchor.current;
    setSelected((prev) => {
      const next = new Set(prev);
      const a = from === null ? -1 : shown.indexOf(from);
      const b = shown.indexOf(id);
      if (range && a >= 0 && b >= 0) {
        for (const each of shown.slice(Math.min(a, b), Math.max(a, b) + 1)) next.add(each);
      } else if (next.has(id)) {
        next.delete(id);
      } else {
        next.add(id);
      }
      return next;
    });
    anchor.current = id;
  };
  const ids = useMemo(() => shown.filter((id) => selected.has(id)), [shown, selected]);
  return {
    active,
    start: () => setActive(true),
    stop,
    has: (id) => selected.has(id),
    ids,
    toggle,
    setAll: (on) => setSelected(on ? new Set(shown) : new Set()),
  };
}

export function SelectModeButton<T extends Key>({ selection }: { selection: Selection<T> }) {
  return (
    <Button variant={selection.active ? "secondary" : "outline"} size="sm" onClick={selection.active ? selection.stop : selection.start} aria-pressed={selection.active}>
      <SquareCheck /> {selection.active ? "Done" : "Select"}
    </Button>
  );
}

/** On a poster in select mode: a check in the top left corner, and a blue edge once it's selected. */
export function SelectMark({ selected }: { selected: boolean }) {
  return (
    <>
      <span aria-hidden className={cn("pointer-events-none absolute inset-0 rounded-[inherit] ring-inset transition", selected ? "bg-action/15 ring-3 ring-action" : "ring-0")} />
      <span
        aria-hidden
        className={cn(
          "absolute top-1.5 left-1.5 flex size-6 items-center justify-center rounded-full border-2 transition-colors",
          selected ? "border-white bg-action text-white" : "border-white/90 bg-black/45 text-transparent",
        )}
      >
        <Check className="size-3.5" strokeWidth={3} />
      </span>
    </>
  );
}

/** The bar at the bottom of the window while selecting: how many, select all or none, and the page's actions. */
export function SelectionBar<T extends Key>({ selection, total, children }: { selection: Selection<T>; total: number; children: ReactNode }) {
  if (!selection.active) return null;
  const count = selection.ids.length;
  const all = total > 0 && count === total;
  return (
    <div className="pointer-events-none sticky bottom-5 z-30 mt-6 flex justify-center">
      <div
        role="toolbar"
        aria-label="Selected titles"
        className="dark pointer-events-auto flex max-w-full items-center gap-1 rounded-xl border border-white/10 bg-sidebar py-1.5 pr-1.5 pl-5 text-sm whitespace-nowrap text-sidebar-foreground"
      >
        <span className="pr-1 font-medium tabular-nums">{count.toLocaleString()} selected</span>
        <Button variant="ghost" size="sm" onClick={() => selection.setAll(!all)}>
          {all ? "Select none" : `Select all ${total.toLocaleString()}`}
        </Button>
        <span aria-hidden className="mx-1 h-5 w-px bg-white/15" />
        {children}
        <span aria-hidden className="mx-1 h-5 w-px bg-white/15" />
        <Button variant="ghost" size="icon-sm" onClick={selection.stop} aria-label="Leave select mode">
          <X />
        </Button>
      </div>
    </div>
  );
}

/** The select-all box at the head of a table in select mode. */
export function SelectAllBox<T extends Key>({ selection, total }: { selection: Selection<T>; total: number }) {
  const count = selection.ids.length;
  return <Checkbox aria-label="Select all" checked={count === 0 ? false : count === total ? true : "indeterminate"} onCheckedChange={(on) => selection.setAll(on === true)} />;
}

/** A table row in select mode: a click anywhere on it (shift for a range) picks it, and a picked row turns blue. Rows
 * that hold links or buttons of their own pass `interactive`: the row is then a plain box with a real checkbox, and
 * clicks on those controls are left to them. */
export function SelectRow<T extends Key>({ selection, id, label, className, interactive, children }: { selection: Selection<T>; id: T; label: string; className?: string; interactive?: boolean; children: ReactNode }) {
  const picked = selection.has(id);
  const look = cn(className, "w-full text-left transition-colors select-none hover:bg-accent/60", picked && "bg-action/10 hover:bg-action/15");
  if (interactive) {
    return (
      <div
        className={cn(look, "cursor-pointer")}
        onClick={(e) => {
          if (!(e.target as HTMLElement).closest("a,button,input,label")) selection.toggle(id, e.shiftKey);
        }}
      >
        <Checkbox checked={picked} onClick={(e) => selection.toggle(id, e.shiftKey)} aria-label={`Select ${label}`} className="mt-0.5 xl:mt-0" />
        {children}
      </div>
    );
  }
  return (
    <button type="button" onClick={(e) => selection.toggle(id, e.shiftKey)} aria-pressed={picked} aria-label={`Select ${label}`} className={look}>
      <Checkbox tabIndex={-1} aria-hidden checked={picked} className="pointer-events-none" />
      {children}
    </button>
  );
}

/** One of the bar's actions: its label shows on wide windows, a tooltip on narrow ones. */
export function BarAction({ icon: Icon, label, onClick, disabled, destructive }: { icon: LucideIcon; label: string; onClick: () => void; disabled?: boolean; destructive?: boolean }) {
  return (
    <Tooltip content={label}>
      <Button variant="ghost" size="sm" disabled={disabled} onClick={onClick} aria-label={label} className={cn(destructive && "text-destructive hover:text-destructive")}>
        <Icon /> <span className="hidden xl:inline">{label}</span>
      </Button>
    </Tooltip>
  );
}
