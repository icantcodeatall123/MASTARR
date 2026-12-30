import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, ExternalLink, FlaskConical, Loader2, Pencil, Plus, Radar, RefreshCw, Save, ShieldCheck, Trash2, TriangleAlert } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useMemo, useState } from "react";
import { toast } from "sonner";
import { EmptyState, PageHeader, Section } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Badge, Card, Label, Skeleton, Switch } from "@/components/ui/misc";
import { ApiError, api, errorMessage } from "@/lib/api";
import type {
  CategoryOption,
  Indexer,
  IndexerDefinitionInfo,
  IndexerImplementation,
  IndexerInput,
  IndexerSchema,
  IndexerSchemaProperty,
  IndexerTestFailure,
  MediaType,
} from "@/lib/types";
import { cn, formatDateTime, relativeTime } from "@/lib/utils";
import { FailureList, FieldRow, failuresFrom, SchemaField } from "@/pages/settings/ProviderForm";
import { SchemaForm } from "@/pages/settings/SchemaForm";

export function useIndexers() {
  return useQuery({
    queryKey: ["indexers"],
    queryFn: () => api<Indexer[]>("/indexer"),
  });
}

function useIndexerSchemas() {
  return useQuery({
    queryKey: ["indexers", "schema"],
    queryFn: () => api<IndexerSchema[]>("/indexer/schema"),
    staleTime: Infinity,
  });
}

/** The settings form of one Cardigann definition. */
function useDefinitionSchema(file: string | null) {
  return useQuery({
    queryKey: ["indexers", "definition", file],
    queryFn: () => api<IndexerSchema>(`/indexer/definitions/${encodeURIComponent(file ?? "")}/schema`),
    enabled: Boolean(file),
    staleTime: 60_000,
  });
}

// -- status ------------------------------------------------------------------------------

function isBlocked(indexer: Indexer): boolean {
  const till = indexer.status?.disabled_till;
  return Boolean(till && new Date(till).getTime() > Date.now());
}

function StatusBadge({ indexer }: { indexer: Indexer }) {
  if (!indexer.enable) return <Badge variant="secondary">Disabled</Badge>;
  const status = indexer.status;
  if (isBlocked(indexer) && status) {
    return (
      <Tooltip content={status.last_failure_message ?? "Recent failures"}>
        <Badge variant="warning" className="cursor-default">
          <TriangleAlert className="size-3" />
          Paused {relativeTime(status.disabled_till).replace(/^in /, "for ")}
        </Badge>
      </Tooltip>
    );
  }
  if (status && status.escalation_level > 0) {
    return (
      <Tooltip content={status.last_failure_message ?? "Recovering from failures"}>
        <Badge variant="info" className="cursor-default">
          Recovering
        </Badge>
      </Tooltip>
    );
  }
  return (
    <Badge variant="success">
      <CircleCheck className="size-3" />
      Healthy
    </Badge>
  );
}

function UseChip({ on, children }: { on: boolean; children: ReactNode }) {
  return (
    <span
      className={cn(
        "rounded-md border px-2 py-0.5 text-[11px] font-medium",
        on ? "border-border text-foreground" : "border-dashed text-muted-foreground/60 line-through",
      )}
    >
      {children}
    </span>
  );
}

// -- form fields -----------------------------------------------------------------------------

// Display order and grouping of settings fields (unknown fields fall into "Other").
const GROUPS: { title: string; fields: string[] }[] = [
  {
    title: "Connection",
    fields: ["base_url", "api_path", "api_key", "username", "password", "alt2fatoken", "use_vpn_proxy"],
  },
  {
    title: "Searching",
    fields: ["freeleech", "exclude_scene", "exclude_archives", "sort", "type", "movie_categories", "tv_categories", "additional_parameters", "remove_year"],
  },
  {
    title: "Releases",
    fields: ["minimum_seeders", "required_flags", "seed_ratio", "seed_time"],
  },
  { title: "Limits", fields: ["rate_limit"] },
];

const ENUM_LABELS: Record<string, Record<string, string>> = {
  sort: {
    added: "Date added",
    seeders: "Seeders",
    size: "Size",
    nameSort: "Title",
  },
  type: { desc: "Descending", asc: "Ascending" },
};

const UNITS: Record<string, string> = {
  seed_time: "minutes",
  rate_limit: "seconds",
};

