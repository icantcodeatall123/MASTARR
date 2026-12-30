import { useQuery } from "@tanstack/react-query";
import { ChevronDown } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { Checkbox } from "@/components/ui/misc";
import { api } from "@/lib/api";
import type { CertificationList, MediaType } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Rating and certification filters shared by Add New and Discover. */

export const UNRATED = "__unrated";

export const MIN_RATING = [
  { value: "0", label: "Any IMDb rating" },
  ...["5", "6", "6.5", "7", "7.5", "8", "8.5"].map((v) => ({ value: v, label: `IMDb ${v}+` })),
];
export const MIN_VOTES = [
  { value: "0", label: "Any votes" },
  { value: "1000", label: "1K+ votes" },
  { value: "10000", label: "10K+ votes" },
  { value: "50000", label: "50K+ votes" },
  { value: "100000", label: "100K+ votes" },
  { value: "500000", label: "500K+ votes" },
];
export function CertificationFilter({ mediaType, selected, onChange }: { mediaType: MediaType; selected: Set<string>; onChange: (next: Set<string>) => void }) {
  const { data } = useQuery({
    queryKey: ["metadata", "certifications", mediaType],
    queryFn: () => api<CertificationList>(`/metadata/certifications?media_type=${mediaType}`),
    staleTime: 60 * 60_000,
  });
  const options = [...(data?.certifications ?? []).map((c) => ({ value: c.certification, label: c.certification, hint: c.meaning })), { value: UNRATED, label: "Unrated", hint: "No certification" }];
  const toggle = (value: string) => {
    const next = new Set(selected);
    if (next.has(value)) next.delete(value);
    else next.add(value);
    onChange(next);
  };
  // Discover shows both filters side by side, so each says which it is.
  const kind = mediaType === "movie" ? "movie" : "TV";
  const label =
    selected.size === 0
      ? `Any ${kind} rating`
      : `${mediaType === "movie" ? "Movies" : "TV"}: ${[...selected].map((v) => (v === UNRATED ? "Unrated" : v)).join(", ")}`;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <Button variant="outline" className={cn("max-w-56 justify-between font-normal", selected.size > 0 && "border-primary/50")}>
          <span className="truncate">{label}</span>
          <ChevronDown className="opacity-60" />
        </Button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-64 p-1.5">
        <div className="px-2 pt-1 pb-2 text-xs text-muted-foreground">Certifications ({data?.country ?? "…"})</div>
        <div className="flex max-h-72 flex-col overflow-y-auto">
          {options.map((o) => (
            <label key={o.value} className="flex cursor-pointer items-start gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
              <Checkbox className="mt-0.5" checked={selected.has(o.value)} onCheckedChange={() => toggle(o.value)} />
              <span className="min-w-0">
                <span className="font-medium">{o.label}</span>
                {o.hint && <span className="block truncate text-xs text-muted-foreground">{o.hint}</span>}
              </span>
            </label>
          ))}
        </div>
        {selected.size > 0 && (
          <Button variant="ghost" size="sm" className="mt-1" onClick={() => onChange(new Set())}>
            Clear
          </Button>
        )}
      </PopoverContent>
    </Popover>
  );
}
