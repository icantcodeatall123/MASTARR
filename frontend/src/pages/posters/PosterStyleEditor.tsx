import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Loader2, Save, Upload, X } from "lucide-react";
import { type ReactNode, useDeferredValue, useEffect, useMemo, useRef, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select, Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { api, errorMessage } from "@/lib/api";
import {
  type PosterKind,
  type PosterSettings,
  type PosterStyle,
  type PosterTitle,
  KIND_LABELS,
  STYLE_KEYS,
  uploadFile,
  usePosterFonts,
  usePosterOverlays,
  usePosterTitles,
} from "@/lib/posters";
import type { SettingsSection } from "@/lib/types";
import { cn } from "@/lib/utils";
import { useSettingsSection } from "@/pages/settings/SchemaForm";

const KINDS: PosterKind[] = ["poster", "season", "background", "titlecard", "collection"];
const WIDE = new Set<PosterKind>(["background", "titlecard"]);

function Row({ label, htmlFor, children, className }: { label: string; htmlFor?: string; children: ReactNode; className?: string }) {
  return (
    <div className={cn("grid grid-cols-1 items-center gap-1.5 sm:grid-cols-[160px_minmax(0,1fr)] sm:gap-4", className)}>
      <Label htmlFor={htmlFor} className="text-muted-foreground">
        {label}
      </Label>
      <div className="min-w-0">{children}</div>
    </div>
  );
}

/** A number typed freely (digits can be deleted and retyped): it reaches the style once it's a whole number within the
 * limits, and until then the box says what it takes and the style keeps the last good one. */
function NumberField({ id, value, onChange, min = 0, max = 4000, suffix }: { id: string; value: number; onChange: (n: number) => void; min?: number; max?: number; suffix?: string }) {
  const [text, setText] = useState(String(value));
  useEffect(() => setText(String(value)), [value]);
  const accepts = (raw: string) => raw.trim() !== "" && Number.isInteger(Number(raw)) && Number(raw) >= min && Number(raw) <= max;
  const valid = accepts(text);
  return (
    <div className="flex flex-col gap-1">
      <div className="flex items-center gap-2">
        <Input
          id={id}
          type="text"
          inputMode="numeric"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            if (accepts(e.target.value)) onChange(Number(e.target.value));
          }}
          aria-invalid={!valid}
          aria-describedby={valid ? undefined : `${id}-limits`}
          className="w-28 tabular-nums"
        />
        {suffix && <span className="text-sm text-muted-foreground">{suffix}</span>}
      </div>
      {!valid && (
        <span id={`${id}-limits`} className="text-xs text-destructive" role="alert">
          A whole number from {min.toLocaleString()} to {max.toLocaleString()}
        </span>
      )}
    </div>
  );
}

function ColorField({ id, value, onChange }: { id: string; value: string; onChange: (v: string) => void }) {
  const valid = /^#[0-9a-f]{6}$/i.test(value);
  return (
    <div className="flex items-center gap-2">
      <input type="color" aria-label="Pick a color" value={valid ? value : "#ffffff"} onChange={(e) => onChange(e.target.value.toUpperCase())} className="size-9 cursor-pointer rounded-lg border border-input bg-card p-1" />
      <Input id={id} value={value} onChange={(e) => onChange(e.target.value)} className="w-28 uppercase tabular-nums" aria-invalid={!valid} spellCheck={false} />
    </div>
  );
}

function Group({ title, on, onToggle, children }: { title: string; on?: boolean; onToggle?: (on: boolean) => void; children?: ReactNode }) {
  return (
    <section className="flex flex-col gap-3 border-b pb-5 last:border-b-0 last:pb-0">
      <div className="flex items-center justify-between gap-3">
        <h3 className="text-base font-medium">{title}</h3>
        {onToggle && <Switch checked={on} onCheckedChange={onToggle} aria-label={title} />}
      </div>
      {(on ?? true) && children}
    </section>
  );
}

