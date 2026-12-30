import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FolderPen, Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { toast } from "sonner";
import { FreesNote, freesText, useFrees } from "@/components/library/Frees";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Checkbox, Skeleton } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { AVAILABILITY_OPTIONS, NO_PROFILE, useMovieProfiles, useRootFolders } from "@/lib/movies";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import { SERIES_TYPES, useTvProfiles, useTvRootFolders } from "@/lib/tv";
import type { MediaType } from "@/lib/types";
import { capitalized, cn, formatBytes } from "@/lib/utils";
import { FieldRow, MoveFilesOption, type MoveWhen, TagPicker, fieldErrors, useLateSlot } from "@/pages/movies/MovieDialogs";

/** The select mode's dialogs (Radarr's and Sonarr's select mode): one change for every selected title, through
 * PUT/DELETE /movie/editor and /series/editor. "No change" leaves a field as each title has it. */

const EDITOR: Record<MediaType, { path: string; ids: string; one: string; many: string }> = {
  movie: { path: "/movie/editor", ids: "movie_ids", one: "movie", many: "movies" },
  tv: { path: "/series/editor", ids: "series_ids", one: "series", many: "series" },
};

export function titles(kind: MediaType, count: number): string {
  return `${count.toLocaleString()} ${count === 1 ? EDITOR[kind].one : EDITOR[kind].many}`;
}

const NO_CHANGE = { value: "", label: "No change" };
const YES_NO = (yes: string, no: string) => [NO_CHANGE, { value: "true", label: yes }, { value: "false", label: no }];
const bool = (v: string) => (v === "" ? undefined : v === "true");

function useSaved(kind: MediaType) {
  const qc = useQueryClient();
  return () => {
    for (const key of [kind === "movie" ? "movies" : "series", "wanted", "rootfolders", "calendar"]) qc.invalidateQueries({ queryKey: [key] });
  };
}

function useEditor(kind: MediaType, ids: number[], onDone: () => void) {
  const saved = useSaved(kind);
  const slot = useLateSlot();
  return useMutation({
    mutationFn: (changes: Record<string, unknown>) =>
      api<{ updated: number; moving: number; scheduled?: number }>(EDITOR[kind].path, { method: "PUT", body: { [EDITOR[kind].ids]: ids, ...changes } }),
    onSuccess: (result) => {
      saved();
      const description = result.scheduled
        ? `${capitalized(titles(kind, result.scheduled))} move at ${slot}.`
        : result.moving
          ? `Moving ${titles(kind, result.moving)} in the background.`
          : undefined;
      toast.success(`${titles(kind, result.updated)} saved`, description ? { description } : undefined);
      onDone();
    },
  });
}

function EditorDialog({
  open,
  onOpenChange,
  title,
  description,
  pending,
  error,
  onSave,
  children,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description?: string;
  pending: boolean;
  error: unknown;
  onSave: () => void;
  children: React.ReactNode;
}) {
  const errors = fieldErrors(error);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-xl" {...(description ? {} : { "aria-describedby": undefined })}>
        <form
          className="flex flex-col gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            onSave();
          }}
        >
          <DialogHeader>
            <DialogTitle>{title}</DialogTitle>
            {description && <DialogDescription>{description}</DialogDescription>}
          </DialogHeader>
          {children}
          {error ? <p className="text-sm text-destructive">{Object.values(errors)[0] ?? errorMessage(error)}</p> : null}
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={pending}>
              {pending && <Loader2 className="animate-spin" />} Save
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** A new root folder for every selected title: each keeps its folder name unless the files move. */
function RootFolderField({
  roots,
  value,
  onChange,
  move,
  onMove,
  when,
  onWhen,
}: {
  roots: { path: string; free_space: number | null }[];
  value: string;
  onChange: (v: string) => void;
  move: boolean;
  onMove: (on: boolean) => void;
  when: MoveWhen;
  onWhen: (when: MoveWhen) => void;
}) {
  return (
    <div className="sm:col-span-2">
      <FieldRow id="bulk-root" label="Root folder">
        <Select
          id="bulk-root"
          value={value}
          onValueChange={onChange}
          options={[NO_CHANGE, ...roots.map((r) => ({ value: r.path, label: `${r.path}${r.free_space != null ? ` · ${formatBytes(r.free_space)} free` : ""}` }))]}
        />
      </FieldRow>
      {value && <MoveFilesOption checked={move} onCheckedChange={onMove} when={when} onWhenChange={onWhen} />}
    </div>
  );
}

