import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Plus } from "lucide-react";
import { type FormEvent, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";
import { toast } from "sonner";
import { EachTitle, TitleList } from "@/components/library/EachTitle";
import { FreesNote, freesText, useFrees } from "@/components/library/Frees";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Checkbox, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { NO_PROFILE, profileFrom, profileValue } from "@/lib/movies";
import { MONITOR_OPTIONS, SERIES_TYPES, useTvProfiles, useTvRootFolders } from "@/lib/tv";
import type { MonitorOption, Series, SeriesInput, SeriesType, TitleResource } from "@/lib/types";
import { formatBytes } from "@/lib/utils";
import { recycleNote, useRecycleDays } from "@/lib/recyclebin";
import { FieldRow, MoveFilesOption, type MoveWhen, RenameFilesButton, RootFolderSelect, TagPicker, fieldErrors, rootFolderOf, useLateSlot } from "@/pages/movies/MovieDialogs";

const DEFAULTS_KEY = "mastarr.addSeriesDefaults";

export interface SeriesOptions {
  root_folder_path?: string;
  quality_profile_id?: number | null; // null: none (Library Import only)
  monitored: boolean;
  monitor: MonitorOption;
  monitor_new_items: "all" | "none";
  series_type: SeriesType;
  season_folder: boolean;
  search_for_missing_episodes: boolean;
  search_for_cutoff_unmet_episodes: boolean;
  tags: number[];
}

const BASE: SeriesOptions = {
  monitored: true,
  monitor: "all",
  monitor_new_items: "all",
  series_type: "standard",
  season_folder: true,
  search_for_missing_episodes: true,
  search_for_cutoff_unmet_episodes: false,
  tags: [],
};

function loadDefaults(): SeriesOptions {
  try {
    const raw = localStorage.getItem(DEFAULTS_KEY);
    if (raw) return { ...BASE, ...JSON.parse(raw), tags: [] };
  } catch {
    /* private mode */
  }
  return BASE;
}

function saveDefaults({ tags: _tags, ...rest }: SeriesOptions) {
  try {
    localStorage.setItem(DEFAULTS_KEY, JSON.stringify({ ...rest, quality_profile_id: rest.quality_profile_id ?? undefined }));
  } catch {
    /* private mode */
  }
}

/** Remembered add options, with the root folder and profile checked against what exists now. */
export function useSeriesDefaults() {
  const { data: roots } = useTvRootFolders();
  const { data: profiles } = useTvProfiles();
  const [options, setOptions] = useState<SeriesOptions>(loadDefaults);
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

/** Sonarr's AddNewSeriesModal options, shared by Add New and Library Import. */
export function SeriesOptionsFields({
  value,
  onChange,
  errors = {},
  showRootFolder = true,
  allowNoProfile = false,
  idPrefix = "series",
}: {
  value: SeriesOptions;
  onChange: (v: SeriesOptions) => void;
  errors?: Record<string, string>;
  showRootFolder?: boolean;
  /** Library Import: the profile can be left unset (managed by hand). */
  allowNoProfile?: boolean;
  /** Several forms in one dialog (a title each) need their own field ids. */
  idPrefix?: string;
}) {
  const { data: roots, isLoading: rootsLoading } = useTvRootFolders();
  const { data: profiles = [] } = useTvProfiles();
  const set = (patch: Partial<SeriesOptions>) => onChange({ ...value, ...patch });
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
      {showRootFolder && (
        <div className="sm:col-span-2">
          <FieldRow id={`${idPrefix}-root`} label="Root folder" error={errors.root_folder_path ?? errors.path}>
            {rootsLoading ? (
              <Skeleton className="h-9 w-full" />
            ) : !roots?.length ? (
              <p className="rounded-lg border border-dashed px-3 py-2 text-sm text-muted-foreground">
                No TV root folders yet.{" "}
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
      <FieldRow id={`${idPrefix}-monitor`} label="Monitor">
        <Select id={`${idPrefix}-monitor`} value={value.monitor} onValueChange={(v) => set({ monitor: v as MonitorOption })} options={MONITOR_OPTIONS} />
      </FieldRow>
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
      <FieldRow id={`${idPrefix}-type`} label="Series type">
        <Select id={`${idPrefix}-type`} value={value.series_type} onValueChange={(v) => set({ series_type: v as SeriesType })} options={SERIES_TYPES} />
      </FieldRow>
      <FieldRow id={`${idPrefix}-new`} label="Monitor new seasons">
        <Select
          id={`${idPrefix}-new`}
          value={value.monitor_new_items}
          onValueChange={(v) => set({ monitor_new_items: v as "all" | "none" })}
          options={[
            { value: "all", label: "All seasons" },
            { value: "none", label: "None" },
          ]}
        />
      </FieldRow>
      <FieldRow label="Tags">
        <TagPicker value={value.tags} onChange={(tags) => set({ tags })} />
      </FieldRow>
      <label className="flex items-center gap-3 self-end pb-2 text-sm">
        <Switch checked={value.season_folder} onCheckedChange={(season_folder) => set({ season_folder })} />
        Season folders
      </label>
    </div>
  );
}

export function seriesInput(tmdbId: number, o: SeriesOptions, extra: Partial<SeriesInput> = {}): SeriesInput {
  return {
    tmdb_id: tmdbId,
    quality_profile_id: o.quality_profile_id ?? null,
    root_folder_path: o.root_folder_path,
    monitored: o.monitor !== "none",
    monitor: o.monitor,
    monitor_new_items: o.monitor_new_items,
    series_type: o.series_type,
    season_folder: o.season_folder,
    tags: o.tags,
    search_for_missing_episodes: o.search_for_missing_episodes,
    search_for_cutoff_unmet_episodes: o.search_for_cutoff_unmet_episodes,
    ...extra,
  };
}

/** Add one series, or several at once (Add New's selection): the same settings for all, or each its own. */
export function AddSeriesDialog({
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
  const [options, setOptions, remember] = useSeriesDefaults();
  const [same, setSame] = useState(true);
  const [each, setEach] = useState<Record<number, SeriesOptions>>({});
  const { data: profiles = [] } = useTvProfiles();
  const optionsFor = (t: TitleResource) => (same ? options : (each[t.tmdb_id] ?? options));
  const add = useMutation({
    mutationFn: async () => {
      const added: Series[] = [];
      const failed: string[] = [];
      for (const t of list) {
        const body = seriesInput(t.tmdb_id, optionsFor(t), {
          search_for_missing_episodes: options.search_for_missing_episodes,
          search_for_cutoff_unmet_episodes: options.search_for_cutoff_unmet_episodes,
        });
        try {
          added.push(await api<Series>("/series", { body }));
        } catch (e) {
          if (!many) throw e;
          failed.push(`${t.title}: ${errorMessage(e)}`);
        }
      }
      return { added, failed };
    },
    onSuccess: ({ added, failed }) => {
      remember(options);
      qc.invalidateQueries({ queryKey: ["series"] });
      onAdded?.(added.map((x) => x.tmdb_id));
      onOpenChange(false);
      const searching = options.search_for_missing_episodes ? "Searching for missing episodes once the episode list is loaded." : undefined;
      if (!many && added[0]) {
        const series = added[0];
        toast.success(`${series.title} added`, { description: searching, action: { label: "Open", onClick: () => navigate(`/tv/${series.id}`) } });
      } else if (added.length) {
        toast.success(`${added.length} series added`, { description: searching });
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
    return [o.root_folder_path, profiles.find((p) => p.id === o.quality_profile_id)?.name, MONITOR_OPTIONS.find((m) => m.value === o.monitor)?.label].filter(Boolean).join(" · ");
  };
  return (
    <Dialog open={list.length > 0} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-xl">
        <form onSubmit={submit} className="flex flex-col gap-5">
          <DialogHeader>
            <DialogTitle>
              {many ? (
                `Add ${list.length} Series`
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
              <SeriesOptionsFields value={options} onChange={setOptions} errors={errors} />
            </>
          ) : (
            <EachTitle titles={list} summary={summary}>
              {(t) => <SeriesOptionsFields idPrefix={`series-${t.tmdb_id}`} value={optionsFor(t)} onChange={(v) => setEach((prev) => ({ ...prev, [t.tmdb_id]: v }))} />}
            </EachTitle>
          )}
          {(errors.tmdb_id || errors.form || (add.error && Object.keys(errors).length === 0)) && (
            <p className="text-sm text-destructive">{errors.tmdb_id ?? errors.form ?? errorMessage(add.error)}</p>
          )}
          <DialogFooter className="items-center">
            <div className="mr-auto flex flex-col gap-1.5 text-sm">
              <label className="flex items-center gap-2">
                <Checkbox checked={options.search_for_missing_episodes} onCheckedChange={(on) => setOptions({ ...options, search_for_missing_episodes: on === true })} />
                Start search for missing episodes
              </label>
              <label className="flex items-center gap-2">
                <Checkbox checked={options.search_for_cutoff_unmet_episodes} onCheckedChange={(on) => setOptions({ ...options, search_for_cutoff_unmet_episodes: on === true })} />
                Start search for cutoff unmet episodes
              </label>
            </div>
            <Button type="button" variant="ghost" onClick={() => onOpenChange(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={add.isPending || !ready}>
              {add.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              {many ? `Add ${list.length} series` : "Add series"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** `onRename` adds a Rename files button (the page passes it when the series has files). */
export function EditSeriesDialog({
  series,
  open,
  onOpenChange,
  onRename,
}: {
  series: Series;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRename?: () => void;
}) {
  const qc = useQueryClient();
  const { data: profiles = [] } = useTvProfiles();
  const { data: roots = [] } = useTvRootFolders();
  const initial = () => ({
    monitored: series.monitored,
    monitor_new_items: series.monitor_new_items,
    quality_profile_id: series.quality_profile_id,
    series_type: series.series_type,
    season_folder: series.season_folder,
    path: series.path,
    tags: series.tags,
  });
  const [form, setForm] = useState(initial);
  const [moveFiles, setMoveFiles] = useState(true);
  const [when, setWhen] = useState<MoveWhen>("now");
  const slot = useLateSlot();
  useEffect(() => {
    if (open) setForm(initial());
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, series]);
  const pathChanged = form.path.trim() !== series.path;
  const moving = pathChanged && moveFiles;
  const save = useMutation({
    mutationFn: () =>
      api<Series>(`/series/${series.id}?move_files=${moving}&move_at=${when}`, { method: "PUT", body: { ...form, path: form.path.trim(), root_folder_path: rootFolderOf(form.path, roots) ?? null } }),
    onSuccess: (updated) => {
      qc.setQueryData(["series", series.id], updated);
      qc.invalidateQueries({ queryKey: ["series"] });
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
            <DialogTitle>Edit {series.title}</DialogTitle>
          </DialogHeader>
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
            <FieldRow id="edit-series-profile" label="Quality profile" error={errors.quality_profile_id}>
              <Select
                id="edit-series-profile"
                value={profileValue(form.quality_profile_id)}
                onValueChange={(v) => setForm({ ...form, quality_profile_id: profileFrom(v) })}
                options={[NO_PROFILE, ...profiles.map((p) => ({ value: String(p.id), label: p.name }))]}
              />
            </FieldRow>
            <FieldRow id="edit-series-type" label="Series type">
              <Select id="edit-series-type" value={form.series_type} onValueChange={(v) => setForm({ ...form, series_type: v as SeriesType })} options={SERIES_TYPES} />
            </FieldRow>
            <FieldRow id="edit-series-new" label="Monitor new seasons">
              <Select
                id="edit-series-new"
                value={form.monitor_new_items}
                onValueChange={(v) => setForm({ ...form, monitor_new_items: v as "all" | "none" })}
                options={[
                  { value: "all", label: "All seasons" },
                  { value: "none", label: "None" },
                ]}
              />
            </FieldRow>
            <FieldRow label="Tags">
              <TagPicker value={form.tags} onChange={(tags) => setForm({ ...form, tags })} />
            </FieldRow>
            <div className="flex flex-col gap-4 sm:col-span-2">
              {roots.length > 0 && (
                <FieldRow id="edit-series-root" label="Root folder" error={errors.root_folder_path}>
                  <RootFolderSelect id="edit-series-root" roots={roots} path={form.path} onChange={(path) => setForm({ ...form, path })} />
                </FieldRow>
              )}
              <div>
                <FieldRow id="edit-series-path" label="Path" error={errors.path}>
                  <Input id="edit-series-path" value={form.path} onChange={(e) => setForm({ ...form, path: e.target.value })} className="tabular-nums text-[13px]" />
                </FieldRow>
                {pathChanged && <MoveFilesOption checked={moveFiles} onCheckedChange={setMoveFiles} when={when} onWhenChange={setWhen} />}
              </div>
            </div>
            <label className="flex items-center gap-3 text-sm">
              <Switch checked={form.monitored} onCheckedChange={(monitored) => setForm({ ...form, monitored })} />
              Monitored
            </label>
            <label className="flex items-center gap-3 text-sm">
              <Switch checked={form.season_folder} onCheckedChange={(season_folder) => setForm({ ...form, season_folder })} />
              Season folders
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

export function DeleteSeriesDialog({ series, open, onOpenChange, onDeleted }: { series: Series; open: boolean; onOpenChange: (open: boolean) => void; onDeleted?: () => void }) {
  const qc = useQueryClient();
  const [deleteFiles, setDeleteFiles] = useState(false);
  const recycleDays = useRecycleDays();
  const frees = useFrees({ media_type: "tv", ids: [series.id] }, open);
  const remove = useMutation({
    mutationFn: () => api(`/series/${series.id}?delete_files=${deleteFiles}`, { method: "DELETE" }),
    onSuccess: () => {
      qc.removeQueries({ queryKey: ["series", series.id] });
      qc.invalidateQueries({ queryKey: ["series"] });
      qc.invalidateQueries({ queryKey: ["wanted"] });
      onOpenChange(false);
      toast.success(`${series.title} deleted`, { description: deleteFiles && frees.data?.frees ? freesText(frees.data) : undefined });
      onDeleted?.();
    },
    onError: (e) => toast.error("Couldn't delete the series", { description: errorMessage(e) }),
  });
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={onOpenChange}
      title={`Delete ${series.title}?`}
      description="The series and its episodes are removed from the library. Its history is kept."
      confirmLabel={deleteFiles ? "Delete series and files" : "Delete series"}
      pending={remove.isPending}
      onConfirm={() => remove.mutate()}
    >
      <label className="flex items-start gap-2.5 rounded-lg border px-3 py-2.5 text-sm">
        <Checkbox className="mt-0.5" checked={deleteFiles} onCheckedChange={(on) => setDeleteFiles(on === true)} />
        <span>
          Delete the series folder and its files
          <span className="block tabular-nums text-xs break-all text-muted-foreground">{series.path}</span>
          {deleteFiles && <span className="mt-1 block text-xs text-muted-foreground">{recycleNote(recycleDays, "It")}</span>}
        </span>
      </label>
      {deleteFiles && <FreesNote frees={frees} />}
    </ConfirmDialog>
  );
}
