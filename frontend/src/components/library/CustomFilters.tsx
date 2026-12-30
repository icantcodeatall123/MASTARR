import { ListFilter, Pencil, Plus, Trash2, X } from "lucide-react";
import { useMemo, useState } from "react";
import { Button } from "@/components/ui/button";
import { ConfirmDialog, Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Popover, PopoverContent, PopoverTrigger } from "@/components/ui/menus";
import { Label } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import {
  type CustomFilter,
  type FieldContext,
  type FilterField,
  matches,
  newId,
  newRule,
  OPERATORS,
  operator,
  type Rule,
  describe,
  valuesOf,
} from "@/lib/customFilters";
import { cn } from "@/lib/utils";

/** The Movies and TV pages' custom filters (after Radarr's): the saved ones to pick from, and the builder. */

interface Props<T> {
  filters: CustomFilter[];
  onFiltersChange: (filters: CustomFilter[]) => void;
  active: CustomFilter | null;
  onActive: (id: string | null) => void;
  fields: FilterField<T>[];
  items: T[];
  ctx: FieldContext;
  /** "movie" / "series", for counts. */
  noun: string;
}

const plural = (n: number, noun: string) => `${n.toLocaleString()} ${noun}${n === 1 ? "" : noun.endsWith("s") ? "" : "s"}`;

export function CustomFilterMenu<T>({ filters, onFiltersChange, active, onActive, fields, items, ctx, noun }: Props<T>) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<CustomFilter | null>(null);
  const [deleting, setDeleting] = useState<CustomFilter | null>(null);
  const byKey = useMemo(() => new Map(fields.map((f) => [f.key, f])), [fields]);
  const counts = useMemo(() => new Map(filters.map((f) => [f.id, items.filter((i) => matches(f, i, byKey, ctx)).length])), [filters, items, byKey, ctx]);
  const start = () => {
    setOpen(false);
    setEditing({ id: newId(), name: "", match: "all", rules: [newRule(fields[0])] });
  };
  const save = (filter: CustomFilter) => {
    onFiltersChange(filters.some((f) => f.id === filter.id) ? filters.map((f) => (f.id === filter.id ? filter : f)) : [...filters, filter]);
    onActive(filter.id);
    setEditing(null);
  };

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button variant="outline" size="sm" className={cn("h-8 max-w-56", active && "border-primary/60 text-primary")} aria-label="Custom filters">
            <ListFilter /> <span className="truncate">{active ? active.name : "Custom Filters"}</span>
          </Button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-80 p-1.5">
          {filters.length === 0 ? (
            <p className="px-2.5 py-3 text-sm text-muted-foreground">No custom filters yet.</p>
          ) : (
            <ul className="flex max-h-80 flex-col overflow-y-auto">
              {filters.map((f) => (
                <li key={f.id} className={cn("group flex items-center gap-1 rounded-lg pr-1 hover:bg-accent", active?.id === f.id && "bg-accent")}>
                  <button
                    type="button"
                    className="flex min-w-0 flex-1 flex-col items-start px-2.5 py-1.5 text-left"
                    onClick={() => {
                      onActive(active?.id === f.id ? null : f.id);
                      setOpen(false);
                    }}
                  >
                    <span className="w-full truncate text-sm font-medium">{f.name}</span>
                    <span className="w-full truncate text-xs text-muted-foreground tabular-nums">
                      {plural(counts.get(f.id) ?? 0, noun)} · {f.rules.map((r) => describe(r, byKey)).filter(Boolean).join(f.match === "any" ? " or " : ", ")}
                    </span>
                  </button>
                  <Button variant="ghost" size="icon-sm" aria-label={`Edit ${f.name}`} onClick={() => (setOpen(false), setEditing(f))}>
                    <Pencil />
                  </Button>
                  <Button variant="ghost" size="icon-sm" className="text-muted-foreground hover:text-destructive" aria-label={`Delete ${f.name}`} onClick={() => (setOpen(false), setDeleting(f))}>
                    <Trash2 />
                  </Button>
                </li>
              ))}
            </ul>
          )}
          <div className="mt-1 flex gap-1.5 border-t px-1 pt-1.5">
            <Button size="sm" onClick={start}>
              <Plus /> New Filter
            </Button>
            {active && (
              <Button size="sm" variant="ghost" onClick={() => (onActive(null), setOpen(false))}>
                <X /> Clear
              </Button>
            )}
          </div>
        </PopoverContent>
      </Popover>
      {editing && <FilterBuilder filter={editing} fields={fields} byKey={byKey} items={items} ctx={ctx} noun={noun} onCancel={() => setEditing(null)} onSave={save} />}
      <ConfirmDialog
        open={deleting !== null}
        onOpenChange={(o) => !o && setDeleting(null)}
        title={`Delete "${deleting?.name}"?`}
        confirmLabel="Delete"
        onConfirm={() => {
          if (deleting) {
            onFiltersChange(filters.filter((f) => f.id !== deleting.id));
            if (active?.id === deleting.id) onActive(null);
          }
          setDeleting(null);
        }}
      />
    </>
  );
}

