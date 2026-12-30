import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowLeftRight, ArrowUp, Copy, Group, Layers, Loader2, Pencil, Plus, Trash2, Ungroup, X } from "lucide-react";
import { MediaTabs } from "@/components/library/MediaTabs";
import { type FormEvent, type ReactNode, useEffect, useRef, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, CardContent, Checkbox, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import type { IndexerTestFailure, MediaType, QualityProfile, QualityProfileItem } from "@/lib/types";
import { cn } from "@/lib/utils";
import { FailureList, FieldRow, failuresFrom } from "@/pages/settings/ProviderForm";
import { DefinitionsEditor } from "@/pages/settings/QualityPages";

/**
 * Quality profiles (Radarr/Sonarr Settings > Profiles). Items are stored lowest quality first, as in Radarr;
 * the editor shows them highest first. Group editing follows Radarr's "Edit Groups" mode without drag and drop:
 * create a group from a quality, add qualities to it, take them out, rename or ungroup.
 */

type Item = QualityProfileItem;
type Draft = Omit<QualityProfile, "id" | "media_type" | "cutoff_name">;

const itemValue = (i: Item): number => (i.quality ? i.quality.id : (i.id ?? 0));
const itemLabel = (i: Item): string => (i.quality ? i.quality.name : (i.name ?? ""));
const itemKey = (i: Item): string => (i.quality ? `q${i.quality.id}` : `g${i.id}`);

/** Radarr's ensureCutoff: when the cutoff isn't an allowed item any more, use the lowest allowed one. */
function ensureCutoff(draft: Draft): Draft {
  const current = draft.items.find((i) => itemValue(i) === draft.cutoff);
  if (current?.allowed) return draft;
  const first = draft.items.find((i) => i.allowed);
  return { ...draft, cutoff: first ? itemValue(first) : 0 };
}

/** getQualityItemGroupId: group ids start above 1000. */
function nextGroupId(items: Item[]): number {
  return Math.max(1000, ...items.map((i) => i.id ?? 0)) + 1;
}

function draftFrom(p: QualityProfile): Draft {
  const { id: _id, media_type: _m, cutoff_name: _c, ...rest } = structuredClone(p);
  return rest;
}

function useProfiles(mediaType: MediaType) {
  return useQuery({ queryKey: ["qualityprofiles", mediaType], queryFn: () => api<QualityProfile[]>(`/qualityprofile?media_type=${mediaType}`) });
}

function useLanguages(enabled: boolean) {
  return useQuery({ queryKey: ["languages", "movie"], queryFn: () => api<{ id: number; name: string }[]>("/language?media_type=movie"), enabled, staleTime: Infinity });
}

// -- qualities list --------------------------------------------------------------------------

function MoveButtons({ index, count, onMove, label }: { index: number; count: number; onMove: (delta: number) => void; label: string }) {
  return (
    <div className="flex shrink-0 items-center">
      <Button type="button" variant="ghost" size="icon-sm" disabled={index === 0} onClick={() => onMove(-1)} aria-label={`Move ${label} up`}>
        <ArrowUp />
      </Button>
      <Button type="button" variant="ghost" size="icon-sm" disabled={index === count - 1} onClick={() => onMove(1)} aria-label={`Move ${label} down`}>
        <ArrowDown />
      </Button>
    </div>
  );
}

function QualityList({ items, onChange, editGroups }: { items: Item[]; onChange: (items: Item[]) => void; editGroups: boolean }) {
  // Displayed highest first; `items` stays in stored (lowest first) order.
  const display = [...items].reverse();
  const storedIndex = (displayIndex: number) => items.length - 1 - displayIndex;
  const singles = items.filter((i) => i.quality);

  const replace = (displayIndex: number, next: Item | Item[]) => {
    const copy = [...items];
    copy.splice(storedIndex(displayIndex), 1, ...(Array.isArray(next) ? next : [next]));
    onChange(copy);
  };
  const move = (displayIndex: number, delta: number) => {
    const from = storedIndex(displayIndex);
    const to = from - delta; // up on screen = later in stored order
    const copy = [...items];
    const [item] = copy.splice(from, 1);
    copy.splice(to, 0, item);
    onChange(copy);
  };
  const setAllowed = (displayIndex: number, allowed: boolean) => {
    const item = display[displayIndex];
    replace(displayIndex, { ...item, allowed, items: item.items.map((c) => ({ ...c, allowed })) });
  };
  const createGroup = (displayIndex: number) => {
    const item = display[displayIndex];
    replace(displayIndex, { id: nextGroupId(items), name: itemLabel(item), quality: null, allowed: item.allowed, items: [{ ...item, name: null }] });
  };
  const addToGroup = (groupKey: string, qualityId: number) => {
    const quality = items.find((i) => i.quality?.id === qualityId);
    if (!quality) return;
    onChange(
      items
        .filter((i) => i !== quality)
        .map((i) => (itemKey(i) === groupKey ? { ...i, items: [...i.items, { ...quality, allowed: i.allowed, name: null }] } : i)),
    );
  };
  const removeFromGroup = (displayIndex: number, qualityId: number) => {
    const group = display[displayIndex];
    const child = group.items.find((c) => c.quality?.id === qualityId);
    if (!child) return;
    const rest = { ...group, items: group.items.filter((c) => c !== child) };
    // The quality lands just below the group; an emptied group disappears.
    replace(displayIndex, rest.items.length ? [child, rest] : [child]);
  };

  return (
    <div className="flex flex-col divide-y rounded-lg border">
      {display.map((item, index) => {
        const label = itemLabel(item);
        const isGroup = !item.quality;
        return (
          <div key={itemKey(item)} className={cn("flex items-start gap-3 px-3 py-2", !item.allowed && "bg-muted/30")}>
            <Checkbox className="mt-1.5" checked={item.allowed} onCheckedChange={(v) => setAllowed(index, v === true)} aria-label={`Allow ${label || "group"}`} />
            <div className="flex min-w-0 flex-1 flex-col gap-1.5">
              {isGroup && editGroups ? (
                <Input
                  value={item.name ?? ""}
                  onChange={(e) => replace(index, { ...item, name: e.target.value })}
                  placeholder="Group name"
                  aria-label="Group name"
                  className="h-8 max-w-xs"
                />
              ) : (
                <span className={cn("pt-1 text-sm font-medium", !item.allowed && "text-muted-foreground")}>{label}</span>
              )}
              {isGroup && (
                <div className="flex flex-wrap items-center gap-1.5">
                  {item.items.map((child) => (
                    <span key={itemKey(child)} className="inline-flex items-center gap-1 rounded-md border bg-card px-2 py-0.5 text-xs">
                      {child.quality?.name}
                      {editGroups && child.quality && (
                        <button
                          type="button"
                          className="rounded text-muted-foreground hover:text-foreground"
                          onClick={() => child.quality && removeFromGroup(index, child.quality.id)}
                          aria-label={`Take ${child.quality.name} out of the group`}
                        >
                          <X className="size-3" />
                        </button>
                      )}
                    </span>
                  ))}
                  {editGroups && singles.length > 0 && (
                    <Select
                      value=""
                      placeholder="Add quality…"
                      onValueChange={(v) => addToGroup(itemKey(item), Number(v))}
                      options={[...singles].reverse().map((s) => ({ value: String(s.quality?.id), label: itemLabel(s) }))}
                      className="h-7 text-xs"
                      aria-label={`Add a quality to ${label || "the group"}`}
                    />
                  )}
                </div>
              )}
            </div>
            {editGroups &&
              (isGroup ? (
                <Tooltip content="Ungroup">
                  <Button type="button" variant="ghost" size="icon-sm" onClick={() => replace(index, item.items)} aria-label={`Ungroup ${label}`}>
                    <Ungroup />
                  </Button>
                </Tooltip>
              ) : (
                <Tooltip content="Create group">
                  <Button type="button" variant="ghost" size="icon-sm" onClick={() => createGroup(index)} aria-label={`Create a group from ${label}`}>
                    <Group />
                  </Button>
                </Tooltip>
              ))}
            <MoveButtons index={index} count={display.length} onMove={(d) => move(index, d)} label={label || "group"} />
          </div>
        );
      })}
    </div>
  );
}

// -- editor ----------------------------------------------------------------------------------

function Section({ title, description, children }: { title: string; description?: ReactNode; children: ReactNode }) {
  return (
    <section className="flex flex-col gap-3">
      <div>
        <h3 className="text-sm font-medium">{title}</h3>
        {description && <p className="text-xs text-muted-foreground">{description}</p>}
      </div>
      {children}
    </section>
  );
}

function ProfileEditor({
  mediaType,
  profile,
  template,
  open,
  onOpenChange,
  onDelete,
}: {
  mediaType: MediaType;
  profile: QualityProfile | null;
  template: QualityProfile | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onDelete: (p: QualityProfile) => void;
}) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<Draft | null>(null);
  const [editGroups, setEditGroups] = useState(false);
  const [failures, setFailures] = useState<IndexerTestFailure[]>([]);
  const formRef = useRef<HTMLFormElement>(null);
  const { data: languages = [] } = useLanguages(open && mediaType === "movie");

  useEffect(() => {
    if (!open) return;
    const source = profile ?? template;
    setDraft(source ? draftFrom(source) : null);
    setEditGroups(false);
    setFailures([]);
  }, [open, profile, template]);

  const save = useMutation({
    mutationFn: (d: Draft) => {
      const body = { ...d, format_items: d.format_items.map(({ format_id, score }) => ({ format_id, score })) };
      return profile
        ? api<QualityProfile>(`/qualityprofile/${profile.id}`, { method: "PUT", body })
        : api<QualityProfile>(`/qualityprofile?media_type=${mediaType}`, { method: "POST", body });
    },
    onSuccess: (saved) => {
      toast.success(`${saved.name} saved`);
      qc.invalidateQueries({ queryKey: ["qualityprofiles"] });
      onOpenChange(false);
    },
    onError: (e) => {
      setFailures(failuresFrom(e));
      // The dialog is long: bring the first error into view.
      requestAnimationFrame(() => formRef.current?.querySelector("[data-error], .text-destructive")?.scrollIntoView({ block: "center", behavior: "smooth" }));
    },
  });

  if (!draft) return null;
  const update = (changes: Partial<Draft>) => setDraft((d) => (d ? ensureCutoff({ ...d, ...changes }) : d));
  const allowedItems = [...draft.items].reverse().filter((i) => i.allowed);
  const fieldError = (field: string) => failures.find((f) => f.field === field)?.message;
  // Without upgrades the cutoff field is hidden, so its error belongs with the qualities.
  const isQualityError = (f: IndexerTestFailure) => f.field === "items" || (f.field === "cutoff" && !draft.upgrade_allowed);
  const qualityFailures = failures.filter(isQualityError);
  const generalFailures = failures.filter((f) => !isQualityError(f) && !["name", "cutoff"].includes(f.field));

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setFailures([]);
    save.mutate(draft);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent aria-describedby={undefined} className="max-h-[92dvh] overflow-y-auto sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{profile ? `Edit ${profile.name}` : "Add quality profile"}</DialogTitle>
        </DialogHeader>
        <form ref={formRef} onSubmit={submit} className="flex flex-col gap-7">
          <div className="flex flex-col gap-4">
            <FieldRow label="Name" htmlFor="profile-name" error={fieldError("name")}>
              <Input id="profile-name" value={draft.name} onChange={(e) => update({ name: e.target.value })} className="max-w-sm" autoFocus={!profile} />
            </FieldRow>
            <FieldRow label="Upgrades allowed" htmlFor="profile-upgrades" inline>
              <Switch id="profile-upgrades" checked={draft.upgrade_allowed} onCheckedChange={(v) => update({ upgrade_allowed: v })} />
            </FieldRow>
            {draft.upgrade_allowed && (
              <FieldRow label="Upgrade until" htmlFor="profile-cutoff" error={fieldError("cutoff")}>
                <Select
                  id="profile-cutoff"
                  value={allowedItems.some((i) => itemValue(i) === draft.cutoff) ? String(draft.cutoff) : ""}
                  placeholder="Choose a quality"
                  onValueChange={(v) => update({ cutoff: Number(v) })}
                  options={allowedItems.map((i) => ({ value: String(itemValue(i)), label: itemLabel(i) }))}
                />
              </FieldRow>
            )}
            {mediaType === "movie" && (
              <FieldRow label="Language" htmlFor="profile-language">
                <Select
                  id="profile-language"
                  value={String(draft.language ?? -2)}
                  onValueChange={(v) => update({ language: Number(v) })}
                  options={languages.filter((l) => l.name !== "Unknown").map((l) => ({ value: String(l.id), label: l.name }))}
                />
              </FieldRow>
            )}
            <FieldRow
              label={mediaType === "movie" ? "Maximum file size" : "Maximum size per episode"}
              htmlFor="profile-max-size"
            >
              <SizeLimitInput id="profile-max-size" value={draft.max_file_size} onChange={(max_file_size) => update({ max_file_size })} />
            </FieldRow>
          </div>

          <Section
            title="Qualities"
          >
            <div className="flex justify-end">
              <Button type="button" variant="outline" size="sm" onClick={() => setEditGroups((v) => !v)}>
                <Group />
                {editGroups ? "Done editing groups" : "Edit groups"}
              </Button>
            </div>
            {qualityFailures.length > 0 && (
              <div data-error>
                <FailureList failures={qualityFailures} />
              </div>
            )}
            <QualityList items={draft.items} onChange={(items) => update({ items })} editGroups={editGroups} />
          </Section>

          {generalFailures.length > 0 && (
            <div data-error>
              <FailureList failures={generalFailures} />
            </div>
          )}

          <DialogFooter className="items-center sm:justify-between">
            {profile ? (
              <Button type="button" variant="ghost" className="text-destructive hover:text-destructive" onClick={() => onDelete(profile)}>
                <Trash2 /> Delete
              </Button>
            ) : (
              <span />
            )}
            <div className="flex gap-2">
              <Button type="button" variant="outline" onClick={() => onOpenChange(false)}>
                Cancel
              </Button>
              <Button type="submit" disabled={save.isPending}>
                {save.isPending && <Loader2 className="animate-spin" />}
                Save
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

// -- page ------------------------------------------------------------------------------------

function ProfileItemChip({ item, cutoff, upgrades }: { item: Item; cutoff: number; upgrades: boolean }) {
  const isCutoff = upgrades && itemValue(item) === cutoff;
  const label = item.quality ? item.quality.name : `${item.name} (${item.items.map((i) => i.quality?.name).join(", ")})`;
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-medium",
        item.allowed ? "border-primary/30 bg-primary/10 text-primary" : "border-transparent bg-muted text-muted-foreground line-through decoration-muted-foreground/40",
        isCutoff && "ring-2 ring-primary/50",
      )}
    >
      {label}
    </span>
  );
}

