import { useQueries, useQuery } from "@tanstack/react-query";
import { Link } from "react-router";
import { api } from "@/lib/api";
import { NAV } from "@/lib/nav";
import type { JsonSchemaProperty, SettingsSection } from "@/lib/types";
import { scheduleLabel } from "@/pages/settings/SchedulesPage";
import { Inline } from "./markdown";

/** The guide's Settings Reference: every settings section's fields, read from the live schema (titles, descriptions,
 * defaults, choices), and the schedules with what each job does. It can't go stale: it is the running Mastarr's. */

interface SectionSummary {
  key: string;
  title: string;
}

interface ScheduleItem {
  key: string;
  group: string;
  title: string;
  description: string;
  choices: number[];
}

export interface RefField {
  title: string;
  description: string;
  facts: string[];
  children: RefField[];
}

export interface RefSection {
  id: string;
  title: string;
  to: string | null;
  fields: RefField[];
  text: string;
}

const PAGES: Record<string, string> = {
  general: "/settings/general",
  users: "/settings/users",
  metadata: "/settings/metadata",
  downloads: "/settings/download-client",
  indexer_options: "/settings/indexers",
  media_management: "/settings/media-management",
  naming: "/settings/media-management",
  tv_naming: "/settings/media-management",
  torrent_tools: "/settings/download-client",
  plex: "/settings/plex",
  requests: "/settings/requests",
  schedules: "/settings/schedules",
  storage: "/files/drive-space",
  extras: "/settings/extras",
  subtitles: "/settings/subtitles",
  updates: "/system/updates",
};

/** A section without a page above: the nav item of the same name, if there is one. */
function pageFor(key: string, title: string): string | null {
  if (PAGES[key]) return PAGES[key];
  for (const section of NAV) {
    for (const item of section.items) {
      if (item.label === title) return item.to;
      const child = item.children?.find((c) => c.label === title);
      if (child) return child.to;
    }
  }
  return null;
}

/** Defaults that mean nothing written out (a permission bitmask). */
const NO_DEFAULT = new Set(["default_permissions"]);

function shown(value: unknown): string | null {
  if (value === null || value === undefined || value === "") return null;
  if (typeof value === "boolean") return value ? "On" : "Off";
  if (Array.isArray(value)) return value.length && value.every((v) => typeof v !== "object") ? value.join(", ") : null;
  if (typeof value === "object") return null;
  return String(value);
}

function fieldsOf(properties: Record<string, JsonSchemaProperty>, defs: Record<string, { properties: Record<string, JsonSchemaProperty> }>): RefField[] {
  return Object.entries(properties)
    .filter(([, p]) => !p.readonly)
    .map(([key, raw]) => {
      // Optional[...] fields: the type, choices or model are inside anyOf, the title and description outside it
      const inner = raw.anyOf?.find((a) => a.type !== "null");
      const p: JsonSchemaProperty = inner ? { ...inner, ...raw, anyOf: undefined } : raw;
      const ref = p.$ref?.split("/").pop();
      const facts: string[] = [];
      if (p.enum?.length) facts.push(`Choices: ${p.enum.map((v) => p.enum_labels?.[v] ?? v).join(", ")}`);
      if (p.minimum !== undefined && p.maximum !== undefined) facts.push(`${p.minimum} to ${p.maximum}`);
      const fallback = p.secret || NO_DEFAULT.has(key) ? null : shown(p.enum_labels && typeof p.default === "string" ? (p.enum_labels[p.default] ?? p.default) : p.default);
      if (fallback) facts.push(`Default: ${fallback}`);
      return {
        title: p.title ?? "",
        description: p.description ?? "",
        facts,
        children: ref && defs[ref] ? fieldsOf(defs[ref].properties, defs) : [],
      };
    })
    .filter((f) => f.title);
}

function textOf(fields: RefField[]): string {
  return fields.map((f) => [f.title, f.description, ...f.facts, textOf(f.children)].join(" ")).join(" ");
}

export function useReference(): { sections: RefSection[]; loading: boolean } {
  const list = useQuery({ queryKey: ["settings"], queryFn: () => api<SectionSummary[]>("/settings") });
  const schedules = useQuery({ queryKey: ["schedules"], queryFn: () => api<ScheduleItem[]>("/schedules") });
  const details = useQueries({
    queries: (list.data ?? [])
      .filter((s) => s.key !== "schedules")
      .map((s) => ({ queryKey: ["settings", s.key], queryFn: () => api<SettingsSection>(`/settings/${s.key}`) })),
  });

  const sections: RefSection[] = [];
  for (const summary of list.data ?? []) {
    if (summary.key === "schedules") {
      if (!schedules.data) continue;
      const fields = schedules.data.map((item) => ({
        title: item.title,
        description: item.description,
        facts: [item.group, `Choices: ${item.choices.map(scheduleLabel).join(", ")}`],
        children: [],
      }));
      sections.push({ id: `reference-${summary.key}`, title: summary.title, to: pageFor(summary.key, summary.title), fields, text: textOf(fields) });
      continue;
    }
    const section = details.find((d) => d.data?.key === summary.key)?.data;
    if (!section) continue;
    const fields = fieldsOf(section.json_schema.properties, section.json_schema.$defs ?? {});
    if (!fields.length) continue;
    sections.push({ id: `reference-${summary.key}`, title: summary.title, to: pageFor(summary.key, summary.title), fields, text: textOf(fields) });
  }
  const loading = list.isLoading || schedules.isLoading || details.some((d) => d.isLoading);
  return { sections, loading };
}

function FieldList({ fields, terms, nested = false }: { fields: RefField[]; terms: string[]; nested?: boolean }) {
  return (
    <dl className={nested ? "mt-2 flex flex-col gap-2 border-l pl-4" : "mt-3 flex flex-col divide-y rounded-xl border"}>
      {fields.map((f, i) => (
        <div key={i} className={nested ? "" : "px-4 py-3"}>
          <dt className="font-medium text-foreground">
            <Inline text={f.title} terms={terms} />
          </dt>
          {f.description && (
            <dd className="mt-0.5">
              <Inline text={f.description} terms={terms} />
            </dd>
          )}
          {f.facts.length > 0 && (
            <dd className="mt-1 text-[13px] text-muted-foreground tabular-nums">
              <Inline text={f.facts.join(" · ")} terms={terms} />
            </dd>
          )}
          {f.children.length > 0 && <FieldList fields={f.children} terms={terms} nested />}
        </div>
      ))}
    </dl>
  );
}

export function ReferenceBody({ section, terms }: { section: RefSection; terms: string[] }) {
  return (
    <>
      {section.to && (
        <p>
          <Link to={section.to} className="font-medium text-primary hover:underline">
            Open {section.title}
          </Link>
        </p>
      )}
      <FieldList fields={section.fields} terms={terms} />
    </>
  );
}
