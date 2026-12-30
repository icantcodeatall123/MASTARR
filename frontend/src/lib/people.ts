import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { PeopleSearchResult, PersonMonitor, PersonPageData } from "@/lib/types";

/** People and studios (backend mastarr.people): their pages, search, and the ones being monitored. */
export type PersonKind = "person" | "company";

export function personPath(kind: PersonKind, id: number): string {
  return `/${kind}/${id}`;
}

export function usePersonPage(kind: PersonKind, id: number) {
  return useQuery({ queryKey: ["people", kind, id], queryFn: () => api<PersonPageData>(`/people/${kind}/${id}`), enabled: id > 0, staleTime: 10 * 60_000 });
}

/** Search by name, or a person by IMDb id ("nm0000244"); `term` should already be debounced. */
export function usePeopleSearch(term: string) {
  const value = term.trim();
  return useQuery({
    queryKey: ["people", "search", value],
    queryFn: () => api<PeopleSearchResult>(`/people/search?term=${encodeURIComponent(value)}`),
    enabled: value.length >= 2,
    staleTime: 10 * 60_000,
  });
}

export function useMonitoredPeople(enabled = true) {
  return useQuery({ queryKey: ["people", "monitored"], queryFn: () => api<PersonMonitor[]>("/people"), enabled });
}

/** TMDB's department names, as the monitor options and filters show them. */
export const DEPARTMENT_LABELS: Record<string, string> = {
  Acting: "Acting",
  Directing: "Directing",
  Writing: "Writing",
  Production: "Producing",
  Sound: "Music and sound",
  Camera: "Camera",
  Editing: "Editing",
  Art: "Art",
  "Costume & Make-Up": "Costume and make-up",
  "Visual Effects": "Visual effects",
  Lighting: "Lighting",
  Crew: "Crew",
};
