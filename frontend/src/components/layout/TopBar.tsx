import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bell, BellOff, ChevronLeft, ChevronRight, LogOut, Monitor, Moon, Search, Settings2, Sun, UserRound } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useLocation, useNavigate, useNavigationType } from "react-router";
import { toast } from "sonner";
import { NotificationSettings, useNotificationKinds, useSetNotificationKind } from "@/components/layout/NotificationSettings";
import { Logo } from "@/components/layout/shared";
import { useCommandPalette } from "@/components/layout/CommandPalette";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
  Popover,
  PopoverContent,
  PopoverTrigger,
  Tooltip,
} from "@/components/ui/menus";
import { UserAvatar } from "@/components/ui/misc";
import { api, errorMessage } from "@/lib/api";
import { useCurrentUser, useLogout } from "@/lib/auth";
import { PALETTES, type ThemePreference, useTheme } from "@/lib/theme";
import type { AppNotification } from "@/lib/types";
import { cn, relativeTime } from "@/lib/utils";

const isMac = typeof navigator !== "undefined" && /Mac|iPhone|iPad/.test(navigator.platform);

/** Where this window is in its history (React Router keeps the index in history.state). */
const historyIndex = () => (window.history.state as { idx?: number } | null)?.idx ?? 0;

/** Back and forward through the pages visited in this window, for the app window (installed from the browser) that has no browser buttons. The
 * mouse's side buttons do the same; Alt+Left and Alt+Right already do. */
function HistoryButtons() {
  const navigate = useNavigate();
  const location = useLocation();
  const type = useNavigationType();
  const index = historyIndex();
  // the furthest page forward: a new page drops what was ahead of it, going back and forth keeps it
  const [furthest, setFurthest] = useState(index);
  useEffect(() => {
    setFurthest((f) => (type === "PUSH" ? historyIndex() : Math.max(f, historyIndex())));
  }, [location.key, type]);
  useEffect(() => {
    const onMouseUp = (e: MouseEvent) => {
      if (e.button !== 3 && e.button !== 4) return;
      e.preventDefault(); // or the window goes back as well
      if (e.button === 3 && historyIndex() > 0) navigate(-1);
      if (e.button === 4) navigate(1);
    };
    window.addEventListener("mouseup", onMouseUp);
    return () => window.removeEventListener("mouseup", onMouseUp);
  }, [navigate]);
  return (
    <div className="-ml-1.5 flex shrink-0 items-center">
      <Tooltip content={`Back (${isMac ? "⌘[" : "Alt+←"})`}>
        <Button variant="ghost" size="icon-sm" aria-label="Back" disabled={index <= 0} onClick={() => navigate(-1)}>
          <ChevronLeft className="size-5" />
        </Button>
      </Tooltip>
      <Tooltip content={`Forward (${isMac ? "⌘]" : "Alt+→"})`}>
        <Button variant="ghost" size="icon-sm" aria-label="Forward" disabled={index >= furthest} onClick={() => navigate(1)}>
          <ChevronRight className="size-5" />
        </Button>
      </Tooltip>
    </div>
  );
}

/** Opens the command palette: a button that says so, not a box that looks typeable (the palette has the field). */
function SearchTrigger() {
  const { setOpen } = useCommandPalette();
  return (
    <Button onClick={() => setOpen(true)}>
      <Search /> Search
    </Button>
  );
}

