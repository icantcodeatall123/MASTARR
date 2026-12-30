import { useEffect, useRef } from "react";

/** Lists that load more as you scroll instead of a Load more button: put the returned ref on an element after the
 * list's last item, and `onEnd` runs when it comes within `margin` of the window's bottom while `enabled`. `count` (the
 * items shown) looks again after each load, so a list still too short to fill the window keeps loading. */
export function useEndOfList(onEnd: () => void, enabled: boolean, count: number, margin = 800) {
  const ref = useRef<HTMLDivElement>(null);
  const latest = useRef(onEnd);
  latest.current = onEnd;
  useEffect(() => {
    const el = ref.current;
    if (!el || !enabled) return;
    const observer = new IntersectionObserver((entries) => entries.some((e) => e.isIntersecting) && latest.current(), { rootMargin: `0px 0px ${margin}px 0px` });
    observer.observe(el);
    return () => observer.disconnect();
  }, [enabled, count, margin]);
  return ref;
}