/** A library title to preview on, or the test pattern. */
function SamplePicker({ value, onChange }: { value: PosterTitle | null; onChange: (t: PosterTitle | null) => void }) {
  const { data = [] } = usePosterTitles();
  const [text, setText] = useState("");
  const term = useDeferredValue(text.trim().toLowerCase());
  const found = useMemo(() => (term.length < 2 ? [] : data.filter((t) => t.title.toLowerCase().includes(term)).slice(0, 8)), [data, term]);
  if (value) {
    return (
      <div className="flex items-center gap-2 text-sm">
        <span className="min-w-0 flex-1 truncate font-medium">
          {value.title} <span className="font-normal text-muted-foreground tabular-nums">{value.year || ""}</span>
        </span>
        <Button variant="ghost" size="icon-sm" aria-label="Use the test pattern" onClick={() => onChange(null)}>
          <X />
        </Button>
      </div>
    );
  }
  return (
    <div className="relative">
      <Input value={text} onChange={(e) => setText(e.target.value)} placeholder="Preview on a title" aria-label="Preview on a title" autoComplete="off" />
      {found.length > 0 && (
        <div className="absolute inset-x-0 top-full z-20 mt-1 max-h-72 overflow-auto rounded-xl bg-popover p-1 ring-1 ring-border">
          {found.map((t) => (
            <button
              key={`${t.media_type}-${t.id}`}
              type="button"
              onClick={() => {
                onChange(t);
                setText("");
              }}
              className="flex w-full items-center gap-2 rounded-lg px-2.5 py-1.5 text-left text-sm hover:bg-accent"
            >
              <span className="min-w-0 flex-1 truncate font-medium">{t.title}</span>
              <span className="text-xs text-muted-foreground tabular-nums">{t.year || ""}</span>
            </button>
          ))}
        </div>
      )}
    </div>
  );
}