function CategoryPicker({
  value,
  onChange,
  mediaType,
  indexerId,
  implementation,
  settings,
}: {
  value: number[];
  onChange: (v: number[]) => void;
  mediaType: MediaType;
  indexerId: number | null;
  implementation: IndexerImplementation;
  settings: Record<string, unknown>;
}) {
  // Re-read the indexer's categories when the connection changes (Radarr: newznabCategories action).
  const connection = [settings.base_url, settings.api_path, settings.api_key];
  const { data: options = [], isFetching } = useQuery({
    queryKey: ["indexers", "categories", implementation, indexerId, mediaType, ...connection],
    queryFn: () =>
      api<CategoryOption[]>("/indexer/categories", {
        method: "POST",
        body: {
          id: indexerId,
          implementation,
          settings,
          media_type: mediaType,
        },
      }),
    staleTime: 5 * 60_000,
  });
  const selected = new Set(value);
  const toggle = (id: number) => onChange(selected.has(id) ? value.filter((v) => v !== id) : [...value, id]);
  const parents = options.filter((o) => o.parent_value === null);
  const unknown = value.filter((v) => !options.some((o) => o.value === v));

  return (
    <div className="flex flex-col gap-2">
      {isFetching && options.length === 0 ? (
        <Skeleton className="h-16 w-full" />
      ) : (
        parents.map((p) => {
          const children = options.filter((o) => o.parent_value === p.value);
          return (
            <div key={p.value} className="flex flex-wrap items-center gap-1.5">
              <CategoryChip on={selected.has(p.value)} onClick={() => toggle(p.value)} strong>
                {p.name}
              </CategoryChip>
              {children.map((c) => (
                <CategoryChip key={c.value} on={selected.has(c.value) || selected.has(p.value)} implied={selected.has(p.value)} onClick={() => toggle(c.value)}>
                  {c.name}
                  <span className="tabular-nums text-[10px] opacity-60">{c.value}</span>
                </CategoryChip>
              ))}
            </div>
          );
        })
      )}
      {unknown.length > 0 && (
        <div className="flex flex-wrap gap-1.5">
          {unknown.map((id) => (
            <CategoryChip key={id} on onClick={() => toggle(id)}>
              {id}
            </CategoryChip>
          ))}
        </div>
      )}
    </div>
  );
}

/** Radarr's RequiredFlags select (multiple IndexerFlags). */
function FlagPicker({ value, options, onChange }: { value: number[]; options: { value: number; label: string }[]; onChange: (v: number[]) => void }) {
  const selected = new Set(value);
  return (
    <div className="flex flex-wrap gap-1.5">
      {options.map((o) => (
        <CategoryChip
          key={o.value}
          on={selected.has(o.value)}
          onClick={() => onChange(selected.has(o.value) ? value.filter((v) => v !== o.value) : [...value, o.value])}
        >
          {o.label}
        </CategoryChip>
      ))}
    </div>
  );
}

function CategoryChip({
  on,
  implied = false,
  strong = false,
  onClick,
  children,
}: {
  on: boolean;
  implied?: boolean;
  strong?: boolean;
  onClick: () => void;
  children: ReactNode;
}) {
  return (
    <button
      type="button"
      aria-pressed={on}
      onClick={onClick}
      className={cn(
        "inline-flex items-center gap-1.5 rounded-md border px-2 py-1 text-xs transition",
        strong && "font-medium",
        on ? "border-primary/50 bg-primary/15 text-primary" : "text-muted-foreground hover:bg-accent",
        implied && "border-primary/25 bg-primary/5",
      )}
    >
      {children}
    </button>
  );
}

interface Captcha {
  content_type: string;
  image: string;
}

