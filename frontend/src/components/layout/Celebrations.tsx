import { ArrowRight, Sparkles } from "lucide-react";
import { useCallback, useState } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import { AchievementIcon } from "@/components/titles/AchievementIcon";
import { Confetti } from "@/components/layout/Extras";
import { type Achievement, type ImportedEvent, useCelebrations } from "@/lib/eggs";
import { useExtras } from "@/lib/extras";
import { cn } from "@/lib/utils";

/** What Settings > Extras celebrates, all in one place in the app shell: confetti at a library milestone, a badge when one is earned, and a Glow
 * Up when a title upgrades. */

interface Burst {
  id: number;
}

function resolution(q: ImportedEvent["quality"] | undefined): number {
  return q?.quality?.resolution ?? 0;
}

function label(q: ImportedEvent["quality"] | undefined): string {
  const r = resolution(q);
  return r >= 2160 ? "4K" : r ? `${r}p` : (q?.quality?.name ?? "?");
}

/** The upgraded title's name (the file's when it isn't a library title), and its page. */
function upgraded(e: ImportedEvent): { title: string; path: string | null } {
  if (e.movie_id) return { title: e.movie_title ?? e.source_title, path: `/movies/${e.movie_id}` };
  if (e.series_id) return { title: [e.series_title, e.episode_label].filter(Boolean).join(" ") || e.source_title, path: `/tv/${e.series_id}` };
  return { title: e.source_title, path: null };
}

/** Before and after: the old resolution steps aside, the new one shines in. A click opens the title's page. */
function GlowUp({ title, before, after, onOpen }: { title: string; before: string; after: string; onOpen?: () => void }) {
  return (
    <div
      role={onOpen ? "link" : undefined}
      tabIndex={onOpen ? 0 : undefined}
      onClick={onOpen}
      onKeyDown={(e) => onOpen && e.key === "Enter" && onOpen()}
      className={cn("glow-up flex w-[340px] items-center gap-3 rounded-xl bg-card px-4 py-3 text-card-foreground ring-1 ring-border", onOpen && "cursor-pointer hover:ring-primary")}
    >
      <Sparkles className="glow-up-spark size-6 shrink-0 text-primary" />
      <div className="min-w-0 flex-1">
        <p className="text-sm font-medium">Glow Up</p>
        <p className="truncate text-xs text-muted-foreground" title={title}>
          {title}
        </p>
      </div>
      <div className="flex items-center gap-1.5 text-xs font-medium tabular-nums">
        <span className="glow-up-before rounded-sm bg-secondary px-2 py-0.5 text-muted-foreground">{before}</span>
        <ArrowRight className="size-3.5 text-muted-foreground" />
        <span className="glow-up-after rounded-sm bg-action px-2 py-0.5 text-white">{after}</span>
      </div>
    </div>
  );
}

export function Celebrations() {
  const extras = useExtras();
  const party = extras?.celebrations ?? false;
  const [bursts, setBursts] = useState<Burst[]>([]);
  const navigate = useNavigate();

  const confetti = useCallback(() => {
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const id = Date.now();
    setBursts((b) => [...b.slice(-2), { id }]);
    window.setTimeout(() => setBursts((b) => b.filter((x) => x.id !== id)), 2600);
  }, []);

  useCelebrations(
    useCallback(
      (c) => {
        if (c.type === "achievement") {
          if (!party) return;
          const a: Achievement = c.achievement;
          if (a.kind === "milestone") {
            confetti();
            toast.success(a.name, { description: a.description, duration: 8000, icon: <AchievementIcon name={a.icon} className="size-4" /> });
          } else {
            toast(`Badge earned: ${a.name}`, { description: a.description, duration: 8000, icon: <AchievementIcon name={a.icon} className="size-4 text-primary" /> });
          }
          return;
        }
        const e = c.event;
        // a season pack imports episode by episode: one toast per release (the same id replaces it)
        if (party && e.data?.upgrade && resolution(e.quality) > resolution(e.data.previous_quality)) {
          const { title, path } = upgraded(e);
          toast.custom((id) => <GlowUp title={title} before={label(e.data.previous_quality)} after={label(e.quality)} onOpen={path ? () => (toast.dismiss(id), navigate(path)) : undefined} />, {
            id: `glowup-${e.source_title}`,
            duration: 7000,
          });
        }
      },
      [party, confetti, navigate],
    ),
  );

  if (bursts.length === 0) return null;
  return (
    <div aria-hidden className="pointer-events-none fixed inset-0 z-[90] overflow-hidden">
      {bursts.map((b) => (
        <div key={b.id}>
          <Confetti x={0} y={window.innerHeight} />
          <Confetti x={window.innerWidth} y={window.innerHeight} />
        </div>
      ))}
    </div>
  );
}
