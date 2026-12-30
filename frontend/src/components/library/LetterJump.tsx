import { type PointerEvent, type RefObject, useEffect, useMemo, useState } from "react";
import type { ListPosition } from "@/components/library/VirtualGrid";
import { cn } from "@/lib/utils";

const LETTERS = ["#", ..."ABCDEFGHIJKLMNOPQRSTUVWXYZ"];

/** The room left above a title the bar jumped to, under the toolbar. */
const AIR = 8;

/** Titles a list needs before it gets the bar. */
const MIN_TITLES = 30;

/** px: the bar's width, and the room kept between it and the list and its toolbar. */
const BAR_WIDTH = 20;
const BAR_GAP = 16;

/** px: how wide an overlay scroll bar (Firefox's and macOS's, drawn over the page instead of beside it) grows under
 * the pointer. */
const OVERLAY_SCROLLBAR = 16;

/** px from the window's right edge to the bar: none beside a classic scroll bar, which takes its own room; clear of an
 * overlay one, which takes none (the page is as wide as the window). */
function barRight(): number {
  return Math.max(0, OVERLAY_SCROLLBAR - (window.innerWidth - document.documentElement.clientWidth));
}

/** px the list must leave free at its right for the bar, where the page's margin is too narrow for it (a narrow
 * window, an overlay scroll bar): 0 when `count` titles don't get a bar. `toolbar`: the right padding its toolbar takes
 * then (the toolbar runs to the window's edge, its buttons in from it by the page's margin and that room). */
export function useLetterRoom(count: number): { room: number; toolbar: number | undefined } {
  const [room, setRoom] = useState({ room: 0, toolbar: undefined as number | undefined });
  const shown = count >= MIN_TITLES;
  useEffect(() => {
    if (!shown) {
      setRoom({ room: 0, toolbar: undefined });
      return;
    }
    const measure = () => {
      const main = document.querySelector("main");
      const margin = main ? parseFloat(getComputedStyle(main).paddingRight) : 0;
      const free = Math.max(0, barRight() + BAR_WIDTH + BAR_GAP - margin);
      setRoom({ room: free, toolbar: free ? margin + free : undefined });
    };
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [shown]);
  return room;
}

/** A title's letter on the bar: its first letter without accents, "#" for digits, symbols and other scripts. */
export function initial(title: string): string {
  const c = title.normalize("NFD").replace(/[̀-ͯ]/g, "").charAt(0).toUpperCase();
  return c >= "A" && c <= "Z" ? c : "#";
}

/** How much of the window the sticky top bar and the list's toolbar cover (the toolbar is `data-list-toolbar`). */
function covered(): number {
  const toolbar = document.querySelector<HTMLElement>("[data-list-toolbar]");
  return toolbar ? parseFloat(getComputedStyle(toolbar).top) + toolbar.offsetHeight : 56;
}

/** The A–Z bar down the window's right edge, beside the scroll bar, for a list sorted by title: a click on a letter,
 * or a drag along the bar, jumps to the first title under it (a letter with none, to the next one that has some), and
 * the letter at the top of the window is lit. */
export function LetterJump<T>({
  items,
  title,
  list,
  descending = false,
}: {
  items: T[];
  title: (item: T) => string;
  list: RefObject<ListPosition | null>;
  descending?: boolean;
}) {
  const initials = useMemo(() => items.map((item) => initial(title(item))), [items, title]);
  const first = useMemo(() => {
    const at = new Map<string, number>();
    initials.forEach((letter, i) => at.has(letter) || at.set(letter, i));
    return at;
  }, [initials]);
  const letters = descending ? [...LETTERS].reverse() : LETTERS;
  const [current, setCurrent] = useState<string | null>(null);
  const [top, setTop] = useState(120);
  const [right, setRight] = useState(0);

  useEffect(() => {
    let frame = 0;
    const update = () => {
      frame = 0;
      const cover = covered();
      setTop(cover + 12);
      setRight(barRight());
      const index = list.current?.indexAt(window.scrollY + cover + AIR + 1);
      setCurrent(index === undefined ? null : (initials[index] ?? null));
    };
    const later = () => {
      if (!frame) frame = requestAnimationFrame(update);
    };
    update();
    window.addEventListener("scroll", later, { passive: true });
    window.addEventListener("resize", later);
    return () => {
      cancelAnimationFrame(frame);
      window.removeEventListener("scroll", later);
      window.removeEventListener("resize", later);
    };
  }, [initials, list]);

  if (items.length < MIN_TITLES || first.size < 2) return null;

  const jump = (letter: string) => {
    // a letter without titles goes to the next one down the bar that has some, else the last one above it
    const from = letters.indexOf(letter);
    const target = [...letters.slice(from), ...letters.slice(0, from).reverse()].find((l) => first.has(l));
    const index = target === undefined ? undefined : first.get(target);
    if (index === undefined) return;
    const place = () => {
      const y = list.current?.offsetOf(index);
      if (y !== undefined) window.scrollTo({ top: index === 0 ? 0 : Math.max(0, y - covered() - AIR), behavior: "instant" });
      return y;
    };
    const y = place();
    // table rows measure themselves once shown: settle on where the row really is
    requestAnimationFrame(() => {
      if (list.current?.offsetOf(index) !== y) place();
    });
  };

  const letterAt = (e: PointerEvent<HTMLOListElement>) => {
    const box = e.currentTarget.getBoundingClientRect();
    const i = Math.floor(((e.clientY - box.top) / box.height) * letters.length);
    return letters[Math.min(Math.max(i, 0), letters.length - 1)];
  };

  return (
    <nav aria-label="Jump to a letter" data-no-translate className="fixed z-20 hidden flex-col justify-center md:flex" style={{ top, bottom: 16, right, width: BAR_WIDTH }}>
      <ol
        className="flex max-h-full touch-none flex-col select-none"
        onPointerDown={(e) => {
          if (e.button !== 0) return;
          e.preventDefault();
          e.currentTarget.setPointerCapture(e.pointerId);
          jump(letterAt(e));
        }}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId)) jump(letterAt(e));
        }}
      >
        {letters.map((letter) => (
          <li key={letter} className="flex min-h-0 shrink basis-[18px] justify-center">
            <button
              type="button"
              tabIndex={first.has(letter) ? 0 : -1}
              aria-label={`Jump to ${letter}`}
              aria-current={letter === current || undefined}
              // the bar's pointer handler jumps on a press; this is for the keyboard
              onClick={(e) => e.detail === 0 && jump(letter)}
              className={cn(
                "flex h-full w-[18px] cursor-pointer items-center justify-center rounded-full text-[10px] leading-none font-medium tabular-nums transition-colors",
                letter === current ? "bg-action text-white" : first.has(letter) ? "text-muted-foreground hover:text-foreground" : "text-muted-foreground/35",
              )}
            >
              {letter}
            </button>
          </li>
        ))}
      </ol>
    </nav>
  );
}
