import { useQueryClient } from "@tanstack/react-query";
import { Loader2, ShieldAlert, SearchX } from "lucide-react";
import { type LazyExoticComponent, lazy, type ReactNode, Suspense, useEffect } from "react";
import { createBrowserRouter, Link, Navigate, Outlet, RouterProvider, useLocation } from "react-router";
import { AppShell } from "@/components/layout/AppShell";
import { ErrorPage, isStaleCode, reloadForUpdate } from "@/components/layout/ErrorPage";
import { EmptyState } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { isLanguage, type LanguageCode, setLanguage } from "@/i18n";
import { api } from "@/lib/api";
import { useAuthStatus } from "@/lib/auth";
import { rootFoldersQuery } from "@/lib/movies";
import { usePreference } from "@/lib/preferences";
import { hasPermission, Permission } from "@/lib/permissions";
import type { QualityProfile } from "@/lib/types";

/** Each page's code, for `usePreloadPages`. */
const preloaders: (() => Promise<unknown>)[] = [];

/** A page loaded on first visit, so the first screen doesn't wait for every page's code (and FullCalendar's). Unless
 * `preload` is false, its code is also fetched while the browser is idle after an admin signs in. Code that's gone
 * (Mastarr was updated while the tab was open) reloads the app instead of failing. */
// eslint-disable-next-line @typescript-eslint/no-explicit-any
function page<M extends Record<string, any>, K extends keyof M & string>(load: () => Promise<M>, name: K, preload = true): LazyExoticComponent<M[K]> {
  if (preload) preloaders.push(load);
  return lazy(() =>
    load().then(
      (module) => ({ default: module[name] }),
      (error: unknown) => {
        if (isStaleCode(error) && reloadForUpdate()) return new Promise<never>(() => undefined); // the spinner stays up
        throw error;
      },
    ),
  );
}

/** Once an admin is signed in, fetch every page's code while the browser is idle, so opening a page never waits for it
 * (the files are cached for good after that: their names change with their contents). */
function usePreloadPages(enabled: boolean) {
  const qc = useQueryClient();
  useEffect(() => {
    if (!enabled) return;
    const run = () => {
      for (const load of new Set(preloaders)) void load().catch(() => undefined);
      // what the Add, Edit and Request dialogs ask for first
      void qc.prefetchQuery(rootFoldersQuery("movie"));
      void qc.prefetchQuery(rootFoldersQuery("tv"));
      void qc.prefetchQuery({ queryKey: ["qualityprofiles"], queryFn: () => api<QualityProfile[]>("/qualityprofile"), staleTime: 10 * 60_000 });
    };
    if ("requestIdleCallback" in window) {
      const id = window.requestIdleCallback(run, { timeout: 8000 });
      return () => window.cancelIdleCallback(id);
    }
    const id = setTimeout(run, 3000);
    return () => clearTimeout(id);
  }, [enabled, qc]);
}

const LoginPage = page(() => import("@/pages/auth/AuthPages"), "LoginPage", false);
const SetupPage = page(() => import("@/pages/auth/AuthPages"), "SetupPage", false);
const DiscoverPage = page(() => import("@/pages/discover/DiscoverPage"), "DiscoverPage");
const DiscoverGridPage = page(() => import("@/pages/discover/DiscoverPage"), "DiscoverGridPage");
const PaddingGridPage = page(() => import("@/pages/discover/DiscoverPage"), "PaddingGridPage");

