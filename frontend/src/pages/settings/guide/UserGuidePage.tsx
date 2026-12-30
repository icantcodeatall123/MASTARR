import { Search, SearchX } from "lucide-react";
import { type ReactNode, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/misc";
import { cn } from "@/lib/utils";
import { Blocks, type GuideChapter, parseChapter, plainText } from "./markdown";
import { ReferenceBody, useReference } from "./reference";

/** Settings > User Guide: the chapters in ./*.md (a new file shows up by itself), then the Settings Reference read
 * from the running Mastarr. Every user-facing change updates the chapter it touches (CLAUDE.md). */

const FILES = import.meta.glob("./*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

/** Chapter order; a file not listed here goes before Settings. */
const ORDER = ["getting-started", "dashboard", "discover", "library", "posters", "files", "activity", "indexers", "stats", "settings", "system", "docker", "extras"];

function rank(id: string): number {
  const i = ORDER.indexOf(id);
  return i === -1 ? ORDER.indexOf("settings") - 0.5 : i;
}

const CHAPTERS: GuideChapter[] = Object.entries(FILES)
  .map(([path, source]) => parseChapter(path.replace(/^\.\/|\.md$/g, ""), source))
  .sort((a, b) => rank(a.id) - rank(b.id) || a.title.localeCompare(b.title));

const REFERENCE_ID = "reference";

/** One searchable piece of the guide: a chapter's intro, a section, or a part of the reference. */
interface Entry {
  id: string;
  chapter: string;
  chapterId: string;
  title: string;
  text: string;
  body: (terms: string[], onAnchor: (id: string) => void) => ReactNode;
}

function termsOf(query: string): string[] {
  return query.toLowerCase().split(/\s+/).filter(Boolean);
}

export function UserGuidePage() {
  const reference = useReference();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState<string | null>(null);
  const [pending, setPending] = useState<string | null>(() => decodeURIComponent(window.location.hash.slice(1)) || null);
  const search = useRef<HTMLInputElement>(null);
  const terms = useMemo(() => termsOf(query), [query]);

  const entries = useMemo<Entry[]>(() => {
    const out: Entry[] = [];
    for (const c of CHAPTERS) {
      if (c.intro.length) out.push({ id: c.id, chapter: c.title, chapterId: c.id, title: c.title, text: plainText(c.intro), body: (t, a) => <Blocks blocks={c.intro} terms={t} onAnchor={a} /> });
      for (const s of c.sections) {
        out.push({ id: s.id, chapter: c.title, chapterId: c.id, title: s.title, text: plainText(s.blocks), body: (t, a) => <Blocks blocks={s.blocks} terms={t} onAnchor={a} /> });
      }
    }
    for (const s of reference.sections) {
      out.push({ id: s.id, chapter: "Settings Reference", chapterId: REFERENCE_ID, title: s.title, text: s.text, body: (t) => <ReferenceBody section={s} terms={t} /> });
    }
    return out;
  }, [reference.sections]);

  const matches = useMemo(() => {
    if (!terms.length) return entries;
    return entries.filter((e) => {
      const haystack = `${e.chapter} ${e.title} ${e.text}`.toLowerCase();
      return terms.every((t) => haystack.includes(t));
    });
  }, [entries, terms]);

  const goTo = useCallback((id: string) => {
    setQuery("");
    setPending(id);
    window.history.replaceState(null, "", `#${id}`);
  }, []);

  // scroll once the target is on the page (after a search is cleared, or the reference has loaded)
  useEffect(() => {
    if (!pending) return;
    const el = document.getElementById(pending);
    if (el) {
      el.scrollIntoView({ block: "start" });
      setActive(pending);
      setPending(null);
    } else if (!reference.loading) {
      setPending(null);
    }
  }, [pending, terms, reference.loading, entries]);

  // the contents follow the reading position: the first section (in page order) inside the band near the top
  useEffect(() => {
    if (terms.length) return;
    const sections = [...document.querySelectorAll<HTMLElement>("[data-guide-section]")];
    const visible = new Set<string>();
    const observer = new IntersectionObserver(
      (seen) => {
        for (const s of seen) {
          if (s.isIntersecting) visible.add(s.target.id);
          else visible.delete(s.target.id);
        }
        const first = sections.find((el) => visible.has(el.id));
        if (first) setActive(first.id);
      },
      { rootMargin: "-88px 0px -65% 0px" },
    );
    sections.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [terms.length, entries]);

  // "/" focuses the search, as on most docs sites
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      if (e.key !== "/" || e.metaKey || e.ctrlKey || target?.closest("input, textarea, select, [contenteditable=true]")) return;
      e.preventDefault();
      search.current?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const activeChapter = active === REFERENCE_ID || CHAPTERS.some((c) => c.id === active) ? active : entries.find((e) => e.id === active)?.chapterId;

  return (
    <>
      <PageHeader
        title="User Guide"
        description={terms.length ? `${matches.length} section${matches.length === 1 ? "" : "s"}` : undefined}
        actions={
          <div className="relative w-72 max-w-full">
            <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
            <Input
              ref={search}
              type="search"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              onKeyDown={(e) => e.key === "Escape" && setQuery("")}
              placeholder="Search the guide"
              aria-label="Search the guide"
              className="pl-9"
            />
          </div>
        }
      />
      <div className="grid grid-cols-1 gap-10 lg:grid-cols-[15rem_minmax(0,1fr)]">
        <nav aria-label="Contents" className="hidden lg:block">
          <div className="sticky top-20 max-h-[calc(100dvh-6rem)] overflow-y-auto pr-2 pb-6 text-[13px]">
            <ol className="flex flex-col gap-3">
              {[...CHAPTERS.map((c) => ({ id: c.id, title: c.title, sections: c.sections })), { id: REFERENCE_ID, title: "Settings Reference", sections: reference.sections }].map((c) => (
                <li key={c.id}>
                  <a
                    href={`#${c.id}`}
                    onClick={(e) => {
                      e.preventDefault();
                      goTo(c.id);
                    }}
                    className={cn("font-medium hover:text-primary", activeChapter === c.id || active === c.id ? "text-foreground" : "text-muted-foreground")}
                  >
                    {c.title}
                  </a>
                  {activeChapter === c.id && c.sections.length > 0 && (
                    <ol className="mt-1.5 flex flex-col gap-1 border-l pl-3">
                      {c.sections.map((s) => (
                        <li key={s.id}>
                          <a
                            href={`#${s.id}`}
                            onClick={(e) => {
                              e.preventDefault();
                              goTo(s.id);
                            }}
                            className={cn("block py-0.5 hover:text-primary", active === s.id ? "font-medium text-primary" : "text-muted-foreground")}
                          >
                            {s.title}
                          </a>
                        </li>
                      ))}
                    </ol>
                  )}
                </li>
              ))}
            </ol>
          </div>
        </nav>

        <article className="max-w-[44rem] min-w-0 text-[15px] leading-relaxed">
          {terms.length ? (
            matches.length === 0 ? (
              <EmptyState icon={SearchX} title="Nothing Matches" />
            ) : (
              <div className="flex flex-col gap-8">
                {matches.map((e) => (
                  <section key={e.id}>
                    <p className="text-xs font-medium text-muted-foreground">{e.chapter}</p>
                    <h2 className="mt-0.5 mb-2 text-lg font-medium">
                      <a
                        href={`#${e.id}`}
                        onClick={(ev) => {
                          ev.preventDefault();
                          goTo(e.id);
                        }}
                        className="hover:text-primary"
                      >
                        {e.title}
                      </a>
                    </h2>
                    {e.body(terms, goTo)}
                  </section>
                ))}
              </div>
            )
          ) : (
            <>
              {CHAPTERS.map((c) => (
                <Chapter key={c.id} id={c.id} title={c.title}>
                  {entries
                    .filter((e) => e.chapterId === c.id)
                    .map((e) => (e.id === c.id ? <div key={e.id}>{e.body([], goTo)}</div> : <Section key={e.id} entry={e} onAnchor={goTo} />))}
                </Chapter>
              ))}
              <Chapter id={REFERENCE_ID} title="Settings Reference">
                {reference.loading && !reference.sections.length ? (
                  <div className="flex flex-col gap-3">
                    <Skeleton className="h-6 w-48" />
                    <Skeleton className="h-28 w-full" />
                    <Skeleton className="h-28 w-full" />
                  </div>
                ) : (
                  entries.filter((e) => e.chapterId === REFERENCE_ID).map((e) => <Section key={e.id} entry={e} onAnchor={goTo} />)
                )}
              </Chapter>
            </>
          )}
        </article>
      </div>
    </>
  );
}

function Chapter({ id, title, children }: { id: string; title: string; children: ReactNode }) {
  return (
    <section id={id} className="scroll-mt-24 border-t pt-10 pb-2 first:border-t-0 first:pt-0 [&+&]:mt-10">
      <h2 className="text-[28px] leading-tight font-medium tracking-[-0.02em]">{title}</h2>
      <div className="mt-4">{children}</div>
    </section>
  );
}

function Section({ entry, onAnchor }: { entry: Entry; onAnchor: (id: string) => void }) {
  return (
    <section id={entry.id} data-guide-section className="mt-8 scroll-mt-24 first:mt-0">
      <h3 className="mb-2 text-lg font-medium">{entry.title}</h3>
      {entry.body([], onAnchor)}
    </section>
  );
}
