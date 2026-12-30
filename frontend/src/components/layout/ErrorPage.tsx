import { Copy, House, RefreshCw, RotateCw, TriangleAlert } from "lucide-react";
import { Component, type ReactNode, useEffect } from "react";
import { isRouteErrorResponse, Link, useLocation, useRouteError } from "react-router";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

/** A page's code that can't be fetched any more: Mastarr was updated while this tab was open, so the files' names
 * changed. Each browser words it its own way. */
const STALE_CODE = /dynamically imported module|importing a module script failed|ChunkLoadError|unable to preload css/i;

export function isStaleCode(error: unknown): boolean {
  return STALE_CODE.test(error instanceof Error ? `${error.name} ${error.message}` : String(error));
}

const RELOADED = "mastarr.reloadedForUpdate";

/** Loads the app again for its new code, at most once a minute (a page that keeps failing doesn't reload forever).
 * Returns whether it's reloading. */
export function reloadForUpdate(): boolean {
  try {
    if (Date.now() - Number(sessionStorage.getItem(RELOADED) ?? 0) < 60_000) return false;
    sessionStorage.setItem(RELOADED, String(Date.now()));
  } catch {
    return false;
  }
  window.location.reload();
  return true;
}

function describe(error: unknown): { message: string; stack?: string } {
  if (isRouteErrorResponse(error)) return { message: `${error.status} ${error.statusText}` };
  if (error instanceof Error) return { message: error.message || error.name, stack: error.stack };
  return { message: String(error) };
}

const reported = new WeakSet<object>();

/** Sends what broke to Mastarr's log (System > Logs), once per error, so it can be found and fixed. */
function report(error: unknown, path: string) {
  if (typeof error === "object" && error !== null) {
    if (reported.has(error)) return;
    reported.add(error);
  }
  const { message, stack } = describe(error);
  void fetch("/api/v1/system/ui-error", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    credentials: "same-origin",
    body: JSON.stringify({ message, stack: stack ?? null, path }),
  }).catch(() => undefined);
}

/** The router's error page, for what breaks outside the app's frame (the sign-in, the frame itself): the whole window,
 * and Try again loads the app again. */
export function ErrorPage() {
  return <ErrorView error={useRouteError()} onRetry={() => window.location.reload()} fullPage />;
}

/** Around the page in the app's frame: a page that throws shows the error there (the sidebar stays). Try again draws
 * the page again, and so does going anywhere else (`resetKey`: the location). */
export class PageBoundary extends Component<{ resetKey: string; children: ReactNode }, { error: unknown; failed: boolean }> {
  state = { error: null as unknown, failed: false };

  static getDerivedStateFromError(error: unknown) {
    return { error, failed: true };
  }

  componentDidUpdate(previous: { resetKey: string }) {
    if (this.state.failed && previous.resetKey !== this.props.resetKey) this.setState({ error: null, failed: false });
  }

  render() {
    if (!this.state.failed) return this.props.children;
    return <ErrorView error={this.state.error} onRetry={() => this.setState({ error: null, failed: false })} />;
  }
}

/** What broke, and the way back. Out-of-date code after an update reloads the app by itself; anything else is
 * reported to the log. */
function ErrorView({ error, onRetry, fullPage = false }: { error: unknown; onRetry: () => void; fullPage?: boolean }) {
  const location = useLocation();
  const stale = isStaleCode(error);
  const { message, stack } = describe(error);
  const where = `${location.pathname}${location.search}`;

  useEffect(() => {
    if (stale && reloadForUpdate()) return;
    report(error, where);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [error]);

  const copy = () => {
    const details = [`Mastarr error on ${where}`, message, stack].filter(Boolean).join("\n\n");
    navigator.clipboard.writeText(details).then(
      () => toast.success("Copied"),
      () => toast.error("Couldn't copy"),
    );
  };

  return (
    <div className={cn("flex flex-col items-center px-4 text-center", fullPage ? "min-h-dvh justify-center bg-background text-foreground" : "py-20")}>
      <span className="flex size-14 items-center justify-center rounded-full bg-warning/15 text-warning">
        <TriangleAlert className="size-7" />
      </span>
      <h1 className="mt-5 text-2xl font-medium">{stale ? "Mastarr Was Updated" : "Something Went Wrong"}</h1>
      {!stale && <p className="mt-2 max-w-xl text-sm break-words text-muted-foreground">{message}</p>}
      <div className="mt-7 flex flex-wrap justify-center gap-2">
        {stale ? (
          <Button onClick={() => window.location.reload()}>
            <RefreshCw /> Reload
          </Button>
        ) : (
          <>
            <Button onClick={onRetry}>
              <RotateCw /> Try again
            </Button>
            <Button variant="outline" asChild>
              <Link to="/">
                <House /> Go home
              </Link>
            </Button>
            <Button variant="ghost" onClick={copy}>
              <Copy /> Copy details
            </Button>
          </>
        )}
      </div>
    </div>
  );
}