function NotificationsBell() {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const { data = [] } = useQuery({
    queryKey: ["notifications"],
    queryFn: () => api<AppNotification[]>("/notifications"),
    staleTime: 60_000,
  });
  const [open, setOpen] = useState(false);
  const [settings, setSettings] = useState(false);
  const { data: kinds } = useNotificationKinds();
  const setKind = useSetNotificationKind();
  const turnOff = (kind: string) => {
    setKind(kind, false);
    toast("Notifications turned off", { description: kinds?.find((k) => k.kind === kind)?.label, action: { label: "Undo", onClick: () => setKind(kind, true) } });
  };
  // Marked read here before the server confirms: the bell clears at once, and a refetch that raced the request (a busy
  // server during a big import) can't bring the dots back. Undone only if the request keeps failing.
  const [readUpTo, setReadUpTo] = useState<number | null>(null);
  const [readIds, setReadIds] = useState<ReadonlySet<number>>(new Set());
  const isRead = (n: AppNotification) => !!n.read_at || readIds.has(n.id) || (readUpTo !== null && Date.parse(n.created_at) <= readUpTo);
  const unread = data.filter((n) => !isRead(n)).length;
  const markRead = useMutation({
    mutationFn: ({ id }: { id?: number }) => api(id === undefined ? "/notifications/read-all" : `/notifications/${id}/read`, { method: "POST" }),
    retry: 3,
    onMutate: ({ id }) => {
      if (id === undefined) setReadUpTo(Math.max(...data.map((n) => Date.parse(n.created_at))));
      else setReadIds((prev) => new Set(prev).add(id));
    },
    onError: (e, { id }) => {
      if (id === undefined) setReadUpTo(null);
      else
        setReadIds((prev) => {
          const next = new Set(prev);
          next.delete(id);
          return next;
        });
      toast.error("Couldn't mark as read", { description: errorMessage(e) });
    },
    onSettled: () => qc.invalidateQueries({ queryKey: ["notifications"] }),
  });

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <Button variant="ghost" size="icon" className="relative" aria-label={`Notifications${unread ? `, ${unread} unread` : ""}`}>
            <Bell className="size-[18px]" />
            {unread > 0 && (
              <span className="absolute top-0.5 right-0.5 flex min-w-4 items-center justify-center rounded-full bg-destructive px-1 text-[10px] leading-4 font-medium text-white">
                {unread > 9 ? "9+" : unread}
              </span>
            )}
          </Button>
        </PopoverTrigger>
        <PopoverContent align="end" className="w-[min(22rem,calc(100vw-1.5rem))] p-0">
          <div className="flex items-center justify-between border-b px-4 py-3">
            <span className="text-base font-medium">Notifications</span>
            <div className="-mr-2 flex items-center gap-1">
              {unread > 0 && (
                <button type="button" className="px-1 text-xs font-medium text-primary hover:underline" onClick={() => markRead.mutate({})}>
                  Mark all read
                </button>
              )}
              <Tooltip content="Notification settings">
                <Button
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Notification settings"
                  onClick={() => {
                    setOpen(false);
                    setSettings(true);
                  }}
                >
                  <Settings2 className="size-4" />
                </Button>
              </Tooltip>
            </div>
          </div>
          {data.length === 0 ? (
            <div className="flex flex-col items-center px-6 py-10 text-center">
              <Bell className="mb-2 size-5 text-muted-foreground" />
              <p className="text-sm font-medium">You're All Caught Up</p>
            </div>
          ) : (
            <ul className="max-h-96 overflow-y-auto py-1">
              {data.map((n) => (
                <li key={n.id} className="group relative">
                  <button
                    type="button"
                    className="flex w-full gap-3 py-2.5 pr-11 pl-4 text-left transition hover:bg-accent"
                    onClick={() => {
                      if (!isRead(n)) markRead.mutate({ id: n.id });
                      if (n.link) navigate(n.link);
                    }}
                  >
                    <span className={cn("mt-1.5 size-2 shrink-0 rounded-full", isRead(n) ? "bg-transparent" : "bg-primary")} />
                    <span className="min-w-0">
                      <span className="block text-sm font-medium">{n.title}</span>
                      {n.body && <span className="block truncate text-xs text-muted-foreground">{n.body}</span>}
                      <span className="block text-[11px] text-muted-foreground">{relativeTime(n.created_at)}</span>
                    </span>
                  </button>
                  {kinds?.some((k) => k.kind === n.kind && k.on) && (
                    <Tooltip content="Turn off notifications like this">
                      <Button
                        variant="ghost"
                        size="icon-sm"
                        className="absolute top-2 right-2 opacity-0 group-hover:opacity-100 focus-visible:opacity-100"
                        aria-label="Turn off notifications like this"
                        onClick={() => turnOff(n.kind)}
                      >
                        <BellOff className="size-4" />
                      </Button>
                    </Tooltip>
                  )}
                </li>
              ))}
            </ul>
          )}
        </PopoverContent>
      </Popover>
      <NotificationSettings open={settings} onOpenChange={setSettings} />
    </>
  );
}

function UserMenu() {
  const user = useCurrentUser();
  const logout = useLogout();
  const { preference, setPreference, palette, setPalette } = useTheme();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button type="button" className="rounded-full transition active:scale-[0.97]" aria-label="Account menu">
          <UserAvatar name={user.name} src={user.avatar} />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="w-60">
        <div className="flex items-center gap-3 px-2 py-2">
          <UserAvatar name={user.name} src={user.avatar} className="size-9" />
          <div className="min-w-0">
            <div className="truncate text-sm font-medium">{user.name}</div>
            <div className="text-xs text-muted-foreground">{user.is_admin ? "Admin" : "User"}</div>
          </div>
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem asChild>
          <Link to="/profile">
            <UserRound /> Profile
          </Link>
        </DropdownMenuItem>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Theme</DropdownMenuLabel>
        <DropdownMenuRadioGroup value={preference} onValueChange={(v) => setPreference(v as ThemePreference)}>
          <DropdownMenuRadioItem value="dark">
            <Moon /> Dark
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="light">
            <Sun /> Light
          </DropdownMenuRadioItem>
          <DropdownMenuRadioItem value="system">
            <Monitor /> System
          </DropdownMenuRadioItem>
        </DropdownMenuRadioGroup>
        <DropdownMenuSeparator />
        <DropdownMenuLabel>Color</DropdownMenuLabel>
        <div role="radiogroup" aria-label="Color" className="flex items-center gap-2 px-2 pt-0.5 pb-2">
          {PALETTES.map((p) => (
            <button
              key={p.id}
              type="button"
              role="radio"
              aria-checked={palette === p.id}
              aria-label={p.label}
              title={p.label}
              onClick={() => setPalette(p.id)}
              className={cn(
                "size-6 rounded-full ring-offset-2 ring-offset-popover transition-shadow outline-none hover:ring-2 hover:ring-border focus-visible:ring-2 focus-visible:ring-ring",
                palette === p.id && "ring-2 ring-foreground/70",
              )}
              style={{ background: p.swatch }}
            />
          ))}
        </div>
        <DropdownMenuSeparator />
        <DropdownMenuItem onSelect={() => logout.mutate()}>
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

export function TopBar() {
  return (
    <header className="sticky top-0 z-30 isolate flex h-14 items-center gap-3 border-b bg-background/85 px-4 backdrop-blur-md sm:px-6 lg:px-8">
      <Link to="/" className="md:hidden" aria-label="Mastarr home">
        <Logo collapsed />
      </Link>
      <HistoryButtons />
      <div className="flex min-w-0 flex-1">
        <SearchTrigger />
      </div>
      <div className="flex items-center gap-1.5 sm:gap-2">
        <NotificationsBell />
        <UserMenu />
      </div>
    </header>
  );
}
