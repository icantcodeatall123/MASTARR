import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Building2, Film, HeartPulse, LogOut, Monitor, Moon, Plus, Sun, Tv, UserRound, Users } from "lucide-react";
import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useNavigate } from "react-router";
import { toast } from "sonner";
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  CommandSeparator,
  CommandShortcut,
} from "@/components/ui/command";
import { api, errorMessage } from "@/lib/api";
import { useAuthStatus, useCurrentUser, useLogout } from "@/lib/auth";
import { rowsOf } from "@/lib/libraryList";
import { moviesQuery } from "@/lib/movies";
import { flatNav, PROFILE_ITEM } from "@/lib/nav";
import { DEPARTMENT_LABELS, personPath, usePeopleSearch } from "@/lib/people";
import { useTheme } from "@/lib/theme";
import { seriesListQuery } from "@/lib/tv";
import type { Movie, Series } from "@/lib/types";

interface PaletteContextValue {
  open: boolean;
  setOpen: (open: boolean) => void;
}

const PaletteContext = createContext<PaletteContextValue | null>(null);

export function useCommandPalette() {
  const ctx = useContext(PaletteContext);
  if (!ctx) throw new Error("useCommandPalette must be used inside CommandPaletteProvider");
  return ctx;
}

export function CommandPaletteProvider({ children }: { children: ReactNode }) {
  const [open, setOpen] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key.toLowerCase() === "k" && (e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        setOpen((o) => !o);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  return (
    <PaletteContext.Provider value={{ open, setOpen }}>
      {children}
      <CommandPalette open={open} setOpen={setOpen} />
    </PaletteContext.Provider>
  );
}

function CommandPalette({ open, setOpen }: PaletteContextValue) {
  const navigate = useNavigate();
  const user = useCurrentUser();
  const logout = useLogout();
  const { setPreference } = useTheme();
  const [query, setQuery] = useState("");
  const healthCheck = useMutation({
    mutationFn: () => api("/system/health/check", { method: "POST" }),
    onSuccess: () => toast.success("Health check finished"),
    onError: (e) => toast.error(errorMessage(e)),
  });

  const run = (fn: () => void) => {
    setOpen(false);
    setQuery("");
    fn();
  };


  const servers = useAuthStatus().data?.servers;
  const pages = [...flatNav(user.permissions, servers), PROFILE_ITEM];
  // Library movies (admins); shares the Movies page's cache. Subscribed only while open: the palette is always
  // mounted, and a query with a listener is never let go, which kept the whole library in memory on every page.
  const qc = useQueryClient();
  const searching = open && user.is_admin;
  const { data: movies } = useQuery({ ...moviesQuery(qc), select: rowsOf<Movie>, enabled: searching, subscribed: searching, staleTime: 30_000 });
  const { data: series } = useQuery({ ...seriesListQuery(qc), select: rowsOf<Series>, enabled: searching, subscribed: searching, staleTime: 30_000 });
  const needle = query.trim().toLowerCase();
  const hit = (t: { title: string; original_title: string | null }) => t.title.toLowerCase().includes(needle) || (t.original_title ?? "").toLowerCase().includes(needle);
  const matches = useMemo(() => (needle.length > 1 ? (movies ?? []).filter(hit).slice(0, 8) : []), [movies, needle]);
  // people and studios on TMDB (by name, or a person's IMDb id), once typing pauses
  const [peopleTerm, setPeopleTerm] = useState("");
  useEffect(() => {
    const id = window.setTimeout(() => setPeopleTerm(open && needle.length > 2 ? query.trim() : ""), 300);
    return () => window.clearTimeout(id);
  }, [open, needle, query]);
  const { data: people } = usePeopleSearch(peopleTerm);
  const seriesMatches = useMemo(() => (needle.length > 1 ? (series ?? []).filter(hit).slice(0, 8) : []), [series, needle]);

  return (
    <CommandDialog
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) setQuery("");
      }}
    >
      <CommandInput placeholder="Search titles, people, pages, actions…" value={query} onValueChange={setQuery} />
      <CommandList>
        <CommandEmpty>No matches.</CommandEmpty>
        {user.is_admin && needle.length > 1 && (
          <CommandGroup heading="Movies">
            {matches.map((m) => (
              <CommandItem key={m.id} value={`movie ${m.id} ${m.title} ${m.original_title ?? ""} ${query}`} onSelect={() => run(() => navigate(`/movies/${m.id}`))}>
                <Film />
                <span className="truncate">{m.title}</span>
                <CommandShortcut>{m.year || ""}</CommandShortcut>
              </CommandItem>
            ))}
            <CommandItem value={`add-movie ${query}`} onSelect={() => run(() => navigate(`/movies/add?term=${encodeURIComponent(query.trim())}`))}>
              <Plus />
              <span className="truncate">Add a movie: search TMDB for “{query.trim()}”</span>
            </CommandItem>
          </CommandGroup>
        )}
        {user.is_admin && needle.length > 1 && (
          <CommandGroup heading="TV">
            {seriesMatches.map((s) => (
              <CommandItem key={s.id} value={`series ${s.id} ${s.title} ${s.original_title ?? ""} ${query}`} onSelect={() => run(() => navigate(`/tv/${s.id}`))}>
                <Tv />
                <span className="truncate">{s.title}</span>
                <CommandShortcut>{s.year || ""}</CommandShortcut>
              </CommandItem>
            ))}
            <CommandItem value={`add-series ${query}`} onSelect={() => run(() => navigate(`/tv/add?term=${encodeURIComponent(query.trim())}`))}>
              <Plus />
              <span className="truncate">Add a series: search TMDB for “{query.trim()}”</span>
            </CommandItem>
          </CommandGroup>
        )}
        {needle.length > 2 && (people?.people.length || people?.companies.length) ? (
          <CommandGroup heading="People and studios">
            {people.people.slice(0, 5).map((p) => (
              <CommandItem key={`person-${p.tmdb_id}`} value={`person ${p.tmdb_id} ${p.name} ${query}`} onSelect={() => run(() => navigate(personPath("person", p.tmdb_id)))}>
                <UserRound />
                <span className="truncate">{p.name}</span>
                <CommandShortcut className="tracking-normal">{[p.known_for ? (DEPARTMENT_LABELS[p.known_for] ?? p.known_for) : null, p.known_titles[0]].filter(Boolean).join(" · ")}</CommandShortcut>
              </CommandItem>
            ))}
            {people.companies.slice(0, 3).map((c) => (
              <CommandItem key={`company-${c.tmdb_id}`} value={`company ${c.tmdb_id} ${c.name} ${query}`} onSelect={() => run(() => navigate(personPath("company", c.tmdb_id)))}>
                <Building2 />
                <span className="truncate">{c.name}</span>
                <CommandShortcut className="tracking-normal">Studio</CommandShortcut>
              </CommandItem>
            ))}
            {user.is_admin && (
              <CommandItem value={`people-search ${query}`} onSelect={() => run(() => navigate(`/people?q=${encodeURIComponent(query.trim())}`))}>
                <Users />
                <span className="truncate">More people and studios for “{query.trim()}”</span>
              </CommandItem>
            )}
          </CommandGroup>
        ) : null}
        <CommandGroup heading="Go to">
          {pages.flatMap((item) => {
            const rows = [
              <CommandItem
                key={item.to}
                value={`${item.label} ${(item.keywords ?? []).join(" ")}`}
                onSelect={() => run(() => navigate(item.children ? item.children[0].to : item.to))}
              >
                <item.icon />
                {item.label}
              </CommandItem>,
            ];
            for (const child of item.children ?? []) {
              rows.push(
                <CommandItem key={child.to} value={`${item.label} ${child.label}`} onSelect={() => run(() => navigate(child.to))}>
                  <item.icon />
                  <span className="text-muted-foreground">{item.label}</span>
                  <span className="-ml-1.5 text-muted-foreground">/</span>
                  {child.label}
                </CommandItem>,
              );
            }
            return rows;
          })}
        </CommandGroup>
        <CommandSeparator className="my-1 h-px bg-border" />
        <CommandGroup heading="Actions">
          {user.is_admin && (
            <CommandItem value="run health check" onSelect={() => run(() => healthCheck.mutate())}>
              <HeartPulse /> Run health check
            </CommandItem>
          )}
          <CommandItem value="theme dark" onSelect={() => run(() => setPreference("dark"))}>
            <Moon /> Use dark theme
          </CommandItem>
          <CommandItem value="theme light" onSelect={() => run(() => setPreference("light"))}>
            <Sun /> Use light theme
          </CommandItem>
          <CommandItem value="theme system" onSelect={() => run(() => setPreference("system"))}>
            <Monitor /> Follow system theme
          </CommandItem>
          <CommandItem value="sign out logout" onSelect={() => run(() => logout.mutate())}>
            <LogOut /> Sign out
          </CommandItem>
        </CommandGroup>
      </CommandList>
    </CommandDialog>
  );
}
