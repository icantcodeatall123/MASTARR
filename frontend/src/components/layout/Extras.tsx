import { useEffect, useRef, useState } from "react";
import { useExtras } from "@/lib/extras";

const IDLE_MS = 10 * 60_000;
const SPEED = 110; // px a second, on each axis
const CORNER = 3; // px: both edges within this of each other counts as a corner
const COLORS = ["#0071e3", "#ff375f", "#30d158", "#ff9f0a", "#bf5af2", "#64d2ff"];
const ACTIVITY = ["pointermove", "pointerdown", "keydown", "wheel", "touchstart"] as const;

/** The DVD screensaver (Settings > Extras): after 10 minutes without a click, a key or a move, the Mastarr logo bounces
 * round the window, changing color at each wall, with confetti if it ever hits a corner. Anything ends it. */
export function Screensaver() {
  const extras = useExtras();
  const enabled = extras?.screensaver ?? false;
  const [active, setActive] = useState(false);
  useEffect(() => {
    if (!enabled) return;
    let timer: number | undefined;
    const wake = () => {
      setActive(false);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => {
        if (document.visibilityState === "visible" && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) setActive(true);
      }, IDLE_MS);
    };
    for (const type of ACTIVITY) window.addEventListener(type, wake, { passive: true });
    wake();
    return () => {
      window.clearTimeout(timer);
      for (const type of ACTIVITY) window.removeEventListener(type, wake);
    };
  }, [enabled]);
  return active ? <Bouncer /> : null;
}

interface Burst {
  id: number;
  x: number;
  y: number;
}

function Bouncer() {
  const logo = useRef<HTMLDivElement>(null);
  const [color, setColor] = useState(0);
  const [bursts, setBursts] = useState<Burst[]>([]);
  useEffect(() => {
    const el = logo.current;
    if (!el) return;
    const { width, height } = el.getBoundingClientRect();
    let x = Math.random() * Math.max(0, window.innerWidth - width);
    let y = Math.random() * Math.max(0, window.innerHeight - height);
    let dx = SPEED;
    let dy = SPEED;
    let last = performance.now();
    let frame = 0;
    const step = (now: number) => {
      const dt = Math.min(0.1, (now - last) / 1000);
      last = now;
      const maxX = window.innerWidth - width;
      const maxY = window.innerHeight - height;
      x += dx * dt;
      y += dy * dt;
      let hitX = false;
      let hitY = false;
      if (x <= 0 || x >= maxX) {
        x = Math.min(Math.max(x, 0), maxX);
        dx = -dx;
        hitX = true;
      }
      if (y <= 0 || y >= maxY) {
        y = Math.min(Math.max(y, 0), maxY);
        dy = -dy;
        hitY = true;
      }
      // a corner: both walls at once, or the other wall within a few pixels
      const corner = (hitX && (hitY || y < CORNER || y > maxY - CORNER)) || (hitY && (x < CORNER || x > maxX - CORNER));
      if (hitX || hitY) setColor((c) => (c + 1) % COLORS.length);
      if (corner) setBursts((b) => [...b.slice(-3), { id: now, x: x < maxX / 2 ? 0 : window.innerWidth, y: y < maxY / 2 ? 0 : window.innerHeight }]);
      el.style.transform = `translate(${x}px, ${y}px)`;
      frame = requestAnimationFrame(step);
    };
    frame = requestAnimationFrame(step);
    return () => cancelAnimationFrame(frame);
  }, []);
  return (
    <div className="fixed inset-0 z-[100] cursor-none overflow-hidden bg-black" aria-hidden>
      <div ref={logo} className="absolute top-0 left-0 flex items-center gap-3 will-change-transform">
        <svg viewBox="0 0 32 32" className="size-16 shrink-0">
          <rect width="32" height="32" rx="8" style={{ fill: COLORS[color], transition: "fill 0.3s" }} />
          <path d="M8 23V9.5l8 7.5 8-7.5V23" fill="none" stroke="white" strokeWidth="3" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        <span className="text-4xl font-medium tracking-tight" style={{ color: COLORS[color], transition: "color 0.3s" }}>
          Mastarr
        </span>
      </div>
      {bursts.map((b) => (
        <Confetti key={b.id} x={b.x} y={b.y} />
      ))}
    </div>
  );
}

/** A burst of confetti from a corner of the window (the screensaver's corners, the library's milestones). */
export function Confetti({ x, y }: { x: number; y: number }) {
  // fanned out into the window from its corner
  const sx = x > 0 ? -1 : 1;
  const sy = y > 0 ? -1 : 1;
  const pieces = Array.from({ length: 48 }, (_, i) => {
    const angle = (Math.PI / 2) * ((i * 7) % 48) / 48;
    const reach = 180 + ((i * 37) % 260);
    return { i, dx: Math.cos(angle) * reach * sx, dy: Math.sin(angle) * reach * sy, spin: (i * 53) % 720 };
  });
  return (
    <div className="absolute" style={{ left: x, top: y }}>
      {pieces.map((p) => (
        <span
          key={p.i}
          className="confetti absolute block h-2.5 w-1.5 rounded-[1px]"
          style={{ background: COLORS[p.i % COLORS.length], "--dx": `${p.dx}px`, "--dy": `${p.dy}px`, "--spin": `${p.spin}deg`, animationDelay: `${(p.i % 6) * 20}ms` } as React.CSSProperties}
        />
      ))}
    </div>
  );
}
