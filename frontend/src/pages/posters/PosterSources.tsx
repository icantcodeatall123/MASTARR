import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowDown, ArrowUp, Loader2, Plus, Save, X } from "lucide-react";
import { type ReactNode, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import { type PosterProvider, type PosterSettings, languageName, PROVIDER_LABELS } from "@/lib/posters";
import type { SettingsSection } from "@/lib/types";
import { type ScheduleItem, scheduleLabel } from "@/pages/settings/SchedulesPage";
import { useSettingsSection } from "@/pages/settings/SchemaForm";

type Draft = Omit<PosterSettings, "poster_style" | "season_style" | "background_style" | "title_card_style" | "collection_style">;

const ALL_PROVIDERS: PosterProvider[] = ["tmdb", "fanart", "tvdb", "plex"];
const COMMON_LANGUAGES = ["xx", "en", "de", "fr", "es", "it", "pt", "nl", "sv", "da", "no", "fi", "pl", "cs", "hu", "ru", "tr", "fa", "ar", "he", "hi", "ja", "ko", "zh"];

function draftOf(values: PosterSettings): Draft {
  const { poster_style: _a, season_style: _b, background_style: _c, title_card_style: _d, collection_style: _e, ...rest } = values;
  return rest;
}

function Toggle({ id, label, checked, onChange }: { id: string; label: string; checked: boolean; onChange: (on: boolean) => void }) {
  return (
    <label htmlFor={id} className="flex items-center justify-between gap-4 py-2.5">
      <span className="text-sm">{label}</span>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </label>
  );
}

function Field({ id, label, children }: { id: string; label: string; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <Label htmlFor={id}>{label}</Label>
      {children}
    </div>
  );
}

/** An ordered list (languages, sources): move up and down, remove, add. */
function OrderedList<T extends string>({ items, label, onChange, add }: { items: T[]; label: (item: T) => string; onChange: (items: T[]) => void; add?: { options: T[]; placeholder: string } }) {
  const move = (i: number, by: number) => {
    const next = [...items];
    [next[i], next[i + by]] = [next[i + by], next[i]];
    onChange(next);
  };
  const left = add?.options.filter((o) => !items.includes(o)) ?? [];
  return (
    <div className="flex flex-col gap-1.5">
      <ol className="flex flex-col divide-y rounded-lg border">
        {items.map((item, i) => (
          <li key={item} className="flex items-center gap-2 px-3 py-1.5">
            <span className="w-5 text-xs text-muted-foreground tabular-nums">{i + 1}</span>
            <span className="min-w-0 flex-1 truncate text-sm font-medium">{label(item)}</span>
            <Button variant="ghost" size="icon-sm" aria-label={`Move ${label(item)} up`} disabled={i === 0} onClick={() => move(i, -1)}>
              <ArrowUp />
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label={`Move ${label(item)} down`} disabled={i === items.length - 1} onClick={() => move(i, 1)}>
              <ArrowDown />
            </Button>
            <Button variant="ghost" size="icon-sm" aria-label={`Remove ${label(item)}`} disabled={items.length === 1} onClick={() => onChange(items.filter((x) => x !== item))}>
              <X />
            </Button>
          </li>
        ))}
      </ol>
      {add && left.length > 0 && (
        <Select value="" onValueChange={(v) => v && onChange([...items, v as T])} options={[{ value: "", label: add.placeholder }, ...left.map((o) => ({ value: o, label: label(o) }))]} aria-label={add.placeholder} />
      )}
    </div>
  );
}

export function PosterSources() {
  const qc = useQueryClient();
  const { data } = useSettingsSection("posters");
  const saved = data ? draftOf(data.values as unknown as PosterSettings) : null;
  const [draft, setDraft] = useState<Draft | null>(null);
  useEffect(() => {
    if (data) setDraft(draftOf(data.values as unknown as PosterSettings));
  }, [data]);
  // the whole library's run (Settings > Schedules' "Make custom posters")
  const { data: schedules } = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleItem[]>("/schedules") });
  const schedule = schedules?.find((i) => i.key === "posters");
  const [every, setEvery] = useState<number | null>(null);
  useEffect(() => {
    if (schedule) setEvery(schedule.seconds);
  }, [schedule?.seconds]); // eslint-disable-line react-hooks/exhaustive-deps
  const save = useMutation({
    mutationFn: async ({ value, every }: { value: Draft; every: number | null }) => {
      const res = await api<SettingsSection>("/settings/posters", { method: "PUT", body: value });
      if (every !== null && every !== schedule?.seconds) qc.setQueryData(["schedules"], await api<ScheduleItem[]>("/schedules", { method: "PUT", body: { posters: every } }));
      return res;
    },
    onSuccess: (res) => {
      qc.setQueryData(["settings", "posters"], res);
      for (const key of [["posters", "overview"], ["movies"], ["series"], ["system", "tasks"]]) qc.invalidateQueries({ queryKey: key });
      toast.success("Saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });
  const [custom, setCustom] = useState("");

  if (!draft || !saved) return <Skeleton className="h-96 w-full rounded-xl" />;
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved) || (schedule !== undefined && every !== schedule.seconds);
  const set = (patch: Partial<Draft>) => setDraft({ ...draft, ...patch });
  const languages = draft.languages.split(",").map((l) => l.trim().toLowerCase()).filter(Boolean);
  const setLanguages = (list: string[]) => set({ languages: list.join(",") });

  return (
    <div className="flex max-w-5xl flex-col gap-5">
      <div className="grid grid-cols-1 gap-5 lg:grid-cols-2">
        <Card className="flex flex-col p-5">
          <h3 className="mb-1 text-base font-medium">Automatic</h3>
          <div className="flex flex-col divide-y">
            <Toggle id="posters-new" label="Make them for new titles" checked={draft.new_titles} onChange={(on) => set({ new_titles: on })} />
            {schedule && every !== null && (
              <label htmlFor="posters-every" className="flex items-center justify-between gap-4 py-2">
                <span className="text-sm">Make them for the whole library</span>
                <Select
                  id="posters-every"
                  className="h-8"
                  value={String(every)}
                  onValueChange={(v) => setEvery(Number(v))}
                  options={schedule.choices.map((s) => ({ value: String(s), label: scheduleLabel(s) }))}
                />
              </label>
            )}
          </div>
          <h3 className="mt-5 mb-1 text-base font-medium">Make</h3>
          <div className="flex flex-col divide-y">
            <Toggle id="posters-posters" label="Posters" checked={draft.posters} onChange={(on) => set({ posters: on })} />
            <Toggle id="posters-seasons" label="Season posters" checked={draft.season_posters} onChange={(on) => set({ season_posters: on })} />
            <Toggle id="posters-backgrounds" label="Backgrounds" checked={draft.backgrounds} onChange={(on) => set({ backgrounds: on })} />
            <Toggle id="posters-titlecards" label="Title cards" checked={draft.title_cards} onChange={(on) => set({ title_cards: on })} />
            <Toggle id="posters-collections" label="Collection posters" checked={draft.collections} onChange={(on) => set({ collections: on })} />
          </div>
          <h3 className="mt-5 mb-1 text-base font-medium">Plex</h3>
          <div className="flex flex-col divide-y">
            <Toggle id="posters-upload" label="Upload to Plex" checked={draft.upload_to_plex} onChange={(on) => set({ upload_to_plex: on })} />
          </div>
          <h3 className="mt-5 mb-1 text-base font-medium">Movies and TV Pages</h3>
          <div className="flex flex-col divide-y">
            <Toggle id="posters-library" label="Show these posters there" checked={draft.in_library} onChange={(on) => set({ in_library: on })} />
            <Toggle id="posters-hide-titles" label="No title under posters that have it on them" checked={draft.hide_titles} onChange={(on) => set({ hide_titles: on })} />
          </div>
          <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
            <Field id="posters-skip" label="Skip titles labeled">
              <Input id="posters-skip" value={draft.skip_label} onChange={(e) => set({ skip_label: e.target.value })} spellCheck={false} />
            </Field>
            <Field id="posters-folder" label="Asset folder">
              <Input id="posters-folder" value={draft.asset_folder} onChange={(e) => set({ asset_folder: e.target.value })} placeholder="In Mastarr's config" spellCheck={false} />
            </Field>
          </div>
        </Card>
        <Card className="flex flex-col gap-5 p-5">
          <div className="flex flex-col gap-2">
            <h3 className="text-base font-medium">Languages</h3>
            <OrderedList
              items={languages}
              label={languageName}
              onChange={setLanguages}
              add={{ options: COMMON_LANGUAGES, placeholder: "Add a language" }}
            />
            <form
              className="flex max-w-56 gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                const code = custom.trim().toLowerCase();
                if (/^[a-z]{2}$/.test(code) && !languages.includes(code)) setLanguages([...languages, code]);
                setCustom("");
              }}
            >
              <Input value={custom} onChange={(e) => setCustom(e.target.value)} placeholder="Other code (ISO 639-1)" aria-label="Another language code" maxLength={2} />
              <Button type="submit" variant="outline" size="icon" aria-label="Add the language" disabled={custom.trim().length !== 2}>
                <Plus />
              </Button>
            </form>
          </div>
          <div className="flex flex-col gap-2">
            <h3 className="text-base font-medium">Sources</h3>
            <OrderedList items={draft.providers} label={(p) => PROVIDER_LABELS[p]} onChange={(providers) => set({ providers })} add={{ options: ALL_PROVIDERS, placeholder: "Add a source" }} />
          </div>
        </Card>
      </div>
      <Card className="grid grid-cols-1 gap-4 p-5 sm:grid-cols-2 lg:grid-cols-3">
        <Field id="posters-fanart" label="Fanart.tv API key">
          <Input id="posters-fanart" type="password" value={draft.fanart_api_key} onChange={(e) => set({ fanart_api_key: e.target.value })} autoComplete="off" spellCheck={false} />
        </Field>
        <Field id="posters-tvdb" label="TheTVDB API key">
          <Input id="posters-tvdb" type="password" value={draft.tvdb_api_key} onChange={(e) => set({ tvdb_api_key: e.target.value })} autoComplete="off" spellCheck={false} />
        </Field>
        <Field id="posters-tvdb-pin" label="TheTVDB PIN">
          <Input id="posters-tvdb-pin" type="password" value={draft.tvdb_pin} onChange={(e) => set({ tvdb_pin: e.target.value })} autoComplete="off" spellCheck={false} />
        </Field>
        <Field id="posters-min-poster" label="Smallest poster width (px)">
          <Input id="posters-min-poster" type="number" min={0} max={4000} value={draft.min_poster_width} onChange={(e) => set({ min_poster_width: Number(e.target.value) || 0 })} className="tabular-nums" />
        </Field>
        <Field id="posters-min-background" label="Smallest background width (px)">
          <Input id="posters-min-background" type="number" min={0} max={8000} value={draft.min_background_width} onChange={(e) => set({ min_background_width: Number(e.target.value) || 0 })} className="tabular-nums" />
        </Field>
      </Card>
      <div className="flex justify-end gap-2">
        <Button
          variant="ghost"
          disabled={!dirty || save.isPending}
          onClick={() => {
            setDraft(saved);
            setEvery(schedule?.seconds ?? null);
          }}
        >
          Discard
        </Button>
        <Button disabled={!dirty || save.isPending} onClick={() => save.mutate({ value: draft, every })}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
        </Button>
      </div>
    </div>
  );
}
