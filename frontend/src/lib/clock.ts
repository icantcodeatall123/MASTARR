import { useEffect, useState } from "react";

/** The time, again every `every` ms while the page is visible: a hidden tab doesn't tick (nothing would show it),
 * and catches up the moment it's shown. Keep a ticking clock in the smallest component that shows it, so only that
 * renders again each second. */
export function useNow(every = 1000): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    let timer = 0;
    const run = () => {
      window.clearInterval(timer);
      if (!document.hidden) timer = window.setInterval(() => setNow(Date.now()), every);
    };
    const shown = () => {
      if (!document.hidden) setNow(Date.now());
      run();
    };
    run();
    document.addEventListener("visibilitychange", shown);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", shown);
    };
  }, [every]);
  return now;
}
