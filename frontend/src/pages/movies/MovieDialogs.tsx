import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, ChevronDown, File, FilePen, Folder, FolderOpen, HardDrive, Loader2, Plus } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { EachTitle, TitleList } from "@/components/library/EachTitle";
import { FreesNote, freesText, useFrees } from "@/components/library/Frees";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { fieldClass, Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { Checkbox, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { useSettingsSection } from "@/pages/settings/SchemaForm";
import { ApiError, api, errorMessage } from "@/lib/api";
import { AVAILABILITY_OPTIONS, NO_PROFILE, availabilityLabel, profileFrom, profileValue, useMovieProfiles, useRootFolders } from "@/lib/movies";
import type { FileSystemListing, MinimumAvailability, Movie, MovieInput, RootFolder, Tag, TitleResource } from "@/lib/types";
import { cn, formatBytes } from "@/lib/utils";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";

/** Field errors from a 422 ({field, message}[]), keyed by field. */
export function fieldErrors(error: unknown): Record<string, string> {
  if (!(error instanceof ApiError) || !Array.isArray(error.detail)) return {};
  const out: Record<string, string> = {};
  for (const item of error.detail as { field?: string; message?: string; msg?: string; loc?: unknown[] }[]) {
    const field = item.field ?? (Array.isArray(item.loc) ? String(item.loc[item.loc.length - 1]) : "form");
    out[field] = item.message ?? item.msg ?? "Invalid value";
  }
  return out;
}

export function FieldRow({ id, label, hint, error, children }: { id?: string; label: string; hint?: string; error?: string; children: React.ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
      {error ? <p className="text-xs text-destructive">{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

// -- root folder of a title ----------------------------------------------------------------------

const trimSlashes = (path: string) => path.trim().replace(/[\\/]+$/, "");

/** The root folder holding a path (the longest match, like GetBestRootFolderPath). */
export function rootFolderOf(path: string, roots: RootFolder[]): string | undefined {
  const p = path.trim().toLowerCase();
  return roots
    .map((r) => r.path)
    .filter((root) => {
      const r = trimSlashes(root).toLowerCase();
      return p.startsWith(`${r}/`) || p.startsWith(`${r}\\`);
    })
    .sort((a, b) => b.length - a.length)[0];
}

/** The title's folder name moved under another root folder, with that root's separator. */
function pathInRoot(root: string, path: string): string {
  const folder = trimSlashes(path).split(/[\\/]/).pop() ?? "";
  const separator = root.includes("\\") && !root.includes("/") ? "\\" : "/";
  return `${trimSlashes(root)}${separator}${folder}`;
}

/** Root folder picker for the Edit dialogs: choosing one keeps the title's folder name under the new root. */
export function RootFolderSelect({ id, roots, path, onChange }: { id: string; roots: RootFolder[]; path: string; onChange: (path: string) => void }) {
  return (
    <Select
      id={id}
      value={rootFolderOf(path, roots) ?? ""}
      onValueChange={(root) => onChange(pathInRoot(root, path))}
      options={roots.map((r) => ({ value: r.path, label: `${r.path}${r.free_space != null ? ` · ${formatBytes(r.free_space)} free` : ""}` }))}
      placeholder="Not in a root folder"
    />
  );
}

/** "Move the files" under a changed path, as in Radarr's edit and move dialogs. */
/** When folder moves run: now, or at the late-night slot (Settings > Media Management), when nobody's watching. */
export type MoveWhen = "now" | "late";

/** The late-night slot as this browser writes times ("3:00 AM"). */
export function useLateSlot(): string {
  const { data } = useSettingsSection("media_management");
  const [hours, minutes] = String(data?.values.late_moves_at ?? "03:00").split(":").map(Number);
  return new Date(2000, 0, 1, hours, minutes).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" });
}

export function MoveFilesOption({
  checked,
  onCheckedChange,
  when,
  onWhenChange,
}: {
  checked: boolean;
  onCheckedChange: (checked: boolean) => void;
  when?: MoveWhen;
  onWhenChange?: (when: MoveWhen) => void;
}) {
  const slot = useLateSlot();
  return (
    <div className="mt-2 flex flex-col gap-2">
      <label className="flex items-start gap-2.5 text-sm">
        <Checkbox className="mt-0.5" checked={checked} onCheckedChange={(on) => onCheckedChange(on === true)} />
        <span>Move the files to the new folder</span>
      </label>
      {checked && when && onWhenChange && (
        <Tabs value={when} onValueChange={(v) => onWhenChange(v as MoveWhen)} className="ml-6.5">
          <TabsList aria-label="When to move them">
            <TabsTrigger value="now">Now</TabsTrigger>
            <TabsTrigger value="late">At {slot}</TabsTrigger>
          </TabsList>
        </Tabs>
      )}
    </div>
  );
}

// -- tags ----------------------------------------------------------------------------------------

export function useTags() {
  return useQuery({ queryKey: ["tags"], queryFn: () => api<Tag[]>("/tags"), staleTime: 60_000 });
}

export function TagPicker({ value, onChange }: { value: number[]; onChange: (v: number[]) => void }) {
  const { data: tags = [] } = useTags();
  const selected = tags.filter((t) => value.includes(t.id));
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button type="button" className={cn("flex h-9 w-fit max-w-full min-w-0 items-center gap-1.5 pr-2 pl-3 text-left", fieldClass, !selected.length && "text-muted-foreground")}>
          <span className="min-w-0 truncate">{selected.length ? selected.map((t) => t.label).join(", ") : "No tags"}</span>
          <ChevronDown className="size-4 shrink-0 opacity-60" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-64 p-1.5">
        {tags.length === 0 ? (
          <p className="px-2 py-3 text-sm text-muted-foreground">
            No tags yet. Create them in{" "}
            <Link to="/settings/general" className="font-medium text-foreground underline">
              Settings › General
            </Link>
            .
          </p>
        ) : (
          tags.map((t) => (
            <label key={t.id} className="flex cursor-pointer items-center gap-2.5 rounded-md px-2 py-1.5 text-sm hover:bg-accent">
              <Checkbox checked={value.includes(t.id)} onCheckedChange={(on) => onChange(on ? [...value, t.id] : value.filter((v) => v !== t.id))} />
              {t.label}
            </label>
          ))
        )}
      </PopoverContent>
    </Popover>
  );
}

// -- add -----------------------------------------------------------------------------------------

const DEFAULTS_KEY = "mastarr.addMovieDefaults";

interface AddDefaults {
  root_folder_path?: string;
  quality_profile_id?: number | null; // null: none (Library Import only)
  monitored: boolean;
  minimum_availability: MinimumAvailability;
  search_for_movie: boolean;
}

function loadDefaults(): AddDefaults {
  try {
    const raw = localStorage.getItem(DEFAULTS_KEY);
    if (raw) return { monitored: true, minimum_availability: "released", search_for_movie: true, ...JSON.parse(raw) };
  } catch {
    /* private mode */
  }
  return { monitored: true, minimum_availability: "released", search_for_movie: true };
}

function saveDefaults(d: AddDefaults) {
  try {
    localStorage.setItem(DEFAULTS_KEY, JSON.stringify({ ...d, quality_profile_id: d.quality_profile_id ?? undefined }));
  } catch {
    /* private mode */
  }
}

/** The movie options shared by Add New and Library Import: root folder, profile, monitoring, availability, tags. */
export function MovieOptionsFields({
  value,
  onChange,
  errors = {},
  showRootFolder = true,
  showMonitored = true,
  allowNoProfile = false,
  idPrefix = "add",
}: {
  value: AddDefaults & { tags: number[] };
  onChange: (v: AddDefaults & { tags: number[] }) => void;
  errors?: Record<string, string>;
  showRootFolder?: boolean;
  /** Off for a monitored collection, which adds its movies monitored. */
  showMonitored?: boolean;
  /** Library Import: the profile can be left unset (managed by hand). */
  allowNoProfile?: boolean;
  /** Several forms in one dialog (a title each) need their own field ids. */
  idPrefix?: string;
}) {
  const { data: roots, isLoading: rootsLoading } = useRootFolders();
  const { data: profiles = [] } = useMovieProfiles();
  const set = (patch: Partial<AddDefaults & { tags: number[] }>) => onChange({ ...value, ...patch });
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      {showRootFolder && (
        <div className="sm:col-span-2">
          <FieldRow id={`${idPrefix}-root`} label="Root folder" error={errors.root_folder_path ?? errors.path}>
            {rootsLoading ? (
              <Skeleton className="h-9 w-full" />
            ) : !roots?.length ? (
              <p className="rounded-lg border border-dashed px-3 py-2 text-sm text-muted-foreground">
                No root folders yet.{" "}
                <Link to="/settings/media-management" className="font-medium text-foreground underline">
                  Add one in Media Management
                </Link>
                .
              </p>
            ) : (
              <Select
                id={`${idPrefix}-root`}
                value={value.root_folder_path ?? ""}
                onValueChange={(v) => set({ root_folder_path: v })}
                options={roots.map((r) => ({ value: r.path, label: `${r.path}${r.free_space != null ? ` · ${formatBytes(r.free_space)} free` : ""}` }))}
                placeholder="Choose a root folder"
              />
            )}
          </FieldRow>
        </div>
      )}
      <FieldRow
        id={`${idPrefix}-profile`}
        label="Quality profile"
        error={errors.quality_profile_id}
      >
        <Select
          id={`${idPrefix}-profile`}
          value={profileValue(value.quality_profile_id)}
          onValueChange={(v) => set({ quality_profile_id: profileFrom(v) })}
          options={[...(allowNoProfile ? [NO_PROFILE] : []), ...profiles.map((p) => ({ value: String(p.id), label: p.name }))]}
          placeholder="Choose a profile"
        />
      </FieldRow>
      <FieldRow id={`${idPrefix}-availability`} label="Search from">
        <Select
          id={`${idPrefix}-availability`}
          value={value.minimum_availability}
          onValueChange={(v) => set({ minimum_availability: v as MinimumAvailability })}
          options={AVAILABILITY_OPTIONS}
        />
      </FieldRow>
      <FieldRow label="Tags">
        <TagPicker value={value.tags} onChange={(tags) => set({ tags })} />
      </FieldRow>
      {showMonitored && (
        <label className="flex items-center gap-3 self-end pb-2 text-sm">
          <Switch checked={value.monitored} onCheckedChange={(monitored) => set({ monitored })} />
          Monitored
        </label>
      )}
    </div>
  );
}

export function useMovieDefaults() {
  const { data: roots } = useRootFolders();
  const { data: profiles } = useMovieProfiles();
  const [options, setOptions] = useState<AddDefaults & { tags: number[] }>(() => ({ ...loadDefaults(), tags: [] }));
  useEffect(() => {
    setOptions((o) => ({
      ...o,
      root_folder_path: o.root_folder_path && roots?.some((r) => r.path === o.root_folder_path) ? o.root_folder_path : roots?.[0]?.path,
      quality_profile_id:
        o.quality_profile_id === null
          ? null
          : o.quality_profile_id && profiles?.some((p) => p.id === o.quality_profile_id)
            ? o.quality_profile_id
            : (profiles?.find((p) => p.name === "Any") ?? profiles?.[0])?.id,
    }));
  }, [roots, profiles]);
  return [options, setOptions, saveDefaults] as const;
}

type MovieOptions = AddDefaults & { tags: number[] };

/** Add one movie, or several at once (Add New's selection): the same settings for all, or each its own. */
export function AddMovieDialog({
  title = null,
  titles,
  onOpenChange,
  onAdded,
}: {
  title?: TitleResource | null;
  titles?: TitleResource[];
  onOpenChange: (open: boolean) => void;
  /** The tmdb ids that made it into the library. */
  onAdded?: (tmdbIds: number[]) => void;
}) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const list = titles?.length ? titles : title ? [title] : [];
  const many = list.length > 1;
  const [options, setOptions, remember] = useMovieDefaults();
  const [same, setSame] = useState(true);
  const [each, setEach] = useState<Record<number, MovieOptions>>({});
  const { data: profiles = [] } = useMovieProfiles();
  const optionsFor = (t: TitleResource) => (same ? options : (each[t.tmdb_id] ?? options));
  const add = useMutation({
    mutationFn: async () => {
      const added: Movie[] = [];
      const failed: string[] = [];
      for (const t of list) {
        const o = optionsFor(t);
        const body: MovieInput = {
          tmdb_id: t.tmdb_id,
          quality_profile_id: o.quality_profile_id as number,
          root_folder_path: o.root_folder_path,
          monitored: o.monitored,
          minimum_availability: o.minimum_availability,
          tags: o.tags,
          search_for_movie: options.search_for_movie,
        };
        try {
          added.push(await api<Movie>("/movie", { body }));
        } catch (e) {
          if (!many) throw e;
          failed.push(`${t.title}: ${errorMessage(e)}`);
        }
      }
      return { added, failed };
    },
    onSuccess: ({ added, failed }) => {
      const { tags: _tags, ...rest } = options;
      remember(rest);
      qc.invalidateQueries({ queryKey: ["movies"] });
      onAdded?.(added.map((m) => m.tmdb_id));
      onOpenChange(false);
      if (!many && added[0]) {
        const movie = added[0];
        toast.success(`${movie.title} added`, {
          description: options.search_for_movie ? "Searching for it now." : undefined,
          action: { label: "Open", onClick: () => navigate(`/movies/${movie.id}`) },
        });
      } else if (added.length) {
        toast.success(`${added.length} movies added`, { description: options.search_for_movie ? "Searching for them now." : undefined });
      }
      if (failed.length) toast.error(`${failed.length} couldn't be added`, { description: failed.join("\n") });
    },
  });
  const key = list.map((t) => t.tmdb_id).join(",");
  useEffect(() => {
    if (!key) return;
    add.reset();
    setSame(true);
    setEach({});
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key]);
  const errors = fieldErrors(add.error);
  const ready = list.length > 0 && list.every((t) => optionsFor(t).quality_profile_id && optionsFor(t).root_folder_path);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (ready) add.mutate();
  };
  const summary = (t: TitleResource) => {
    const o = optionsFor(t);
    return [o.root_folder_path, profiles.find((p) => p.id === o.quality_profile_id)?.name, availabilityLabel(o.minimum_availability), o.monitored ? null : "Unmonitored"].filter(Boolean).join(" · ");
  };
  return (
    <Dialog open={list.length > 0} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-xl">
        <form onSubmit={submit} className="flex flex-col gap-5">
          <DialogHeader>
            <DialogTitle>
              {many ? (
                `Add ${list.length} Movies`
              ) : (
                <>
                  Add {list[0]?.title} {list[0]?.year ? <span className="font-normal text-muted-foreground">({list[0].year})</span> : null}
                </>
              )}
            </DialogTitle>
          </DialogHeader>
          {many && (
            <label className="flex items-center gap-3 text-sm">
              <Switch checked={same} onCheckedChange={setSame} />
              Same settings for all
            </label>
          )}
          {same ? (
            <>
              {many && <TitleList titles={list} />}
              <MovieOptionsFields value={options} onChange={setOptions} errors={errors} />
            </>
          ) : (
            <EachTitle titles={list} summary={summary}>
              {(t) => <MovieOptionsFields idPrefix={`add-${t.tmdb_id}`} value={optionsFor(t)} onChange={(v) => setEach((prev) => ({ ...prev, [t.tmdb_id]: v }))} />}
            </EachTitle>
          )}
          {(errors.tmdb_id || errors.form || (add.error && Object.keys(errors).length === 0)) && (
            <p className="text-sm text-destructive">{errors.tmdb_id ?? errors.form ?? errorMessage(add.error)}</p>
          )}
          <DialogFooter className="items-center">
            <label className="mr-auto flex items-center gap-2 text-sm">
              <Checkbox checked={options.search_for_movie} onCheckedChange={(on) => setOptions({ ...options, search_for_movie: on === true })} />
              {many ? "Start search for missing movies" : "Start search for missing movie"}
            </label>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={add.isPending || !ready}>
              {add.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              {many ? `Add ${list.length} movies` : "Add movie"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// -- edit / delete --------------------------------------------------------------------------------

/** `onRename` adds a Rename files button (the page passes it when the movie has a file). */
export function EditMovieDialog({
  movie,
  open,
  onOpenChange,
  onRename,
}: {
  movie: Movie;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRename?: () => void;
}) {
  const qc = useQueryClient();
  const { data: profiles = [] } = useMovieProfiles();
  const { data: roots = [] } = useRootFolders();
  const [form, setForm] = useState<{ monitored: boolean; minimum_availability: MinimumAvailability; quality_profile_id: number | null; path: string; tags: number[] }>({
    monitored: movie.monitored,
    minimum_availability: movie.minimum_availability,
    quality_profile_id: movie.quality_profile_id,
    path: movie.path,
    tags: movie.tags,
  });
  const [moveFiles, setMoveFiles] = useState(true);
  const [when, setWhen] = useState<MoveWhen>("now");
  const slot = useLateSlot();
  useEffect(() => {
    if (open) setForm({ monitored: movie.monitored, minimum_availability: movie.minimum_availability, quality_profile_id: movie.quality_profile_id, path: movie.path, tags: movie.tags });
  }, [open, movie]);
  const pathChanged = form.path.trim() !== movie.path;
  const moving = pathChanged && moveFiles;
  const save = useMutation({
    mutationFn: () =>
      api<Movie>(`/movie/${movie.id}?move_files=${moving}&move_at=${when}`, { method: "PUT", body: { ...form, path: form.path.trim(), root_folder_path: rootFolderOf(form.path, roots) ?? null } }),
    onSuccess: (updated) => {
      qc.setQueryData(["movies", movie.id], updated);
      qc.invalidateQueries({ queryKey: ["movies"] });
      qc.invalidateQueries({ queryKey: ["wanted"] });
      qc.invalidateQueries({ queryKey: ["rootfolders"] });
      onOpenChange(false);
      toast.success(`${updated.title} saved`, moving ? { description: when === "late" ? `Its files move at ${slot}.` : "Moving its files in the background." } : undefined);
    },
  });
  const errors = fieldErrors(save.error);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl">
        <form
          onSubmit={(e) => {
            e.preventDefault();
            save.mutate();
          }}
          className="flex flex-col gap-5"
        >
          <DialogHeader>
            <DialogTitle>Edit {movie.title}</DialogTitle>
          </DialogHeader>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FieldRow id="edit-profile" label="Quality profile" error={errors.quality_profile_id}>
              <Select
                id="edit-profile"
                value={profileValue(form.quality_profile_id)}
                onValueChange={(v) => setForm({ ...form, quality_profile_id: profileFrom(v) })}
                options={[NO_PROFILE, ...profiles.map((p) => ({ value: String(p.id), label: p.name }))]}
              />
            </FieldRow>
            <FieldRow id="edit-availability" label="Search from">
              <Select
                id="edit-availability"
                value={form.minimum_availability}
                onValueChange={(v) => setForm({ ...form, minimum_availability: v as MinimumAvailability })}
                options={AVAILABILITY_OPTIONS}
              />
            </FieldRow>
            <div className="flex flex-col gap-4 sm:col-span-2">
              {roots.length > 0 && (
                <FieldRow id="edit-root" label="Root folder" error={errors.root_folder_path}>
                  <RootFolderSelect id="edit-root" roots={roots} path={form.path} onChange={(path) => setForm({ ...form, path })} />
                </FieldRow>
              )}
              <div>
                <FieldRow id="edit-path" label="Path" error={errors.path}>
                  <Input id="edit-path" value={form.path} onChange={(e) => setForm({ ...form, path: e.target.value })} className="tabular-nums text-[13px]" />
                </FieldRow>
                {pathChanged && <MoveFilesOption checked={moveFiles} onCheckedChange={setMoveFiles} when={when} onWhenChange={setWhen} />}
              </div>
            </div>
            <FieldRow label="Tags">
              <TagPicker value={form.tags} onChange={(tags) => setForm({ ...form, tags })} />
            </FieldRow>
            <label className="flex items-center gap-3 self-end pb-2 text-sm">
              <Switch checked={form.monitored} onCheckedChange={(monitored) => setForm({ ...form, monitored })} />
              Monitored
            </label>
          </div>
          {save.error && Object.keys(errors).length === 0 && <p className="text-sm text-destructive">{errorMessage(save.error)}</p>}
          <DialogFooter>
            {onRename && (
              <RenameFilesButton
                onClick={() => {
                  onOpenChange(false);
                  onRename();
                }}
              />
            )}
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={save.isPending}>
              {save.isPending && <Loader2 className="animate-spin" />}
              Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** The Edit dialogs' way to the rename preview, at the footer's left. */
export function RenameFilesButton({ onClick }: { onClick: () => void }) {
  return (
    <Button type="button" variant="outline" className="sm:mr-auto" onClick={onClick}>
      <FilePen /> Rename files
    </Button>
  );
}

export function DeleteMovieDialog({ movie, open, onOpenChange, onDeleted }: { movie: Movie; open: boolean; onOpenChange: (open: boolean) => void; onDeleted?: () => void }) {
  const qc = useQueryClient();
  const [deleteFiles, setDeleteFiles] = useState(false);
  const recycleDays = useRecycleDays();
  const frees = useFrees({ media_type: "movie", ids: [movie.id] }, open);
  const remove = useMutation({
    mutationFn: () => api(`/movie/${movie.id}?delete_files=${deleteFiles}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["movies", movie.id] });
      qc.invalidateQueries({ queryKey: ["movies"] });
      qc.invalidateQueries({ queryKey: ["wanted"] });
      onOpenChange(false);
      toast.success(`${movie.title} deleted`, { description: deleteFiles && frees.data?.frees ? freesText(frees.data) : undefined });
      onDeleted?.();
    },
    onError: (e) => toast.error("Couldn't delete the movie", { description: errorMessage(e) }),
  });
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Delete ${movie.title}?`}
      description="The movie is removed from the library. Its history is kept."
      confirmLabel={deleteFiles ? "Delete movie and files" : "Delete movie"}
      pending={remove.isPending}
      onConfirm={() => remove.mutate()}
    >
      <label className="flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-sm">
        <Checkbox className="mt-0.5" checked={deleteFiles} onCheckedChange={(on) => setDeleteFiles(on === true)} />
        <span>
          Delete the movie folder and its files
          <span className="block tabular-nums text-xs break-all text-muted-foreground">{movie.path}</span>
          {deleteFiles && <span className="mt-1 block text-xs text-muted-foreground">{recycleNote(recycleDays, "It")}</span>}
        </span>
      </label>
      {deleteFiles && <FreesNote frees={frees} />}
    </ConfirmDialog>
  );
}

// -- folder browser -------------------------------------------------------------------------------

/** Radarr's FileBrowserModal: walk the server's folders (GET /filesystem) and pick one. */
export function FolderBrowserDialog({
  open,
  onOpenChange,
  initialPath = "",
  title = "Choose a folder",
  onSelect,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  initialPath?: string;
  title?: string;
  onSelect: (path: string) => void;
}) {
  const [path, setPath] = useState(initialPath);
  const [typed, setTyped] = useState(initialPath);
  useEffect(() => {
    if (open) {
      setPath(initialPath);
      setTyped(initialPath);
    }
  }, [open, initialPath]);
  const { data, isFetching, error } = useQuery({
    queryKey: ["filesystem", path],
    queryFn: () => api<FileSystemListing>(`/filesystem?path=${encodeURIComponent(path)}`),
    enabled: open,
    placeholderData: (prev) => prev,
  });
  const go = (next: string) => {
    setPath(next);
    setTyped(next);
  };
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            setPath(typed.trim());
          }}
          className="flex gap-2"
        >
          <Input value={typed} onChange={(e) => setTyped(e.target.value)} placeholder="/data/media/movies" className="tabular-nums text-[13px]" aria-label="Folder path" />
          <Button type="submit" variant="outline">
            Go
          </Button>
        </form>
        <div className="h-80 overflow-y-auto rounded-lg border">
          {error ? (
            <p className="p-4 text-sm text-destructive">{errorMessage(error)}</p>
          ) : !data ? (
            <div className="flex flex-col gap-2 p-3">
              {[0, 1, 2, 3].map((i) => (
                <Skeleton key={i} className="h-7 w-full" />
              ))}
            </div>
          ) : (
            <ul className={cn("py-1 text-sm", isFetching && "opacity-60")}>
              {data.parent !== null && path && (
                <li>
                  <button type="button" onClick={() => go(data.parent ?? "")} className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left hover:bg-accent">
                    <ArrowUp className="size-4 text-muted-foreground" /> ..
                  </button>
                </li>
              )}
              {data.directories.map((d) => (
                <li key={d.path}>
                  <button type="button" onClick={() => go(d.path)} className="flex w-full items-center gap-2.5 px-3 py-1.5 text-left hover:bg-accent">
                    {path ? <Folder className="size-4 text-primary" /> : <HardDrive className="size-4 text-muted-foreground" />}
                    <span className="truncate">{d.name}</span>
                  </button>
                </li>
              ))}
              {data.files.map((f) => (
                <li key={f.path} className="flex items-center gap-2.5 px-3 py-1.5 text-muted-foreground">
                  <File className="size-4" />
                  <span className="truncate">{f.name}</span>
                  <span className="ml-auto text-xs tabular-nums">{formatBytes(f.size)}</span>
                </li>
              ))}
              {data.directories.length === 0 && data.files.length === 0 && <li className="px-3 py-6 text-center text-muted-foreground">This folder is empty.</li>}
            </ul>
          )}
        </div>
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button
            type="button"
            disabled={!path}
            onClick={() => {
              onSelect(path);
              onOpenChange(false);
            }}
          >
            <FolderOpen /> Use this folder
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
