import { Fragment, type ReactNode } from "react";
import { Link } from "react-router";

/** The small Markdown the User Guide is written in: headings, paragraphs, lists (one level of nesting), fenced code,
 * `code`, **bold**, *italic* and [links](/route | #anchor | https://...). */

export type Block =
  | { kind: "heading"; text: string }
  | { kind: "paragraph"; text: string }
  | { kind: "list"; ordered: boolean; items: { text: string; children: string[] }[] }
  | { kind: "code"; lang: string; text: string };

export interface GuideSection {
  id: string;
  title: string;
  blocks: Block[];
}

export interface GuideChapter {
  id: string;
  title: string;
  intro: Block[];
  sections: GuideSection[];
}

export function slug(text: string): string {
  return text
    .toLowerCase()
    .replace(/[’']/g, "")
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-|-$/g, "");
}

function parseBlocks(lines: string[]): Block[] {
  const blocks: Block[] = [];
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) {
      i++;
      continue;
    }
    const fence = /^```(\w*)/.exec(line);
    if (fence) {
      const body: string[] = [];
      i++;
      while (i < lines.length && !lines[i].startsWith("```")) body.push(lines[i++]);
      i++;
      blocks.push({ kind: "code", lang: fence[1], text: body.join("\n") });
      continue;
    }
    if (line.startsWith("### ")) {
      blocks.push({ kind: "heading", text: line.slice(4).trim() });
      i++;
      continue;
    }
    const item = /^(-|\d+\.) (.*)$/.exec(line);
    if (item) {
      const ordered = item[1] !== "-";
      const items: { text: string; children: string[] }[] = [];
      while (i < lines.length) {
        const top = /^(-|\d+\.) (.*)$/.exec(lines[i]);
        const nested = /^\s{2,}- (.*)$/.exec(lines[i]);
        const more = /^\s{2,}(\S.*)$/.exec(lines[i]);
        if (top && (top[1] !== "-") === ordered) items.push({ text: top[2], children: [] });
        else if (nested && items.length) items[items.length - 1].children.push(nested[1]);
        else if (more && items.length) {
          const last = items[items.length - 1];
          if (last.children.length) last.children[last.children.length - 1] += ` ${more[1]}`;
          else last.text += ` ${more[1]}`;
        } else break;
        i++;
      }
      blocks.push({ kind: "list", ordered, items });
      continue;
    }
    const para: string[] = [];
    while (i < lines.length && lines[i].trim() && !/^(```|### |- |\d+\. )/.test(lines[i])) para.push(lines[i++].trim());
    blocks.push({ kind: "paragraph", text: para.join(" ") });
  }
  return blocks;
}

/** One guide file: `# Chapter`, an optional intro, then `## Section`s. */
export function parseChapter(id: string, source: string): GuideChapter {
  const lines = source.replace(/\r\n/g, "\n").split("\n");
  let title = id;
  const intro: string[] = [];
  const sections: { title: string; lines: string[] }[] = [];
  for (const line of lines) {
    if (line.startsWith("# ")) title = line.slice(2).trim();
    else if (line.startsWith("## ")) sections.push({ title: line.slice(3).trim(), lines: [] });
    else (sections.length ? sections[sections.length - 1].lines : intro).push(line);
  }
  return {
    id,
    title,
    intro: parseBlocks(intro),
    sections: sections.map((s) => ({ id: `${id}-${slug(s.title)}`, title: s.title, blocks: parseBlocks(s.lines) })),
  };
}

/** Text without Markdown, for search. */
export function plainText(blocks: Block[]): string {
  const strip = (s: string) => s.replace(/\[([^\]]+)\]\([^)]+\)/g, "$1").replace(/[*`]/g, "");
  return blocks
    .map((b) => (b.kind === "list" ? b.items.map((it) => [it.text, ...it.children].map(strip).join(" ")).join(" ") : strip(b.text)))
    .join(" ");
}

function highlight(text: string, terms: string[]): ReactNode {
  if (!terms.length) return text;
  const pattern = new RegExp(`(${terms.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|")})`, "gi");
  return text.split(pattern).map((part, i) =>
    i % 2 ? (
      <mark key={i} className="rounded-[3px] bg-primary/15 text-foreground">
        {part}
      </mark>
    ) : (
      part
    ),
  );
}

const INLINE = /(`[^`]+`|\*\*[^*]+\*\*|\*[^*]+\*|\[[^\]]+\]\([^)]+\))/g;

export function Inline({ text, terms = [], onAnchor }: { text: string; terms?: string[]; onAnchor?: (id: string) => void }) {
  return (
    <>
      {text.split(INLINE).map((part, i) => {
        if (i % 2 === 0) return <Fragment key={i}>{highlight(part, terms)}</Fragment>;
        if (part.startsWith("`")) {
          return (
            <code key={i} className="rounded-md bg-muted px-1.5 py-0.5 text-[0.9em] [overflow-wrap:anywhere]">
              {part.slice(1, -1)}
            </code>
          );
        }
        if (part.startsWith("**")) {
          return (
            <strong key={i} className="font-medium text-foreground">
              {highlight(part.slice(2, -2), terms)}
            </strong>
          );
        }
        if (part.startsWith("*")) return <em key={i}>{highlight(part.slice(1, -1), terms)}</em>;
        const [, label, href] = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(part) ?? [];
        const className = "font-medium text-primary hover:underline";
        if (href.startsWith("#")) {
          return (
            <a
              key={i}
              href={href}
              className={className}
              onClick={(e) => {
                e.preventDefault();
                onAnchor?.(href.slice(1));
              }}
            >
              {highlight(label, terms)}
            </a>
          );
        }
        if (href.startsWith("/")) {
          return (
            <Link key={i} to={href} className={className}>
              {highlight(label, terms)}
            </Link>
          );
        }
        return (
          <a key={i} href={href} target="_blank" rel="noreferrer" className={className}>
            {highlight(label, terms)}
          </a>
        );
      })}
    </>
  );
}

export function Blocks({ blocks, terms, onAnchor }: { blocks: Block[]; terms: string[]; onAnchor: (id: string) => void }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.kind) {
          case "heading":
            return (
              <h4 key={i} className="mt-5 text-[15px] font-medium text-foreground">
                <Inline text={b.text} terms={terms} onAnchor={onAnchor} />
              </h4>
            );
          case "code":
            return (
              <pre key={i} className="mt-3 overflow-x-auto rounded-lg bg-muted px-4 py-3 text-[13px] leading-relaxed">
                <code>{b.text}</code>
              </pre>
            );
          case "list": {
            const List = b.ordered ? "ol" : "ul";
            return (
              <List key={i} className={b.ordered ? "mt-3 list-decimal space-y-1.5 pl-5 marker:text-muted-foreground" : "mt-3 list-disc space-y-1.5 pl-5 marker:text-muted-foreground"}>
                {b.items.map((it, j) => (
                  <li key={j} className="pl-1">
                    <Inline text={it.text} terms={terms} onAnchor={onAnchor} />
                    {it.children.length > 0 && (
                      <ul className="mt-1.5 list-disc space-y-1 pl-5 marker:text-muted-foreground">
                        {it.children.map((c, k) => (
                          <li key={k} className="pl-1">
                            <Inline text={c} terms={terms} onAnchor={onAnchor} />
                          </li>
                        ))}
                      </ul>
                    )}
                  </li>
                ))}
              </List>
            );
          }
          default:
            return (
              <p key={i} className="mt-3 first:mt-0">
                <Inline text={b.text} terms={terms} onAnchor={onAnchor} />
              </p>
            );
        }
      })}
    </>
  );
}