const TitlePage = page(() => import("@/pages/discover/TitlePage"), "TitlePage");
const RequestsPage = page(() => import("@/pages/requests/RequestsPage"), "RequestsPage");
const RequestsSettingsPage = page(() => import("@/pages/settings/RequestsSettings"), "RequestsSettingsPage");
const DashboardLinkSettingsPage = page(() => import("@/pages/settings/DashboardLinkSettings"), "DashboardLinkSettingsPage");
const CalendarPage = page(() => import("@/pages/calendar/CalendarPage"), "CalendarPage", false);
const BlocklistPage = page(() => import("@/pages/activity/BlocklistPage"), "BlocklistPage");
const HistoryPage = page(() => import("@/pages/activity/HistoryPage"), "HistoryPage");
const ManualImportPage = page(() => import("@/pages/activity/ManualImportPage"), "ManualImportPage");
const LibraryImportPage = page(() => import("@/pages/library/LibraryImportPage"), "LibraryImportPage");
const MovieDetailPage = page(() => import("@/pages/movies/MovieDetailPage"), "MovieDetailPage");
const MoviesPage = page(() => import("@/pages/movies/MoviesPage"), "MoviesPage");
const SeriesDetailPage = page(() => import("@/pages/tv/SeriesDetailPage"), "SeriesDetailPage");
const SeriesPage = page(() => import("@/pages/tv/SeriesPage"), "SeriesPage");
const CollectionsPage = page(() => import("@/pages/collections/CollectionsPage"), "CollectionsPage");
const PeoplePage = page(() => import("@/pages/people/PeoplePage"), "PeoplePage");
const PersonPage = page(() => import("@/pages/people/PersonPage"), "PersonOnlyPage");
const CompanyPage = page(() => import("@/pages/people/PersonPage"), "CompanyPage");
const WantedCutoffPage = page(() => import("@/pages/wanted/WantedPages"), "WantedCutoffPage");
const WantedMissingPage = page(() => import("@/pages/wanted/WantedPages"), "WantedMissingPage");
const AddNewPage = page(() => import("@/pages/library/AddNewPage"), "AddNewPage");
const QueuePage = page(() => import("@/pages/activity/QueuePage"), "QueuePage");
const ProfilePage = page(() => import("@/pages/ProfilePage"), "ProfilePage");
const ImportSettingsPage = page(() => import("@/pages/settings/ImportPage"), "ImportSettingsPage");
const UserGuidePage = page(() => import("@/pages/settings/guide/UserGuidePage"), "UserGuidePage", false);
const GeneralSettingsPage = page(() => import("@/pages/settings/SettingsPages"), "GeneralSettingsPage");
const ExtrasSettingsPage = page(() => import("@/pages/settings/SettingsPages"), "ExtrasSettingsPage");
const SubtitleSettingsPage = page(() => import("@/pages/settings/SettingsPages"), "SubtitleSettingsPage");
const WatchNowPage = page(() => import("@/pages/watchnow/WatchNowPage"), "WatchNowPage");
const InsightsPage = page(() => import("@/pages/stats/ExtrasPages"), "InsightsPage");
const DashboardPage = page(() => import("@/pages/dashboard/DashboardPage"), "DashboardPage");
const PostersPage = page(() => import("@/pages/posters/PostersPage"), "PostersPage");
const SchedulesPage = page(() => import("@/pages/settings/SchedulesPage"), "SchedulesPage");
const MediaManagementSettingsPage = page(() => import("@/pages/settings/SettingsPages"), "MediaManagementSettingsPage");
const MetadataSettingsPage = page(() => import("@/pages/settings/SettingsPages"), "MetadataSettingsPage");
const DownloadClientSettingsPage = page(() => import("@/pages/settings/DownloadClientSettings"), "DownloadClientSettingsPage");
const IndexersSettingsPage = page(() => import("@/pages/settings/IndexersSettings"), "IndexersSettingsPage");
const UsersSettingsPage = page(() => import("@/pages/settings/UsersSettings"), "UsersSettingsPage");
const PlexSettingsPage = page(() => import("@/pages/settings/PlexSettings"), "PlexSettingsPage");
const JellyfinSettingsPage = page(() => import("@/pages/settings/JellyfinSettings"), "JellyfinSettingsPage");
const ProfilesSettingsPage = page(() => import("@/pages/settings/ProfilesPage"), "ProfilesSettingsPage");
const ParserPage = page(() => import("@/pages/system/ParserPage"), "ParserPage");
const LogsPage = page(() => import("@/pages/system/SystemPages"), "LogsPage");
const SystemStatusPage = page(() => import("@/pages/system/SystemPages"), "SystemStatusPage");
const BackupsPage = page(() => import("@/pages/system/MaintenancePages"), "BackupsPage");
const UpdatesPage = page(() => import("@/pages/system/MaintenancePages"), "UpdatesPage");
const FileManagementPage = page(() => import("@/pages/files/FileManagementPage"), "FileManagementPage");
const StatsOverviewPage = page(() => import("@/pages/stats/ServerStatsPages"), "OverviewPage");
const StatsUsersPage = page(() => import("@/pages/stats/ServerStatsPages"), "StatsUsersPage");
const StatsHistoryPage = page(() => import("@/pages/stats/ServerStatsPages"), "StatsHistoryPage");

function FullPageSpinner() {
  return (
    <div className="flex min-h-dvh items-center justify-center">
      <Loader2 className="size-6 animate-spin text-muted-foreground" />
    </div>
  );
}

