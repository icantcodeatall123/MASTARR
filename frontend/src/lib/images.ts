/**
 * TMDB images through Mastarr's cache (GET /api/v1/imageproxy/tmdb/...). Sizes are TMDB's own renditions:
 * posters w92–w780, backdrops w300–w1280, profiles w45–h632.
 */
export type TmdbImageSize = "w92" | "w154" | "w185" | "w342" | "w500" | "w780" | "w1280" | "w300" | "w45" | "h632" | "original";

export function tmdbImage(path: string | null | undefined, size: TmdbImageSize): string | undefined {
  if (!path) return undefined;
  return `/api/v1/imageproxy/tmdb/t/p/${size}${path.startsWith("/") ? path : `/${path}`}`;
}
