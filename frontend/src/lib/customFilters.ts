/** Custom filters for the Movies and TV pages (after Radarr's custom filters and its filter builder, with many more
 * fields): rules on any field a title has, matched all or any, saved by name with the user (preferences). Every field
 * that can be ordered is also a sort. Fields are defined per page (`lib/libraryFields.ts`). */

import { compareNatural } from "@/lib/utils";

export type FieldType = "text" | "number" | "date" | "bool" | "choice" | "list";

export type Value = string | number | boolean | string[] | null | undefined;

/** What fields look up beyond the title itself. */
export interface FieldContext {
  tags: Map<number, string>;
  queued: Set<number>;
}

export interface FilterField<T> {
  key: string;
  label: string;
  group: string;
  type: FieldType;
  get: (item: T, ctx: FieldContext) => Value;
  /** Shown after number inputs and in the rule's summary ("min", "GB"). */
  unit?: string;
}

export type Op =
  | "contains" | "not_contains" | "is" | "is_not" | "starts" | "ends"
  | "eq" | "ne" | "gt" | "gte" | "lt" | "lte" | "between"
  | "before" | "after" | "last" | "not_last" | "next"
  | "yes" | "no" | "has" | "lacks" | "empty" | "not_empty";

export interface Rule {
  field: string;
  op: Op;
  value?: string;
  value2?: string;
}

export interface CustomFilter {
  id: string;
  name: string;
  match: "all" | "any";
  rules: Rule[];
}

/** How many values an operator takes: none, one, or two (between). */
export const OPERATORS: Record<FieldType, { op: Op; label: string; values: 0 | 1 | 2 }[]> = {
  text: [
    { op: "contains", label: "contains", values: 1 },
    { op: "not_contains", label: "doesn't contain", values: 1 },
    { op: "is", label: "is", values: 1 },
    { op: "is_not", label: "isn't", values: 1 },
    { op: "starts", label: "starts with", values: 1 },
    { op: "ends", label: "ends with", values: 1 },
    { op: "empty", label: "is empty", values: 0 },
    { op: "not_empty", label: "isn't empty", values: 0 },
  ],
  number: [
    { op: "eq", label: "is", values: 1 },
    { op: "ne", label: "isn't", values: 1 },
    { op: "gt", label: "is more than", values: 1 },
    { op: "gte", label: "is at least", values: 1 },
    { op: "lt", label: "is less than", values: 1 },
    { op: "lte", label: "is at most", values: 1 },
    { op: "between", label: "is between", values: 2 },
    { op: "empty", label: "is unknown", values: 0 },
    { op: "not_empty", label: "is known", values: 0 },
  ],
  date: [
    { op: "before", label: "is before", values: 1 },
    { op: "after", label: "is after", values: 1 },
    { op: "last", label: "is in the last (days)", values: 1 },
    { op: "not_last", label: "isn't in the last (days)", values: 1 },
    { op: "next", label: "is in the next (days)", values: 1 },
    { op: "empty", label: "is unknown", values: 0 },
    { op: "not_empty", label: "is known", values: 0 },
  ],
  bool: [
    { op: "yes", label: "is yes", values: 0 },
    { op: "no", label: "is no", values: 0 },
  ],
  choice: [
    { op: "is", label: "is", values: 1 },
    { op: "is_not", label: "isn't", values: 1 },
    { op: "empty", label: "is unknown", values: 0 },
    { op: "not_empty", label: "is known", values: 0 },
  ],
  list: [
    { op: "has", label: "includes", values: 1 },
    { op: "lacks", label: "doesn't include", values: 1 },
    { op: "empty", label: "is empty", values: 0 },
    { op: "not_empty", label: "isn't empty", values: 0 },
  ],
};

export function operator(type: FieldType, op: Op) {
  return OPERATORS[type].find((o) => o.op === op) ?? OPERATORS[type][0];
}

const DAY = 86_400_000;

function isEmpty(v: Value): boolean {
  return v === null || v === undefined || v === "" || (Array.isArray(v) && v.length === 0) || (typeof v === "number" && Number.isNaN(v));
}

function time(v: Value): number | null {
  if (typeof v !== "string" || !v) return null;
  const t = /^\d{4}-\d{2}-\d{2}$/.test(v) ? new Date(`${v}T00:00:00`).getTime() : new Date(v).getTime();
  return Number.isNaN(t) ? null : t;
}