export function BulkEditMoviesDialog({ ids, open, onOpenChange }: { ids: number[]; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { data: profiles = [] } = useMovieProfiles();
  const { data: roots = [] } = useRootFolders();
  const empty = { monitored: "", quality_profile_id: "", minimum_availability: "", root_folder_path: "" };
  const [form, setForm] = useState(empty);
  const [move, setMove] = useState(true);
  const [when, setWhen] = useState<MoveWhen>("now");
  const save = useEditor("movie", ids, () => onOpenChange(false));
  useEffect(() => {
    if (open) {
      setForm(empty);
      setMove(true);
      setWhen("now");
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const changes = {
    monitored: bool(form.monitored),
    quality_profile_id: form.quality_profile_id && form.quality_profile_id !== NO_PROFILE.value ? Number(form.quality_profile_id) : undefined,
    no_quality_profile: form.quality_profile_id === NO_PROFILE.value || undefined,
    minimum_availability: form.minimum_availability || undefined,
    root_folder_path: form.root_folder_path || undefined,
    move_files: Boolean(form.root_folder_path) && move,
    move_at: when,
  };
  return (
    <EditorDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Edit ${capitalized(titles("movie", ids.length))}`}
      pending={save.isPending}
      error={save.error}
      onSave={() => save.mutate(changes)}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FieldRow id="bulk-monitored" label="Monitored">
          <Select id="bulk-monitored" value={form.monitored} onValueChange={(v) => setForm({ ...form, monitored: v })} options={YES_NO("Monitored", "Unmonitored")} />
        </FieldRow>
        <FieldRow id="bulk-profile" label="Quality profile">
          <Select id="bulk-profile" value={form.quality_profile_id} onValueChange={(v) => setForm({ ...form, quality_profile_id: v })} options={[NO_CHANGE, NO_PROFILE, ...profiles.map((p) => ({ value: String(p.id), label: p.name }))]} />
        </FieldRow>
        <FieldRow id="bulk-availability" label="Search from">
          <Select id="bulk-availability" value={form.minimum_availability} onValueChange={(v) => setForm({ ...form, minimum_availability: v })} options={[NO_CHANGE, ...AVAILABILITY_OPTIONS]} />
        </FieldRow>
        <RootFolderField roots={roots} value={form.root_folder_path} onChange={(v) => setForm({ ...form, root_folder_path: v })} move={move} onMove={setMove} when={when} onWhen={setWhen} />
      </div>
    </EditorDialog>
  );
}

export function BulkEditSeriesDialog({ ids, open, onOpenChange }: { ids: number[]; open: boolean; onOpenChange: (open: boolean) => void }) {
  const { data: profiles = [] } = useTvProfiles();
  const { data: roots = [] } = useTvRootFolders();
  const empty = { monitored: "", monitor_new_items: "", quality_profile_id: "", series_type: "", season_folder: "", root_folder_path: "" };
  const [form, setForm] = useState(empty);
  const [move, setMove] = useState(true);
  const [when, setWhen] = useState<MoveWhen>("now");
  const save = useEditor("tv", ids, () => onOpenChange(false));
  useEffect(() => {
    if (open) {
      setForm(empty);
      setMove(true);
      setWhen("now");
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  const changes = {
    monitored: bool(form.monitored),
    monitor_new_items: form.monitor_new_items || undefined,
    quality_profile_id: form.quality_profile_id && form.quality_profile_id !== NO_PROFILE.value ? Number(form.quality_profile_id) : undefined,
    no_quality_profile: form.quality_profile_id === NO_PROFILE.value || undefined,
    series_type: form.series_type || undefined,
    season_folder: bool(form.season_folder),
    root_folder_path: form.root_folder_path || undefined,
    move_files: Boolean(form.root_folder_path) && move,
    move_at: when,
  };
  return (
    <EditorDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Edit ${capitalized(titles("tv", ids.length))}`}
      pending={save.isPending}
      error={save.error}
      onSave={() => save.mutate(changes)}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FieldRow id="bulk-monitored" label="Monitored">
          <Select id="bulk-monitored" value={form.monitored} onValueChange={(v) => setForm({ ...form, monitored: v })} options={YES_NO("Monitored", "Unmonitored")} />
        </FieldRow>
        <FieldRow id="bulk-new-seasons" label="Monitor new seasons">
          <Select
            id="bulk-new-seasons"
            value={form.monitor_new_items}
            onValueChange={(v) => setForm({ ...form, monitor_new_items: v })}
            options={[NO_CHANGE, { value: "all", label: "All new seasons" }, { value: "none", label: "None" }]}
          />
        </FieldRow>
        <FieldRow id="bulk-profile" label="Quality profile">
          <Select id="bulk-profile" value={form.quality_profile_id} onValueChange={(v) => setForm({ ...form, quality_profile_id: v })} options={[NO_CHANGE, NO_PROFILE, ...profiles.map((p) => ({ value: String(p.id), label: p.name }))]} />
        </FieldRow>
        <FieldRow id="bulk-type" label="Series type">
          <Select id="bulk-type" value={form.series_type} onValueChange={(v) => setForm({ ...form, series_type: v })} options={[NO_CHANGE, ...SERIES_TYPES]} />
        </FieldRow>
        <FieldRow id="bulk-season-folder" label="Season folders">
          <Select id="bulk-season-folder" value={form.season_folder} onValueChange={(v) => setForm({ ...form, season_folder: v })} options={YES_NO("Season folders", "No season folders")} />
        </FieldRow>
        <RootFolderField roots={roots} value={form.root_folder_path} onChange={(v) => setForm({ ...form, root_folder_path: v })} move={move} onMove={setMove} when={when} onWhen={setWhen} />
      </div>
    </EditorDialog>
  );
}

const APPLY_TAGS = [
  { value: "add", label: "Add these tags" },
  { value: "remove", label: "Remove these tags" },
  { value: "replace", label: "Replace all tags with these" },
];

export function BulkTagsDialog({ kind, ids, open, onOpenChange }: { kind: MediaType; ids: number[]; open: boolean; onOpenChange: (open: boolean) => void }) {
  const [tags, setTags] = useState<number[]>([]);
  const [how, setHow] = useState("add");
  const save = useEditor(kind, ids, () => onOpenChange(false));
  useEffect(() => {
    if (open) {
      setTags([]);
      setHow("add");
      save.reset();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return (
    <EditorDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Tags for ${capitalized(titles(kind, ids.length))}`}
      description={how === "replace" && tags.length === 0 ? "Replacing with no tags clears every selected title's tags." : undefined}
      pending={save.isPending}
      error={save.error}
      onSave={() => save.mutate({ tags, apply_tags: how })}
    >
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
        <FieldRow label="Tags">
          <TagPicker value={tags} onChange={setTags} />
        </FieldRow>
        <FieldRow id="bulk-apply" label="Apply">
          <Select id="bulk-apply" value={how} onValueChange={setHow} options={APPLY_TAGS} />
        </FieldRow>
      </div>
    </EditorDialog>
  );
}

export function BulkDeleteDialog({ kind, ids, names, open, onOpenChange, onDeleted }: { kind: MediaType; ids: number[]; names: string[]; open: boolean; onOpenChange: (open: boolean) => void; onDeleted: () => void }) {
  const saved = useSaved(kind);
  const recycleDays = useRecycleDays();
  const [deleteFiles, setDeleteFiles] = useState(false);
  const frees = useFrees({ media_type: kind, ids }, open);
  useEffect(() => {
    if (open) setDeleteFiles(false);
  }, [open]);
  const remove = useMutation({
    mutationFn: () => api<{ deleted: number }>(EDITOR[kind].path, { method: "DELETE", body: { [EDITOR[kind].ids]: ids, delete_files: deleteFiles } }),
    onSuccess: (result) => {
      saved();
      onOpenChange(false);
      toast.success(`${titles(kind, result.deleted)} deleted`, { description: deleteFiles && frees.data?.frees ? freesText(frees.data) : undefined });
      onDeleted();
    },
    onError: (e) => toast.error("Couldn't delete them", { description: errorMessage(e) }),
  });
  const shown = names.slice(0, 3).join(", ") + (names.length > 3 ? ` and ${(names.length - 3).toLocaleString()} more` : "");
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Delete ${capitalized(titles(kind, ids.length))}?`}
      description={
        ids.length === 1
          ? `${shown} is removed from the library. History is kept.`
          : `${shown} are removed from the library. History is kept.`
      }
      confirmLabel={deleteFiles ? "Delete them and their files" : `Delete ${titles(kind, ids.length)}`}
      pending={remove.isPending}
      onConfirm={() => remove.mutate()}
    >
      <label className="flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-sm">
        <Checkbox className="mt-0.5" checked={deleteFiles} onCheckedChange={(on) => setDeleteFiles(on === true)} />
        <span>
          Delete their folders and files too
          {deleteFiles && <span className="mt-1 block text-xs text-muted-foreground">{recycleNote(recycleDays)}</span>}
        </span>
      </label>
      {deleteFiles && <FreesNote frees={frees} />}
    </ConfirmDialog>
  );
}

/** Downgrade (Mastarr's): the selected titles switch to a smaller quality profile you pick, their files go (to the
 * Recycle Bin) and they're searched for again at that profile. `bytes`: what their files take now. From a title's page:
 * `label` names it, and for a series `seasonNumber` or `episodeIds` downgrade only those (`fileIds`: their files, for
 * what it frees); the whole series takes the profile. */
export function DowngradeDialog({
  kind,
  ids,
  bytes,
  open,
  onOpenChange,
  onDone,
  label,
  seasonNumber,
  episodeIds,
  fileIds,
}: {
  kind: MediaType;
  ids: number[];
  bytes: number;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDone: () => void;
  label?: string;
  seasonNumber?: number;
  episodeIds?: number[];
  fileIds?: number[];
}) {
  const part = seasonNumber !== undefined || Boolean(episodeIds?.length);
  const saved = useSaved(kind);
  const recycleDays = useRecycleDays();
  const { data: movieProfiles = [] } = useMovieProfiles();
  const { data: tvProfiles = [] } = useTvProfiles();
  const profiles = kind === "movie" ? movieProfiles : tvProfiles;
  const frees = useFrees(fileIds?.length ? { media_type: kind, file_ids: fileIds } : { media_type: kind, ids, what: "files" }, open);
  const [profile, setProfile] = useState("");
  useEffect(() => {
    if (open) setProfile("");
  }, [open]);
  const downgrade = useMutation({
    mutationFn: () =>
      api<{ freed: number; searching: number }>("/downgrade", { body: { media_type: kind, ids, profile_id: Number(profile), season_number: seasonNumber, episode_ids: episodeIds ?? [] } }),
    onSuccess: (result) => {
      saved();
      onOpenChange(false);
      const n = result.searching;
      const what = kind === "movie" ? (n === 1 ? "movie" : "movies") : episodeIds?.length ? (n === 1 ? "episode" : "episodes") : n === 1 ? "season" : "seasons";
      toast.success(frees.data ? freesText(frees.data) : `${formatBytes(result.freed)} freed`, { description: `Searching for ${n.toLocaleString()} ${what} again` });
      onDone();
    },
    onError: (e) => toast.error("Couldn't downgrade them", { description: errorMessage(e) }),
  });
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={label ? `Downgrade ${label}?` : `Downgrade ${capitalized(titles(kind, ids.length))}?`}
      description={
        part
          ? `${formatBytes(bytes)} of files go, then they're searched for again at the profile below, which the whole series switches to. ${recycleNote(recycleDays)}`
          : `${formatBytes(bytes)} of files go, then they're searched for again at the profile below. ${recycleNote(recycleDays)}`
      }
      confirmLabel="Downgrade"
      pending={downgrade.isPending || !profile}
      onConfirm={() => profile && downgrade.mutate()}
    >
      <FreesNote frees={frees} />
      <Select aria-label="Quality profile" value={profile} onValueChange={setProfile} placeholder="Choose a quality profile" options={profiles.map((p) => ({ value: String(p.id), label: p.name }))} />
    </ConfirmDialog>
  );
}

interface FolderRename {
  id: number;
  title: string;
  year: number;
  source: string;
  destination: string;
  /** Another folder (or title) has that name already: left alone. */
  clash: boolean;
}

function folderName(path: string): string {
  return path.split(/[\\/]/).filter(Boolean).at(-1) ?? path;
}

/** Rename folders (the select mode's): each picked title's folder renamed where it is to the folder format, now or
 * at the late-night slot (Settings > Media Management). Only a rename: nothing changes root folder. */
export function RenameFoldersDialog({ kind, ids, open, onOpenChange, onDone }: { kind: MediaType; ids: number[]; open: boolean; onOpenChange: (open: boolean) => void; onDone: () => void }) {
  const qc = useQueryClient();
  const slot = useLateSlot();
  const [when, setWhen] = useState<MoveWhen>("late");
  useEffect(() => {
    if (open) setWhen("late");
  }, [open]);
  const { data, isLoading } = useQuery({
    queryKey: ["folders", "rename", kind, ids],
    queryFn: () => api<{ renames: FolderRename[] }>("/folders/rename/preview", { body: { media_type: kind, ids } }),
    enabled: open,
  });
  const renames = data?.renames ?? [];
  const ready = renames.filter((r) => !r.clash);
  const rename = useMutation({
    mutationFn: () => api<{ renaming: number }>("/folders/rename", { body: { media_type: kind, ids, at: when } }),
    onSuccess: (r) => {
      onOpenChange(false);
      onDone();
      void qc.invalidateQueries({ queryKey: ["moves", "scheduled"] });
      for (const key of [kind === "movie" ? "movies" : "series"]) void qc.invalidateQueries({ queryKey: [key] });
      const n = r.renaming === 1 ? "1 folder" : `${r.renaming.toLocaleString()} folders`;
      toast.success(when === "late" ? `${capitalized(n)} renamed at ${slot}` : `Renaming ${n}`);
    },
    onError: (e) => toast.error("Couldn't rename the folders", { description: errorMessage(e) }),
  });
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-2xl">
        <DialogHeader>
          <DialogTitle>Rename Folders</DialogTitle>
          <DialogDescription>
            {isLoading
              ? " "
              : renames.length === 0
                ? "Every folder already matches the folder format."
                : `${ready.length.toLocaleString()} of ${titles(kind, ids.length)} get a new folder name.`}
          </DialogDescription>
        </DialogHeader>
        {isLoading ? (
          <div className="flex flex-col gap-2">
            {[0, 1, 2].map((i) => (
              <Skeleton key={i} className="h-12 w-full" />
            ))}
          </div>
        ) : (
          renames.length > 0 && (
            <ul className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto">
              {renames.map((r) => (
                <li key={r.id} className={cn("rounded-lg border px-3 py-2.5 text-[13px]", r.clash && "opacity-60")}>
                  <div className="break-all text-muted-foreground line-through decoration-destructive/60">{folderName(r.source)}</div>
                  <div className={cn("break-all", r.clash ? "text-warning" : "text-success")}>
                    {folderName(r.destination)}
                    {r.clash && <span className="ml-2 text-xs font-medium">Name taken</span>}
                  </div>
                </li>
              ))}
            </ul>
          )
        )}
        {ready.length > 0 && (
          <Tabs value={when} onValueChange={(v) => setWhen(v as MoveWhen)}>
            <TabsList aria-label="When to rename them">
              <TabsTrigger value="late">At {slot}</TabsTrigger>
              <TabsTrigger value="now">Now</TabsTrigger>
            </TabsList>
          </Tabs>
        )}
        <DialogFooter>
          <Button variant="ghost" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button disabled={ready.length === 0 || rename.isPending} onClick={() => rename.mutate()}>
            {rename.isPending ? <Loader2 className="animate-spin" /> : <FolderPen />}
            {ready.length === 1 ? "Rename 1 folder" : `Rename ${ready.length.toLocaleString()} folders`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
