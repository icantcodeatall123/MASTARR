import {
  Activity,
  BarChart3,
  CalendarDays,
  Compass,
  Film,
  FolderCog,
  LayoutDashboard,
  Library,
  type LucideIcon,
  Popcorn,
  Settings,
  Server,
  Tv,
  UserRound,
  Users,
  ListTodo,
} from "lucide-react";
import { hasPermission, Permission } from "@/lib/permissions";

/** A page that only means something with that media server (Settings > General's choice). */
export type MediaServer = "plex" | "jellyfin";

export interface NavChild {
  label: string;
  to: string;
  server?: MediaServer;
}

export interface NavItem {
  label: string;
  to: string;
  icon: LucideIcon;
  /** Permission(s) needed to see the item; undefined = always shown. */
  permission?: number | number[];
  permissionType?: "and" | "or";
  children?: NavChild[];
  /** Shown in the phone bottom bar (first four visible ones are used). */
  mobile?: boolean;
  keywords?: string[];
  server?: MediaServer;
}

export interface NavSection {
  label: string;
  items: NavItem[];
}

export const NAV: NavSection[] = [
  {
    label: "Browse",
    items: [
      {
        label: "Dashboard",
        to: "/dashboard",
        icon: LayoutDashboard,
        permission: Permission.ADMIN,
        keywords: ["home", "now playing", "streams", "marquee", "blockbusters", "achievements", "badges", "milestones", "trophies", "genres", "decades", "countries", "radar"],
      },
      { label: "Discover", to: "/discover", icon: Compass, mobile: true, keywords: ["trending", "popular"] },
      { label: "Calendar", to: "/calendar", icon: CalendarDays, permission: Permission.VIEW_CALENDAR, mobile: true },
    ],
  },
  {
    label: "Library",
    items: [
      {
        label: "Watch Now",
        to: "/watch",
        icon: Popcorn,
        permission: Permission.ADMIN,
        keywords: ["play", "watch", "roulette", "random", "match", "what to watch", "tonight", "plex", "six degrees", "kevin bacon", "actors", "connection"],
      },
      { label: "Movies", to: "/movies", icon: Film, permission: Permission.ADMIN, mobile: true, keywords: ["add movie", "tmdb", "imdb", "downgrade", "4k", "large files", "smaller", "replace"] },
      { label: "TV", to: "/tv", icon: Tv, permission: Permission.ADMIN, mobile: true, keywords: ["series", "shows", "add series", "downgrade", "4k", "large files", "smaller"] },
      { label: "Collections", to: "/collections", icon: Library, permission: Permission.ADMIN, keywords: ["series", "franchise", "sequels", "saga"] },
      {
        label: "Following",
        to: "/following",
        icon: Users,
        permission: Permission.ADMIN,
        keywords: ["people", "actors", "actresses", "directors", "writers", "studios", "cast", "crew", "lists", "trakt", "letterboxd", "watchlist"],
      },
      {
        label: "Wanted",
        to: "/wanted",
        icon: ListTodo,
        permission: Permission.ADMIN,
        children: [
          { label: "Missing", to: "/wanted/missing" },
          { label: "Cutoff Unmet", to: "/wanted/cutoff" },
        ],
      },
      {
        label: "File Management",
        to: "/files",
        icon: FolderCog,
        permission: Permission.ADMIN,
        // tools for the files in the library (a tab each on File Management's page), Library Import and Posters
        children: [
          { label: "Drive Space", to: "/files/drive-space" },
          { label: "Duplicates", to: "/files/duplicates" },
          { label: "Orphaned Files", to: "/files/orphans" },
          { label: "Recycle Bin", to: "/files/recycle-bin" },
          { label: "Library Import", to: "/import" },
          { label: "Posters", to: "/posters" },
        ],
        keywords: [
          "free space", "disk space", "drives", "storage", "duplicates", "copies", "orphaned files", "orphans", "leftovers", "junk", "stray files", "recycle bin", "restore", "deleted files",
          "cleanup", "library import", "import existing", "existing folders", "unmapped folders", "posters", "posterizarr", "artwork", "textless", "backgrounds", "title cards", "season posters", "fanart", "plex posters", "kometa", "overlay",
        ],
      },
    ],
  },
  {
    label: "Manage",
    items: [
      {
        label: "Activity",
        to: "/activity",
        icon: Activity,
        permission: Permission.ADMIN,
        children: [
          { label: "Queue", to: "/activity/queue" },
          { label: "Requests", to: "/requests" },
          { label: "History", to: "/activity/history" },
          { label: "Blocklist", to: "/activity/blocklist" },
          { label: "Manual Import", to: "/activity/manual-import" },
        ],
      },
      {
        label: "Viewers",
        to: "/stats",
        icon: BarChart3,
        permission: Permission.ADMIN,
        server: "plex",
        children: [
          { label: "Overview", to: "/stats/overview" },
          { label: "Users", to: "/stats/users" },
        ],
        keywords: ["server stats", "users", "plex", "streams", "watching", "tautulli", "statistics", "plays", "music", "transcode", "wrapped", "year in review", "gave up", "asked for it", "karma", "4k", "library clock"],
      },
      {
        label: "System",
        to: "/system",
        icon: Server,
        permission: Permission.ADMIN,
        children: [
          { label: "Status", to: "/system/status" },
          { label: "Schedules", to: "/system/schedules" },
          { label: "Backups", to: "/system/backups" },
          { label: "Updates", to: "/system/updates" },
          { label: "Parser", to: "/system/parser" },
          { label: "Logs", to: "/system/logs" },
        ],
      },
      {
        label: "Settings",
        to: "/settings",
        icon: Settings,
        permission: Permission.ADMIN,
        children: [
          { label: "Media Management", to: "/settings/media-management" },
          { label: "Profiles", to: "/settings/profiles" },
          { label: "Indexers", to: "/settings/indexers" },
          { label: "Download Client", to: "/settings/download-client" },
          { label: "Plex", to: "/settings/plex", server: "plex" },
          { label: "Jellyfin", to: "/settings/jellyfin", server: "jellyfin" },
          { label: "Requests", to: "/settings/requests" },
          { label: "Dashboard Link", to: "/settings/dashboard-link" },
          { label: "Users", to: "/settings/users" },
          { label: "Subtitles", to: "/settings/subtitles" },
          { label: "Metadata", to: "/settings/metadata" },
          { label: "General", to: "/settings/general" },
          { label: "Extras", to: "/settings/extras" },
          { label: "Import from Arr", to: "/settings/import" },
          { label: "User Guide", to: "/settings/guide" },
        ],
      },
    ],
  },
];

export const PROFILE_ITEM: NavItem = { label: "Profile", to: "/profile", icon: UserRound };

/** The nav: the admin's permissions and the media servers in use (`servers` unknown: everything). */
export function visibleNav(permissions: number, servers?: { plex: boolean; jellyfin: boolean }): NavSection[] {
  const inUse = (server?: MediaServer) => !server || !servers || servers[server];
  const sections = NAV.map((section) => ({
    ...section,
    items: section.items
      .filter((item) => (item.permission === undefined || hasPermission(item.permission, permissions, item.permissionType)) && inUse(item.server))
      .map((item) => (item.children ? { ...item, children: item.children.filter((c) => inUse(c.server)) } : item)),
  }));
  return sections.filter((s) => s.items.length > 0);
}

export function flatNav(permissions: number, servers?: { plex: boolean; jellyfin: boolean }): NavItem[] {
  return visibleNav(permissions, servers).flatMap((s) => s.items);
}