/** Whether one rule holds for a value; a rule missing its value (still being written) holds for everything. */
export function test(type: FieldType, rule: Rule, v: Value, now = Date.now()): boolean {
  const spec = operator(type, rule.op);
  if (rule.op === "empty") return isEmpty(v);
  if (rule.op === "not_empty") return !isEmpty(v);
  if (spec.values >= 1 && (rule.value ?? "").trim() === "") return true;
  const want = (rule.value ?? "").trim();
  switch (type) {
    case "bool":
      return rule.op === "yes" ? v === true : v !== true;
    case "text":
    case "choice": {
      const have = isEmpty(v) ? "" : String(v).toLowerCase();
      const w = want.toLowerCase();
      if (rule.op === "contains") return have.includes(w);
      if (rule.op === "not_contains") return !have.includes(w);
      if (rule.op === "is") return have === w;
      if (rule.op === "is_not") return have !== w;
      if (rule.op === "starts") return have.startsWith(w);
      if (rule.op === "ends") return have.endsWith(w);
      return true;
    }
    case "list": {
      const have = Array.isArray(v) ? v.map((x) => x.toLowerCase()) : [];
      const found = have.includes(want.toLowerCase());
      return rule.op === "has" ? found : !found;
    }
    case "number": {
      if (typeof v !== "number" || Number.isNaN(v)) return rule.op === "ne";
      const a = Number(want);
      if (Number.isNaN(a)) return true;
      if (rule.op === "eq") return v === a;
      if (rule.op === "ne") return v !== a;
      if (rule.op === "gt") return v > a;
      if (rule.op === "gte") return v >= a;
      if (rule.op === "lt") return v < a;
      if (rule.op === "lte") return v <= a;
      if (rule.op === "between") {
        const b = Number((rule.value2 ?? "").trim());
        if ((rule.value2 ?? "").trim() === "" || Number.isNaN(b)) return v >= a;
        return v >= Math.min(a, b) && v <= Math.max(a, b);
      }
      return true;
    }
    case "date": {
      const t = time(v);
      if (t === null) return rule.op === "not_last";
      if (rule.op === "before" || rule.op === "after") {
        const limit = time(want);
        if (limit === null) return true;
        return rule.op === "before" ? t < limit : t >= limit + DAY;
      }
      const days = Number(want);
      if (Number.isNaN(days)) return true;
      if (rule.op === "last") return t <= now && t >= now - days * DAY;
      if (rule.op === "not_last") return !(t <= now && t >= now - days * DAY);
      if (rule.op === "next") return t >= now && t <= now + days * DAY;
      return true;
    }
  }
}

export function matches<T>(filter: CustomFilter, item: T, fields: Map<string, FilterField<T>>, ctx: FieldContext): boolean {
  const rules = filter.rules.filter((r) => fields.has(r.field));
  if (rules.length === 0) return true;
  const check = (r: Rule) => {
    const field = fields.get(r.field)!;
    return test(field.type, r, field.get(item, ctx));
  };
  return filter.match === "any" ? rules.some(check) : rules.every(check);
}

/** Ordering by any field: unknown values last whichever way, numbers and dates by value, text alphabetically. */
export function compareBy<T>(field: FilterField<T>, a: T, b: T, ctx: FieldContext, descending: boolean): number {
  const x = field.get(a, ctx);
  const y = field.get(b, ctx);
  const ex = isEmpty(x);
  const ey = isEmpty(y);
  if (ex || ey) return ex === ey ? 0 : ex ? 1 : -1;
  let out: number;
  if (field.type === "number") out = (x as number) - (y as number);
  else if (field.type === "date") out = (time(x) ?? 0) - (time(y) ?? 0);
  else if (field.type === "bool") out = Number(x) - Number(y);
  else out = compareNatural(Array.isArray(x) ? x.join(", ") : String(x), Array.isArray(y) ? y.join(", ") : String(y));
  return descending ? -out : out;
}

/** The distinct values a choice or list field has in the library, for its value picker (most common first). */
export function valuesOf<T>(field: FilterField<T>, items: T[], ctx: FieldContext): string[] {
  const counts = new Map<string, number>();
  for (const item of items) {
    const v = field.get(item, ctx);
    for (const x of Array.isArray(v) ? v : isEmpty(v) ? [] : [String(v)]) counts.set(x, (counts.get(x) ?? 0) + 1);
  }
  return [...counts.entries()].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([v]) => v);
}

/** "Runtime is more than 150 min" */
export function describe<T>(rule: Rule, fields: Map<string, FilterField<T>>): string {
  const field = fields.get(rule.field);
  if (!field) return "";
  const spec = operator(field.type, rule.op);
  const unit = field.unit && field.type === "number" ? ` ${field.unit}` : "";
  const value = spec.values === 0 ? "" : spec.values === 2 ? ` ${rule.value ?? "…"} and ${rule.value2 ?? "…"}${unit}` : ` ${rule.value || "…"}${rule.op === "last" || rule.op === "not_last" || rule.op === "next" ? " days" : unit}`;
  return `${field.label} ${spec.label.replace(" (days)", "")}${value}`;
}

export function newRule<T>(field: FilterField<T>): Rule {
  return { field: field.key, op: OPERATORS[field.type][0].op, value: "" };
}

export function newId(): string {
  return Math.random().toString(36).slice(2, 10);
}

export const isFilterList = (v: unknown): v is CustomFilter[] =>
  Array.isArray(v) && v.every((f) => f && typeof f === "object" && typeof (f as CustomFilter).id === "string" && Array.isArray((f as CustomFilter).rules));