/** Prowlarr's captcha input: load the login page's image, type what it shows; the next sign-in sends it. */
function CaptchaField({
  value,
  onChange,
  draft,
  indexerId,
}: {
  value: unknown;
  onChange: (v: unknown) => void;
  draft: IndexerInput;
  indexerId: number | null;
}) {
  const load = useMutation({
    mutationFn: () =>
      api<{ captcha: Captcha | null }>("/indexer/captcha", {
        method: "POST",
        body: { ...draft, id: indexerId },
      }),
    onError: (e) =>
      toast.error("Couldn't load the captcha", {
        description: errorMessage(e),
      }),
  });
  const captcha = load.data?.captcha;
  return (
    <div className="flex max-w-lg flex-col gap-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button type="button" variant="outline" size="sm" onClick={() => load.mutate()} disabled={load.isPending}>
          {load.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          {captcha ? "New image" : "Load image"}
        </Button>
        {load.isSuccess && !captcha && <span className="text-xs text-muted-foreground">The site didn't ask for a captcha.</span>}
      </div>
      {captcha && <img src={`data:${captcha.content_type};base64,${captcha.image}`} alt="CAPTCHA" className="max-h-24 self-start rounded-md border bg-white" />}
      <Input
        value={String(value ?? "")}
        onChange={(e) => onChange(e.target.value)}
        placeholder="The characters in the image"
        autoComplete="off"
        spellCheck={false}
      />
    </div>
  );
}

function SettingField({
  name,
  prop,
  value,
  stored,
  error,
  onChange,
  categoryContext,
  draft,
}: {
  name: string;
  prop: IndexerSchemaProperty;
  value: unknown;
  stored: unknown;
  error?: string;
  onChange: (v: unknown) => void;
  categoryContext: {
    indexerId: number | null;
    implementation: IndexerImplementation;
    settings: Record<string, unknown>;
  };
  draft: IndexerInput;
}) {
  if (prop.widget === "info") {
    return (
      <FieldRow label={prop.title ?? name} inline>
        <p className="max-w-lg text-sm text-muted-foreground">{prop.description}</p>
      </FieldRow>
    );
  }
  const widget =
    prop.widget === "categories" ? (
      <CategoryPicker value={(value as number[]) ?? []} onChange={onChange} mediaType={name.startsWith("tv") ? "tv" : "movie"} {...categoryContext} />
    ) : prop.widget === "flags" ? (
      <FlagPicker value={(value as number[]) ?? []} options={prop.flag_options ?? []} onChange={onChange} />
    ) : prop.widget === "captcha" ? (
      <CaptchaField value={value} onChange={onChange} draft={draft} indexerId={categoryContext.indexerId} />
    ) : undefined;
  return (
    <SchemaField
      id={`indexer-${name}`}
      prop={prop}
      value={value}
      stored={stored}
      error={error}
      onChange={onChange}
      labels={prop.enum_labels ?? ENUM_LABELS[name]}
      unit={UNITS[name]}
      widget={widget}
    />
  );
}

// -- editor --------------------------------------------------------------------------------

function draftFrom(indexer: Indexer | null, schema: IndexerSchema): IndexerInput {
  if (indexer) {
    const { name, implementation, enable, enable_rss, enable_automatic_search, enable_interactive_search, priority, settings, tags } = indexer;
    return {
      name,
      implementation,
      enable,
      enable_rss,
      enable_automatic_search,
      enable_interactive_search,
      priority,
      settings: { ...settings },
      tags,
    };
  }
  return {
    name: schema.name,
    implementation: schema.implementation,
    enable: true,
    enable_rss: schema.supports_rss,
    enable_automatic_search: schema.supports_search,
    enable_interactive_search: schema.supports_search,
    priority: 25,
    settings: { ...schema.defaults },
    tags: [],
  };
}

function IndexerEditor({ schema, indexer, onClose }: { schema: IndexerSchema; indexer: Indexer | null; onClose: () => void }) {
  const qc = useQueryClient();
  const [draft, setDraft] = useState<IndexerInput>(() => draftFrom(indexer, schema));
  const [failures, setFailures] = useState<IndexerTestFailure[]>([]);
  const [canForce, setCanForce] = useState(false);
  const [showAdvanced, setShowAdvanced] = useState(false);
  const stored = indexer?.settings ?? {};

  useEffect(() => {
    setDraft(draftFrom(indexer, schema));
    setFailures([]);
    setCanForce(false);
  }, [indexer, schema]);

  const fieldErrors = useMemo(() => Object.fromEntries(failures.filter((f) => f.field).map((f) => [f.field, f.message])), [failures]);
  const generalFailures = failures.filter((f) => !f.field || !(f.field in schema.json_schema.properties || f.field === "name"));

  const save = useMutation({
    mutationFn: (force: boolean) =>
      indexer
        ? api<Indexer>(`/indexer/${indexer.id}${force ? "?force_save=true" : ""}`, { method: "PUT", body: draft })
        : api<Indexer>(`/indexer${force ? "?force_save=true" : ""}`, {
            method: "POST",
            body: draft,
          }),
    onSuccess: (saved) => {
      qc.invalidateQueries({ queryKey: ["indexers"] });
      qc.invalidateQueries({ queryKey: ["system", "health"] });
      toast.success(`${saved.name} saved`);
      onClose();
    },
    onError: (e) => {
      setFailures(failuresFrom(e));
      setCanForce(e instanceof ApiError && e.status === 400);
    },
  });

  const test = useMutation({
    mutationFn: () =>
      api<IndexerTestFailure[]>("/indexer/test", {
        method: "POST",
        body: { ...draft, id: indexer?.id ?? null },
      }),
    onSuccess: (warnings) => {
      setFailures(warnings);
      setCanForce(false);
      if (warnings.length === 0)
        toast.success("Test passed", {
          description: `${draft.name} responded with results.`,
        });
      else toast.warning("Test passed with warnings");
    },
    onError: (e) => {
      setFailures(failuresFrom(e));
      setCanForce(false);
    },
  });

  const busy = save.isPending || test.isPending;
  const set = <K extends keyof IndexerInput>(key: K, value: IndexerInput[K]) => setDraft((d) => ({ ...d, [key]: value }));
  const setSetting = (name: string, value: unknown) => setDraft((d) => ({ ...d, settings: { ...d.settings, [name]: value } }));

  const properties = schema.json_schema.properties;
  // a Cardigann definition's own settings (`site`) stay together, in its order
  const shown = (f: string) => f in properties && !properties[f].hidden && !properties[f].site;
  const grouped = GROUPS.map((g) => ({
    title: g.title,
    fields: g.fields.filter(shown),
  }));
  const known = new Set(GROUPS.flatMap((g) => g.fields));
  const other = Object.keys(properties).filter((f) => (!known.has(f) && shown(f)) || properties[f].site);
  if (other.length) grouped.push({ title: "Site Settings", fields: other });
  const hasAdvanced = Object.values(properties).some((p) => p.advanced);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(false);
  };

  return (
    <form onSubmit={submit} className="flex min-h-0 flex-col gap-6">
      <section className="flex flex-col gap-4">
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[200px_minmax(0,1fr)] sm:items-start sm:gap-6">
          <Label htmlFor="indexer-name" className="pt-2">
            Name
          </Label>
          <div className="flex flex-col gap-1.5">
            <Input
              id="indexer-name"
              value={draft.name}
              onChange={(e) => set("name", e.target.value)}
              className="max-w-lg"
              aria-invalid={Boolean(fieldErrors.name)}
            />
            {fieldErrors.name && <p className="text-xs font-medium text-destructive">{fieldErrors.name}</p>}
          </div>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[200px_minmax(0,1fr)] sm:items-start sm:gap-6">
          <Label className="pt-1">Use for</Label>
          <div className="flex flex-col gap-2.5">
            <label className="flex items-center gap-3 text-sm">
              <Switch checked={draft.enable} onCheckedChange={(c) => set("enable", c)} />
              Enabled
            </label>
            <div className={cn("flex flex-col gap-2.5 border-l pl-4", !draft.enable && "opacity-50")}>
              {(
                [
                  ["enable_rss", "RSS sync", "Grab new releases as they appear"],
                  ["enable_automatic_search", "Automatic search", "Used when Mastarr searches for wanted items"],
                  ["enable_interactive_search", "Interactive search", "Shown in manual searches"],
                ] as const
              ).map(([key, label, hint]) => (
                <label key={key} className="flex items-start gap-3 text-sm">
                  <Switch className="mt-0.5" disabled={!draft.enable} checked={draft[key]} onCheckedChange={(c) => set(key, c)} />
                  <span>
                    {label}
                    <span className="block text-xs text-muted-foreground">{hint}</span>
                  </span>
                </label>
              ))}
            </div>
          </div>
        </div>
        <div className="grid grid-cols-1 gap-2 sm:grid-cols-[200px_minmax(0,1fr)] sm:items-start sm:gap-6">
          <Label htmlFor="indexer-priority" className="pt-2">
            Priority
          </Label>
          <div className="flex flex-col gap-1.5">
            <Input
              id="indexer-priority"
              type="number"
              min={1}
              max={50}
              value={draft.priority}
              onChange={(e) => set("priority", Number(e.target.value))}
              className="max-w-36"
            />
            <p className="text-xs text-muted-foreground">1 (highest) to 50 (lowest)</p>
          </div>
        </div>
      </section>

      {grouped.map((group) => {
        const fields = group.fields.filter((f) => showAdvanced || !properties[f].advanced);
        if (fields.length === 0) return null;
        return (
          <section key={group.title} className="flex flex-col gap-4 border-t pt-5">
            <h3 className="text-xs font-medium text-muted-foreground">{group.title}</h3>
            {fields.map((name) => (
              <SettingField
                key={name}
                name={name}
                prop={properties[name]}
                value={draft.settings[name]}
                stored={stored[name]}
                error={fieldErrors[name]}
                onChange={(v) => setSetting(name, v)}
                categoryContext={{
                  indexerId: indexer?.id ?? null,
                  implementation: draft.implementation,
                  settings: draft.settings,
                }}
                draft={draft}
              />
            ))}
          </section>
        );
      })}

      {hasAdvanced && (
        <label className="flex items-center gap-3 border-t pt-5 text-sm text-muted-foreground">
          <Switch checked={showAdvanced} onCheckedChange={setShowAdvanced} />
          Show advanced settings
        </label>
      )}

      <FailureList failures={generalFailures} />

      <DialogFooter className="sticky -bottom-6 -mx-6 -mb-6 flex-wrap rounded-b-xl border-t bg-popover px-6 py-4">
        <Button type="button" variant="outline" className="sm:mr-auto" disabled={busy} onClick={() => test.mutate()}>
          {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
          Test
        </Button>
        <Button type="button" variant="ghost" onClick={onClose}>
          Cancel
        </Button>
        {canForce && (
          <Button type="button" variant="secondary" disabled={busy} onClick={() => save.mutate(true)}>
            Save anyway
          </Button>
        )}
        <Button type="submit" disabled={busy || !draft.name.trim()}>
          {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
          Save
        </Button>
      </DialogFooter>
    </form>
  );
}

const PRIVACY: Record<string, string> = {
  public: "Public",
  private: "Private",
  "semi-private": "Semi-private",
};
const DEFINITION_LIMIT = 100;

/** Prowlarr's indexer list: every Cardigann definition, searchable. */
function DefinitionPicker({ onPick }: { onPick: (file: string) => void }) {
  const qc = useQueryClient();
  const { data, isLoading } = useQuery({
    queryKey: ["indexers", "definitions"],
    queryFn: () => api<IndexerDefinitionInfo[]>("/indexer/definitions"),
    staleTime: 300_000,
  });
  const [query, setQuery] = useState("");
  const update = useMutation({
    mutationFn: () => api<{ count: number }>("/indexer/definitions/update", { method: "POST" }),
    onSuccess: (r) => {
      toast.success(`${r.count} definitions downloaded`);
      qc.invalidateQueries({ queryKey: ["indexers", "definitions"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const q = query.trim().toLowerCase();
  const matches = useMemo(
    () =>
      (data ?? []).filter((d) => !q || d.name.toLowerCase().includes(q) || d.description.toLowerCase().includes(q) || d.language.toLowerCase().startsWith(q)),
    [data, q],
  );
  return (
    <section className="flex flex-col gap-3 border-t pt-5">
      <div className="flex flex-wrap items-end justify-between gap-2">
        <div>
          <h3 className="text-sm font-medium">More Trackers</h3>
          {data?.length ? <p className="text-xs text-muted-foreground tabular-nums">{data.length} sites</p> : null}
        </div>
        <Button type="button" variant="ghost" size="sm" onClick={() => update.mutate()} disabled={update.isPending}>
          {update.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />}
          Update list
        </Button>
      </div>
      {isLoading ? (
        <div className="divide-y rounded-lg border" aria-label="Loading trackers">
          {[0, 1, 2, 3].map((i) => (
            <div key={i} className="flex items-center gap-3 px-3 py-2.5">
              <div className="min-w-0 flex-1 space-y-1.5">
                <Skeleton className="h-3.5 w-40" />
                <Skeleton className="h-3 w-64 max-w-full" />
              </div>
              <Skeleton className="h-5 w-14 rounded-sm" />
            </div>
          ))}
        </div>
      ) : !data?.length ? (
        <p className="rounded-lg border border-dashed p-4 text-center text-sm text-muted-foreground">
          No definitions downloaded yet.
        </p>
      ) : (
        <>
          <Input
            placeholder="Search trackers by name, description or language"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search trackers"
          />
          <div className="max-h-80 overflow-y-auto rounded-lg border">
            {matches.slice(0, DEFINITION_LIMIT).map((d) => (
              <button
                key={d.file}
                type="button"
                onClick={() => onPick(d.file)}
                className="flex w-full items-center gap-3 border-b px-3 py-2 text-left text-sm last:border-b-0 hover:bg-accent/40 focus-visible:bg-accent/40 focus-visible:outline-none"
              >
                <span className="min-w-0 flex-1">
                  <span className="block truncate font-medium">
                    {d.name}
                    {d.custom && <span className="ml-1.5 text-xs font-normal text-muted-foreground">(custom)</span>}
                  </span>
                  <span className="block truncate text-xs text-muted-foreground">{d.description}</span>
                </span>
                <span className="hidden text-xs text-muted-foreground sm:inline">{d.language}</span>
                <Badge variant={d.privacy === "public" ? "secondary" : "outline"}>{PRIVACY[d.privacy] ?? d.privacy}</Badge>
              </button>
            ))}
            {matches.length === 0 && <p className="p-4 text-center text-sm text-muted-foreground">No tracker matches "{query}".</p>}
            {matches.length > DEFINITION_LIMIT && (
              <p className="p-2 text-center text-xs text-muted-foreground">
                Showing {DEFINITION_LIMIT} of {matches.length}
              </p>
            )}
          </div>
        </>
      )}
    </section>
  );
}

const CARDIGANN = "cardigann:";

function EditorDialog({
  open,
  onOpenChange,
  indexer,
  schemas,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  indexer: Indexer | null;
  schemas: IndexerSchema[];
}) {
  // a built-in implementation, or "cardigann:<definition file>"
  const [picked, setPicked] = useState<string | null>(null);
  useEffect(() => {
    if (open)
      setPicked(
        indexer ? (indexer.implementation === "Cardigann" ? CARDIGANN + String(indexer.settings.definition_file ?? "") : indexer.implementation) : null,
      );
  }, [open, indexer]);
  const definitionFile = picked?.startsWith(CARDIGANN) ? picked.slice(CARDIGANN.length) : null;
  const definition = useDefinitionSchema(definitionFile);
  const schema = definitionFile ? (definition.data ?? null) : (schemas.find((s) => s.implementation === picked) ?? null);

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[92dvh] overflow-y-auto sm:max-w-3xl" {...(schema?.info_link ? {} : { "aria-describedby": undefined })}>
        <DialogHeader>
          <DialogTitle>{indexer ? `Edit ${indexer.name}` : schema ? `Add ${schema.name}` : "Add indexer"}</DialogTitle>
          {schema?.info_link && (
            <DialogDescription>
              <a href={schema.info_link} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-primary hover:underline">
                {schema.name} <ExternalLink className="size-3" />
              </a>
            </DialogDescription>
          )}
        </DialogHeader>
        {schema ? (
          <IndexerEditor schema={schema} indexer={indexer} onClose={() => onOpenChange(false)} />
        ) : definitionFile ? (
          definition.error ? (
            <p className="text-sm text-destructive">{errorMessage(definition.error)}</p>
          ) : (
            <Skeleton className="h-64 w-full" />
          )
        ) : (
          <>
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              {schemas.map((s) => (
                <button
                  key={s.implementation}
                  type="button"
                  onClick={() => setPicked(s.implementation)}
                  className="flex flex-col items-start gap-2 rounded-xl border p-4 text-left transition hover:border-primary/50 hover:bg-accent/40"
                >
                  <span className="flex items-center gap-2 text-base font-medium">
                    {s.implementation === "TorrentLeech" ? <ShieldCheck className="size-5 text-primary" /> : <Radar className="size-5 text-primary" />}
                    {s.name}
                  </span>
                  <span className="text-sm text-muted-foreground">{s.description}</span>
                  <Badge variant="secondary">{s.implementation === "TorrentLeech" ? "Private tracker" : "Feed"}</Badge>
                </button>
              ))}
            </div>
            <DefinitionPicker onPick={(file) => setPicked(CARDIGANN + file)} />
          </>
        )}
      </DialogContent>
    </Dialog>
  );
}

// -- page ------------------------------------------------------------------------------------

interface AnnounceStatus {
  state: "off" | "connecting" | "connected" | "joined" | "error";
  error: string | null;
  announces: number;
  grabbed: number;
  last_announce: string | null;
}

const ANNOUNCE_LABEL: Record<AnnounceStatus["state"], string> = { off: "Off", connecting: "Connecting", connected: "Connected, waiting to join", joined: "Reading announces", error: "Can't connect" };

/** TorrentLeech's IRC announces (mastarr/indexers/announce.py): the connection and what it has caught. */
function AnnounceLine({ indexerId }: { indexerId: number }) {
  const { data } = useQuery({ queryKey: ["indexers", indexerId, "announce"], queryFn: () => api<AnnounceStatus>(`/indexer/${indexerId}/announce`), refetchInterval: 15_000 });
  if (!data || data.state === "off") return null;
  return (
    <p className={cn("flex items-center gap-1.5 text-xs", data.state === "error" ? "text-destructive" : "text-muted-foreground")}>
      <span className={cn("size-1.5 shrink-0 rounded-full", data.state === "joined" ? "bg-success" : data.state === "error" ? "bg-destructive" : "bg-warning")} aria-hidden />
      <span className="font-medium">IRC: {ANNOUNCE_LABEL[data.state]}</span>
      {data.error ? <span className="truncate">· {data.error}</span> : null}
      {data.announces > 0 && (
        <span className="tabular-nums">
          · {data.announces} announces, {data.grabbed} grabbed{data.last_announce ? `, last ${relativeTime(data.last_announce)}` : ""}
        </span>
      )}
    </p>
  );
}

function IndexerCard({ indexer, onEdit, onDelete }: { indexer: Indexer; onEdit: () => void; onDelete: () => void }) {
  const qc = useQueryClient();
  const test = useMutation({
    mutationFn: () =>
      api<IndexerTestFailure[]>("/indexer/test", {
        method: "POST",
        body: { ...indexer, id: indexer.id },
      }),
    onSuccess: (warnings) => {
      toast.success(`${indexer.name}: test passed`, {
        description: warnings.map((w) => w.message).join(" ") || undefined,
      });
      qc.invalidateQueries({ queryKey: ["indexers"] });
    },
    onError: (e) => {
      toast.error(`${indexer.name}: test failed`, {
        description: failuresFrom(e)[0]?.message,
      });
      qc.invalidateQueries({ queryKey: ["indexers"] });
    },
  });
  const freeleechOnly = indexer.implementation === "TorrentLeech" && Boolean(indexer.settings.freeleech);
  const status = indexer.status;

  return (
    <Card className={cn("flex flex-col gap-4 p-5", !indexer.enable && "opacity-70")}>
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0">
          <h3 className="truncate text-base font-medium">{indexer.name}</h3>
          <p className="mt-0.5 text-xs text-muted-foreground">
            {indexer.implementation === "Cardigann" ? String(indexer.settings.definition_file ?? "Cardigann") : indexer.implementation} · priority{" "}
            {indexer.priority}
            {indexer.settings.use_vpn_proxy ? " · via proxy" : ""}
          </p>
        </div>
        <StatusBadge indexer={indexer} />
      </div>
      <div className="flex flex-wrap gap-1.5">
        <UseChip on={indexer.enable && indexer.enable_rss}>RSS</UseChip>
        <UseChip on={indexer.enable && indexer.enable_automatic_search}>Automatic</UseChip>
        <UseChip on={indexer.enable && indexer.enable_interactive_search}>Interactive</UseChip>
        {freeleechOnly && <Badge variant="success">Freeleech only</Badge>}
        {indexer.implementation === "TorrentLeech" && Boolean(indexer.settings.irc_announce) && <UseChip on={indexer.enable}>IRC</UseChip>}
      </div>
      {indexer.implementation === "TorrentLeech" && Boolean(indexer.settings.irc_announce) && <AnnounceLine indexerId={indexer.id} />}
      {status?.last_failure_message && status.escalation_level > 0 && (
        <p className="line-clamp-2 text-xs text-muted-foreground" title={formatDateTime(status.most_recent_failure)}>
          Last failure {relativeTime(status.most_recent_failure)}: {status.last_failure_message}
        </p>
      )}
      <div className="mt-auto flex items-center gap-1 border-t pt-3">
        <Button variant="ghost" size="sm" onClick={() => test.mutate()} disabled={test.isPending}>
          {test.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
          Test
        </Button>
        <Button variant="ghost" size="sm" onClick={onEdit}>
          <Pencil />
          Edit
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          className="ml-auto text-muted-foreground hover:text-destructive"
          onClick={onDelete}
          aria-label={`Delete ${indexer.name}`}
        >
          <Trash2 />
        </Button>
      </div>
    </Card>
  );
}

export function IndexersSettingsPage() {
  const qc = useQueryClient();
  const { data: indexers, isLoading } = useIndexers();
  const { data: schemas = [] } = useIndexerSchemas();
  const [editorOpen, setEditorOpen] = useState(false);
  const [editing, setEditing] = useState<Indexer | null>(null);
  const [deleting, setDeleting] = useState<Indexer | null>(null);

  const remove = useMutation({
    mutationFn: (id: number) => api(`/indexer/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      toast.success(`${deleting?.name} deleted`);
      setDeleting(null);
      qc.invalidateQueries({ queryKey: ["indexers"] });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const testAll = useMutation({
    mutationFn: () =>
      api<
        {
          id: number;
          name: string;
          is_valid: boolean;
          failures: IndexerTestFailure[];
        }[]
      >("/indexer/testall", { method: "POST" }),
    onSuccess: (results) => {
      qc.invalidateQueries({ queryKey: ["indexers"] });
      const failed = results.filter((r) => !r.is_valid);
      if (results.length === 0) toast.info("No enabled indexers to test");
      else if (failed.length === 0) toast.success(`All ${results.length} indexers passed`);
      else
        toast.error(`${failed.length} of ${results.length} failed`, {
          description: failed.map((f) => `${f.name}: ${f.failures[0]?.message}`).join("\n"),
        });
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  const openAdd = () => {
    setEditing(null);
    setEditorOpen(true);
  };

  return (
    <>
      <PageHeader
        title="Indexers"
       
        // With none yet, the empty state below carries the one "Add indexer" action.
        actions={
          indexers?.length ? (
            <>
              <Button variant="outline" onClick={() => testAll.mutate()} disabled={testAll.isPending}>
                {testAll.isPending ? <Loader2 className="animate-spin" /> : <FlaskConical />}
                Test all
              </Button>
              <Button onClick={openAdd}>
                <Plus />
                Add indexer
              </Button>
            </>
          ) : undefined
        }
      />

      {isLoading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,340px),1fr))] gap-4">
          {[0, 1].map((i) => (
            <Skeleton key={i} className="h-44 rounded-xl" />
          ))}
        </div>
      ) : !indexers?.length ? (
        <EmptyState
          icon={Radar}
          title="No Indexers Yet"
          action={
            <Button onClick={openAdd}>
              <Plus />
              Add indexer
            </Button>
          }
        />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,340px),1fr))] gap-4">
          {indexers.map((indexer) => (
            <IndexerCard
              key={indexer.id}
              indexer={indexer}
              onEdit={() => {
                setEditing(indexer);
                setEditorOpen(true);
              }}
              onDelete={() => setDeleting(indexer)}
            />
          ))}
        </div>
      )}

      <Section title="Options" className="mt-10 max-w-4xl">
        <SchemaForm
          sectionKey="indexer_options"
          groups={[
            { title: "RSS", fields: ["rss_sync_interval"] },
            {
              title: "Releases",
              fields: ["prefer_indexer_flags"],
            },
            {
              title: "Waiting for Better Releases",
              fields: ["availability_delay", "episode_search_delay", "research_window"],
            },
            {
              title: "Missing Movies",
              fields: ["missing_search_limit"],
            },
            {
              title: "Upgrades",
              fields: ["upgrade_batch", "upgrade_search_limit"],
            },
            {
              title: "Hardcoded Subtitles",
              fields: ["allow_hardcoded_subs", "whitelisted_hardcoded_subs"],
            },
            {
              title: "Unwanted Versions",
              fields: ["reject_upscaled", "reject_3d"],
            },
          ]}
        />
      </Section>

      <EditorDialog open={editorOpen} onOpenChange={setEditorOpen} indexer={editing} schemas={schemas} />
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete ${deleting?.name}?`}
        description="Its settings and saved session are removed. Releases already grabbed are not affected."
        confirmLabel="Delete"
        pending={remove.isPending}
        onConfirm={() => deleting && remove.mutate(deleting.id)}
      />
    </>
  );
}
