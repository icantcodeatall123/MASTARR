import { useMutation, useQueryClient } from "@tanstack/react-query";
import { Building2, Loader2, RefreshCw, Search, UserRound, Users, X } from "lucide-react";
import { Tabs, TabsList, TabsTrigger } from "@/components/ui/select";
import { MonitoredIcon } from "@/components/library/PosterBits";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router";
import { toast } from "sonner";
import { EmptyState, PageHeader } from "@/components/layout/shared";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Card, Skeleton } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { tmdbImage } from "@/lib/images";
import { DEPARTMENT_LABELS, personPath, useMonitoredPeople, usePeopleSearch } from "@/lib/people";
import type { PersonMonitor } from "@/lib/types";
import { relativeTime } from "@/lib/utils";
import { FollowedLists } from "./FollowedLists";

/** Library > Following: the actors, directors, writers and studios being monitored (and a search to find more, by name
 * or IMDb id), and the Trakt and Letterboxd lists being followed. */

const TABS = [
  { value: "people", label: "People & Studios" },
  { value: "lists", label: "Lists" },
] as const;

function Portrait({ path, name, kind, size = "size-20" }: { path: string | null; name: string; kind: "person" | "company"; size?: string }) {
  const src = tmdbImage(path, kind === "person" ? "w185" : "w300");
  if (kind === "company")
    return (
      <div className={`light flex ${size} shrink-0 items-center justify-center rounded-xl bg-white p-2 ring-1 ring-border`}>
        {src ? <img src={src} alt={name} loading="lazy" className="max-h-full max-w-full object-contain" /> : <Building2 className="size-6 text-muted-foreground" />}
      </div>
    );
  return (
    <div className={`${size} shrink-0 overflow-hidden rounded-full bg-muted ring-1 ring-border`}>
      {src ? <img src={src} alt={name} loading="lazy" className="size-full object-cover" /> : <UserRound className="m-auto mt-[28%] size-7 text-muted-foreground" />}
    </div>
  );
}

function summary(m: PersonMonitor): string {
  const kinds = m.movies && m.series ? "movies and series" : m.series ? "series" : "movies";
  if (m.kind === "company") return `Its ${kinds}`;
  return `${m.departments.map((d) => DEPARTMENT_LABELS[d] ?? d).join(", ")} · ${kinds}`;
}

function MonitoredCard({ person }: { person: PersonMonitor }) {
  return (
    <Link to={personPath(person.kind, person.tmdb_id)} className="group flex items-center gap-4 rounded-xl border bg-card p-4 transition-colors hover:border-primary/40">
      <Portrait path={person.image_path} name={person.name} kind={person.kind} size="size-16" />
      <div className="min-w-0 flex-1">
        <div className="flex items-center gap-2">
          <span className="truncate font-medium group-hover:text-primary">{person.name}</span>
          <MonitoredIcon monitored={person.monitored} />
        </div>
        <div className="truncate text-xs text-muted-foreground">{summary(person)}</div>
        <div className="truncate text-xs text-muted-foreground tabular-nums">
          {person.monitored ? `${person.added_count} added` : "Notifications only"}
          {person.last_sync ? ` · checked ${relativeTime(person.last_sync)}` : ""}
        </div>
      </div>
    </Link>
  );
}

export function PeoplePage() {
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [text, setText] = useState(params.get("q") ?? "");
  const [term, setTerm] = useState(text);
  useEffect(() => {
    const id = window.setTimeout(() => {
      setTerm(text);
      setParams(
        (current) => {
          const next = new URLSearchParams(current);
          if (text.trim()) next.set("q", text.trim());
          else next.delete("q");
          return next;
        },
        { replace: true },
      );
    }, 300);
    return () => window.clearTimeout(id);
  }, [text]); // eslint-disable-line react-hooks/exhaustive-deps
  const results = usePeopleSearch(term);
  const { data: monitored, isLoading } = useMonitoredPeople();
  const sync = useMutation({
    mutationFn: () => api("/people/sync", { method: "POST" }),
    onSuccess: () => {
      toast.success("Checking for new titles");
      window.setTimeout(() => qc.invalidateQueries({ queryKey: ["people"] }), 4000);
    },
    onError: (e) => toast.error(errorMessage(e)),
  });
  const searching = term.trim().length >= 2;
  const found = results.data;
  const tab = params.get("tab") === "lists" ? "lists" : "people";

  return (
    <>
      <PageHeader
        title="Following"
        description={
          tab === "people" && monitored?.length ? `${monitored.filter((m) => m.monitored).length} monitored · ${monitored.filter((m) => !m.monitored).length} following` : undefined
        }
        actions={
          tab === "people" && monitored?.length ? (
            <Button variant="outline" onClick={() => sync.mutate()} disabled={sync.isPending}>
              {sync.isPending ? <Loader2 className="animate-spin" /> : <RefreshCw />} Check now
            </Button>
          ) : undefined
        }
      />
      <Tabs value={tab} onValueChange={(v) => setParams(v === "lists" ? { tab: "lists" } : {}, { replace: true })}>
        <TabsList className="mb-6" aria-label="Following">
          {TABS.map((t) => (
            <TabsTrigger key={t.value} value={t.value}>
              {t.label}
            </TabsTrigger>
          ))}
        </TabsList>
      </Tabs>
      {tab === "lists" ? (
        <FollowedLists />
      ) : (
        <PeopleAndStudios
          text={text}
          setText={setText}
          searching={searching}
          found={found}
          results={results}
          monitored={monitored}
          isLoading={isLoading}
        />
      )}
    </>
  );
}

