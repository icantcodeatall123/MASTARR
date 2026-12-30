import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CornerDownRight, Info, Loader2, Save } from "lucide-react";
import { type FormEvent, type ReactNode, useEffect, useState } from "react";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tooltip } from "@/components/ui/menus";
import { Card, CardContent, Label, Skeleton, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { authKey } from "@/lib/auth";
import { EXTRAS_KEY } from "@/lib/extras";
import { api, errorMessage } from "@/lib/api";
import type { JsonSchemaProperty, SettingsSection } from "@/lib/types";
import { cn } from "@/lib/utils";
import { LanguageSelect } from "@/components/settings/LanguageSelect";
import { LanguagesPicker } from "@/components/settings/LanguagesPicker";
import { TimezoneSelect } from "@/components/settings/TimezoneSelect";

const MASK = "********";

export function useSettingsSection(key: string) {
  return useQuery({ queryKey: ["settings", key], queryFn: () => api<SettingsSection>(`/settings/${key}`) });
}

function fieldType(prop: JsonSchemaProperty): string {
  if (prop.type) return prop.type;
  const nonNull = prop.anyOf?.find((p) => p.type !== "null");
  return nonNull?.type ?? "string";
}

export interface SchemaFormGroup {
  title: string;
  fields: string[];
}

/**
 * Renders a settings section from its Pydantic JSON schema. Secret fields show the server's
 * mask; leaving the mask untouched keeps the stored value. `groups` shows the listed fields under
 * headings, in that order (fields not listed are left out).
 */
export function SchemaForm({
  sectionKey,
  exclude = [],
  groups,
  footer,
}: {
  sectionKey: string;
  exclude?: string[];
  groups?: SchemaFormGroup[];
  /** Extra controls left of Discard/Save (e.g. "Send test"); gets the unsaved values. */
  footer?: (values: Record<string, unknown>) => ReactNode;
}) {
  const qc = useQueryClient();
  const { data, isLoading } = useSettingsSection(sectionKey);
  const [values, setValues] = useState<Record<string, unknown>>({});

  useEffect(() => {
    if (data) setValues(data.values);
  }, [data]);

  const save = useMutation({
    mutationFn: (body: Record<string, unknown>) => api<SettingsSection>(`/settings/${sectionKey}`, { method: "PUT", body }),
    onSuccess: (res) => {
      qc.setQueryData(["settings", sectionKey], res);
      void qc.invalidateQueries({ queryKey: EXTRAS_KEY }); // Settings > Extras, and the metadata country's holidays
      if (sectionKey === "general") void qc.invalidateQueries({ queryKey: authKey }); // the app's language
      toast.success(`${res.title} settings saved`);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });

  if (isLoading || !data) {
    return (
      <Card>
        <CardContent className="flex flex-col gap-5">
          {[0, 1, 2].map((i) => (
            <div key={i} className="flex flex-col gap-2">
              <Skeleton className="h-4 w-32" />
              <Skeleton className="h-9 w-full" />
            </div>
          ))}
        </CardContent>
      </Card>
    );
  }

  const editable = (name: string, prop: JsonSchemaProperty | undefined): prop is JsonSchemaProperty =>
    !!prop && !exclude.includes(name) && !prop.readonly && !prop.$ref;
  const props = Object.entries(data.json_schema.properties).filter(([name, prop]) => editable(name, prop));
  const sections: { group?: SchemaFormGroup; props: [string, JsonSchemaProperty][] }[] = groups
    ? groups.map((group) => ({
        group,
        props: group.fields.flatMap((name) => {
          const prop = data.json_schema.properties[name];
          return editable(name, prop) ? [[name, prop] as [string, JsonSchemaProperty]] : [];
        }),
      }))
    : [{ props }];
  const dirty = props.some(([name]) => values[name] !== data.values[name]);

  const field = ([name, prop]: [string, JsonSchemaProperty]) => {
    const id = `${sectionKey}-${name}`;
    const type = fieldType(prop);
    const value = values[name];
    const set = (v: unknown) => setValues((prev) => ({ ...prev, [name]: v }));
    // a sub-option sits under its switch and waits for it
    const off = prop.parent !== undefined && (prop.parent_value !== undefined ? values[prop.parent] !== prop.parent_value : !values[prop.parent]);
    return (
      <div key={name} className={cn("grid grid-cols-1 gap-2 sm:grid-cols-[220px_minmax(0,1fr)] sm:items-start sm:gap-6", prop.parent && "-mt-2", off && "opacity-50")}>
        <div className={cn("flex items-center gap-1.5 pt-2", prop.parent && "pl-1")}>
          {prop.parent && <CornerDownRight className="size-3.5 shrink-0 text-muted-foreground" />}
          <Label htmlFor={id}>{prop.title ?? name}</Label>
          {prop.explain && prop.description && <InfoTip text={prop.description} />}
        </div>
        <div className="flex flex-col gap-1.5">
          {type === "boolean" ? (
            <Switch id={id} checked={Boolean(value)} onCheckedChange={set} disabled={off} />
          ) : prop.widget === "timezone" ? (
            <TimezoneSelect id={id} value={String(value ?? "")} onChange={set} />
          ) : prop.widget === "language" ? (
            <LanguageSelect id={id} value={String(value ?? "en")} onChange={set} />
          ) : prop.widget === "time" ? (
            <Input id={id} type="time" value={String(value ?? "")} onChange={(e) => set(e.target.value)} className="w-32" />
          ) : prop.widget === "weekdays" ? (
            <Weekdays id={id} value={Array.isArray(value) ? (value as number[]) : []} onChange={set} />
          ) : prop.widget === "languages" ? (
            <LanguagesPicker id={id} value={Array.isArray(value) ? (value as string[]) : []} onChange={set} />
          ) : prop.enum ? (
            <Select
              id={id}
              value={String(value ?? "")}
              onValueChange={set}
              options={prop.enum.map((v) => ({ value: v, label: prop.enum_labels?.[v] ?? v }))}
            />
          ) : (
            <Input
              id={id}
              type={prop.secret ? "password" : type === "integer" || type === "number" ? "number" : "text"}
              autoComplete={prop.secret ? "new-password" : "off"}
              value={value == null ? "" : String(value)}
              onFocus={(e) => prop.secret && e.target.value === MASK && set("")}
              onBlur={(e) => prop.secret && e.target.value === "" && data.values[name] === MASK && set(MASK)}
              onChange={(e) =>
                set(type === "integer" || type === "number" ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value)
              }
              className="max-w-lg"
            />
          )}
        </div>
      </div>
    );
  };

  const submit = (e: FormEvent) => {
    e.preventDefault();
    save.mutate(values);
  };

  return (
    <Card>
      <form onSubmit={submit}>
        <CardContent className="flex flex-col gap-5">
          {sections.map((section, i) =>
            section.group ? (
              <section key={section.group.title} className={cn("flex flex-col gap-5", i > 0 && "border-t pt-5")}>
                <h3 className="text-sm font-medium">{section.group.title}</h3>
                {section.props.map(field)}
              </section>
            ) : (
              section.props.map(field)
            ),
          )}
        </CardContent>
        <div className="flex flex-wrap justify-end gap-2 border-t px-5 py-3">
          {footer && <div className="mr-auto flex items-center gap-2">{footer(values)}</div>}
          <Button type="button" variant="ghost" disabled={!dirty || save.isPending} onClick={() => setValues(data.values)}>
            Discard
          </Button>
          <Button type="submit" disabled={!dirty || save.isPending}>
            {save.isPending ? <Loader2 className="animate-spin" /> : <Save />}
            Save
          </Button>
        </div>
      </form>
    </Card>
  );
}

/** A setting's explanation behind an info icon (settings that need one; never in the main pages). */
export function InfoTip({ text }: { text: string }) {
  return (
    <Tooltip content={<span className="block max-w-72">{text}</span>}>
      <button type="button" className="rounded-full text-muted-foreground transition-colors hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring focus-visible:outline-none" aria-label={text}>
        <Info className="size-3.5" />
      </button>
    </Tooltip>
  );
}

// Monday first, as Python's weekday()
const WEEKDAYS = Array.from({ length: 7 }, (_, i) => new Date(Date.UTC(2024, 0, 1 + i)).toLocaleDateString(undefined, { weekday: "short", timeZone: "UTC" }));

/** The days a schedule runs on (0 = Monday), as toggles. */
function Weekdays({ id, value, onChange }: { id: string; value: number[]; onChange: (days: number[]) => void }) {
  return (
    <div id={id} role="group" className="flex flex-wrap gap-1.5">
      {WEEKDAYS.map((name, day) => {
        const on = value.includes(day);
        return (
          <button
            key={day}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(on ? value.filter((d) => d !== day) : [...value, day].sort())}
            className={cn("h-8 min-w-12 rounded-lg border px-3 text-[13px] font-medium transition-colors", on ? "border-transparent bg-action text-white" : "bg-card text-muted-foreground hover:bg-accent")}
          >
            {name}
          </button>
        );
      })}
    </div>
  );
}
