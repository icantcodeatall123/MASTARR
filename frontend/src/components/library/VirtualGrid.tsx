import { useWindowVirtualizer } from "@tanstack/react-virtual";
import { type ReactNode, type Ref, useEffect, useImperativeHandle, useLayoutEffect, useRef, useState } from "react";
import { CARD_WIDTH } from "@/components/titles/TitleCard";

/** Where a virtual list's items are on the page (for jumping to one): `offsetOf` an item's top and `indexAt` the item
 * at a height (in a grid, the last of that row: the one a jump to it brought there), both in document coordinates. */
export type ListPosition = { offsetOf: (index: number) => number | undefined; indexAt: (y: number) => number };

function documentTop(el: HTMLElement): number {
  return el.getBoundingClientRect().top + window.scrollY;
}

/** A poster grid virtualized by row. Cards keep their size (`itemWidth`: the library's poster size and its tray): a
 * wider window gets more columns, spread to both edges. `itemHeight`: a whole card, poster to its last info line. */
export function VirtualGrid<T>({
  items,
  itemKey,
  renderItem,
  itemHeight,
  itemWidth = CARD_WIDTH,
  ref: position,
}: {
  items: T[];
  itemKey: (item: T) => string | number;
  renderItem: (item: T) => ReactNode;
  itemHeight: number;
  itemWidth?: number;
  ref?: Ref<ListPosition>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  const [offset, setOffset] = useState(0);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    setOffset(el.offsetTop);
    const observer = new ResizeObserver(([entry]) => setWidth(entry.contentRect.width));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const gap = itemWidth < CARD_WIDTH ? 12 : 16;
  const columns = Math.max(1, Math.floor((width + gap) / (itemWidth + gap)));
  const rowHeight = itemHeight + gap + 4;
  const virtualizer = useWindowVirtualizer({ count: Math.ceil(items.length / columns), estimateSize: () => rowHeight, overscan: 3, scrollMargin: offset });
  useEffect(() => virtualizer.measure(), [rowHeight, columns, virtualizer]);
  useImperativeHandle(
    position,
    () => ({
      offsetOf: (index) => (ref.current ? documentTop(ref.current) + Math.floor(index / columns) * rowHeight : undefined),
      indexAt: (y) => {
        const row = ref.current ? Math.floor((y - documentTop(ref.current)) / rowHeight) : 0;
        return Math.min(Math.max(0, row * columns + columns - 1), items.length - 1);
      },
    }),
    [columns, rowHeight, items.length],
  );
  return (
    <div ref={ref} className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
      {width > 0 &&
        virtualizer.getVirtualItems().map((row) => (
          <div
            key={row.key}
            className="absolute inset-x-0 top-0 grid"
            style={{
              transform: `translateY(${row.start - virtualizer.options.scrollMargin}px)`,
              gridTemplateColumns: `repeat(${columns}, ${itemWidth}px)`,
              justifyContent: columns > 1 ? "space-between" : "start",
              rowGap: gap,
              columnGap: gap,
            }}
          >
            {items.slice(row.index * columns, row.index * columns + columns).map((item) => (
              <div key={itemKey(item)}>{renderItem(item)}</div>
            ))}
          </div>
        ))}
    </div>
  );
}

/** Table rows virtualized against the window scroll. */
export function VirtualRows<T>({
  items,
  itemKey,
  renderItem,
  estimate = 57,
  ref: position,
}: {
  items: T[];
  itemKey: (item: T) => string | number;
  renderItem: (item: T) => ReactNode;
  estimate?: number;
  ref?: Ref<ListPosition>;
}) {
  const ref = useRef<HTMLDivElement>(null);
  const [offset, setOffset] = useState(0);
  useLayoutEffect(() => setOffset(ref.current?.offsetTop ?? 0), []);
  const virtualizer = useWindowVirtualizer({ count: items.length, estimateSize: () => estimate, overscan: 10, scrollMargin: offset });
  // rows measure themselves, so their places come from the virtualizer (its offsets start at scrollMargin)
  useImperativeHandle(
    position,
    () => ({
      offsetOf: (index) => {
        const row = virtualizer.measurementsCache[index];
        return row && ref.current ? documentTop(ref.current) + row.start - virtualizer.options.scrollMargin : undefined;
      },
      indexAt: (y) => {
        const top = ref.current ? documentTop(ref.current) : 0;
        return virtualizer.getVirtualItemForOffset(y - top + virtualizer.options.scrollMargin)?.index ?? 0;
      },
    }),
    [virtualizer],
  );
  return (
    <div ref={ref} className="relative" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((row) => (
        <div
          key={itemKey(items[row.index])}
          data-index={row.index}
          ref={virtualizer.measureElement}
          className="absolute inset-x-0 top-0"
          style={{ transform: `translateY(${row.start - virtualizer.options.scrollMargin}px)` }}
        >
          {renderItem(items[row.index])}
        </div>
      ))}
    </div>
  );
}
