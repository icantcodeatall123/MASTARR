import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** Today's occasion (backend mastarr/occasions.py): the marquee's colors and bill. */
export interface Occasion {
  id: string;
  name: string;
  title: string | null;
  subtitle: string | null;
  genre: number | null;
  collection: number | null;
  bills: boolean;
}

/** Settings > Extras, readable by everyone signed in. */
export interface Extras {
  marquee: boolean;
  /** The marquee's bulbs chase; off: they stay lit. */
  marquee_chase: boolean;
  occasions: boolean;
  screensaver: boolean;
  easter_eggs: boolean;
  celebrations: boolean;
  occasion: Occasion | null;
  today: string;
}

export const EXTRAS_KEY = ["extras"];

/** Settings > Extras and today's occasion; undefined while loading (callers treat that as off). */
export function useExtras(): Extras | undefined {
  return useQuery({ queryKey: EXTRAS_KEY, queryFn: () => api<Extras>("/extras"), staleTime: 10 * 60_000 }).data;
}

/** Great Scott! A size that shows as 1.21 GB, decimal or binary. */
export function isGigawatts(bytes: number | null | undefined): boolean {
  if (!bytes) return false;
  return Math.round((bytes / 1e9) * 100) === 121 || Math.round((bytes / 2 ** 30) * 100) === 121;
}
