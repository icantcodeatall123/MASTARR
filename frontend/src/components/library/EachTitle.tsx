import { ChevronDown } from "lucide-react";
import { type ReactNode, useState } from "react";
import { Poster } from "@/components/titles/TitleBits";
import type { TitleResource } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Adding several titles with their own settings: one row per title (its settings in a line), opening to its form. */
export function EachTitle({ titles, summary, children }: { titles: TitleResource[]; summary: (t: TitleResource) => string; children: (t: TitleResource) => ReactNode }) {
  const [open, setOpen] = useState<number | null>(titles[0]?.tmdb_id ?? null);
  return (
    <div className="-mx-1 flex max-h-[55vh] flex-col gap-2 overflow-y-auto px-1">
      {titles.map((t) => {
        const expanded = open === t.tmdb_id;
        return (
          <div key={t.tmdb_id} className="rounded-xl border">
            <button type="button" onClick={() => setOpen(expanded ? null : t.tmdb_id)} aria-expanded={expanded} className="flex w-full items-center gap-3 px-3 py-2.5 text-left">
              <Poster path={t.poster_path} title={t.title} mediaType={t.media_type} size="w185" className="w-8 shrink-0" />
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium">
                  {t.title} {t.year > 0 && <span className="font-normal text-muted-foreground">({t.year})</span>}
                </span>
                <span className="block truncate text-xs text-muted-foreground">{summary(t)}</span>
              </span>
              <ChevronDown className={cn("size-4 shrink-0 text-muted-foreground transition-transform", expanded && "rotate-180")} />
            </button>
            {expanded && <div className="border-t px-3 py-3">{children(t)}</div>}
          </div>
        );
      })}
    </div>
  );
}

/** The titles being added together, in a line under the shared settings. */
export function TitleList({ titles }: { titles: TitleResource[] }) {
  return (
    <p className="line-clamp-2 text-sm text-muted-foreground">
      {titles.map((t) => (t.year > 0 ? `${t.title} (${t.year})` : t.title)).join(", ")}
    </p>
  );
}
