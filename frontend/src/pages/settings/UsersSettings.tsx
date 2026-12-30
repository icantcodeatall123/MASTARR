import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Loader2, Pencil, Save, Trash2, UserPlus, Users } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Badge, Card, CardContent, CardHeader, CardTitle, Checkbox, Label, Skeleton, Switch, UserAvatar } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import { hasPermission, Permission, togglePermission } from "@/lib/permissions";
import type { PermissionInfo, SettingsSection, User } from "@/lib/types";
import { cn } from "@/lib/utils";

// US certifications (TMDB release_dates / content_ratings values); the country is configurable in Metadata.
const CERTIFICATIONS = ["G", "PG", "PG-13", "R", "NC-17", "NR", "TV-Y", "TV-Y7", "TV-G", "TV-PG", "TV-14", "TV-MA"];

function usePermissionList() {
  return useQuery({ queryKey: ["users", "permissions"], queryFn: () => api<PermissionInfo[]>("/users/permissions"), staleTime: Infinity });
}

function PermissionChecklist({ value, onChange }: { value: number; onChange: (v: number) => void }) {
  const { data: perms = [] } = usePermissionList();
  const admin = hasPermission(Permission.ADMIN, value);
  return (
    <div className="grid grid-cols-1 gap-1 sm:grid-cols-2">
      {perms.map((p) => {
        const isAdminRow = p.value === Permission.ADMIN;
        const implied = admin && !isAdminRow;
        const checked = implied || Math.floor(value / p.value) % 2 === 1;
        return (
          <label
            key={p.key}
            className={cn(
              "flex cursor-pointer items-start gap-3 rounded-lg border border-transparent p-2.5 transition hover:bg-accent/50",
              checked && "border-border bg-accent/30",
              implied && "cursor-default opacity-60",
            )}
          >
            <Checkbox className="mt-0.5" checked={checked} disabled={implied} onCheckedChange={(c) => onChange(togglePermission(value, p.value, c === true))} />
            <span className="min-w-0">
              <span className="block text-sm font-medium">{p.label}</span>
              <span className="block text-xs text-muted-foreground">{p.description}</span>
            </span>
          </label>
        );
      })}
    </div>
  );
}

function NumberField({ id, label, value, onChange, step, placeholder }: { id: string; label: string; value: number | null; onChange: (v: number | null) => void; step?: string; placeholder?: string }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id} className="text-xs text-muted-foreground">
        {label}
      </Label>
      <Input
        id={id}
        type="number"
        min={0}
        step={step}
        placeholder={placeholder ?? "Unlimited"}
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value === "" ? null : Number(e.target.value))}
      />
    </div>
  );
}

type UserDraft = Pick<
  User,
  | "display_name"
  | "permissions"
  | "movie_quota_limit"
  | "movie_quota_days"
  | "tv_quota_limit"
  | "tv_quota_days"
  | "min_imdb_rating"
  | "min_imdb_votes"
  | "allowed_certifications"
  | "content_rules_apply_manual"
>;