const OTHER: Record<MediaType, { type: MediaType; label: string }> = { movie: { type: "tv", label: "TV" }, tv: { type: "movie", label: "Movies" } };

/** Copy to TV / Copy to Movies: the same qualities, cutoff and upgrade setting as a profile of the other kind. */
function CopyProfileDialog({ profile: open, onClose, onCopied }: { profile: QualityProfile | null; onClose: () => void; onCopied: (copy: QualityProfile) => void }) {
  const qc = useQueryClient();
  const [name, setName] = useState("");
  // the last profile, so the text stays while the dialog fades out
  const [profile, setProfile] = useState<QualityProfile | null>(open);
  const copy = useMutation({
    mutationFn: () => api<QualityProfile>(`/qualityprofile/${profile?.id}/copy`, { body: { media_type: other?.type, name: name.trim() } }),
    onSuccess: (created) => {
      qc.invalidateQueries({ queryKey: ["qualityprofiles"] });
      toast.success(`${created.name} is now a ${other?.label} profile too`);
      onCopied(created);
    },
  });
  const reset = copy.reset;
  useEffect(() => {
    if (!open) return;
    setProfile(open);
    setName(open.name);
    reset();
  }, [open, reset]);
  const other = profile ? OTHER[profile.media_type] : null;
  const error = copy.error ? (failuresFrom(copy.error).find((f) => f.field === "name" || f.field === "media_type")?.message ?? errorMessage(copy.error)) : null;
  return (
    <Dialog open={open !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent aria-describedby={undefined} className="sm:max-w-md">
        <form
          className="flex flex-col gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            if (name.trim()) copy.mutate();
          }}
        >
          <DialogHeader>
            <DialogTitle>
              Copy {profile?.name} to {other?.label}
            </DialogTitle>
          </DialogHeader>
          <FieldRow label="Name" htmlFor="copy-profile-name" error={error ?? undefined}>
            <Input id="copy-profile-name" value={name} onChange={(e) => setName(e.target.value)} maxLength={128} autoFocus />
          </FieldRow>
          <DialogFooter>
            <Button type="button" variant="ghost" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={copy.isPending || !name.trim()}>
              {copy.isPending ? <Loader2 className="animate-spin" /> : <ArrowLeftRight />} Copy to {other?.label}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function ProfileCard({ profile, onEdit, onClone, onCopyOther }: { profile: QualityProfile; onEdit: () => void; onClone: () => void; onCopyOther: () => void }) {
  const allowed = profile.items.filter((i) => i.allowed);
  return (
    <Card className="transition hover:border-primary/40">
      <CardContent className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <button type="button" onClick={onEdit} className="text-left text-base font-medium hover:text-primary focus-visible:outline-none focus-visible:underline">
            {profile.name}
          </button>
          <div className="flex items-center gap-1">
            {profile.upgrade_allowed ? <Badge>Upgrades until {profile.cutoff_name}</Badge> : <Badge variant="secondary">No upgrades</Badge>}
            {profile.max_file_size ? <Badge variant="secondary">Up to {profile.max_file_size} GB{profile.media_type === "tv" ? " an episode" : ""}</Badge> : null}
            <Tooltip content="Clone">
              <Button variant="ghost" size="icon-sm" onClick={onClone} aria-label={`Clone ${profile.name}`}>
                <Copy />
              </Button>
            </Tooltip>
            <Tooltip content={`Copy to ${OTHER[profile.media_type].label}`}>
              <Button variant="ghost" size="icon-sm" onClick={onCopyOther} aria-label={`Copy ${profile.name} to ${OTHER[profile.media_type].label}`}>
                <ArrowLeftRight />
              </Button>
            </Tooltip>
          </div>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {[...allowed].reverse().map((item) => (
            <ProfileItemChip key={itemKey(item)} item={item} cutoff={profile.cutoff} upgrades={profile.upgrade_allowed} />
          ))}
        </div>
        <div className="flex justify-end border-t pt-2">
          <Button variant="ghost" size="sm" onClick={onEdit}>
            <Pencil />
            Edit
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

interface ProfileUsage {
  movies: number;
  series: number;
  requests: number;
  request_default: boolean;
  collections: number;
}

const count = (n: number, one: string, many = `${one}s`) => `${n.toLocaleString()} ${n === 1 ? one : many}`;

/** Deleting a profile something uses: everything that uses it switches to the profile chosen here first. */
function DeleteProfileDialog({ profile, profiles, onClose, onDeleted }: { profile: QualityProfile | null; profiles: QualityProfile[]; onClose: () => void; onDeleted: () => void }) {
  const qc = useQueryClient();
  const others = profiles.filter((p) => p.id !== profile?.id);
  const [replacement, setReplacement] = useState("");
  useEffect(() => {
    if (profile) setReplacement(others[0] ? String(others[0].id) : "");
    // eslint-disable-next-line react-hooks/exhaustive-deps -- reset per profile
  }, [profile?.id]);
  const { data: usage, isLoading } = useQuery({
    queryKey: ["qualityprofiles", "usage", profile?.id],
    queryFn: () => api<ProfileUsage>(`/qualityprofile/${profile?.id}/usage`),
    enabled: profile !== null,
    staleTime: 0,
  });
  const uses = usage
    ? [
        usage.movies > 0 && count(usage.movies, "movie"),
        usage.series > 0 && count(usage.series, "series", "series"),
        usage.collections > 0 && `${count(usage.collections, "monitored collection")}, which add their movies with it`,
        usage.requests > 0 && `${count(usage.requests, "request")} waiting to be added`,
        usage.request_default && "Settings › Requests, which adds requested titles with it",
      ].filter(Boolean)
    : [];
  const inUse = uses.length > 0;
  const replacementName = others.find((p) => String(p.id) === replacement)?.name;
  const remove = useMutation({
    mutationFn: () => api(`/qualityprofile/${profile?.id}${inUse ? `?replacement_id=${replacement}` : ""}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`${profile?.name} deleted`, { description: inUse ? `Switched to ${replacementName}: ${uses.join(", ")}.` : undefined });
      qc.invalidateQueries({ queryKey: ["qualityprofiles"] });
      for (const key of ["movies", "series", "requests", "settings"]) qc.invalidateQueries({ queryKey: [key] });
      onDeleted();
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  return (
    <Dialog open={profile !== null} onOpenChange={(o) => !o && onClose()}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Delete {profile?.name}?</DialogTitle>
          <DialogDescription>
            {isLoading
              ? "Checking what uses this profile…"
              : inUse
                ? `It's in use by ${uses.join(", ")}. Choose a profile to switch to; then it's deleted.`
                : "Nothing uses this profile. It's removed."}
          </DialogDescription>
        </DialogHeader>
        {inUse &&
          (others.length > 0 ? (
            <FieldRow label="Switch them to" htmlFor="replacement-profile">
              <Select id="replacement-profile" value={replacement} onValueChange={setReplacement} options={others.map((p) => ({ value: String(p.id), label: p.name }))} />
            </FieldRow>
          ) : (
            <p className="text-sm text-destructive">This is the only profile of its kind. Add another one first, so there's something to switch to.</p>
          ))}
        <DialogFooter>
          <Button type="button" variant="ghost" onClick={onClose}>
            Cancel
          </Button>
          <Button type="button" variant="destructive" disabled={isLoading || remove.isPending || (inUse && !replacement)} onClick={() => remove.mutate()}>
            {remove.isPending && <Loader2 className="animate-spin" />}
            {inUse ? "Switch and delete" : "Delete"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** The profile's size limit (stored in GiB) in GB or MB, whichever you pick; the number converts when the unit changes. */
function SizeLimitInput({ id, value, onChange }: { id: string; value: number | null | undefined; onChange: (gib: number | null) => void }) {
  const [unit, setUnit] = useState<"GB" | "MB">(() => (value != null && value < 1 ? "MB" : "GB"));
  const per = unit === "GB" ? 1 : 1024;
  const shown = value == null ? "" : String(Math.round(value * per * 100) / 100);
  return (
    <div className="flex max-w-[14rem] items-center gap-2">
      <Input
        id={id}
        type="number"
        inputMode="decimal"
        min={0}
        step={unit === "GB" ? 0.5 : 100}
        placeholder="No limit"
        value={shown}
        onChange={(e) => onChange(e.target.value === "" || Number(e.target.value) <= 0 ? null : Number(e.target.value) / per)}
        className="tabular-nums"
      />
      <Select
        aria-label="Unit"
        value={unit}
        onValueChange={(v) => setUnit(v as "GB" | "MB")}
        options={[
          { value: "GB", label: "GB" },
          { value: "MB", label: "MB" },
        ]}
        className="shrink-0"
      />
    </div>
  );
}

export function ProfilesSettingsPage() {
  const [mediaType, setMediaType] = useState<MediaType>("movie");
  const { data, isLoading } = useProfiles(mediaType);
  const [editing, setEditing] = useState<QualityProfile | null>(null);
  const [template, setTemplate] = useState<QualityProfile | null>(null);
  const [editorOpen, setEditorOpen] = useState(false);
  const [deleting, setDeleting] = useState<QualityProfile | null>(null);
  const [copying, setCopying] = useState<QualityProfile | null>(null);

  const schema = useMutation({
    mutationFn: () => api<QualityProfile>(`/qualityprofile/schema?media_type=${mediaType}`),
    onSuccess: (s) => {
      setEditing(null);
      setTemplate(s);
      setEditorOpen(true);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const edit = (p: QualityProfile) => {
    setEditing(p);
    setTemplate(null);
    setEditorOpen(true);
  };
  const clone = (p: QualityProfile) => {
    setEditing(null);
    setTemplate({ ...structuredClone(p), name: `${p.name} - Copy` });
    setEditorOpen(true);
  };

  return (
    <>
      <PageHeader
        title="Profiles"
       
        actions={
          <>
            <MediaTabs value={mediaType} onChange={setMediaType} />
            <Button onClick={() => schema.mutate()} disabled={schema.isPending}>
              {schema.isPending ? <Loader2 className="animate-spin" /> : <Plus />}
              Add profile
            </Button>
          </>
        }
      />
      {isLoading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,440px),1fr))] gap-4">
          {[0, 1, 2, 3].map((i) => (
            <Skeleton key={i} className="h-40 rounded-xl" />
          ))}
        </div>
      ) : !data || data.length === 0 ? (
        <EmptyState
          icon={Layers}
          title="No Profiles"
          action={
            <Button onClick={() => schema.mutate()}>
              <Plus /> Add profile
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,440px),1fr))] gap-4">
          {data.map((p) => (
            <ProfileCard key={p.id} profile={p} onEdit={() => edit(p)} onClone={() => clone(p)} onCopyOther={() => setCopying(p)} />
          ))}
        </div>
      )}

      {/* Quality (the sizes each quality may be), for the same media type */}
      <section className="mt-10 flex flex-col gap-4" aria-labelledby="quality-heading">
        <div className="flex items-baseline gap-2.5">
          <h2 id="quality-heading" className="text-[19px] font-medium">
            Quality
          </h2>
          <span className="text-sm text-muted-foreground">MB per minute of runtime</span>
        </div>
        <DefinitionsEditor key={mediaType} mediaType={mediaType} />
      </section>

      <ProfileEditor mediaType={mediaType} profile={editing} template={template} open={editorOpen} onOpenChange={setEditorOpen} onDelete={setDeleting} />
      <CopyProfileDialog
        profile={copying}
        onClose={() => setCopying(null)}
        onCopied={(created) => {
          setCopying(null);
          setMediaType(created.media_type);
        }}
      />
      <DeleteProfileDialog
        profile={deleting}
        profiles={data ?? []}
        onClose={() => setDeleting(null)}
        onDeleted={() => {
          setDeleting(null);
          setEditorOpen(false);
        }}
      />
    </>
  );
}
