import { CircleAlert, TriangleAlert } from "lucide-react";
import type { ReactNode } from "react";
import { Input } from "@/components/ui/input";
import { Label, Switch } from "@/components/ui/misc";
import { Select } from "@/components/ui/select";
import { ApiError, errorMessage } from "@/lib/api";
import type { IndexerSchemaProperty, IndexerTestFailure } from "@/lib/types";
import { cn } from "@/lib/utils";

/** Shared pieces of the indexer and download client forms (Pydantic schema -> fields, test failures). */

export const MASK = "********";

/** Failures from a provider test (400) or field errors (422) in one shape. */
export function failuresFrom(error: unknown): IndexerTestFailure[] {
  if (error instanceof ApiError && Array.isArray(error.detail)) {
    return (error.detail as Record<string, unknown>[]).map((d) => ({
      field: String(d.field ?? (Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : "")),
      message: String(d.message ?? d.msg ?? "Invalid value"),
      is_warning: Boolean(d.is_warning),
      detail: (d.detail as string | null) ?? null,
    }));
  }
  return [{ field: "", message: errorMessage(error), is_warning: false }];
}

export function FailureList({ failures }: { failures: IndexerTestFailure[] }) {
  if (failures.length === 0) return null;
  return (
    <div className="flex flex-col gap-2" role="alert">
      {failures.map((f, i) => (
        <div
          // biome-ignore lint/suspicious/noArrayIndexKey: failures have no id
          key={i}
          className={cn(
            "flex gap-2.5 rounded-lg border px-3 py-2.5 text-sm",
            f.is_warning ? "border-warning/40 bg-warning/10 text-warning" : "border-destructive/40 bg-destructive/10 text-destructive",
          )}
        >
          {f.is_warning ? <TriangleAlert className="mt-0.5 size-4 shrink-0" /> : <CircleAlert className="mt-0.5 size-4 shrink-0" />}
          <span>
            {f.message}
            {f.detail && <span className="mt-0.5 block text-xs opacity-80">{f.detail}</span>}
          </span>
        </div>
      ))}
    </div>
  );
}

export function FieldRow({
  label,
  htmlFor,
  error,
  inline = false,
  children,
}: {
  label: ReactNode;
  htmlFor?: string;
  error?: string;
  inline?: boolean;
  children: ReactNode;
}) {
  return (
    <div className="grid grid-cols-1 gap-2 sm:grid-cols-[200px_minmax(0,1fr)] sm:items-start sm:gap-6">
      <div className={cn(!inline && "pt-2")}>
        <Label htmlFor={htmlFor}>{label}</Label>
      </div>
      <div className="flex min-w-0 flex-col gap-1.5">
        {children}
        {error && <p className="text-xs font-medium text-destructive">{error}</p>}
      </div>
    </div>
  );
}

export function propType(prop: IndexerSchemaProperty): string {
  if (prop.type) return prop.type;
  return prop.anyOf?.find((p) => p.type !== "null")?.type ?? "string";
}

/** One settings field rendered from its JSON schema; `widget` overrides the control (e.g. category pickers). */
export function SchemaField({
  id,
  prop,
  value,
  stored,
  error,
  onChange,
  labels = {},
  unit,
  widget,
}: {
  id: string;
  prop: IndexerSchemaProperty;
  value: unknown;
  stored: unknown;
  error?: string;
  onChange: (v: unknown) => void;
  labels?: Record<string, string>;
  unit?: string;
  widget?: ReactNode;
}) {
  const type = propType(prop);
  let control: ReactNode;
  if (widget) {
    control = widget;
  } else if (type === "boolean") {
    control = <Switch id={id} checked={Boolean(value)} onCheckedChange={onChange} />;
  } else if (prop.enum) {
    control = <Select id={id} value={String(value ?? "")} onValueChange={onChange} options={prop.enum.map((v) => ({ value: v, label: labels[v] ?? v }))} />;
  } else {
    const numeric = type === "integer" || type === "number";
    control = (
      <div className="flex max-w-lg items-center gap-2">
        <Input
          id={id}
          type={prop.secret ? "password" : numeric ? "number" : "text"}
          step={type === "number" ? "any" : undefined}
          autoComplete={prop.secret ? "new-password" : "off"}
          spellCheck={false}
          value={value == null ? "" : String(value)}
          aria-invalid={Boolean(error)}
          onFocus={(e) => prop.secret && e.target.value === MASK && onChange("")}
          onBlur={(e) => prop.secret && e.target.value === "" && stored === MASK && onChange(MASK)}
          onChange={(e) => onChange(numeric ? (e.target.value === "" ? null : Number(e.target.value)) : e.target.value)}
          className={cn(numeric && "max-w-36")}
        />
        {unit && <span className="text-xs text-muted-foreground">{unit}</span>}
      </div>
    );
  }
  return (
    <FieldRow label={prop.title ?? id} htmlFor={id} error={error} inline={type === "boolean"}>
      {control}
    </FieldRow>
  );
}
