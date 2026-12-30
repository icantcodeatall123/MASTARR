import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";

/** Your own name and logo in place of Mastarr's (Settings > General; GET /branding, no sign-in needed). */
export interface Branding {
  name: string;
  logo: string | null;
  /** The name or the logo is yours: "A Mastarr System" goes under them. */
  custom: boolean;
}

export const BRANDING_KEY = ["branding"];

export function useBranding(): Branding | undefined {
  return useQuery({ queryKey: BRANDING_KEY, queryFn: () => api<Branding>("/branding"), staleTime: 10 * 60_000, retry: false }).data;
}
