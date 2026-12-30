import { useQuery } from "@tanstack/react-query";
import { Trophy } from "lucide-react";
import { useLayoutEffect, useRef, useState } from "react";
import { Link } from "react-router";
import { EmptyState } from "@/components/layout/shared";
import { AchievementIcon } from "@/components/titles/AchievementIcon";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/menus";
import { Card, Skeleton } from "@/components/ui/misc";
import { NotchMeter, ProgressRing } from "@/components/viz";
import { api } from "@/lib/api";
import type { Achievement } from "@/lib/eggs";
import { useExtras } from "@/lib/extras";
import { cn, formatDateTime } from "@/lib/utils";

/** The dashboard's achievements (mastarr/achievements.py): how many are earned on a ring, the few closest to done, and
 * a wall of stamps (gold once earned, a tooltip each), two rows of it until Show more; the whole list, with progress,
 * in a dialog. */

export function useAchievements() {
  return useQuery({ queryKey: ["achievements"], queryFn: () => api<Achievement[]>("/extras/achievements") });
}

function amount(value: number, unit: string): string {
  if (unit === "TB") return `${value < 10 ? value.toFixed(1) : Math.round(value).toLocaleString()} TB`;
  if (unit === "h" || unit === "GB") return `${Math.floor(value).toLocaleString()} ${unit}`;
  return Math.floor(value).toLocaleString();
}

const TIERS: Achievement["tier"][] = ["easy", "medium", "hard", "legendary", "impossible"];

const TIER_LABEL: Record<Achievement["tier"], string> = { easy: "Easy", medium: "Medium", hard: "Hard", legendary: "Legendary", impossible: "Impossible" };

/** How hard it is, as a small pill: the further up, the stronger the color. */
function TierPill({ tier }: { tier: Achievement["tier"] }) {
  return (
    <span
      className={cn(
        "shrink-0 rounded-sm px-1.5 py-0.5 text-[11px] font-medium",
        tier === "easy" && "bg-secondary text-muted-foreground",
        tier === "medium" && "bg-primary/12 text-primary",
        tier === "hard" && "bg-warning/18 text-warning",
        tier === "legendary" && "bg-action text-white",
        tier === "impossible" && "bg-destructive/15 text-destructive",
      )}
    >
      {TIER_LABEL[tier]}
    </span>
  );
}

const share = (a: Achievement) => Math.max(0, Math.min(1, (a.progress ?? 0) / a.goal));
const earned = (a: Achievement) => a.unlocked_at !== null;

/** A seal's serrated edge: 24 points round the rim. */
export const SEAL_EDGE = `polygon(${Array.from({ length: 48 }, (_, i) => {
  const r = i % 2 ? 45.5 : 50;
  const t = (i / 48) * 2 * Math.PI;
  return `${(50 + r * Math.cos(t)).toFixed(2)}% ${(50 + r * Math.sin(t)).toFixed(2)}%`;
}).join(",")})`;

/** Its stamp: gold foil once earned, blank before. */
function Stamp({ a, className }: { a: Achievement; className?: string }) {
  const done = earned(a);
  return (
    <span className={cn("stamp", done ? "stamp-gold" : "stamp-blank", className)} style={{ clipPath: SEAL_EDGE }}>
      <AchievementIcon name={a.icon} />
    </span>
  );
}

function Progress({ a, className }: { a: Achievement; className?: string }) {
  return (
    <div className={cn("w-full", className)} role="progressbar" aria-valuemin={0} aria-valuemax={a.goal} aria-valuenow={a.progress ?? 0} aria-label={`${a.name} progress`}>
      <NotchMeter value={share(a) * 100} notches={20} />
    </div>
  );
}

function Badge({ a }: { a: Achievement }) {
  const done = earned(a);
  return (
    <Card className={cn("flex flex-col gap-3 p-5", !done && "opacity-75")}>
      <div className="flex items-start gap-3">
        <Stamp a={a} className="size-12 shrink-0" />
        <div className="min-w-0 flex-1">
          <p className="flex items-start gap-2 font-medium">
            <span className="min-w-0 flex-1">{a.name}</span>
            <TierPill tier={a.tier} />
          </p>
          <p className="text-sm text-muted-foreground">{a.description}</p>
        </div>
      </div>
      {done ? (
        <p className="text-xs text-muted-foreground">{a.quiet ? `Already done when Mastarr started counting (${formatDateTime(a.unlocked_at)})` : `Earned ${formatDateTime(a.unlocked_at)}`}</p>
      ) : a.progress !== null ? (
        <div className="flex flex-col gap-1.5">
          <Progress a={a} />
          <p className="text-xs text-muted-foreground tabular-nums">
            {amount(a.progress, a.unit)} of {amount(a.goal, a.unit)}
          </p>
        </div>
      ) : null}
    </Card>
  );
}

const SECTIONS: { kind: Achievement["kind"]; title: string }[] = [
  { kind: "milestone", title: "Milestones" },
  { kind: "badge", title: "Badges" },
];