function usePreview(kind: PosterKind, style: PosterStyle | undefined, sample: PosterTitle | null) {
  const [url, setUrl] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const current = useRef<string | null>(null);
  const body = JSON.stringify({ kind, style, media_type: sample?.media_type ?? null, title_id: sample?.id ?? null });
  useEffect(() => {
    if (!style) return;
    const controller = new AbortController();
    const timer = window.setTimeout(async () => {
      setLoading(true);
      try {
        const res = await fetch("/api/v1/posters/preview", { method: "POST", body, headers: { "Content-Type": "application/json" }, credentials: "same-origin", signal: controller.signal });
        if (!res.ok) throw new Error(`Preview failed (${res.status})`);
        const next = URL.createObjectURL(await res.blob());
        if (current.current) URL.revokeObjectURL(current.current);
        current.current = next;
        setUrl(next);
      } catch (e) {
        if (!controller.signal.aborted) toast.error("Couldn't draw the preview", { description: errorMessage(e), id: "poster-preview" });
      } finally {
        if (!controller.signal.aborted) setLoading(false);
      }
    }, 450);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [body, style]);
  useEffect(
    () => () => {
      if (current.current) URL.revokeObjectURL(current.current);
    },
    [],
  );
  return { url, loading };
}

function StyleForm({ kind, style, set }: { kind: PosterKind; style: PosterStyle; set: (patch: Partial<PosterStyle>) => void }) {
  const qc = useQueryClient();
  const fonts = usePosterFonts();
  const overlays = usePosterOverlays();
  const fontInput = useRef<HTMLInputElement>(null);
  const overlayInput = useRef<HTMLInputElement>(null);
  const addFont = useMutation({
    mutationFn: (f: File) => uploadFile<{ name: string }>(`/posters/fonts?name=${encodeURIComponent(f.name)}`, f),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["posters", "fonts"] });
      set({ font: r.name });
      toast.success(`${r.name} added`);
    },
    onError: (e) => toast.error("Couldn't add the font", { description: errorMessage(e) }),
  });
  const addOverlay = useMutation({
    mutationFn: (f: File) => uploadFile<{ name: string }>(`/posters/overlays?name=${encodeURIComponent(f.name)}`, f),
    onSuccess: (r) => {
      qc.invalidateQueries({ queryKey: ["posters", "overlays"] });
      set({ overlay_file: r.name, add_overlay: true });
    },
    onError: (e) => toast.error("Couldn't add the overlay", { description: errorMessage(e) }),
  });
  const fontOptions = [...new Set([style.font, ...(fonts.data ?? [])])].sort().map((f) => ({ value: f, label: f }));
  const labeled = kind === "season" || kind === "titlecard";
  const id = (name: string) => `${kind}-${name}`;

  return (
    <div className="flex flex-col gap-5">
      <Group title="Overlay" on={style.add_overlay} onToggle={(on) => set({ add_overlay: on })}>
        <Row label="Overlay" htmlFor={id("overlay")}>
          <div className="flex gap-2">
            <Select
              id={id("overlay")}
              value={style.overlay_file}
              onValueChange={(v) => set({ overlay_file: v })}
              options={[{ value: "", label: "Gradient" }, ...(overlays.data ?? []).map((o) => ({ value: o, label: o }))]}
            />
            <input
              ref={overlayInput}
              type="file"
              accept="image/png"
              className="hidden"
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) addOverlay.mutate(f);
                e.target.value = "";
              }}
            />
            <Button variant="outline" size="icon" aria-label="Add an overlay" onClick={() => overlayInput.current?.click()} disabled={addOverlay.isPending}>
              {addOverlay.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
            </Button>
          </div>
        </Row>
        {!style.overlay_file && (
          <Row label="Strength" htmlFor={id("strength")}>
            <div className="flex items-center gap-3">
              <input id={id("strength")} type="range" min={0} max={100} value={style.overlay_strength} onChange={(e) => set({ overlay_strength: Number(e.target.value) })} className="w-48 accent-[var(--color-action)]" />
              <span className="text-sm tabular-nums">{style.overlay_strength}%</span>
            </div>
          </Row>
        )}
      </Group>
      <Group title="Border" on={style.add_border} onToggle={(on) => set({ add_border: on })}>
        <Row label="Width" htmlFor={id("border-width")}>
          <NumberField id={id("border-width")} value={style.border_width} onChange={(n) => set({ border_width: n })} min={1} max={200} suffix="px" />
        </Row>
        <Row label="Color" htmlFor={id("border-color")}>
          <ColorField id={id("border-color")} value={style.border_color} onChange={(v) => set({ border_color: v })} />
        </Row>
      </Group>
      <Group title={kind === "titlecard" ? "Episode Title" : "Title"} on={style.add_text} onToggle={(on) => set({ add_text: on })}>
        {(kind === "poster" || kind === "background") && (
          <Row label="From" htmlFor={id("source")}>
            <Select id={id("source")} value={style.text_source} onValueChange={(v) => set({ text_source: v as PosterStyle["text_source"] })} options={[{ value: "title", label: "The title" }, { value: "logo", label: "The logo" }]} />
          </Row>
        )}
        {style.text_source === "title" || !(kind === "poster" || kind === "background") ? (
          <>
            <Row label="Font" htmlFor={id("font")}>
              <div className="flex gap-2">
                <Select id={id("font")} value={style.font} onValueChange={(v) => set({ font: v })} options={fontOptions} />
                <input
                  ref={fontInput}
                  type="file"
                  accept=".ttf,.otf"
                  className="hidden"
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) addFont.mutate(f);
                    e.target.value = "";
                  }}
                />
                <Button variant="outline" size="icon" aria-label="Add a font" onClick={() => fontInput.current?.click()} disabled={addFont.isPending}>
                  {addFont.isPending ? <Loader2 className="animate-spin" /> : <Upload />}
                </Button>
              </div>
            </Row>
            <Row label="Color" htmlFor={id("font-color")}>
              <ColorField id={id("font-color")} value={style.font_color} onChange={(v) => set({ font_color: v })} />
            </Row>
            <Row label="All caps" htmlFor={id("caps")}>
              <Switch id={id("caps")} checked={style.all_caps} onCheckedChange={(on) => set({ all_caps: on })} />
            </Row>
            <Row label="Size" htmlFor={id("min")}>
              <div className="flex flex-wrap items-start gap-2">
                <NumberField id={id("min")} value={style.min_size} onChange={(n) => set({ min_size: n })} min={10} max={800} />
                <span className="text-sm leading-9 text-muted-foreground">to</span>
                <NumberField id={id("max")} value={style.max_size} onChange={(n) => set({ max_size: n })} min={10} max={800} suffix="pt" />
              </div>
            </Row>
            <Row label="Line spacing" htmlFor={id("spacing")}>
              <NumberField id={id("spacing")} value={style.line_spacing} onChange={(n) => set({ line_spacing: n })} min={-200} max={400} suffix="px" />
            </Row>
            <Row label="New line at" htmlFor={id("symbols")}>
              <Input id={id("symbols")} value={style.new_line_symbols} onChange={(e) => set({ new_line_symbols: e.target.value })} className="max-w-48" spellCheck={false} />
            </Row>
            <Row label="Long titles on two lines" htmlFor={id("two-lines")}>
              <Switch id={id("two-lines")} checked={style.two_lines} onCheckedChange={(on) => set({ two_lines: on })} />
            </Row>
            {style.two_lines && (
              <Row label="When one line is under" htmlFor={id("two-lines-below")}>
                <NumberField id={id("two-lines-below")} value={style.two_lines_below} onChange={(n) => set({ two_lines_below: n })} min={10} max={800} suffix="pt" />
              </Row>
            )}
            <Row label="Outline" htmlFor={id("stroke")}>
              <div className="flex flex-wrap items-center gap-3">
                <Switch id={id("stroke")} checked={style.add_stroke} onCheckedChange={(on) => set({ add_stroke: on })} />
                {style.add_stroke && (
                  <>
                    <ColorField id={id("stroke-color")} value={style.stroke_color} onChange={(v) => set({ stroke_color: v })} />
                    <NumberField id={id("stroke-width")} value={style.stroke_width} onChange={(n) => set({ stroke_width: n })} min={1} max={40} suffix="px" />
                  </>
                )}
              </div>
            </Row>
          </>
        ) : null}
        <Row label="Box" htmlFor={id("box-w")}>
          <div className="flex flex-wrap items-start gap-2">
            <NumberField id={id("box-w")} value={style.box_width} onChange={(n) => set({ box_width: n })} min={100} max={3800} />
            <span className="text-sm leading-9 text-muted-foreground">×</span>
            <NumberField id={id("box-h")} value={style.box_height} onChange={(n) => set({ box_height: n })} min={40} max={2000} suffix="px" />
          </div>
        </Row>
        <Row label="Above the bottom" htmlFor={id("offset")}>
          <NumberField id={id("offset")} value={style.offset} onChange={(n) => set({ offset: n })} max={2000} suffix="px" />
        </Row>
        <Row label="Align" htmlFor={id("gravity")}>
          <Select id={id("gravity")} value={style.gravity} onValueChange={(v) => set({ gravity: v as PosterStyle["gravity"] })} options={[{ value: "south", label: "Bottom of the box" }, { value: "center", label: "Middle of the box" }, { value: "north", label: "Top of the box" }]} />
        </Row>
      </Group>
      {labeled && (
        <Group title="Label">
          <Row label="Text" htmlFor={id("label")}>
            <Input id={id("label")} value={style.label_format} onChange={(e) => set({ label_format: e.target.value })} className="max-w-72" spellCheck={false} />
          </Row>
          <Row label="Size" htmlFor={id("label-size")}>
            <NumberField id={id("label-size")} value={style.label_size} onChange={(n) => set({ label_size: n })} min={10} max={400} suffix="pt" />
          </Row>
          <Row label="Above the bottom" htmlFor={id("label-offset")}>
            <NumberField id={id("label-offset")} value={style.label_offset} onChange={(n) => set({ label_offset: n })} max={2000} suffix="px" />
          </Row>
        </Group>
      )}
    </div>
  );
}