function FilterBuilder<T>({
  filter,
  fields,
  byKey,
  items,
  ctx,
  noun,
  onCancel,
  onSave,
}: {
  filter: CustomFilter;
  fields: FilterField<T>[];
  byKey: Map<string, FilterField<T>>;
  items: T[];
  ctx: FieldContext;
  noun: string;
  onCancel: () => void;
  onSave: (filter: CustomFilter) => void;
}) {
  const [draft, setDraft] = useState<CustomFilter>(filter);
  const fieldOptions = useMemo(() => fields.map((f) => ({ value: f.key, label: f.label, group: f.group })), [fields]);
  const matching = useMemo(() => items.filter((i) => matches(draft, i, byKey, ctx)).length, [draft, items, byKey, ctx]);
  const setRule = (index: number, rule: Rule) => setDraft({ ...draft, rules: draft.rules.map((r, i) => (i === index ? rule : r)) });

  return (
    <Dialog open onOpenChange={(o) => !o && onCancel()}>
      <DialogContent className="sm:max-w-3xl">
        <DialogHeader>
          <DialogTitle>{filter.name ? "Edit Filter" : "New Filter"}</DialogTitle>
        </DialogHeader>
        <form
          className="flex flex-col gap-5"
          onSubmit={(e) => {
            e.preventDefault();
            if (draft.name.trim()) onSave({ ...draft, name: draft.name.trim() });
          }}
        >
          <div className="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-end">
            <div className="flex flex-col gap-1.5">
              <Label htmlFor="filter-name">Name</Label>
              <Input id="filter-name" value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} placeholder="Long, loud and in French" autoFocus />
            </div>
            <div role="radiogroup" aria-label="Match" className="flex h-9 rounded-lg bg-muted p-0.5">
              {(["all", "any"] as const).map((m) => (
                <button
                  key={m}
                  type="button"
                  role="radio"
                  aria-checked={draft.match === m}
                  onClick={() => setDraft({ ...draft, match: m })}
                  className={cn("rounded-md px-3.5 text-xs font-medium whitespace-nowrap transition-colors", draft.match === m ? "bg-thumb text-foreground" : "text-muted-foreground hover:text-foreground")}
                >
                  {m === "all" ? "Every rule" : "Any rule"}
                </button>
              ))}
            </div>
          </div>
          <ol className="flex max-h-[50vh] flex-col gap-2 overflow-y-auto pr-1">
            {draft.rules.map((rule, i) => (
              <RuleRow
                key={i}
                rule={rule}
                index={i}
                field={byKey.get(rule.field) ?? fields[0]}
                fieldOptions={fieldOptions}
                byKey={byKey}
                items={items}
                ctx={ctx}
                onChange={(r) => setRule(i, r)}
                onRemove={draft.rules.length > 1 ? () => setDraft({ ...draft, rules: draft.rules.filter((_, j) => j !== i) }) : undefined}
              />
            ))}
          </ol>
          <div>
            <Button type="button" variant="outline" size="sm" onClick={() => setDraft({ ...draft, rules: [...draft.rules, newRule(fields[0])] })}>
              <Plus /> Add a Rule
            </Button>
          </div>
          <DialogFooter className="items-center sm:justify-between">
            <span className="text-sm text-muted-foreground tabular-nums" aria-live="polite">
              {plural(matching, noun)} match
            </span>
            <div className="flex gap-2">
              <Button type="button" variant="ghost" onClick={onCancel}>
                Cancel
              </Button>
              <Button type="submit" disabled={!draft.name.trim()}>
                Save and Show
              </Button>
            </div>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function RuleRow<T>({
  rule,
  index,
  field,
  fieldOptions,
  byKey,
  items,
  ctx,
  onChange,
  onRemove,
}: {
  rule: Rule;
  index: number;
  field: FilterField<T>;
  fieldOptions: { value: string; label: string; group: string }[];
  byKey: Map<string, FilterField<T>>;
  items: T[];
  ctx: FieldContext;
  onChange: (rule: Rule) => void;
  onRemove?: () => void;
}) {
  const spec = operator(field.type, rule.op);
  const choices = useMemo(() => (field.type === "choice" || field.type === "list" ? valuesOf(field, items, ctx) : []), [field, items, ctx]);
  const relative = rule.op === "last" || rule.op === "not_last" || rule.op === "next";
  const valueInput = (which: "value" | "value2") => {
    const value = rule[which] ?? "";
    const set = (v: string) => onChange({ ...rule, [which]: v });
    const label = `Rule ${index + 1} value${which === "value2" ? " (up to)" : ""}`;
    if ((field.type === "choice" || field.type === "list") && choices.length > 0) {
      return <Select aria-label={label} value={value} onValueChange={set} options={choices.map((c) => ({ value: c, label: c }))} placeholder="Choose" className="w-full min-w-0" />;
    }
    if (field.type === "date" && !relative) return <Input aria-label={label} type="date" value={value} onChange={(e) => set(e.target.value)} className="min-w-0" />;
    const numeric = field.type === "number" || relative;
    return (
      <div className="flex min-w-0 items-center gap-1.5">
        <Input aria-label={label} inputMode={numeric ? "decimal" : undefined} value={value} onChange={(e) => set(e.target.value)} className="min-w-0 tabular-nums" />
        {(relative || (field.type === "number" && field.unit)) && <span className="shrink-0 text-xs text-muted-foreground">{relative ? "days" : field.unit}</span>}
      </div>
    );
  };
  return (
    <li className="grid grid-cols-1 items-center gap-2 rounded-xl bg-muted/50 p-2 sm:grid-cols-[minmax(0,1.3fr)_minmax(0,1fr)_minmax(0,1.3fr)_auto]">
      <Select
        aria-label={`Rule ${index + 1} field`}
        value={field.key}
        onValueChange={(key) => {
          const next = byKey.get(key);
          if (next) onChange({ field: key, op: OPERATORS[next.type][0].op, value: "", value2: "" });
        }}
        options={fieldOptions}
        className="w-full min-w-0"
      />
      <Select aria-label={`Rule ${index + 1} test`} value={spec.op} onValueChange={(op) => onChange({ ...rule, op: op as Rule["op"] })} options={OPERATORS[field.type].map((o) => ({ value: o.op, label: o.label }))} className="w-full min-w-0" />
      <div className="flex min-w-0 items-center gap-1.5">
        {spec.values === 0 ? (
          <span className="px-1 text-sm text-muted-foreground">—</span>
        ) : spec.values === 2 ? (
          <>
            {valueInput("value")}
            <span className="shrink-0 text-xs text-muted-foreground">and</span>
            {valueInput("value2")}
          </>
        ) : (
          valueInput("value")
        )}
      </div>
      {onRemove ? (
        <Button type="button" variant="ghost" size="icon-sm" aria-label={`Remove rule ${index + 1}`} onClick={onRemove}>
          <X />
        </Button>
      ) : (
        <span className="hidden size-8 sm:block" />
      )}
    </li>
  );
}
