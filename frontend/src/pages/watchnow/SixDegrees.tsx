import { useQuery } from "@tanstack/react-query";
import { ArrowLeftRight, Link2, Loader2, UserRound, Waypoints } from "lucide-react";
import { useDeferredValue, useState } from "react";
import { Link } from "react-router";
import { EmptyState } from "@/components/layout/shared";
import { Poster } from "@/components/titles/TitleBits";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Card } from "@/components/ui/misc";
import { api } from "@/lib/api";
import { tmdbImage } from "@/lib/images";
import { cn } from "@/lib/utils";

/** Watch Now's Six Degrees (mastarr/explore.py): pick two actors and find the shortest chain of shared films between
 * them, through the films in your own library. */


interface Person {
  id: number;
  name: string;
  profile_path: string | null;
  films?: number;
}

interface CastSearch {
  people: Person[];
  films: number;
  without_cast: number;
}

type Step = ({ kind: "person" } & Person) | { kind: "movie"; id: number; tmdb_id: number; title: string; year: number; poster_path: string | null };

interface Chain {
  path: Step[] | null;
  degrees: number | null;
  reason?: "not_in_library" | "no_link";
  films: number;
  without_cast: number;
}

function Face({ person, className }: { person: Person; className?: string }) {
  const src = tmdbImage(person.profile_path, "w185");
  return (
    <span className={cn("grid shrink-0 place-items-center overflow-hidden rounded-full bg-muted", className)}>
      {src ? <img src={src} alt="" className="size-full object-cover" /> : <UserRound className="size-1/2 text-muted-foreground" />}
    </span>
  );
}

function PersonPicker({ label, value, onChange }: { label: string; value: Person | null; onChange: (p: Person | null) => void }) {
  const [term, setTerm] = useState("");
  const deferred = useDeferredValue(term.trim());
  const { data, isFetching } = useQuery({
    queryKey: ["explore", "cast", deferred],
    queryFn: () => api<CastSearch>(`/explore/cast?q=${encodeURIComponent(deferred)}`),
    enabled: deferred.length >= 2 && value === null,
    staleTime: 60_000,
  });
  if (value) {
    return (
      <Card className="flex items-center gap-3 p-3">
        <Face person={value} className="size-12" />
        <div className="min-w-0 flex-1">
          <p className="text-xs text-muted-foreground">{label}</p>
          <p className="truncate font-medium">{value.name}</p>
        </div>
        <Button variant="ghost" size="sm" onClick={() => onChange(null)}>
          Change
        </Button>
      </Card>
    );
  }
  return (
    <div className="relative">
      <Input value={term} onChange={(e) => setTerm(e.target.value)} placeholder={label} aria-label={label} autoComplete="off" />
      {isFetching && <Loader2 className="absolute top-2.5 right-3 size-4 animate-spin text-muted-foreground" />}
      {deferred.length >= 2 && data && (
        <div className="absolute inset-x-0 top-full z-20 mt-1 max-h-72 overflow-auto rounded-xl bg-popover p-1 ring-1 ring-border">
          {data.people.length === 0 ? (
            <p className="px-3 py-2 text-sm text-muted-foreground">No one by that name in your films.</p>
          ) : (
            data.people.map((p) => (
              <button
                key={p.id}
                type="button"
                onClick={() => {
                  onChange(p);
                  setTerm("");
                }}
                className="flex w-full items-center gap-3 rounded-lg px-2 py-1.5 text-left hover:bg-accent"
              >
                <Face person={p} className="size-8" />
                <span className="min-w-0 flex-1 truncate text-sm font-medium">{p.name}</span>
                <span className="text-xs text-muted-foreground tabular-nums">{p.films === 1 ? "1 film" : `${p.films} films`}</span>
              </button>
            ))
          )}
        </div>
      )}
    </div>
  );
}