function AllAchievements({ open, onOpenChange, list }: { open: boolean; onOpenChange: (open: boolean) => void; list: Achievement[] }) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[85dvh] sm:max-w-5xl">
        <DialogTitle>
          Achievements <span className="ml-1.5 text-base font-normal text-muted-foreground tabular-nums">{list.filter(earned).length} of {list.length} earned</span>
        </DialogTitle>
        <div className="flex flex-col gap-7 pt-2">
          {SECTIONS.map(({ kind, title }) => (
            <section key={kind} className="flex flex-col gap-3">
              <h3 className="text-[17px] font-medium">{title}</h3>
              <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-3">
                {list
                  .filter((a) => a.kind === kind)
                  .sort((a, b) => TIERS.indexOf(a.tier) - TIERS.indexOf(b.tier))
                  .map((a) => (
                    <Badge key={a.key} a={a} />
                  ))}
              </div>
            </section>
          ))}
        </div>
      </DialogContent>
    </Dialog>
  );
}

function Medal({ a }: { a: Achievement }) {
  const done = earned(a);
  const tip = (
    <div className="flex max-w-56 flex-col gap-0.5">
      <span className="font-medium">{a.name}</span>
      <span className="opacity-75">{TIER_LABEL[a.tier]}</span>
      <span className="opacity-75">{a.description}</span>
      {done ? (
        <span className="opacity-75">Earned {formatDateTime(a.unlocked_at)}</span>
      ) : a.progress !== null ? (
        <span className="tabular-nums">
          {amount(a.progress, a.unit)} of {amount(a.goal, a.unit)}
        </span>
      ) : null}
    </div>
  );
  return (
    <Tooltip content={tip}>
      <span role="img" aria-label={`${a.name}${done ? ", earned" : ""}`} className="block">
        <Stamp a={a} className="size-10" />
      </span>
    </Tooltip>
  );
}

/** px: a stamp on the wall, the room between them, and the rows shown until Show more. */
const STAMP = 40;
const GAP = 8;
const ROWS = 2;

/** The order on the wall: the newest earned first, then the closest to done. */
function wallOrder(a: Achievement, b: Achievement): number {
  if (earned(a) !== earned(b)) return earned(a) ? -1 : 1;
  if (earned(a)) return (b.unlocked_at ?? "").localeCompare(a.unlocked_at ?? "");
  return share(b) - share(a);
}

function Wall({ list }: { list: Achievement[] }) {
  const box = useRef<HTMLDivElement>(null);
  const [perRow, setPerRow] = useState(0);
  const [open, setOpen] = useState(false);
  useLayoutEffect(() => {
    const el = box.current;
    if (!el) return;
    const measure = () => setPerRow(Math.max(1, Math.floor((el.clientWidth + GAP) / (STAMP + GAP))));
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const sorted = [...list].sort(wallOrder);
  const room = perRow * ROWS;
  const shown = open || sorted.length <= room ? sorted : sorted.slice(0, room);
  return (
    <div className="flex flex-col gap-2">
      <div ref={box} className="grid grid-cols-[repeat(auto-fill,40px)] justify-between gap-2" aria-label="Every achievement">
        {perRow > 0 && shown.map((a) => <Medal key={a.key} a={a} />)}
      </div>
      {sorted.length > room && perRow > 0 && (
        <Button variant="ghost" size="sm" className="self-center" onClick={() => setOpen(!open)}>
          {open ? "Show less" : "Show more"}
        </Button>
      )}
    </div>
  );
}

export function AchievementsCard({ className }: { className?: string }) {
  const { data, isLoading } = useAchievements();
  const extras = useExtras();
  const [all, setAll] = useState(false);
  const list = data ?? [];
  const done = list.filter(earned);
  // the ones closest to done
  const next = list
    .filter((a) => !earned(a) && a.progress !== null && a.progress > 0)
    .sort((a, b) => share(b) - share(a))
    .slice(0, 3);
  return (
    <Card className={cn("flex flex-col gap-5 p-5", className)}>
      <div className="flex items-center gap-3">
        <h2 className="mr-auto text-[19px] font-medium">Achievements</h2>
        <Button variant="ghost" size="sm" onClick={() => setAll(true)} disabled={!list.length}>
          See all
        </Button>
      </div>
      {extras && !extras.celebrations && (
        <p className="-mt-2 text-sm text-muted-foreground">
          Celebrations are off.{" "}
          <Link to="/settings/extras" className="text-primary hover:underline">
            Settings › Extras
          </Link>
        </p>
      )}
      {isLoading ? (
        <Skeleton className="h-64 rounded-xl" />
      ) : !list.length ? (
        <EmptyState icon={Trophy} title="No Achievements" />
      ) : (
        <>
          <div className="flex items-center gap-5">
            <ProgressRing label="achievements" done={done.length} total={list.length} size={104} />
            <div className="flex min-w-0 flex-1 flex-col gap-3">
              {next.map((a) => (
                <div key={a.key} className="flex min-w-0 flex-col gap-1">
                  <div className="flex items-baseline gap-2 text-sm">
                    <span className="truncate font-medium">{a.name}</span>
                    <span className="ml-auto shrink-0 text-xs text-muted-foreground tabular-nums">
                      {amount(a.progress ?? 0, a.unit)} / {amount(a.goal, a.unit)}
                    </span>
                  </div>
                  <Progress a={a} />
                </div>
              ))}
            </div>
          </div>
          <Wall list={list} />
        </>
      )}
      <AllAchievements open={all} onOpenChange={setAll} list={list} />
    </Card>
  );
}
