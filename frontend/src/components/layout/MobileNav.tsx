import { Menu } from "lucide-react";
import { useState } from "react";
import { NavLink, useLocation } from "react-router";
import { NavList } from "@/components/layout/Sidebar";
import { Logo } from "@/components/layout/shared";
import { Sheet, SheetContent } from "@/components/ui/menus";
import { useAuthStatus, useCurrentUser } from "@/lib/auth";
import { flatNav } from "@/lib/nav";
import { cn } from "@/lib/utils";

/** Phone navigation: a bottom bar with the main destinations plus a "More" drawer with everything. */
export function MobileNav() {
  const user = useCurrentUser();
  const { pathname } = useLocation();
  const [open, setOpen] = useState(false);
  const servers = useAuthStatus().data?.servers;
  const primary = flatNav(user.permissions, servers)
    .filter((i) => i.mobile)
    .slice(0, 4);

  const tabClass = "flex flex-1 flex-col items-center justify-center gap-1 text-[11px] font-medium";

  return (
    <>
      <nav className="fixed inset-x-0 bottom-0 z-40 border-t bg-background/90 pb-safe backdrop-blur-md md:hidden" aria-label="Primary">
        <div className="flex h-16 items-stretch">
          {primary.map((item) => {
            const active = pathname === item.to || pathname.startsWith(`${item.to}/`);
            return (
              <NavLink
                key={item.to}
                to={item.children ? item.children[0].to : item.to}
                className={cn(tabClass, active ? "text-primary" : "text-muted-foreground")}
              >
                <item.icon className="size-5" strokeWidth={active ? 2.4 : 2} />
                {item.label}
              </NavLink>
            );
          })}
          <button type="button" onClick={() => setOpen(true)} className={cn(tabClass, "text-muted-foreground")}>
            <Menu className="size-5" />
            More
          </button>
        </div>
      </nav>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent side="left" title="Navigation">
          <div className="flex h-16 items-center px-4">
            <Logo />
          </div>
          <div className="flex-1 overflow-y-auto px-3 pb-6">
            <NavList onNavigate={() => setOpen(false)} />
          </div>
        </SheetContent>
      </Sheet>
    </>
  );
}