export function PosterStyleEditor() {
  const qc = useQueryClient();
  const { data } = useSettingsSection("posters");
  const saved = data?.values as unknown as PosterSettings | undefined;
  const [kind, setKind] = useState<PosterKind>("poster");
  const [drafts, setDrafts] = useState<Partial<Record<PosterKind, PosterStyle>>>({});
  const [sample, setSample] = useState<PosterTitle | null>(null);
  const style = drafts[kind] ?? (saved?.[STYLE_KEYS[kind]] as PosterStyle | undefined);
  const preview = usePreview(kind, style, kind === "collection" ? null : sample);
  const dirtyKinds = KINDS.filter((k) => drafts[k] && JSON.stringify(drafts[k]) !== JSON.stringify(saved?.[STYLE_KEYS[k]]));
  const save = useMutation({
    mutationFn: () => api<SettingsSection>("/settings/posters", { method: "PUT", body: Object.fromEntries(dirtyKinds.map((k) => [STYLE_KEYS[k], drafts[k]])) }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", "posters"], res);
      setDrafts({});
      toast.success("Style saved");
    },
    onError: (e) => toast.error("Couldn't save", { description: errorMessage(e) }),
  });

  if (!saved || !style) return <Skeleton className="h-[480px] w-full rounded-xl" />;
  const set = (patch: Partial<PosterStyle>) => setDrafts((d) => ({ ...d, [kind]: { ...style, ...patch } }));

  return (
    <div className="flex flex-col gap-5">
      <Tabs value={kind} onValueChange={(v) => setKind(v as PosterKind)}>
        <TabsList aria-label="Image">
          {KINDS.map((k) => (
            <TabsTrigger key={k} value={k}>
              {KIND_LABELS[k]}
              {dirtyKinds.includes(k) && <span className="inline-block size-1.5 rounded-full bg-current align-middle" aria-label="unsaved" />}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      <div className="grid grid-cols-1 items-start gap-6 md:grid-cols-[minmax(0,1fr)_260px] xl:grid-cols-[minmax(0,1fr)_400px]">
        <Card className="p-5">
          <StyleForm key={kind} kind={kind} style={style} set={set} />
        </Card>
        <div className="flex flex-col gap-3 md:sticky md:top-20">
          <div className={cn("relative overflow-hidden rounded-xl bg-muted ring-1 ring-border", WIDE.has(kind) ? "aspect-video" : "aspect-[2/3]")}>
            {preview.url ? <img src={preview.url} alt="Preview" className="size-full object-cover" /> : <Skeleton className="size-full" />}
            {preview.loading && <Loader2 className="absolute top-3 right-3 size-5 animate-spin text-white drop-shadow" />}
          </div>
          {kind !== "collection" && <SamplePicker value={sample} onChange={setSample} />}
          <div className="flex justify-end gap-2">
            <Button variant="ghost" disabled={dirtyKinds.length === 0 || save.isPending} onClick={() => setDrafts({})}>
              Discard
            </Button>
            <Button disabled={dirtyKinds.length === 0 || save.isPending} onClick={() => save.mutate()}>
              {save.isPending ? <Loader2 className="animate-spin" /> : <Save />} Save
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}

