import { Loader2 } from "lucide-react";
import { useEffect } from "react";

/** Mastarr is stopping and starting again (a restored backup, an update): cover the page, wait for the server to
 * answer, then load the page afresh. Whoever runs it brings it back: Docker, or the Windows app. */
export function Restarting({ title, to }: { title: string; to: string }) {
  useEffect(() => {
    let canceled = false;
    const started = Date.now();
    const poll = async () => {
      while (!canceled) {
        await new Promise((r) => setTimeout(r, 2000));
        if (Date.now() - started < 4000) continue;
        try {
          const res = await fetch("/api/v1/auth/status", { credentials: "same-origin", cache: "no-store" });
          if (res.ok) {
            window.location.assign(to);
            return;
          }
        } catch {
          // still down
        }
      }
    };
    void poll();
    return () => {
      canceled = true;
    };
  }, [to]);
  return (
    <div className="fixed inset-0 z-50 grid place-items-center bg-background/90 backdrop-blur-sm" role="status">
      <div className="flex max-w-sm flex-col items-center gap-3 text-center">
        <Loader2 className="size-8 animate-spin text-primary" />
        <p className="text-lg font-medium">{title}</p>
        <p className="text-sm text-muted-foreground">Mastarr is restarting. This page comes back by itself.</p>
      </div>
    </div>
  );
}
