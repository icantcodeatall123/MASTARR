import { useQuery } from "@tanstack/react-query";
import { api } from "@/lib/api";
import type { MediaType } from "@/lib/types";

/** Library > Posters (mastarr/posters, after Posterizarr): the library's custom posters, backgrounds, season posters and
 * title cards, their style and their sources. */

export type PosterKind = "poster" | "background" | "season" | "titlecard" | "collection";
export type PosterProvider = "tmdb" | "fanart" | "tvdb" | "plex";

export const KIND_LABELS: Record<PosterKind, string> = {
  poster: "Posters",
  season: "Season Posters",
  background: "Backgrounds",
  titlecard: "Title Cards",
  collection: "Collections",
};

export const PROVIDER_LABELS: Record<PosterProvider, string> = { tmdb: "TMDB", fanart: "Fanart.tv", tvdb: "TheTVDB", plex: "Plex" };

export interface PosterAsset {
  id: number;
  media_type: MediaType | "collection";
  title_id: number;
  kind: PosterKind;
  season: number | null;
  episode: number | null;
  name: string | null;
  source: string;
  language: string | null;
  fallback: boolean;
  custom: boolean;
  /** Put back to Plex's own artwork: runs don't upload it again until it's picked or made again. */
  plex_own: boolean;
  created_at: string | null;
  uploaded_at: string | null;
  in_plex: boolean;
  error: string | null;
  version: string;
}

export interface PosterTitle {
  media_type: MediaType;
  id: number;
  title: string;
  /** Radarr's sort title: "The Matrix" sorts under M. */
  sort_title: string;
  year: number;
  poster_path: string | null;
  in_plex: boolean;
  poster: PosterAsset | null;
  background: PosterAsset | null;
  seasons: number;
  titlecards: number;
  errors: number;
}

export interface PosterProgress {
  running: boolean;
  action: string;
  total: number;
  done: number;
  made: number;
  uploaded: number;
  kept: number;
  skipped: number;
  failed: number;
  current: string;
  errors: string[];
}

export interface PostersOverview {
  enabled: boolean;
  kinds: PosterKind[];
  counts: Partial<Record<PosterKind, { made: number; in_plex: number; missing: number }>>;
  asset_folder: string;
  backup_folder: string;
  progress: PosterProgress;
}

export interface PosterCandidate {
  provider: PosterProvider;
  url: string;
  preview: string;
  language: string;
  width: number;
  height: number;
}

export interface PosterStyle {
  add_overlay: boolean;
  overlay_strength: number;
  overlay_file: string;
  add_border: boolean;
  border_width: number;
  border_color: string;
  add_text: boolean;
  text_source: "title" | "logo";
  font: string;
  font_color: string;
  all_caps: boolean;
  min_size: number;
  max_size: number;
  box_width: number;
  box_height: number;
  offset: number;
  line_spacing: number;
  gravity: "south" | "center" | "north";
  add_stroke: boolean;
  stroke_color: string;
  stroke_width: number;
  new_line_symbols: string;
  /** A title that would come out under `two_lines_below` on one line goes onto two. */
  two_lines: boolean;
  two_lines_below: number;
  label_format: string;
  label_size: number;
  label_offset: number;
}

export interface PosterSettings {
  enabled: boolean;
  posters: boolean;
  season_posters: boolean;
  backgrounds: boolean;
  title_cards: boolean;
  collections: boolean;
  upload_to_plex: boolean;
  new_titles: boolean;
  languages: string;
  providers: PosterProvider[];
  fanart_api_key: string;
  tvdb_api_key: string;
  tvdb_pin: string;
  min_poster_width: number;
  min_background_width: number;
  skip_label: string;
  asset_folder: string;
  /** The Movies and TV pages show the posters made here. */
  in_library: boolean;
  /** ...and leave out the title under the ones that carry it. */
  hide_titles: boolean;
  poster_style: PosterStyle;
  season_style: PosterStyle;
  background_style: PosterStyle;
  title_card_style: PosterStyle;
  collection_style: PosterStyle;
}

export const STYLE_KEYS: Record<PosterKind, keyof PosterSettings> = {
  poster: "poster_style",
  season: "season_style",
  background: "background_style",
  titlecard: "title_card_style",
  collection: "collection_style",
};

/** A made image; `width` asks for a small copy (grids), the full size otherwise. */
export const posterImage = (asset: Pick<PosterAsset, "id" | "version">, width?: number) => `/api/v1/posters/image/${asset.id}?${width ? `w=${width}&` : ""}v=${asset.version}`;

/** What Plex shows instead of an image Mastarr made (put back to Plex's own). */
export const plexImage = (asset: Pick<PosterAsset, "id" | "version">, width = 400) => `/api/v1/posters/plex/${asset.id}?w=${width}&v=${asset.version}-plex`;

export function usePostersOverview() {
  return useQuery({ queryKey: ["posters", "overview"], queryFn: () => api<PostersOverview>("/posters") });
}

export function usePosterTitles() {
  return useQuery({ queryKey: ["posters", "titles"], queryFn: () => api<PosterTitle[]>("/posters/titles"), staleTime: 30_000 });
}

export function usePosterFonts() {
  return useQuery({ queryKey: ["posters", "fonts"], queryFn: () => api<string[]>("/posters/fonts"), staleTime: 300_000 });
}

export function usePosterOverlays() {
  return useQuery({ queryKey: ["posters", "overlays"], queryFn: () => api<string[]>("/posters/overlays"), staleTime: 300_000 });
}

/** Upload a file as the request body (images, fonts, overlays). */
export async function uploadFile<T>(path: string, file: Blob): Promise<T> {
  const res = await fetch(`/api/v1${path}`, { method: "POST", body: file, credentials: "same-origin", headers: { "Content-Type": file.type || "application/octet-stream" } });
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!res.ok) throw new Error(typeof data?.detail === "string" ? data.detail : "Upload failed");
  return data as T;
}

/** "xx" is textless: the language order the sources are searched in, as names. */
export function languageName(code: string): string {
  if (code === "xx") return "Textless";
  if (code === "plex") return "Plex";
  try {
    return new Intl.DisplayNames(["en"], { type: "language" }).of(code) ?? code.toUpperCase();
  } catch {
    return code.toUpperCase();
  }
}