function RequireAuth() {
  const { data, isLoading, isError } = useAuthStatus();
  usePreloadPages(Boolean(data?.authenticated && data.user && hasPermission(Permission.ADMIN, data.user.permissions)));
  if (isLoading) return <FullPageSpinner />;
  if (isError || !data) {
    return (
      <div className="flex min-h-dvh items-center justify-center p-6">
        <EmptyState icon={ShieldAlert} title="Can't Reach the Server" description="Is Mastarr running?" />
      </div>
    );
  }
  if (data.setup_required) return <Navigate to="/setup" replace />;
  if (!data.authenticated || !data.user) return <Navigate to="/login" replace />;
  return <Outlet />;
}

function Guard({ permission, type = "and", children }: { permission: number | number[]; type?: "and" | "or"; children: ReactNode }) {
  const { data } = useAuthStatus();
  if (!data?.user || !hasPermission(permission, data.user.permissions, type)) {
    return (
      <EmptyState
        icon={ShieldAlert}
        title="You Don't Have Access to This Page"
        description="Ask an admin if you think you should."
        action={
          <Button variant="outline" asChild>
            <Link to="/">Go home</Link>
          </Button>
        }
      />
    );
  }
  return <>{children}</>;
}

const admin = (el: ReactNode) => <Guard permission={Permission.ADMIN}>{el}</Guard>;

/** Where "/" goes: the dashboard (only admins sign in). */
function Home() {
  return <Navigate to="/dashboard" replace />;
}

/** The movie and series Library Imports are one page now (a tab picks which); old links keep their root folder. */
function ImportRedirect({ type }: { type: "movie" | "tv" }) {
  const params = new URLSearchParams(useLocation().search);
  if (type === "tv") params.set("type", "tv");
  const query = params.toString();
  return <Navigate to={`/import${query ? `?${query}` : ""}`} replace />;
}

function NotFound() {
  return (
    <EmptyState
      icon={SearchX}
      title="Page Not Found"
      action={
        <Button variant="outline" asChild>
          <Link to="/">Go home</Link>
        </Button>
      }
    />
  );
}