function ChainView({ chain }: { chain: Step[] }) {
  return (
    <ol className="flex flex-wrap items-center gap-3">
      {chain.map((step, i) => (
        <li key={`${step.kind}-${step.id}-${i}`} className="flex items-center gap-3">
          {i > 0 && <Link2 className="size-4 shrink-0 text-muted-foreground" aria-hidden />}
          {step.kind === "person" ? (
            <Link to={`/person/${step.id}`} className="group flex w-28 flex-col items-center gap-2 text-center">
              <Face person={step} className="size-24 ring-2 ring-transparent group-hover:ring-primary" />
              <span className="text-sm font-medium group-hover:text-primary">{step.name}</span>
            </Link>
          ) : (
            <Link to={`/movies/${step.id}`} className="group flex w-24 flex-col gap-1.5 text-center">
              <Poster path={step.poster_path} title={step.title} mediaType="movie" size="w185" className="w-full" />
              <span className="truncate text-xs font-medium group-hover:text-primary" title={step.title}>
                {step.title}
              </span>
              <span className="text-xs text-muted-foreground tabular-nums">{step.year || ""}</span>
            </Link>
          )}
        </li>
      ))}
    </ol>
  );
}

export function SixDegreesDialog({ open, onOpenChange }: { open: boolean; onOpenChange: (open: boolean) => void }) {
  const [a, setA] = useState<Person | null>(null);
  const [b, setB] = useState<Person | null>(null);
  const { data, isFetching } = useQuery({
    queryKey: ["explore", "six-degrees", a?.id, b?.id],
    queryFn: () => api<Chain>(`/explore/six-degrees?a=${a?.id}&b=${b?.id}`),
    enabled: a !== null && b !== null,
  });
  const coverage = useQuery({ queryKey: ["explore", "cast", ""], queryFn: () => api<CastSearch>("/explore/cast?q="), enabled: open });
  const missing = data?.without_cast ?? coverage.data?.without_cast ?? 0;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-h-[88dvh] sm:max-w-4xl">
        <DialogTitle>
          Six Degrees
          {coverage.data && (
            <span className="ml-2 text-sm font-normal text-muted-foreground tabular-nums">
              {coverage.data.films.toLocaleString()} films{missing ? ` · ${missing.toLocaleString()} still to read` : ""}
            </span>
          )}
        </DialogTitle>
        <div className="mt-2 mb-6 grid grid-cols-1 items-start gap-3 md:grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)]">
          <PersonPicker label="An actor" value={a} onChange={setA} />
          <Button
            variant="ghost"
            size="icon"
            className="self-center justify-self-center"
            aria-label="Swap them"
            onClick={() => {
              setA(b);
              setB(a);
            }}
            disabled={!a && !b}
          >
            <ArrowLeftRight />
          </Button>
          <PersonPicker label="Another actor" value={b} onChange={setB} />
        </div>
        {!a || !b ? (
          <EmptyState icon={Waypoints} title="Pick Two Actors" />
        ) : isFetching ? (
          <div className="flex justify-center py-16">
            <Loader2 className="size-6 animate-spin text-muted-foreground" />
          </div>
        ) : data?.path ? (
          <div className="flex flex-col gap-6">
            <p className="text-2xl font-medium">
              {data.degrees === 0
                ? `That's ${a.name} twice.`
                : `${a.name} and ${b.name}: ${data.degrees} ${data.degrees === 1 ? "degree" : "degrees"} apart`}
            </p>
            <ChainView chain={data.path} />
          </div>
        ) : (
          <EmptyState
            icon={Waypoints}
            title={data?.reason === "not_in_library" ? "Not in Your Films" : "No Link in Your Library"}
            description={
              data?.reason === "not_in_library"
                ? "One of them isn't in the cast of any film you have."
                : `No chain of six films or fewer joins ${a.name} and ${b.name} in your library. More films, more links.`
            }
          />
        )}
      </DialogContent>
    </Dialog>
  );
}