function EditUserDialog({ user, onClose }: { user: User | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<UserDraft | null>(null);

  useEffect(() => {
    if (user) {
      setDraft({
        display_name: user.display_name,
        permissions: user.permissions,
        movie_quota_limit: user.movie_quota_limit,
        movie_quota_days: user.movie_quota_days,
        tv_quota_limit: user.tv_quota_limit,
        tv_quota_days: user.tv_quota_days,
        min_imdb_rating: user.min_imdb_rating,
        min_imdb_votes: user.min_imdb_votes,
        allowed_certifications: user.allowed_certifications,
        content_rules_apply_manual: user.content_rules_apply_manual,
      });
    }
  }, [user]);

  const save = useMutation({
    // an empty name goes back to their Plex, Jellyfin or sign-in name
    mutationFn: (body: UserDraft) => api<User>(`/users/${user?.id}`, { method: "PUT", body: { ...body, display_name: body.display_name?.trim() || null } }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["users"] });
      qc.invalidateQueries({ queryKey: ["auth"] });
      toast.success("User updated");
      onClose();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const set = <K extends keyof UserDraft>(key: K, v: UserDraft[K]) => setDraft((d) => (d ? { ...d, [key]: v } : d));
  const certs = draft?.allowed_certifications ?? [];
  const toggleCert = (c: string) => set("allowed_certifications", certs.includes(c) ? certs.filter((x) => x !== c) : [...certs, c]);

  return (
    <Dialog open={user !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent aria-describedby={undefined} className="max-h-[90dvh] overflow-y-auto sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Edit {user?.name}</DialogTitle>
        </DialogHeader>
        {draft && (
          <div className="flex flex-col gap-6">
            <section className="flex flex-col gap-2">
              <Label htmlFor="user-name">Name</Label>
              <Input
                id="user-name"
                value={draft.display_name ?? ""}
                placeholder={user?.plex_username || user?.jellyfin_username || user?.username || user?.email || ""}
                onChange={(e) => set("display_name", e.target.value)}
                className="max-w-sm"
              />
            </section>
            <section>
              <h3 className="mb-2 text-sm font-medium">Permissions</h3>
              <PermissionChecklist value={draft.permissions} onChange={(v) => set("permissions", v)} />
            </section>
            <section>
              <h3 className="mb-1 text-sm font-medium">Request Quotas</h3>
              <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
                <NumberField id="mql" label="Movies" value={draft.movie_quota_limit} onChange={(v) => set("movie_quota_limit", v)} placeholder="Default" />
                <NumberField id="mqd" label="per days" value={draft.movie_quota_days} onChange={(v) => set("movie_quota_days", v)} placeholder="Default" />
                <NumberField id="tql" label="Seasons" value={draft.tv_quota_limit} onChange={(v) => set("tv_quota_limit", v)} placeholder="Default" />
                <NumberField id="tqd" label="per days" value={draft.tv_quota_days} onChange={(v) => set("tv_quota_days", v)} placeholder="Default" />
              </div>
            </section>
            <section>
              <h3 className="mb-1 text-sm font-medium">Content Rules</h3>
              <div className="grid grid-cols-2 gap-3">
                <NumberField id="mir" label="Minimum IMDb rating" step="0.1" value={draft.min_imdb_rating} onChange={(v) => set("min_imdb_rating", v)} placeholder="Any" />
                <NumberField id="miv" label="Minimum IMDb votes" value={draft.min_imdb_votes} onChange={(v) => set("min_imdb_votes", v)} placeholder="Any" />
              </div>
              <div className="mt-3 flex flex-wrap gap-1.5" role="group" aria-label="Allowed certifications">
                {CERTIFICATIONS.map((c) => {
                  const on = certs.includes(c);
                  return (
                    <button
                      key={c}
                      type="button"
                      aria-pressed={on}
                      onClick={() => toggleCert(c)}
                      className={cn(
                        "rounded-md border px-2.5 py-1 text-xs font-medium transition",
                        on ? "border-primary/50 bg-primary/15 text-primary" : "text-muted-foreground hover:bg-accent",
                      )}
                    >
                      {c}
                    </button>
                  );
                })}
              </div>
              <label className="mt-4 flex items-center gap-3 text-sm">
                <Switch checked={draft.content_rules_apply_manual} onCheckedChange={(c) => set("content_rules_apply_manual", c)} />
                Also apply to manual requests
              </label>
            </section>
          </div>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!draft || save.isPending} onClick={() => draft && save.mutate(draft)}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
            Save
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function UserList() {
  const me = useCurrentUser();
  const qc = useQueryClient();
  const [editing, setEditing] = useState<User | null>(null);
  const [deleting, setDeleting] = useState<User | null>(null);
  const { data, isLoading } = useQuery({ queryKey: ["users"], queryFn: () => api<User[]>("/users") });
  const remove = useMutation({
    mutationFn: (id: number) => api(`/users/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      setDeleting(null);
      qc.invalidateQueries({ queryKey: ["users"] });
      toast.success("User deleted");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (isLoading) {
    return (
      <Card>
        {[0, 1].map((i) => (
          <div key={i} className="flex items-center gap-3 border-b px-5 py-4 last:border-0">
            <Skeleton className="size-9 rounded-full" />
            <div className="flex-1">
              <Skeleton className="h-4 w-40" />
              <Skeleton className="mt-1.5 h-3 w-24" />
            </div>
          </div>
        ))}
      </Card>
    );
  }
  if (!data || data.length === 0) {
    return <EmptyState icon={Users} title="No Users" />;
  }

  return (
    <>
      <Card className="overflow-hidden">
        <ul className="divide-y">
          {data.map((u) => (
            <li key={u.id} className="flex items-center gap-3 px-4 py-3 sm:px-5">
              <UserAvatar name={u.name} src={u.avatar} className="size-9" />
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="truncate text-sm font-medium">{u.name}</span>
                  {u.is_admin && <Badge>Admin</Badge>}
                  <Badge variant="secondary">{u.user_type === "plex" ? "Plex" : "Local"}</Badge>
                  {u.id === me.id && <Badge variant="outline">You</Badge>}
                </div>
                {u.allowed_certifications?.length ? <div className="mt-0.5 text-xs text-muted-foreground">{u.allowed_certifications.join(", ")}</div> : null}
              </div>
              <Button variant="ghost" size="icon-sm" onClick={() => setEditing(u)} aria-label={`Edit ${u.name}`}>
                <Pencil />
              </Button>
              <Button
                variant="ghost"
                size="icon-sm"
                disabled={u.id === me.id}
                onClick={() => setDeleting(u)}
                aria-label={`Delete ${u.name}`}
                className="text-muted-foreground hover:text-destructive"
              >
                <Trash2 />
              </Button>
            </li>
          ))}
        </ul>
      </Card>
      <EditUserDialog user={editing} onClose={() => setEditing(null)} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.name}?`}
        description="Their requests stay, and their watchlist is no longer followed."
        confirmLabel="Delete user"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </>
  );
}

interface UserDefaults {
  default_permissions: number;
  movie_quota: { quota_limit: number | null; quota_days: number | null };
  tv_quota: { quota_limit: number | null; quota_days: number | null };
}

function DefaultsCard() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["settings", "users"], queryFn: () => api<SettingsSection>("/settings/users") });
  const [draft, setDraft] = useState<UserDefaults | null>(null);
  useEffect(() => {
    if (data) setDraft(data.values as unknown as UserDefaults);
  }, [data]);
  const save = useMutation({
    mutationFn: (body: UserDefaults) => api<SettingsSection>("/settings/users", { method: "PUT", body }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", "users"], res);
      toast.success("Defaults saved");
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (!draft) return <Skeleton className="h-64 w-full rounded-xl" />;

  return (
    <Card>
      <CardHeader>
        <CardTitle>Defaults for New Users</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-6">
        <PermissionChecklist value={draft.default_permissions} onChange={(v) => setDraft({ ...draft, default_permissions: v })} />
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-4">
          <NumberField id="dmql" label="Movies" value={draft.movie_quota.quota_limit} onChange={(v) => setDraft({ ...draft, movie_quota: { ...draft.movie_quota, quota_limit: v } })} />
          <NumberField id="dmqd" label="per days" value={draft.movie_quota.quota_days} onChange={(v) => setDraft({ ...draft, movie_quota: { ...draft.movie_quota, quota_days: v } })} placeholder="7" />
          <NumberField id="dtql" label="Seasons" value={draft.tv_quota.quota_limit} onChange={(v) => setDraft({ ...draft, tv_quota: { ...draft.tv_quota, quota_limit: v } })} />
          <NumberField id="dtqd" label="per days" value={draft.tv_quota.quota_days} onChange={(v) => setDraft({ ...draft, tv_quota: { ...draft.tv_quota, quota_days: v } })} placeholder="7" />
        </div>
      </CardContent>
      <div className="flex justify-end border-t px-5 py-3">
        <Button disabled={save.isPending} onClick={() => save.mutate(draft)}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
          Save defaults
        </Button>
      </div>
    </Card>
  );
}

interface PlexShare {
  id: number;
  title: string;
  username: string;
  email: string | null;
  thumb: string | null;
  imported: boolean;
}

/** Seerr's "Import Plex Users": the people the server is shared with, imported with the default permissions. */
function ImportPlexUsers() {
  const qc = useQueryClient();
  const [open, setOpen] = useState(false);
  const [chosen, setChosen] = useState<number[]>([]);
  const { data, isLoading, error } = useQuery({ queryKey: ["users", "plex"], queryFn: () => api<PlexShare[]>("/users/plex"), enabled: open });
  const run = useMutation({
    mutationFn: () => api<{ imported: number }>("/users/plex/import", { body: { plex_ids: chosen } }),
    onSuccess: (r) => {
      toast.success(`${r.imported} user${r.imported === 1 ? "" : "s"} imported`);
      qc.invalidateQueries({ queryKey: ["users"] });
      setOpen(false);
      setChosen([]);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const available = (data ?? []).filter((u) => !u.imported);
  return (
    <>
      <Button variant="outline" onClick={() => setOpen(true)}>
        <UserPlus /> Import Plex users
      </Button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent aria-describedby={undefined} className="sm:max-w-md">
          <DialogHeader>
            <DialogTitle>Import Plex Users</DialogTitle>
          </DialogHeader>
          {isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : error ? (
            <p className="text-sm text-destructive">{errorMessage(error)}</p>
          ) : (data ?? []).length === 0 ? (
            <p className="text-sm text-muted-foreground">Nobody else has access to the server.</p>
          ) : (
            <div className="flex max-h-80 flex-col overflow-y-auto rounded-lg border">
              {(data ?? []).map((u) => (
                <label key={u.id} className="flex items-center gap-3 border-b px-3 py-2 text-sm last:border-b-0">
                  <Checkbox checked={u.imported || chosen.includes(u.id)} disabled={u.imported} onCheckedChange={(on) => setChosen(on ? [...chosen, u.id] : chosen.filter((c) => c !== u.id))} />
                  {u.thumb ? <img src={u.thumb} alt="" className="size-6 rounded-full" /> : <span className="size-6 rounded-full bg-muted" />}
                  <span className="min-w-0 flex-1 truncate">{u.username || u.title}</span>
                  {u.imported && <span className="text-xs text-muted-foreground">Imported</span>}
                </label>
              ))}
            </div>
          )}
          <DialogFooter>
            <Button variant="ghost" onClick={() => setOpen(false)}>
              Cancel
            </Button>
            <Button onClick={() => run.mutate()} disabled={chosen.length === 0 || run.isPending || available.length === 0}>
              {run.isPending && <Loader2 className="animate-spin" />} Import {chosen.length || ""}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </>
  );
}

/** Seerr's "Import Jellyfin Users": the server's users, imported with the default permissions. */
export function UsersSettingsPage() {
  const servers = useAuthStatus().data?.servers;
  return (
    <>
      <PageHeader
        title="Users"
        actions={
          <>
            {servers?.plex !== false && <ImportPlexUsers />}
          </>
        }
      />
      <UserList />
      <div className="mt-10">
        <DefaultsCard />
      </div>
    </>
  );
}