const router = createBrowserRouter([
  { path: "/login", element: <Suspense fallback={<FullPageSpinner />}><LoginPage /></Suspense>, errorElement: <ErrorPage /> },
  { path: "/setup", element: <Suspense fallback={<FullPageSpinner />}><SetupPage /></Suspense>, errorElement: <ErrorPage /> },
  {
    element: <RequireAuth />,
    errorElement: <ErrorPage />,
    children: [
      {
        element: <AppShell />,
        children: [
          { index: true, element: <Home /> },
          { path: "dashboard", element: admin(<DashboardPage />) },
          { path: "discover", element: <DiscoverPage /> },
          { path: "discover/padding", element: <PaddingGridPage /> },
          { path: "discover/:kind", element: <DiscoverGridPage /> },
          { path: "discover/:kind/:id", element: <DiscoverGridPage /> },
          { path: "title/:mediaType/:tmdbId", element: <TitlePage /> },
          { path: "person/:id", element: <PersonPage /> },
          { path: "company/:id", element: <CompanyPage /> },
          {
            path: "requests",
            element: (
              <Guard permission={[Permission.REQUEST_MOVIE, Permission.REQUEST_TV, Permission.MANAGE_REQUESTS]} type="or">
                <RequestsPage />
              </Guard>
            ),
          },
          { path: "calendar", element: <Guard permission={Permission.VIEW_CALENDAR}>{<CalendarPage />}</Guard> },
          { path: "movies", element: admin(<MoviesPage />) },
          { path: "watch", element: admin(<WatchNowPage />) },
          { path: "movies/add", element: admin(<AddNewPage key="movie" mediaType="movie" />) },
          { path: "movies/import", element: <ImportRedirect type="movie" /> },
          { path: "import", element: admin(<LibraryImportPage />) },
          { path: "movies/:id", element: admin(<MovieDetailPage />) },
          { path: "tv", element: admin(<SeriesPage />) },
          { path: "tv/add", element: admin(<AddNewPage key="tv" mediaType="tv" />) },
          { path: "tv/import", element: <ImportRedirect type="tv" /> },
          { path: "tv/:id", element: admin(<SeriesDetailPage />) },
          { path: "collections", element: admin(<CollectionsPage />) },
          { path: "following", element: admin(<PeoplePage />) },
          { path: "people", element: <Navigate to="/following" replace /> },
          { path: "stats", element: <Navigate to="/stats/overview" replace /> },
          { path: "stats/now-playing", element: <Navigate to="/dashboard" replace /> },
          { path: "stats/overview", element: admin(<StatsOverviewPage />) },
          { path: "stats/users", element: admin(<StatsUsersPage />) },
          { path: "stats/history", element: admin(<StatsHistoryPage />) },
          { path: "stats/wrapped", element: <Navigate to="/stats/overview?tab=wrapped" replace /> },
          { path: "stats/insights", element: admin(<InsightsPage />) },
          { path: "posters", element: admin(<PostersPage />) },
          { path: "files", element: <Navigate to="/files/drive-space" replace /> },
          { path: "files/old-and-in-the-way", element: <Navigate to="/movies" replace /> },
          { path: "files/:tab", element: admin(<FileManagementPage />) },
          { path: "oldintheway", element: <Navigate to="/movies" replace /> },
          { path: "wanted", element: <Navigate to="/wanted/missing" replace /> },
          { path: "wanted/missing", element: admin(<WantedMissingPage />) },
          { path: "wanted/cutoff", element: admin(<WantedCutoffPage />) },
          { path: "activity", element: <Navigate to="/activity/queue" replace /> },
          { path: "activity/queue", element: admin(<QueuePage />) },
          { path: "activity/history", element: admin(<HistoryPage />) },
          { path: "activity/blocklist", element: admin(<BlocklistPage />) },
          { path: "activity/manual-import", element: admin(<ManualImportPage />) },
          { path: "settings", element: <Navigate to="/settings/general" replace /> },
          { path: "settings/general", element: admin(<GeneralSettingsPage />) },
          { path: "settings/extras", element: admin(<ExtrasSettingsPage />) },
          { path: "settings/subtitles", element: admin(<SubtitleSettingsPage />) },
          { path: "settings/nas", element: <Navigate to="/settings/media-management#nas" replace /> },
          { path: "settings/schedules", element: <Navigate to="/system/schedules" replace /> },
          { path: "settings/users", element: admin(<UsersSettingsPage />) },
          { path: "settings/metadata", element: admin(<MetadataSettingsPage />) },
          { path: "settings/quality", element: <Navigate to="/settings/profiles" replace /> },
          { path: "settings/profiles", element: admin(<ProfilesSettingsPage />) },
          { path: "settings/media-management", element: admin(<MediaManagementSettingsPage />) },
          { path: "settings/indexers", element: admin(<IndexersSettingsPage />) },
          { path: "settings/download-client", element: admin(<DownloadClientSettingsPage />) },
          { path: "settings/import", element: admin(<ImportSettingsPage />) },
          { path: "settings/guide", element: admin(<UserGuidePage />) },
          { path: "settings/plex", element: admin(<PlexSettingsPage />) },
          { path: "settings/jellyfin", element: admin(<JellyfinSettingsPage />) },
          { path: "settings/requests", element: admin(<RequestsSettingsPage />) },
          { path: "settings/dashboard-link", element: admin(<DashboardLinkSettingsPage />) },
          { path: "system", element: <Navigate to="/system/status" replace /> },
          { path: "system/status", element: admin(<SystemStatusPage />) },
          { path: "system/schedules", element: admin(<SchedulesPage />) },
          { path: "system/tasks", element: <Navigate to="/system/schedules" replace /> },
          { path: "system/backups", element: admin(<BackupsPage />) },
          { path: "explore/six-degrees", element: <Navigate to="/watch" replace /> },
          { path: "explore/*", element: <Navigate to="/dashboard" replace /> },
          { path: "system/updates", element: admin(<UpdatesPage />) },
          { path: "system/parser", element: admin(<ParserPage />) },
          { path: "system/drivespace", element: <Navigate to="/files/drive-space" replace /> },
          { path: "system/logs", element: admin(<LogsPage />) },
          { path: "profile", element: <ProfilePage /> },
          { path: "*", element: <NotFound /> },
        ],
      },
    ],
  },
]);


/** The page's language: the person's own (their profile), else the app's (Settings > General). */
function LanguageSync() {
  const { data } = useAuthStatus();
  const app = isLanguage(data?.language) ? data.language : "en";
  if (data?.authenticated) return <UserLanguage app={app} />;
  return <ApplyLanguage code={app} />;
}

function UserLanguage({ app }: { app: LanguageCode }) {
  const [mine] = usePreference<string>("language", "", (v): v is string => typeof v === "string");
  return <ApplyLanguage code={isLanguage(mine) ? mine : app} />;
}

function ApplyLanguage({ code }: { code: LanguageCode }) {
  useEffect(() => {
    void setLanguage(code);
  }, [code]);
  return null;
}

export function App() {
  return (
    <>
      <LanguageSync />
      <RouterProvider router={router} />
    </>
  );
}