function PeopleAndStudios({
  text,
  setText,
  searching,
  found,
  results,
  monitored,
  isLoading,
}: {
  text: string;
  setText: (value: string) => void;
  searching: boolean;
  found: ReturnType<typeof usePeopleSearch>["data"];
  results: ReturnType<typeof usePeopleSearch>;
  monitored: PersonMonitor[] | undefined;
  isLoading: boolean;
}) {
  return (
    <>
      <div className="relative mb-6 max-w-xl">
        <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" />
        <Input autoFocus value={text} onChange={(e) => setText(e.target.value)} placeholder="Search people and studios" aria-label="Search people and studios" className="pr-9 pl-9" />
        {text && (
          <button type="button" onClick={() => setText("")} className="absolute top-1/2 right-3 -translate-y-1/2 rounded p-0.5 text-muted-foreground hover:text-foreground" aria-label="Clear">
            <X className="size-4" />
          </button>
        )}
      </div>

      {searching ? (
        results.isLoading ? (
          <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-3">
            {Array.from({ length: 6 }).map((_, i) => (
              <Skeleton key={i} className="h-24 rounded-xl" />
            ))}
          </div>
        ) : results.error ? (
          <EmptyState icon={Search} title="Couldn't Search" description={errorMessage(results.error)} />
        ) : !found?.people.length && !found?.companies.length ? (
          <EmptyState icon={Search} title="No One Found" />
        ) : (
          <div className="flex flex-col gap-8">
            {found.people.length > 0 && (
              <section>
                <h2 className="mb-3 text-lg font-medium">People</h2>
                <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-3">
                  {found.people.map((p) => (
                    <Link key={p.tmdb_id} to={personPath("person", p.tmdb_id)} className="group flex items-center gap-4 rounded-xl border bg-card p-3 transition-colors hover:border-primary/40">
                      <Portrait path={p.image_path} name={p.name} kind="person" size="size-16" />
                      <div className="min-w-0">
                        <div className="truncate font-medium group-hover:text-primary">{p.name}</div>
                        {p.known_for && <div className="text-xs text-muted-foreground">{DEPARTMENT_LABELS[p.known_for] ?? p.known_for}</div>}
                        {p.known_titles.length > 0 && <div className="truncate text-xs text-muted-foreground">{p.known_titles.join(", ")}</div>}
                      </div>
                    </Link>
                  ))}
                </div>
              </section>
            )}
            {found.companies.length > 0 && (
              <section>
                <h2 className="mb-3 text-lg font-medium">Studios</h2>
                <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,280px),1fr))] gap-3">
                  {found.companies.map((c) => (
                    <Link key={c.tmdb_id} to={personPath("company", c.tmdb_id)} className="group flex items-center gap-4 rounded-xl border bg-card p-3 transition-colors hover:border-primary/40">
                      <Portrait path={c.image_path} name={c.name} kind="company" size="h-14 w-24" />
                      <div className="min-w-0">
                        <div className="truncate font-medium group-hover:text-primary">{c.name}</div>
                        {c.origin_country && <div className="text-xs text-muted-foreground">{c.origin_country}</div>}
                      </div>
                    </Link>
                  ))}
                </div>
              </section>
            )}
          </div>
        )
      ) : isLoading ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,300px),1fr))] gap-3">
          {Array.from({ length: 4 }).map((_, i) => (
            <Skeleton key={i} className="h-24 rounded-xl" />
          ))}
        </div>
      ) : monitored?.length ? (
        <div className="flex flex-col gap-8">
          {(
            [
              ["Monitored", monitored.filter((m) => m.monitored)],
              ["Following", monitored.filter((m) => !m.monitored)],
            ] as const
          ).map(
            ([title, list]) =>
              list.length > 0 && (
                <section key={title}>
                  <h2 className="mb-3 text-lg font-medium">{title}</h2>
                  <div className="grid grid-cols-[repeat(auto-fill,minmax(min(100%,300px),1fr))] gap-3">
                    {list.map((m) => (
                      <MonitoredCard key={`${m.kind}-${m.tmdb_id}`} person={m} />
                    ))}
                  </div>
                </section>
              ),
          )}
        </div>
      ) : (
        <Card>
          <EmptyState icon={Users} title="Follow the People You Love" />
        </Card>
      )}
    </>
  );
}
