import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus, Save, Trash2 } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { toast } from "sonner";
import { PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, CardContent, CardHeader, CardTitle, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { AVAILABILITY_OPTIONS, useMovieProfiles, useRootFolders } from "@/lib/movies";
import { SERIES_TYPES, useTvProfiles, useTvRootFolders } from "@/lib/tv";
import type { SettingsSection, User } from "@/lib/types";
import { relativeTime } from "@/lib/utils";
import { useSettingsSection } from "@/pages/settings/SchemaForm";

interface Feed {
  id: string;
  name: string;
  url: string;
  user_id: number | null;
  rules_user_id: number | null;
  enabled: boolean;
}

interface ImportList {
  id: string;
  name: string;
  url: string;
  user_id: number | null;
  rules_user_id: number | null;
  enabled: boolean;
}

interface RequestValues {
  movie_root_folder: string;
  movie_profile_id: number | null;
  movie_minimum_availability: string;
  tv_root_folder: string;
  tv_profile_id: number | null;
  tv_series_type: string;
  tv_season_folder: boolean;
  tv_monitor_new_items: string;
  watchlist_tv_seasons: string;
  watchlist_cancel_removed: boolean;
  rss_feeds: Feed[];
  import_lists: ImportList[];
  trakt_client_id: string;
  karma_bonus: number;
}

function Field({ label, hint, children }: { label: string; hint?: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[220px_minmax(0,1fr)] sm:items-start sm:gap-6">
      <div>
        <Label>{label}</Label>
        {hint && <p className="mt-0.5 text-xs text-muted-foreground">{hint}</p>}
      </div>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

function useSave<T extends object>(key: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (values: T) => api<SettingsSection>(`/settings/${key}`, { method: "PUT", body: values }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", key], res);
      toast.success(`${res.title} settings saved`);
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
}

function SaveBar({ dirty, pending, onSave, onDiscard }: { dirty: boolean; pending: boolean; onSave: () => void; onDiscard: () => void }) {
  return (
    <div className="flex justify-end gap-2">
      <Button variant="ghost" disabled={!dirty || pending} onClick={onDiscard}>
        Discard
      </Button>
      <Button disabled={!dirty || pending} onClick={onSave}>
        {pending ? <Loader2 className="animate-spin" /> : <Save />} Save
      </Button>
    </div>
  );
}

function userName(u: User): string {
  return u.display_name || u.plex_username || u.username || `User ${u.id}`;
}

export function RequestsSettingsPage() {
  const { data, isLoading } = useSettingsSection("requests");
  const [values, setValues] = useState<RequestValues | null>(null);
  const save = useSave<RequestValues>("requests");
  const movieRoots = useRootFolders();
  const tvRoots = useTvRootFolders();
  const movieProfiles = useMovieProfiles();
  const tvProfiles = useTvProfiles();
  const { data: users = [] } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users"), staleTime: 60_000 });
  useEffect(() => {
    if (data) setValues(data.values as unknown as RequestValues);
  }, [data]);
  if (isLoading || !values || !data) return <Skeleton className="h-64 w-full max-w-4xl" />;
  const set = (patch: Partial<RequestValues>) => setValues({ ...values, ...patch });
  const setFeed = (i: number, patch: Partial<Feed>) => set({ rss_feeds: values.rss_feeds.map((f, j) => (j === i ? { ...f, ...patch } : f)) });
  const dirty = JSON.stringify(values) !== JSON.stringify(data.values);
  const userOptions = users.map((u) => ({ value: String(u.id), label: userName(u) }));
  const rootOptions = (roots: { path: string }[] | undefined) => [{ value: "", label: "First root folder" }, ...(roots ?? []).map((r) => ({ value: r.path, label: r.path }))];
  const profileOptions = (profiles: { id: number; name: string }[] | undefined) => [{ value: "", label: "First profile" }, ...(profiles ?? []).map((p) => ({ value: String(p.id), label: p.name }))];

  return (
    <>
      <PageHeader title="Requests" />
      <div className="flex max-w-4xl flex-col gap-6">
        <Card>
          <CardHeader>
            <CardTitle>Movies</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <Field label="Root folder">
              <Select value={values.movie_root_folder} onValueChange={(v) => set({ movie_root_folder: v })} options={rootOptions(movieRoots.data)} />
            </Field>
            <Field label="Quality profile">
              <Select value={values.movie_profile_id ? String(values.movie_profile_id) : ""} onValueChange={(v) => set({ movie_profile_id: v ? Number(v) : null })} options={profileOptions(movieProfiles.data)} />
            </Field>
            <Field label="Search from">
              <Select value={values.movie_minimum_availability} onValueChange={(v) => set({ movie_minimum_availability: v })} options={AVAILABILITY_OPTIONS} />
            </Field>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>TV</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <Field label="Root folder">
              <Select value={values.tv_root_folder} onValueChange={(v) => set({ tv_root_folder: v })} options={rootOptions(tvRoots.data)} />
            </Field>
            <Field label="Quality profile">
              <Select value={values.tv_profile_id ? String(values.tv_profile_id) : ""} onValueChange={(v) => set({ tv_profile_id: v ? Number(v) : null })} options={profileOptions(tvProfiles.data)} />
            </Field>
            <Field label="Series type">
              <Select value={values.tv_series_type} onValueChange={(v) => set({ tv_series_type: v })} options={SERIES_TYPES} />
            </Field>
            <Field label="Monitor new seasons">
              <Select
                value={values.tv_monitor_new_items}
                onValueChange={(v) => set({ tv_monitor_new_items: v })}
                options={[
                  { value: "all", label: "All new seasons" },
                  { value: "none", label: "None" },
                ]}
              />
            </Field>
            <Field label="Season folders">
              <Switch checked={values.tv_season_folder} onCheckedChange={(tv_season_folder) => set({ tv_season_folder })} />
            </Field>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Watchlists</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-4">
            <Field label="Watchlisted series request">
              <Select
                value={values.watchlist_tv_seasons}
                onValueChange={(v) => set({ watchlist_tv_seasons: v })}
                options={[
                  { value: "all", label: "All seasons" },
                  { value: "first", label: "First season" },
                  { value: "latest", label: "Latest season" },
                ]}
              />
            </Field>
            <Field label="Cancel on removal">
              <Switch checked={values.watchlist_cancel_removed} onCheckedChange={(watchlist_cancel_removed) => set({ watchlist_cancel_removed })} />
            </Field>
            <Field
              label="Request karma"
            >
              <Input
                type="number"
                min={0}
                max={50}
                className="w-28"
                value={values.karma_bonus ?? 0}
                onChange={(e) => set({ karma_bonus: Math.max(0, Math.min(50, Number(e.target.value) || 0)) })}
              />
            </Field>
          </CardContent>
        </Card>
        <Card>
          <CardHeader>
            <CardTitle>Watchlist RSS Feeds</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-col gap-3">
            {values.rss_feeds.map((feed, i) => (
              <div key={feed.id} className="grid grid-cols-1 gap-2 rounded-lg border p-3 sm:grid-cols-2">
                <Input value={feed.name} onChange={(e) => setFeed(i, { name: e.target.value })} placeholder="Name (e.g. Alex's watchlist)" aria-label="Feed name" />
                <Input value={feed.url} onChange={(e) => setFeed(i, { url: e.target.value })} placeholder="https://rss.plex.tv/…" className="tabular-nums text-[13px]" aria-label="Feed URL" />
                <Select aria-label="Request as" value={feed.user_id ? String(feed.user_id) : ""} onValueChange={(v) => setFeed(i, { user_id: v ? Number(v) : null })} options={[{ value: "", label: "Request as…" }, ...userOptions]} />
                <Select
                  aria-label="Rule set"
                  value={feed.rules_user_id ? String(feed.rules_user_id) : ""}
                  onValueChange={(v) => setFeed(i, { rules_user_id: v ? Number(v) : null })}
                  options={[{ value: "", label: "Rules of the requesting user" }, ...userOptions.map((o) => ({ ...o, label: `Rules of ${o.label}` }))]}
                />
                <div className="flex items-center justify-between sm:col-span-2">
                  <label className="flex items-center gap-2 text-sm">
                    <Switch checked={feed.enabled} onCheckedChange={(enabled) => setFeed(i, { enabled })} /> Enabled
                  </label>
                  <Button variant="ghost" size="sm" className="text-destructive hover:text-destructive" onClick={() => set({ rss_feeds: values.rss_feeds.filter((_, j) => j !== i) })}>
                    <Trash2 /> Remove
                  </Button>
                </div>
              </div>
            ))}
            <Button
              variant="outline"
              size="sm"
              className="w-fit"
              onClick={() => set({ rss_feeds: [...values.rss_feeds, { id: crypto.randomUUID().slice(0, 8), name: "", url: "", user_id: null, rules_user_id: null, enabled: true }] })}
            >
              <Plus /> Add feed
            </Button>
          </CardContent>
        </Card>
        <SaveBar dirty={dirty} pending={save.isPending} onSave={() => save.mutate(values)} onDiscard={() => setValues(data.values as unknown as RequestValues)} />
        <FriendWatchlists />
      </div>
    </>
  );
}

interface PlexFriend {
  plex_id: number;
  name: string;
  username: string;
  thumb: string | null;
  user_id: number | null;
  following: boolean;
  friend: boolean;
}

interface WatchlistStat {
  owner: string;
  synced_at: string | null;
  error: string | null;
  requested: number;
}

/** People the server is shared with: follow one to request what they put on their Plex watchlist, read through the
 * owner's Plex account (only the admin signs in to Mastarr). Switches apply at once. */
function FriendWatchlists() {
  const qc = useQueryClient();
  const { data, isLoading, error } = useQuery({ queryKey: ["plex", "friends"], queryFn: () => api<PlexFriend[]>("/plex/friends"), staleTime: 60_000 });
  const { data: stats = [] } = useQuery({ queryKey: ["plex", "watchlist"], queryFn: () => api<WatchlistStat[]>("/plex/watchlist"), refetchInterval: 5 * 60_000 });
  const toggle = useMutation({
    mutationFn: ({ friend, following }: { friend: PlexFriend; following: boolean }) => api<{ user_id: number }>(`/plex/friends/${friend.plex_id}`, { method: "PUT", body: { following } }),
    onSuccess: (_, { friend, following }) => {
      qc.invalidateQueries({ queryKey: ["plex"] });
      qc.invalidateQueries({ queryKey: ["users"] });
      toast.success(following ? `Following ${friend.name}'s watchlist` : `Stopped following ${friend.name}'s watchlist`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const statOf = (userId: number | null) => stats.find((s) => s.owner === `user:${userId}`);
  return (
    <Card>
      <CardHeader>
        <CardTitle>Friends' Watchlists</CardTitle>
      </CardHeader>
      <CardContent>
        {isLoading ? (
          <Skeleton className="h-24 w-full" />
        ) : error ? (
          <p className="text-sm text-destructive">{errorMessage(error)}</p>
        ) : (data ?? []).length === 0 ? (
          <p className="text-sm text-muted-foreground">Nobody else has access to the server.</p>
        ) : (
          <div className="flex flex-col rounded-lg border">
            {(data ?? []).map((f) => {
              const stat = f.following ? statOf(f.user_id) : undefined;
              return (
                <div key={f.plex_id} className="flex items-center gap-3 border-b px-3 py-2.5 text-sm last:border-b-0">
                  {f.thumb ? <img src={f.thumb} alt="" className="size-7 shrink-0 rounded-full" /> : <span className="size-7 shrink-0 rounded-full bg-muted" />}
                  <div className="min-w-0 flex-1">
                    <div className="truncate font-medium">{f.name}</div>
                    {!f.friend ? (
                      <div className="text-xs text-muted-foreground">Watchlist not shared</div>
                    ) : stat?.error ? (
                      <div className="truncate text-xs text-destructive">{stat.error}</div>
                    ) : stat?.synced_at ? (
                      <div className="text-xs text-muted-foreground tabular-nums">{`${stat.requested} requested · checked ${relativeTime(stat.synced_at)}`}</div>
                    ) : null}
                  </div>
                  <Switch
                    aria-label={`Follow ${f.name}'s watchlist`}
                    checked={f.following}
                    disabled={toggle.isPending || (!f.friend && !f.following)}
                    onCheckedChange={(following) => toggle.mutate({ friend: f, following })}
                  />
                </div>
              );
            })}
          </div>
        )}
      </CardContent>
    </Card>
  );
}
